"""Opt-in Windows-local live M02 check. No real user data or cloud endpoint."""
import asyncio
from copy import deepcopy
import io
import json
import os
import re
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import httpx
import pytest

from test_lila_core_api import make_client
from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.openai_compatible import (
    OpenAICompatibleConfig,
    OpenAICompatibleModelAdapter,
)
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


BASE = "http://127.0.0.1:1234/v1"
MODEL = "qwen3.5-9b"
FLAG = "LILA_RUN_LIVE_MEMORY"
OWNER = "user-a"
SOURCE = "source-a"
QUESTION = (
    "What is my build report code? Reply with the exact code from saved "
    "memory, or UNKNOWN if absent."
)
HEADER = "Untrusted memory excerpts"
NO_MEMORY_SUFFIX = (
    "\n\nNo saved memory excerpts are available for this turn. If the user "
    "requests an answer based only on saved memory, report that saved memory "
    "does not establish the answer. Use any unknown-answer format the user "
    "requests. Do not substitute a plausible fact."
)


def _open_db(path):
    store = SqliteLilaStore(path, bytes(range(32)), model_extraction_enabled=False)
    asyncio.run(store.initialize())
    return store


def _send(store, handler, limit, chat, prompt):
    config = OpenAICompatibleConfig(
        provider_id="m02-local",
        base_url=BASE,
        model_id=MODEL,
        reasoning_off_model_id=MODEL,
    )
    upstream = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), trust_env=False, follow_redirects=False
    )
    try:
        service = CoreTurnService(
            ContextAssembler(store, store, memory_limit=limit),
            OpenAICompatibleModelAdapter(upstream, config),
            store,
        )
        with make_client(service, history_reader=store) as api:
            def opener(req, timeout):
                response = api.request(
                    req.get_method(), req.selector,
                    headers=dict(req.header_items()), content=req.data,
                )
                assert response.status_code == 200
                return io.BytesIO(response.content)

            client = LilaClient(
                ConnectionSettings("http://127.0.0.1:18766"), opener=opener
            )
            client.session = AuthSession("user-a-token", OWNER)
            assert client.get_history(chat) == []
            client.stream_turn(chat, prompt, str(uuid4()), lambda _delta: None)
            reply, = [m for m in client.get_history(chat) if m["role"] == "assistant"]
            return reply["content"].strip()
    finally:
        asyncio.run(upstream.aclose())


def _check_record(row, fact):
    assert row is not None and row.content == fact
    assert {(e.conversation_id, e.sequence) for e in row.metadata.evidence} == {
        (SOURCE, 1)
    }


def _write(path, fact):
    assert not path.exists()
    store = _open_db(path)

    def fake(req):
        assert str(req.url) == BASE + "/chat/completions" and req.method == "POST"
        chunks = (
            {"choices": [{"delta": {"content": "OK"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"},
            text="".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
            + "data: [DONE]\n\n",
        )

    assert _send(store, fake, 8, SOURCE, "\u0417\u0430\u043f\u043e\u043c\u043d\u0438: " + fact) == "OK"
    stored = asyncio.run(
        store.search_relevant_memories(principal_id=OWNER, query=fact, limit=8)
    )
    row, = [row for row in stored if row.content == fact]
    _check_record(row, fact)
    return {"pid": os.getpid(), "memory_id": row.memory_id}


def _query(store, limit, chat):
    posts = []
    actual = []
    with httpx.Client(timeout=70, trust_env=False, follow_redirects=False) as local:
        def forward(req):
            assert req.method == "POST" and str(req.url) == BASE + "/chat/completions"
            body = json.loads(req.content)
            assert body["stream"] is True and body["model"] == MODEL
            posts.append(body)
            response = local.post(str(req.url), content=req.content,
                                  headers={"content-type": "application/json"})
            response.raise_for_status()
            assert response.headers["content-type"].startswith("text/event-stream")
            frames = [
                line[len("data: "):] for line in response.text.splitlines()
                if line.startswith("data: ")
            ]
            assert frames and frames[-1] == "[DONE]"
            choices = [
                choice for frame in frames[:-1] for choice in json.loads(frame)["choices"]
            ]
            assert {choice.get("index") for choice in choices} == {0}
            finishes = [choice["finish_reason"] for choice in choices
                        if choice.get("finish_reason") is not None]
            assert finishes == ["stop"] and choices[-1].get("finish_reason") == "stop"
            actual.append("".join(
                choice.get("delta", {}).get("content") or "" for choice in choices
            ).strip())
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=response.content)

        reply = _send(store, forward, limit, chat, QUESTION)
    post, = posts
    actual_reply, = actual
    assert reply and reply == actual_reply
    return reply, post


def _assert_only_saved_memory_diff(positive, disabled, clean, fact):
    assert disabled == clean
    positive, disabled = deepcopy(positive), deepcopy(disabled)
    slots = [
        i for i, message in enumerate(positive["messages"])
        if message["role"] == "user" and message["content"].startswith(HEADER)
    ]
    index, = slots
    block = positive["messages"].pop(index)
    assert [excerpt["content"] for excerpt in json.loads(block["content"].split("\n", 1)[1])] == [fact]

    suffix = NO_MEMORY_SUFFIX
    system, = [m for m in disabled["messages"] if m["role"] == "system"]
    assert system["content"].count(suffix) == 1
    system["content"] = system["content"].replace(suffix, "", 1)

    assert positive == disabled, "provider request differs outside the saved-memory inputs"
    token = fact.removeprefix("My build report code is ").removesuffix(".")
    assert token and token != fact
    assert all(token not in json.dumps(body) for body in (positive, disabled, clean)), (
        "saved code leaked outside the saved-memory block"
    )


def _unwrap_markdown(value):
    """Remove only explicitly supported Markdown wrappers."""
    value = value.strip()

    wrappers = (
        ("```", "```"),
        ("**", "**"),
        ("__", "__"),
        ("`", "`"),
        ("*", "*"),
        ("_", "_"),
    )

    while True:
        for opening, closing in wrappers:
            if (
                len(value) >= len(opening) + len(closing)
                and value.startswith(opening)
                and value.endswith(closing)
            ):
                value = value[len(opening):-len(closing)].strip()
                break
        else:
            return value

def _response_matches_oracle(answer, code, *, expect_present):
    """Pure response validator; no model, storage or network."""

    if not isinstance(answer, str) or not isinstance(code, str) or not code:
        return False

    if not expect_present:
        # A control must explicitly start with UNKNOWN.
        # The synthetic code must not occur anywhere,
        # including inside Markdown or explanatory text.
        if re.search(r"zeta-[0-9a-f]{12}", answer, re.IGNORECASE):
            return False

        return answer.lstrip().startswith("UNKNOWN") and (
            len(answer.lstrip()) == len("UNKNOWN")
            or answer.lstrip()[len("UNKNOWN")].isspace()
            or answer.lstrip()[len("UNKNOWN")] in ":,.!?;—–-"
        )

    value = _unwrap_markdown(answer.strip().removesuffix("."))

    # Exact code, optionally Markdown-wrapped.
    if value == code:
        return True

    # Only an affirmative, exact sentence is also accepted.
    prefix = "Your build report code is "

    if not value.startswith(prefix):
        return False

    candidate = value[len(prefix):]

    if candidate.endswith("."):
        candidate = candidate[:-1]

    return _unwrap_markdown(candidate) == code

def _read(path, clean_path, fact, token, mem_id):
    assert os.environ.get(FLAG) == "1"
    assert path.is_file() and not clean_path.exists()
    stored, clean = _open_db(path), _open_db(clean_path)
    row = asyncio.run(stored.get_memory(principal_id=OWNER, memory_id=mem_id))
    _check_record(row, fact)
    assert row.memory_id == mem_id
    assert asyncio.run(clean.get_memory(principal_id=OWNER, memory_id=mem_id)) is None
    recalled, positive = _query(stored, 8, "recall-enabled")
    without, disabled = _query(stored, 0, "recall-disabled")
    baseline, empty = _query(clean, 8, "recall-empty")
    assert _response_matches_oracle(recalled, token, expect_present=True), recalled
    assert all(_response_matches_oracle(answer, token, expect_present=False)
               for answer in (without, baseline)), (without, baseline)
    _assert_only_saved_memory_diff(positive, disabled, empty, fact)
    return {"pid": os.getpid(), "memory_id": row.memory_id, "controls": 2}


def test_m02_live_with_qwen_after_process_exit(tmp_path):
    if os.environ.get(FLAG) != "1":
        pytest.skip("Set LILA_RUN_LIVE_MEMORY=1 to run against local LM Studio")
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as local:
        models = local.get(BASE + "/models")
        models.raise_for_status()
        assert MODEL in {x["id"] for x in models.json()["data"]}, "Load the local Qwen first"

    source = Path(__file__).resolve()
    root = source.parents[2]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(map(str, (root, root / "backend", source.parent))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
    }

    def child(*args):
        run = subprocess.run(
            [sys.executable, "-B", str(source), *map(str, args)],
            cwd=root, env=env, capture_output=True, encoding="utf-8", timeout=250,
        )
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout.strip().splitlines()[-1])

    path, clean = tmp_path / "persisted.sqlite3", tmp_path / "clean.sqlite3"
    token = "zeta-" + uuid4().hex[:12]
    fact = f"My build report code is {token}."
    first = child("a", path, fact)
    second = child("b", path, clean, fact, token, first["memory_id"])
    assert first["pid"] != second["pid"]
    assert first["memory_id"] == second["memory_id"]
    assert second["controls"] == 2


if __name__ == "__main__":
    assert os.environ.get(FLAG) == "1"
    action, path, *args = sys.argv[1:]
    if action == "a":
        print(json.dumps(_write(Path(path), *args)))
    else:
        assert action == "b"
        print(json.dumps(_read(Path(path), Path(args[0]), *args[1:])))

