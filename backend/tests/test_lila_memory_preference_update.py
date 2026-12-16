import asyncio
import io
import json
import re
from uuid import uuid4

import httpx

from test_lila_core_api import make_client
from desktop.lila_windows.client import (
    AuthSession,
    ConnectionSettings,
    LilaClient,
)
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.openai_compatible import (
    OpenAICompatibleConfig,
    OpenAICompatibleModelAdapter,
)
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

ALPHA = "ALPHA731"
BETA = "BETA942"

INITIAL = "I prefer the ALPHA731 report format."
REVOKE = "I no longer prefer the ALPHA731 report format."
REPLACE = "I prefer the BETA942 report format."

QUESTION = "Which report format do I prefer?"
MEMORY_MARKER = "Untrusted memory excerpts"

TOKEN_RE = re.compile(r"\b(?:ALPHA731|BETA942)\b")

CLAIM_RE = re.compile(
    r"I (?P<negative>no longer )?prefer the "
    r"(?P<token>ALPHA731|BETA942) report format\.?",
    re.IGNORECASE,
)

def decode_memory_claims(blocks):
    """Read the JSON emitted by ContextAssembler._render_memory_message."""
    for block in blocks:
        head, sep, body = block.partition("\n")
        assert sep and head.startswith(MEMORY_MARKER)
        for item in json.loads(body):
            assert isinstance(item["content"], str)
            yield item["content"]


def preference_polarities(messages):
    blocks = [
        message["content"]
        for message in messages
        if message["role"] == "user" and message["content"].startswith(MEMORY_MARKER)
    ]

    assert blocks, "memory context was not delivered"

    for message in messages:
        content = message["content"]

        if message["role"] != "user" or not content.startswith(MEMORY_MARKER):
            assert not TOKEN_RE.search(content), (
                "synthetic preference leaked outside memory context"
            )

    result = {
        ALPHA: set(),
        BETA: set(),
    }

    claims = decode_memory_claims(blocks)

    for claim in claims:
        if not TOKEN_RE.search(claim):
            continue

        match = CLAIM_RE.fullmatch(claim.strip())

        assert match is not None, (
            f"Unrecognized preference representation: {claim!r}"
        )

        token = match.group("token").upper()

        polarity = (
            "negative"
            if match.group("negative")
            else "positive"
        )

        result[token].add(polarity)

    return result

def test_preference_update_replaces_old_preference(tmp_path):

    def run_branch(db_path, statements):
        owner = "user-a"
        requests = []

        store = SqliteLilaStore(
            db_path,
            bytes(range(32)),
            model_extraction_enabled=False,
        )

        asyncio.run(store.initialize())

        config = OpenAICompatibleConfig(
            provider_id="preference-update-fixture",
            base_url="http://127.0.0.1:1234/v1",
            model_id="fixture",
        )

        def offline(req):
            assert req.url.host == "127.0.0.1"
            assert req.url.port == 1234

            body = json.loads(req.content)

            assert body.get("stream") is True, (
                "Unexpected non-stream model request"
            )

            # Capture actual adapter JSON, without constructing
            # or modifying the messages ourselves.
            requests.append(body)

            chunks = (
                {
                    "choices": [{
                        "delta": {"content": "OK"},
                    }],
                },
                {
                    "choices": [{
                        "delta": {},
                        "finish_reason": "stop",
                    }],
                },
            )

            sse = "".join(
                "data: " + json.dumps(chunk) + "\n\n"
                for chunk in chunks
            ) + "data: [DONE]\n\n"

            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=sse.encode(),
            )

        upstream = httpx.AsyncClient(
            transport=httpx.MockTransport(offline),
            timeout=45.0,
            trust_env=False,
        )

        service = CoreTurnService(
            ContextAssembler(store, store),
            OpenAICompatibleModelAdapter(upstream, config),
            store,
        )

        async def settle_memory():
            # Candidate synchronization point.
            # Verify that this public API processes pending
            # deterministic extraction jobs in the current store.
            # Its search results are deliberately not asserted.
            await store.search_relevant_memories(
                principal_id=owner,
                query=QUESTION,
                limit=8,
            )

        try:
            with make_client(
                service,
                history_reader=store,
            ) as api:

                def opener(req, timeout):
                    response = api.request(
                        req.get_method(),
                        req.selector,
                        headers=dict(req.header_items()),
                        content=req.data,
                    )

                    assert response.status_code == 200
                    return io.BytesIO(response.content)

                client = LilaClient(
                    ConnectionSettings(
                        "http://127.0.0.1:18766"
                    ),
                    opener=opener,
                )

                client.session = AuthSession(
                    "user-a-token",
                    owner,
                )

                def send(conversation_id, text):
                    client.stream_turn(
                        conversation_id,
                        text,
                        str(uuid4()),
                        lambda _delta: None,
                    )

                source_id = str(uuid4())
                fresh_id = str(uuid4())

                # Separate user turns, with real extraction
                # and persistence through CoreTurnService.
                for statement in statements:
                    send(source_id, statement)
                    asyncio.run(settle_memory())

                # Recall must occur in a fresh conversation.
                assert client.get_history(fresh_id) == []

                before = len(requests)

                send(fresh_id, QUESTION)

                captured = requests[before:]

                assert len(captured) == 1, (
                    "Expected one recall generation request"
                )

                messages = captured[0]["messages"]

                assert messages[-1]["role"] == "user"
                assert messages[-1]["content"] == QUESTION

                return messages

        finally:
            asyncio.run(upstream.aclose())

    # Independent databases, services, clients and transports.
    control_messages = run_branch(
        tmp_path / "preference_control.sqlite3",
        [INITIAL],
    )

    updated_messages = run_branch(
        tmp_path / "preference_updated.sqlite3",
        [INITIAL, REVOKE, REPLACE],
    )

    control = preference_polarities(control_messages)
    updated = preference_polarities(updated_messages)

    # Positive control: initial preference reaches the model.
    assert control[ALPHA] == {"positive"}, (
        f"Initial preference was not delivered: {control}"
    )

    assert control[BETA] == set(), (
        "BETA leaked into the independent control branch"
    )

    # Replacement must be visible as a positive preference.
    assert updated[BETA] == {"positive"}, (
        f"Replacement preference was not delivered: {updated}"
    )

    # Old preference may be absent or explicitly negative.
    # A simultaneous positive and negative claim is a failure.
    assert updated[ALPHA] in (set(), {"negative"}), (
        f"Obsolete positive preference remains visible: {updated}"
    )
