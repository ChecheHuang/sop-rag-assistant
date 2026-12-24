"""從 Microsoft 的 JWKS 端點取得驗證 ID token 簽章用的公鑰。"""

import threading
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import jwt
from jwt import PyJWKClient, PyJWKClientConnectionError, PyJWKClientError, PyJWKSetError

# 整組公鑰用一小時；Microsoft 換金鑰時會先公布新的，token 帶了沒見過的 kid 才提早重抓
MAX_AGE_SECONDS = 60 * 60
# 兩次「嘗試」重抓至少隔這麼久，不論上一次成功或失敗
REFRESH_COOLDOWN_SECONDS = 30
TIMEOUT_SECONDS = 5


class JwksCache:
    """公鑰快取，重抓有節流。

    不直接用 PyJWKClient 的快取：它的冷卻只在「抓成功」後才開始算，Microsoft 連不上時，
    每個帶亂填 kid 的請求都會重抓一次，而且在鎖裡排隊；同步路由的執行緒池被佔滿，
    整個 API 跟著卡住。
    這裡改成：
    - 記「上次嘗試」的時間，成功失敗都算，冷卻期間不再對外連線
    - 冷卻期間遇到沒見過的 kid 直接當成驗證失敗；還沒成功抓過任何公鑰時當成暫時連不上
    - 同一時間只有一個執行緒在抓，其他的不排隊，照上面的規則立刻回應
    - 抓失敗時舊的公鑰繼續用（只是過了一小時），不因為 Microsoft 短暫斷線就讓所有人登不進來
    """

    def __init__(
        self,
        *,
        jwks_url: str,
        max_age: float = MAX_AGE_SECONDS,
        refresh_cooldown: float = REFRESH_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # 只拿它的 HTTP 與 JWKS 解析，快取自己做
        self._fetcher = PyJWKClient(jwks_url, cache_jwk_set=False, timeout=TIMEOUT_SECONDS)
        self._max_age = max_age
        self._cooldown = refresh_cooldown
        self._clock = clock
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._attempted_at: float | None = None

    def key_for(self, token: str) -> Any:
        """找 token 標頭 kid 對應的公鑰。

        沒有這把公鑰時丟 PyJWKClientError（呼叫端當成驗證失敗）；
        連不上 Microsoft 而且手上沒有任何公鑰時丟 PyJWKClientConnectionError。
        """
        kid = jwt.get_unverified_header(token).get("kid")
        if not isinstance(kid, str) or not kid:
            raise PyJWKClientError("token 沒有 kid")
        now = self._clock()
        with self._lock:
            is_fresh = self._fetched_at is not None and now - self._fetched_at < self._max_age
            if is_fresh and kid in self._keys:
                return self._keys[kid]
            may_refresh = self._attempted_at is None or now - self._attempted_at >= self._cooldown
            if not may_refresh:
                return self._known_or_raise(kid)
            self._attempted_at = now
        try:
            jwk_set = self._fetcher.get_jwk_set()
        except (PyJWKClientError, PyJWKSetError):
            # 連不上、或回來的不是可用的 JWKS：都當成這次沒抓到，沿用手上的公鑰
            with self._lock:
                return self._known_or_raise(kid)
        with self._lock:
            self._keys = {jwk.key_id: jwk.key for jwk in jwk_set.keys if jwk.key_id}
            self._fetched_at = self._clock()
            return self._known_or_raise(kid)

    def _known_or_raise(self, kid: str) -> Any:
        if kid in self._keys:
            return self._keys[kid]
        if self._fetched_at is None:
            raise PyJWKClientConnectionError("還沒取得 Microsoft 的公鑰")
        raise PyJWKClientError("沒有這個 kid 的公鑰")


@lru_cache
def jwks_cache(jwks_url: str) -> JwksCache:
    # 整個行程共用一份，快取與節流才有效
    return JwksCache(jwks_url=jwks_url)


def signing_key_for_token(token: str, *, jwks_url: str) -> Any:
    return jwks_cache(jwks_url).key_for(token)
