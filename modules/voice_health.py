"""音声接続の健全性まわり。

背景（2026-12-13 調査）:
py-cord 2.8.1 の VoiceClient._remove_ssrc にバグがある。受信（録音）を
開始していない VoiceClient では _reader が MISSING センチネルのままなのに、
_remove_ssrc はガードなしで self._reader.speaking_timer を触る。
そのため「発話したことのあるユーザーが VC から切断」するたびに
AttributeError で voice-ws-poller タスク（音声 WebSocket の受信ループ）が
死ぬ。poller が死ぬと音声 WebSocket のハートビートもイベント処理も止まり、
Bot は VC に居座ったまま is_connected() は True を返し続けるが、
以降の再生は誰にも届かなくなる。長時間の通話ほど「誰かが発話して抜ける」
確率が上がるため、時間が経つほど読み上げが止まる症状になっていた
（本番ログでも同例外が 2026-11-30〜12-13 に繰り返し記録されている）。

対策は2層:
1. _remove_ssrc へのモンキーパッチ（真因の修正）
2. ウォッチドッグ: poller の死など音声 WS の異常を検知したら、
   クライアントを VC から切断せず、音声 WebSocket だけを張り直す
   （soft_disconnect + connect。メインの Gateway 接続と VC 在籍は維持）
"""

import asyncio
import time

import discord
from discord.voice.client import VoiceClient


def patch_remove_ssrc():
    """_reader が無い場合でも落ちないよう _remove_ssrc を差し替える（冪等）。"""
    if getattr(VoiceClient._remove_ssrc, "_opentts_patched", False):
        return

    def _remove_ssrc(self, *, user_id: int) -> None:
        ssrc = self._id_to_ssrc.pop(user_id, None)
        if ssrc:
            reader = getattr(self, "_reader", None)
            # MISSING センチネルは falsy。受信中のときだけ speaking_timer を触る
            if reader:
                reader.speaking_timer.drop_ssrc(ssrc)
            self._ssrc_to_id.pop(ssrc, None)

    _remove_ssrc._opentts_patched = True  # type: ignore[attr-defined]
    VoiceClient._remove_ssrc = _remove_ssrc  # type: ignore[method-assign]


def dead_reason(voice) -> str | None:
    """音声 WebSocket が死んでいる兆候があれば理由を返す。正常なら None。

    ライブラリ自身の再接続処理中（poller タスクが生きて再接続を試行中）は
    異常扱いしない。
    """
    if getattr(voice, "channel", None) is None:
        return None
    conn = getattr(voice, "_connection", None)
    if conn is None:
        return None

    runner = getattr(conn, "_runner", None)
    if runner is not None and runner.done():
        if runner.cancelled():
            return "voice-ws-poller がキャンセルされた"
        exc = runner.exception()
        if exc is not None:
            return f"voice-ws-poller が例外で終了: {exc!r}"
        return "voice-ws-poller が終了した"

    if voice.is_connected():
        ws = getattr(conn, "ws", None)
        if not ws:
            return "音声 WebSocket が存在しない"
        inner = getattr(ws, "ws", None)  # aiohttp の実ソケット
        if inner is not None and getattr(inner, "closed", False):
            return "音声 WebSocket が閉じている"
    return None


async def restart_voice_websocket(voice, *, timeout: float = 60.0) -> None:
    """VC からクライアントを切断せず、音声 WebSocket だけを張り直す。

    VoiceConnectionState.soft_disconnect はメイン Gateway へ退出を送らない
    （change_voice_state(channel=None) をしない）ため、Bot は同じ VC に
    居座ったまま音声側のハンドシェイクだけをやり直せる。
    失敗時はライブラリ側の後片付けで切断されることがあるので、
    呼び出し側でフォールバック（通常の再接続）を用意すること。
    """
    from discord.voice.state import ConnectionFlowState

    conn = voice._connection
    if voice.channel is None:
        raise RuntimeError("voice channel is None")

    try:
        voice.stop()
    except Exception:
        pass

    state = conn.self_voice_state
    self_deaf = bool(state.self_deaf) if state is not None else False
    self_mute = bool(state.self_mute) if state is not None else False

    await conn.soft_disconnect(
        with_state=ConnectionFlowState.set_guild_voice_state
    )
    await conn.connect(
        reconnect=True,
        timeout=timeout,
        self_deaf=self_deaf,
        self_mute=self_mute,
        resume=False,
    )
    if not voice.is_connected():
        raise RuntimeError("voice websocket reconnect did not reach connected state")


class VoiceWatchdog:
    """音声 WebSocket の死活を定期チェックし、死んでいたら張り直す。

    - 誤検知で再生中の接続を壊さないよう、異常を2回連続で観測してから動く
    - 張り直し後はクールダウンを置く
    - 人が誰もいない VC のゾンビ接続は張り直さず切断して掃除する
    """

    def __init__(self, bot, *, interval: float = 30.0, confirm_checks: int = 2,
                 cooldown: float = 300.0, on_event=None):
        self.bot = bot
        self.interval = interval
        self.confirm_checks = confirm_checks
        self.cooldown = cooldown
        self.on_event = on_event  # async callable(title, description)
        self._suspect: dict[int, int] = {}
        self._cooldown_until: dict[int, float] = {}

    async def _notify(self, title: str, description: str):
        print(f"[VoiceHealth] {title}: {description}", flush=True)
        if self.on_event is not None:
            try:
                await self.on_event(title, description)
            except Exception:
                pass

    async def run(self):
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.check_all()
            except Exception:
                import traceback
                print(f"[VoiceHealth] check failed: {traceback.format_exc()}",
                      flush=True)

    async def check_all(self):
        now = time.monotonic()
        for voice in list(self.bot.voice_clients):
            guild = voice.guild
            if guild is None or voice.channel is None:
                continue
            reason = dead_reason(voice)
            if reason is None:
                self._suspect.pop(guild.id, None)
                continue
            if now < self._cooldown_until.get(guild.id, 0):
                continue

            count = self._suspect.get(guild.id, 0) + 1
            self._suspect[guild.id] = count
            if count < self.confirm_checks:
                continue
            self._suspect.pop(guild.id, None)
            self._cooldown_until[guild.id] = now + self.cooldown
            await self._recover(voice, reason)

    async def _recover(self, voice, reason: str):
        guild = voice.guild
        channel = voice.channel
        humans = [m for m in channel.members if not m.bot]

        if not humans:
            # 誰もいない VC に居座るゾンビ接続は掃除する
            await self._notify(
                "音声接続の掃除",
                f"guild={guild.id} channel={channel.id} 理由: {reason}。"
                "参加者がいないため切断しました",
            )
            try:
                await voice.disconnect(force=True)
            except Exception:
                pass
            try:
                from modules.channels import ChannelManager
                ChannelManager().delete_voice(channel.id)
            except Exception:
                pass
            return

        await self._notify(
            "音声WebSocketの再接続",
            f"guild={guild.id} channel={channel.id} 理由: {reason}。"
            "VCから切断せず音声WebSocketのみ張り直します",
        )
        try:
            await restart_voice_websocket(voice)
        except Exception as exc:
            # WSのみの張り直しが失敗した場合は最後の手段として通常の再接続
            await self._notify(
                "音声WebSocket張り直し失敗・通常再接続",
                f"guild={guild.id} 理由: {exc!r}",
            )
            current = discord.utils.get(self.bot.voice_clients, guild=guild)
            try:
                if current is not None:
                    await current.disconnect(force=True)
                await channel.connect(timeout=60.0, reconnect=True)
            except Exception as exc2:
                await self._notify(
                    "音声再接続の失敗",
                    f"guild={guild.id} 理由: {exc2!r}。"
                    "/vc での再接続が必要です",
                )
            return

        await self._notify(
            "音声WebSocketの再接続完了",
            f"guild={guild.id} channel={channel.id} 接続が回復しました",
        )
