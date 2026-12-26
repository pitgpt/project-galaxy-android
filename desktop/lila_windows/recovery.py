"""Bounded retry policy for a temporarily unavailable local Core."""
from .client import LilaApiError, LilaConnectionError


def reconnect_delay(attempt: int) -> int:
    return (1, 2, 4, 8, 15, 30)[min(max(attempt, 0), 5)]


def retryable_connection_error(error: Exception) -> bool:
    return isinstance(error, LilaConnectionError) or (
        isinstance(error, LilaApiError) and error.status in (502, 503, 504)
    )
