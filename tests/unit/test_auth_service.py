import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import SecretStr

from src.server.application import auth_service as svc
from src.shared.schemas import RoleCode, UserInfo

SECRET = "unit-test-secret-" + "x" * 32

@pytest.fixture(autouse=True)
def fake_settings(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    settings = SimpleNamespace(
        jwt_secret=SecretStr(SECRET),
        jwt_algorithm="HS256",
        jwt_expire_minutes=5,
        bcrypt_rounds=4,
    )
    monkeypatch.setattr(svc, "get_settings", lambda: settings)
    svc._dummy_hash.cache_clear()
    return settings

def _user(*roles: RoleCode, user_id: int = 7) -> UserInfo:
    return UserInfo(
        app_user_id=user_id,
        login="user7",
        full_name="Пользователь Семь",
        roles=list(roles),
    )

def _payload(**override: object) -> dict[str, object]:
    now = datetime.now(UTC)
    payload: dict[str, object] = {
        "sub": "7",
        "app_user_id": 7,
        "login": "user7",
        "roles": ["ADMIN"],
        "iat": now,
        "exp": now + timedelta(minutes=5),
    }
    payload.update(override)
    return payload

def _encode(payload: dict[str, object], secret: str = SECRET) -> str:
    return jwt.encode(payload, secret, algorithm="HS256")

def test_hash_and_verify_roundtrip() -> None:
    password_hash = svc.hash_password("correct horse")
    assert password_hash.startswith("$2")
    assert svc.verify_password("correct horse", password_hash)
    assert not svc.verify_password("wrong horse", password_hash)

def test_hash_is_salted() -> None:
    assert svc.hash_password("same") != svc.hash_password("same")

def test_password_limit_is_72_bytes() -> None:
    assert svc.hash_password("a" * 72)
    with pytest.raises(svc.PasswordTooLongError):
        svc.hash_password("a" * 73)

def test_password_limit_counts_bytes_not_characters() -> None:
    assert svc.hash_password("я" * 36)  # 72 байта
    with pytest.raises(svc.PasswordTooLongError):
        svc.hash_password("я" * 37)  # 74 байта

def test_verify_does_not_truncate_long_password() -> None:
    password_hash = svc.hash_password("a" * 72)
    assert not svc.verify_password("a" * 72 + "b", password_hash)

def test_verify_with_malformed_hash_returns_false() -> None:
    assert not svc.verify_password("anything", "not-a-bcrypt-hash")

# JWT
def test_token_roundtrip() -> None:
    token = svc.create_access_token(_user(RoleCode.ADMIN, RoleCode.OPERATOR))
    claims = svc.decode_access_token(token)
    assert claims.app_user_id == 7
    assert claims.login == "user7"
    assert claims.roles == [RoleCode.ADMIN, RoleCode.OPERATOR]

    raw = jwt.decode(token, SECRET, algorithms=["HS256"])
    assert raw["sub"] == "7"
    assert raw["exp"] > raw["iat"]

def test_expired_token_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(minutes=1)
    token = _encode(_payload(iat=past - timedelta(minutes=5), exp=past))
    with pytest.raises(svc.AuthenticationError, match="истёк"):
        svc.decode_access_token(token)

def test_token_signed_with_other_secret_is_rejected() -> None:
    token = _encode(_payload(), secret="another-secret-" + "y" * 32)
    with pytest.raises(svc.AuthenticationError):
        svc.decode_access_token(token)

def test_unsigned_token_is_rejected() -> None:
    token = jwt.encode(_payload(), "", algorithm="none")
    with pytest.raises(svc.AuthenticationError):
        svc.decode_access_token(token)

def test_token_without_exp_is_rejected() -> None:
    payload = _payload()
    del payload["exp"]
    with pytest.raises(svc.AuthenticationError):
        svc.decode_access_token(_encode(payload))

def test_garbage_token_is_rejected() -> None:
    with pytest.raises(svc.AuthenticationError):
        svc.decode_access_token("definitely.not.a-token")

def test_unknown_role_in_claims_is_rejected() -> None:
    token = _encode(_payload(roles=["HACKER"]))
    with pytest.raises(svc.AuthenticationError):
        svc.decode_access_token(token)

def test_missing_secret_raises_configuration_error(
    fake_settings: SimpleNamespace,
) -> None:
    fake_settings.jwt_secret = None
    with pytest.raises(RuntimeError, match="TLAI_JWT_SECRET"):
        svc.create_access_token(_user(RoleCode.ADMIN))

def test_short_secret_raises_configuration_error(
    fake_settings: SimpleNamespace,
) -> None:
    fake_settings.jwt_secret = SecretStr("short")
    with pytest.raises(RuntimeError, match="TLAI_JWT_SECRET"):
        svc.decode_access_token("any.token.value")



def _check(dependency, user: UserInfo) -> UserInfo:
    return asyncio.run(dependency(user))

def test_require_role_allows_matching_role() -> None:
    user = _user(RoleCode.ADMIN)
    assert _check(svc.require_role(RoleCode.ADMIN), user) is user

def test_require_role_denies_other_role() -> None:
    with pytest.raises(HTTPException) as info:
        _check(svc.require_role(RoleCode.ADMIN), _user(RoleCode.OPERATOR))
    assert info.value.status_code == 403

def test_require_role_accepts_any_of_several() -> None:
    dependency = svc.require_role(RoleCode.ADMIN, RoleCode.RESEARCHER)
    user = _user(RoleCode.RESEARCHER)
    assert _check(dependency, user) is user

def test_admin_does_not_imply_operator() -> None:
    with pytest.raises(HTTPException) as info:
        _check(svc.require_role(RoleCode.OPERATOR), _user(RoleCode.ADMIN))
    assert info.value.status_code == 403

def test_user_with_combined_roles_passes_both_checks() -> None:
    user = _user(RoleCode.ADMIN, RoleCode.OPERATOR)
    assert _check(svc.require_role(RoleCode.ADMIN), user) is user
    assert _check(svc.require_role(RoleCode.OPERATOR), user) is user

def test_require_role_without_roles_denies_everyone() -> None:
    with pytest.raises(HTTPException) as info:
        _check(svc.require_role(), _user(RoleCode.ADMIN))
    assert info.value.status_code == 403



class FakeSession:
    def __init__(self, user: object | None) -> None:
        self._user = user

    async def get(self, _model: object, _pk: int) -> object | None:
        return self._user

def _db_user(*, blocked: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        app_user_id=7,
        login="user7",
        full_name="Пользователь Семь",
        is_blocked=blocked,
    )

def _credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

def _current(credentials, session) -> UserInfo:
    return asyncio.run(svc.get_current_user(credentials, session))

def test_missing_credentials_give_401() -> None:
    with pytest.raises(HTTPException) as info:
        _current(None, FakeSession(None))
    assert info.value.status_code == 401
    assert info.value.headers == {"WWW-Authenticate": "Bearer"}

def test_invalid_token_gives_401() -> None:
    with pytest.raises(HTTPException) as info:
        _current(_credentials("garbage"), FakeSession(None))
    assert info.value.status_code == 401

def test_token_of_deleted_user_gives_401() -> None:
    token = _encode(_payload())
    with pytest.raises(HTTPException) as info:
        _current(_credentials(token), FakeSession(None))
    assert info.value.status_code == 401

def test_blocked_user_gets_403_even_with_valid_token() -> None:
    token = _encode(_payload())
    with pytest.raises(HTTPException) as info:
        _current(_credentials(token), FakeSession(_db_user(blocked=True)))
    assert info.value.status_code == 403

def test_roles_come_from_database_not_from_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_load_roles(_session: object, user_ids: list[int]):
        return {user_ids[0]: [RoleCode.OPERATOR]}

    monkeypatch.setattr(svc, "load_roles", fake_load_roles)
    token = _encode(_payload(roles=["ADMIN"]))  # в токене ADMIN
    user = _current(_credentials(token), FakeSession(_db_user()))
    assert user.roles == [RoleCode.OPERATOR]  # в БД уже OPERATOR