import sqlite3

# VC <-> テキストチャンネルの対応キャッシュ（voice_id -> text_id）
# メッセージのたびに SQLite 接続を開き直さないためのもの。
_text_cache: dict[int, int] = {}

class ChannelManager():
    def __init__(self):
        return

    def register_voices(self, voice_id: int, text_id: int):
        conn = sqlite3.connect(f"./voices.db")
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO voices (voice, text)
            VALUES (?, ?)
            ON CONFLICT(voice) DO UPDATE SET text = excluded.text
        """, (voice_id, text_id))
        conn.commit()
        conn.close()
        _text_cache[voice_id] = text_id
        return True

    def get_text_id(self, voice_id: int):
        if voice_id in _text_cache:
            return _text_cache[voice_id]
        conn = sqlite3.connect(f"./voices.db")
        cur = conn.cursor()
        cur.execute("SELECT text FROM voices WHERE voice = ?", (voice_id,))
        row = cur.fetchone()
        conn.close()
        text_id = row[0] if row else None
        if text_id is not None:
            _text_cache[voice_id] = text_id
        return text_id

    def get_voice_id(self, text_id: int):
        conn = sqlite3.connect(f"./voices.db")
        cur = conn.cursor()
        cur.execute("SELECT voice FROM voices WHERE text = ?", (text_id,))
        row = cur.fetchone()
        conn.close()
        return row[0] if row else None

    def delete_voice(self, voice_id: int):
        conn = sqlite3.connect(f"./voices.db")
        cur = conn.cursor()
        cur.execute("DELETE FROM voices WHERE voice = ?", (voice_id,))
        conn.commit()
        conn.close()
        _text_cache.pop(voice_id, None)
        return True
