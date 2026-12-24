import threading
import time
from datetime import UTC, datetime, timedelta
from ipaddress import ip_network

import pytest
from fastapi.testclient import TestClient

from sop_rag.api import main
from sop_rag.api.main import app, get_conn, get_entra_login
from sop_rag.config import get_settings
from sop_rag.domain.login_rate_limit import (
    InvalidNetworkError,
    Window,
    admit,
    client_address,
    parse_networks,
)
from sop_rag.services import auth
from sop_rag.services.login_rate_limit import LoginRateLimiter

DOCKER = parse_networks("172.16.0.0/12,192.168.0.0/16")
NGINX = "172.18.0.5"
CADDY = "172.19.0.2"


# ---- 固定視窗（純函式）----


def test_admit_allows_up_to_the_limit_then_tells_how_long_to_wait():
    window = None
    for _ in range(3):
        admission = admit(window=window, now=100.0, limit=3, period=60)
        assert admission.is_allowed
        window = admission.window

    rejected = admit(window=window, now=130.2, limit=3, period=60)

    assert not rejected.is_allowed
    # 視窗從 100 秒開始、160 秒結束；29.8 秒要進位成 30，照著等完才真的會放行
    assert rejected.retry_after == 30
    # 被擋下的不再加次數
    assert rejected.window == Window(started_at=100.0, count=3)


def test_admit_starts_a_new_window_once_the_old_one_has_passed():
    full = Window(started_at=100.0, count=3)

    assert not admit(window=full, now=159.9, limit=3, period=60).is_allowed
    assert admit(window=full, now=160.0, limit=3, period=60) == admit(
        window=None, now=160.0, limit=3, period=60
    )
    assert admit(window=full, now=159.99, limit=3, period=60).retry_after == 1


def test_parse_networks():
    assert parse_networks("") == ()
    assert parse_networks(" 172.16.0.0/12 , ,fd00::/8") == (
        ip_network("172.16.0.0/12"),
        ip_network("fd00::/8"),
    )
    for wrong in ["docker", "172.16.0.0/40", "172.16.0.1/12"]:
        with pytest.raises(InvalidNetworkError):
            parse_networks(wrong)


# ---- 來源 IP（純函式）----


def address_of(*, peer: str, forwarded_for: str = "", hops: int = 1) -> str:
    return client_address(peer=peer, forwarded_for=forwarded_for, trusted=DOCKER, hops=hops)


def test_forwarded_for_is_ignored_unless_the_peer_is_a_trusted_proxy():
    assert address_of(peer="203.0.113.7", forwarded_for="198.51.100.1") == "203.0.113.7"
    assert address_of(peer="testclient", forwarded_for="198.51.100.1") == "testclient"
    assert address_of(peer=NGINX) == NGINX


def test_only_the_address_appended_by_our_proxy_is_used():
    # Nginx 的 $proxy_add_x_forwarded_for：使用者帶的在前面，Nginx 看到的來源接在最後
    assert address_of(peer=NGINX, forwarded_for="203.0.113.7") == "203.0.113.7"
    assert address_of(peer=NGINX, forwarded_for="1.1.1.1, 2.2.2.2, 203.0.113.7") == "203.0.113.7"
    # 使用者自己就在 Docker 網段（例如 Docker Desktop 的閘道）也一樣只取最後一個
    assert address_of(peer=NGINX, forwarded_for="1.1.1.1, 172.17.0.1") == "172.17.0.1"


def test_two_hops_skip_the_outer_proxy_only_when_it_is_trusted():
    # Caddy 會把使用者帶的 X-Forwarded-For 換掉，只留它看到的來源；Nginx 再接上 Caddy 的位址
    assert address_of(peer=NGINX, forwarded_for=f"203.0.113.7, {CADDY}", hops=2) == "203.0.113.7"
    # 最後一個不是信任的代理：那就是使用者本人，不再往左看
    assert address_of(peer=NGINX, forwarded_for="1.1.1.1, 203.0.113.7", hops=2) == "203.0.113.7"
    # 只有一個位址：取得到幾個就用幾個
    assert address_of(peer=NGINX, forwarded_for="203.0.113.7", hops=2) == "203.0.113.7"


def test_two_hops_trust_a_forged_address_when_the_user_is_inside_the_trusted_networks():
    """已知風險（寫在 docs/design.md）：hops=2 時，繞過 Caddy、直接從主機連 Nginx 的人
    （Nginx 看到的是 Docker 閘道 172.x.0.1，在信任網段裡）可以偽造來源 IP。
    所以 hops=2 只用在前端只綁本機、前面一定有 Caddy 的正式環境；開發環境維持 1。"""
    forged = "198.51.100.99, 172.19.0.1"
    assert address_of(peer=NGINX, forwarded_for=forged, hops=2) == "198.51.100.99"
    assert address_of(peer=NGINX, forwarded_for=forged, hops=1) == "172.19.0.1"


def test_malformed_or_differently_written_addresses():
    assert address_of(peer=NGINX, forwarded_for="1.1.1.1, not-an-ip") == NGINX
    assert address_of(peer=NGINX, forwarded_for="203.0.113.7:4321") == NGINX
    assert address_of(peer=NGINX, forwarded_for="2001:DB8:0:0::1") == "2001:db8::1"


# ---- 計數的狀態（記憶體）----


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_counts_each_address_separately_and_recovers_after_the_window():
    clock = FakeClock()
    limiter = LoginRateLimiter(limit=2, period=60, clock=clock)

    assert [limiter.admit("a") for _ in range(3)] == [None, None, 60]
    assert limiter.admit("b") is None

    clock.now += 60
    assert limiter.admit("a") is None


def test_limiter_forgets_expired_addresses_and_caps_how_many_it_remembers():
    clock = FakeClock()
    limiter = LoginRateLimiter(limit=2, period=60, max_tracked=3, clock=clock)
    for address in ["a", "b", "c"]:
        limiter.admit(address)
        clock.now += 1
    assert limiter.tracked_count() == 3

    # 滿了：丟掉最舊的 a；b（1001 秒開始，已用 2 次）還記得，現在 1003 秒，要等 58 秒
    limiter.admit("d")
    assert limiter.tracked_count() == 3
    limiter.admit("b")
    assert [limiter.admit("b"), limiter.admit("d"), limiter.admit("d")] == [58, None, 60]

    # 全部過期：下一次請求時清掉，只剩這次的
    clock.now += 61
    limiter.admit("e")
    assert limiter.tracked_count() == 1


def test_forgetting_many_expired_addresses_is_fast():
    # 從一般 dict 的頭上連續刪資料是 O(n²)（10 萬筆要好幾秒，而且全程拿著鎖）；OrderedDict 是 O(n)
    clock = FakeClock()
    limiter = LoginRateLimiter(limit=30, clock=clock)
    for i in range(100_000):
        limiter.admit(f"10.0.{i // 256}.{i % 256}")
    clock.now += 61

    started = time.perf_counter()
    limiter.admit("203.0.113.7")
    elapsed = time.perf_counter() - started

    assert limiter.tracked_count() == 1
    assert elapsed < 0.5


def test_limiter_is_thread_safe():
    limiter = LoginRateLimiter(limit=30)
    results: list[int | None] = []
    lock = threading.Lock()

    def attempt() -> None:
        outcome = limiter.admit("203.0.113.7")
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=attempt) for _ in range(100)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(None) == 30


# ---- API ----

LIMIT = 30


@pytest.fixture
def clock(monkeypatch):
    """換成可以撥快的時鐘；Microsoft 登入維持未啟用。

    nonce 回 404，但一樣算次數，不用資料庫。
    """
    fake = FakeClock()
    limiter = LoginRateLimiter(limit=LIMIT, clock=fake)
    # 限流是最外層的 middleware，不走依賴注入；它每次請求都向 main.get_login_limiter 拿計數器
    monkeypatch.setattr(main, "get_login_limiter", lambda: limiter)
    app.dependency_overrides[get_entra_login] = lambda: None
    yield fake
    app.dependency_overrides.clear()


@pytest.fixture
def behind_nginx(monkeypatch):
    monkeypatch.setattr(get_settings(), "trusted_proxy_networks", DOCKER)


def client_from(host: str) -> TestClient:
    return TestClient(app, client=(host, 50000))


def nonce(client: TestClient, forwarded_for: str | None = None):
    headers = {"X-Forwarded-For": forwarded_for} if forwarded_for else {}
    return client.get("/auth/entra/nonce", headers=headers)


def use_up(client: TestClient, forwarded_for: str | None = None) -> None:
    assert {nonce(client, forwarded_for).status_code for _ in range(LIMIT)} == {404}


def test_too_many_attempts_from_one_address_get_429_with_retry_after(clock):
    client = client_from("203.0.113.7")
    use_up(client)

    response = nonce(client)

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"
    assert response.json()["detail"] == "登入嘗試太多次，請 60 秒後再試"


def test_limit_recovers_after_the_window(clock):
    client = client_from("203.0.113.7")
    use_up(client)
    clock.now += 59
    assert nonce(client).headers["Retry-After"] == "1"

    clock.now += 1
    assert nonce(client).status_code == 404


def test_different_addresses_are_counted_separately(clock):
    use_up(client_from("203.0.113.7"))

    assert nonce(client_from("203.0.113.8")).status_code == 404


def test_users_behind_our_proxy_are_counted_separately(clock, behind_nginx):
    nginx = client_from(NGINX)
    use_up(nginx, forwarded_for="203.0.113.7")

    assert nonce(nginx, forwarded_for="203.0.113.7").status_code == 429
    assert nonce(nginx, forwarded_for="203.0.113.8").status_code == 404


def test_forged_forwarded_for_does_not_buy_more_attempts(clock, behind_nginx):
    nginx = client_from(NGINX)
    use_up(nginx, forwarded_for="203.0.113.7")

    # 使用者自己帶的 X-Forwarded-For 被 Nginx 接在前面，最後一個仍是他真正的位址
    for forged in ["1.1.1.1", "8.8.8.8, 9.9.9.9", "unknown"]:
        assert nonce(nginx, forwarded_for=f"{forged}, 203.0.113.7").status_code == 429


def test_forwarded_for_from_outside_the_trusted_networks_is_ignored(clock, behind_nginx):
    direct = client_from("203.0.113.7")
    use_up(direct, forwarded_for="198.51.100.1")

    assert nonce(direct, forwarded_for="198.51.100.2").status_code == 429
    assert nonce(direct).status_code == 429


@pytest.mark.db
def test_login_endpoints_share_one_allowance_and_wrong_passwords_count(clock):
    client = client_from("203.0.113.7")
    wrong = {"username": "staff", "password": "猜錯的密碼"}
    for _ in range(10):
        assert client.post("/auth/login", json=wrong).status_code == 401
        assert client.post("/auth/entra", json={"id_token": "假的"}).status_code == 404
        assert nonce(client).status_code == 404

    blocked = [
        client.post("/auth/login", json={"username": "staff", "password": "demo-staff"}),
        client.post("/auth/entra", json={"id_token": "假的"}),
        nonce(client),
    ]
    assert [response.status_code for response in blocked] == [429, 429, 429]

    # 依 IP 不依帳號：別的位址用同一個帳號照樣登得進去
    other = client_from("203.0.113.8").post(
        "/auth/login", json={"username": "staff", "password": "demo-staff"}
    )
    assert other.status_code == 200


def no_database():
    raise AssertionError("不該開資料庫連線")
    yield  # pragma: no cover


def test_blocked_requests_never_reach_the_route(clock):
    """被擋下的請求不開資料庫連線，也不解析 body：格式錯的 JSON 一樣是 429，不是 422。"""
    app.dependency_overrides[get_conn] = no_database
    client = client_from("203.0.113.7")
    use_up(client)

    responses = [
        client.post("/auth/login", json={"username": "staff", "password": "demo-staff"}),
        client.post("/auth/entra", json={"id_token": "假的"}),
        client.post(
            "/auth/login", content=b"{not json", headers={"Content-Type": "application/json"}
        ),
        client.post("/auth/login", json={"沒有": "帳號欄位"}),
    ]

    assert [response.status_code for response in responses] == [429, 429, 429, 429]


def test_other_paths_are_not_limited(clock):
    client = client_from("203.0.113.7")
    use_up(client)

    assert client.get("/auth/config").status_code == 200


def test_invalid_tokens_are_rejected_before_opening_a_database_connection(admin):
    app.dependency_overrides[get_conn] = no_database
    try:
        client = TestClient(app)
        # 別人用自己的金鑰簽的 token：格式完全正確，只有簽章對不上
        forged = auth.issue_token(
            user=admin,
            key="攻擊者自己的金鑰-" + "x" * 32,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        responses = [
            client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"}),
            client.get("/documents", headers={"Authorization": f"Bearer {forged}"}),
            client.get("/ask-logs/summary", headers={"Authorization": "Bearer not.a.token"}),
            client.get("/auth/me"),
        ]
    finally:
        app.dependency_overrides.clear()

    assert [response.status_code for response in responses] == [401, 401, 401, 401]
