import asyncio
import os

import discord
from gtts import gTTS

# 接続時の固定フレーズは一度だけ生成して使い回す
# （以前は接続のたびに gTTS で生成し、wav 変換までしていた）
CONNECT_SOUND_PATH = "./tts/connect.mp3"


def _ensure_connect_sound():
    if not os.path.isfile(CONNECT_SOUND_PATH):
        tts = gTTS("接続しました。", lang='ja', slow=False)
        tts.save(CONNECT_SOUND_PATH)


async def connect_sound(guild_id: int, voice: discord.VoiceClient):
    await asyncio.to_thread(_ensure_connect_sound)
    audio = discord.FFmpegPCMAudio(CONNECT_SOUND_PATH, options="-loglevel error")
    voice.play(audio)
