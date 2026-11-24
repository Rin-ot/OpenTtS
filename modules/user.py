import copy
import sqlite3, json

def bool_readable(value: bool):
    if value: return "有効"
    else: return "無効"

# ユーザ設定のメモリキャッシュ（user_id -> data dict）
# 読み上げのたびに SQLite 接続を開き直さないためのもの。
_data_cache: dict[int, dict] = {}

class UserManager():
    def __init__(self):
        self.default_dict = {
            "voice": "gTTS:0"
        }

    def is_registered(self, user_id: int) -> bool:
        if user_id in _data_cache:
            return True
        conn = sqlite3.connect("./users.db")
        cur = conn.cursor()

        cur.execute("SELECT data FROM user_settings WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        conn.close()
        return True if row else False

    def load(self, user_id: int) -> dict:
        if user_id in _data_cache:
            return _data_cache[user_id]

        conn = sqlite3.connect("./users.db")
        cur = conn.cursor()

        cur.execute("SELECT data FROM user_settings WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        conn.close()
        if row:
            settings = json.loads(row[0])
        else:
            settings = copy.deepcopy(self.default_dict)

        _data_cache[user_id] = settings
        return settings

    def voice_value(self, user_id: int) -> str:
        return self.load(user_id)['voice']

    def write(self, user_id: int, data: dict):
        conn = sqlite3.connect("./users.db")
        cur = conn.cursor()

        json_data = json.dumps(data)
        cur.execute("""
            INSERT INTO user_settings (user_id, data)
            VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET data=excluded.data
        """, (user_id, json_data))
        conn.commit()
        conn.close()
        _data_cache[user_id] = data
        return True

    def read(self, user_id: int) -> str:
        settings = self.load(user_id)

        value_text = ""
        for key in settings:
            match key:
                case "voice":
                    value_text += f"現在の音声: {settings[key]}\n"
                case _:
                    pass
        return value_text

    def update(self, user_id: int, updates: dict):
        current_data = self.load(user_id)
        current_data.update(updates)
        self.write(user_id, current_data)
        return True
