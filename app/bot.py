import asyncio
import hashlib
import secrets
from contextlib import aclosing
from datetime import datetime, timedelta, timezone
import math

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from uuid import UUID
from collections.abc import AsyncGenerator
import yaml

from app.schemas import (
    MessageSchemaBD,
    MessageListSchema,
    Message,
    DeleteMessageListSchema,
    Role,
    Tool,
    DialogueWithMessagesSchema,
    DialogueSchema,
    DialogueListSchema,
    Delta,
    DeltaType
)

from app.tools.chunking_md_file import create_knowlege_library_from_markdown, ChunkPath, save_chunks
from app.tools.search_chunks_by_paths_tool import search_chunks_by_paths, ChunkSearchResult
from app.tools.search_paths_by_word_tool import search_chunk_paths_by_word


TOKEN_LENGTH = 3  # эвристическая прикидка, сколько в токене символов.
# лимит контекста сообщений в токенах. за токен эвристически считаем
# TOKEN_LENGTH символа
MAX_MESSAGE_TOKENS = 15000
SESSION_TTL = timedelta(days=7)
_password_hasher = PasswordHasher()
_dummy_password_hash = _password_hasher.hash(secrets.token_urlsafe(32))


def _session_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def estimate_text_tokens(text: str) -> int:
    """Оценить число токенов из эвристического расчёта: один токен на TOKEN_LENGTH символа"""
    return math.ceil(len(text) / TOKEN_LENGTH)


class Bot:
    def __init__(self, llm_provider, db_provider, doc_path_list):
        self.llm_provider = llm_provider
        self.db_provider = db_provider

        # база знаний
        self.knowlege_library, headings_tree = create_knowlege_library_from_markdown(
            doc_path_list)

        with open("app/prompts.yaml") as file:
            self.prompts = yaml.safe_load(file)["prompts"]

        # в системный промпт добавим дерево заголовков базы знаний
        self.prompts["system_prompt_search_assistant"] = self.prompts["system_prompt_search_assistant"].replace(
            "{headings_tree}",
            headings_tree,
        )

        # список инструментов
        self.tools = {
            "search_chunks_by_paths": self.search_chunks_by_paths,
            "search_chunk_paths_by_word": self.search_chunk_paths_by_word,
        }


    def search_chunks_by_paths(
            self, paths: list[ChunkPath]) -> ChunkSearchResult:
        """
        Получить чанки по точному совпадению полных путей и пути не вместившихся чанков.
        Суммарный контент возвращаемых чанков 15000.

        Передай объекты путей из search_chunk_paths_by_word без изменений.
        Например: [{"fileName": "арка_декатрис", "h1": "#История", "part": 1}].

        Результат следует порядку запрошенных путей.
        Неизвестные пути пропускаются, повторные пути игнорируются.
        Если одному пути соответствуют несколько чанков,
        возвращаются все они в порядке исходного документа.
        Чанки, не помещающиеся в оставшийся лимит, пропускаются.
        Содержимое чанков не обрезается.
        """
        return search_chunks_by_paths(
            knowlege_library=self.knowlege_library,
            paths=paths,
        )


    def search_chunk_paths_by_word(
        self,
        search_str: str = "",
        full_word: bool = False,
        case_sensitive: bool = False,
        regex: str = "",
    ) -> list[ChunkPath]:
        """
        Найти пути чанков по тексту или регулярному выражению.

        search_str: строка для поиска.
        regex: непустое выражение имеет приоритет над search_str.
        full_word: запрещает соседние буквы, цифры и подчёркивания.
        case_sensitive: включает учёт регистра.

        Поиск выполняется по заголовкам h1–h6 и тексту чанков.
        Для поиска по названию раздела достаточно передать search_str.
        Пустой запрос возвращает пустой список.
        Каждый найденный путь возвращается один раз.
        """
        return search_chunk_paths_by_word(
            knowlege_library=self.knowlege_library,
            search_str=search_str,
            full_word=full_word,
            case_sensitive=case_sensitive,
            regex=regex,
        )


    def format_history(
        self,
        history: list[Message]
    ) -> list[Message]:
        """
        Форматируем историю сообщений.
        Если история превышает MAX_MESSAGE_TOKENS, удаляем все сообщения/обращения tools.
        
        todo на будущее: если контекст превышен, даже если удалить tools, то надо что-то делать с сообщениями пользователь/ассистент
        """

        token_len = 0

        # Оценим число токенов списка сообщений
        for message in history:
            token_len += estimate_text_tokens(message.content or "")

            if (message.tool_calls):
                # преващаем tool_calls в JSON строку, включая имена инструментов и
                # их аргументы
                tool_calls_json = message.model_dump_json(include={"tool_calls"})
                token_len += estimate_text_tokens(tool_calls_json)

        # удаляем ненужные сообщения при превышении контекста
        if (token_len > MAX_MESSAGE_TOKENS):
            print("удалили контекст")
            new_history = [
                message for message in history if (message.role != Role.TOOL and not message.tool_calls)
            ]
            return new_history
        else:
            return history


    def search_assistant(
        self,
        # переписка до текущего вопроса
        history: list[Message],
        # текущий вопрос
        current_turn: Message,
        # текущие обращения к tools и ответы от tools
        current_tool_messages: list[Message],
    ) -> list[Message]:
        """
        Ассистент поиска по базе знаний с использованием tools.
        Дает ответ на основании собранной информации
        """

        # системный промпт, добавляемый в начало контекста
        initial_system_message: Message = Message(
            role=Role.SYSTEM,
            content=self.prompts["system_prompt_search_assistant"],
        )

        context = [
            initial_system_message,
            *history,
            current_turn,
            *current_tool_messages,
        ]
        
        return context
        

    def answer_assistant(
        self,
        # переписка до текущего вопроса
        history: list[Message],
        # текущий вопрос
        current_turn: Message,
        # текущие обращения к tools и ответы от tools
        current_tool_messages: list[Message],
    ) -> list[Message]:
        """
        Ассистент для ответа по имеющимся данным. Не использует tools.
        """
        
        # системный промпт, добавляемый в начало контекста
        initial_system_message: Message = Message(
            role=Role.SYSTEM,
            content=self.prompts["system_prompt_answer_assistant"],
        )
        
        tool_result_str = "\n".join(message.content for message in current_tool_messages if message.content)
        
        # системный промпт с контентом из ответов tool
        system_message_with_tool_result: Message = Message(
            role=Role.SYSTEM,
            content=f"Используй эту информацию, чтобы найти ответ на вопрос пользователя: {tool_result_str}",
        )

        context = [
            initial_system_message,
            *history,
            system_message_with_tool_result,
            current_turn,
        ]
        
        return context


    async def process_messages(
        self,
        messages: list[Message],
        # максимальное количество обращений к инструментам
        # (всего, не каждого по отдельности)
        max_steps=6
    ) -> AsyncGenerator[Message | Delta, None]:
        """Отдаёт события delta/reset для клиента и полные сообщения для записи в БД."""
        try:
            # переписка до текущего вопроса
            history = self.format_history(messages[:-1])
            # текущий вопрос
            current_turn = messages[-1]
            # текущие обращения к tools и ответы от tools
            current_tool_messages: list[Message] = []
            context = self.search_assistant(history, current_turn, current_tool_messages)

            for i in range(max_steps + 1):
                print("ИТЕРАЦИЯ: ", i)

                is_final_step = i == max_steps
                available_tools = self.tools

                if is_final_step:
                    print("превысили количество допустимых шагов")
                    # на последнем шаге не даем llm никаких инструментов
                    available_tools = {}
                    context = self.answer_assistant(history, current_turn, current_tool_messages)

                parts: list[str] = []
                tool = None

                # обращение к LLM
                chunks = self.llm_provider.stream_completion_with_tools_async(
                    context, available_tools)

                async with aclosing(chunks):
                    async for chunk in chunks:
                        if isinstance(chunk, Tool):
                            tool = chunk
                        else:
                            parts.append(chunk)
                            yield {"type": DeltaType.DELTA, "text": chunk}

                if tool is None:
                    yield Message(role=Role.ASSISTANT, content="".join(parts))
                    return

                # на финальном шаге нет вызовов инструментов, не идем дальше
                if is_final_step:
                    # До вызова инструмента модель могла вывести черновик в чат
                    if parts:
                        yield {"type": DeltaType.RESET}

                    text = (
                        f"После {max_steps} шагов поиска на этапе подготовки ответа "
                        f"провайдер вернул запрос инструмента «{
                            tool.tool_name}». "
                        "Лимит вызовов исчерпан."
                    )
                    yield {"type": DeltaType.DELTA, "text": text}
                    yield Message(role=Role.ASSISTANT, content=text)
                    return

                # Текст до вызова инструмента был черновиком этого шага
                if parts:
                    yield {"type": DeltaType.RESET}

                # формируем сообщение ассистента с вызовом инструмента
                call = self.llm_provider.tool_to_assistant_message(tool)

                # обращаемся к инструменту
                result = self.tools[tool.tool_name](**tool.arguments)
                print("response.tool_name: ", tool.tool_name)
                # формируем сообщение - ответ от tools
                reply = Message(
                    role=Role.TOOL, content=str(result), tool_call_id=tool.tool_call_id,
                )
                current_tool_messages.extend([call, reply])
                context.extend([call, reply])
                # выбрасываем сообщение от LLM на запрос tool, оно будет
                # записано в базу
                yield call
                # выбрасываем сообщение - ответ от tools, оно будет записано в
                # базу
                yield reply

        except Exception as e:
            raise Exception(f"Ошибка при запросе к LLM: {str(e)}") from e


    # =================== CRUD =================== #

    async def get_message_list(self, chat_id: UUID, *,
                               user_id: UUID) -> MessageListSchema:
        messages = await self.db_provider.get_message_list(chat_id, user_id=user_id)
        return messages

    async def get_message_list_for_front(
            self, chat_id: UUID, *, user_id: UUID) -> MessageListSchema:
        messages = await self.db_provider.get_message_list_for_front(chat_id, user_id=user_id)
        return messages

    async def create_message(
        self, chat_id: UUID,
        message: Message,
        *,
        user_id: UUID,
    ) -> MessageSchemaBD:
        new_message = await self.db_provider.create_message(chat_id, message, user_id=user_id)
        return new_message

    async def delete_message_list(
        self,
        chat_id: UUID,
        message_list: list[UUID],
        *,
        user_id: UUID,
    ) -> DeleteMessageListSchema:
        response = await self.db_provider.delete_message_list(chat_id, message_list, user_id=user_id)
        return response

    async def get_dialogue_list(
        self,
        user_id: UUID
    ) -> DialogueListSchema:
        dialogues = await self.db_provider.get_dialogue_list(user_id)
        return dialogues

    async def get_dialogue(
        self,
        chat_id: UUID,
        *,
        user_id: UUID,
    ) -> DialogueSchema:
        return await self.db_provider.get_dialogue(chat_id, user_id=user_id)

    async def create_dialogue(
        self,
        user_id: UUID
    ) -> DialogueWithMessagesSchema:
        new_dialogue = await self.db_provider.create_dialogue(user_id)
        return new_dialogue

    async def change_dialogue_name(
        self,
        chat_id: UUID,
        name: str,
        *,  # все параметры справа от "*" нужно передавать по имени
        user_id: UUID,
    ) -> DialogueSchema:
        edit_dialogue = await self.db_provider.change_dialogue_name(chat_id, name, user_id=user_id)
        return edit_dialogue

    async def generate_dialogue_name(self, message: str) -> str:
        return await self.llm_provider.generate_dialogue_name_async(message)

    async def delete_dialogue(self, chat_id: UUID, *, user_id: UUID) -> None:
        await self.db_provider.delete_dialogue(chat_id, user_id=user_id)

    async def register_user(self, username: str, password: str) -> UUID | None:
        password_hash = await asyncio.to_thread(_password_hasher.hash, password)
        return await self.db_provider.register_user(username, password_hash)

    async def login_user(self, username: str, password: str) -> str | None:
        credentials = await self.db_provider.get_login_credentials(username)
        password_hash = credentials[1] if credentials else _dummy_password_hash
        try:
            await asyncio.to_thread(_password_hasher.verify, password_hash, password)
        except VerifyMismatchError:
            return None
        if credentials is None:
            return None

        token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + SESSION_TTL
        await self.db_provider.create_auth_session(
            credentials[0], _session_digest(token), expires_at,
        )
        return token

    async def get_auth_session(self, token: str):
        return await self.db_provider.get_auth_session(_session_digest(token))

    async def logout_user(self, token: str) -> None:
        await self.db_provider.revoke_auth_session(_session_digest(token))
