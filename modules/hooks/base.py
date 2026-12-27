"""フックイベントの共通形式とアダプタ基底クラス。

新しい外部サービスを足すときは、BaseAdapter を継承して
run() の中でイベントが来るたびに emit(HookEvent(...)) を呼ぶだけでよい。
登録管理・流量制御・読み上げキューへの投入は基盤側 (cogs/hooks.py) が行う。
"""
import asyncio
from dataclasses import dataclass, field


@dataclass
class HookEvent:
    source: str            # 例: "twitch"
    target: str            # 例: Twitch チャンネル名 (小文字)
    username: str          # 発言者名 (表示名)
    text: str              # 本文
    event_id: str = ""     # ソース側の一意ID (重複排除用、無ければ空)
    is_bot: bool = False   # ソース側で Bot と分かる場合に True
    extra: dict = field(default_factory=dict)


class BaseAdapter:
    """外部ソース1件 (対象1つ) を担当するアダプタ。

    run() は接続が切れるたびに内部で再接続を繰り返し、
    タスクがキャンセルされるまで戻らないこと。
    """

    source = "base"

    def __init__(self, target: str, emit):
        # emit: async callable(HookEvent) -> None
        self.target = target
        self._emit = emit

    async def emit(self, event: HookEvent):
        await self._emit(event)

    async def run(self):
        raise NotImplementedError

    @staticmethod
    async def sleep_backoff(attempt: int, base: float = 5.0, cap: float = 60.0):
        """再接続の指数バックオフ (attempt は 0 始まり)。"""
        await asyncio.sleep(min(cap, base * (2 ** min(attempt, 4))))
