"""話者情報の取得（cogs/users.py 向けの互換ラッパ）。

実体は modules/tts_api.py（非同期HTTP＋キャッシュ）。
戻り値の形式は従来どおり (status_code, data) を維持する。
"""
import os
import shutil

from modules import tts_api

_ojtalk_cache: tuple[int, dict] | None = None


async def voicevox_data():
    try:
        return (200, await tts_api.voicevox_speakers())
    except tts_api.TtsApiError as e:
        return (e.status, {})
    except Exception:
        return (503, {})


async def get_voicevox_speaker(style_id: int):
    name = await tts_api.voicevox_speaker_name(int(style_id))
    return name if name is not None else "Unknown"


async def coeiroink_data():
    try:
        return (200, await tts_api.coeiroink_speakers())
    except tts_api.TtsApiError as e:
        return (e.status, {})
    except Exception:
        return (503, {})


async def get_coeiroink_speaker(style_id: int):
    name = await tts_api.coeiroink_speaker_name(int(style_id))
    return name if name is not None else "Unknown"


async def ojtalk_data():
    """Open JTalk の利用可否と話者一覧。結果はキャッシュする。

    以前は呼ばれるたびに open_jtalk プロセスを起動して捨てていた。
    """
    global _ojtalk_cache
    if _ojtalk_cache is not None:
        return _ojtalk_cache

    if shutil.which("open_jtalk") is None or not os.path.isdir(
        "/usr/share/hts-voice/"
    ):
        _ojtalk_cache = (400, {})
        return _ojtalk_cache

    data = {}
    for chara in os.listdir("/usr/share/hts-voice/"):
        voices = []
        chara_dir = f"/usr/share/hts-voice/{chara}/"
        if os.path.isdir(chara_dir):
            for voice in os.listdir(chara_dir):
                if voice.endswith(".htsvoice"):
                    voices.append(voice)
        data[chara] = voices

    _ojtalk_cache = (200, data)
    return _ojtalk_cache


async def yukkuri_data():
    """ゆっくりエンジンの利用可否と声種一覧。(status, voices) を返す。"""
    try:
        if not await tts_api.yukkuri_available():
            return (503, {})
        return (200, await tts_api.yukkuri_voices())
    except tts_api.TtsApiError as e:
        return (e.status, {})
    except Exception:
        return (503, {})


async def get_yukkuri_speaker(voice_id: str):
    name = await tts_api.yukkuri_speaker_name(voice_id)
    return name if name is not None else "Unknown"
