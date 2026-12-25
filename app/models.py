from sqlalchemy import ForeignKey, Enum as SQLAlchemyEnum
from sqlalchemy import Column, String, DateTime, JSON, Boolean, Date, Integer
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base
import uuid

from sqlalchemy.ext.mutable import MutableList

from app.schemas import UserRole


Base = declarative_base()


class DialoguePSQL(Base):
    __tablename__ = "dialogues"

    chat_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    name = Column(String, default="Новый диалог")
    messages = Column(MutableList.as_mutable(JSON), default=list)
    active = Column(Boolean, default=True, nullable=False)
    title_generation_used = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=True)


class UserPSQL(Base):
    __tablename__ = "users"

    user_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username = Column(String(64), nullable=False, unique=True)
    password_hash = Column(String, nullable=False)
    role = Column(
        SQLAlchemyEnum(
            UserRole,
            name="user_role",
            values_callable=lambda roles: [role.value for role in roles],
        ),
        nullable=False,
        default=UserRole.GUEST,
        server_default=UserRole.GUEST.value,
    )


class AuthSessionPSQL(Base):
    __tablename__ = "auth_sessions"

    session_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    token_hash = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)


class DailyMessageUsage(Base):
    """Личный расход в роли guest за сутки. Время Мск"""
    __tablename__ = "daily_message_usage"

    usage_date = Column(Date, primary_key=True)
    user_id = Column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"),
        primary_key=True
    )
    message_count = Column(Integer, nullable=False)


class DailyGuestUsage(Base):
    """Общий расход сохраняется и после удаления аккаунта."""
    __tablename__ = "daily_guest_usage"

    usage_date = Column(Date, primary_key=True)
    message_count = Column(Integer, nullable=False)
