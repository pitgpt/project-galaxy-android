"""Read-only composition for an explicitly enabled cold-recovery client."""
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from .client import AuthSession, LilaApiError, LilaClient
from .route_draft_slots import Scope

_SCOPE_FIELDS = ("store", "generation", "owner", "chat", "provider", "model")


@dataclass(frozen=True)
class RecoveryScope:
    origin: str
    store: str
    generation: str
    owner: str
    chat: str
    provider: str
    model: str

    def wire(self) -> dict:
        return {name: getattr(self, name) for name in _SCOPE_FIELDS}


@dataclass(frozen=True)
class RecoveryAttempt:
    scope: RecoveryScope
    key: str


@dataclass(frozen=True)
class RecoveryResult:
    status: Literal["unknown", "pending", "completed"]
    _client: LilaClient | None = field(default=None, repr=False)
    _session: AuthSession | None = field(default=None, repr=False)
    _view: Scope | None = field(default=None, repr=False)
    _attempt: RecoveryAttempt | None = field(default=None, repr=False)
    _text: str | None = field(default=None, repr=False)

    def text_for(self, client: LilaClient, view: Scope, attempt: RecoveryAttempt) -> str | None:
        """A UI consumer must recheck the active view and saved attempt before showing text."""
        if (self.status == "completed" and client is self._client
                and client.session is self._session and view == self._view
                and attempt == self._attempt and client.settings.core_url == attempt.scope.origin):
            return self._text
        return None


def _canonical_uuid(value: str) -> bool:
    return type(value) is str and str(UUID(value)) == value


def check_saved_response(client: LilaClient, view: Scope, attempt: RecoveryAttempt) -> RecoveryResult:
    """Read the exact receipt without writing history or calling the model."""
    unknown = RecoveryResult("unknown")
    bound, session = attempt.scope, client.session
    if (session is None or not client.settings.is_local or client.settings.core_url != bound.origin
            or view.chat != bound.chat):
        return unknown
    scope = bound.wire()
    if not all(type(v) is str and 0 < len(v) <= 256 and v == v.strip() and v.isprintable()
               for v in scope.values()):
        return unknown

    try:
        if not (_canonical_uuid(attempt.key) and _canonical_uuid(bound.store)
                and (bound.generation == "normal" or _canonical_uuid(bound.generation))):
            return unknown
        context = client.get_scoped_recovery_context(bound.chat)
        if context != scope or client.session is not session:
            return unknown
        receipt = client.get_scoped_recovery_receipt(bound.chat, attempt.key)
    except (ValueError, LilaApiError):
        return unknown

    if receipt is None or client.session is not session:
        return unknown
    receipt_scope, status, response = receipt["scope"], receipt["status"], receipt.get("response")
    if status == "pending" and response is None and receipt_scope == {**scope, "provider": None, "model": None}:
        # The server attests the registration, not its eventual provider/model.
        return RecoveryResult("pending")
    if status != "completed" or receipt_scope != scope or not isinstance(response, dict):
        return unknown
    if (response.get("conversation_id"), response.get("provider_id"), response.get("model_id")) != (
            bound.chat, bound.provider, bound.model):
        return unknown
    text = response.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 12000:
        return unknown
    return RecoveryResult("completed", client, session, view, attempt, text)
