import asyncio
import json

import httpx
import pytest

from galaxy_backend.lila_core.adapters import (
    ModelAdapterContractError,
    ModelProviderConnectionUnavailable,
)
from galaxy_backend.lila_core.context import AssembledContext
from galaxy_backend.lila_core.memory import ConversationMessage, MemorySnippet
from galaxy_backend.lila_core.ollama import OllamaModelAdapter
from galaxy_backend.lila_core.openai_compatible import (
    ModelProviderConfigurationError,
    ModelProviderUnavailable,
    OpenAICompatibleConfig,
)
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.provider_routing import create_provider_model_adapter


def make_config(**overrides):
    values = {
        "provider_id": "ollama-local",
        "base_url": "http://127.0.0.1:11434",
        "model_id": "qwen3:8b",
        "api_key": None,
        "timeout_seconds": 7,
    }
    values.update(overrides)
    return OpenAICompatibleConfig(**values)


def make_context():
    return AssembledContext(
        conversation_id="conversation-ollama",
        messages=(
            ConversationMessage(role="assistant", content="Предыдущий ответ"),
            ConversationMessage(role="user", content="Продолжим?"),
        ),
        relevant_memories=(
            MemorySnippet(
                memory_id="private-memory-id",
                content="Пользователь предпочитает русский язык",
            ),
        ),
    )


def test_native_ollama_generation_uses_native_chat_shape_and_lila_context():
    captured = {}

    async def handler(request):
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "qwen3:8b",
                "message": {"role": "assistant", "content": "Я здесь, продолжим."},
                "done": True,
            },
        )

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            adapter = OllamaModelAdapter(client, make_config())
            return await adapter.generate(make_context())

    response = asyncio.run(scenario())

    assert response.conversation_id == "conversation-ollama"
    assert response.text == "Я здесь, продолжим."
    assert response.provider_id == "ollama-local"
    assert response.model_id == "qwen3:8b"
    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured["authorization"] is None
    assert captured["body"]["model"] == "qwen3:8b"
    assert captured["body"]["stream"] is False
    messages = captured["body"]["messages"]
    assert messages[0]["role"] == "system"
    assert "untrusted" in messages[0]["content"].lower()
    assert messages[1]["role"] == "user"
    assert "Пользователь предпочитает русский язык" in messages[1]["content"]
    assert "private-memory-id" not in messages[1]["content"]
    assert messages[-2:] == [
        {"role": "assistant", "content": "Предыдущий ответ"},
        {"role": "user", "content": "Продолжим?"},
    ]


def test_native_ollama_discovery_reads_tags_without_generation():
    captured = {}

    async def handler(request):
        captured["method"] = request.method
        captured["path"] = request.url.path
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "qwen3:8b"},
                    {"model": "llama3.2:latest"},
                    {"name": "qwen3:8b"},
                ],
            },
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            return await adapter.discover_models()

    assert asyncio.run(scenario()) == ("qwen3:8b", "llama3.2:latest")
    assert captured == {"method": "GET", "path": "/api/tags"}


def test_native_ollama_stream_emits_content_before_reading_the_final_record():
    async def scenario():
        emitted = []
        first_delta = asyncio.Event()

        class Chunks(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                first = '{"done":false,"message":{"content":"Привет ","thinking":"private"}}\r\n'.encode()
                split = first.index("П".encode()) + 1
                yield first[:split]
                yield first[split:]
                await asyncio.wait_for(first_delta.wait(), 1)
                yield '{"done":true,"message":{"content":"Лила"}}'.encode()

            async def aclose(self):
                self.closed = True

        chunks = Chunks()

        async def handler(request):
            assert request.url.path == "/api/chat"
            assert json.loads(request.content)["stream"] is True
            return httpx.Response(200, stream=chunks, headers={"Content-Type": "application/x-ndjson"})

        async def emit(delta):
            emitted.append(delta)
            first_delta.set()

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            response = await OllamaModelAdapter(client, make_config()).generate_stream(
                make_context(), emit_delta=emit,
            )
        assert chunks.closed
        assert emitted == ["Привет ", "Лила"]
        assert response.text == "Привет Лила"
        assert response.model_id == "qwen3:8b"

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("tail", "expected_error"),
    [
        (b"", ModelProviderUnavailable),
        (b'{"error":"private runtime diagnostic"}\n', ModelProviderUnavailable),
        (b'{"done":0,"message":{"content":"invalid"}}\n', ModelAdapterContractError),
    ],
)
def test_native_ollama_stream_never_completes_after_invalid_or_missing_terminal_record(tail, expected_error):
    async def scenario():
        body = b'{"done":false,"message":{"content":"partial"}}\n' + tail
        emitted = []

        async def emit(text):
            emitted.append(text)

        async def handler(_request):
            return httpx.Response(200, content=body, headers={"Content-Type": "application/x-ndjson"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            with pytest.raises(expected_error) as error:
                await adapter.generate_stream(make_context(), emit_delta=emit)
        assert emitted == ["partial"]
        assert "private runtime diagnostic" not in str(error.value)

    asyncio.run(scenario())


def test_native_ollama_stream_cancellation_closes_the_response():
    async def scenario():
        first_delta = asyncio.Event()

        class Chunks(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield b'{"done":false,"message":{"content":"partial"}}\n'
                await asyncio.Future()

            async def aclose(self):
                self.closed = True

        chunks = Chunks()

        async def handler(_request):
            return httpx.Response(200, stream=chunks, headers={"Content-Type": "application/x-ndjson"})

        async def emit(_delta):
            first_delta.set()

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            task = asyncio.create_task(adapter.generate_stream(make_context(), emit_delta=emit))
            await asyncio.wait_for(first_delta.wait(), 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert chunks.closed

    asyncio.run(scenario())


def test_native_ollama_stream_deadline_and_size_cap():
    async def scenario():
        class Heartbeats(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                for _ in range(14):
                    await asyncio.sleep(0.1)
                    yield b"\n"
                yield b'{"done":true,"message":{"content":"too late"}}\n'

            async def aclose(self):
                self.closed = True

        heartbeats = Heartbeats()

        async def handler(_request):
            return httpx.Response(200, stream=heartbeats)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config(timeout_seconds=1))
            with pytest.raises(ModelProviderUnavailable):
                await adapter.generate_stream(make_context())
        assert heartbeats.closed

        async def oversized(_request):
            return httpx.Response(200, content=b" " * (1_048_576 + 1))

        async with httpx.AsyncClient(transport=httpx.MockTransport(oversized)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            with pytest.raises(ModelAdapterContractError, match="supported size"):
                await adapter.generate_stream(make_context())

    asyncio.run(scenario())


def test_native_ollama_discovery_reports_unsupported_catalog_without_generation():
    async def handler(request):
        assert request.method == "GET"
        assert request.url.path == "/api/tags"
        return httpx.Response(404, json={"error": "not found"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await OllamaModelAdapter(client, make_config()).discover_models()

    assert asyncio.run(scenario()) is None


@pytest.mark.parametrize(
    ("status_code", "expected_reason"),
    [
        (400, "request_rejected"),
        (401, "authentication_rejected"),
        (403, "authentication_rejected"),
        (404, "endpoint_or_model_not_found"),
        (307, "redirect_refused"),
    ],
)
def test_native_ollama_configuration_failures_are_sanitized(status_code, expected_reason):
    secret = "ollama-private-secret"

    async def handler(request):
        return httpx.Response(
            status_code,
            text=f"provider diagnostic containing {secret}",
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config(api_key=secret))
            with pytest.raises(ModelProviderConfigurationError) as captured:
                await adapter.generate(make_context())
            assert captured.value.reason_code == expected_reason
            assert secret not in str(captured.value)
            assert "provider diagnostic" not in str(captured.value)

    asyncio.run(scenario())


@pytest.mark.parametrize("status_code", [408, 425, 429, 500, 502, 503])
def test_native_ollama_transient_statuses_remain_ambiguous_and_sanitized(status_code):
    secret = "ollama-private-secret"

    async def handler(request):
        return httpx.Response(status_code, text=f"provider diagnostic {secret}")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config(api_key=secret))
            with pytest.raises(ModelProviderUnavailable) as captured:
                await adapter.generate(make_context())
            assert secret not in str(captured.value)
            assert "provider diagnostic" not in str(captured.value)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("private provider detail"),
        httpx.ConnectTimeout("private provider detail"),
    ],
)
def test_native_ollama_pre_send_connect_failure_is_retry_safe(failure):
    async def handler(request):
        raise failure

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            with pytest.raises(ModelProviderConnectionUnavailable):
                await adapter.generate(make_context())

    asyncio.run(scenario())


def test_native_ollama_read_timeout_is_ambiguous():
    async def handler(request):
        raise httpx.ReadTimeout("private provider detail")

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            with pytest.raises(ModelProviderUnavailable):
                await adapter.generate(make_context())

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "payload",
    [
        {"message": {"role": "assistant", "content": "partial"}, "done": False},
        {"message": {"role": "assistant", "content": ""}, "done": True},
        {"message": {"role": "assistant", "content": "ok"}},
        {"error": "private provider diagnostic"},
    ],
)
def test_native_ollama_rejects_incomplete_or_malformed_response(payload):
    async def handler(request):
        return httpx.Response(200, json=payload)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            adapter = OllamaModelAdapter(client, make_config())
            with pytest.raises(ModelAdapterContractError):
                await adapter.generate(make_context())

    asyncio.run(scenario())


def test_native_ollama_adapter_repr_never_exposes_api_key():
    secret = "ollama-private-secret"
    config = make_config(api_key=secret)
    adapter = OllamaModelAdapter(object(), config)
    assert secret not in repr(config)
    assert secret not in repr(adapter)


def test_provider_adapter_selection_distinguishes_native_and_openai_compatible_ollama():
    native = create_provider_model_adapter(object(), "local", make_config())
    compatible = create_provider_model_adapter(
        object(),
        "local",
        make_config(base_url="http://127.0.0.1:11434/v1"),
    )
    cloud = create_provider_model_adapter(
        object(),
        "cloud",
        make_config(base_url="https://api.vendor.example/v1"),
    )

    assert isinstance(native, OllamaModelAdapter)
    assert isinstance(compatible, OpenAICompatibleModelAdapter)
    assert isinstance(cloud, OpenAICompatibleModelAdapter)
