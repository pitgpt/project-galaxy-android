"""Conservative, offline extraction from committed user messages."""

import re
from typing import Literal, NamedTuple

from .memory import MemoryKind, MemoryLayer


_REMEMBER_REQUEST = re.compile(
    r"(?:remember that\s+|remember:\s*|запомни,? что\s+|запомни:\s*)(.+)",
    re.IGNORECASE | re.DOTALL,
)
_PREFERENCE = re.compile(
    r"(?:I (?:(?:do not |don't |no longer )?prefer|would rather)|"
    r"Я (?:(?:не |больше не )?предпочитаю|обычно выбираю)) +[^.!?\r\n]{1,320}\.?",
    re.IGNORECASE,
)
_UNCERTAINTY = re.compile(
    r"\b(?:maybe|perhaps|probably|might|if|возможно|наверное|вероятно|если)\b",
    re.IGNORECASE,
)
_LESSON = re.compile(
    r"(?:lesson learned|вывод на будущее|урок на будущее):[^\S\r\n]*([^\r\n]{1,1000})",
    re.IGNORECASE,
)
_CLAIM = re.compile(
    r"(confirmed fact|подтвержд[её]нный факт|hypothesis|гипотеза):[^\S\r\n]*([^\r\n]{1,1000})",
    re.IGNORECASE,
)
_CONTINUITY_MARKERS: dict[str, MemoryLayer] = {
    "goal": "working",
    "цель": "working",
    "commitment": "working",
    "обязательство": "working",
    "milestone": "autobiographical",
    "веха": "autobiographical",
    "decision": "semantic",
    "решение": "semantic",
    "capability": "semantic",
    "возможность": "semantic",
}


class ExtractedMemory(NamedTuple):
    content: str
    kind: MemoryKind
    layer: MemoryLayer
    origin: Literal["model_selected_user_quote"] | None = None


def extract_user_memory(message: str) -> ExtractedMemory | None:
    content = message.strip()
    request = _REMEMBER_REQUEST.fullmatch(content)
    if request is not None:
        content = request[1].strip()
        if not 1 <= len(content) <= 4000:
            return None
    claim = _CLAIM.fullmatch(content)
    if claim is not None and (claim_text := claim[2].strip()):
        is_hypothesis = claim[1].casefold() in ("hypothesis", "гипотеза")
        kind = "hypothesis" if is_hypothesis or _UNCERTAINTY.search(claim_text) else "fact"
        return ExtractedMemory(claim_text, kind, "semantic")
    lesson = _LESSON.fullmatch(content)
    if lesson is not None and (lesson_text := lesson[1].strip()):
        return ExtractedMemory(lesson_text, "observation", "procedural")
    marker, _, detail = content.partition(":")
    if 1 <= len(detail.strip()) <= 1000 and not {"\r", "\n"}.intersection(detail):
        layer = _CONTINUITY_MARKERS.get(marker.strip().casefold())
        if layer is not None:
            return ExtractedMemory(content, "observation", layer)
    if _PREFERENCE.fullmatch(content) and not _UNCERTAINTY.search(content):
        return ExtractedMemory(content, "preference", "semantic")
    if request is not None:
        return ExtractedMemory(content, "observation", "episodic")
    return None


def normalize_memory_content(content: str) -> str:
    return " ".join(content.casefold().split()).rstrip(".!?")


_PREFERENCE_POLARITIES = (
    ("i prefer ", ("i do not prefer ", "i don't prefer ", "i no longer prefer ")),
    ("я предпочитаю ", ("я не предпочитаю ", "я больше не предпочитаю ")),
)


def opposite_preferences(normalized: str) -> tuple[str, ...]:
    for positive, negatives in _PREFERENCE_POLARITIES:
        if normalized.startswith(positive):
            return tuple(prefix + normalized[len(positive):] for prefix in negatives)
        for prefix in negatives:
            if normalized.startswith(prefix):
                return (positive + normalized[len(prefix):],)
    return ()
