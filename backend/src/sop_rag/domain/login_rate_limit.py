"""登入端點依來源 IP 限流的規則：固定視窗計數，以及在反向代理後面怎麼認出來源 IP。

全部是純函式；時間與「每個 IP 目前的視窗」由呼叫端傳入（狀態放在 services/login_rate_limit.py）。
"""

import math
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network

type Network = IPv4Network | IPv6Network


@dataclass(frozen=True)
class Window:
    """一個來源位址目前這一段固定視窗：從什麼時候開始、已經用了幾次。"""

    started_at: float
    count: int


@dataclass(frozen=True)
class Admission:
    """這次請求的判斷結果與更新後的視窗；retry_after 是 None 代表放行，否則是要等幾秒。"""

    window: Window
    retry_after: int | None

    @property
    def is_allowed(self) -> bool:
        return self.retry_after is None


def is_expired(*, window: Window, now: float, period: float) -> bool:
    return now >= window.started_at + period


def admit(*, window: Window | None, now: float, limit: int, period: float) -> Admission:
    """固定視窗：第一次請求開一段 period 秒的視窗，視窗內最多 limit 次，過了就整段重算。

    被擋下的請求不再加次數：不然攻擊者一直打，計數只會一直漲，但結果一樣是擋。
    """
    if window is None or is_expired(window=window, now=now, period=period):
        return Admission(window=Window(started_at=now, count=1), retry_after=None)
    if window.count < limit:
        return Admission(
            window=Window(started_at=window.started_at, count=window.count + 1), retry_after=None
        )
    # 無條件進位：Retry-After 只能是整數秒，捨去的話照著等完還會被擋
    return Admission(window=window, retry_after=max(1, math.ceil(window.started_at + period - now)))


class InvalidNetworkError(ValueError):
    """TRUSTED_PROXY_NETWORKS 的格式不對。"""


def parse_networks(text: str) -> tuple[Network, ...]:
    """「172.16.0.0/12,192.168.0.0/16」這種逗號分隔的 CIDR；空字串代表不信任任何代理。"""
    try:
        return tuple(ip_network(part.strip()) for part in text.split(",") if part.strip())
    except ValueError as error:
        raise InvalidNetworkError(
            f"代理網段的格式不對（要是 CIDR，例如 172.16.0.0/12）：{error}"
        ) from error


def client_address(
    *, peer: str, forwarded_for: str, trusted: tuple[Network, ...], hops: int
) -> str:
    """拿來限流的來源位址。

    peer 是 TCP 連線的對方。peer 在信任網段（是我們的反向代理）時才看 X-Forwarded-For，
    從最右邊往左最多取 hops 個，而且每往左一步，目前這個位址也要在信任網段裡。

    只取最右邊：Nginx 用 $proxy_add_x_forwarded_for 把它看到的來源接在最後面，
    使用者自己帶的位址都在它左邊，偽造再多個也拿不到。前面還有另一層代理（例如 Caddy）時
    hops 設 2，跳過那層代理自己的位址，取它替使用者填的那一個。
    """
    address = peer
    entries = [entry.strip() for entry in forwarded_for.split(",") if entry.strip()]
    for entry in list(reversed(entries))[:hops]:
        if not is_in(address=address, networks=trusted):
            break
        parsed = normalized(entry)
        if parsed is None:
            break
        address = parsed
    return address


def is_in(*, address: str, networks: tuple[Network, ...]) -> bool:
    parsed = normalized(address)
    return parsed is not None and any(ip_address(parsed) in network for network in networks)


def normalized(address: str) -> str | None:
    """合法的 IP 轉成標準寫法（IPv6 的大小寫、省略寫法不同也算同一個）；不是 IP 回 None。"""
    try:
        return str(ip_address(address))
    except ValueError:
        return None
