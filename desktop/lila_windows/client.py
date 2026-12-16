"""Small standard-library client for the authenticated Lila Core API."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Callable, Iterator
from urllib.parse import urlsplit


MAX_JSON_BYTES = 1_048_576
MAX_SSE_LINE_BYTES = 262_144
CHARACTER_ID = "galaxy.default"
TASKS_ROUTE = "/v1/lila/tasks"
REPORTS_ROUTE = "/v1/lila/experiences/test-receipts"
TASK_PAGE_SIZE = 20


@dataclass(frozen=True)
class ConnectionSettings:
    core_url: str
    supabase_url: str = ""
    publishable_key: str = field(default="", repr=False)

    @property
    def is_local(self) -> bool:
        return not self.supabase_url and not self.publishable_key

    def validated(self) -> "ConnectionSettings":
        core = _validate_url(self.core_url, "Core URL", allow_path=True)
        if self.is_local:
            parsed = urlsplit(core)
            if parsed.hostname not in {"127.0.0.1", "::1", "localhost"} or parsed.path:
                raise ValueError("Для локального токена нужен адрес Core на этом ПК без пути.")
            return ConnectionSettings(core)
        auth = _validate_url(self.supabase_url, "Supabase URL", allow_path=False)
        key = self.publishable_key.strip()
        if not key or len(key) > 4096 or any(ord(char) < 32 for char in key):
            raise ValueError("Укажи корректный публичный Supabase key.")
        if key.startswith("sb_secret_") or not (
            key.startswith("sb_publishable_") or _is_legacy_anon_jwt(key)
        ):
            raise ValueError("Разрешён только Supabase publishable key или legacy anon key.")
        return ConnectionSettings(core, auth, key)


@dataclass(frozen=True)
class AuthSession:
    access_token: str = field(repr=False)
    user_id: str


class LilaApiError(Exception):
    def __init__(self, status: int | None, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _validate_url(value: str, label: str, *, allow_path: bool) -> str:
    candidate = value.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if (
        len(candidate) > 2048
        or parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (not allow_path and parsed.path not in {"", "/"})
    ):
        raise ValueError(f"{label} должен быть безопасным URL без учётных данных и параметров.")
    try:
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError(f"{label} содержит некорректный порт.") from None
    if parsed.scheme == "http" and parsed.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError(f"{label}: HTTP разрешён только для localhost.")
    if parsed.hostname.lower() in {"invalid"} or parsed.hostname.lower().endswith(".invalid"):
        raise ValueError(f"{label} указывает на тестовый placeholder-домен.")
    return candidate


def _is_legacy_anon_jwt(value: str) -> bool:
    parts = value.split(".")
    if len(parts) != 3 or not all(parts):
        return False
    try:
        import base64

        header = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        signature = base64.urlsafe_b64decode(parts[2] + "=" * (-len(parts[2]) % 4))
        return bool(signature) and header.get("typ") == "JWT" and header.get("alg") == "HS256" and claims.get("role") == "anon"
    except (ValueError, TypeError, json.JSONDecodeError):
        return False


def owner_partition_key(user_id: str) -> str:
    """Match Galaxy Android's ownerPartitionKey (first 16 SHA-256 bytes)."""
    if not user_id or len(user_id) > 128:
        raise ValueError("Некорректный идентификатор владельца.")
    return hashlib.sha256(user_id.encode("utf-8")).digest()[:16].hex()


def stable_conversation_id(user_id: str, character_id: str = CHARACTER_ID) -> str:
    """Match Android's stableLilaConversationId for a signed-in owner."""
    if not character_id or len(character_id) > 128:
        raise ValueError("Некорректный идентификатор персонажа.")
    owner_key = owner_partition_key(user_id)
    digest = hashlib.sha256(f"lila-conversation-v1\0{owner_key}\0{character_id}".encode("utf-8")).digest()
    raw = bytearray(digest[:16])
    raw[6] = (raw[6] & 0x0F) | 0x50
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(raw)))


def iter_sse_events(response) -> Iterator[tuple[str, dict]]:
    """Read bounded Server-Sent Events, supporting CRLF and multi-line data."""
    event_type = "message"
    data: list[str] = []
    total = 0
    for raw_line in response:
        total += len(raw_line)
        if len(raw_line) > MAX_SSE_LINE_BYTES or total > MAX_JSON_BYTES:
            raise LilaApiError(None, "Ответ Core превысил допустимый размер.")
        line = raw_line.decode("utf-8", errors="strict").rstrip("\r\n")
        if not line:
            if data:
                try:
                    payload = json.loads("\n".join(data))
                except json.JSONDecodeError:
                    raise LilaApiError(None, "Core прислал некорректное потоковое событие.") from None
                if isinstance(payload, dict):
                    yield event_type, payload
            event_type, data, total = "message", [], 0
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event_type = line[6:].strip() or "message"
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        try:
            payload = json.loads("\n".join(data))
        except json.JSONDecodeError:
            raise LilaApiError(None, "Core прислал некорректное потоковое событие.") from None
        if isinstance(payload, dict):
            yield event_type, payload


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LilaClient:
    def __init__(
        self,
        settings: ConnectionSettings,
        *,
        opener: Callable | None = None,
    ):
        self.settings = settings.validated()
        if opener is None and self.settings.is_local:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), _NoRedirect(),
            ).open
        self._opener = opener or urllib.request.urlopen
        self.session: AuthSession | None = None

    def connect_local(self, token: str) -> None:
        token = token.strip()
        if not self.settings.is_local or re.fullmatch(r"lila_[A-Za-z0-9_-]{43}", token) is None:
            raise ValueError("Укажи действительный локальный токен Lila Core.")
        self.session = AuthSession(token, "local-owner")
        try:
            self._read_json(self._api_request("GET", "/v1/lila/providers"))
        except LilaApiError:
            self.session = None
            raise

    def list_local_models(self) -> list[dict]:
        payload = self._read_json(self._api_request("GET", "/v1/lila/models"))
        provider_id, models = payload.get("provider_id"), payload.get("models")
        if not isinstance(provider_id, str) or not provider_id or not isinstance(models, list):
            raise LilaApiError(None, "Core вернул некорректный каталог моделей.")
        return [
            {"provider_id": provider_id, "provider_type": "local", "model_id": item["id"]}
            for item in models
            if isinstance(item, dict) and isinstance(item.get("id"), str) and 1 <= len(item["id"]) <= 256
        ]

    def login(self, email: str, password: str) -> AuthSession:
        if not email.strip() or not password:
            raise LilaApiError(None, "Укажи email и пароль.")
        body = json.dumps({"email": email.strip(), "password": password}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.settings.supabase_url}/auth/v1/token?grant_type=password",
            data=body,
            headers={"apikey": self.settings.publishable_key, "Content-Type": "application/json"},
            method="POST",
        )
        payload = self._read_json(request, auth_error=True)
        access_token = payload.get("access_token")
        user = payload.get("user")
        user_id = user.get("id") if isinstance(user, dict) else None
        if not isinstance(access_token, str) or not access_token or not isinstance(user_id, str):
            raise LilaApiError(None, "Supabase не вернул действительную сессию.")
        self.session = AuthSession(access_token, user_id)
        return self.session

    def _api_request(self, method: str, path: str, payload: dict | None = None):
        if self.session is None:
            raise LilaApiError(401, "Сначала войди в аккаунт Galaxy.")
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.session.access_token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        return urllib.request.Request(self.settings.core_url + path, data=body, headers=headers, method=method)

    def _read_json(self, request, *, auth_error: bool = False, expected_type=dict):
        try:
            with self._opener(request, timeout=30) as response:
                raw = response.read(MAX_JSON_BYTES + 1)
        except urllib.error.HTTPError as error:
            with error:
                detail = "Вход не выполнен. Проверь адрес Supabase и данные аккаунта." if auth_error else _error_detail(error)
            raise LilaApiError(error.code, detail) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise LilaApiError(None, "Не удалось подключиться к сервису. Проверь соединение и адрес.") from None
        if len(raw) > MAX_JSON_BYTES:
            raise LilaApiError(None, "Ответ сервиса превысил допустимый размер.")
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise LilaApiError(None, "Сервис вернул некорректный ответ.") from None
        if not isinstance(value, expected_type):
            raise LilaApiError(None, "Сервис вернул некорректный ответ.")
        return value

    def list_task_workspaces(self) -> list[str]:
        values = self._read_json(self._api_request("GET", f"{TASKS_ROUTE}/workspaces"), expected_type=list)
        if len(values) > 8 or any(not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", item)
                                  for item in values):
            raise LilaApiError(None, "Core вернул некорректный список рабочих областей.")
        return values

    def list_task_checks(self) -> list[str]:
        values = self._read_json(self._api_request("GET", f"{TASKS_ROUTE}/checks"), expected_type=list)
        if len(values) > 24 or any(not isinstance(item, str) or not re.fullmatch(r"[a-z0-9_]{1,48}", item)
                                   for item in values):
            raise LilaApiError(None, "Core вернул некорректный список проверок.")
        return values

    def create_task(self, goal: dict, idempotency_key: str) -> dict:
        request = self._api_request("POST", TASKS_ROUTE, goal)
        request.add_header("Idempotency-Key", str(uuid.UUID(idempotency_key)))
        return _task_snapshot(self._read_json(request))

    def list_tasks(self, *, cursor: str | None = None) -> list[dict]:
        query = {"limit": TASK_PAGE_SIZE}
        if cursor is not None:
            query["cursor"] = str(uuid.UUID(cursor))
        return self._task_page(f"{TASKS_ROUTE}?{urllib.parse.urlencode(query)}")

    def get_task(self, task_id: str) -> dict:
        path = _task_path(task_id)
        return _task_snapshot(self._read_json(self._api_request("GET", path)), task_id)

    def list_task_events(self, task_id: str, *, after: int = 0) -> list[dict]:
        return self._task_page(f"{_task_path(task_id)}/events?after={int(after)}&limit={TASK_PAGE_SIZE}", task_id)

    def _task_page(self, path: str, task_id: str | None = None) -> list[dict]:
        values = self._read_json(self._api_request("GET", path), expected_type=list)
        if len(values) > TASK_PAGE_SIZE:
            raise LilaApiError(None, "Core вернул слишком много записей.")
        return [_task_snapshot(value, task_id) for value in values]

    def review_task(self, task_id: str, revision: int, digest: str, decision: str, *, ttl_seconds: int = 120) -> dict:
        if decision not in {"approve", "reject", "revoke"} or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Разрешение должно соответствовать показанному плану Core.")
        request = self._api_request("POST", f"{_task_path(task_id)}/approvals", {
            "revision": revision, "digest": digest, "decision": decision, "ttl_seconds": ttl_seconds,
        })
        return _task_snapshot(self._read_json(request), task_id)

    def control_task(self, task_id: str, revision: int, action: str) -> dict:
        if action not in {"pause", "resume", "cancel", "replan"}:
            raise ValueError("Неизвестное действие с задачей.")
        request = self._api_request("POST", f"{_task_path(task_id)}/{action}", {"revision": revision})
        return _task_snapshot(self._read_json(request), task_id)

    def select_project_report(self, workspace: str, task_ids: list[str], commit: str) -> dict:
        _report_workspace(workspace)
        if not 1 <= len(task_ids) <= 16 or not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise ValueError("Укажи от 1 до 16 задач и полный хеш Git-коммита.")
        request = self._api_request("POST", f"{REPORTS_ROUTE}/select", {
            "workspace_id": workspace, "task_ids": [str(uuid.UUID(value)) for value in task_ids],
            "requested_commit": commit,
        })
        review = _report_review(self._read_json(request))
        if review["request"]["workspace_id"] != workspace or review["request"]["requested_commit"] != commit:
            raise LilaApiError(None, "Core вернул проверку для другого коммита или области.")
        return review

    def get_project_report_review(self, review_id: str) -> dict:
        identity = str(uuid.UUID(review_id))
        review = _report_review(self._read_json(self._api_request("GET", f"{REPORTS_ROUTE}/reviews/{identity}")))
        if review["review_id"] != identity:
            raise LilaApiError(None, "Core вернул другую проверку.")
        return review

    def record_project_report_review(self, request: dict) -> dict:
        review = self._read_json(self._api_request("POST", f"{REPORTS_ROUTE}/reviews", request))
        return _report_review(review)

    def get_project_report_lesson(self, workspace: str) -> dict:
        path = f"{REPORTS_ROUTE}/lessons/{_report_workspace(workspace)}"
        return _report_lesson(self._read_json(self._api_request("GET", path)), workspace)

    def get_project_report_outcomes(self, workspace: str) -> dict:
        path = f"{REPORTS_ROUTE}/outcomes/{_report_workspace(workspace)}"
        result = self._read_json(self._api_request("GET", path))
        if result.get("workspace_id") != workspace or not isinstance(result.get("mode_counts"), dict):
            raise LilaApiError(None, "Core вернул некорректную сводку проверок.")
        return result

    def deactivate_project_report_lesson(self, workspace: str, revision: int) -> dict:
        if type(revision) is not int or revision < 1:
            raise ValueError("Обнови проверку перед отзывом урока.")
        query = urllib.parse.urlencode({"revision": revision})
        path = f"{REPORTS_ROUTE}/lessons/{_report_workspace(workspace)}/deactivate?{query}"
        lesson = _report_lesson(self._read_json(self._api_request("POST", path)), workspace)
        if lesson["status"] != "deactivated":
            raise LilaApiError(None, "Core не подтвердил отзыв урока.")
        return lesson

    def get_chat_lesson(self, scope: str) -> dict:
        return _chat_lesson(self._read_json(self._api_request("GET", _chat_lesson_path(scope))), scope)

    def propose_chat_lesson_from_correction(
        self, conversation_id: str, assistant_sequence: int, correction_sequence: int, scope: str, response_format: str,
    ) -> dict:
        path = _chat_lesson_path(scope)
        if response_format not in {"single_line", "bullet_list"} or not 1 < assistant_sequence < correction_sequence:
            raise ValueError("Выбери ответ Лилы, следующее исправление и формат урока.")
        feedback = self._read_json(self._api_request("POST", "/v1/lila/experiences/chat-feedback", {
            "conversation_id": conversation_id, "assistant_sequence": assistant_sequence,
            "correction_sequence": correction_sequence, "verdict": "correction",
        }))
        try:
            evidence = str(uuid.UUID(feedback["experience_id"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise LilaApiError(None, "Core вернул некорректный номер исправления.") from None
        result = self._read_json(self._api_request("POST", f"{path}/evidence", {
            "experience_id": evidence, "response_format": response_format,
        }))
        return _chat_lesson(result, scope)

    def confirm_chat_lesson(self, scope: str, revision: int, response_format: str) -> dict:
        if type(revision) is not int or revision < 1 or response_format not in {"single_line", "bullet_list"}:
            raise ValueError("Выбери проверенный источник и формат.")
        result = self._read_json(self._api_request("POST", f"{_chat_lesson_path(scope)}/confirm", {
            "revision": revision, "response_format": response_format,
        }))
        return _chat_lesson(result, scope)

    def deactivate_chat_lesson(self, scope: str, revision: int) -> dict:
        if type(revision) is not int or revision < 1:
            raise ValueError("Обнови урок перед отзывом.")
        query = urllib.parse.urlencode({"revision": revision})
        path = f"{_chat_lesson_path(scope)}/deactivate?{query}"
        return _chat_lesson(self._read_json(self._api_request("POST", path)), scope)

    def list_providers(self) -> list[dict]:
        value = self._read_json(self._api_request("GET", "/v1/lila/providers"))
        providers = value.get("providers")
        if not isinstance(providers, list) or len(providers) > 20:
            raise LilaApiError(None, "Core вернул некорректный список провайдеров.")
        result = []
        for item in providers:
            if not isinstance(item, dict):
                continue
            provider_id, model_id = item.get("provider_id"), item.get("model_id")
            if item.get("enabled") and isinstance(provider_id, str) and isinstance(model_id, str):
                result.append({"provider_id": provider_id, "model_id": model_id, "provider_type": item.get("provider_type")})
        return result

    def get_selected_model(self, conversation_id: str) -> dict:
        path = "/v1/lila/conversations/" + urllib.parse.quote(conversation_id, safe="") + "/model"
        return self._read_json(self._api_request("GET", path))

    def select_model(self, conversation_id: str, provider_id: str, model_id: str) -> dict:
        path = "/v1/lila/conversations/" + urllib.parse.quote(conversation_id, safe="") + "/model"
        return self._read_json(self._api_request("PUT", path, {"provider_id": provider_id, "model_id": model_id}))

    def get_history(self, conversation_id: str) -> list[dict]:
        path = "/v1/lila/conversations/" + urllib.parse.quote(conversation_id, safe="") + "/messages?limit=20"
        payload = self._read_json(self._api_request("GET", path))
        messages = payload.get("messages")
        if payload.get("conversation_id") != conversation_id or not isinstance(messages, list) or len(messages) > 20:
            raise LilaApiError(None, "Core вернул некорректную историю диалога.")
        return messages

    def get_character_profile(self) -> dict:
        return self._read_json(self._api_request("GET", "/v1/lila/character-profile"))

    def save_character_profile(self, display_name: str, tone: str) -> dict:
        return self._read_json(self._api_request(
            "PUT", "/v1/lila/character-profile", {"display_name": display_name, "tone": tone},
        ))

    def get_turn_status(self, conversation_id: str, idempotency_key: str) -> str:
        conversation = urllib.parse.quote(conversation_id, safe="")
        key = urllib.parse.quote(idempotency_key, safe="")
        try:
            result = self._read_json(self._api_request(
                "GET", f"/v1/lila/conversations/{conversation}/turns/{key}",
            ))
        except LilaApiError as error:
            if error.status == 404:
                return "missing"
            raise
        if result.get("conversation_id") != conversation_id or result.get("status") not in {"pending", "completed"}:
            raise LilaApiError(None, "Core вернул некорректное состояние ответа.")
        return result["status"]

    def search_memories(self, query: str, limit: int = 8, *, state: str | None = None) -> list[dict]:
        value = query.strip()
        if not value or len(value) > 512 or not 1 <= limit <= 20:
            raise ValueError("Введи запрос от 1 до 512 символов.")
        filters = {"query": value, "limit": limit}
        if state is not None:
            self._validate_memory_state(state)
            filters["state"] = state
        path = "/v1/lila/memories/search?" + urllib.parse.urlencode(filters)
        payload = self._read_json(self._api_request("GET", path))
        memories = payload.get("memories")
        if not isinstance(memories, list) or len(memories) > 20:
            raise LilaApiError(None, "Core вернул некорректный список воспоминаний.")
        return [
            item for item in memories
            if isinstance(item, dict) and isinstance(item.get("memory_id"), str)
            and isinstance(item.get("content"), str)
            and (state is None or item.get("state", "active") == state)
        ]

    @staticmethod
    def _memory_path(memory_id: str) -> str:
        if not memory_id.strip() or len(memory_id) > 128:
            raise ValueError("Некорректный идентификатор воспоминания.")
        return "/v1/lila/memories/" + urllib.parse.quote(memory_id, safe="")

    @staticmethod
    def _validate_memory_state(state: str) -> None:
        if state not in {"active", "disputed", "superseded", "archived"}:
            raise ValueError("Некорректное состояние воспоминания.")

    def get_memory_evidence(self, memory_id: str) -> list[dict]:
        data = self._read_json(self._api_request("GET", self._memory_path(memory_id) + "/evidence"))
        evidence = data.get("evidence")
        if not isinstance(evidence, list) or len(evidence) > 32:
            raise LilaApiError(None, "Core вернул некорректные источники воспоминания.")
        for source in evidence:
            message = source.get("message") if isinstance(source, dict) else None
            if (
                not isinstance(message, dict) or not isinstance(message.get("sequence"), int)
                or not isinstance(message.get("content"), str)
                or not isinstance(source.get("conversation_id"), str)
            ):
                raise LilaApiError(None, "Core вернул некорректный источник воспоминания.")
        return evidence

    def get_memory_revisions(self, memory_id: str) -> list[dict]:
        data = self._read_json(self._api_request("GET", self._memory_path(memory_id) + "/revisions"))
        revisions = data.get("revisions")
        if not isinstance(revisions, list) or len(revisions) > 100 or any(
            not isinstance(item, dict) or not isinstance(item.get("content"), str) for item in revisions
        ):
            raise LilaApiError(None, "Core вернул некорректную историю версий.")
        return revisions

    def set_memory_state(self, memory_id: str, state: str) -> None:
        self._validate_memory_state(state)
        request = self._api_request("PUT", self._memory_path(memory_id) + "/state", {"state": state})
        data = self._read_json(request)
        if data.get("memory_id") != memory_id or data.get("state") != state:
            raise LilaApiError(None, "Core не подтвердил изменение состояния.")

    def save_memory_content(self, memory_id: str, content: str) -> None:
        if not content.strip() or len(content) > 4000:
            raise ValueError("Воспоминание должно содержать от 1 до 4000 символов.")
        request = self._api_request("PUT", self._memory_path(memory_id), {"content": content})
        data = self._read_json(request)
        if data.get("memory_id") != memory_id or data.get("saved") is not True:
            raise LilaApiError(None, "Core не подтвердил исправление воспоминания.")

    def delete_memory(self, memory_id: str) -> bool:
        payload = self._read_json(self._api_request("DELETE", self._memory_path(memory_id)))
        return payload.get("memory_id") == memory_id and payload.get("deleted") is True

    def stream_turn(
        self,
        conversation_id: str,
        message: str,
        idempotency_key: str,
        on_delta: Callable[[str], None],
        *,
        model_id: str | None = None,
        report_review_id: str | None = None,
        lesson_scope: str | None = None,
    ) -> dict:
        try:
            parsed_key = uuid.UUID(idempotency_key)
        except (ValueError, AttributeError):
            parsed_key = None
        if parsed_key is None or str(parsed_key) != idempotency_key.lower():
            raise ValueError("Idempotency key must be a UUID")
        payload = {"conversation_id": conversation_id, "message": message}
        if model_id is not None:
            payload["model_id"] = model_id
        if report_review_id is not None:
            payload["report_review_id"] = str(uuid.UUID(report_review_id))
        if lesson_scope is not None:
            _chat_lesson_path(lesson_scope)
            payload["lesson_scope"] = lesson_scope
        request = self._api_request("POST", "/v1/lila/turns/stream", payload)
        request.add_header("Accept", "text/event-stream")
        request.add_header("Idempotency-Key", idempotency_key)
        try:
            response = self._opener(request, timeout=130)
        except urllib.error.HTTPError as error:
            raise LilaApiError(error.code, _error_detail(error)) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise LilaApiError(None, "Соединение оборвалось. Повтори отправку тем же ключом.") from None
        with response:
            for event, payload in iter_sse_events(response):
                if event == "delta":
                    delta = payload.get("text")
                    if isinstance(delta, str):
                        on_delta(delta)
                elif event == "error":
                    detail = payload.get("detail")
                    raise LilaApiError(payload.get("status"), detail if isinstance(detail, str) else "Core не смог обработать сообщение.")
                elif event == "completed":
                    result = payload.get("response")
                    if (
                        not isinstance(result, dict)
                        or result.get("conversation_id") != conversation_id
                        or not isinstance(result.get("text"), str)
                    ):
                        raise LilaApiError(None, "Core вернул некорректный результат диалога.")
                    return result
        raise LilaApiError(None, "Поток завершился до подтверждения сохранённого ответа. Повтори отправку тем же ключом.")


def _task_path(task_id: str) -> str:
    return f"{TASKS_ROUTE}/{uuid.UUID(task_id)}"


def _report_workspace(workspace: str) -> str:
    if not isinstance(workspace, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", workspace):
        raise ValueError("Выбери рабочую область Core.")
    return workspace


def _chat_lesson_path(scope: str) -> str:
    if not isinstance(scope, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", scope):
        raise ValueError("Укажи название области латиницей, например project-notes.")
    return f"/v1/lila/experiences/chat-lessons/{scope}"


def _chat_lesson(value: dict, scope: str) -> dict:
    revision = value.get("revision")
    if (
        value.get("scope") != scope or type(revision) is not int or revision < 1
        or value.get("status") not in {"candidate", "validated", "disputed", "deactivated"}
    ):
        raise LilaApiError(None, "Core вернул некорректный статус урока чата.")
    return value


def _report_review(value: dict) -> dict:
    request = value.get("request")
    try:
        uuid.UUID(value["review_id"])
    except (AttributeError, KeyError, TypeError, ValueError):
        raise LilaApiError(None, "Core вернул некорректный номер проверки.") from None
    if (
        not isinstance(request, dict) or not isinstance(request.get("workspace_id"), str)
        or not isinstance(request.get("requested_commit"), str)
        or not isinstance(value.get("assessment"), str)
    ):
        raise LilaApiError(None, "Core вернул некорректную проверку отчёта.")
    return value


def _report_lesson(value: dict, workspace: str) -> dict:
    revision = value.get("revision")
    if (
        value.get("workspace_id") != workspace or type(revision) is not int or revision < 1
        or value.get("status") not in {"validated", "deactivated"}
    ):
        raise LilaApiError(None, "Core вернул некорректный статус урока.")
    return value


def _task_snapshot(value, task_id: str | None = None) -> dict:
    if isinstance(value, dict):
        identifier = value.get("task_id")
        revision = value.get("revision")
        try:
            canonical = str(uuid.UUID(identifier)) if isinstance(identifier, str) else None
        except ValueError:
            canonical = None
        if (canonical is not None and canonical == identifier and (task_id is None or canonical == task_id)
                and type(revision) is int and revision > 0 and isinstance(value.get("state"), str)):
            return value
    raise LilaApiError(None, "Core вернул некорректную запись задачи.")


def _error_detail(error: urllib.error.HTTPError) -> str:
    try:
        raw = error.read(8192)
        payload = json.loads(raw.decode("utf-8"))
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, str) and 0 < len(detail) <= 300:
            return detail
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        pass
    return f"Core отклонил запрос (HTTP {error.code})."
