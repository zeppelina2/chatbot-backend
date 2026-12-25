from sqlalchemy import delete, select, update, func
from sqlalchemy.dialects.postgresql import insert
from app.models import AuthSessionPSQL, UserPSQL
from datetime import datetime
from uuid import UUID, uuid4
from fastapi import HTTPException, status

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from app.schemas import (
    DialogueWithMessagesSchema,
    DialogueListSchema,
    DialogueSchema,
    Message,
    MessageSchemaBD,
    MessageListSchema,
    DeleteMessageListSchema,
    UserRole,
    Role
)

# импорты моделей
from app.models import Base, DialoguePSQL
from app import quotas


class PostgresDBProvider:
    """Провайдер для работы с базой данных PostgreSQL"""

    def __init__(self, database_url: str):
        self.engine = create_async_engine(database_url, echo=False, future=True)
        self.SessionLocal = sessionmaker(
            bind=self.engine,
            class_=AsyncSession,
            expire_on_commit=False
        )


    async def init_db(self):
        """Создать таблицы, если их нет"""

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)


    async def get_dialogue_list(self, user_id: UUID) -> DialogueListSchema:
        """Получить список диалогов по user_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                select(
                    DialoguePSQL.chat_id,
                    DialoguePSQL.user_id,
                    DialoguePSQL.name,
                    DialoguePSQL.created_at,
                    DialoguePSQL.updated_at,
                )
                .where(
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .order_by(DialoguePSQL.updated_at.desc())
            )

            dialogues = result.all()

            return DialogueListSchema(
                dialogues=[
                    DialogueSchema.model_validate(dialogue)
                    for dialogue in dialogues
                ]
            )


    async def get_dialogue(self, chat_id: UUID, *, user_id: UUID) -> DialogueSchema:
        """Получить диалог по chat_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                select(
                    DialoguePSQL.chat_id,
                    DialoguePSQL.user_id,
                    DialoguePSQL.name,
                    DialoguePSQL.created_at,
                    DialoguePSQL.updated_at,
                )
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
            )

            dialogue = result.one_or_none()
            if dialogue is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found",
                )

            return DialogueSchema.model_validate(dialogue)


    async def create_dialogue(
        self,
        user_id: UUID
    ) -> DialogueWithMessagesSchema:
        """Создать диалог по user_id"""

        async with self.SessionLocal() as session:
            # Синхронизируем создание диалога с удалением аккаунта.
            owner = await session.scalar(
                select(UserPSQL.user_id).where(UserPSQL.user_id == user_id)
                # блокирует выбранные строки в базе до commit() или rollback(),
                # защищая данные от гонок при параллельных изменениях
                .with_for_update(read=True, key_share=True)
            )
            if owner is None:
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Требуется вход")
            chat_id = uuid4()
            dialogue = DialoguePSQL(
                chat_id=chat_id,
                user_id=user_id,
                messages=[],
                created_at=datetime.now(),
                updated_at=datetime.now()
            )

            session.add(dialogue)

            await session.commit()
            await session.refresh(dialogue)

            return DialogueWithMessagesSchema(
                chat_id=dialogue.chat_id,
                user_id=dialogue.user_id,
                messages=[],
                name=dialogue.name,
                created_at=dialogue.created_at,
                updated_at=dialogue.updated_at,
            )


    async def change_dialogue_name(
        self,
        chat_id: UUID,
        name: str,
        *,
        user_id: UUID,
    ) -> DialogueSchema:
        """Изменить имя диалога по chat_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                update(DialoguePSQL)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .values(
                    name=name,
                    updated_at=datetime.now(),
                )
                .returning(
                    DialoguePSQL.chat_id,
                    DialoguePSQL.user_id,
                    DialoguePSQL.name,
                    DialoguePSQL.created_at,
                    DialoguePSQL.updated_at,
                )
            )

            dialogue = result.one_or_none()

            if not dialogue:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found"
                )

            await session.commit()

            return DialogueSchema.model_validate(dialogue)


    async def delete_dialogue(
        self,
        chat_id: UUID,
        *,
        user_id: UUID
    ) -> None:
        """Удалить диалог по chat_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                update(DialoguePSQL)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .values(
                    active=False,
                    updated_at=datetime.now(),
                )
                .returning(
                    DialoguePSQL.chat_id,
                    DialoguePSQL.active,
                )
            )
            
            dialogue = result.one_or_none()
            
            if not dialogue:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found"
                )

            await session.commit()


    async def get_message_list(self, chat_id: UUID, *, user_id: UUID) -> MessageListSchema:
        """Получить список сообщений в диалоге с chat_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                select(DialoguePSQL.messages)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
            )

            messages = result.scalar_one_or_none()

            if messages is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found"
                )

            return MessageListSchema(
                messages=[
                    MessageSchemaBD.model_validate(message)
                    for message in messages
                ]
            )


    async def get_message_list_for_front(
        self,
        chat_id: UUID,
        *,
        user_id: UUID
    ) -> MessageListSchema:
        """Получить список сообщений в диалоге с chat_id"""

        messages_list = await self.get_message_list(chat_id=chat_id, user_id=user_id)

        return MessageListSchema(
            messages=[
                MessageSchemaBD.model_validate(message)
                for message in messages_list.messages
                if message.role in (Role.USER, Role.ASSISTANT) and message.content
            ]
        )


    async def create_message(
        self,
        chat_id: UUID,
        message_data: Message,
        *,
        user_id: UUID,
    ) -> MessageSchemaBD:
        """Лимит и вопрос фиксируются вместе до первого обращения к LLM."""
        is_question = message_data.role == Role.USER
        if is_question and not message_data.content.strip():
            raise HTTPException(422, "Сообщение не может быть пустым")

        async with self.SessionLocal.begin() as session:
            # Сначала пользователь, затем диалог - как при удалении аккаунта
            role = await quotas.current_role(session, user_id) if is_question else None
            result = await session.execute(
                select(DialoguePSQL.messages)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .with_for_update()
            )

            messages = result.scalar_one_or_none()

            if messages is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found"
                )

            now = datetime.now().isoformat()

            new_message = {
                "message_id": str(uuid4()),
                "content": message_data.content,
                "created_at": now,
                "updated_at": now,
                "role": message_data.role,
            }
            
            if message_data.tool_calls:
                new_message["tool_calls"] = message_data.tool_calls

            if message_data.tool_call_id:
                new_message["tool_call_id"] = message_data.tool_call_id

            if is_question and role not in (UserRole.USER, UserRole.ADMIN):
                await quotas.charge_guest(session, user_id)
            messages.append(new_message)
            
            await session.execute(
                update(DialoguePSQL)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .values(
                    messages=messages,
                    updated_at=datetime.now(),
                )
            )

            return MessageSchemaBD.model_validate(new_message)

    async def get_usage(self, user_id: UUID) -> quotas.Usage:
        async with self.SessionLocal() as db:
            return await quotas.read_usage(db, user_id)

    async def get_guest_usage(self) -> quotas.GuestSummary:
        async with self.SessionLocal() as db:
            return await quotas.read_total(db)

    async def title_source(self, chat_id: UUID, user_id: UUID, message: str) -> str:
        async with self.SessionLocal.begin() as db:
            role = await quotas.current_role(db, user_id)
            # Блокируем запись до фиксации флага, затем освобождаем до вызова LLM.
            dialogue = await db.scalar(
                select(DialoguePSQL).where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                ).with_for_update()
            )
            if dialogue is None:
                raise HTTPException(404, "Диалог не найден")
            if role in (UserRole.USER, UserRole.ADMIN):
                return message

            if dialogue.title_generation_used:
                raise HTTPException(409, "Попытка генерации названия уже использована")

            for item in dialogue.messages:
                if item.get("role") == Role.USER and item.get("content", "").strip():
                    dialogue.title_generation_used = True
                    return item["content"]

            raise HTTPException(409, "Сначала отправьте сообщение в этот диалог")


    async def delete_message_list(
        self,
        chat_id: UUID,
        messages_id_list_to_remove: list[UUID],
        *,
        user_id: UUID,
    ) -> DeleteMessageListSchema:
        """Удалить сообщение по chat_id и списку message_id"""

        async with self.SessionLocal() as session:
            result = await session.execute(
                select(DialoguePSQL.messages)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .with_for_update()
            )

            messages = result.scalar_one_or_none()

            if messages is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Dialogue with given chat_id not found"
                )

            # Преобразуем входящий список UUID в список строк
            ids_to_remove = { str(message_id) for message_id in messages_id_list_to_remove }

            remaining_messages = []
            removed_ids = set()

            for message in messages:
                message_id = message.get("message_id")

                if message_id in ids_to_remove:
                    removed_ids.add(message_id)
                else:
                    remaining_messages.append(message)

            # Что реально удалили
            deleted = list(removed_ids)

            # Что не нашли
            not_found = list(ids_to_remove - removed_ids)

            # Удаление сообщений
            await session.execute(
                update(DialoguePSQL)
                .where(
                    DialoguePSQL.chat_id == chat_id,
                    DialoguePSQL.user_id == user_id,
                    DialoguePSQL.active.is_(True),
                )
                .values(
                    messages=remaining_messages,
                    updated_at=datetime.now(),
                )
            )

            await session.commit()

            return { "delete": deleted, "not_found": not_found }


    async def register_user(self, username: str, password_hash: str) -> UUID | None:
        """Регистрация пользователя"""

        # При совпадении логина, в том числе при конкурентной регистрации, вернуть None
        async with self.SessionLocal.begin() as db:
            statement = (
                insert(UserPSQL)
                .values(username=username, password_hash=password_hash)
                .on_conflict_do_nothing(index_elements=[UserPSQL.username])
                .returning(UserPSQL.user_id)
            )
            return (await db.execute(statement)).scalar_one_or_none()


    async def get_login_credentials(self, username: str) -> tuple[UUID, str] | None:
        """Получение секретов"""

        async with self.SessionLocal() as db:
            statement = select(UserPSQL.user_id, UserPSQL.password_hash).where(
                UserPSQL.username == username
            )
            row = (await db.execute(statement)).one_or_none()
            return (row.user_id, row.password_hash) if row else None


    async def create_auth_session(self, user_id: UUID, token_hash: str, expires_at: datetime):
        """Авторизация"""

        async with self.SessionLocal.begin() as db:
            db.add(AuthSessionPSQL(
                user_id=user_id, token_hash=token_hash, expires_at=expires_at,
            ))


    async def get_auth_session(self, token_hash: str):
        """Получение авторизационной сессии"""

        async with self.SessionLocal() as db:
            statement = (
                select(
                    AuthSessionPSQL.session_id,
                    UserPSQL.user_id,
                    UserPSQL.username,
                    UserPSQL.role,
                )
                .join(UserPSQL, UserPSQL.user_id == AuthSessionPSQL.user_id)
                .where(
                    AuthSessionPSQL.token_hash == token_hash,
                    AuthSessionPSQL.expires_at > func.now()
                )
            )
            row = (await db.execute(statement)).mappings().one_or_none()
            return dict(row) if row else None


    async def revoke_auth_session(self, token_hash: str) -> None:
        """Выход из лк - удаление сессии"""

        async with self.SessionLocal.begin() as db:
            await db.execute(
                delete(AuthSessionPSQL).where(AuthSessionPSQL.token_hash == token_hash)
            )

    # Управление пользователями
    async def get_users(self) -> list[dict]:
        async with self.SessionLocal() as db:
            rows = await db.execute(
                select(UserPSQL.user_id, UserPSQL.username, UserPSQL.role)
                .order_by(UserPSQL.username)
            )
            return [dict(row) for row in rows.mappings()]

    @staticmethod
    async def _lock_users_for_admin(
        db: AsyncSession, admin_id: UUID, user_id: UUID
    ) -> dict[UUID, UserRole]:
        """Блокируем администраторов и целевую запись в одном порядке до commit."""
        rows = await db.execute(
            select(UserPSQL.user_id, UserPSQL.role)
            .where((UserPSQL.role == UserRole.ADMIN) | (UserPSQL.user_id == user_id))
            .order_by(UserPSQL.user_id)
            .with_for_update()
        )
        roles = {row.user_id: row.role for row in rows}
        # Пока запрос ждал блокировку, инициатор мог потерять права.
        if roles.get(admin_id) != UserRole.ADMIN:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Недостаточно прав")
        if user_id not in roles:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Пользователь не найден")
        return roles

    async def create_user(
        self, admin_id: UUID, username: str, password_hash: str, role: UserRole
    ) -> dict:
        async with self.SessionLocal.begin() as db:
            await self._lock_users_for_admin(db, admin_id, admin_id)
            result = await db.execute(
                insert(UserPSQL)
                .values(username=username, password_hash=password_hash, role=role)
                .on_conflict_do_nothing(index_elements=[UserPSQL.username])
                .returning(UserPSQL.user_id, UserPSQL.username, UserPSQL.role)
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Этот логин уже занят")
            return dict(row)

    async def change_user_role(
        self, admin_id: UUID, user_id: UUID, role: UserRole
    ) -> dict:
        async with self.SessionLocal.begin() as db:
            roles = await self._lock_users_for_admin(db, admin_id, user_id)
            if roles[user_id] == UserRole.ADMIN and role != UserRole.ADMIN:
                if sum(r == UserRole.ADMIN for r in roles.values()) == 1:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT,
                        "Нельзя понизить роль последнего администратора",
                    )
            result = await db.execute(
                update(UserPSQL).where(UserPSQL.user_id == user_id)
                .values(role=role)
                .returning(UserPSQL.user_id, UserPSQL.username, UserPSQL.role)
            )
            return dict(result.mappings().one())

    async def delete_user(self, admin_id: UUID, user_id: UUID) -> None:
        async with self.SessionLocal.begin() as db:
            await self._lock_users_for_admin(db, admin_id, user_id)
            # Инициатор остаётся администратором, поэтому последний не исчезнет.
            if admin_id == user_id:
                raise HTTPException(status.HTTP_409_CONFLICT, "Нельзя удалить свой аккаунт")
            await db.execute(delete(DialoguePSQL).where(DialoguePSQL.user_id == user_id))
            # auth_sessions удаляются по ON DELETE CASCADE.
            await db.execute(delete(UserPSQL).where(UserPSQL.user_id == user_id))
