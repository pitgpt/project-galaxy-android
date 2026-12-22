from dataclasses import dataclass, field
import os
from pathlib import Path

from .lila_core.context import (
    DEFAULT_IDENTITY_CONTEXT_TOKENS,
    DEFAULT_MEMORY_CONTEXT_BYTES,
    DEFAULT_MEMORY_RETRIEVAL_LIMIT,
    MAX_MEMORY_CONTEXT_BYTES,
    MAX_MEMORY_RETRIEVAL_LIMIT,
    MAX_IDENTITY_CONTEXT_TOKENS,
)
from .lila_core.openai_compatible import DEFAULT_LILA_SYSTEM_PROMPT
from .lila_core.revocation_service_state import RevocationServiceConfiguration


def _read_secret_setting(name: str, *, max_bytes: int) -> tuple[str | None, bool]:
    """Read a secret from the environment or a mounted secret file, never both."""
    file_name = f"{name}_FILE"
    direct_value = os.getenv(name) or None
    file_path = os.getenv(file_name) or None
    if direct_value is not None and file_path is not None:
        raise RuntimeError(f"Set only one of {name} or {file_name}")
    if file_path is None:
        return direct_value, False

    path = Path(file_path)
    if not path.is_absolute():
        raise RuntimeError(f"{file_name} must be an absolute path")
    try:
        with path.open("rb") as secret_file:
            raw = secret_file.read(max_bytes + 1)
    except OSError:
        raise RuntimeError(f"{file_name} could not be read") from None
    if len(raw) > max_bytes:
        raise RuntimeError(f"{file_name} exceeds the maximum allowed size")
    try:
        value = raw.decode("ascii").strip()
    except UnicodeDecodeError:
        raise RuntimeError(f"{file_name} must contain ASCII text") from None
    return value or None, True


def read_lila_storage_key() -> tuple[bytes | None, bool]:
    """Load the storage key independently of server or provider settings."""
    key_text, file_requested = _read_secret_setting("LILA_STORAGE_ENCRYPTION_KEY", max_bytes=128)
    if key_text is None:
        return None, file_requested
    if len(key_text) != 64:
        raise RuntimeError("LILA_STORAGE_ENCRYPTION_KEY must be a 64-character hexadecimal value")
    try:
        key = bytes.fromhex(key_text)
    except ValueError:
        raise RuntimeError("LILA_STORAGE_ENCRYPTION_KEY must be a 64-character hexadecimal value") from None
    if len(key) != 32:
        raise RuntimeError("LILA_STORAGE_ENCRYPTION_KEY must decode to exactly 32 bytes")
    return key, file_requested


def read_lila_revocation_configuration() -> RevocationServiceConfiguration | None:
    directory = os.getenv("LILA_REVOCATION_STATE_DIR")
    installation_id = os.getenv("LILA_REVOCATION_INSTALLATION_ID")
    if not directory and not installation_id:
        return None
    if not directory or not installation_id:
        raise RuntimeError("Set both LILA_REVOCATION_STATE_DIR and LILA_REVOCATION_INSTALLATION_ID")
    return RevocationServiceConfiguration(Path(directory), installation_id)


@dataclass(frozen=True)
class Settings:
    # Realtime/voice credentials are optional so a local-only Lila deployment
    # does not need an unrelated cloud voice provider configured.
    openai_api_key: str | None = field(repr=False)
    auth_jwks_url: str
    auth_issuer: str
    auth_audience: str
    safety_identifier_hmac_key: str | None = field(repr=False)
    allowed_voices: frozenset[str]
    allowed_character_ids: frozenset[str]
    realtime_model: str = "gpt-realtime"
    client_secret_ttl_seconds: int = 600
    per_user_requests_per_minute: int = 5
    per_user_sessions_per_day: int = 100
    max_active_sessions: int = 2
    session_lease_seconds: int = 90
    environment: str = "development"
    redis_url: str | None = field(default=None, repr=False)
    lila_turns_per_minute: int = 20
    lila_turns_per_day: int = 500
    lila_provider_id: str = "default"
    lila_provider_base_url: str | None = None
    lila_provider_model_id: str | None = None
    lila_provider_api_key: str | None = field(default=None, repr=False)
    lila_provider_timeout_seconds: float = 30.0
    lila_agent_workspaces_json: str | None = field(default=None, repr=False)
    lila_agent_stop_file: str | None = field(default=None, repr=False)
    lila_agent_container_image_id: str | None = None
    lila_database_path: str | None = None
    lila_storage_encryption_key: bytes | None = field(default=None, repr=False)
    lila_revocation_configuration: RevocationServiceConfiguration | None = None
    lila_system_prompt: str = DEFAULT_LILA_SYSTEM_PROMPT
    lila_local_auth_database_path: str | None = None
    lila_local_reasoning_off_model_id: str | None = None
    lila_memory_context_bytes: int = DEFAULT_MEMORY_CONTEXT_BYTES
    lila_memory_context_tokens: int | None = None
    lila_identity_context_tokens: int = DEFAULT_IDENTITY_CONTEXT_TOKENS
    lila_memory_retrieval_limit: int = DEFAULT_MEMORY_RETRIEVAL_LIMIT
    lila_embedding_base_url: str | None = None
    lila_embedding_model_id: str | None = None
    lila_memory_maintenance_interval_seconds: int = 30
    lila_memory_archive_after_days: int = 0
    lila_memory_archive_max_importance: float = 0.25
    lila_memory_consolidation_min_sources: int = 2
    lila_memory_extraction_base_url: str | None = None
    lila_memory_extraction_model_id: str | None = None
    lila_image_generation_enabled: bool = False

    @property
    def lila_storage_is_configured(self) -> bool:
        """Encrypted persistent storage can host the owner-scoped provider catalog."""
        return bool(
            self.lila_database_path
            and self.lila_storage_encryption_key is not None
        )

    @property
    def lila_provider_is_configured(self) -> bool:
        """The legacy operator-selected provider is optional when using the catalog."""
        return bool(self.lila_provider_base_url and self.lila_provider_model_id)

    @property
    def lila_is_configured(self) -> bool:
        return self.lila_storage_is_configured and self.lila_provider_is_configured

    @property
    def lila_provider_configuration_requested(self) -> bool:
        return any((
            self.lila_provider_base_url,
            self.lila_provider_model_id,
            self.lila_provider_api_key,
        ))

    @property
    def lila_configuration_requested(self) -> bool:
        return any((
            self.lila_provider_configuration_requested,
            self.lila_database_path,
            self.lila_storage_encryption_key is not None,
        ))

    @classmethod
    def from_env(cls) -> "Settings":
        try:
            maintenance_interval = int(os.getenv("LILA_MEMORY_MAINTENANCE_INTERVAL_SECONDS", "30"))
        except ValueError:
            raise RuntimeError("LILA_MEMORY_MAINTENANCE_INTERVAL_SECONDS must be an integer") from None
        if not 0 <= maintenance_interval <= 3600:
            raise RuntimeError("LILA_MEMORY_MAINTENANCE_INTERVAL_SECONDS must be between 0 and 3600")
        try:
            archive_after_days = int(os.getenv("LILA_MEMORY_ARCHIVE_AFTER_DAYS", "0"))
            archive_max_importance = float(os.getenv("LILA_MEMORY_ARCHIVE_MAX_IMPORTANCE", "0.25"))
        except ValueError:
            raise RuntimeError("Lila memory archive age and importance must be numeric") from None
        if not 0 <= archive_after_days <= 36500 or not 0 <= archive_max_importance <= 1:
            raise RuntimeError("Lila memory archive age or importance is outside the supported range")
        try:
            consolidation_min_sources = int(os.getenv("LILA_MEMORY_CONSOLIDATION_MIN_SOURCES", "2"))
        except ValueError:
            raise RuntimeError("LILA_MEMORY_CONSOLIDATION_MIN_SOURCES must be an integer") from None
        if consolidation_min_sources != 0 and not 2 <= consolidation_min_sources <= 32:
            raise RuntimeError("LILA_MEMORY_CONSOLIDATION_MIN_SOURCES must be 0 or between 2 and 32")
        try:
            memory_context_bytes = int(os.getenv("LILA_MEMORY_CONTEXT_BYTES", str(DEFAULT_MEMORY_CONTEXT_BYTES)))
        except ValueError:
            raise RuntimeError("LILA_MEMORY_CONTEXT_BYTES must be an integer") from None
        if not 0 <= memory_context_bytes <= MAX_MEMORY_CONTEXT_BYTES:
            raise RuntimeError(f"LILA_MEMORY_CONTEXT_BYTES must be between 0 and {MAX_MEMORY_CONTEXT_BYTES}")
        memory_context_tokens = os.getenv("LILA_MEMORY_CONTEXT_TOKENS")
        try:
            identity_token_budget = int(os.getenv("LILA_IDENTITY_CONTEXT_TOKENS", str(DEFAULT_IDENTITY_CONTEXT_TOKENS)))
        except ValueError:
            raise RuntimeError("LILA_IDENTITY_CONTEXT_TOKENS must be an integer") from None
        if not 0 <= identity_token_budget <= MAX_IDENTITY_CONTEXT_TOKENS:
            raise RuntimeError(f"LILA_IDENTITY_CONTEXT_TOKENS must be between 0 and {MAX_IDENTITY_CONTEXT_TOKENS}")
        try:
            memory_token_budget = int(memory_context_tokens) if memory_context_tokens is not None else None
            memory_retrieval_limit = int(os.getenv("LILA_MEMORY_RETRIEVAL_LIMIT", str(DEFAULT_MEMORY_RETRIEVAL_LIMIT)))
        except ValueError:
            raise RuntimeError("Lila memory token and retrieval limits must be integers") from None
        if memory_token_budget is not None and not 0 <= memory_token_budget <= MAX_MEMORY_CONTEXT_BYTES:
            raise RuntimeError(f"LILA_MEMORY_CONTEXT_TOKENS must be between 0 and {MAX_MEMORY_CONTEXT_BYTES}")
        if not 0 <= memory_retrieval_limit <= MAX_MEMORY_RETRIEVAL_LIMIT:
            raise RuntimeError(f"LILA_MEMORY_RETRIEVAL_LIMIT must be between 0 and {MAX_MEMORY_RETRIEVAL_LIMIT}")
        local_auth_path = os.getenv("LILA_LOCAL_AUTH_DATABASE_PATH") or None
        if local_auth_path and not Path(local_auth_path).is_absolute():
            raise RuntimeError("LILA_LOCAL_AUTH_DATABASE_PATH must be absolute")
        required = (
            "AUTH_JWKS_URL",
            "AUTH_ISSUER",
            "AUTH_AUDIENCE",
        )
        missing = [name for name in required if not os.getenv(name)]
        if missing and not local_auth_path:
            raise RuntimeError("Missing required environment configuration: " + ", ".join(missing))

        ttl = int(os.getenv("REALTIME_CLIENT_SECRET_TTL_SECONDS", "600"))
        if not 10 <= ttl <= 7200:
            raise RuntimeError("REALTIME_CLIENT_SECRET_TTL_SECONDS must be between 10 and 7200")

        request_limit = int(os.getenv("REALTIME_REQUESTS_PER_MINUTE", "5"))
        if request_limit < 1:
            raise RuntimeError("REALTIME_REQUESTS_PER_MINUTE must be at least 1")

        daily_limit = int(os.getenv("REALTIME_SESSIONS_PER_DAY", "100"))
        if daily_limit < 1:
            raise RuntimeError("REALTIME_SESSIONS_PER_DAY must be at least 1")

        lila_turns_per_minute = int(os.getenv("LILA_TURNS_PER_MINUTE", "20"))
        if not 1 <= lila_turns_per_minute <= 1000:
            raise RuntimeError("LILA_TURNS_PER_MINUTE must be between 1 and 1000")
        lila_turns_per_day = int(os.getenv("LILA_TURNS_PER_DAY", "500"))
        if not 1 <= lila_turns_per_day <= 100000:
            raise RuntimeError("LILA_TURNS_PER_DAY must be between 1 and 100000")

        max_active = int(os.getenv("REALTIME_MAX_ACTIVE_SESSIONS", "2"))
        if max_active < 1:
            raise RuntimeError("REALTIME_MAX_ACTIVE_SESSIONS must be at least 1")
        lease_seconds = int(os.getenv("REALTIME_SESSION_LEASE_SECONDS", "90"))
        if lease_seconds < 30:
            raise RuntimeError("REALTIME_SESSION_LEASE_SECONDS must be at least 30")

        environment = os.getenv("GALAXY_ENVIRONMENT", "development").strip().lower()
        if environment not in {"development", "test", "production"}:
            raise RuntimeError("GALAXY_ENVIRONMENT must be development, test, or production")

        redis_url = os.getenv("REDIS_URL") or None
        if environment == "production" and not redis_url:
            raise RuntimeError("REDIS_URL is required when GALAXY_ENVIRONMENT=production")

        lila_provider_base_url = os.getenv("LILA_PROVIDER_BASE_URL") or None
        lila_provider_model_id = os.getenv("LILA_MODEL_ID") or None
        lila_provider_api_key, _ = _read_secret_setting(
            "LILA_PROVIDER_API_KEY", max_bytes=4096
        )
        lila_database_path = os.getenv("LILA_DATABASE_PATH") or None
        lila_storage_encryption_key, storage_key_file_requested = read_lila_storage_key()

        if lila_database_path is not None and not Path(lila_database_path).is_absolute():
            raise RuntimeError("LILA_DATABASE_PATH must be an absolute path on persistent local storage")

        try:
            lila_provider_timeout_seconds = float(os.getenv("LILA_PROVIDER_TIMEOUT_SECONDS", "30"))
        except ValueError:
            raise RuntimeError("LILA_PROVIDER_TIMEOUT_SECONDS must be a number") from None
        if not 1 <= lila_provider_timeout_seconds <= 120:
            raise RuntimeError("LILA_PROVIDER_TIMEOUT_SECONDS must be between 1 and 120")

        lila_provider_id = os.getenv("LILA_PROVIDER_ID", "default").strip()
        lila_system_prompt = os.getenv("LILA_SYSTEM_PROMPT", DEFAULT_LILA_SYSTEM_PROMPT)
        if not lila_system_prompt.strip() or len(lila_system_prompt) > 8000:
            raise RuntimeError("LILA_SYSTEM_PROMPT must contain between 1 and 8000 characters")

        lila_storage_requested = any((
            lila_database_path,
            lila_storage_encryption_key is not None,
            storage_key_file_requested,
        ))
        lila_storage_complete = bool(
            lila_database_path and lila_storage_encryption_key is not None
        )
        lila_provider_requested = any((
            lila_provider_base_url,
            lila_provider_model_id,
            lila_provider_api_key,
        ))
        lila_provider_complete = bool(
            lila_provider_base_url and lila_provider_model_id
        )
        if lila_storage_requested and not lila_storage_complete:
            raise RuntimeError(
                "Lila provider storage is incomplete; set LILA_DATABASE_PATH "
                "and LILA_STORAGE_ENCRYPTION_KEY or LILA_STORAGE_ENCRYPTION_KEY_FILE together"
            )
        image_enabled = os.getenv("LILA_IMAGE_GENERATION_ENABLED", "false").strip().lower()
        if image_enabled not in {"true", "false"}:
            raise RuntimeError("LILA_IMAGE_GENERATION_ENABLED must be true or false")
        if image_enabled == "true" and not lila_storage_complete:
            raise RuntimeError("Lila image generation requires encrypted persistent storage")
        if lila_provider_requested and not (
            lila_provider_complete and lila_storage_complete
        ):
            raise RuntimeError(
                "Lila configuration is incomplete: operator provider settings require LILA_PROVIDER_BASE_URL, "
                "LILA_MODEL_ID, LILA_DATABASE_PATH and LILA_STORAGE_ENCRYPTION_KEY"
            )
        if environment == "production" and not lila_storage_complete:
            raise RuntimeError(
                "Production requires a configured Lila model provider or owner-managed catalog and encrypted persistent storage"
            )

        voices = frozenset(
            item.strip()
            for item in os.getenv("GALAXY_ALLOWED_VOICES", "alloy,ash,ballad,coral,echo,sage,shimmer,verse").split(",")
            if item.strip()
        )
        if not voices:
            raise RuntimeError("GALAXY_ALLOWED_VOICES must contain at least one voice")

        characters = frozenset(
            item.strip()
            for item in os.getenv("GALAXY_ALLOWED_CHARACTER_IDS", "galaxy.default").split(",")
            if item.strip()
        )
        if not characters:
            raise RuntimeError("GALAXY_ALLOWED_CHARACTER_IDS must contain at least one character")

        return cls(
            openai_api_key=os.getenv("OPENAI_API_KEY") or None,
            auth_jwks_url=os.getenv("AUTH_JWKS_URL", ""),
            auth_issuer=os.getenv("AUTH_ISSUER", ""),
            auth_audience=os.getenv("AUTH_AUDIENCE", ""),
            lila_local_auth_database_path=local_auth_path,
            safety_identifier_hmac_key=os.getenv("SAFETY_IDENTIFIER_HMAC_KEY") or None,
            allowed_voices=voices,
            allowed_character_ids=characters,
            realtime_model=os.getenv("REALTIME_MODEL", "gpt-realtime"),
            client_secret_ttl_seconds=ttl,
            per_user_requests_per_minute=request_limit,
            per_user_sessions_per_day=daily_limit,
            max_active_sessions=max_active,
            session_lease_seconds=lease_seconds,
            environment=environment,
            redis_url=redis_url,
            lila_turns_per_minute=lila_turns_per_minute,
            lila_turns_per_day=lila_turns_per_day,
            lila_provider_id=lila_provider_id,
            lila_provider_base_url=lila_provider_base_url,
            lila_provider_model_id=lila_provider_model_id,
            lila_provider_api_key=lila_provider_api_key,
            lila_provider_timeout_seconds=lila_provider_timeout_seconds,
            lila_local_reasoning_off_model_id=os.getenv("LILA_LOCAL_REASONING_OFF_MODEL_ID") or None,
            lila_agent_workspaces_json=os.getenv("LILA_AGENT_WORKSPACES_JSON") or None,
            lila_agent_stop_file=os.getenv("LILA_AGENT_STOP_FILE") or None,
            lila_agent_container_image_id=os.getenv("LILA_AGENT_CONTAINER_IMAGE_ID") or None,
            lila_database_path=lila_database_path,
            lila_storage_encryption_key=lila_storage_encryption_key,
            lila_revocation_configuration=read_lila_revocation_configuration(),
            lila_system_prompt=lila_system_prompt,
            lila_memory_context_bytes=memory_context_bytes,
            lila_memory_context_tokens=memory_token_budget,
            lila_identity_context_tokens=identity_token_budget,
            lila_memory_retrieval_limit=memory_retrieval_limit,
            lila_embedding_base_url=os.getenv("LILA_EMBEDDING_BASE_URL") or None,
            lila_embedding_model_id=os.getenv("LILA_EMBEDDING_MODEL_ID") or None,
            lila_memory_maintenance_interval_seconds=maintenance_interval,
            lila_memory_archive_after_days=archive_after_days,
            lila_memory_archive_max_importance=archive_max_importance,
            lila_memory_consolidation_min_sources=consolidation_min_sources,
            lila_memory_extraction_base_url=os.getenv("LILA_MEMORY_EXTRACTION_BASE_URL") or None,
            lila_memory_extraction_model_id=os.getenv("LILA_MEMORY_EXTRACTION_MODEL_ID") or None,
            lila_image_generation_enabled=image_enabled == "true",
        )
