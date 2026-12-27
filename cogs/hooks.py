"""外部フック Cog: 登録管理とアダプタの常駐・配信。

アダプタは (source, target) 単位で1本だけ接続し、同じ対象を
購読している全ギルドへファンアウトする。読み上げへの投入は
TextToSpeach.enqueue_external 経由 (VC接続中のみ・キュー上限あり)。
"""
import asyncio
import re

import discord
from discord.commands import SlashCommandGroup, option
from discord.ext import commands

from modules.hooks.manager import HookGate, HookManager, normalize_target
from modules.hooks.twitch import TwitchIrcAdapter

ADAPTERS = {
    "twitch": TwitchIrcAdapter,
}

_VALID_VOICE_EXACT = {"gTTS:0"}
_VALID_VOICE_PREFIXES = ("voicevox:", "coeiroink:", "yukkuri:", "ojtalk:")


def _valid_voice(voice: str) -> bool:
    return voice in _VALID_VOICE_EXACT or voice.startswith(_VALID_VOICE_PREFIXES)


async def _registered_target_autocomplete(ctx: discord.AutocompleteContext):
    """登録済みフックの target を補完候補として返す。

    そのギルドの登録だけを対象にし、選択中の source と
    入力中の文字列で絞り込む (Discord の上限に合わせて最大25件)。
    """
    guild_id = ctx.interaction.guild_id if ctx.interaction else None
    if guild_id is None:
        return []
    source = (ctx.options or {}).get("source")
    value = (ctx.value or "").lower()
    results = []
    for binding in HookManager().list_for_guild(guild_id):
        if source and binding["source"] != source:
            continue
        if value and value not in binding["target"]:
            continue
        results.append(binding["target"])
    return results[:25]


class Hooks(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.manager = HookManager()
        self.gate = HookGate()
        # (source, target) -> {guild_id: binding}
        self._subscriptions: dict[tuple[str, str], dict[int, dict]] = {}
        # (source, target) -> adapter task
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._started = False

    # ----- アダプタ管理 -----

    def _subscribe(self, binding: dict):
        key = (binding["source"], binding["target"])
        subs = self._subscriptions.setdefault(key, {})
        subs[binding["guild_id"]] = binding

        task = self._tasks.get(key)
        if task is None or task.done():
            adapter_cls = ADAPTERS[binding["source"]]
            adapter = adapter_cls(binding["target"], self._make_emit(key))
            self._tasks[key] = asyncio.create_task(adapter.run())

    def _unsubscribe(self, guild_id: int, source: str, target: str):
        key = (source, target)
        subs = self._subscriptions.get(key)
        if subs is not None:
            subs.pop(guild_id, None)
            if subs:
                return
            del self._subscriptions[key]
        task = self._tasks.pop(key, None)
        if task is not None:
            task.cancel()

    def _make_emit(self, key: tuple[str, str]):
        async def emit(event):
            if not self.gate.accept(event):
                return
            subs = self._subscriptions.get(key)
            if not subs:
                return
            tts_cog = self.bot.get_cog("TextToSpeach")
            if tts_cog is None:
                return
            for binding in list(subs.values()):
                guild = self.bot.get_guild(binding["guild_id"])
                if guild is None:
                    continue
                tts_cog.enqueue_external(
                    guild,
                    username=event.username,
                    text=event.text,
                    voice=binding["voice"],
                    include_name=binding.get("read_name", True),
                )
        return emit

    @commands.Cog.listener()
    async def on_ready(self):
        if self._started:
            return
        self._started = True
        for binding in self.manager.list_enabled():
            if binding["source"] in ADAPTERS:
                self._subscribe(binding)

    def cog_unload(self):
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()
        self._subscriptions.clear()

    # ----- スラッシュコマンド -----

    hook = SlashCommandGroup("hook", "外部フック (Twitch等) の読み上げ連携を管理します")

    @hook.command(name="add", description="外部フックを登録します (例: Twitchチャンネルのコメント読み上げ)")
    @option("source", description="ソース", choices=["twitch"])
    @option("target", description="対象 (Twitchチャンネル名)", autocomplete=_registered_target_autocomplete)
    @option("voice", description="読み上げの声 (例: gTTS:0 / voicevox:1)。省略時は gTTS", required=False, default="gTTS:0")
    @option("read_name", description="発言者の名前も読み上げるか。省略時は読み上げる", required=False, default=True)
    async def hook_add(self, ctx, source: str, target: str, voice: str, read_name: bool):
        # Twitch のログイン名は英小文字・数字・アンダースコア 4〜25 文字。
        # 空白などが混ざった場合は正規化した上で検証し、不正なら弾く
        if source == "twitch" and not re.fullmatch(r"[a-z0-9_]{4,25}", normalize_target(target)):
            await ctx.respond(
                "対象チャンネルの形式が不正です。Twitch のチャンネル名 "
                "(英小文字・数字・アンダースコア、4〜25文字) だけを入力してください。",
                ephemeral=True)
            return
        if not _valid_voice(voice):
            await ctx.respond(
                "声の指定が不正です。`gTTS:0` / `voicevox:<id>` / `coeiroink:<id>` / "
                "`yukkuri:<id>` / `ojtalk:<name>` の形式で指定してください。",
                ephemeral=True)
            return
        binding = self.manager.add(ctx.guild.id, source, target, voice, read_name)
        self._subscribe(binding)
        name_text = "読み上げる" if read_name else "読み上げない"
        await ctx.respond(
            f"フックを登録しました: {source} / #{binding['target']} (声: {voice}、名前: {name_text})\n"
            "Bot がボイスチャンネルに接続している間、コメントを読み上げます。")

    @hook.command(name="name", description="発言者の名前の読み上げを切り替えます")
    @option("source", description="ソース", choices=["twitch"])
    @option("target", description="対象 (Twitchチャンネル名)", autocomplete=_registered_target_autocomplete)
    @option("enabled", description="名前を読み上げる場合は True、本文だけの場合は False")
    async def hook_name(self, ctx, source: str, target: str, enabled: bool):
        target = normalize_target(target)
        if not self.manager.set_read_name(ctx.guild.id, source, target, enabled):
            await ctx.respond("そのフックは登録されていません。", ephemeral=True)
            return
        # 購読中の binding にも即時反映する
        subs = self._subscriptions.get((source, target), {})
        if ctx.guild.id in subs:
            subs[ctx.guild.id]["read_name"] = enabled
        name_text = "読み上げる" if enabled else "読み上げない (本文のみ)"
        await ctx.respond(f"名前の読み上げを切り替えました: {source} / #{target} → {name_text}")

    @hook.command(name="remove", description="外部フックの登録を解除します")
    @option("source", description="ソース", choices=["twitch"])
    @option("target", description="対象 (Twitchチャンネル名)", autocomplete=_registered_target_autocomplete)
    async def hook_remove(self, ctx, source: str, target: str):
        target = normalize_target(target)
        if self.manager.remove(ctx.guild.id, source, target):
            self._unsubscribe(ctx.guild.id, source, target)
            await ctx.respond(f"フックを解除しました: {source} / #{target}")
        else:
            await ctx.respond("そのフックは登録されていません。", ephemeral=True)

    @hook.command(name="on", description="外部フックを有効にします")
    @option("source", description="ソース", choices=["twitch"])
    @option("target", description="対象 (Twitchチャンネル名)", autocomplete=_registered_target_autocomplete)
    async def hook_on(self, ctx, source: str, target: str):
        target = normalize_target(target)
        if not self.manager.set_enabled(ctx.guild.id, source, target, True):
            await ctx.respond("そのフックは登録されていません。", ephemeral=True)
            return
        for binding in self.manager.list_for_guild(ctx.guild.id):
            if binding["source"] == source and binding["target"] == target:
                self._subscribe(binding)
        await ctx.respond(f"フックを有効にしました: {source} / #{target}")

    @hook.command(name="off", description="外部フックを無効にします (登録は残ります)")
    @option("source", description="ソース", choices=["twitch"])
    @option("target", description="対象 (Twitchチャンネル名)", autocomplete=_registered_target_autocomplete)
    async def hook_off(self, ctx, source: str, target: str):
        target = normalize_target(target)
        if not self.manager.set_enabled(ctx.guild.id, source, target, False):
            await ctx.respond("そのフックは登録されていません。", ephemeral=True)
            return
        self._unsubscribe(ctx.guild.id, source, target)
        await ctx.respond(f"フックを無効にしました: {source} / #{target}")

    @hook.command(name="list", description="このサーバーの外部フック登録一覧を表示します")
    async def hook_list(self, ctx):
        bindings = self.manager.list_for_guild(ctx.guild.id)
        if not bindings:
            await ctx.respond("外部フックは登録されていません。`/hook add` で登録できます。",
                              ephemeral=True)
            return
        lines = []
        for b in bindings:
            state = "有効" if b["enabled"] else "無効"
            name_state = "名前あり" if b.get("read_name", True) else "名前なし"
            lines.append(f"- {b['source']} / #{b['target']} (声: {b['voice']}, {state}, {name_state})")
        embed = discord.Embed(
            title="外部フック登録一覧",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await ctx.respond(embed=embed)


def setup(bot):
    bot.add_cog(Hooks(bot))
