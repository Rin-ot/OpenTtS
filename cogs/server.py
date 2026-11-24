#coding=utf-8
from discord.ui import Select, View, Button
from discord.commands import slash_command
from discord.ext import commands
import discord

from modules.guild import GuildManager

class SettingView(View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.gm = GuildManager()

    async def update_embed(self, interaction: discord.Interaction):
        text = self.gm.read(self.guild_id)
        e = discord.Embed(title="サーバー設定", description=text)
        await interaction.response.edit_message(embed=e, view=self)

    @discord.ui.select(
        placeholder="変更する設定を選択してください",
        options=[
            discord.SelectOption(label="接続/切断読み上げ", value="read_user_join_leave"),
            discord.SelectOption(label="添付ファイル読み上げ", value="read_attachment"),
            discord.SelectOption(label="VCのみ読み上げ", value="read_only_vc"),
        ]
    )
    async def select_callback(self, select: discord.ui.Select, interaction: discord.Interaction):
        self.selected_key = select.values[0]
        await self.update_embed(interaction)

    @discord.ui.button(label="有効/無効の切り替え", style=discord.ButtonStyle.primary)
    async def toggle_callback(self, button: discord.ui.Button, interaction: discord.Interaction):
        if not hasattr(self, 'selected_key'):
            await interaction.response.send_message("先に設定項目を選択してください。", ephemeral=True)
            return

        settings = self.gm.setting_value(self.guild_id)
        settings[self.selected_key] = not settings[self.selected_key]
        self.gm.write(self.guild_id, settings)
        await self.update_embed(interaction)

class ServerSettings(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @slash_command(name="setting", description="サーバーの設定を変更できます。")
    async def server_settings(self, ctx):
        e = discord.Embed(title="サーバー設定", description=SettingView(ctx.guild.id).gm.read(ctx.guild.id))
        view = SettingView(ctx.guild.id)
        e = discord.Embed(title="サーバー設定", description=view.gm.read(ctx.guild.id))
        await ctx.respond(embed=e, view=view)

def setup(bot):
    bot.add_cog(ServerSettings(bot))