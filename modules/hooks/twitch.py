"""Twitch チャットの IRC アダプタ (匿名・読み取り専用)。

irc.chat.twitch.tv へ justinfan (匿名) で接続し、指定チャンネルの
PRIVMSG を HookEvent として流す。開発者アプリ・OAuth 認可は不要で、
任意の公開チャンネルを読み上げられる。

注意: 匿名ログインは Twitch の公式ドキュメントに明記された仕様では
ないため、将来塞がれる可能性がある。その場合は EventSub 方式の
アダプタに差し替える (基盤側は変更不要)。
"""
import asyncio
import random
import ssl

from .base import BaseAdapter, HookEvent
from .manager import normalize_target

IRC_HOST = "irc.chat.twitch.tv"
IRC_PORT = 6697  # SSL


def _parse_tags(raw: str) -> dict:
    tags = {}
    for part in raw.split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            tags[key] = value.replace("\\s", " ").replace("\\:", ";").replace("\\\\", "\\")
        else:
            tags[part] = ""
    return tags


def parse_privmsg(line: str) -> HookEvent | None:
    """IRC の1行を HookEvent に変換する (PRIVMSG 以外は None)。"""
    line = line.rstrip("\r\n")
    tags = {}
    rest = line
    if rest.startswith("@"):
        tag_part, _, rest = rest.partition(" ")
        tags = _parse_tags(tag_part[1:])

    # :nick!user@host PRIVMSG #channel :text
    parts = rest.split(" ", 3)
    if len(parts) < 4:
        return None
    prefix, command, channel, trailing = parts
    if command != "PRIVMSG":
        return None
    if not trailing.startswith(":"):
        return None
    text = trailing[1:]

    nick = prefix.lstrip(":").split("!", 1)[0]
    username = tags.get("display-name") or nick
    return HookEvent(
        source="twitch",
        target=channel.lstrip("#").lower(),
        username=username,
        text=text,
        event_id=tags.get("id", ""),
    )


class TwitchIrcAdapter(BaseAdapter):
    source = "twitch"

    def __init__(self, target: str, emit):
        super().__init__(normalize_target(target), emit)
        self._writer: asyncio.StreamWriter | None = None

    async def _send(self, writer: asyncio.StreamWriter, line: str):
        writer.write((line + "\r\n").encode("utf-8"))
        await writer.drain()

    async def _session(self):
        ctx = ssl.create_default_context()
        reader, writer = await asyncio.open_connection(IRC_HOST, IRC_PORT, ssl=ctx)
        self._writer = writer
        try:
            nick = f"justinfan{random.randint(10000, 99999)}"
            await self._send(writer, "PASS SCHMOOPIIE")
            await self._send(writer, f"NICK {nick}")
            await self._send(writer, "CAP REQ :twitch.tv/tags twitch.tv/commands")
            await self._send(writer, f"JOIN #{self.target}")
            print(f"[Hook][twitch] connected: #{self.target}", flush=True)

            while True:
                raw = await reader.readline()
                if not raw:
                    raise ConnectionError("irc closed")
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")

                if line.startswith("PING"):
                    await self._send(writer, "PONG :tmi.twitch.tv")
                    continue
                if " RECONNECT " in line or line.endswith(" RECONNECT"):
                    raise ConnectionError("server requested reconnect")

                event = parse_privmsg(line)
                if event is not None and event.target == self.target:
                    await self.emit(event)
        finally:
            self._writer = None
            try:
                writer.close()
            except Exception:
                pass

    async def run(self):
        attempt = 0
        while True:
            try:
                await self._session()
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[Hook][twitch] disconnected #{self.target}: {exc}", flush=True)
            attempt += 1
            await self.sleep_backoff(attempt)
