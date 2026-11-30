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
    # 読み上げ再生中に重ねて play() すると "Already playing audio" で
    # 例外になるため、少し待って、それでも再生中なら接続音は諦める
    for _ in range(50):
        if not voice.is_playing():
            break
        await asyncio.sleep(0.1)
    else:
        return
    audio = discord.FFmpegPCMAudio(CONNECT_SOUND_PATH, options="-loglevel error")
    try:
        voice.play(audio)
    except discord.ClientException:
        pass
