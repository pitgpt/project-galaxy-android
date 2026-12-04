import asyncio
import sqlite3
import time
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from galaxy_backend.config import Settings
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import (
    CoreTurnResponse,
    ProviderCreateRequest,
    ProviderUpdateRequest,
)
from galaxy_backend.lila_core.memory import (
    ConversationMessage,
    IdempotencyKeyConflict,
    IdempotentTurnInProgress,
    MemoryLink,
    MemorySnippet,
)
from galaxy_backend.lila_core.identity import CanonicalIdentityRepository, PRIMARY_IDENTITY
from galaxy_backend.lila_core.openai_compatible import (
    ModelProviderConfigurationError,
    ModelProviderUnavailable,
)
from galaxy_backend.lila_core.service import CoreTurnService, ModelAdapterContractError
from galaxy_backend.lila_core.sqlite_store import (
    IDEMPOTENT_TURN_UNKNOWN_AFTER_MS,
    SqliteLilaStore,
)
from galaxy_backend.main import create_app


STORE_KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


class FakeAuthenticator:
    def authenticate(self, token: str) -> str:
        identities = {
            "user-a-token": "user-a",
            "user-b-token": "user-b",
        }
        if token not in identities:
            raise HTTPException(status_code=401, detail="Invalid or expired access token")
        return identities[token]


class FakeHttpClient:
    async def aclose(self):
        pass


class RecordingTurnLimiter:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def check(self, principal_id):
        self.calls.append(principal_id)
        if self.error is not None:
            raise self.error


class RecordingEmbeddingAdapter:
    provider_id = "local:test-embedding"
    model_id = "test-embedding-v1"

    def __init__(self):
        self.inputs = []

    async def embed(self, inputs):
        values = tuple(inputs)
        self.inputs.append(values)
        return tuple((float(index + 1), 1.0) for index, _ in enumerate(values))


class LimitAfterFirstTurn:
    """Simulate a turn quota exhausted by a replay after one committed turn."""

    def __init__(self):
        self.calls = []

    async def check(self, principal_id):
        self.calls.append(principal_id)
        if len(self.calls) > 1:
            raise HTTPException(
                status_code=429,
                detail="Lila turn rate limit exceeded",
                headers={"Retry-After": "60"},
            )


class RecordingHistoryReader:
    def __init__(self):
        self.calls = []
        self.appended_turns = []
        self.model_identities = []
        self.identity_revisions = []
        self.reservations = {}
        self.completed = {}

    async def load_recent_messages(self, *, principal_id, conversation_id, limit):
        self.calls.append((principal_id, conversation_id, limit))
        return [
            ConversationMessage(
                role="assistant",
                content=f"history:{principal_id}",
            )
        ]

    async def reserve_idempotent_turn(
        self, *, principal_id, conversation_id, idempotency_key, user_message
    ):
        key = (principal_id, conversation_id, idempotency_key)
        completed = self.completed.get(key)
        if completed is not None:
            if completed[0] != user_message:
                raise IdempotencyKeyConflict("idempotency key conflict")
            return completed[1]
        existing = self.reservations.get(key)
        if existing is not None:
            if existing != user_message:
                raise IdempotencyKeyConflict("idempotency key conflict")
            raise IdempotentTurnInProgress("turn is already in progress")
        self.reservations[key] = user_message
        return None

    async def complete_idempotent_turn(
        self, *, principal_id, conversation_id, idempotency_key,
        user_message, assistant_message, response
    ):
        key = (principal_id, conversation_id, idempotency_key)
        if self.reservations.get(key) != user_message:
            raise RuntimeError("idempotency reservation is missing")
        self.reservations.pop(key)
        self.completed[key] = (user_message, response)
        await self.append_turn(
            principal_id=principal_id,
            conversation_id=conversation_id,
            user_message=user_message,
            assistant_message=assistant_message,
            provider_id=response.provider_id,
            model_id=response.model_id,
            identity_revision=response.identity_revision,
            fallback_from_provider_id=response.fallback_from_provider_id,
            fallback_from_model_id=response.fallback_from_model_id,
            fallback_reason=response.fallback_reason,
        )

    async def release_idempotent_turn(
        self, *, principal_id, conversation_id, idempotency_key, user_message
    ):
        key = (principal_id, conversation_id, idempotency_key)
        if self.reservations.get(key) == user_message:
            self.reservations.pop(key)

    async def append_turn(
        self, *, principal_id, conversation_id, user_message, assistant_message,
        provider_id=None, model_id=None, identity_revision=None,
        fallback_from_provider_id=None, fallback_from_model_id=None, fallback_reason=None
    ):
        self.appended_turns.append((principal_id, conversation_id, user_message, assistant_message))
        self.model_identities.append((provider_id, model_id))
        self.identity_revisions.append(identity_revision)


class RecordingMemoryReader:
    def __init__(self):
        self.calls = []

    async def search_relevant_memories(self, *, principal_id, query, limit):
        self.calls.append((principal_id, query, limit))
        return [
            MemorySnippet(
                memory_id=f"memory-{principal_id}",
                content=f"memory:{principal_id}",
            )
        ]


class RecordingModelAdapter:
    def __init__(self, *, error=None, response=None):
        self.error = error
        self.response = response
        self.contexts = []

    async def generate(self, context):
        self.contexts.append(context)
        if self.error is not None:
            raise self.error
        if self.response is not None:
            return self.response
        return CoreTurnResponse(
            conversation_id=context.conversation_id,
            text="Ответ Лилы",
            emotion="happy",
            provider_id="test-provider",
            model_id="test-model",
            avatar_events=[
                {
                    "type": "avatar.emotion",
                    "payload": {"emotion": "happy", "intensity": 0.75},
                }
            ],
        )



class RecordingProviderAdapter:
    provider_id = "operator-configured"
    model_id = "configured-model"

    def __init__(self, *, models=("model-a", "model-b"), error=None):
        self.models = models
        self.error = error
        self.calls = 0

    async def discover_models(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.models


def make_settings():
    return Settings(
        openai_api_key="sk-test-only",
        auth_jwks_url="https://issuer.example/.well-known/jwks.json",
        auth_issuer="https://issuer.example/",
        auth_audience="galaxy-android",
        safety_identifier_hmac_key="test-hmac-secret-long-enough",
        allowed_voices=frozenset({"alloy"}),
        allowed_character_ids=frozenset({"galaxy.default"}),
    )


def build_service(*, adapter=None):
    history = RecordingHistoryReader()
    memories = RecordingMemoryReader()
    model = adapter or RecordingModelAdapter()
    assembler = ContextAssembler(history, memories, CanonicalIdentityRepository())
    service = CoreTurnService(assembler, model, history)
    return service, history, memories, model


def make_client(
    service=None,
    turn_limiter=None,
    turn_status_limiter=None,
    history_reader=None,
    provider_adapter=None,
    lila_store=None,
    identity_repository=None,
    memory_embedding_adapter=None,
    backfill_limiter=None,
    backfill_api_limiter=None,
    settings=None,
):
    app = create_app(
        settings=settings or make_settings(),
        http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),
        lila_core_service=service,
        lila_turn_rate_limiter=turn_limiter,
        lila_turn_status_rate_limiter=turn_status_limiter,
        lila_history_reader=history_reader,
        lila_provider_adapter=provider_adapter,
        lila_store=lila_store,
        lila_identity_repository=identity_repository,
        lila_memory_embedding_adapter=memory_embedding_adapter,
        lila_memory_backfill_rate_limiter=backfill_limiter,
        lila_memory_backfill_api_rate_limiter=backfill_api_limiter,
    )
    return TestClient(app)


def turn_payload(**extra):
    return {
        "conversation_id": "conversation-1",
        "message": "Привет, Лила",
        **extra,
    }


def turn_headers(token: str = "user-a-token") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": str(uuid4()),
    }


def test_lila_turn_requires_bearer_token():
    service, history, memories, adapter = build_service()
    limiter = RecordingTurnLimiter()
    with make_client(service, limiter) as client:
        response = client.post(
            "/v1/lila/turns",
            headers={"Idempotency-Key": str(uuid4())},
            json=turn_payload(),
        )
    assert response.status_code == 401
    assert limiter.calls == []
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []


def test_lila_turn_requires_idempotency_key_before_rate_limit_or_model():
    service, history, memories, adapter = build_service()
    limiter = RecordingTurnLimiter()
    with make_client(service, limiter) as client:
        response = client.post(
            "/v1/lila/turns",
            headers={"Authorization": "Bearer user-a-token"},
            json=turn_payload(),
        )

    assert response.status_code == 422
    assert limiter.calls == []
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []


def test_lila_turn_rejects_invalid_bearer_token():
    service, history, memories, adapter = build_service()
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers("invalid-token"),
            json=turn_payload(),
        )
    assert response.status_code == 401
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []


def test_lila_turn_uses_jwt_subject_and_returns_typed_avatar_events():
    service, history, memories, adapter = build_service()
    limiter = RecordingTurnLimiter()
    with make_client(service, limiter) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )

    assert response.status_code == 200
    body = response.json()
    assert body["conversation_id"] == "conversation-1"
    assert body["text"] == "Ответ Лилы"
    assert body["emotion"] == "happy"
    assert body["provider_id"] == "test-provider"
    assert body["model_id"] == "test-model"
    assert body["agent_id"] == PRIMARY_IDENTITY.agent_id
    assert body["identity_revision"] == PRIMARY_IDENTITY.identity_revision
    assert body["identity_provenance"] == "canonical"
    assert history.model_identities == [("test-provider", "test-model")]
    assert history.identity_revisions == [PRIMARY_IDENTITY.identity_revision]
    assert body["avatar_events"][0]["type"] == "avatar.emotion"
    assert limiter.calls == ["user-a"]
    assert history.calls == [("user-a", "conversation-1", 20)]
    assert memories.calls == [("user-a", "Привет, Лила", 8)]
    assert history.appended_turns == [
        ("user-a", "conversation-1", "Привет, Лила", "Ответ Лилы")
    ]
    assert adapter.contexts[0].messages[-1].content == "Привет, Лила"
    assert adapter.contexts[0].relevant_memories[0].content == "memory:user-a"


def test_client_cannot_supply_or_override_principal_id():
    service, history, memories, adapter = build_service()
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(principal_id="user-b"),
        )
    assert response.status_code == 422
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []


def test_same_conversation_id_is_scoped_by_authenticated_user():
    service, history, memories, adapter = build_service()
    with make_client(service) as client:
        first = client.post(
            "/v1/lila/turns",
            headers=turn_headers("user-a-token"),
            json=turn_payload(),
        )
        second = client.post(
            "/v1/lila/turns",
            headers=turn_headers("user-b-token"),
            json=turn_payload(),
        )

    assert first.status_code == second.status_code == 200
    assert history.calls == [
        ("user-a", "conversation-1", 20),
        ("user-b", "conversation-1", 20),
    ]
    assert memories.calls == [
        ("user-a", "Привет, Лила", 8),
        ("user-b", "Привет, Лила", 8),
    ]
    assert history.appended_turns == [
        ("user-a", "conversation-1", "Привет, Лила", "Ответ Лилы"),
        ("user-b", "conversation-1", "Привет, Лила", "Ответ Лилы"),
    ]
    assert adapter.contexts[0].messages[0].content == "history:user-a"
    assert adapter.contexts[1].messages[0].content == "history:user-b"
    assert adapter.contexts[0].relevant_memories[0].content == "memory:user-a"
    assert adapter.contexts[1].relevant_memories[0].content == "memory:user-b"


def test_lila_turn_fails_closed_when_service_is_not_configured():
    with make_client() as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )
    assert response.status_code == 503
    assert response.json()["detail"] == "Lila Core is not configured"


def test_provider_failure_is_sanitized_at_api_boundary():
    service, _, _, _ = build_service(
        adapter=RecordingModelAdapter(error=RuntimeError("provider-secret-detail"))
    )
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )
    assert response.status_code == 503
    assert "provider-secret-detail" not in response.text
    assert response.json()["detail"] == "Lila Core is temporarily unavailable"


def test_invalid_provider_output_is_sanitized_as_bad_gateway():
    service, _, _, _ = build_service(
        adapter=RecordingModelAdapter(
            response={
                "conversation_id": "conversation-1",
                "text": "invalid",
                "unexpected": True,
            }
        )
    )
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )
    assert response.status_code == 502
    assert response.json()["detail"] == "Lila model returned an invalid response"


def test_provider_response_for_another_conversation_is_sanitized():
    service, _, _, _ = build_service(
        adapter=RecordingModelAdapter(
            response=CoreTurnResponse(
                conversation_id="another-conversation",
                text="wrong conversation",
            )
        )
    )
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )
    assert response.status_code == 502
    assert response.json()["detail"] == "Lila model returned an invalid response"



def test_lila_turn_rate_limit_rejects_before_context_or_model():
    service, history, memories, adapter = build_service()
    limiter = RecordingTurnLimiter(
        error=HTTPException(
            status_code=429,
            detail="Lila turn rate limit exceeded",
            headers={"Retry-After": "60"},
        )
    )
    with make_client(service, limiter) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"
    assert limiter.calls == ["user-a"]
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []


def test_lila_turn_rate_limiter_backend_failure_is_sanitized():
    service, history, memories, adapter = build_service()
    limiter = RecordingTurnLimiter(error=RuntimeError("redis-password-detail"))
    with make_client(service, limiter) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json=turn_payload(),
        )

    assert response.status_code == 503
    assert "redis-password-detail" not in response.text
    assert response.json()["detail"] == "Lila turn service temporarily unavailable"
    assert history.calls == []
    assert memories.calls == []
    assert adapter.contexts == []



def test_production_requires_shared_redis_for_lila_turn_limits():
    from dataclasses import replace

    settings = replace(make_settings(), environment="production")
    app = create_app(
        settings=settings,
        http_client=FakeHttpClient(),
        authenticator=FakeAuthenticator(),
        rate_limiter=object(),
        lila_turn_rate_limiter=RecordingTurnLimiter(),
    )

    with pytest.raises(
        RuntimeError,
        match="Production requires Redis-backed Lila turn rate limiting",
    ):
        with TestClient(app):
            pass



def build_persistent_service(database_path, *, adapter=None):
    store = SqliteLilaStore(database_path, STORE_KEY)
    model = adapter or RecordingModelAdapter()
    service = CoreTurnService(ContextAssembler(store, store, CanonicalIdentityRepository()), model, store)
    return service, store, model


def test_idempotency_replays_the_committed_response_without_calling_model_twice(tmp_path):
    service, store, adapter = build_persistent_service(tmp_path / "lila.sqlite3")
    key = str(uuid4())
    headers = {
        "Authorization": "Bearer user-a-token",
        "Idempotency-Key": key,
    }

    with make_client(service, lila_store=store) as client:
        first = client.post("/v1/lila/turns", headers=headers, json=turn_payload())
        replay = client.post("/v1/lila/turns", headers=headers, json=turn_payload())
        status = client.get(
            f"/v1/lila/conversations/conversation-1/turns/{key}",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert first.status_code == replay.status_code == 200
    assert status.status_code == 200
    assert first.json()["identity_provenance"] == "canonical"
    assert status.json()["response"]["identity_provenance"] == "canonical"
    assert first.json() == replay.json()
    assert len(adapter.contexts) == 1
    history = asyncio.run(store.load_recent_messages(
        principal_id="user-a", conversation_id="conversation-1", limit=10
    ))
    assert [(item.role, item.content) for item in history] == [
        ("user", "Привет, Лила"),
        ("assistant", "Ответ Лилы"),
    ]


def test_turn_status_reconciliation_uses_separate_quota_after_turn_limit(tmp_path):
    service, store, adapter = build_persistent_service(tmp_path / "lila.sqlite3")
    key = str(uuid4())
    headers = {
        "Authorization": "Bearer user-a-token",
        "Idempotency-Key": key,
    }
    turn_limiter = LimitAfterFirstTurn()
    status_limiter = RecordingTurnLimiter()

    with make_client(
        service,
        turn_limiter,
        turn_status_limiter=status_limiter,
        lila_store=store,
    ) as client:
        first = client.post("/v1/lila/turns", headers=headers, json=turn_payload())
        rate_limited_replay = client.post(
            "/v1/lila/turns", headers=headers, json=turn_payload()
        )
        reconciliation = client.get(
            f"/v1/lila/conversations/conversation-1/turns/{key}",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert first.status_code == 200
    assert rate_limited_replay.status_code == 429
    assert reconciliation.status_code == 200
    assert reconciliation.json()["status"] == "completed"
    assert reconciliation.json()["response"]["text"] == first.json()["text"]
    assert turn_limiter.calls == ["user-a", "user-a"]
    assert status_limiter.calls == ["user-a"]
    assert len(adapter.contexts) == 1


def test_idempotency_key_cannot_be_reused_for_a_different_message(tmp_path):
    service, store, adapter = build_persistent_service(tmp_path / "lila.sqlite3")
    headers = {
        "Authorization": "Bearer user-a-token",
        "Idempotency-Key": str(uuid4()),
    }

    with make_client(service) as client:
        first = client.post("/v1/lila/turns", headers=headers, json=turn_payload())
        conflict = client.post(
            "/v1/lila/turns",
            headers=headers,
            json=turn_payload(message="Совсем другое сообщение"),
        )

    assert first.status_code == 200
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "Idempotency-Key was already used for a different request"
    assert len(adapter.contexts) == 1
    history = asyncio.run(store.load_recent_messages(
        principal_id="user-a", conversation_id="conversation-1", limit=10
    ))
    assert len(history) == 2


def test_pending_idempotency_key_blocks_duplicate_provider_execution(tmp_path):
    service, _, adapter = build_persistent_service(
        tmp_path / "lila.sqlite3",
        adapter=RecordingModelAdapter(error=RuntimeError("ambiguous provider outcome")),
    )
    headers = {
        "Authorization": "Bearer user-a-token",
        "Idempotency-Key": str(uuid4()),
    }

    with make_client(service) as client:
        first = client.post("/v1/lila/turns", headers=headers, json=turn_payload())
        retry = client.post("/v1/lila/turns", headers=headers, json=turn_payload())

    assert first.status_code == 503
    assert retry.status_code == 409
    assert retry.headers["Retry-After"] == "2"
    assert retry.headers["X-Lila-Outcome-Unknown"] == "true"
    assert len(adapter.contexts) == 1
    assert "ambiguous provider outcome" not in retry.text


def test_stale_pending_turn_status_is_explicit_and_retry_stays_blocked(tmp_path):
    database_path = tmp_path / "lila.sqlite3"
    service, store, adapter = build_persistent_service(database_path)
    key = str(uuid4())
    values = {
        "principal_id": "user-a",
        "conversation_id": "conversation-1",
        "idempotency_key": key,
        "user_message": "Привет, Лила",
    }
    assert asyncio.run(store.reserve_idempotent_turn(**values)) is None

    database = sqlite3.connect(database_path)
    database.execute(
        "UPDATE lila_turn_requests SET updated_at_ms=?",
        (int(time.time() * 1000) - IDEMPOTENT_TURN_UNKNOWN_AFTER_MS - 1,),
    )
    database.commit()
    database.close()

    auth = {"Authorization": "Bearer user-a-token"}
    with make_client(service, lila_store=store) as client:
        status = client.get(
            f"/v1/lila/conversations/conversation-1/turns/{key}",
            headers=auth,
        )
        retry = client.post(
            "/v1/lila/turns",
            headers={**auth, "Idempotency-Key": key},
            json=turn_payload(),
        )

    assert status.status_code == 200
    assert status.json() == {
        "conversation_id": "conversation-1",
        "status": "outcome_unknown",
        "response": None,
    }
    assert retry.status_code == 409
    assert retry.headers["X-Lila-Outcome-Unknown"] == "true"
    assert adapter.contexts == []


def test_idempotency_keys_are_scoped_by_authenticated_owner(tmp_path):
    service, store, adapter = build_persistent_service(tmp_path / "lila.sqlite3")
    key = str(uuid4())

    with make_client(service) as client:
        owner_a = client.post(
            "/v1/lila/turns",
            headers={"Authorization": "Bearer user-a-token", "Idempotency-Key": key},
            json=turn_payload(),
        )
        owner_b = client.post(
            "/v1/lila/turns",
            headers={"Authorization": "Bearer user-b-token", "Idempotency-Key": key},
            json=turn_payload(),
        )

    assert owner_a.status_code == owner_b.status_code == 200
    assert len(adapter.contexts) == 2
    history_a = asyncio.run(store.load_recent_messages(
        principal_id="user-a", conversation_id="conversation-1", limit=10
    ))
    history_b = asyncio.run(store.load_recent_messages(
        principal_id="user-b", conversation_id="conversation-1", limit=10
    ))
    assert len(history_a) == len(history_b) == 2


def test_invalid_idempotency_header_is_rejected_before_model_execution():
    service, _, _, adapter = build_service()
    with make_client(service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers={
                "Authorization": "Bearer user-a-token",
                "Idempotency-Key": "not-a-uuid",
            },
            json=turn_payload(),
        )
    assert response.status_code == 422
    assert adapter.contexts == []



def test_lila_history_requires_bearer_token(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", STORE_KEY)
    asyncio.run(store.append_turn(
        principal_id="user-a",
        conversation_id="conversation-1",
        user_message="private history",
        assistant_message="private answer",
    ))

    with make_client(history_reader=store) as client:
        response = client.get(
            "/v1/lila/conversations/conversation-1/messages"
        )

    assert response.status_code == 401


def test_lila_history_is_owner_scoped_and_paginates_without_gaps(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", STORE_KEY)
    for index in range(3):
        asyncio.run(store.append_turn(
            principal_id="user-a",
            conversation_id="shared-conversation",
            user_message=f"user-{index}",
            assistant_message=f"assistant-{index}",
            provider_id=f"provider-{index}",
            model_id=f"model-{index}",
            fallback_from_provider_id="primary-provider" if index == 2 else None,
            fallback_from_model_id="primary-model" if index == 2 else None,
            fallback_reason="primary_connection_unavailable" if index == 2 else None,
            identity_revision=f"{index + 1:064x}",
        ))
    asyncio.run(store.append_turn(
        principal_id="user-b",
        conversation_id="shared-conversation",
        user_message="owner-b-private",
        assistant_message="owner-b-answer",
    ))

    with make_client(history_reader=store) as client:
        headers_a = {"Authorization": "Bearer user-a-token"}
        headers_b = {"Authorization": "Bearer user-b-token"}
        first = client.get(
            "/v1/lila/conversations/shared-conversation/messages",
            headers=headers_a,
            params={"limit": 2},
        )
        second = client.get(
            "/v1/lila/conversations/shared-conversation/messages",
            headers=headers_a,
            params={"limit": 2, "before_sequence": first.json()["next_before_sequence"]},
        )
        third = client.get(
            "/v1/lila/conversations/shared-conversation/messages",
            headers=headers_a,
            params={"limit": 2, "before_sequence": second.json()["next_before_sequence"]},
        )
        other_owner = client.get(
            "/v1/lila/conversations/shared-conversation/messages",
            headers=headers_b,
            params={"limit": 20},
        )

    assert first.status_code == second.status_code == third.status_code == 200
    assert [item["content"] for item in first.json()["messages"]] == [
        "user-2", "assistant-2"
    ]
    assert first.json()["messages"][0]["provider_id"] is None
    assert first.json()["messages"][0]["model_id"] is None
    assert first.json()["messages"][1]["provider_id"] == "provider-2"
    assert first.json()["messages"][1]["model_id"] == "model-2"
    assert first.json()["messages"][1]["fallback_used"] is True
    assert first.json()["messages"][1]["fallback_from_provider_id"] == "primary-provider"
    assert first.json()["messages"][1]["fallback_from_model_id"] == "primary-model"
    assert first.json()["messages"][1]["fallback_reason"] == "primary_connection_unavailable"
    assert first.json()["messages"][0]["fallback_used"] is False
    assert first.json()["messages"][0]["identity_revision"] is None
    assert first.json()["messages"][1]["identity_revision"] == f"{3:064x}"
    assert first.json()["next_before_sequence"] == 5
    assert [item["content"] for item in second.json()["messages"]] == [
        "user-1", "assistant-1"
    ]
    assert second.json()["next_before_sequence"] == 3
    assert [item["content"] for item in third.json()["messages"]] == [
        "user-0", "assistant-0"
    ]
    assert third.json()["next_before_sequence"] is None
    assert [item["content"] for item in other_owner.json()["messages"]] == [
        "owner-b-private", "owner-b-answer"
    ]
    assert all(item["identity_revision"] is None for item in other_owner.json()["messages"])
    assert "owner-b-private" not in [
        item["content"]
        for page in (first.json(), second.json(), third.json())
        for item in page["messages"]
    ]
    assert all(
        item["sequence"] > 0 and item["created_at_epoch_millis"] >= 0
        for page in (first.json(), second.json(), third.json())
        for item in page["messages"]
    )


def test_lila_history_fails_closed_without_history_reader_and_bounds_page_size():
    with make_client() as client:
        unavailable = client.get(
            "/v1/lila/conversations/conversation-1/messages",
            headers={"Authorization": "Bearer user-a-token"},
        )
        oversized = client.get(
            "/v1/lila/conversations/conversation-1/messages",
            headers={"Authorization": "Bearer user-a-token"},
            params={"limit": 21},
        )

    assert unavailable.status_code == 503
    assert oversized.status_code == 422



def test_lila_provider_probe_requires_bearer_token_without_outbound_call():
    adapter = RecordingProviderAdapter()
    limiter = RecordingTurnLimiter()
    with make_client(turn_limiter=limiter, provider_adapter=adapter) as client:
        response = client.post("/v1/lila/provider/probe")

    assert response.status_code == 401
    assert adapter.calls == 0
    assert limiter.calls == []


def test_lila_provider_probe_returns_only_bounded_non_secret_model_metadata():
    adapter = RecordingProviderAdapter(models=("qwen-local", "llama-local"))
    limiter = RecordingTurnLimiter()
    with make_client(turn_limiter=limiter, provider_adapter=adapter) as client:
        response = client.post(
            "/v1/lila/provider/probe",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "provider_id": "operator-configured",
        "configured_model_id": "configured-model",
        "models_endpoint_responded": True,
        "model_discovery_supported": True,
        "model_ids": ["qwen-local", "llama-local"],
        "chat_completion_verified": False,
    }
    assert limiter.calls == ["user-a"]
    assert adapter.calls == 1
    assert "base_url" not in response.text
    assert "api_key" not in response.text
    assert "provider-secret" not in response.text


def test_lila_provider_probe_reports_unsupported_models_route_without_claiming_chat_test():
    adapter = RecordingProviderAdapter(models=None)
    with make_client(provider_adapter=adapter) as client:
        response = client.post(
            "/v1/lila/provider/probe",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 200
    assert response.json()["models_endpoint_responded"] is True
    assert response.json()["model_discovery_supported"] is False
    assert response.json()["model_ids"] == []
    assert response.json()["chat_completion_verified"] is False


def test_lila_provider_probe_fails_closed_when_no_provider_is_configured():
    with make_client() as client:
        response = client.post(
            "/v1/lila/provider/probe",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Lila model provider is not configured"


def test_lila_provider_probe_obeys_per_user_rate_limit_before_network_call():
    adapter = RecordingProviderAdapter()
    limiter = RecordingTurnLimiter(
        error=HTTPException(
            status_code=429,
            detail="Lila turn rate limit exceeded",
            headers={"Retry-After": "60"},
        )
    )
    with make_client(turn_limiter=limiter, provider_adapter=adapter) as client:
        response = client.post(
            "/v1/lila/provider/probe",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"
    assert limiter.calls == ["user-a"]
    assert adapter.calls == 0


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_detail"),
    [
        (
            ModelProviderConfigurationError("authentication_rejected"),
            502,
            "Lila model provider rejected authentication; verify its credentials and access permissions.",
        ),
        (
            ModelProviderUnavailable("private-provider-detail"),
            503,
            "Lila model endpoint is temporarily unavailable",
        ),
        (
            ModelAdapterContractError("private-provider-detail"),
            502,
            "Lila model provider returned an invalid model catalog",
        ),
    ],
)
def test_lila_provider_probe_sanitizes_provider_failures(
    error, expected_status, expected_detail
):
    adapter = RecordingProviderAdapter(error=error)
    with make_client(provider_adapter=adapter) as client:
        response = client.post(
            "/v1/lila/provider/probe",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == expected_status
    assert response.json()["detail"] == expected_detail
    assert "private-provider-detail" not in response.text

def test_lila_memory_routes_require_bearer_authentication(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", STORE_KEY)
    with make_client(lila_store=store) as client:
        saved = client.put(
            "/v1/lila/memories/private-memory",
            json={"content": "The user enjoys nebula photography"},
        )
        searched = client.get(
            "/v1/lila/memories/search",
            params={"query": "nebula"},
        )
        deleted = client.delete("/v1/lila/memories/private-memory")
        detailed = client.get("/v1/lila/memories/private-memory")
        corrected = client.post(
            "/v1/lila/memories/private-memory/corrections",
            json={
                "content": "A corrected private memory",
                "memory_type": "semantic",
            },
        )
        backfill_status = client.get("/v1/lila/memory/vector-backfill")
        backfill_run = client.post(
            "/v1/lila/memory/vector-backfill",
            json={"batch_size": 1},
        )
        consolidation = client.get("/v1/lila/memory/consolidation/proposals")

    assert saved.status_code == 401
    assert searched.status_code == 401
    assert deleted.status_code == 401
    assert detailed.status_code == 401
    assert corrected.status_code == 401
    assert backfill_status.status_code == 401
    assert backfill_run.status_code == 401
    assert consolidation.status_code == 401


def test_lila_memory_consolidation_proposals_are_owner_scoped_and_review_only(tmp_path):
    from dataclasses import replace

    database_path = tmp_path / "lila-consolidation-api.sqlite3"
    store = SqliteLilaStore(database_path, STORE_KEY)
    owner_a_memories = (
        MemorySnippet(
            memory_id="owner-a-duplicate-1",
            content="Lila remembers the Galaxy architecture.",
            memory_type="semantic",
            status="confirmed",
        ),
        MemorySnippet(
            memory_id="owner-a-duplicate-2",
            content="  lila remembers the galaxy architecture. ",
            memory_type="semantic",
            status="confirmed",
        ),
    )
    owner_b_memory = MemorySnippet(
        memory_id="owner-b-single",
        content="Lila remembers the Galaxy architecture.",
        memory_type="semantic",
        status="confirmed",
    )
    adapter = RecordingEmbeddingAdapter()
    for memory in owner_a_memories:
        asyncio.run(store.save_memory(principal_id="user-a", memory=memory))
    asyncio.run(store.save_memory(principal_id="user-b", memory=owner_b_memory))
    asyncio.run(store.save_memory_vectors(
        principal_id="user-a",
        embeddings=tuple((memory, (1.0, 0.0)) for memory in owner_a_memories),
        provider_id=adapter.provider_id,
        model_id=adapter.model_id,
    ))
    asyncio.run(store.save_memory_vectors(
        principal_id="user-b",
        embeddings=((owner_b_memory, (1.0, 0.0)),),
        provider_id=adapter.provider_id,
        model_id=adapter.model_id,
    ))

    api_budget = RecordingTurnLimiter()
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)
    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_api_limiter=api_budget,
        settings=settings,
    ) as client:
        owner_a = client.get(
            "/v1/lila/memory/consolidation/proposals",
            headers={"Authorization": "Bearer user-a-token"},
        )
        owner_b = client.get(
            "/v1/lila/memory/consolidation/proposals",
            headers={"Authorization": "Bearer user-b-token"},
        )

    assert owner_a.status_code == owner_b.status_code == 200
    assert owner_a.headers["Cache-Control"] == "no-store"
    assert owner_a.json()["candidate_count"] == 2
    assert owner_a.json()["truncated"] is False
    assert len(owner_a.json()["proposals"]) == 1
    proposal = owner_a.json()["proposals"][0]
    assert proposal["first_memory_id"] == "owner-a-duplicate-1"
    assert proposal["second_memory_id"] == "owner-a-duplicate-2"
    assert proposal["reason"] == "exact_text_duplicate"
    assert proposal["requires_review"] is True
    assert proposal["mutation_applied"] is False
    assert "content" not in proposal
    assert owner_b.json()["candidate_count"] == 1
    assert owner_b.json()["proposals"] == []
    assert "Galaxy architecture" not in owner_a.text
    assert "Galaxy architecture" not in owner_b.text
    assert "owner-a-duplicate" not in owner_b.text
    assert adapter.inputs == []
    assert api_budget.calls == ["user-a", "user-b"]


def test_lila_memory_consolidation_proposals_reject_nan_threshold(tmp_path):
    from dataclasses import replace

    store = SqliteLilaStore(tmp_path / "lila-consolidation-nan.sqlite3", STORE_KEY)
    adapter = RecordingEmbeddingAdapter()
    budget = RecordingTurnLimiter()
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)
    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_api_limiter=budget,
        settings=settings,
    ) as client:
        response = client.get(
            "/v1/lila/memory/consolidation/proposals?min_similarity=NaN",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Lila memory consolidation request is invalid"
    assert adapter.inputs == []
    assert budget.calls == []

    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_api_limiter=budget,
        settings=settings,
    ) as client:
        too_low = client.get(
            "/v1/lila/memory/consolidation/proposals?min_similarity=0.94",
            headers={"Authorization": "Bearer user-a-token"},
        )
        too_high = client.get(
            "/v1/lila/memory/consolidation/proposals?min_similarity=1.01",
            headers={"Authorization": "Bearer user-a-token"},
        )
    assert too_low.status_code == too_high.status_code == 422
    assert too_low.json()["detail"] == too_high.json()["detail"] == "Lila memory consolidation request is invalid"
    assert adapter.inputs == []
    assert budget.calls == []


def test_lila_memory_consolidation_proposals_use_independent_maintenance_budget(tmp_path):
    from dataclasses import replace

    store = SqliteLilaStore(tmp_path / "lila-consolidation-budget.sqlite3", STORE_KEY)
    adapter = RecordingEmbeddingAdapter()
    budget = RecordingTurnLimiter(
        error=HTTPException(
            status_code=429,
            detail="maintenance budget exhausted",
            headers={"Retry-After": "60"},
        )
    )
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)
    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_api_limiter=budget,
        settings=settings,
    ) as client:
        response = client.get(
            "/v1/lila/memory/consolidation/proposals",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 429
    assert response.json()["detail"] == "Lila memory consolidation API rate limit exceeded"
    assert response.headers["Retry-After"] == "60"
    assert budget.calls == ["user-a"]
    assert adapter.inputs == []


def test_lila_memory_backfill_status_is_owner_scoped_and_resumes_after_restart(tmp_path):
    from dataclasses import replace

    database_path = tmp_path / "lila-backfill-api.sqlite3"
    store = SqliteLilaStore(database_path, STORE_KEY)
    for index in range(18):
        asyncio.run(store.save_memory(
            principal_id="user-a",
            memory=MemorySnippet(
                memory_id=f"owner-a-memory-{index:02d}",
                content=f"private owner A memory {index}",
            ),
        ))
    asyncio.run(store.save_memory(
        principal_id="user-b",
        memory=MemorySnippet(
            memory_id="owner-b-memory",
            content="private owner B memory",
        ),
    ))

    adapter = RecordingEmbeddingAdapter()
    budget = RecordingTurnLimiter()
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)
    owner_a = {"Authorization": "Bearer user-a-token"}
    owner_b = {"Authorization": "Bearer user-b-token"}

    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_limiter=budget,
        settings=settings,
    ) as client:
        initial = client.get("/v1/lila/memory/vector-backfill", headers=owner_a)
        first = client.post(
            "/v1/lila/memory/vector-backfill",
            headers=owner_a,
            json={"batch_size": 16},
        )
        other_owner = client.get(
            "/v1/lila/memory/vector-backfill",
            headers=owner_b,
        )

    assert initial.status_code == 200
    assert initial.json() == {
        "state": "not_started",
        "scanned_count": 0,
        "remaining_count": 18,
        "updated_at_epoch_millis": 0,
    }
    assert first.status_code == 200
    assert first.json()["status"]["state"] == "running"
    assert first.json()["status"]["scanned_count"] == 16
    assert first.json()["status"]["remaining_count"] == 2
    assert first.json()["batch"] == {
        "state": "progressed",
        "scanned_count": 16,
        "embedded_count": 16,
        "skipped_count": 0,
        "complete": False,
    }
    assert other_owner.status_code == 200
    assert other_owner.json()["state"] == "not_started"
    assert other_owner.json()["remaining_count"] == 1
    assert "owner-a-memory" not in other_owner.text
    assert "provider_id" not in first.text
    assert "model_id" not in first.text
    assert "lease" not in first.text.lower()
    assert budget.calls == ["user-a"]
    assert sum(len(call) for call in adapter.inputs) == 16
    assert all(
        content.startswith("private owner A")
        for call in adapter.inputs
        for content in call
    )

    # Reopen the same encrypted store and continue from its durable checkpoint.
    reopened = SqliteLilaStore(database_path, STORE_KEY)
    with make_client(
        lila_store=reopened,
        memory_embedding_adapter=adapter,
        backfill_limiter=budget,
        settings=settings,
    ) as client:
        resumed = client.get(
            "/v1/lila/memory/vector-backfill",
            headers=owner_a,
        )
        second = client.post(
            "/v1/lila/memory/vector-backfill",
            headers=owner_a,
            json={"batch_size": 16},
        )
        completed = client.post(
            "/v1/lila/memory/vector-backfill",
            headers=owner_a,
            json={"batch_size": 16},
        )

    assert resumed.status_code == 200
    assert resumed.json()["state"] == "running"
    assert resumed.json()["scanned_count"] == 16
    assert resumed.json()["remaining_count"] == 2
    assert second.status_code == 200
    assert second.json()["status"]["state"] == "complete"
    assert second.json()["status"]["scanned_count"] == 18
    assert second.json()["status"]["remaining_count"] == 0
    assert second.json()["batch"]["embedded_count"] == 2
    assert second.json()["batch"]["complete"] is True
    assert completed.status_code == 200
    assert completed.json()["batch"]["state"] == "complete"
    assert budget.calls == ["user-a", "user-a"]
    assert sum(len(call) for call in adapter.inputs) == 18


def test_lila_memory_backfill_requires_explicit_dimension_and_has_separate_budget(tmp_path):
    from dataclasses import replace

    store = SqliteLilaStore(tmp_path / "lila-backfill-budget.sqlite3", STORE_KEY)
    memory = MemorySnippet(memory_id="budget-memory", content="budget private memory")
    asyncio.run(store.save_memory(principal_id="user-a", memory=memory))
    adapter = RecordingEmbeddingAdapter()
    budget = RecordingTurnLimiter(HTTPException(
        status_code=429,
        detail="internal limiter detail",
        headers={"Retry-After": "60"},
    ))
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)

    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_limiter=budget,
        settings=settings,
    ) as client:
        limited = client.post(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
            json={"batch_size": 1},
        )

    assert limited.status_code == 429
    assert limited.json()["detail"] == "Lila memory backfill budget exceeded"
    assert limited.headers["Retry-After"] == "60"
    assert "internal limiter detail" not in limited.text
    assert adapter.inputs == []
    assert budget.calls == ["user-a"]

    no_dimensions = replace(make_settings(), lila_memory_embedding_dimensions=None)
    with make_client(
        lila_store=store,
        memory_embedding_adapter=adapter,
        settings=no_dimensions,
    ) as client:
        unavailable = client.post(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
            json={"batch_size": 1},
        )
    assert unavailable.status_code == 503
    assert adapter.inputs == []


def test_lila_memory_backfill_control_api_is_independent_from_chat_and_batch_budgets(tmp_path):
    from dataclasses import replace

    store = SqliteLilaStore(tmp_path / "lila-backfill-api-budget-isolation.sqlite3", STORE_KEY)
    asyncio.run(store.save_memory(
        principal_id="user-a",
        memory=MemorySnippet(memory_id="api-budget-memory", content="private backfill content"),
    ))
    adapter = RecordingEmbeddingAdapter()
    chat_limiter = RecordingTurnLimiter(HTTPException(
        status_code=429,
        detail="chat quota exhausted",
        headers={"Retry-After": "60"},
    ))
    api_limiter = RecordingTurnLimiter()
    batch_limiter = RecordingTurnLimiter()
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)

    with make_client(
        turn_limiter=chat_limiter,
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_limiter=batch_limiter,
        backfill_api_limiter=api_limiter,
        settings=settings,
    ) as client:
        status_response = client.get(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
        )
        batch_response = client.post(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
            json={"batch_size": 1},
        )

    assert status_response.status_code == 200
    assert status_response.json()["state"] == "not_started"
    assert batch_response.status_code == 200
    assert batch_response.json()["status"]["state"] == "complete"
    assert batch_response.json()["batch"]["embedded_count"] == 1
    assert chat_limiter.calls == []
    assert api_limiter.calls == ["user-a", "user-a"]
    assert batch_limiter.calls == ["user-a"]
    assert sum(len(call) for call in adapter.inputs) == 1


def test_lila_memory_backfill_control_api_has_a_separate_redacted_limit(tmp_path):
    from dataclasses import replace

    store = SqliteLilaStore(tmp_path / "lila-backfill-api-control-limit.sqlite3", STORE_KEY)
    asyncio.run(store.save_memory(
        principal_id="user-a",
        memory=MemorySnippet(memory_id="api-limit-memory", content="private backfill content"),
    ))
    adapter = RecordingEmbeddingAdapter()
    chat_limiter = RecordingTurnLimiter(HTTPException(
        status_code=429,
        detail="chat quota exhausted",
    ))
    api_limiter = RecordingTurnLimiter(HTTPException(
        status_code=429,
        detail="internal redis key and limiter details",
        headers={"Retry-After": "17"},
    ))
    batch_limiter = RecordingTurnLimiter()
    settings = replace(make_settings(), lila_memory_embedding_dimensions=2)

    with make_client(
        turn_limiter=chat_limiter,
        lila_store=store,
        memory_embedding_adapter=adapter,
        backfill_limiter=batch_limiter,
        backfill_api_limiter=api_limiter,
        settings=settings,
    ) as client:
        status_response = client.get(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
        )
        batch_response = client.post(
            "/v1/lila/memory/vector-backfill",
            headers={"Authorization": "Bearer user-a-token"},
            json={"batch_size": 1},
        )

    for response in (status_response, batch_response):
        assert response.status_code == 429
        assert response.json()["detail"] == "Lila memory backfill API rate limit exceeded"
        assert response.headers["Retry-After"] == "17"
        assert "internal redis key" not in response.text
        assert "chat quota" not in response.text
    assert chat_limiter.calls == []
    assert api_limiter.calls == ["user-a", "user-a"]
    assert batch_limiter.calls == []
    assert adapter.inputs == []


def test_lila_memory_api_is_owner_scoped_and_survives_store_reopen(tmp_path):
    database_path = tmp_path / "lila.sqlite3"
    owner_a = {"Authorization": "Bearer user-a-token"}
    owner_b = {"Authorization": "Bearer user-b-token"}

    memory_store = SqliteLilaStore(database_path, STORE_KEY)
    with make_client(lila_store=memory_store) as client:
        saved = client.put(
            "/v1/lila/memories/shared-memory",
            headers=owner_a,
            json={
                "content": "The user enjoys nebula photography and astronomy",
                "memory_type": "episodic",
                "status": "confirmed",
                "confidence": 0.91,
                "importance": 0.85,
                "valid_from_epoch_millis": 1_795_000_000_000,
            },
        )
        assert saved.status_code == 200
        assert saved.json() == {"memory_id": "shared-memory", "saved": True}

        other_owner_search = client.get(
            "/v1/lila/memories/search",
            headers=owner_b,
            params={"query": "nebula"},
        )
        assert other_owner_search.status_code == 200
        assert other_owner_search.json()["memories"] == []

        other_owner_delete = client.delete(
            "/v1/lila/memories/shared-memory",
            headers=owner_b,
        )
        assert other_owner_delete.status_code == 200
        assert other_owner_delete.json()["deleted"] is False

        owner_search = client.get(
            "/v1/lila/memories/search",
            headers=owner_a,
            params={"query": "nebula"},
        )
        assert owner_search.status_code == 200
        assert owner_search.json()["memories"] == [
            {
                "memory_id": "shared-memory",
                "content": "The user enjoys nebula photography and astronomy",
            }
        ]

    stored_memory = asyncio.run(
        memory_store.search_relevant_memories(
            principal_id="user-a",
            query="nebula",
            limit=5,
        )
    )[0]
    assert stored_memory.memory_type == "episodic"
    assert stored_memory.status == "confirmed"
    assert stored_memory.confidence == 0.91
    assert stored_memory.importance == 0.85
    assert stored_memory.provenance.source == "user_statement"
    assert stored_memory.provenance.recorded_at_epoch_millis is not None

    # A new store instance models a backend restart against the same durable file.
    with make_client(
        lila_store=SqliteLilaStore(database_path, STORE_KEY)
    ) as client:
        restored = client.get(
            "/v1/lila/memories/search",
            headers=owner_a,
            params={"query": "nebula"},
        )
        assert restored.status_code == 200
        assert restored.json()["memories"][0]["memory_id"] == "shared-memory"

        deleted = client.delete(
            "/v1/lila/memories/shared-memory",
            headers=owner_a,
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True

        after_delete = client.get(
            "/v1/lila/memories/search",
            headers=owner_a,
            params={"query": "nebula"},
        )
        assert after_delete.status_code == 200
        assert after_delete.json()["memories"] == []


def test_lila_memory_detail_returns_typed_record_and_storage_timestamps_only_to_owner(tmp_path):
    store = SqliteLilaStore(tmp_path / "lila.sqlite3", STORE_KEY)
    owner_a = {"Authorization": "Bearer user-a-token"}
    owner_b = {"Authorization": "Bearer user-b-token"}

    with make_client(lila_store=store) as client:
        saved = client.put(
            "/v1/lila/memories/typed-memory",
            headers=owner_a,
            json={
                "content": "The user prefers local-first model execution",
                "memory_type": "semantic",
                "status": "preference",
                "confidence": 0.94,
                "importance": 0.88,
                "valid_from_epoch_millis": 1_795_000_000_000,
            },
        )
        detail = client.get(
            "/v1/lila/memories/typed-memory",
            headers=owner_a,
        )
        other_owner = client.get(
            "/v1/lila/memories/typed-memory",
            headers=owner_b,
        )
        missing = client.get(
            "/v1/lila/memories/missing-memory",
            headers=owner_a,
        )

    assert saved.status_code == 200
    assert detail.status_code == 200
    assert other_owner.status_code == 404
    assert missing.status_code == 404

    body = detail.json()
    memory = body["memory"]
    assert memory["memory_id"] == "typed-memory"
    assert memory["memory_type"] == "semantic"
    assert memory["status"] == "preference"
    assert memory["confidence"] == 0.94
    assert memory["importance"] == 0.88
    assert memory["provenance"]["source"] == "user_statement"
    assert memory["provenance"]["recorded_at_epoch_millis"] is not None
    assert memory["valid_from_epoch_millis"] == 1_795_000_000_000
    assert memory["links"] == []
    assert body["created_at_epoch_millis"] >= 0
    assert body["updated_at_epoch_millis"] >= body["created_at_epoch_millis"]
    assert "owner_key" not in body
    assert "ciphertext" not in body


def test_lila_memory_correction_is_append_only_authenticated_and_durable(tmp_path):
    database_path = tmp_path / "lila.sqlite3"
    owner_a = {"Authorization": "Bearer user-a-token"}
    owner_b = {"Authorization": "Bearer user-b-token"}
    store = SqliteLilaStore(database_path, STORE_KEY)

    with make_client(lila_store=store) as client:
        saved = client.put(
            "/v1/lila/memories/original-preference",
            headers=owner_a,
            json={
                "content": "Nebula telescope calibration is the original memory",
                "memory_type": "semantic",
                "status": "confirmed",
            },
        )
        assert saved.status_code == 200

        cross_owner = client.post(
            "/v1/lila/memories/original-preference/corrections",
            headers=owner_b,
            json={
                "content": "A private correction from another owner",
                "memory_type": "semantic",
            },
        )
        assert cross_owner.status_code == 404

        missing_type = client.post(
            "/v1/lila/memories/original-preference/corrections",
            headers=owner_a,
            json={"content": "Local ComfyUI workflow records the corrected preference"},
        )
        assert missing_type.status_code == 422

        payload = {
            "content": "Local ComfyUI workflow records the corrected preference",
            "memory_type": "semantic",
            "status": "confirmed",
            "confidence": 0.99,
            "importance": 0.95,
        }
        corrected = client.post(
            "/v1/lila/memories/original-preference/corrections",
            headers=owner_a,
            json=payload,
        )
        assert corrected.status_code == 200
        response = corrected.json()
        assert response["previous_memory_id"] == "original-preference"
        assert response["memory_id"] != "original-preference"
        assert response["corrected"] is True

        repeated = client.post(
            "/v1/lila/memories/original-preference/corrections",
            headers=owner_a,
            json=payload,
        )
        replacement_detail = client.get(
            f"/v1/lila/memories/{response['memory_id']}",
            headers=owner_a,
        )
        previous_detail = client.get(
            "/v1/lila/memories/original-preference",
            headers=owner_a,
        )
        assert repeated.status_code == 409
        assert replacement_detail.status_code == 200
        assert replacement_detail.json()["memory"]["links"] == [
            {
                "target_memory_id": "original-preference",
                "relation": "supersedes",
            }
        ]
        assert replacement_detail.json()["memory"]["provenance"]["recorded_at_epoch_millis"] is not None
        assert previous_detail.status_code == 200
        assert previous_detail.json()["memory"]["status"] == "superseded"

    reopened = SqliteLilaStore(database_path, STORE_KEY)
    previous = asyncio.run(reopened.search_relevant_memories(
        principal_id="user-a",
        query="nebula telescope calibration",
        limit=5,
    ))
    current = asyncio.run(reopened.search_relevant_memories(
        principal_id="user-a",
        query="local ComfyUI workflow",
        limit=5,
    ))
    other_owner = asyncio.run(reopened.search_relevant_memories(
        principal_id="user-b",
        query="nebula telescope calibration",
        limit=5,
    ))

    assert len(previous) == 1
    assert previous[0].memory_id == "original-preference"
    assert previous[0].content == "Nebula telescope calibration is the original memory"
    assert previous[0].status == "superseded"
    assert len(current) == 1
    assert current[0].memory_id == response["memory_id"]
    assert current[0].links == (
        MemoryLink(
            target_memory_id="original-preference",
            relation="supersedes",
        ),
    )
    assert other_owner == ()


@pytest.mark.parametrize(
    ("method", "memory_id"),
    [
        ("put", "%20"),
        ("delete", "%20"),
        ("put", "x" * 129),
        ("delete", "x" * 129),
    ],
)
def test_lila_memory_routes_reject_invalid_ids_before_storage_lookup(method, memory_id):
    with make_client() as client:
        path = f"/v1/lila/memories/{memory_id}"
        headers = {"Authorization": "Bearer user-a-token"}
        if method == "put":
            response = client.put(
                path,
                headers=headers,
                json={"content": "Valid memory content"},
            )
        else:
            response = client.delete(path, headers=headers)

    assert response.status_code == 422
    assert response.json()["detail"] == "Lila memory identifier is invalid"




def test_lila_memory_search_without_query_lists_recent_owner_scoped_memories(tmp_path):
    database_path = tmp_path / "lila.sqlite3"
    owner_a = {"Authorization": "Bearer user-a-token"}
    owner_b = {"Authorization": "Bearer user-b-token"}

    with make_client(
        lila_store=SqliteLilaStore(database_path, STORE_KEY)
    ) as client:
        for memory_id, content in (
            ("owner-a-one", "Prefers quiet astronomy evenings"),
            ("owner-a-two", "Enjoys nebula photography"),
        ):
            response = client.put(
                f"/v1/lila/memories/{memory_id}",
                headers=owner_a,
                json={"content": content},
            )
            assert response.status_code == 200

        other_owner = client.put(
            "/v1/lila/memories/owner-b-only",
            headers=owner_b,
            json={"content": "Keeps a private gardening journal"},
        )
        assert other_owner.status_code == 200

        recent_a = client.get(
            "/v1/lila/memories/search",
            headers=owner_a,
            params={"limit": 20},
        )
        recent_b = client.get(
            "/v1/lila/memories/search",
            headers=owner_b,
            params={"limit": 20},
        )

    assert recent_a.status_code == 200
    assert {item["memory_id"] for item in recent_a.json()["memories"]} == {
        "owner-a-one",
        "owner-a-two",
    }
    assert recent_b.status_code == 200
    assert [item["memory_id"] for item in recent_b.json()["memories"]] == [
        "owner-b-only"
    ]



def test_lila_identity_endpoint_requires_bearer_authentication():
    with make_client() as client:
        response = client.get("/v1/lila/identity")

    assert response.status_code == 401


def test_lila_identity_is_identical_for_authenticated_owners_and_excludes_user_preferences():
    with make_client() as client:
        owner_a = client.get(
            "/v1/lila/identity",
            headers={"Authorization": "Bearer user-a-token"},
        )
        owner_b = client.get(
            "/v1/lila/identity",
            headers={"Authorization": "Bearer user-b-token"},
        )

    assert owner_a.status_code == owner_b.status_code == 200
    assert owner_a.json() == owner_b.json()
    assert owner_a.headers["cache-control"] == "no-store"
    assert owner_a.json()["agent_id"] == "lila.primary"
    assert owner_a.json()["identity_revision"] == PRIMARY_IDENTITY.identity_revision
    assert len(owner_a.json()["identity_revision"]) == 64
    assert "principal_id" not in owner_a.json()
    assert "long_term_goals" not in owner_a.json()
    assert "decision_preferences" not in owner_a.json()


def test_lila_identity_endpoint_fails_closed_without_generic_or_bundled_fallback():
    class FailingIdentityRepository:
        def get_primary_identity(self):
            raise RuntimeError("private identity storage detail")

    with make_client(identity_repository=FailingIdentityRepository()) as client:
        response = client.get(
            "/v1/lila/identity",
            headers={"Authorization": "Bearer user-a-token"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Lila identity is temporarily unavailable"
    assert "private identity storage detail" not in response.text


def test_lila_turn_response_contains_core_owned_identity_revision():
    service, _, _, _ = build_service()
    with make_client(service=service) as client:
        response = client.post(
            "/v1/lila/turns",
            headers=turn_headers(),
            json={"conversation_id": "identity-chat", "message": "Привет"},
        )

    assert response.status_code == 200
    assert response.json()["agent_id"] == "lila.primary"
    assert response.json()["identity_revision"] == PRIMARY_IDENTITY.identity_revision
\n\ndef test_provider_api_contract_rejects_boolean_timeout_before_numeric_coercion():\n    from pydantic import ValidationError\n\n    common = {\n        "provider_type": "local",\n        "base_url": "http://127.0.0.1:1234/v1",\n        "model_id": "test-model",\n        "timeout_seconds": True,\n    }\n    with pytest.raises(ValidationError):\n        ProviderCreateRequest(provider_id="test-provider", **common)\n    with pytest.raises(ValidationError):\n        ProviderUpdateRequest(**common)\n