import os
from typing import Annotated
from uuid import UUID
from fastapi.security import APIKeyCookie

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from app.bot import SESSION_TTL
from app.schemas import UserRole
from app.providers.init_providers import BOT
from app.quotas import Usage


router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE_NAME = "chat_session"
COOKIE_SECURE = os.getenv("AUTH_COOKIE_SECURE", "true").lower() != "false"

Username = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=3, max_length=64, pattern=r"^[a-z0-9_]+$",
)]


class LoginRequest(BaseModel):
    username: Username
    password: SecretStr = Field(min_length=5, max_length=256)


class RegisterRequest(LoginRequest):
    # Публичная регистрация принимает только логин и пароль.
    model_config = ConfigDict(extra="forbid")


class AuthUser(BaseModel):
    user_id: UUID
    username: str
    role: UserRole


class CurrentSession(AuthUser):
    session_id: UUID


session_cookie = APIKeyCookie(
    name=COOKIE_NAME,
    scheme_name="ChatSession",
    auto_error=False,
)

SessionCookie = Annotated[str | None, Depends(session_cookie)]


async def get_current_session(token: SessionCookie) -> CurrentSession:
    session = await BOT.get_auth_session(token) if token else None

    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Требуется вход")

    return CurrentSession(**session)


SessionDep = Annotated[CurrentSession, Depends(get_current_session)]


async def require_admin(session: SessionDep) -> CurrentSession:
    """Разрешить доступ только администраторам."""
    if session.role != UserRole.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")

    return session


AdminDep = Annotated[CurrentSession, Depends(require_admin)]


async def require_trusted_user(session: SessionDep) -> CurrentSession:
    """Разрешить доступ только доверенным пользователям."""
    if session.role != UserRole.ADMIN and session.role != UserRole.USER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")

    return session


TrustedUserDep = Annotated[CurrentSession, Depends(require_trusted_user)]


@router.post("/register", response_model=AuthUser, status_code=status.HTTP_201_CREATED)
async def register(data: RegisterRequest):
    """Регистрация пользователя"""

    user_id = await BOT.register_user(data.username, data.password.get_secret_value())

    if user_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Этот логин уже занят")

    return AuthUser(user_id=user_id, username=data.username, role=UserRole.GUEST)


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(data: LoginRequest) -> Response:
    """Логин пользователя"""
    token = await BOT.login_user(data.username, data.password.get_secret_value())

    if token is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный логин или пароль")

    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        key=COOKIE_NAME, value=token, max_age=int(SESSION_TTL.total_seconds()),
        path="/", httponly=True, secure=COOKIE_SECURE, samesite="strict",
    )
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(token: SessionCookie) -> Response:
    """Выход из лк"""

    if token:
        await BOT.logout_user(token)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, secure=COOKIE_SECURE, samesite="strict",
    )
    return response


@router.get("/user", response_model=AuthUser)
async def user(response: Response, session: SessionDep):
    """Получение данных пользователя"""

    response.headers["Cache-Control"] = "no-store"
    return AuthUser(user_id=session.user_id, username=session.username, role=session.role)


@router.get("/usage", response_model=Usage, summary="Моя квота на сегодня")
async def usage(session: SessionDep, response: Response):
    """Дневные лимиты на сообщения от пользователей"""
    response.headers["Cache-Control"] = "no-store"
    return await BOT.get_usage(session.user_id)
