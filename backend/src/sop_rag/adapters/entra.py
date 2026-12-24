"""從 Microsoft 的 JWKS 端點取得驗證 ID token 簽章用的公鑰。"""

from functools import lru_cache

from jwt import PyJWKClient

# 整組公鑰快取一小時；Microsoft 換金鑰時會先公布新的，token 帶了沒見過的 kid，
# PyJWKClient 會立刻重抓一次（兩次重抓至少隔 30 秒，避免亂填 kid 的請求一直打到 Microsoft）
JWKS_CACHE_SECONDS = 60 * 60
TIMEOUT_SECONDS = 5


@lru_cache
def _client(jwks_url: str) -> PyJWKClient:
    # 整個行程共用一個用戶端，快取才有效；每個請求各建一個等於每次都去抓
    return PyJWKClient(jwks_url, lifespan=JWKS_CACHE_SECONDS, timeout=TIMEOUT_SECONDS)


def signing_key_for_token(token: str, *, jwks_url: str) -> object:
    """依 token 標頭的 kid 找公鑰；找不到或連不上時丟 jwt.PyJWKClientError。"""
    return _client(jwks_url).get_signing_key_from_jwt(token).key
