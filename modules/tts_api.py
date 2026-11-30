"""TTSエンジンへの非同期HTTPアクセスと話者情報キャッシュ。

以前は各所から同期 requests を直接呼んでいたため、合成や話者一覧の
取得のたびにイベントループ全体が止まっていた。ここに集約し、
aiohttp + タイムアウト + TTLキャッシュで扱う。
"""
import asyncio
import json
import time

import aiohttp

with open("./tts_uri.json", "r") as f:
    URIS = json.load(f)

VOICEVOX_URI = URIS["VOICEVOX"].rstrip("/")
COEIROINK_URI = URIS["COEIROINK"].rstrip("/")
YUKKURI_URI = URIS.get("YUKKURI", "http://127.0.0.1:50121").rstrip("/")

_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=5)
_SPEAKERS_TTL = 600  # 話者一覧のキャッシュ秒数

_session: aiohttp.ClientSession | None = None
_speakers_cache: dict[str, tuple[float, list]] = {}


class TtsApiError(Exception):
    """TTSエンジンがエラーを返したときに送出する。"""

    def __init__(self, status: int, body: str):
        super().__init__(f"TTS API error: {status}")
        self.status = status
        self.body = body


def _get_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=_TIMEOUT)
    return _session


async def _get_json(url: str):
    session = _get_session()
    async with session.get(url) as resp:
        body = await resp.text()
        if resp.status != 200:
            raise TtsApiError(resp.status, body)
        return json.loads(body)


async def _get_speakers(key: str, url: str) -> list:
    now = time.monotonic()
    cached = _speakers_cache.get(key)
    if cached is not None and now - cached[0] < _SPEAKERS_TTL:
        return cached[1]
    data = await _get_json(url)
    _speakers_cache[key] = (now, data)
    return data


# ----- 話者一覧・名前解決 -----

async def voicevox_speakers() -> list:
    return await _get_speakers("voicevox", f"{VOICEVOX_URI}/speakers")


async def coeiroink_speakers() -> list:
    return await _get_speakers(
        "coeiroink", f"{COEIROINK_URI}/v1/speakers_path_variant"
    )


async def voicevox_speaker_name(style_id: int) -> str | None:
    for chara in await voicevox_speakers():
        for style in chara["styles"]:
            if style["id"] == int(style_id):
                return f"{chara['name']} - {style['name']}"
    return None


async def coeiroink_speaker_name(style_id: int) -> str | None:
    for chara in await coeiroink_speakers():
        for style in chara["styles"]:
            if style["styleId"] == int(style_id):
                return f"{chara['speakerName']} - {style['styleName']}"
    return None


async def coeiroink_uuid(style_id: int) -> str:
    for chara in await coeiroink_speakers():
        for style in chara["styles"]:
            if style["styleId"] == int(style_id):
                return chara["speakerUuid"]
    raise LookupError(f"COEIROINK styleId not found: {style_id}")


# ----- 音声合成 -----

async def voicevox_synthesize(text: str, speaker_id) -> bytes:
    session = _get_session()
    headers = {"Content-Type": "application/json"}

    async with session.post(
        f"{VOICEVOX_URI}/audio_query",
        params={"text": text, "speaker": str(speaker_id)},
        headers=headers,
    ) as resp:
        body = await resp.text()
        if resp.status != 200:
            raise TtsApiError(resp.status, body)
        audio_query = json.loads(body)

    async with session.post(
        f"{VOICEVOX_URI}/synthesis",
        params={"speaker": str(speaker_id)},
        headers=headers,
        json=audio_query,
    ) as resp:
        body = await resp.read()
        if resp.status != 200:
            raise TtsApiError(resp.status, body.decode("utf-8", "replace"))
        return body


async def coeiroink_synthesize(text: str, style_id: int) -> bytes:
    speaker_uuid = await coeiroink_uuid(int(style_id))
    query = {
        "speakerUuid": speaker_uuid,
        "styleId": int(style_id),
        "text": text,
        "speedScale": 1.0,
        "volumeScale": 1.0,
        "prosodyDetail": [],
        "pitchScale": 0.0,
        "intonationScale": 1.0,
        "prePhonemeLength": 0.1,
        "postPhonemeLength": 0.5,
        "outputSamplingRate": 24000,
    }
    session = _get_session()
    async with session.post(
        f"{COEIROINK_URI}/v1/synthesis",
        headers={"Content-Type": "application/json"},
        json=query,
    ) as resp:
        body = await resp.read()
        if resp.status != 200:
            raise TtsApiError(resp.status, body.decode("utf-8", "replace"))
        return body


# ----- ゆっくり (AquesTalk1) -----

async def yukkuri_voices() -> list:
    return await _get_speakers("yukkuri", f"{YUKKURI_URI}/v1/voices")


async def yukkuri_available() -> bool:
    data = await _get_json(f"{YUKKURI_URI}/health")
    return bool(data.get("engine", {}).get("available"))


async def yukkuri_speaker_name(voice_id: str) -> str | None:
    for v in await yukkuri_voices():
        if v["id"] == voice_id:
            return v["name"]
    return None


async def yukkuri_synthesize(text: str, voice_id: str) -> bytes:
    session = _get_session()
    async with session.post(
        f"{YUKKURI_URI}/v1/tts",
        headers={"Content-Type": "application/json"},
        json={"text": text, "voice": voice_id},
    ) as resp:
        body = await resp.read()
        if resp.status != 200:
            raise TtsApiError(resp.status, body.decode("utf-8", "replace"))
        return body
