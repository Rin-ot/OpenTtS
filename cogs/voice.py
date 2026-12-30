from discord.ext import commands
from discord.commands import slash_command, SlashCommandGroup
from discord.ui import View, Button
import discord, os, traceback
from gtts import gTTS

from dotenv import load_dotenv
load_dotenv()

# Local Module
from modules.channels import ChannelManager
from modules.connect import connect_sound
from modules.guild import GuildManager

class Voice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.error_channel = int(os.getenv("ERROR_CHANNEL"))
        self.gm = GuildManager()

    async def vc_connect(self, ctx, value = None, force: bool = False):
        if value is None:
            if ctx.author.voice is None:
                e = discord.Embed(
                    title = "エラー", 
                    description = f"ボイスチャンネルに接続してから実行してください。",
                    color = 0xfa0909
                )
                await ctx.respond(embed = e, ephemeral = True)
                return

            voice_channel = ctx.author.voice.channel
            voice = discord.utils.get(self.bot.voice_clients, guild = ctx.guild)
            if voice is not None:
                if force:
                    try:
                        cm = ChannelManager()
                        cm.register_voices(voice_channel.id, ctx.channel.id)
                        voice = await voice_channel.connect()
                        e = discord.Embed(
                            title = "接続完了", 
                            description = f"ボイスチャンネルに接続しました。\n接続チャンネル: {voice_channel.mention}",
                            color = 0x3bd37b
                        )
                        await ctx.respond(embed = e)
                        await connect_sound(ctx.guild.id, voice)
                    except:
                        e = discord.Embed(
                            title = "エラー", 
                            description = f"ボイスチャンネルに接続できませんでした。", 
                            color = 0xfa0909
                        )
                        await ctx.respond(embed = e, ephemeral = True)

                        ve = discord.Embed(
                            title = "エラー: 接続失敗", 
                            description = f"```py\n{traceback.format_exc()}\n```",
                            color = 0xfa0909
                        )
                        channel = self.bot.get_channel(self.error_channel)
                        await channel.send(embed = ve)
                        return
                        
                else:
                    e = discord.Embed(
                        title = "エラー", 
                        description = f"既に別のVCに接続しています！", 
                        color = 0xfa0909
                    )
                    await ctx.respond(embed = e, ephemeral = True)
                    return
            else:
                try:
                    cm = ChannelManager()
                    cm.register_voices(voice_channel.id, ctx.channel.id)
                    voice = await voice_channel.connect()
                    e = discord.Embed(
                        title = "接続完了", 
                        description = f"ボイスチャンネルに接続しました。\n接続チャンネル: {voice_channel.mention}",
                        color = 0x3bd37b
                    )
                    await ctx.respond(embed = e)
                    await connect_sound(ctx.guild.id, voice)
                except:
                    e = discord.Embed(
                        title = "エラー", 
                        description = f"ボイスチャンネルに接続できませんでした。", 
                        color = 0xfa0909
                    )
                    await ctx.respond(embed = e, ephemeral = True)

                    ve = discord.Embed(
                        title = "エラー: 接続失敗", 
                        description = f"```py\n{traceback.format_exc()}\n```",
                        color = 0xfa0909
                    )
                    channel = self.bot.get_channel(self.error_channel)
                    await channel.send(embed = ve)
                    return

        elif value == "message":
            if ctx.author.voice is None: return

            voice_channel = ctx.author.voice.channel
            voice = discord.utils.get(self.bot.voice_clients, guild = ctx.guild)
            if voice is not None: return
            else:
                try:
                    cm = ChannelManager()
                    cm.register_voices(voice_channel.id, ctx.channel.id)
                    voice = await voice_channel.connect()
                    e = discord.Embed(
                        title = "接続完了", 
                        description = f"ボイスチャンネルに接続しました。\n接続チャンネル: {voice_channel.mention}",
                        color = 0x3bd37b
                    )
                    await ctx.reply(embed = e)
                    await connect_sound(ctx.guild.id, voice)
                except:
                    ve = discord.Embed(
                        title = "エラー: 接続失敗", 
                        description = f"```py\n{traceback.format_exc()}\n```",
                        color = 0xfa0909
                    )
                    channel = self.bot.get_channel(self.error_channel)
                    await channel.send(embed = ve) 
                    return

    # ----- 自動接続 -----

    def _auto_connect_setting(self, guild_id: int) -> dict:
        settings = self.gm.setting_value(guild_id)
        ac = settings.get("auto_connect")
        if not isinstance(ac, dict):
            ac = {"enable": False, "voice_channel": None, "text_channel": None}
        return ac

    async def try_auto_connect(self, message) -> bool:
        """自動接続の条件を満たせば接続し、接続できたら True を返す。

        条件: 設定が有効 / Bot が未接続 / 登録テキストチャンネルへの投稿 /
        投稿者本人が登録ボイスチャンネルにいること (空のVCへ入らないため)。
        接続処理は既存の vc_connect (message モード) を使う。
        """
        if message.guild is None or message.author.bot:
            return False
        if discord.utils.get(self.bot.voice_clients, guild=message.guild) is not None:
            return False

        ac = self._auto_connect_setting(message.guild.id)
        if ac.get("enable") is not True:
            return False
        if message.channel is None or message.channel.id != ac.get("text_channel"):
            return False
        author_voice = getattr(message.author, "voice", None)
        if author_voice is None or author_voice.channel is None:
            return False
        if author_voice.channel.id != ac.get("voice_channel"):
            return False

        await self.vc_connect(message, "message")
        return discord.utils.get(self.bot.voice_clients, guild=message.guild) is not None

    autoconnect = SlashCommandGroup(
        "autoconnect",
        "自動接続の設定 (登録したテキストチャンネルへの投稿で自動でボイスチャンネルに接続)",
    )

    @autoconnect.command(name="on", description="自動接続を有効にします (実行したテキストチャンネルと、今いるボイスチャンネルを登録)")
    async def autoconnect_on(self, ctx):
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            e = discord.Embed(
                title="エラー",
                description="ボイスチャンネルに接続してから実行してください。",
                color=0xfa0909,
            )
            await ctx.respond(embed=e, ephemeral=True)
            return

        settings = self.gm.setting_value(ctx.guild.id)
        settings["auto_connect"] = {
            "enable": True,
            "voice_channel": ctx.author.voice.channel.id,
            "text_channel": ctx.channel.id,
        }
        self.gm.write(ctx.guild.id, settings)

        e = discord.Embed(
            title="自動接続: 有効",
            description=(
                f"テキストチャンネル: {ctx.channel.mention}\n"
                f"ボイスチャンネル: {ctx.author.voice.channel.mention}\n"
                "このテキストチャンネルへの投稿で、投稿者が上のボイスチャンネルにいる場合に自動で接続します。"
            ),
            color=0x3bd37b,
        )
        await ctx.respond(embed=e)

    @autoconnect.command(name="off", description="自動接続を無効にします")
    async def autoconnect_off(self, ctx):
        settings = self.gm.setting_value(ctx.guild.id)
        ac = self._auto_connect_setting(ctx.guild.id)
        ac["enable"] = False
        settings["auto_connect"] = ac
        self.gm.write(ctx.guild.id, settings)

        e = discord.Embed(
            title="自動接続: 無効",
            description="自動接続を無効にしました。登録したチャンネルのペアは保持されます。",
            color=0x3bd37b,
        )
        await ctx.respond(embed=e)

    async def vc_disconnect(self, ctx):
        voice = discord.utils.get(self.bot.voice_clients, guild = ctx.guild)
        if voice is None:
            e = discord.Embed(
                title = "エラー", 
                description = f"ボイスチャンネルに接続していません！", 
                color = 0xfa0909
            )
            await ctx.respond(embed = e, ephemeral = True)
        else:
            await voice.disconnect()
            e = discord.Embed(
                title = "切断完了",
                description = f"ボイスチャンネルから切断しました。",
                color = 0x3bd37b
            )
            await ctx.respond(embed = e)
            cm = ChannelManager()
            cm.delete_voice(voice.channel.id)

    @slash_command(name = "vc", description = "OpenTtSを実行します。")
    async def vc(self, ctx):
        await ctx.defer()
        voice = discord.utils.get(self.bot.voice_clients, guild = ctx.guild)
        if voice is None:
            await self.vc_connect(ctx)
        else:
            await self.vc_disconnect(ctx)

    @slash_command(name = f"force-join", description = f"ボイスチャンネルに強制的に接続します。")
    async def force_join(self, ctx):
        try:
            await self.vc_connect(ctx, force = True)
        except:
            e = discord.Embed(
                title = "エラー: 接続失敗",
                description = f"エラーが発生しました。\n※何度もこのエラーが発生する場合、運営にお問い合わせください。", 
                color = 0xfa0909
            )
            await ctx.respond(embed = e)

            _er = discord.Embed(
                title = "エラー: 強制接続失敗", 
                description = f"ユーザ: 強制接続に失敗しました。", 
                color = 0xfa0909
            )
            _er.add_field(
                name = f"エラー内容", 
                value = f"```py\n{traceback.format_exc()}\n```"
            )
            _er.add_field(
                name = f"発生したサーバー", 
                value = f"名前: `{ctx.guild.name}`\nID: `{ctx.guild.id}`\nチャンネル権限: {ctx.channel.permissions_for(ctx.guild.me)}"
            )
            error_channel = self.bot.get_channel(self.error_channel)
            await error_channel.send(embed = _er)

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot:
            return

        if message.content == "読み上げ開始":
            voice = discord.utils.get(self.bot.voice_clients, guild = message.guild)
            if voice is None:
                await self.vc_connect(message, "message")

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.id == self.bot.user.id: return

        elif before.channel is None: return

        elif after.channel is None: 
            cm = ChannelManager()
            ch = cm.get_text_id(before.channel.id)
            if ch is not None:
                if len(before.channel.members) == 1:
                    try:
                        channel = self.bot.get_channel(ch)
                        e = discord.Embed(
                            title = "読み上げ終了", 
                            description = f"通話からユーザーがいなくなったため、自動で読み上げを終了しました。", 
                            color = 0x3bd37b
                        )
                        await channel.send(embed = e)
                    except:
                        pass
                    voice = discord.utils.get(self.bot.voice_clients, guild = member.guild)
                    await voice.disconnect()

                    cm.delete_voice(before.channel.id)

def setup(bot):
    bot.add_cog(Voice(bot))