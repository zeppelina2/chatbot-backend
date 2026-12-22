from contextlib import aclosing
from collections.abc import AsyncGenerator
from typing import Any
from ollama import AsyncClient
import yaml
from uuid import uuid4
import json
from pydantic import ValidationError

from app.schemas import Message, Role, Tool, ToolCallError


class OllamaLLMProvider:
    """
    Провайдер для работы с Ollama LLM.

    Обеспечивает асинхронные методы для генерации ответов
    через локально запущенный Ollama сервер
    """

    def __init__(self, ollama_url: str, ollama_model: str, ollama_timeout: int):
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.ollama_timeout = ollama_timeout
        with open("app/prompts.yaml") as file:
            self.prompts = yaml.safe_load(file)["prompts"]

        # Асинхронный клиент
        self.async_client = AsyncClient(
            host=ollama_url,
            timeout=ollama_timeout
        )


    def prepare_messages_for_ollama(
        self,
        messages: list[Message],
    ) -> list[dict[str, Any]]:
        prepared_messages: list[dict[str, Any]] = []

        # Связываем сохранённый ID вызова с именем инструмента.
        tool_names_by_id: dict[str, str] = {}

        for message in messages:
            prepared: dict[str, Any] = {
                "role": message.role,
                "content": message.content or "",
            }

            if message.tool_calls:
                ollama_tool_calls = []

                for call in message.tool_calls:
                    function = call["function"]
                    arguments = function["arguments"]

                    # Поддерживаем и новый формат, и старые словари.
                    if isinstance(arguments, str):
                        arguments = json.loads(arguments)

                    call_id = call.get("id")

                    if call_id:
                        tool_names_by_id[call_id] = function["name"]

                    ollama_tool_calls.append({
                        "function": {
                            "name": function["name"],
                            "arguments": arguments,
                        },
                    })

                prepared["tool_calls"] = ollama_tool_calls

            if message.role == Role.TOOL:
                tool_name = tool_names_by_id.get(message.tool_call_id)

                if tool_name:
                    prepared["tool_name"] = tool_name

            prepared_messages.append(prepared)

        return prepared_messages


    async def stream_completion_with_tools_async(
        self,
        messages: list[Message],
        tools: dict[str, Any],
    ) -> AsyncGenerator[str | Tool, None]:
        """Отдаёт фрагменты текста и, если модель запросила инструмент, один Tool в конце."""
        stream = await self.async_client.chat(
            model=self.ollama_model,
            messages=self.prepare_messages_for_ollama(messages),
            tools=list(tools.values()),
            stream=True,
            think=False,
            options={
                "num_ctx": 98304,
            },
        )
        first_call = None
        finished = False

        try:
            async with aclosing(stream): # асинхронный контекстный менеджер
            # aclosing(stream) закрывает поток ответа, полученный от self.async_client.chat(..., stream=True)
            # по сути aclosing заменяет try: ... finally: await stream.aclose() на следующий код
                async for chunk in stream:
                    if chunk.message.tool_calls and first_call is None:
                        first_call = chunk.message.tool_calls[0]
                    if chunk.message.content and first_call is None:
                        yield chunk.message.content
                    if chunk.done:
                        # print(
                        #     f"Ollama prompt tokens: {chunk.prompt_eval_count}\n"
                        #     f"Загрузка модели: {(chunk.load_duration or 0) / 1e9:.2f} сек.\n"
                        #     f"Обработка контекста: {(chunk.prompt_eval_duration or 0) / 1e9:.2f} сек.\n"
                        #     f"Генерация ответа: {(chunk.eval_duration or 0) / 1e9:.2f} сек.\n"
                        #     f"Общее время: {(chunk.total_duration or 0) / 1e9:.2f} сек."
                        # )

                        finished = True
                        break

        except ValidationError as exc:
            # SDK может проверить структуру вызова до выдачи очередного chunk.
            if not all("tool_calls" in err["loc"] for err in exc.errors()):
                raise
            raise ToolCallError(
                "Проверь имя инструмента и передай аргументы как JSON-объект."
            ) from exc

        if not finished:
            raise RuntimeError("Поток Ollama завершился без финального события")

        if first_call is None:
            return

        name = first_call.function.name
        arguments = first_call.function.arguments
        call_id = f"call_{uuid4().hex}"

        if not isinstance(name, str) or not name.strip():
            raise ToolCallError("Укажи имя инструмента из списка доступных.")

        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as exc:
                raise ToolCallError(
                    f"Неверный JSON аргументов (строка {exc.lineno}, "
                    f"столбец {exc.colno}). Передай один полный JSON-объект."
                ) from exc

        if not isinstance(arguments, dict):
            raise ToolCallError("Аргументы должны быть JSON-объектом. Без аргументов передай {}.")

        try:
            tool = Tool(tool_name=name, arguments=arguments, tool_call_id=call_id)
        except ValidationError as exc:
            raise ToolCallError("Проверь имя и структуру аргументов по схеме.") from exc

        yield tool

    # функция берет json и делает из него строку
    @staticmethod # это значит, что self не нужен
    def tool_to_str(tool: Tool) -> str:
        return tool.model_dump_json(indent=2, ensure_ascii=False)


    # метод, генерирующий имя для диалога
    async def generate_dialogue_name_async(
        self,
        message: str,
    ) -> str:
        # контекст для модели
        message_for_llm = [
            Message(
                role=Role.SYSTEM,
                content=self.prompts["system_promt_generate_dialogue_name"],
            ),
            Message(
                role=Role.USER,
                content=message,
            ),
        ]

        response = await self.async_client.chat(
            model=self.ollama_model,
            messages=message_for_llm,
            think=False
        )


        return response.message.content


    def tool_to_assistant_message(self, tool: Tool) -> Message:
        try:
            return Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[
                    {
                        "id": tool.tool_call_id,
                        "type": "function",
                        "function": {
                            "name": tool.tool_name,
                            "arguments": json.dumps(
                                tool.arguments,
                                ensure_ascii=False,
                            ),
                        },
                    },
                ],
            )

        except (TypeError, ValueError) as e:
            raise ToolCallError(
                "Не удалось сформировать вызов инструмента. "
                "Проверь его название и корректность JSON-аргументов."
            ) from e
