"""フック登録の永続化 (hooks.db) と流量制御 (HookGate)。

hooks.db のテーブルは初回アクセス時に自動作成する
(他の *.db と同様に Git 管理外)。
"""
import sqlite3
import time
from collections import OrderedDict

DB_PATH = "./hooks.db"

# チャット Bot としてよく使われるアカウント名 (小文字)。
# これらの発言は初期設定で読み上げ対象から外す。
DEFAULT_KNOWN_BOTS = {
    "nightbot", "streamelements", "streamlabs", "moobot", "fossabot",
    "wizebot", "soundalerts", "songlistbot", "kukubot", "sery_bot",
    "commanderroot", "anotherttvviewer", "creatisbot", "logviewer",
}


def normalize_target(target: str) -> str:
    # 先頭の #/@ を除き小文字化する。空白が混入した場合は最初の
    # トークンだけを対象とする (例: "jasper7se voice" -> "jasper7se")。
    # 空白を含むチャンネル名は Twitch 等の実サービスには存在しない。
    parts = target.strip().lstrip("#@").lower().split()
    return parts[0] if parts else ""


class HookManager:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._ensure_table()

    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_table(self):
        conn = self._connect()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS hook_bindings (
                guild_id  INTEGER NOT NULL,
                source    TEXT NOT NULL,
                target    TEXT NOT NULL,
                voice     TEXT NOT NULL DEFAULT 'gTTS:0',
                enabled   INTEGER NOT NULL DEFAULT 1,
                read_name INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (guild_id, source, target)
            )
        """)
        # 旧スキーマ (read_name 列が無い) からの移行
        cols = {row[1] for row in conn.execute("PRAGMA table_info(hook_bindings)")}
        if "read_name" not in cols:
            conn.execute(
                "ALTER TABLE hook_bindings ADD COLUMN read_name INTEGER NOT NULL DEFAULT 1")
        conn.commit()
        conn.close()

    def add(self, guild_id: int, source: str, target: str, voice: str = "gTTS:0",
            read_name: bool = True) -> dict:
        target = normalize_target(target)
        conn = self._connect()
        conn.execute("""
            INSERT INTO hook_bindings (guild_id, source, target, voice, enabled, read_name)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT(guild_id, source, target)
            DO UPDATE SET voice = excluded.voice, enabled = 1, read_name = excluded.read_name
        """, (guild_id, source, target, voice, 1 if read_name else 0))
        conn.commit()
        conn.close()
        return {"guild_id": guild_id, "source": source, "target": target,
                "voice": voice, "enabled": True, "read_name": bool(read_name)}

    def set_read_name(self, guild_id: int, source: str, target: str, read_name: bool) -> bool:
        target = normalize_target(target)
        conn = self._connect()
        cur = conn.execute(
            "UPDATE hook_bindings SET read_name = ? WHERE guild_id = ? AND source = ? AND target = ?",
            (1 if read_name else 0, guild_id, source, target))
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def remove(self, guild_id: int, source: str, target: str) -> bool:
        target = normalize_target(target)
        conn = self._connect()
        cur = conn.execute(
            "DELETE FROM hook_bindings WHERE guild_id = ? AND source = ? AND target = ?",
            (guild_id, source, target))
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def set_enabled(self, guild_id: int, source: str, target: str, enabled: bool) -> bool:
        target = normalize_target(target)
        conn = self._connect()
        cur = conn.execute(
            "UPDATE hook_bindings SET enabled = ? WHERE guild_id = ? AND source = ? AND target = ?",
            (1 if enabled else 0, guild_id, source, target))
        conn.commit()
        conn.close()
        return cur.rowcount > 0

    def _rows(self, where: str, params: tuple) -> list[dict]:
        conn = self._connect()
        rows = conn.execute(
            f"SELECT guild_id, source, target, voice, enabled, read_name FROM hook_bindings {where}",
            params).fetchall()
        conn.close()
        return [{"guild_id": r["guild_id"], "source": r["source"], "target": r["target"],
                 "voice": r["voice"], "enabled": bool(r["enabled"]),
                 "read_name": bool(r["read_name"])} for r in rows]

    def list_for_guild(self, guild_id: int) -> list[dict]:
        return self._rows("WHERE guild_id = ? ORDER BY source, target", (guild_id,))

    def list_enabled(self) -> list[dict]:
        return self._rows("WHERE enabled = 1 ORDER BY guild_id, source, target", ())


class HookGate:
    """フックイベントの流量制御とフィルタ。

    - 空文字 / コマンド (! 始まり、/ 始まり) は落とす
    - 既知の Bot アカウントと、ソース側で Bot と分かる発言は落とす
    - 同一イベントIDの重複は落とす (再接続時の再送対策)
    - 同一ユーザーの連投はクールダウン中は落とす
    """

    def __init__(self, cooldown_sec: float = 3.0, dedup_size: int = 512,
                 known_bots: set | None = None):
        self.cooldown_sec = cooldown_sec
        self.dedup_size = dedup_size
        self.known_bots = known_bots if known_bots is not None else set(DEFAULT_KNOWN_BOTS)
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        self._last_by_user: dict[str, float] = {}

    def accept(self, event, now: float | None = None) -> bool:
        if now is None:
            now = time.monotonic()

        text = (event.text or "").strip()
        if not text:
            return False
        if text.startswith("!") or text.startswith("/"):
            return False
        if event.is_bot:
            return False
        username_key = (event.username or "").strip().lower()
        if username_key in self.known_bots:
            return False

        if event.event_id:
            if event.event_id in self._seen_ids:
                return False
            self._seen_ids[event.event_id] = None
            while len(self._seen_ids) > self.dedup_size:
                self._seen_ids.popitem(last=False)

        user_scope = f"{event.source}:{event.target}:{username_key}"
        last = self._last_by_user.get(user_scope)
        if last is not None and now - last < self.cooldown_sec:
            return False
        self._last_by_user[user_scope] = now
        return True
