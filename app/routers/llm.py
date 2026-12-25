import json
import logging
import os
from collections.abc import AsyncGenerator
from contextlib import aclosing, contextmanager
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, WebSocket, WebSocketDisconnect

from app.schemas import Role, Message, MessageListSchema, MessageSchemaBD, DialogueSchema
from app.providers.init_providers import BOT
from .auth import COOKIE_NAME, CurrentSession, get_current_session


router = APIRouter()
SessionDep = Annotated[CurrentSession, Depends(get_current_session)]


logger = logging.getLogger(__name__)
active_chats: set[UUID] = set()


@contextmanager
def generation_slot(chat_id: UUID):
    # Между проверкой и добавлением нет await. Область действия — один worker
    if chat_id in active_chats:
        raise HTTPException(409, "В этом диалоге уже генерируется ответ")
    active_chats.add(chat_id)

    try:
        yield
    finally:
        active_chats.discard(chat_id)


async def generate_turn(
    chat_id: UUID,
    user_id: UUID,
    message: str,
) -> AsyncGenerator[dict[str, str] | MessageSchemaBD, None]:
    """Отдаёт события предпросмотра, затем сохранённый ответ ассистента."""
    with generation_slot(chat_id):
        # сперва запишем в БД сообщение от пользователя
        await BOT.create_message(chat_id, Message(role=Role.USER, content=message), user_id=user_id)
        # запросим весь список сообщений диалога из БД
        history: MessageListSchema = await BOT.get_message_list(chat_id, user_id=user_id)
        replies = BOT.process_messages(history.to_raw_messages())
        saved = None

        async with aclosing(replies):
            async for reply in replies:
                if isinstance(reply, Message):
                    saved = await BOT.create_message(chat_id, reply, user_id=user_id)
                else:
                    yield reply

    if saved is None:
        raise RuntimeError("Генерация завершилась без ответа")
    yield saved


@router.post("/llm/generate_with_tools", response_model=Message)
async def generate_message_with_tools(
    chat_id: UUID,
    session: SessionDep,
    message: str = Body(..., embed=True),
):
    """Отправить сообщения из диалога с chat_id в LLM с tools и получить сгенерированный ответ"""

    # HTTP-клиент получает одно сообщение, когда генерация и запись в БД завершены.
    async with aclosing(generate_turn(chat_id, session.user_id, message)) as events:
        async for event in events:
            if isinstance(event, MessageSchemaBD):
                return event


async def _send_event(ws: WebSocket, event: dict[str, Any] | MessageSchemaBD) -> bool:
    """Возвращает False, если клиент отключился во время отправки."""
    if isinstance(event, MessageSchemaBD):
        event = {"type": "done", "message": event.model_dump(mode="json", exclude_none=True)}
    try:
        await ws.send_json(event)
    except (WebSocketDisconnect, OSError):
        return False
    return True


@router.websocket("/llm/ws/{chat_id}")
async def stream_message(ws: WebSocket, chat_id: UUID):
    """
        Сокет для генерации и стриминг аутпута.
        Одно соединение обслуживает один запрос генерации.
    """

    origins = {item.strip() for item in os.getenv("WS_ALLOWED_ORIGINS", "").split(",") if item.strip()}
    
    print("ws.headers.get(origin)", ws.headers.get("origin"))

    if ws.headers.get("origin") not in origins:
        await ws.close(code=1008)
        return

    try:
        session = await get_current_session(ws.cookies.get(COOKIE_NAME))
        await BOT.get_dialogue(chat_id, user_id=session.user_id)
    except HTTPException:
        await ws.close(code=1008)
        return

    await ws.accept()

    connected = True
    code = 1000

    try:
        frame = await ws.receive()

        if frame["type"] == "websocket.disconnect":
            connected = False
            return

        try:
            body = json.loads(frame.get("text") or "")
        except json.JSONDecodeError:
            body = None

        message = body.get("message") if isinstance(body, dict) else None

        if not isinstance(message, str) or not message.strip():
            code = 1008
            connected = await _send_event(
                ws, {"type": "error", "message": "Ожидается JSON с непустой строкой message"},
            )
            return

        # Сессия могла истечь, пока клиент держал соединение открытым.
        session = await get_current_session(ws.cookies.get(COOKIE_NAME))

        events = generate_turn(chat_id, session.user_id, message)

        async with aclosing(events):
            async for event in events:
                # После отключения дочитываем генератор, чтобы сохранить ответ в БД.
                if connected:
                    connected = await _send_event(ws, event)

    except HTTPException as exc:
        code = 1008
        if connected:
            if exc.status_code == 429 and isinstance(exc.detail, dict):
                connected = await _send_event(ws, {"type": "error", "status": 429, **exc.detail})
            else:
                connected = await _send_event(ws, {"type": "error", "message": str(exc.detail)})

    except Exception:
        code = 1011
        logger.exception("Ошибка генерации для диалога %s", chat_id)
        if connected:
            connected = await _send_event(ws, {"type": "error", "message": "Не удалось завершить генерацию"})

    finally:
        if connected:
            try:
                await ws.close(code=code)
            except (WebSocketDisconnect, OSError):
                pass


@router.put("/llm/generate_dialogue_name/{chat_id}", response_model=DialogueSchema)
async def generate_dialogue_name(
    chat_id: UUID,
    session: SessionDep,
    message: str = Body(..., embed=True),
):
    """Сгенерировать имя диалога по chat_id и первому сообщению пользователя"""

    source = await BOT.title_source(chat_id, session.user_id, message)
    new_dialogue_name = await BOT.generate_dialogue_name(source)

    return await BOT.change_dialogue_name(chat_id, new_dialogue_name, user_id=session.user_id)
