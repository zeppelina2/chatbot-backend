from openai import AsyncOpenAI
import yaml
import inspect
import json
from collections.abc import AsyncGenerator, Callable
from typing import Any, get_type_hints
from openai.types.chat import ChatCompletionToolParam
from pydantic import ConfigDict, ValidationError, create_model

from app.schemas import Message, Role, Tool, ToolCallError

class SelectelLLMProvider:
    """
    Провайдер для работы с Selectel LLM.

    Обеспечивает асинхронные методы для генерации ответов
    через сервера Selectel
    """
    
    def __init__(self, selectel_url: str, selectel_api_key: str, selectel_model: str):
        self.selectel_url = selectel_url
        self.selectel_api_key = selectel_api_key
        self.selectel_model = selectel_model

        with open("app/prompts.yaml") as file:
            self.prompts = yaml.safe_load(file)["prompts"]

        # Асинхронный клиент
        self.async_client = AsyncOpenAI(
            base_url=selectel_url,
            api_key=selectel_api_key
        )


    def create_tool_schemas(
        self,
        tools: dict[str, Callable[..., Any]],
    ) -> list[ChatCompletionToolParam]:
        """Создать схемы инструментов из функций или привязанных методов."""
        schemas: list[ChatCompletionToolParam] = []

        for tool_name, tool in tools.items():
            signature = inspect.signature(tool)
            type_hints = get_type_hints(tool, include_extras=True)

            fields: dict[str, Any] = {}

            for name, parameter in signature.parameters.items():
                # Инструменты вызываются через tool(**arguments).
                # ... обозначает обязательное поле в Pydantic.
                default = (
                    ...
                    if parameter.default is inspect.Parameter.empty
                    else parameter.default
                )

                fields[name] = (type_hints[name], default)

            parameters_model = create_model(
                f"{tool_name}_parameters",
                __config__=ConfigDict(extra="forbid"),
                **fields,
            )

            parameters_schema = parameters_model.model_json_schema()

            # Название внутренней модели не нужно в описании параметров.
            parameters_schema.pop("title", None)

            schemas.append({
                "type": "function",
                "function": {
                    "name": tool_name,
                    "description": inspect.getdoc(tool) or "",
                    "parameters": parameters_schema,
                },
            })

        return schemas


    async def stream_completion_with_tools_async(
        self,
        messages: list[Message],
        tools: dict[str, Callable[..., Any]],
    ) -> AsyncGenerator[str | Tool, None]:
        """Отдаёт фрагменты текста и один собранный вызов инструмента."""
        # print("используется selectel")
        tool_options: dict[str, Any] = {}
        if tools:
            tool_options = {
                "tools": self.create_tool_schemas(tools),
                "tool_choice": "auto",
                "parallel_tool_calls": False,
            }

        stream = await self.async_client.chat.completions.create(
            model=self.selectel_model,
            messages=messages,
            stream=True,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            **tool_options,
        )

        call_id = ""
        tool_name = ""
        argument_parts: list[str] = []
        has_tool_call = False
        finish_reason = None

        async with stream:
            async for chunk in stream:
                if not chunk.choices:
                    continue

                choice = chunk.choices[0]
                for call in choice.delta.tool_calls or []:
                    if call.index != 0:
                        continue
                    has_tool_call = True
                    if call.id:
                        call_id = call.id
                    if call.function:
                        tool_name += call.function.name or ""
                        if call.function.arguments:
                            argument_parts.append(call.function.arguments)

                if choice.delta.content and not has_tool_call:
                    yield choice.delta.content

                if choice.finish_reason is not None:
                    finish_reason = choice.finish_reason
                    break

        if finish_reason is None:
            raise RuntimeError("Поток Selectel завершился без финального события")
        if finish_reason not in ("stop", "tool_calls"):
            raise RuntimeError(f"Selectel прервал генерацию: {finish_reason}")
        if not has_tool_call and finish_reason == "stop":
            return
        # Аргументы могут быть разбиты между несколькими событиями.
        if not tool_name.strip():
            raise ToolCallError("Укажи имя инструмента из списка доступных.")
        if not isinstance(call_id, str) or not call_id.strip():
            raise ToolCallError("Вызов пришёл без идентификатора. Создай вызов заново.")

        try:
            arguments = json.loads("".join(argument_parts))
        except json.JSONDecodeError as exc:
            raise ToolCallError(
                f"Неверный JSON аргументов (строка {exc.lineno}, "
                f"столбец {exc.colno}). Передай один полный JSON-объект."
            ) from exc

        if not isinstance(arguments, dict):
            raise ToolCallError("Аргументы должны быть JSON-объектом. Без аргументов передай {}.")

        try:
            tool = Tool(tool_name=tool_name, arguments=arguments, tool_call_id=call_id)
        except ValidationError as exc:
            raise ToolCallError("Проверь имя и структуру аргументов по схеме.") from exc

        yield tool

    @staticmethod
    def tool_to_str(tool: Tool) -> str:
        return tool.model_dump_json(indent=2, ensure_ascii=False)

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

        response = await self.async_client.chat.completions.create(
            model=self.selectel_model,
            messages=message_for_llm,
            stream=False,
            extra_body={
                "chat_template_kwargs": {
                    "enable_thinking": False,
                },
            },
        )

        return response.choices[0].message.content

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
