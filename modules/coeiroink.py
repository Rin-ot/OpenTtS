"""COEIROINK の styleId -> speakerUuid 変換（互換ラッパ）。

実体は modules/tts_api.py（話者一覧はキャッシュされる）。
"""
from modules import tts_api


async def convert_speaker_id_to_uuid(speaker_id: int) -> str:
    return await tts_api.coeiroink_uuid(int(speaker_id))
