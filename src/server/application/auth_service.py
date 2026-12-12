import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.server.application.notify import NotifyKind, notify
from src.shared.config import get_settings
from src.shared.db import get_async_session
from src.shared.models import AppRole, AppUser, EventLog, EventType, UserRole
from src.shared.schemas import ContractModel, EventTypeCode, RoleCode, UserInfo

PASSWORD_MAX_BYTES = 72
JWT_MIN_SECRET_LENGTH = 32

_BEARER = HTTPBearer(auto_error=False)
_WWW_AUTHENTICATE = {"WWW-Authenticate": "Bearer"}

# Исключения
class AuthenticationError(Exception):
    def __init__(self, message: str, *, blocked: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.blocked = blocked

class PasswordTooLongError(ValueError):
    """Пароль длиннее 72 байт в UTF-8: bcrypt не учитывает остаток."""


# Пароли
def hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if len(raw) > PASSWORD_MAX_BYTES:
        raise PasswordTooLongError(
            f"Пароль не должен превышать {PASSWORD_MAX_BYTES} байт в UTF-8 "
            "(кириллица занимает 2 байта на символ)"
        )
    rounds = get_settings().bcrypt_rounds
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds)).decode("ascii")

def verify_password(password: str, password_hash: str) -> bool:
    raw = password.encode("utf-8")
    if len(raw) > PASSWORD_MAX_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except ValueError:
        return False

@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_password("timing-equalization-dummy")

# JWT
class TokenClaims(ContractModel):
    app_user_id: int
    login: str
    roles: list[RoleCode]

def _jwt_secret() -> str:
    secret = get_settings().jwt_secret
    value = secret.get_secret_value() if secret is not None else ""
    if len(value) < JWT_MIN_SECRET_LENGTH:
        raise RuntimeError(
            "Не задан TLAI_JWT_SECRET (не короче "
            f"{JWT_MIN_SECRET_LENGTH} символов) в файле .env"
        )
    return value

def create_access_token(user: UserInfo) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user.app_user_id),
        "app_user_id": user.app_user_id,
        "login": user.login,
        "roles": [role.value for role in user.roles],
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expire_minutes),
    }
    return jwt.encode(payload, _jwt_secret(), algorithm=settings.jwt_algorithm)

def decode_access_token(token: str) -> TokenClaims:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Срок действия токена истёк") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Недействительный токен") from exc
    try:
        return TokenClaims.model_validate(payload)
    except ValidationError as exc:
        raise AuthenticationError("Недействительный токен") from exc

# Доступ к данным пользователей
async def load_roles(
    session: AsyncSession, user_ids: Sequence[int]
) -> dict[int, list[RoleCode]]:
    if not user_ids:
        return {}
    rows = await session.execute(
        select(UserRole.app_user_id, AppRole.code)
        .join(AppRole, AppRole.app_role_id == UserRole.app_role_id)
        .where(UserRole.app_user_id.in_(user_ids))
        .order_by(AppRole.code)
    )
    result: dict[int, list[RoleCode]] = {}
    for user_id, code in rows.all():
        result.setdefault(user_id, []).append(RoleCode(code))
    return result

async def record_event(
    session: AsyncSession,
    code: EventTypeCode,
    *,
    app_user_id: int | None = None,
    traffic_object_id: int | None = None,
    details: str | None = None,
) -> None:
    event_type_id = await session.scalar(
        select(EventType.event_type_id).where(EventType.code == code.value)
    )
    if event_type_id is None:
        raise RuntimeError(
            f"Тип события {code.value} отсутствует в справочнике event_type "
            "(примените scripts/database/002_reference_data.sql)"
        )
    event = EventLog(
        event_type_id=event_type_id,
        app_user_id=app_user_id,
        traffic_object_id=traffic_object_id,
        details=details[:500] if details else None,
    )
    session.add(event)
    await session.flush()
    await notify(session, NotifyKind.EVENT, event.event_log_id)

# Аутентификация
async def authenticate(
    session: AsyncSession, login: str, password: str
) -> UserInfo:
    user = await session.scalar(select(AppUser).where(AppUser.login == login))
    password_hash = user.password_hash if user is not None else _dummy_hash()
    password_ok = await asyncio.to_thread(
        verify_password, password, password_hash
    )

    if user is None or not password_ok:
        await record_event(
            session,
            EventTypeCode.LOGIN_FAILED,
            app_user_id=user.app_user_id if user is not None else None,
            details=f"Неудачная попытка входа, логин: {login}",
        )
        await session.commit()
        raise AuthenticationError("Неверный логин или пароль")

    if user.is_blocked:
        await record_event(
            session,
            EventTypeCode.LOGIN_FAILED,
            app_user_id=user.app_user_id,
            details=f"Попытка входа заблокированной учётной записи: {login}",
        )
        await session.commit()
        raise AuthenticationError("Учётная запись заблокирована", blocked=True)

    user.last_login_at = datetime.now(UTC)
    await record_event(
        session,
        EventTypeCode.LOGIN_SUCCESS,
        app_user_id=user.app_user_id,
        details=f"Вход в систему: {login}",
    )
    roles = (await load_roles(session, [user.app_user_id])).get(
        user.app_user_id, []
    )
    return UserInfo.from_user(user, roles)


async def resolve_user(session: AsyncSession, token: str) -> UserInfo:
    claims = decode_access_token(token)
    user = await session.get(AppUser, claims.app_user_id)
    if user is None:
        raise AuthenticationError("Пользователь не найден")
    if user.is_blocked:
        raise AuthenticationError("Учётная запись заблокирована", blocked=True)
    roles = (await load_roles(session, [user.app_user_id])).get(
        user.app_user_id, []
    )
    return UserInfo.from_user(user, roles)

# Зависимости FastAPI
def to_http_exception(exc: AuthenticationError) -> HTTPException:
    if exc.blocked:
        return HTTPException(status.HTTP_403_FORBIDDEN, exc.message)
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, exc.message, headers=_WWW_AUTHENTICATE
    )

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]

async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_BEARER)
    ],
    session: SessionDep,
) -> UserInfo:
    if credentials is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Требуется авторизация",
            headers=_WWW_AUTHENTICATE,
        )
    try:
        return await resolve_user(session, credentials.credentials)
    except AuthenticationError as exc:
        raise to_http_exception(exc) from exc

CurrentUserDep = Annotated[UserInfo, Depends(get_current_user)]

def require_role(
    *roles: RoleCode,
) -> Callable[[UserInfo], Awaitable[UserInfo]]:
    allowed = frozenset(roles)

    async def dependency(user: CurrentUserDep) -> UserInfo:
        if allowed.isdisjoint(user.roles):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Недостаточно прав для операции"
            )
        return user

    return dependency

AdminDep = Annotated[UserInfo, Depends(require_role(RoleCode.ADMIN))]