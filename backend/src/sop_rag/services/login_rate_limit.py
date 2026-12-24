import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from sop_rag.domain.login_rate_limit import Window, admit, is_expired

PERIOD_SECONDS = 60
# 同時記住的來源位址上限：一個位址最多佔約 200 bytes，10 萬個約 20MB。
# 超過時先丟最舊的視窗（那個位址等於提早重算），不讓大量不同位址把記憶體塞滿
MAX_TRACKED_ADDRESSES = 100_000


class LoginRateLimiter:
    """每個來源位址目前的視窗，整個行程共用一個。

    同步路由跑在執行緒池，同一時間可能有好幾個請求來讀改寫同一個位址，所以整段上鎖。
    OrderedDict 依「視窗開始的時間」排序（新開的視窗一律移到最後），過期的一定在最前面：
    每次只要從前面丟到第一個沒過期的為止，不必整張表掃一遍。

    不用一般的 dict：從 dict 頭上刪資料，CPython 只把那一格標成空位，下一次 next(iter(d))
    要從頭跳過所有空位，連續刪 n 筆變成 O(n²)（10 萬筆實測十幾秒，而且全程拿著鎖）。
    OrderedDict 的 popitem(last=False) 與 move_to_end 都是 O(1)。
    """

    def __init__(
        self,
        *,
        limit: int,
        period: float = PERIOD_SECONDS,
        max_tracked: int = MAX_TRACKED_ADDRESSES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._period = period
        self._max_tracked = max_tracked
        self._clock = clock
        self._windows: OrderedDict[str, Window] = OrderedDict()
        self._lock = threading.Lock()

    def admit(self, address: str) -> int | None:
        """記一次請求；放行回 None，擋下回要等幾秒。"""
        with self._lock:
            now = self._clock()
            self._forget_expired(now)
            current = self._windows.get(address)
            admission = admit(window=current, now=now, limit=self._limit, period=self._period)
            self._windows[address] = admission.window
            if current is None or admission.window.started_at != current.started_at:
                self._windows.move_to_end(address)
            if len(self._windows) > self._max_tracked:
                self._windows.popitem(last=False)
            return admission.retry_after

    def tracked_count(self) -> int:
        with self._lock:
            return len(self._windows)

    def _forget_expired(self, now: float) -> None:
        while self._windows:
            oldest, window = next(iter(self._windows.items()))
            if not is_expired(window=window, now=now, period=self._period):
                return
            self._windows.popitem(last=False)
