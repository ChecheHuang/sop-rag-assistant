"""Microsoft Entra ID 單一登入。

API 測試不連 Microsoft：用本地產生的 RSA 金鑰簽假的 ID token，公鑰由假的 JWKS 提供。
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from sop_rag.adapters import db, entra
from sop_rag.api.main import app, get_entra_login
from sop_rag.config import get_settings
from sop_rag.domain.auth import (
    ADMIN,
    ENGINEER,
    ENTRA_APP_ROLES,
    STAFF,
    InvalidRoleMapError,
    external_role,
    highest_role,
    parse_role_map,
)
from sop_rag.domain.entra import (
    EntraConfig,
    InvalidEntraConfigError,
    entra_config,
    entra_identity,
    entra_role,
    entra_username,
    is_id_token,
    is_trusted_issuer,
)
from sop_rag.services import auth
from sop_rag.services.auth import EntraLogin

CLIENT_ID = "11111111-2222-3333-4444-555555555555"
# 測試專用的租用戶 ID；建立的帳號在測試結束時依它刪掉
TENANT = "aaaaaaaa-0000-4000-8000-000000000001"
OTHER_TENANT = "bbbbbbbb-0000-4000-8000-000000000002"
SINGLE = EntraConfig(client_id=CLIENT_ID, tenant=TENANT)
MULTI = EntraConfig(client_id=CLIENT_ID, tenant="organizations")
ROLE_MAP = {**ENTRA_APP_ROLES, "boss@example.com": ADMIN}


def claims_for(**overrides) -> dict:
    now = datetime.now(UTC)
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "aud": CLIENT_ID,
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(hours=1),
        "sub": "pairwise-subject",
        "oid": str(uuid.uuid4()),
        "tid": TENANT,
        "ver": "2.0",
        "name": "林雅婷",
        "preferred_username": "yating@example.com",
        "nonce": "由 MSAL 產生與檢查",
    }
    return {**claims, **overrides}


# ---- 純函式：設定、claims、角色對應 ----


def test_entra_config_is_disabled_when_unset_and_rejects_half_or_wrong_values():
    assert entra_config(client_id="", tenant="") is None
    assert entra_config(client_id=CLIENT_ID.upper(), tenant=f" {TENANT} ") == SINGLE
    for client_id, tenant in [
        (CLIENT_ID, ""),
        ("", TENANT),
        ("不是 GUID", TENANT),
        (CLIENT_ID, "contoso.onmicrosoft.com"),
        (CLIENT_ID, "consumers"),
    ]:
        with pytest.raises(InvalidEntraConfigError):
            entra_config(client_id=client_id, tenant=tenant)


def test_entra_config_builds_authority_and_jwks_url():
    assert SINGLE.authority == f"https://login.microsoftonline.com/{TENANT}"
    assert SINGLE.jwks_url == f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
    assert not SINGLE.is_multi_tenant and MULTI.is_multi_tenant


def test_issuer_must_match_the_tokens_own_tenant():
    other = claims_for(
        tid=OTHER_TENANT, iss=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0"
    )
    forged = claims_for(tid=OTHER_TENANT)  # iss 寫我們的租用戶，tid 卻是別家

    assert is_trusted_issuer(config=SINGLE, claims=claims_for())
    assert not is_trusted_issuer(config=SINGLE, claims=other)
    assert is_trusted_issuer(config=MULTI, claims=other)
    assert not is_trusted_issuer(config=MULTI, claims=forged)
    assert not is_trusted_issuer(
        config=SINGLE, claims=claims_for(iss=f"https://sts.windows.net/{TENANT}/")
    )
    assert not is_trusted_issuer(config=MULTI, claims=claims_for(tid="{tenantid}"))


def test_access_tokens_are_not_id_tokens():
    assert is_id_token(claims_for())
    assert not is_id_token(claims_for(scp="User.Read"))
    assert not is_id_token(claims_for(azp=CLIENT_ID))
    assert not is_id_token(claims_for(appid=CLIENT_ID))
    assert not is_id_token(claims_for(ver="1.0"))


def test_identity_uses_oid_not_email():
    claims = claims_for(roles=["SOP.Engineer", 3])
    identity = entra_identity(claims)

    assert identity.object_id == claims["oid"] and identity.tenant == TENANT
    assert identity.display_name == "林雅婷"
    assert identity.email == "yating@example.com"
    assert identity.app_roles == ("SOP.Engineer",)
    assert entra_username(identity) == f"entra-{claims['oid']}"
    assert entra_identity(claims_for(name=None)).display_name == "yating@example.com"


def test_role_map_parsing():
    assert parse_role_map("") == {}
    assert parse_role_map(" SOP.Reviewer=engineer , Boss@Example.com=admin ") == {
        "SOP.Reviewer": ENGINEER,
        "boss@example.com": ADMIN,
    }
    for text in ["SOP.Reviewer", "=admin", "SOP.Reviewer=boss"]:
        with pytest.raises(InvalidRoleMapError):
            parse_role_map(text)


def test_external_role_prefers_app_roles_then_email_then_staff():
    assert highest_role([ADMIN, STAFF, ENGINEER]) == ADMIN
    assert highest_role([]) is None
    role = lambda **kw: external_role(role_map=ROLE_MAP, **kw)  # noqa: E731

    assert role(app_roles=["SOP.Engineer", "SOP.Admin"], email=None) == ADMIN
    # App Role 有對到就照它，email 對照不能再往上加
    assert role(app_roles=["SOP.Engineer"], email="BOSS@example.com") == ENGINEER
    assert role(app_roles=["Other"], email="BOSS@example.com") == ADMIN
    assert role(app_roles=[], email="someone@example.com") == STAFF
    assert role(app_roles=[], email=None) == STAFF


def test_multi_tenant_never_grants_roles():
    identity = entra_identity(claims_for(roles=["SOP.Admin"]))

    assert entra_role(identity=identity, config=SINGLE, role_map=ROLE_MAP) == ADMIN
    assert entra_role(identity=identity, config=MULTI, role_map=ROLE_MAP) == STAFF


# ---- API：用本地金鑰簽的假 token ----


def make_key(kid: str):
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    return private, {**public_jwk, "kid": kid, "use": "sig", "alg": "RS256"}


KEY, JWK = make_key("key-1")
ROTATED_KEY, ROTATED_JWK = make_key("key-2")
STRANGER_KEY, _ = make_key("key-1")  # 同一個 kid，金鑰卻不是 Microsoft 的


def sign(claims: dict, *, key=KEY, kid: str = "key-1", algorithm: str = "RS256") -> str:
    return jwt.encode(claims, key, algorithm=algorithm, headers={"kid": kid})


def fake_signing_key(token: str):
    kid = jwt.get_unverified_header(token).get("kid")
    if kid != "key-1":
        raise jwt.PyJWKClientError("找不到這個 kid")
    return jwt.PyJWK(JWK).key


@pytest.fixture
def client():
    app.dependency_overrides[get_entra_login] = lambda: EntraLogin(
        config=SINGLE, role_map=ROLE_MAP, signing_key_for=fake_signing_key
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def cleanup_users():
    yield
    with db.connect(get_settings().database_url) as conn:
        conn.execute("DELETE FROM users WHERE external_tenant = %s", (TENANT,))
        conn.commit()


def login(client: TestClient, token: str):
    return client.post("/auth/entra", json={"id_token": token})


def test_config_and_login_are_disabled_without_settings():
    app.dependency_overrides[get_entra_login] = lambda: None
    try:
        client = TestClient(app)
        config = client.get("/auth/config")
        response = login(client, sign(claims_for()))
    finally:
        app.dependency_overrides.clear()

    assert config.json() == {"entra": {"enabled": False, "client_id": None, "authority": None}}
    assert (response.status_code, response.json()["detail"]) == (404, "沒有啟用 Microsoft 登入")


def test_config_tells_the_frontend_how_to_sign_in(client):
    assert client.get("/auth/config").json() == {
        "entra": {"enabled": True, "client_id": CLIENT_ID, "authority": SINGLE.authority}
    }


@pytest.mark.db
def test_first_login_creates_staff_account_and_second_login_reuses_it(client, cleanup_users):
    claims = claims_for()

    first = login(client, sign(claims))
    second = login(client, sign({**claims, "name": "林雅婷（改名）"}))

    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["user"] == {
        "username": f"entra-{claims['oid']}",
        "display_name": "林雅婷",
        "role": STAFF,
        "role_label": "一般同仁",
        "permissions": [],
    }
    assert second.json()["user"]["username"] == first.json()["user"]["username"]
    assert second.json()["user"]["display_name"] == "林雅婷（改名）"
    # 換到的是本系統的 token，之後的流程跟帳密登入一樣
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {second.json()['token']}"})
    assert me.json()["display_name"] == "林雅婷（改名）"
    with db.connect(get_settings().database_url) as conn:
        count = conn.execute(
            "SELECT count(*) FROM users WHERE external_subject = %s", (claims["oid"],)
        ).fetchone()
    assert count == (1,)


@pytest.mark.db
def test_app_roles_and_email_map_to_roles_and_follow_changes_in_entra(client, cleanup_users):
    claims = claims_for()

    engineer = login(client, sign({**claims, "roles": ["SOP.Engineer"]}))
    revoked = login(client, sign(claims))
    by_email = login(client, sign(claims_for(preferred_username="boss@example.com")))

    assert engineer.json()["user"]["role"] == ENGINEER
    assert "create_work_orders" in engineer.json()["user"]["permissions"]
    # 在 Entra 撤銷 App Role 後，下次登入就降回一般同仁
    assert revoked.json()["user"]["role"] == STAFF
    assert by_email.json()["user"]["role"] == ADMIN


@pytest.mark.db
def test_entra_account_cannot_log_in_with_password(client, cleanup_users):
    username = login(client, sign(claims_for())).json()["user"]["username"]

    response = client.post("/auth/login", json={"username": username, "password": "anything"})

    assert response.status_code == 401


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(sign(claims_for(aud="99999999-2222-3333-4444-555555555555")), id="wrong-aud"),
        pytest.param(
            sign(
                claims_for(
                    tid=OTHER_TENANT,
                    iss=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0",
                )
            ),
            id="other-tenant",
        ),
        pytest.param(sign(claims_for(iss="https://evil.example.com/v2.0")), id="wrong-iss"),
        pytest.param(sign(claims_for(exp=datetime.now(UTC) - timedelta(minutes=5))), id="expired"),
        pytest.param(
            sign(claims_for(nbf=datetime.now(UTC) + timedelta(minutes=5))), id="not-yet-valid"
        ),
        pytest.param(sign(claims_for(), key=STRANGER_KEY), id="bad-signature"),
        pytest.param(sign(claims_for(), kid="unknown"), id="unknown-kid"),
        pytest.param(sign(claims_for(scp="User.Read", azp=CLIENT_ID)), id="access-token"),
        pytest.param(sign({k: v for k, v in claims_for().items() if k != "oid"}), id="missing-oid"),
        pytest.param(
            jwt.encode(claims_for(), "x" * 32, algorithm="HS256", headers={"kid": "key-1"}),
            id="hs256",
        ),
        pytest.param("不是 token", id="garbage"),
    ],
)
def test_invalid_tokens_get_the_same_401(client, token):
    response = login(client, token)

    assert (response.status_code, response.json()["detail"]) == (401, "Microsoft 登入驗證失敗")


def test_small_clock_skew_is_tolerated():
    # 只驗 token、不寫資料庫：確認時鐘差 30 秒不會被當成還沒生效
    claims = claims_for(nbf=datetime.now(UTC) + timedelta(seconds=30))
    entra_login = EntraLogin(config=SINGLE, role_map=ROLE_MAP, signing_key_for=fake_signing_key)

    assert auth.verify_entra_id_token(token=sign(claims), entra_login=entra_login)["oid"]


def test_jwks_is_cached_and_refetched_when_microsoft_rotates_keys(monkeypatch):
    fetched = []
    published = {"keys": [JWK]}

    def fake_fetch(self):
        fetched.append(self.uri)
        return published

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fake_fetch)
    url = f"https://login.microsoftonline.com/{uuid.uuid4()}/discovery/v2.0/keys"
    # 只為測試把重抓的冷卻時間關掉；正式環境用預設的 30 秒
    client = jwt.PyJWKClient(url, cooldown_duration=0)
    monkeypatch.setattr(entra, "_client", lambda jwks_url: client)

    entra.signing_key_for_token(sign(claims_for()), jwks_url=url)
    entra.signing_key_for_token(sign(claims_for()), jwks_url=url)
    assert len(fetched) == 1

    published["keys"] = [JWK, ROTATED_JWK]
    key = entra.signing_key_for_token(
        sign(claims_for(), key=ROTATED_KEY, kid="key-2"), jwks_url=url
    )

    assert len(fetched) == 2 and key is not None


def test_microsoft_unreachable_is_503_not_401():
    def unreachable(token: str):
        raise jwt.PyJWKClientConnectionError("連不上")

    app.dependency_overrides[get_entra_login] = lambda: EntraLogin(
        config=SINGLE, role_map=ROLE_MAP, signing_key_for=unreachable
    )
    try:
        response = login(TestClient(app), sign(claims_for()))
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
