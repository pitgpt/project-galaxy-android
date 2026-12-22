"""Small standard-library client for the authenticated Lila Core API."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import re
import ssl
from pathlib import Path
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
IMAGE_ROUTE = "/v1/lila/images"
IMAGE_PROVIDER_ROUTE = "/v1/lila/image-providers/comfyui"
MAX_IMAGE_BYTES = 25 * 1024 * 1024
IMAGE_PAGE_SIZE = 10


@dataclass(frozen=True)
class ConnectionSettings:
    core_url: str
    supabase_url: str = ""
    publishable_key: str = field(default="", repr=False)
    local_ca_file: str = field(default="", repr=False)

    @property
    def is_local(self) -> bool:
        return not self.supabase_url and not self.publishable_key

    def validated(self) -> "ConnectionSettings":
        core = _validate_url(self.core_url, "Core URL", allow_path=True)
        if self.is_local:
            parsed = urlsplit(core)
            if parsed.hostname not in {"127.0.0.1", "::1", "localhost"} or parsed.path:
                raise ValueError("Для локального токена нужен адрес Core на этом ПК без пути.")
            ca_path = self.local_ca_file.strip()
            if ca_path and (parsed.scheme!="https" or not Path(ca_path).is_absolute()):
                raise ValueError("Частный CA разрешён только для HTTPS localhost и абсолютного пути публичного сертификата.")
            return ConnectionSettings(core,local_ca_file=ca_path)
        if self.local_ca_file.strip():
            raise ValueError("Частный CA поддерживается только для локального Core, не для Supabase.")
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


class LilaRouteUnsupported(LilaApiError):
    """This invocation made no turn request; no recognized capability was advertised."""


class LilaRouteMismatch(LilaApiError):
    """The pilot Core rejected the exact route before generation."""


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


def _local_core_ssl_context(certificate_file: str) -> ssl.SSLContext:
    """Trust only a deliberately selected public certificate, never disable TLS checks."""
    try:
        with Path(certificate_file).open("rb") as file:
            raw=file.read(65537)
        if not 1<=len(raw)<=65536:
            raise ValueError
        if raw.lstrip().startswith(b"-----BEGIN"):
            pem=raw.decode("ascii").strip()
            if not re.fullmatch(r"-----BEGIN CERTIFICATE-----[\r\nA-Za-z0-9+/=]+-----END CERTIFICATE-----",pem):
                raise ValueError
            source=pem
        else:
            source=raw
        context=ssl.create_default_context(cadata=source)
        if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
            raise ValueError
        return context
    except (OSError,ValueError,UnicodeDecodeError):
        raise ValueError("Выбери один корректный публичный CA-сертификат Core в PEM/DER, не приватный ключ.") from None


class LilaClient:
    def __init__(
        self,
        settings: ConnectionSettings,
        *,
        opener: Callable | None = None,
    ):
        self.settings = settings.validated()
        if opener is None and self.settings.is_local:
            handlers=[urllib.request.ProxyHandler({}), _NoRedirect()]
            if self.settings.local_ca_file:
                handlers.append(urllib.request.HTTPSHandler(context=_local_core_ssl_context(self.settings.local_ca_file)))
            opener = urllib.request.build_opener(*handlers).open
        self._opener = opener or urllib.request.urlopen
        self._image_opener = opener or urllib.request.build_opener(_NoRedirect()).open
        self.session: AuthSession | None = None

    def connect_local(self, token: str) -> None:
        token = token.strip()
        if not self.settings.is_local or re.fullmatch(r"lila_[A-Za-z0-9_-]{43}", token) is None:
            raise ValueError("Укажи действительный локальный токен Lila Core.")
        # No client-side owner guess: the token authenticates a Core-owned
        # identity, and only the validated session may be used for history.
        self.session = AuthSession(token, "unverified")
        try:
            identity = self.get_client_identity()
        except LilaApiError as error:
            self.session = None
            if error.status == 404:
                raise LilaApiError(404, "Core не поддерживает подтверждение владельца. Используй совместимую сборку Core.") from None
            raise
        self.session = AuthSession(token, identity["owner_id"])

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

    def _read_json(self, request, *, auth_error: bool = False, expected_type=dict, opener=None):
        try:
            with (opener or self._opener)(request, timeout=30) as response:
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

    def get_client_identity(self, character_id: str = CHARACTER_ID) -> dict:
        if not isinstance(character_id,str) or not 1<=len(character_id)<=128 or not character_id.isprintable():
            raise ValueError("Некорректный персонаж Core.")
        path="/v1/lila/client-session?"+urllib.parse.urlencode({"character_id":character_id})
        value=self._read_json(self._api_request("GET",path),opener=self._image_opener)
        owner=value.get("owner_id")
        if (not isinstance(owner,str) or not 1<=len(owner)<=128 or not owner.isprintable()
                or value.get("character_id")!=character_id
                or value.get("conversation_id")!=stable_conversation_id(owner,character_id)):
            raise LilaApiError(None,"Core не подтвердил точную учётную запись и диалог.")
        return {"owner_id":owner,"character_id":character_id,"conversation_id":value["conversation_id"]}

    def _checked_image_provider(self, value:dict) -> dict:
        if value.get("provider_id") != "comfyui" or "bearer_token" in value or "api_key" in value:
            raise LilaApiError(None, "Core вернул недопустимые настройки ComfyUI.")
        return value

    def get_image_provider_config(self) -> dict:
        request=self._api_request("GET", IMAGE_PROVIDER_ROUTE + "/config")
        value=self._checked_image_provider(self._read_json(request,opener=self._image_opener))
        if type(value.get("configured")) is not bool or type(value.get("has_bearer_token")) is not bool:
            raise LilaApiError(None,"Core не подтвердил настройки ComfyUI.")
        if value["configured"] and (not isinstance(value.get("base_url"),str)
                                   or not isinstance(value.get("workflow"),dict)):
            raise LilaApiError(None,"Core не подтвердил адрес или workflow.")
        return value

    def save_image_provider_config(self, base_url:str, workflow:dict, *,
                                   bearer_token:str|None=None, clear_bearer_token:bool=False,
                                   timeout_seconds:float=30.0) -> dict:
        if not isinstance(base_url,str) or not 1<=len(base_url)<=2048 or not isinstance(workflow,dict):
            raise ValueError("Укажи адрес ComfyUI и JSON настроек workflow.")
        if not 1<=timeout_seconds<=30 or (bearer_token and clear_bearer_token):
            raise ValueError("Проверь timeout и режим ключа ComfyUI.")
        if bearer_token is not None and (not bearer_token.strip() or len(bearer_token)>4096):
            raise ValueError("Некорректный ключ ComfyUI.")
        payload={"base_url":base_url,"workflow":workflow,"timeout_seconds":timeout_seconds,
                 "clear_bearer_token":clear_bearer_token}
        if bearer_token is not None: payload["bearer_token"]=bearer_token
        if len(json.dumps(payload,ensure_ascii=False).encode("utf-8"))>MAX_JSON_BYTES:
            raise ValueError("Настройки ComfyUI слишком велики.")
        request=self._api_request("PUT",IMAGE_PROVIDER_ROUTE,payload)
        value=self._checked_image_provider(self._read_json(request,opener=self._image_opener))
        if value.get("configured") is not True:
            raise LilaApiError(None,"Core не подтвердил сохранение настроек.")
        return value

    def probe_image_provider(self) -> dict:
        request=self._api_request("POST",IMAGE_PROVIDER_ROUTE + "/test")
        value=self._checked_image_provider(self._read_json(request,opener=self._image_opener))
        if type(value.get("connection_reachable")) is not bool:
            raise LilaApiError(None,"Core не подтвердил проверку подключения.")
        return value

    def get_image_history(self, conversation_id: str, *, cursor: str | None = None) -> dict:
        if not isinstance(conversation_id, str) or not 1 <= len(conversation_id) <= 128:
            raise ValueError("Укажи текущий чат Core.")
        query = {"conversation_id": conversation_id, "limit": IMAGE_PAGE_SIZE}
        if cursor is not None:
            if not isinstance(cursor, str) or not 1 <= len(cursor) <= 256:
                raise ValueError("Некорректный указатель истории изображений.")
            query["cursor"] = cursor
        request = self._api_request("GET", f"{IMAGE_ROUTE}?{urllib.parse.urlencode(query)}")
        page = self._read_json(request, opener=self._image_opener)
        rows = page.get("jobs")
        next_cursor = page.get("next_cursor")
        if (page.get("conversation_id") != conversation_id or not isinstance(rows, list)
                or len(rows) > IMAGE_PAGE_SIZE or (next_cursor is not None and
                (not isinstance(next_cursor, str) or not 1 <= len(next_cursor) <= 256 or next_cursor == cursor))):
            raise LilaApiError(None, "Core вернул некорректную страницу изображений.")
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("conversation_id") != conversation_id:
                raise LilaApiError(None, "Core вернул изображение из другого чата.")
            try:
                identity = str(uuid.UUID(row["job_id"]))
            except (KeyError, ValueError, TypeError, AttributeError):
                raise LilaApiError(None, "Core вернул некорректный номер изображения.") from None
            if identity in seen or identity != row["job_id"]:
                raise LilaApiError(None, "Core вернул повтор или некорректный номер изображения.")
            seen.add(identity)
        return {"conversation_id": conversation_id, "jobs": rows, "next_cursor": next_cursor}

    def _checked_image_job(self, job: dict, conversation_id: str, job_id: str | None = None) -> dict:
        try:
            identity = str(uuid.UUID(job["job_id"]))
            known = {"prepared", "submitting", "submission_unknown", "queued", "running",
                     "provider_completed", "result_pending", "completed", "failed", "cancelled"}
            if (identity != job["job_id"] or (job_id is not None and identity != job_id)
                    or job.get("conversation_id") != conversation_id or job.get("state") not in known):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise LilaApiError(None, "Core не подтвердил изображение этого чата.") from None
        return job

    def submit_image(self, conversation_id: str, prompt: str, idempotency_key: str, *, negative_prompt: str="",
                     width:int=1024,height:int=1024,seed:int|None=None) -> dict:
        if (not isinstance(conversation_id,str) or not 1<=len(conversation_id)<=128 or
            not isinstance(prompt,str) or not prompt.strip() or len(prompt)>12000 or
            not isinstance(negative_prompt,str) or len(negative_prompt)>4000 or
            type(width) is not int or type(height) is not int or not 64<=width<=2048 or not 64<=height<=2048 or
            (seed is not None and (type(seed) is not int or not 0<=seed<=4_294_967_295))):
            raise ValueError("Проверь описание, размеры (64–2048) и seed (0–4294967295).")
        key=str(uuid.UUID(idempotency_key))
        payload={"conversation_id":conversation_id,"prompt":prompt,"negative_prompt":negative_prompt,"width":width,"height":height}
        if seed is not None:payload["seed"]=seed
        request=self._api_request("POST",IMAGE_ROUTE,payload)
        request.add_header("Idempotency-Key",key)
        job=self._checked_image_job(self._read_json(request,opener=self._image_opener),conversation_id)
        if any(job.get(field)!=payload[field] for field in payload if field!="conversation_id"):
            raise LilaApiError(None,"Core не подтвердил исходный запрос изображения.")
        return job

    def lookup_image_request(self, conversation_id: str, idempotency_key: str) -> dict:
        if not isinstance(conversation_id, str) or not 1 <= len(conversation_id) <= 128:
            raise ValueError("Укажи текущий чат Core.")
        query = urllib.parse.urlencode({"conversation_id": conversation_id})
        request = self._api_request("GET", f"/v1/lila/image-requests?{query}")
        request.add_header("Idempotency-Key", str(uuid.UUID(idempotency_key)))
        return self._checked_image_job(self._read_json(request, opener=self._image_opener), conversation_id)

    def get_image_job(self, conversation_id: str, job_id: str) -> dict:
        identity = str(uuid.UUID(job_id))
        request = self._api_request("GET", f"{IMAGE_ROUTE}/{identity}")
        return self._checked_image_job(self._read_json(request, opener=self._image_opener), conversation_id, identity)

    def cancel_queued_image(self, conversation_id: str, original: dict, *, confirmed: bool=False) -> dict:
        if not confirmed:
            raise ValueError("Отмену задания должен явно подтвердить владелец.")
        job=self._checked_image_job(original,conversation_id)
        if job["state"]!="queued":
            raise ValueError("Отменить можно только подтверждённое задание в очереди.")
        identity=job["job_id"]
        response=self._checked_image_job(
            self._read_json(self._api_request("POST",f"{IMAGE_ROUTE}/{identity}/cancel"),opener=self._image_opener),
            conversation_id,identity)
        if response["state"]!="cancelled" or any(response.get(field)!=job.get(field) for field in
                ("prompt","negative_prompt","width","height","seed")):
            raise LilaApiError(None,"Core не подтвердил отмену именно этого задания. Сверь состояние.")
        return response

    def get_image_asset(self, job: dict) -> bytes:
        try:
            identity = str(uuid.UUID(job["job_id"]))
            metadata = job["asset"]
            size, width, height, digest = (
                metadata["byte_size"], metadata["width"], metadata["height"], metadata["sha256"]
            )
            if (job["state"] != "completed" or metadata["mime_type"] != "image/png"
                    or type(size) is not int or not 33 <= size <= MAX_IMAGE_BYTES
                    or type(width) is not int or not 1 <= width <= 8192
                    or type(height) is not int or not 1 <= height <= 8192
                    or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError):
            raise LilaApiError(None, "Core не подтвердил готовое изображение.") from None
        request = self._api_request("GET", f"{IMAGE_ROUTE}/{identity}/asset")
        request.add_header("Accept", "image/png")
        try:
            with self._image_opener(request, timeout=30) as response:
                if response.headers.get("Content-Type", "").split(";")[0].strip().lower() != "image/png":
                    raise LilaApiError(None, "Core вернул не PNG.")
                data = response.read(size + 1)
        except urllib.error.HTTPError as error:
            with error:
                detail = _error_detail(error)
            raise LilaApiError(error.code, detail) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise LilaApiError(None, "Не удалось загрузить изображение из Core.") from None
        if (len(data) != size or hashlib.sha256(data).hexdigest() != digest
                or data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
                or int.from_bytes(data[16:20], "big") != width
                or int.from_bytes(data[20:24], "big") != height):
            raise LilaApiError(None, "Размер или контрольная сумма изображения не совпали.")
        return data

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
        task = _task_snapshot(self._read_json(request))
        chosen = task.get("goal")
        if (not isinstance(chosen, dict) or any(
                chosen.get(field) != goal.get(field) for field in ("conversation_id", "workspace_id")
        )):
            raise LilaApiError(None, "Core не подтвердил чат и рабочую область задачи. Проверь исходный ключ перед повтором.")
        return task

    def list_tasks(self, *, cursor: str | None = None) -> list[dict]:
        query = {"limit": TASK_PAGE_SIZE}
        if cursor is not None:
            query["cursor"] = str(uuid.UUID(cursor))
        page = self._task_page(f"{TASKS_ROUTE}?{urllib.parse.urlencode(query)}")
        ids = {row["task_id"] for row in page}
        if len(ids) != len(page) or query.get("cursor") in ids:
            raise LilaApiError(None, "Core вернул повтор задачи или указателя страницы.")
        return page

    def get_task(self, task_id: str) -> dict:
        path = _task_path(task_id)
        return _task_snapshot(self._read_json(self._api_request("GET", path)), task_id)

    def read_task_review(self, task: dict) -> dict:
        task_id=str(uuid.UUID(task["task_id"])); revision=task["revision"]; state=task["state"]
        if type(revision) is not int or revision<1 or state not in {
                "completed","failed","cancelled","interrupted","outcome_unknown"}:
            raise ValueError("Для этой ревизии нет итогового опыта.")
        value=self._read_json(self._api_request("GET",f"/v1/lila/experiences/tasks/{task_id}/{revision}"))
        try:
            exp=value["experience"]; reflection=value["reflection"]
            if not (exp["source_id"]==task_id and exp["source_revision"]==revision): raise ValueError("invalid review")
            if not (exp["state"]==state and exp["identity_revision"]==task["identity_revision"]): raise ValueError("invalid review")
            if not (exp["protocol_version"]==1 and str(uuid.UUID(exp["experience_id"]))==exp["experience_id"]): raise ValueError("invalid review")
            assessment=exp["assessment"]; checks=exp["checks"]
            if not (assessment in {"verified","discrepancy","inconclusive"}): raise ValueError("invalid review")
            if not (isinstance(checks,list) and len(checks)<=8): raise ValueError("invalid review")
            indices=[]
            for check in checks:
                index=check["criterion_index"]
                if not (type(index) is int and 0<=index<=7 and index not in indices): raise ValueError("invalid review")
                indices.append(index)
                if not (isinstance(check["check"],str) and check["check"].isprintable() and 1<=len(check["check"])<=80): raise ValueError("invalid review")
                if not (check["assessment"] in {"satisfied","mismatch","not_observed"}): raise ValueError("invalid review")
            mismatches=[check["criterion_index"] for check in checks if check["assessment"]=="mismatch"]
            if not (assessment!="verified" or (state=="completed" and all(c["assessment"]=="satisfied" for c in checks))): raise ValueError("invalid review")
            if not (assessment!="discrepancy" or mismatches): raise ValueError("invalid review")
            if reflection is not None:
                if not (reflection["experience_id"]==exp["experience_id"] and reflection["protocol_version"]==1): raise ValueError("invalid review")
                status=reflection["status"]
                if not (status in {"completed","cancelled"}): raise ValueError("invalid review")
                expected=[] if status=="cancelled" else ["verified_outcome"] if assessment=="verified" else (
                    ["criterion_mismatch","cause_unconfirmed"] if mismatches else ["missing_verification","cause_unconfirmed"])
                if not (reflection["findings"]==expected and reflection["mismatch_criteria"]==([] if status=="cancelled" else mismatches)): raise ValueError("invalid review")
        except (AssertionError, KeyError, TypeError, ValueError, AttributeError):
            raise LilaApiError(None,"Core не подтвердил опыт указанной ревизии.") from None
        return value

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

    @staticmethod
    def _provider_id(value: str) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
            raise ValueError("Укажи краткий ID провайдера.")
        return value

    def _checked_text_provider(self, value:dict, expected_id:str|None=None) -> dict:
        try:
            identifier=self._provider_id(value["provider_id"])
            if (expected_id is not None and identifier!=expected_id or value.get("provider_type") not in {"local","cloud"}
                    or not isinstance(value.get("model_id"),str) or not 1<=len(value["model_id"])<=256
                    or type(value.get("enabled")) is not bool or type(value.get("has_api_key")) is not bool
                    or "base_url" in value or "api_key" in value
                    or type(value.get("timeout_seconds")) not in (int,float) or not 1<=value["timeout_seconds"]<=120):
                raise ValueError
        except (KeyError,ValueError,TypeError):
            raise LilaApiError(None,"Core не подтвердил безопасную конфигурацию провайдера.") from None
        return value

    def list_provider_settings(self) -> list[dict]:
        payload=self._read_json(self._api_request("GET","/v1/lila/providers"),opener=self._image_opener)
        rows=payload.get("providers")
        if not isinstance(rows,list) or len(rows)>20 or any(not isinstance(row,dict) for row in rows):
            raise LilaApiError(None,"Core вернул некорректный каталог провайдеров.")
        return [self._checked_text_provider(row) for row in rows]

    def save_text_provider(self, provider_id:str, provider_type:str, base_url:str, model_id:str, *,
                           api_key:str|None=None, clear_api_key:bool=False,
                           timeout_seconds:float=30, enabled:bool=True, create:bool=False) -> dict:
        identifier=self._provider_id(provider_id)
        if (provider_type not in {"local","cloud"} or not isinstance(base_url,str)
                or not 1<=len(base_url.strip())<=2048 or not isinstance(model_id,str)
                or not 1<=len(model_id)<=256 or not model_id.isprintable()
                or not 1<=timeout_seconds<=120 or (api_key and clear_api_key) or (create and clear_api_key)):
            raise ValueError("Проверь параметры провайдера.")
        if api_key is not None and (not api_key.strip() or len(api_key)>4096):
            raise ValueError("Некорректный API key.")
        payload={"provider_type":provider_type,"base_url":base_url.strip(),"model_id":model_id,
                 "timeout_seconds":timeout_seconds,"capabilities":["chat"],"enabled":enabled}
        if api_key is not None:payload["api_key"]=api_key
        path="/v1/lila/providers"
        if create:payload["provider_id"]=identifier
        else:
            path+="/"+identifier
            payload["clear_api_key"]=clear_api_key
        return self._checked_text_provider(self._read_json(self._api_request("POST" if create else "PUT",path,payload),
                                                          opener=self._image_opener),identifier)

    def probe_text_provider(self,provider_id:str)->dict:
        identifier=self._provider_id(provider_id)
        result=self._read_json(self._api_request("POST",f"/v1/lila/providers/{identifier}/probe"),opener=self._image_opener)
        models=result.get("model_ids")
        if (result.get("provider_id")!=identifier or not isinstance(models,list) or len(models)>500
                or any(not isinstance(model,str) or not 1<=len(model)<=256 or not model.isprintable() for model in models)):
            raise LilaApiError(None,"Core не подтвердил список моделей провайдера.")
        return result

    def delete_text_provider(self,provider_id:str)->None:
        identifier=self._provider_id(provider_id)
        response=self._read_json(self._api_request("DELETE",f"/v1/lila/providers/{identifier}"),opener=self._image_opener)
        if response.get("deleted") is not True:
            raise LilaApiError(None,"Core не подтвердил удаление провайдера.")

    def select_text_provider_for_chat(self, conversation_id: str, provider_id: str, model_id: str) -> dict:
        identifier = self._provider_id(provider_id)
        if not isinstance(model_id, str) or not 1 <= len(model_id) <= 256 or not model_id.isprintable():
            raise ValueError("Укажи корректный ID модели.")
        path = "/v1/lila/conversations/" + urllib.parse.quote(conversation_id, safe="") + "/model"
        result = self._read_json(self._api_request("PUT", path, {"provider_id": identifier, "model_id": model_id}),
                                 opener=self._image_opener)
        if (result.get("selected") is not True or result.get("conversation_id") != conversation_id
                or result.get("provider_id") != identifier or result.get("model_id") != model_id):
            raise LilaApiError(None, "Core не подтвердил точный выбор.")
        return result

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

    def list_conversations(self, *, limit:int=30,offset:int=0,image_chats:bool=False) -> dict:
        if type(limit) is not int or type(offset) is not int or not 1<=limit<=50 or not 0<=offset<=10_000:
            raise ValueError("Некорректная страница списка чатов.")
        query=urllib.parse.urlencode({"limit":limit,"offset":offset})
        path="/v1/lila/image-conversations" if image_chats else "/v1/lila/conversations"
        value=self._read_json(self._api_request("GET",path+"?"+query),opener=self._image_opener)
        rows=value.get("conversations")
        following=value.get("next_offset")
        if (set(value)!={"conversations","next_offset"} or not isinstance(rows,list) or len(rows)>limit
                or (following is not None and (type(following) is not int or following!=offset+limit
                                               or following>10_000 or len(rows)!=limit))):
            raise LilaApiError(None,"Core вернул некорректную страницу списка чатов.")
        seen=set()
        for row in rows:
            if not isinstance(row,dict) or set(row)!={"conversation_id","last_activity_epoch_millis"}:
                raise LilaApiError(None,"Core вернул некорректную запись чата.")
            identifier,stamp=row["conversation_id"],row["last_activity_epoch_millis"]
            if (not isinstance(identifier,str) or not 1<=len(identifier)<=128 or not identifier.isprintable()
                    or identifier in seen or type(stamp) is not int or not 0<=stamp<=253402300799999):
                raise LilaApiError(None,"Core вернул некорректную запись чата.")
            seen.add(identifier)
        return value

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

    def _read_turn_status(self, conversation_id: str, idempotency_key: str) -> dict:
        conversation = urllib.parse.quote(conversation_id, safe="")
        key = urllib.parse.quote(idempotency_key, safe="")
        try:
            result = self._read_json(self._api_request(
                "GET", f"/v1/lila/conversations/{conversation}/turns/{key}",
            ))
        except LilaApiError as error:
            if error.status == 404:
                return {"status": "missing"}
            raise
        if result.get("conversation_id") != conversation_id or result.get("status") not in ("pending", "completed"):
            raise LilaApiError(None, "Core вернул некорректное состояние ответа.")
        return result

    def get_turn_status(self, conversation_id: str, idempotency_key: str) -> str:
        return self._read_turn_status(conversation_id, idempotency_key)["status"]

    def get_turn_receipt(self, conversation_id: str, idempotency_key: str) -> tuple[str, dict | None]:
        result = self._read_turn_status(conversation_id, idempotency_key)
        status, response = result["status"], result.get("response")
        if status != "completed":
            if response is not None:
                raise LilaApiError(None, "Core вернул ответ для незавершённого запроса.")
            return status, None
        if not isinstance(response, dict) or response.get("conversation_id") != conversation_id:
            raise LilaApiError(None, "Core не подтвердил точный ответ этого диалога.")
        message = response.get("text")
        if not isinstance(message, str) or not 1 <= len(message) <= 12000:
            raise LilaApiError(None, "Core не подтвердил текст сохранённого ответа.")
        present_core_route(response)
        return status, response

    def get_scoped_recovery_context(self, conversation_id: str) -> dict | None:
        """Read the offered operator scope; never infer it from the GUI selection."""
        result = self._get_scoped_core_json(conversation_id, "recovery-context")
        if result is not None and result.get("chat") != conversation_id:
            raise LilaApiError(None, "Core не подтвердил контекст этого диалога.")
        return result

    def _get_scoped_core_json(self, conversation_id: str, suffix: str) -> dict | None:
        if not self.settings.is_local:
            return None
        if not isinstance(conversation_id, str) or not conversation_id.strip() or len(conversation_id) > 128:
            raise ValueError("Некорректный идентификатор диалога.")
        conversation = urllib.parse.quote(conversation_id, safe="")
        try:
            result = self._read_json(self._api_request(
                "GET", f"/v1/lila/conversations/{conversation}/{suffix}",
            ))
        except LilaApiError as error:
            if error.status in (404, 503):
                return None
            raise
        return result

    def get_scoped_recovery_receipt(self, conversation_id: str, idempotency_key: str) -> dict | None:
        """Read only the opted-in, scoped receipt; never substitute the old endpoint."""
        if not self.settings.is_local:
            return None
        key = str(uuid.UUID(idempotency_key))
        if key != idempotency_key:
            raise ValueError("Некорректный идентификатор попытки.")
        result = self._get_scoped_core_json(conversation_id, f"recovery/{key}")
        if result is None:
            return None
        if (result.get("conversation_id") != conversation_id or result.get("idempotency_key") != key
                or result.get("status") not in ("pending", "completed") or not isinstance(result.get("scope"), dict)):
            raise LilaApiError(None, "Core не подтвердил точный исход сохранённой попытки.")
        return result

    def search_memories(self, query: str, limit: int = 8, *, state: str | None = None, kind:str|None=None, layer:str|None=None, valid_at_ms:int|None=None) -> list[dict]:
        value = query.strip()
        if not value or len(value) > 512 or not 1 <= limit <= 20:
            raise ValueError("Введи запрос от 1 до 512 символов.")
        filters = {"query": value, "limit": limit}
        if state is not None:
            self._validate_memory_state(state)
            filters["state"] = state
        if kind is not None:
            if kind not in {"fact","hypothesis","preference","instruction","observation"}:raise ValueError("Некорректный тип памяти.")
            filters["kind"]=kind
        if layer is not None:
            if layer not in {"working","episodic","semantic","autobiographical","procedural","index","archival"}:raise ValueError("Некорректный слой памяти.")
            filters["layer"]=layer
        if valid_at_ms is not None:
            if type(valid_at_ms) is not int or valid_at_ms<0:raise ValueError("Некорректная дата.")
            filters["valid_at_ms"]=valid_at_ms
        path = "/v1/lila/memories/search?" + urllib.parse.urlencode(filters)
        payload = self._read_json(self._api_request("GET", path))
        memories = payload.get("memories")
        if not isinstance(memories, list) or len(memories) > 20:
            raise LilaApiError(None, "Core вернул некорректный список воспоминаний.")
        selected=[
            item for item in memories
            if isinstance(item, dict) and isinstance(item.get("memory_id"), str)
            and isinstance(item.get("content"), str)
            and (state is None or item.get("state", "active") == state)
        ]
        for item in selected:
            metadata=item.get("metadata") or {}
            try:
                if not isinstance(metadata,dict):raise ValueError()
                if kind is not None and metadata.get("kind")!=kind or layer is not None and metadata.get("layer")!=layer:raise ValueError()
                start,end=metadata.get("valid_from_ms"),metadata.get("valid_until_ms")
                for boundary in (start,end):
                    if boundary is not None and (type(boundary) is not int or boundary<0):raise ValueError()
                if start is not None and end is not None and start>=end:raise ValueError()
                if valid_at_ms is not None and (start is not None and valid_at_ms<start or end is not None and valid_at_ms>=end):raise ValueError()
            except (TypeError,ValueError):
                raise LilaApiError(None,"Core вернул память вне выбранных фильтров.") from None
        return selected

    @staticmethod
    def _memory_path(memory_id: str) -> str:
        if not memory_id.strip() or len(memory_id) > 128:
            raise ValueError("Некорректный идентификатор воспоминания.")
        return "/v1/lila/memories/" + urllib.parse.quote(memory_id, safe="")

    @staticmethod
    def _validate_memory_state(state: str) -> None:
        if state not in {"active", "disputed", "superseded", "archived"}:
            raise ValueError("Некорректное состояние воспоминания.")

    def list_memory_consolidation_proposals(self) -> dict:
        value=self._read_json(self._api_request("GET","/v1/lila/memory/consolidation/proposals"),opener=self._image_opener)
        rows=value.get("proposals")
        count=value.get("candidate_count")
        if (set(value)!={"candidate_count","proposals","truncated"} or type(count) is not int or not 0<=count<=128
                or type(value.get("truncated")) is not bool or not isinstance(rows,list) or len(rows)>32):
            raise LilaApiError(None,"Core вернул некорректный список предложений памяти.")
        seen=set()
        expected={"first_memory_id","second_memory_id","kind","layer","similarity","reason","requires_review","mutation_applied"}
        for row in rows:
            if not isinstance(row,dict) or set(row)!=expected:
                raise LilaApiError(None,"Core вернул некорректное предложение памяти.")
            first,second,score=row["first_memory_id"],row["second_memory_id"],row["similarity"]
            if (not all(isinstance(item,str) and 1<=len(item)<=128 and item.isprintable() for item in (first,second))
                    or first>=second or (first,second) in seen or type(score) not in (int,float)
                    or not math.isfinite(score) or not -1<=score<=1
                    or row["kind"] not in {"fact","hypothesis","preference","instruction","observation"}
                    or row["layer"] not in {None,"working","episodic","semantic","autobiographical","procedural","index","archival"}
                    or row["reason"] not in {"exact_text_duplicate","semantic_overlap"}
                    or row["requires_review"] is not True or row["mutation_applied"] is not False):
                raise LilaApiError(None,"Core не подтвердил безопасное предложение памяти.")
            seen.add((first,second))
        return value

    def get_memory_record(self,memory_id:str)->dict:
        data=self._read_json(self._api_request("GET",self._memory_path(memory_id)),opener=self._image_opener)
        if (data.get("memory_id")!=memory_id or not isinstance(data.get("content"),str)
                or not 1<=len(data["content"])<=4000 or data.get("state","active") not in
                {"active","disputed","superseded","archived",None}):
            raise LilaApiError(None,"Core вернул некорректное воспоминание.")
        return data

    def verify_memory_task_source(self, record: dict) -> dict | None:
        """Read the exact source experience; never turn later memory edits into evidence."""
        meta=record.get("metadata") or {}
        try:
            origin=meta.get("origin"); source=meta.get("task_evidence")
            if origin!="core_verified_task" and source is None:
                return None
            if origin!="core_verified_task" or not isinstance(source,dict):raise ValueError()
            task=source["task_id"]; revision=source["task_revision"]
            if (str(uuid.UUID(task))!=task or type(revision) is not int or revision<1 or
                record.get("memory_id")!=f"agent-outcome-{task}" or meta.get("kind")!="observation" or
                meta.get("layer")!="episodic"):raise ValueError()
        except (KeyError,TypeError,ValueError,AttributeError):
            raise LilaApiError(None,"Core вернул несовместимый источник памяти задачи.") from None
        data=self._read_json(self._api_request("GET",f"/v1/lila/experiences/tasks/{task}/{revision}"))
        try:
            exp=data["experience"]; checks=exp["checks"]
            if (exp["source_id"]!=task or type(exp["source_revision"]) is not int or exp["source_revision"]!=revision
                or exp["protocol_version"]!=1 or exp["state"]!="completed" or exp["assessment"]!="verified"
                or not isinstance(checks,list) or not 1<=len(checks)<=8):raise ValueError()
            indices=set()
            for check in checks:
                index=check["criterion_index"]
                if type(index) is not int or not 0<=index<=7 or index in indices or check["assessment"]!="satisfied":raise ValueError()
                indices.add(index)
        except (KeyError,TypeError,ValueError,AttributeError):
            raise LilaApiError(None,"Core не подтвердил точную ревизию результата задачи.") from None
        return {"task_id":task,"revision":revision,"criteria":len(checks)}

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

    def get_memory_edit_state(self, memory_id: str) -> tuple[str, str]:
        try:
            data = self._read_json(self._api_request("GET", self._memory_path(memory_id) + "/edit"))
        except LilaApiError as error:
            if error.status in (404, 405, 501):
                raise LilaApiError(error.status, "Запись не найдена или Core не поддерживает безопасное редактирование.") from None
            raise
        memory, marker = data.get("memory"), data.get("edit_token")
        if (not isinstance(memory, dict) or memory.get("memory_id") != memory_id
                or not isinstance(memory.get("content"), str)
                or not isinstance(marker, str) or re.fullmatch(r"[a-f0-9]{64}", marker) is None):
            raise LilaApiError(None, "Core не подтвердил версию воспоминания.")
        return memory["content"], marker

    def save_guarded_memory_content(self, memory_id: str, content: str, marker: str) -> str:
        if not content.strip() or len(content) > 4000:
            raise ValueError("Воспоминание должно содержать от 1 до 4000 символов.")
        if not isinstance(marker, str) or re.fullmatch(r"[a-f0-9]{64}", marker) is None:
            raise ValueError("Нет подтверждённой версии воспоминания.")
        payload = {"content": content, "edit_token": marker}
        try:
            data = self._read_json(self._api_request("PUT", self._memory_path(memory_id) + "/edit", payload))
        except LilaApiError as error:
            if error.status == 409:
                raise LilaApiError(409, "Запись уже изменилась. Скопируй черновик и открой её снова.") from None
            raise
        new_marker = data.get("edit_token")
        if (data.get("memory_id") != memory_id or not isinstance(new_marker, str)
                or re.fullmatch(r"[a-f0-9]{64}", new_marker) is None):
            raise LilaApiError(None, "Core не подтвердил сохранение новой версии.")
        return new_marker

    def save_memory_content(self, memory_id: str, content: str) -> None:
        if not content.strip() or len(content) > 4000:
            raise ValueError("Воспоминание должно содержать от 1 до 4000 символов.")
        request = self._api_request("PUT", self._memory_path(memory_id), {"content": content})
        data = self._read_json(request)
        if data.get("memory_id") != memory_id or data.get("saved") is not True:
            raise LilaApiError(None, "Core не подтвердил исправление воспоминания.")

    def resolve_memory_dispute(self,keep_id:str,reject_id:str,keep_marker:str,reject_marker:str,*,confirmed:bool=False) -> dict:
        if not confirmed or keep_id==reject_id or any(not isinstance(marker,str) or re.fullmatch(r"[a-f0-9]{64}",marker) is None
            for marker in (keep_marker,reject_marker)):
            raise ValueError("Подтверди обе точные версии связанных спорных воспоминаний.")
        body={"keep_memory_id":keep_id,"reject_memory_id":reject_id,"keep_edit_token":keep_marker,"reject_edit_token":reject_marker}
        result=self._read_json(self._api_request("POST","/v1/lila/memory/resolve-dispute",body))
        kept,rejected=result.get("kept"),result.get("superseded")
        if (not isinstance(kept,dict) or not isinstance(rejected,dict)
            or kept.get("memory_id")!=keep_id or kept.get("state")!="active"
            or rejected.get("memory_id")!=reject_id or rejected.get("state")!="superseded"):
            raise LilaApiError(None,"Core не подтвердил решение обеих записей. Обнови их.")
        return result

    def forget_guarded_memory(self,memory_id:str,marker:str,*,confirmed:bool=False) -> None:
        if not confirmed or not isinstance(marker,str) or re.fullmatch(r"[a-f0-9]{64}",marker) is None:
            raise ValueError("Подтверди точную версию воспоминания.")
        result=self._read_json(self._api_request("POST",self._memory_path(memory_id)+"/forget",{"edit_token":marker}))
        if result.get("memory_id")!=memory_id or result.get("deleted") is not True:
            raise LilaApiError(None,"Core не подтвердил удаление из памяти. Обнови поиск.")

    def delete_memory(self, memory_id: str) -> bool:
        payload = self._read_json(self._api_request("DELETE", self._memory_path(memory_id)))
        return payload.get("memory_id") == memory_id and payload.get("deleted") is True

    def supports_expected_owner_route(self) -> bool:
        try:
            capability = self._read_json(self._api_request("GET", "/v1/lila/turn-route-capabilities"))
        except LilaApiError as e:
            if e.status == 404:
                return False
            raise
        return capability.get("expected_owner_route") == "v1"

    def stream_turn_expected_route(
        self,
        conversation_id: str,
        message: str,
        idempotency_key: str,
        expected_route: tuple[str, str],
        on_delta: Callable[[str], None],
        *,
        report_review_id: str | None = None,
        lesson_scope: str | None = None,
    ) -> dict:
        if (not isinstance(expected_route, tuple) or len(expected_route) != 2
                or any(not isinstance(value, str) or not value.isprintable()
                       or not 1 <= len(value) <= limit
                       for value, limit in zip(expected_route, (64, 256)))):
            raise ValueError("Invalid expected owner route")
        if not self.supports_expected_owner_route():
            raise LilaRouteUnsupported(None, "Core не поддерживает проверку точной пары провайдер/модель. Запрос не отправлен.")
        return self.stream_turn(
            conversation_id, message, idempotency_key, on_delta,
            report_review_id=report_review_id, lesson_scope=lesson_scope,
            _expected_route=expected_route,
        )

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
        _expected_route: tuple[str, str] | None = None,
    ) -> dict:
        try:
            parsed_key = uuid.UUID(idempotency_key)
        except (ValueError, AttributeError):
            parsed_key = None
        if parsed_key is None or str(parsed_key) != idempotency_key.lower():
            raise ValueError("Idempotency key must be a UUID")
        payload = {"conversation_id": conversation_id, "message": message}
        if _expected_route is not None:
            payload["expected_route"] = {"provider_id": _expected_route[0], "model_id": _expected_route[1]}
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
        received_delta = False
        with response:
            for event, payload in iter_sse_events(response):
                if event == "delta":
                    received_delta = True
                    delta = payload.get("text")
                    if isinstance(delta, str):
                        on_delta(delta)
                elif event == "error":
                    detail = payload.get("detail")
                    if (_expected_route is not None and not received_delta
                            and payload.get("status") == 409 and payload.get("reason") == "route_mismatch"):
                        raise LilaRouteMismatch(409, "Выбор провайдера или модели изменился или недоступен. Запрос не отправлен модели.")
                    raise LilaApiError(payload.get("status"), detail if isinstance(detail, str) else "Core не смог обработать сообщение.")
                elif event == "completed":
                    result = payload.get("response")
                    if (
                        not isinstance(result, dict)
                        or result.get("conversation_id") != conversation_id
                        or not isinstance(result.get("text"), str)
                    ):
                        raise LilaApiError(None, "Core вернул некорректный результат диалога.")
                    present_core_route(result)
                    if (_expected_route is not None
                            and (result.get("fallback_used",False) or (result.get("provider_id"), result.get("model_id")) != _expected_route)):
                        raise LilaApiError(None, "Core не подтвердил точный маршрут ответа. Проверь исходный ключ запроса.")
                    return result
        raise LilaApiError(None, "Поток завершился до подтверждения сохранённого ответа. Повтори отправку тем же ключом.")


def present_core_route(value: dict) -> tuple[str | None,str | None]:
    """Labels come only from the authenticated Core receipt, never from content."""
    provider,model=value.get("provider_id"),value.get("model_id")
    used=value.get("fallback_used",False)
    from_provider,from_model,reason=(value.get("fallback_from_provider_id"),value.get("fallback_from_model_id"),value.get("fallback_reason"))
    def valid(item,limit):
        return isinstance(item,str) and 1<=len(item)<=limit and bool(item.strip())
    def safe(item):
        return "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in item)
    if type(used) is not bool:
        raise LilaApiError(None,"Core вернул некорректное состояние резервной модели.")
    actual=f"{safe(provider)} · {safe(model)}" if valid(provider,64) and valid(model,256) else None
    if not used:
        if any(x is not None for x in (from_provider,from_model,reason)):
            raise LilaApiError(None,"Core вернул несогласованные сведения о резервной модели.")
        return actual,None
    reasons={"primary_connection_unavailable":"нет соединения с основной моделью",
             "primary_provider_unavailable":"основной провайдер недоступен"}
    if (actual is None or not valid(from_provider,64) or not valid(from_model,256) or from_provider==provider
        or not isinstance(reason,str) or reason not in reasons):
        raise LilaApiError(None,"Core вернул некорректные данные резервной модели.")
    return actual,f"Резервная модель: вместо {safe(from_provider)} · {safe(from_model)} ({reasons[reason]})."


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


def _task_display_shape(value: dict) -> bool:
    # Validate exactly the nested fields used by TaskWindow, before any widget
    # or pagination state can change. Other fields remain forward compatible.
    def strings(values):
        return isinstance(values, list) and all(isinstance(item, str) for item in values)

    if any(value.get(name) is not None and not isinstance(value[name], str)
           for name in ("active_step", "error_code")):
        return False

    goal = value.get("goal", {})
    if not isinstance(goal, dict):
        return False
    if ("objective" in goal and not isinstance(goal["objective"], str)) or any(
        goal.get(name) is not None and not isinstance(goal[name], str) for name in ("workspace_id", "autonomy")
    ):
        return False
    if any(not strings(goal.get(name, [])) for name in ("deliverables", "acceptance", "constraints")):
        return False
    evidence = goal.get("evidence", [])
    if not isinstance(evidence, list):
        return False
    for requirement in evidence:
        if not isinstance(requirement, dict) or not isinstance(requirement.get("path"), str):
            return False
        for name in ("expected_git_commit", "expected_sha256"):
            if requirement.get(name) is not None and not isinstance(requirement[name], str):
                return False

    plan = value.get("plan")
    if plan is not None:
        if (not isinstance(plan, dict) or type(plan.get("revision")) is not int or plan["revision"] < 1
                or not isinstance(plan.get("digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", plan["digest"])
                or not isinstance(plan.get("steps"), list)):
            return False
        for step in plan["steps"]:
            if (not isinstance(step, dict) or any(not isinstance(step.get(name), str)
                                                 for name in ("id", "tool_id", "verification"))
                    or not isinstance(step.get("arguments"), dict)
                    or type(step.get("tool_version")) is not int or type(step.get("timeout_seconds")) is not int
                    or type(step.get("retry_limit", 0)) is not int or not strings(step.get("dependencies", []))):
                return False

    checkpoints = value.get("checkpoints", [])
    return isinstance(checkpoints, list) and all(
        isinstance(entry, dict) and isinstance(entry.get("step_id"), str)
        and isinstance(entry.get("observation"), dict) for entry in checkpoints
    )


def _task_snapshot(value, task_id: str | None = None) -> dict:
    if isinstance(value, dict):
        identifier = value.get("task_id")
        revision = value.get("revision")
        try:
            canonical = str(uuid.UUID(identifier)) if isinstance(identifier, str) else None
        except ValueError:
            canonical = None
        if (canonical is not None and canonical == identifier and (task_id is None or canonical == task_id)
                and type(revision) is int and revision > 0 and isinstance(value.get("state"), str)
                and _task_display_shape(value)):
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
