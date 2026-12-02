"""Bounded provider-neutral embedding adapters for Lila Core memory retrieval."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Callable, Protocol
from urllib.parse import urlsplit

import httpx

if TYPE_CHECKING:
    from .openai_compatible import OpenAICompatibleConfig


MAX_EMBEDDING_INPUTS = 32
MAX_EMBEDDING_INPUT_CHARS = 4_000
MAX_EMBEDDING_TOTAL_CHARS = 128_000
MAX_EMBEDDING_RESPONSE_BYTES = 1_048_576
MAX_EMBEDDING_DIMENSIONS = 4_096


class EmbeddingError(RuntimeError):
    """Base class for safe, provider-neutral embedding failures."""


class EmbeddingProviderUnavailable(EmbeddingError):
    """The configured embedding endpoint could not complete a request."""


class EmbeddingProviderRejected(EmbeddingError):
    """The endpoint definitively rejected its embedding request."""

    _MESSAGES = {
        "authentication_rejected": "The configured Lila embedding provider rejected authentication",
        "endpoint_not_found": "The configured Lila embedding endpoint or model was not found",
        "redirect_refused": "The configured Lila embedding endpoint redirected the request",
        "request_rejected": "The configured Lila embedding provider rejected the request",
    }

    def __init__(self, reason_code: str) -> None:
        if reason_code not in self._MESSAGES:
            raise ValueError("Unsupported Lila embedding rejection reason")
        self.reason_code = reason_code
        super().__init__(self._MESSAGES[reason_code])


class EmbeddingAdapterContractError(EmbeddingError):
    """An embedding response did not satisfy the bounded vector contract."""


class EmbeddingAdapter(Protocol):
    """Generate vectors without owning memory persistence or retrieval policy."""

    @property
    def provider_id(self) -> str:
        ...

    @property
    def model_id(self) -> str:
        ...

    async def embed(
        self, inputs: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        """Return one finite, equal-dimension vector for every input, in input order."""
        ...


def validate_embedding_inputs(inputs: Sequence[str]) -> tuple[str, ...]:
    if isinstance(inputs, (str, bytes)) or not isinstance(inputs, Sequence):
        raise ValueError("Embedding inputs must be a sequence of text values")
    values = tuple(inputs)
    if not 1 <= len(values) <= MAX_EMBEDDING_INPUTS:
        raise ValueError("Embedding input count is outside the supported bound")
    total_chars = 0
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Embedding inputs must be non-empty text")
        if len(value) > MAX_EMBEDDING_INPUT_CHARS:
            raise ValueError("An embedding input exceeds the supported text bound")
        total_chars += len(value)
    if total_chars > MAX_EMBEDDING_TOTAL_CHARS:
        raise ValueError("Embedding batch exceeds the supported text bound")
    return values


def validate_embedding_vectors(
    vectors: Sequence[Sequence[float]],
    *,
    expected_count: int,
) -> tuple[tuple[float, ...], ...]:
    if (
        isinstance(vectors, (str, bytes))
        or not isinstance(vectors, Sequence)
        or len(vectors) != expected_count
    ):
        raise EmbeddingAdapterContractError(
            "Embedding provider returned an unexpected vector count"
        )

    normalized: list[tuple[float, ...]] = []
    expected_dimensions: int | None = None
    for vector in vectors:
        if isinstance(vector, (str, bytes)) or not isinstance(vector, Sequence):
            raise EmbeddingAdapterContractError(
                "Embedding provider returned an invalid vector"
            )
        if not 1 <= len(vector) <= MAX_EMBEDDING_DIMENSIONS:
            raise EmbeddingAdapterContractError(
                "Embedding provider returned an unsupported vector dimension"
            )
        values: list[float] = []
        for component in vector:
            if isinstance(component, bool) or not isinstance(component, (int, float)):
                raise EmbeddingAdapterContractError(
                    "Embedding provider returned a non-numeric vector component"
                )
            value = float(component)
            if not math.isfinite(value):
                raise EmbeddingAdapterContractError(
                    "Embedding provider returned a non-finite vector component"
                )
            values.append(value)
        if expected_dimensions is None:
            expected_dimensions = len(values)
        elif len(values) != expected_dimensions:
            raise EmbeddingAdapterContractError(
                "Embedding provider returned vectors with inconsistent dimensions"
            )
        normalized.append(tuple(values))
    return tuple(normalized)


def _raise_embedding_status(status_code: int) -> None:
    if 300 <= status_code < 400:
        raise EmbeddingProviderRejected("redirect_refused")
    if status_code in {401, 403}:
        raise EmbeddingProviderRejected("authentication_rejected")
    if status_code == 404:
        raise EmbeddingProviderRejected("endpoint_not_found")
    if status_code in {408, 425, 429} or 500 <= status_code <= 599:
        raise EmbeddingProviderUnavailable(
            "The configured Lila embedding provider is temporarily unavailable"
        )
    if 400 <= status_code < 500:
        raise EmbeddingProviderRejected("request_rejected")
    raise EmbeddingProviderUnavailable(
        "The configured Lila embedding provider is temporarily unavailable"
    )


async def _post_embedding_json(
    http_client: httpx.AsyncClient,
    *,
    endpoint: str,
    config: OpenAICompatibleConfig,
    body: dict[str, object],
) -> dict[str, object]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    response_body = bytearray()
    try:
        async with http_client.stream(
            "POST",
            endpoint,
            json=body,
            headers=headers,
            timeout=httpx.Timeout(float(config.timeout_seconds)),
            follow_redirects=False,
        ) as response:
            if not 200 <= response.status_code < 300:
                _raise_embedding_status(response.status_code)
            async for chunk in response.aiter_bytes(chunk_size=16 * 1024):
                if len(response_body) + len(chunk) > MAX_EMBEDDING_RESPONSE_BYTES:
                    raise EmbeddingAdapterContractError(
                        "Embedding provider response exceeded the supported size"
                    )
                response_body.extend(chunk)
        try:
            payload = json.loads(response_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise EmbeddingAdapterContractError(
                "Embedding provider returned invalid JSON"
            ) from None
        if not isinstance(payload, dict):
            raise EmbeddingAdapterContractError(
                "Embedding provider returned an invalid response object"
            )
        return payload
    except EmbeddingError:
        raise
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise EmbeddingProviderUnavailable(
            "The configured Lila embedding endpoint could not be reached"
        ) from None
    except httpx.HTTPError:
        raise EmbeddingProviderUnavailable(
            "The configured Lila embedding provider is temporarily unavailable"
        ) from None
    finally:
        response_body[:] = bytes(len(response_body))


class OpenAICompatibleEmbeddingAdapter:
    """Call a configured OpenAI-compatible /embeddings endpoint."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        config: OpenAICompatibleConfig,
    ) -> None:
        self._http_client = http_client
        self._config = config
        self._endpoint = config.base_url.rstrip("/") + "/embeddings"

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(provider_id={self._config.provider_id!r}, "
            f"model_id={self._config.model_id!r})"
        )

    @property
    def provider_id(self) -> str:
        return self._config.provider_id

    @property
    def model_id(self) -> str:
        return self._config.model_id

    async def embed(
        self, inputs: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        values = validate_embedding_inputs(inputs)
        payload = await _post_embedding_json(
            self._http_client,
            endpoint=self._endpoint,
            config=self._config,
            body={"model": self._config.model_id, "input": list(values)},
        )
        data = payload.get("data")
        if not isinstance(data, list) or len(data) != len(values):
            raise EmbeddingAdapterContractError(
                "OpenAI-compatible embedding response has an invalid data list"
            )
        ordered: list[Sequence[float] | None] = [None] * len(values)
        for item in data:
            if not isinstance(item, dict):
                raise EmbeddingAdapterContractError(
                    "OpenAI-compatible embedding response contains an invalid item"
                )
            index = item.get("index")
            vector = item.get("embedding")
            if (
                isinstance(index, bool)
                or not isinstance(index, int)
                or not 0 <= index < len(values)
                or ordered[index] is not None
                or not isinstance(vector, list)
            ):
                raise EmbeddingAdapterContractError(
                    "OpenAI-compatible embedding response contains an invalid index or vector"
                )
            ordered[index] = vector
        if any(vector is None for vector in ordered):
            raise EmbeddingAdapterContractError(
                "OpenAI-compatible embedding response omitted an input vector"
            )
        return validate_embedding_vectors(
            tuple(vector for vector in ordered if vector is not None),
            expected_count=len(values),
        )


class OllamaEmbeddingAdapter:
    """Call Ollama's native /api/embed endpoint without protocol guessing."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        config: OpenAICompatibleConfig,
    ) -> None:
        self._http_client = http_client
        self._config = config
        self._endpoint = config.base_url.rstrip("/") + "/api/embed"

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(provider_id={self._config.provider_id!r}, "
            f"model_id={self._config.model_id!r})"
        )

    @property
    def provider_id(self) -> str:
        return self._config.provider_id

    @property
    def model_id(self) -> str:
        return self._config.model_id

    async def embed(
        self, inputs: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        values = validate_embedding_inputs(inputs)
        payload = await _post_embedding_json(
            self._http_client,
            endpoint=self._endpoint,
            config=self._config,
            body={"model": self._config.model_id, "input": list(values)},
        )
        vectors = payload.get("embeddings")
        if not isinstance(vectors, list):
            raise EmbeddingAdapterContractError(
                "Ollama embedding response has no embeddings list"
            )
        return validate_embedding_vectors(vectors, expected_count=len(values))


def create_embedding_adapter(
    http_client: httpx.AsyncClient,
    provider_type: str,
    config: OpenAICompatibleConfig,
) -> EmbeddingAdapter:
    """Choose native Ollama only for its explicit local root endpoint."""
    try:
        parsed = urlsplit(config.base_url)
        port = parsed.port
    except ValueError:
        raise ValueError("Lila embedding provider URL is invalid") from None
    if (
        provider_type == "local"
        and port == 11434
        and parsed.path in {"", "/"}
    ):
        return OllamaEmbeddingAdapter(http_client, config)
    if provider_type not in {"local", "cloud"}:
        raise ValueError("Lila embedding provider type is invalid")
    return OpenAICompatibleEmbeddingAdapter(http_client, config)


class ManagedEmbeddingAdapter:
    """Open one DNS-pinned provider client for each bounded embedding batch."""

    def __init__(
        self,
        *,
        provider_type: str,
        config: OpenAICompatibleConfig,
        http_client_factory: Callable[[str, float], httpx.AsyncClient],
    ) -> None:
        if provider_type not in {"local", "cloud"}:
            raise ValueError("Lila embedding provider type is invalid")
        self._provider_type = provider_type
        self._config = config
        self._http_client_factory = http_client_factory

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(provider_type={self._provider_type!r}, "
            f"provider_id={self._config.provider_id!r}, model_id={self._config.model_id!r})"
        )

    @property
    def provider_id(self) -> str:
        # Keep cache namespaces distinct across provider type and endpoint without
        # persisting or exposing the configured URL.
        endpoint_fingerprint = hashlib.sha256(
            self._config.base_url.rstrip("/").encode("utf-8")
        ).hexdigest()[:16]
        return f"{self._provider_type}:{self._config.provider_id}:{endpoint_fingerprint}"

    @property
    def model_id(self) -> str:
        return self._config.model_id

    async def embed(
        self, inputs: Sequence[str]
    ) -> tuple[tuple[float, ...], ...]:
        client = self._http_client_factory(
            self._provider_type,
            float(self._config.timeout_seconds),
        )
        async with client:
            adapter = create_embedding_adapter(
                client,
                self._provider_type,
                self._config,
            )
            return await adapter.embed(inputs)
