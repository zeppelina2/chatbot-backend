from uuid import UUID

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, ConfigDict

from app.providers.init_providers import BOT
from app.quotas import GuestSummary
from app.schemas import UserRole
from .auth import AdminDep, AuthUser, RegisterRequest


router = APIRouter(prefix="/users", tags=["users"])


class CreateUserRequest(RegisterRequest):
    """Только администратор может задать роль при создании аккаунта."""
    role: UserRole = UserRole.GUEST


class ChangeRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: UserRole


@router.get("", response_model=list[AuthUser], summary="Список пользователей")
async def get_users(session: AdminDep, response: Response):
    # запрещает браузеру и промежуточным HTTP-кешам сохранять ответ сервера для последующего использования
    response.headers["Cache-Control"] = "no-store"
    return await BOT.get_users()


@router.post(
    "",
    response_model=AuthUser,
    status_code=status.HTTP_201_CREATED,
    summary="Создать пользователя"
)
async def create_user(data: CreateUserRequest, session: AdminDep):
    return await BOT.create_user(
        session.user_id, data.username, data.password.get_secret_value(), data.role
    )


@router.patch("/{user_id}/role", response_model=AuthUser, summary="Изменить роль")
async def change_user_role(user_id: UUID, data: ChangeRoleRequest, session: AdminDep):
    """Последний администратор не может понизить свою роль."""
    return await BOT.change_user_role(session.user_id, user_id, data.role)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Безвозвратно удалить аккаунт, его сессии и все диалоги"
)
async def delete_user(user_id: UUID, session: AdminDep):
    """Удалять собственный аккаунт запрещено."""
    await BOT.delete_user(session.user_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/usage", response_model=GuestSummary, summary="Общая гостевая квота на сегодня")
async def usage(session: AdminDep, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return await BOT.get_guest_usage()
