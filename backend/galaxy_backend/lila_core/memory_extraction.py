"""Conservative, offline extraction from committed user messages."""

import re
from typing import Literal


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
    r"\b(?:maybe|perhaps|probably|if|возможно|наверное|вероятно|если)\b",
    re.IGNORECASE,
)


def extract_user_memory(message: str) -> tuple[str, Literal["preference", "observation"]] | None:
    content = message.strip()
    request = _REMEMBER_REQUEST.fullmatch(content)
    if request is not None:
        content = request[1].strip()
        if not 1 <= len(content) <= 4000:
            return None
    if _PREFERENCE.fullmatch(content) and not _UNCERTAINTY.search(content):
        return content, "preference"
    if request is not None:
        return content, "observation"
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
