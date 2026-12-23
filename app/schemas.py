from pydantic import BaseModel
from datetime import datetime
from uuid import UUID
from enum import Enum
from typing import Any, Dict


class UserRole(str, Enum):
    """Роль учётной записи Магнуса."""
    GUEST = "guest"
    USER = "user"
    ADMIN = "admin"


class Role(str, Enum):
    """
        Роли создателя сообщения.
        user - от пользователя,
        assistant - от LLM,
        system - системный,
        tool - от инструмента (к примеру, фрагмент текста из базы знаний)
    """
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


class Message(BaseModel):
    """Краткая схема сообщения"""
    content: str
    role: Role
    tool_call_id: str | None = None
    tool_calls: list[dict[str, Any]] | None = None


class MessageSchemaBD(Message):
    """Полная схема сообщения для записи в БД"""
    message_id: str
    created_at: str
    updated_at: str

    class Config:
        from_attributes = True


class MessageListSchema(BaseModel):
    """Схема списка сообщений. Внутри полная схема сообщений"""
    messages: list[MessageSchemaBD]

    def to_raw_messages(self) -> list[Message]:
        return [Message.model_validate(m) for m in self.messages]


class DeleteMessageListSchema(BaseModel):
    """
        Схема ответа при удалении сообщений из диалога.
        В delete - успешно удаленные uuid сообщений,
        в not_found - ненайденные uuid сообщений у указанного диалога
    """
    delete: list[str]
    not_found: list[str]


class DialogueWithMessagesSchema(BaseModel):
    """Схема диалога"""
    chat_id: UUID
    user_id: UUID
    messages: list[MessageSchemaBD]
    name: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DialogueWithMessagesListSchema(BaseModel):
    """Схема списка диалога"""
    dialogues: list[DialogueWithMessagesSchema]


class DialogueSchema(BaseModel):
    """Схема диалога без сообщений"""
    chat_id: UUID
    user_id: UUID
    name: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DialogueListSchema(BaseModel):
    """Схема списка диалога без сообщений"""
    dialogues: list[DialogueSchema]


class Tool(BaseModel):
    """Схема инструментов"""
    tool_name: str
    arguments: Dict[str, Any]
    tool_call_id: str | None = None


class DeltaType(str, Enum):
    """
        Типы дельты
        delta - llm отдал чанк
        reset - llm закончил выдачу чанков
    """
    DELTA = "delta"
    RESET = "reset"


class Delta():
    """Схема чанка из llm при стриминг аутпуте"""
    type: DeltaType
    text: str


class ToolCallError(ValueError):
    """Ошибка в описании или аргументах вызова инструмента."""
