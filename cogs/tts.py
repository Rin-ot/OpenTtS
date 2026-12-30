from discord.ext import commands
import discord, json, os, re, asyncio, traceback
from collections import deque

from gtts import gTTS
from dotenv import load_dotenv

from modules import tts_api
from modules.voice_health import VoiceWatchdog, patch_remove_ssrc
from modules.guild import GuildManager
from modules.user import UserManager
from modules.errors import play_error
from modules.channels import ChannelManager

load_dotenv()
prefix = os.getenv("PREFIX")

_URL_RE = re.compile(r"https?://[\w/:%#\$&\?\(\)~\.=\+\-]+")
_CODEBLOCK_RE = re.compile(r"```.*?```|`.*?`", flags=re.DOTALL)
_USER_MENTION_RE = re.compile(r"<@!?(\d+)>")
_ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
_SPOILER_RE = re.compile(r"\|{2}.+?\|{2}")
_CHANNEL_MENTION_RE = re.compile(r"<#?(\d+)>")
_EMOJI_RE = re.compile(r"<a?:([a-zA-Z0-9_]+):\d+>")
_TRAILING_W_RE = re.compile(r"[wWｗ]+$")


class MessageData:
    def __init__(self,
                    content: str,
                    author: discord.User,
                    channel: discord.TextChannel,
                    attachments: list,
                    guild: discord.Guild,
                    is_voice_event: bool = False,
                    is_external: bool = False,
                    voice_override: str = None
                ):
        self.content = content
        self.author = author
        self.channel = channel
        self.attachments = attachments
        self.guild = guild
        # True のときは入退室通知などのシステム読み上げ（通常メッセージと区別する）
        self.is_voice_event = is_voice_event
        # True のときは外部フック (Twitch 等) からの読み上げ。
        # author は Discord ユーザーではないため「VCのみ読み上げ」の対象外にし、
        # 声は voice_override (フック登録時の声) を使う
        self.is_external = is_external
        self.voice_override = voice_override


class _GuildQueue:
    """サーバごとの読み上げキュー。先頭への割り込み（入退室通知）にも対応。"""

    def __init__(self):
        self._items = deque()
        self._event = asyncio.Event()

    def put(self, item):
        self._items.append(item)
        self._event.set()

    def put_front(self, item):
        self._items.appendleft(item)
        self._event.set()

    def size(self):
        return len(self._items)

    def drop_oldest(self):
        if self._items:
            self._items.popleft()

    async def get(self):
        while True:
            if self._items:
                return self._items.popleft()
            self._event.clear()
            if self._items:
                continue
            await self._event.wait()


class _ExternalAuthor:
    """外部フック用の疑似 author (Discord ユーザーではない)。

    _process が参照する id / name 系だけを持つ。声は voice_override で
    決まるため id はダミー (0) でよい。
    """

    def __init__(self, name: str):
        self.id = 0
        self.name = name
        self.display_name = name
        self.bot = True


def _has_speakable_text(text: str) -> bool:
    """読み上げられる文字 (文字・数字) が1つでも含まれるか。

    空・空白のみ・句読点や記号のみ・絵文字のみのテキストは、合成エンジンへ
    渡すと gTTS の "No text to speak" や VOICEVOX の 400 系エラーになり、
    エラーチャンネルへ報告だけが飛ぶ。呼び出し側で静かにスキップするための判定。
    """
    return any(ch.isalnum() for ch in text)


def _write_bytes(path: str, data: bytes):
    with open(path, "wb") as f:
        f.write(data)


class TextToSpeach(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.error_channel = int(os.getenv("ERROR_CHANNEL"))
        self.gm = GuildManager()
        self.um = UserManager()
        self.cm = ChannelManager()
        self.reading = {}
        self._queues: dict[str, _GuildQueue] = {}
        self._workers: dict[str, asyncio.Task] = {}
        self._dict_cache: dict[str, tuple[float, dict]] = {}
        patch_remove_ssrc()
        self._watchdog: VoiceWatchdog | None = None
        self._watchdog_task: asyncio.Task | None = None

    # ----- 音声WebSocketのウォッチドッグ -----

    async def _watchdog_event(self, title: str, description: str):
        embed = discord.Embed(
            title=f"音声ヘルス: {title}",
            description=description,
            color=discord.Color.orange(),
        )
        await self._report_error(embed)

    @commands.Cog.listener()
    async def on_ready(self):
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog = VoiceWatchdog(self.bot, on_event=self._watchdog_event)
            self._watchdog_task = asyncio.create_task(self._watchdog.run())

    # ----- エラー通知 -----

    async def _report_error(self, embed: discord.Embed):
        if self.error_channel is None:
            return
        channel = self.bot.get_channel(self.error_channel)
        if channel is not None:
            await channel.send(embed=embed)

    # ----- キューとワーカー（サーバごとに1本だけ） -----

    def _enqueue(self, guild: discord.Guild, message: MessageData, front: bool = False):
        key = str(guild.id)
        queue = self._queues.get(key)
        if queue is None:
            queue = self._queues[key] = _GuildQueue()

        if front:
            queue.put_front(message)
        else:
            queue.put(message)

        worker = self._workers.get(key)
        if worker is None or worker.done():
            self._workers[key] = asyncio.create_task(self._worker(guild))

    # 外部フック (cogs/hooks.py) からの読み上げ投入口。
    # Bot が VC に接続していないギルドでは何もしない (False)。
    # キューが上限まで溜まっている場合は古いフック分から落とす
    # (Discord 側の通常メッセージは落とさない)。
    EXTERNAL_QUEUE_LIMIT = 10

    def enqueue_external(self, guild: discord.Guild, username: str, text: str,
                         voice: str, include_name: bool = True) -> bool:
        voice_client = discord.utils.get(self.bot.voice_clients, guild=guild)
        if voice_client is None or voice_client.channel is None:
            return False

        key = str(guild.id)
        queue = self._queues.get(key)
        if queue is None:
            queue = self._queues[key] = _GuildQueue()
        if queue.size() >= self.EXTERNAL_QUEUE_LIMIT:
            # 溜まり過ぎている場合は新しいフック分を落とす
            # (キュー内の Discord メッセージは落とさない)
            return False

        author = _ExternalAuthor(username)
        self._enqueue(
            guild,
            MessageData(
                content=f"{username}、{text}" if include_name else text,
                author=author,
                channel=guild.system_channel,
                attachments=[],
                guild=guild,
                is_external=True,
                voice_override=voice or "gTTS:0",
            ),
        )
        return True

    async def _worker(self, guild: discord.Guild):
        queue = self._queues[str(guild.id)]
        while True:
            message = await queue.get()
            try:
                await self._process(guild, message)
            except Exception:
                e = await play_error(message, f"Exception: {traceback.format_exc()}")
                await self._report_error(e)

    async def _process(self, guild: discord.Guild, message: MessageData):
        voice = discord.utils.get(self.bot.voice_clients, guild=guild)
        if voice is None or voice.channel is None:
            return

        guild_settings = self.gm.setting_value(guild.id)

        if message.content == "" and len(message.attachments) == 0:
            return
        # 「VCのみ読み上げ」（設定キー read_only_vc）: 通常メッセージのみ対象。
        # 入退室通知（is_voice_event）は対象外にする
        if (not message.is_voice_event
                and not message.is_external
                and guild_settings.get("read_only_vc", False) is True
                and message.author not in voice.channel.members):
            return

        self.reading[str(guild.id)] = message

        content = await self._clean_content(message, guild_settings)

        # 「添付ファイル読み上げ」（設定キー read_attachment）
        if len(message.attachments) != 0 and guild_settings.get("read_attachment", False) is True:
            content = content + "、ファイルが送信されました"

        # 整形後に読み上げられる文字が残っていない場合は静かに終了する
        # (添付のみで read_attachment 無効 / 空白・記号・絵文字のみ等。
        #  そのまま合成へ渡すと "No text to speak" 等のエラー報告になる)
        if not _has_speakable_text(content):
            self.reading[str(guild.id)] = {}
            return

        user_voice = message.voice_override or self.um.voice_value(message.author.id)
        sound_path = await self.read_text(content, user_voice, guild.id)

        if isinstance(sound_path, discord.Embed):
            await self._report_error(sound_path)
            self.reading[str(guild.id)] = {}
            return

        # 再生終了を after コールバックで待つ（以前は0.5秒ポーリングだった）
        done = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _after(error):
            loop.call_soon_threadsafe(done.set)

        # キューの外で再生される接続音などと競合すると play() が
        # "Already playing audio" で落ちてそのメッセージが消えるため、
        # 再生が空くまで待ってから再生し、競合したら少し待って再試行する
        for _ in range(300):
            if not voice.is_playing():
                break
            await asyncio.sleep(0.1)
        else:
            # 30秒待っても空かない場合は、止まっている再生を止めて続行する
            voice.stop()
            await asyncio.sleep(0.3)

        source = discord.FFmpegPCMAudio(sound_path, options="-loglevel error")
        for attempt in range(5):
            try:
                voice.play(source, after=_after)
                break
            except discord.ClientException:
                if attempt == 4:
                    raise
                await asyncio.sleep(0.3)

        # after コールバックが来ないまま固まると、そのサーバのキュー全体が
        # 永久に止まるため、タイムアウトで再生を打ち切って次へ進む
        try:
            await asyncio.wait_for(done.wait(), timeout=120)
        except asyncio.TimeoutError:
            print(f"[VoiceHealth] playback timeout guild={guild.id}, stopping",
                  flush=True)
            try:
                voice.stop()
            except Exception:
                pass

        self.reading[str(guild.id)] = {}

    # ----- テキスト整形 -----

    def _guild_dict(self, guild_id: int) -> dict:
        path = f"./dict/{guild_id}.json"
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return {}
        cached = self._dict_cache.get(str(guild_id))
        if cached is not None and cached[0] == mtime:
            return cached[1]
        with open(path, "r") as f:
            words = json.load(f)
        self._dict_cache[str(guild_id)] = (mtime, words)
        return words

    async def _clean_content(self, message: MessageData, guild_settings: dict) -> str:
        content = message.content

        for url in _URL_RE.findall(content):
            content = content.replace(url, "URL")

        content = _CODEBLOCK_RE.sub('コードブロック', content)
        content = content.replace("～", "ー").replace("〜", "ー")
        content = content.replace("^", "").replace("＾", "")
        content = content.replace("\n", "、")

        for user_id in _USER_MENTION_RE.findall(content):
            member = message.guild.get_member(int(user_id))
            if member is None:
                try:
                    member = await message.guild.fetch_member(int(user_id))
                except discord.DiscordException:
                    member = None
            if member is None:
                user_name = "、ユーザー、"
            elif guild_settings.get('vc_nickname', True) is True:
                user_name = f"、{member.display_name}、"
            else:
                user_name = f"、{member.name}、"
            content = re.sub(rf"<@!?{user_id}>", user_name, content)

        for role_id in _ROLE_MENTION_RE.findall(content):
            role = message.guild.get_role(int(role_id))
            if role is None:
                continue
            content = content.replace(f"<@&{role_id}>", f"、{role.name}、")

        content = _SPOILER_RE.sub('伏せ字', content)

        for channel_id in _CHANNEL_MENTION_RE.findall(content):
            channel = message.guild.get_channel(int(channel_id))
            if channel is None:
                try:
                    channel = await message.guild.fetch_channel(int(channel_id))
                except discord.DiscordException:
                    channel = None
            if channel is None:
                continue
            content = re.sub(rf"<#?{channel_id}>", f"、{channel.name}、", content)

        m = _TRAILING_W_RE.search(content)
        if m:
            content = content[:m.start()] + ("、ワラワラ " if len(m.group()) >= 2 else "、ワラ ")

        words = self._guild_dict(message.guild.id)
        for word, reading in words.items():
            if word in content:
                content = content.replace(word, reading)

        content = _EMOJI_RE.sub(lambda mo: f"、{mo.group(1).replace('_', ' ')}、", content)

        if len(content) > 100:
            content = content[:100] + "以下略"

        return content

    # ----- 音声合成 -----

    async def read_text(self, text: str, voice: str, guild_id: int):
        if voice == "gTTS:0":
            try:
                def _generate():
                    tts = gTTS(text, lang='ja', slow=False)
                    path = f"./tts/{guild_id}.mp3"
                    tts.save(path)
                    return path

                return await asyncio.to_thread(_generate)
            except Exception as exc:
                return discord.Embed(
                    title="読み上げエラー",
                    description=f"gTTSでの音声合成中にエラーが発生しました： ```py\n{exc}```",
                    color=discord.Color.red()
                )

        elif voice.startswith("voicevox:"):
            speaker_id = voice[len("voicevox:"):]
            try:
                data = await tts_api.voicevox_synthesize(text, speaker_id)
            except tts_api.TtsApiError as e:
                embed = discord.Embed(
                    title="読み上げエラー",
                    description=f"音声合成中にエラーが発生しました： {e.status}",
                    color=discord.Color.red()
                )
                embed.add_field(name="エラー", value=f"```py\n{e.body}```", inline=False)
                embed.add_field(name="音声ID", value=f"{speaker_id}", inline=False)
                embed.add_field(name="メッセージ内容", value=f"{text}", inline=False)
                embed.set_footer(text="Error: VOICEVOX")
                return embed

            path = f"./tts/{guild_id}.wav"
            await asyncio.to_thread(_write_bytes, path, data)
            return path

        elif voice.startswith("coeiroink:"):
            speaker_id = voice[len("coeiroink:"):]
            try:
                data = await tts_api.coeiroink_synthesize(text, int(speaker_id))
            except LookupError:
                return discord.Embed(
                    title="読み上げエラー",
                    description="Speaker IDの変換中にエラーが発生しました（話者が見つかりません）",
                    color=discord.Color.red()
                )
            except tts_api.TtsApiError as e:
                embed = discord.Embed(
                    title="読み上げエラー",
                    description=f"音声合成中にエラーが発生しました： {e.status}",
                    color=discord.Color.red()
                )
                embed.add_field(name="エラー", value=f"```py\n{e.body}```", inline=False)
                embed.add_field(name="音声ID", value=f"{speaker_id}", inline=False)
                embed.add_field(name="メッセージ内容", value=f"{text}", inline=False)
                embed.set_footer(text="Error: COEIROINK")
                return embed

            path = f"./tts/{guild_id}.wav"
            await asyncio.to_thread(_write_bytes, path, data)
            return path

        elif voice.startswith("yukkuri:"):
            voice_id = voice[len("yukkuri:"):]
            try:
                data = await tts_api.yukkuri_synthesize(text, voice_id)
            except tts_api.TtsApiError as e:
                embed = discord.Embed(
                    title="読み上げエラー",
                    description=f"音声合成中にエラーが発生しました： {e.status}",
                    color=discord.Color.red()
                )
                embed.add_field(name="エラー", value=f"```py\n{e.body}```", inline=False)
                embed.add_field(name="音声ID", value=f"{voice_id}", inline=False)
                embed.add_field(name="メッセージ内容", value=f"{text}", inline=False)
                embed.set_footer(text="Error: YUKKURI (AquesTalk)")
                return embed

            path = f"./tts/{guild_id}.wav"
            await asyncio.to_thread(_write_bytes, path, data)
            return path

        elif voice.startswith("ojtalk:"):
            name = voice[len("ojtalk:"):]
            path = f"./tts/{guild_id}.wav"
            chara = name.split("_")[0]
            cmd = [
                "open_jtalk",
                "-x", "/var/lib/mecab/dic/open-jtalk/naist-jdic",
                "-m", f"/usr/share/hts-voice/{chara}/{name}.htsvoice",
                "-r", "1.0",
                "-ow", path
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.communicate(text.encode())
            return path

    # ----- イベント -----

    def _build_voice_state_message(self, member: discord.Member, joined: bool, guild_settings: dict):
        if guild_settings.get('vc_nickname', True) is True:
            name = member.display_name
        else:
            name = member.name

        action = "接続しました" if joined else "切断しました"
        return MessageData(
            content=f"{name}が{action}",
            author=member,
            channel=member.guild.system_channel,
            attachments=[],
            guild=member.guild,
            is_voice_event=True
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        voice = discord.utils.get(self.bot.voice_clients, guild=message.guild)
        if voice is None:
            # 自動接続が有効なサーバーでは、登録チャンネルへの投稿で
            # 接続を試み、成功したらこのメッセージから読み上げる
            voice_cog = self.bot.get_cog("Voice")
            if voice_cog is not None:
                await voice_cog.try_auto_connect(message)
            voice = discord.utils.get(self.bot.voice_clients, guild=message.guild)
            if voice is None:
                return

        text_id = self.cm.get_text_id(voice.channel.id)
        if text_id is None or text_id != message.channel.id:
            return

        if message.content == ";" or message.content == "；":
            voice.stop()
            return

        if message.content.startswith(";") or message.content.startswith("；") or message.content.lower().startswith(prefix):
            return

        self._enqueue(
            message.guild,
            MessageData(
                content=message.content,
                author=message.author,
                channel=message.channel,
                attachments=message.attachments,
                guild=message.guild
            )
        )

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.id == self.bot.user.id:
            return

        voice = discord.utils.get(self.bot.voice_clients, guild=member.guild)
        if voice is None or voice.channel is None:
            return

        joined = after.channel is not None and after.channel.id == voice.channel.id and (before.channel is None or before.channel.id != voice.channel.id)
        left = before.channel is not None and before.channel.id == voice.channel.id and (after.channel is None or after.channel.id != voice.channel.id)

        if not joined and not left:
            return

        guild_settings = self.gm.setting_value(member.guild.id)
        if guild_settings.get('read_user_join_leave', False) is not True:
            return

        message = self._build_voice_state_message(member, joined, guild_settings)
        self._enqueue(member.guild, message, front=True)


def setup(bot):
    bot.add_cog(TextToSpeach(bot))
