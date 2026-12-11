from fastapi import APIRouter

from src.server.application.auth_service import (
    AuthenticationError,
    CurrentUserDep,
    SessionDep,
    authenticate,
    create_access_token,
    to_http_exception,
)
from src.shared.schemas import LoginRequest, TokenResponse, UserInfo

router = APIRouter(prefix="/auth", tags=["Авторизация"])

@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, session: SessionDep) -> TokenResponse:
    try:
        user = await authenticate(session, body.login, body.password)
    except AuthenticationError as exc:
        raise to_http_exception(exc) from exc
    return TokenResponse(access_token=create_access_token(user), user=user)

@router.get("/me", response_model=UserInfo)
async def me(current_user: CurrentUserDep) -> UserInfo:
    return current_user