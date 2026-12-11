from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import Field, StringConstraints

from src.shared.schemas.base import ContractModel, RequestModel

if TYPE_CHECKING:
    from src.shared.models import AppUser


class RoleCode(StrEnum):
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"
    RESEARCHER = "RESEARCHER"

LoginStr = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
FullNameStr = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]


class LoginRequest(RequestModel):
    login: LoginStr
    # Пароль не обрезается пробелами; repr=False - чтобы не попадал в логи.
    password: str = Field(min_length=1, max_length=128, repr=False)


class UserInfo(ContractModel):
    app_user_id: int
    login: str
    full_name: str
    roles: list[RoleCode]

    @classmethod
    def from_user(
        cls, user: "AppUser", roles: Iterable[RoleCode | str]
    ) -> Self:
        return cls(
            app_user_id=user.app_user_id,
            login=user.login,
            full_name=user.full_name,
            roles=[RoleCode(role) for role in roles],
        )


class TokenResponse(ContractModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: UserInfo

class UserCreate(RequestModel):
    login: LoginStr
    password: str = Field(min_length=8, max_length=128, repr=False)
    full_name: FullNameStr
    roles: list[RoleCode] = Field(min_length=1)


class UserUpdate(RequestModel):
    full_name: FullNameStr | None = None
    is_blocked: bool | None = None
    roles: list[RoleCode] | None = Field(default=None, min_length=1)
    password: str | None = Field(
        default=None, min_length=8, max_length=128, repr=False
    )


class UserDetail(UserInfo):
    is_blocked: bool
    created_at: datetime
    last_login_at: datetime | None = None