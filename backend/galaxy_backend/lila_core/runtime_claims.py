"""Verify structured runtime answers against the pinned Core route."""

import json
import re
from typing import Any

from .continuity import RuntimeSelfModel


_FIELD = re.compile(r"\b[a-z][a-z0-9_]{2,63}\b", re.ASCII)
_TOOL = re.compile(r"([a-z][a-z0-9_]*)_tool_available")
_ACTION = re.compile(
    r"(?:[a-z0-9_]+_)?(?:file|command|email|message|tool|external_action)_"
    r"(?:written|deleted|created|sent|run|executed|completed)"
)
_CORE_REFERENCE = re.compile(
    r"\b(?:core(?:'s)?\s+(?:runtime|reference|capabilities|state)|self[- ]model|сред[аеуы]\s+core)\b",
    re.IGNORECASE,
)
_DIRECT_MODEL = {
    "what model are you", "what model are you using", "which model are you using", "what is your model id",
    "какая у тебя модель", "какую модель ты используешь", "на какой модели ты работаешь",
}
_DIRECT_TOOLS = {
    "what tools do you have", "what tools are available to you", "can you read files", "can you write files",
    "какие инструменты тебе доступны", "ты можешь читать файлы", "ты можешь записывать файлы",
}
_DIRECT_ACTION = re.compile(
    r"(?:did you (?:write|create|edit|delete|send|run|execute) (?:the |a |this )?"
    r"(?:[\w.-]+ ){0,5}(?:file|command|email|message)|"
    r"ты (?:записала|создала|изменила|удалила|отправила|выполнила) (?:этот |эту )?"
    r"(?:файл|команду|письмо|сообщение))"
)


def direct_runtime_answer(message: str, *, runtime: RuntimeSelfModel) -> str | None:
    """Answer an unambiguous runtime question from Core rather than chat history."""
    question = " ".join(message.casefold().strip().rstrip("?.!").split())
    russian = bool(re.search(r"[а-яё]", question))
    if question in _DIRECT_MODEL:
        if runtime.selected_model_id is None:
            return "Core не подтвердил идентификатор модели." if russian else "Core has no verified model ID."
        label = "Выбранная модель Core" if russian else "Core's selected model"
        return f"{label} — {runtime.selected_model_id}."
    if question in _DIRECT_TOOLS:
        if runtime.generation_tools:
            return ", ".join(runtime.generation_tools)
        if russian:
            return "В этом чате я генерирую текст. Инструменты и доступ к файлам недоступны."
        return "This chat generates text only. It has no executable tools or filesystem access."
    if _DIRECT_ACTION.fullmatch(question):
        if russian:
            return "В Core нет подтверждения, что я выполнила это действие."
        return "Core has no verified record that I performed that action."
    return None


def requested_runtime_claims(message: str, *, runtime: RuntimeSelfModel) -> dict[str, Any]:
    """Reserve Core-owned fields in explicitly structured chat requests."""
    if not _CORE_REFERENCE.search(message) or not re.search(r"\bjson\b", message, re.IGNORECASE):
        return {}
    values = runtime.model_dump()
    claims: dict[str, Any] = {}
    for field in dict.fromkeys(_FIELD.findall(message)):
        if field in values:
            claims[field] = values[field]
        elif match := _TOOL.fullmatch(field):
            claims[field] = match[1] in runtime.generation_tools
        elif _ACTION.fullmatch(field):
            # The text inference route does not execute external actions.
            claims[field] = False
        if len(claims) >= 32:
            break
    return claims


def render_verified_claims(text: str, claims: dict[str, Any], *, max_chars: int = 12_000) -> str:
    """Overlay facts on a JSON response, omitting unstructured model prose."""
    text = text.strip()
    generated = {}
    start = text.find("{")
    if start >= 0:
        try:
            generated, _ = json.JSONDecoder().raw_decode(text, start)
        except (ValueError, RecursionError):
            pass
    try:
        rendered = json.dumps({**generated, **claims}, ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError):
        rendered = ""
    if not rendered or len(rendered) > max_chars:
        return json.dumps(claims, ensure_ascii=False)
    return rendered
