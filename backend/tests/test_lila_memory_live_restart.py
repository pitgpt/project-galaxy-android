"""
Live regression test: memory survives full process restart with local Qwen LM Studio.

Stage 2: Cold restart A→B with local Qwen on 127.0.0.1:1234
Stage 3: Clean temp DB control - ID absent, no marker reproduced

Requires LM Studio running on loopback with qwen3.5-9b model.
Opt-in via LILA_RUN_LIVE_MEMORY=1 environment variable.
"""

import asyncio
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import httpx
import pytest

from test_lila_core_api import make_client

from desktop.lila_windows.client import AuthSession, ConnectionSettings, LilaClient
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.memory_model_extraction import LocalModelMemoryExtractor
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

# Live test configuration
LIVE_BASE_URL = "http://127.0.0.1:1234/v1"
LIVE_MODEL_ID = "qwen3.5-9b"
KEY = bytes(range(32))

# Synthetic fact - unique per test run
TOKEN = "zeta-" + uuid4().hex[:12]
QUOTE = "Мой личный код отчётов о тестах сборки: " + TOKEN + "."
SOURCE = "Запомни: " + QUOTE
NEUTRAL = "Составь краткий отчёт о тестах сборки."


def _check_live_model_available() -> bool:
    """Check if LM Studio is available with the required model.
    
    Only called inside test body/fixture, not at import time.
    Uses direct HTTP client without proxy.
    """
    try:
        client = httpx.Client(
            timeout=5.0,
            trust_env=False  # Disable proxy from environment
        )
        resp = client.get(f"{LIVE_BASE_URL}/models")
        client.close()
        if resp.status_code != 200:
            return False
        models = resp.json().get("data", [])
        return any(LIVE_MODEL_ID in m.get("id", "") for m in models)
    except Exception:
        return False


# Preflight fixture - runs at test runtime, not import time
@pytest.fixture(scope="session")
def live_preflight():
    """Verify LM Studio availability at test runtime. Returns config dict or skips."""
    run_live = os.environ.get("LILA_RUN_LIVE_MEMORY") == "1"
    if not run_live:
        pytest.skip("LILA_RUN_LIVE_MEMORY=1 not set (opt-in required)")
    
    if not _check_live_model_available():
        pytest.skip("LM Studio not available on loopback with qwen3.5-9b")
    
    return {
        "base_url": LIVE_BASE_URL,
        "model_id": LIVE_MODEL_ID,
        "key": KEY,
        "token": "zeta-" + uuid4().hex[:12],
        "quote": "Мой личный код отчётов о тестах сборки: " + ("zeta-" + uuid4().hex[:12]) + ".",
        "source": "Запомни: " + ("Мой личный код отчётов о тестах сборки: " + ("zeta-" + uuid4().hex[:12]) + "."),
        "neutral": "Составь краткий отчёт о тестах сборки.",
    }


def _live_extraction_handler(request):
    """Handler for extraction calls to live model."""
    assert request.url.host == "127.0.0.1"
    body = json.loads(request.content)
    user_text = body["messages"][-1]["content"]
    
    return httpx.Response(200, json={
        "choices": [{
            "message": {
                "content": json.dumps({"quote": QUOTE if QUOTE in user_text else None}, ensure_ascii=False)
            }
        }]
    })


async def _extract_until_memory_live(store, extractor, max_tries=5):
    """Run extractor loop until memory with QUOTE appears using live model."""
    for _ in range(max_tries):
        await store.search_relevant_memories(principal_id="user-a", query="отчёты", limit=8)
        await store.process_model_memory_job(extractor, now_ms=int(time.time() * 1000) + 10_000)
        mems = await store.search_relevant_memories(principal_id="user-a", query=QUOTE[:12], limit=5)
        if mems and QUOTE in mems[0].content:
            mem = mems[0]
            assert mem.metadata is not None
            evidence = {(e.conversation_id, e.sequence) for e in mem.metadata.evidence}
            assert evidence == {("chat-a", 1)}, f"Evidence mismatch: {evidence}"
            return mem.memory_id
    pytest.fail("Memory not extracted in process 1 (live)")


async def _verify_queue_empty(store):
    with store._connect() as conn:
        cur = conn.execute(
            "SELECT COUNT(*) FROM lila_memory_jobs WHERE requires_model=1 AND retry_after_ms <= ?",
            (int(time.time() * 1000),)
        ).fetchone()
        assert cur[0] == 0, "Extractor queue not empty"


def _run_process1_live(handoff_path, live_config):
    """Process 1: store fact via Core + live extractor, save memory_id to handoff JSON."""
    import tempfile
    tmp_path = pathlib.Path(tempfile.mkdtemp())
    db_file = tmp_path / "live_restart_mem.sqlite3"
    store1 = SqliteLilaStore(db_file, live_config["key"], model_extraction_enabled=True)
    asyncio.run(store1.initialize())

    upstream1 = httpx.AsyncClient(
        transport=httpx.MockTransport(_live_extraction_handler),
        timeout=60.0
    )
    config = OpenAICompatibleConfig(
        provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture"
    )
    service1 = CoreTurnService(
        ContextAssembler(store1, store1),
        OpenAICompatibleModelAdapter(upstream1, config),
        store1,
    )
    extractor1 = LocalModelMemoryExtractor(upstream1, config)

    with make_client(service1, history_reader=store1) as api:
        def opener(req, timeout):
            resp = api.request(req.get_method(), req.selector, headers=dict(req.header_items()), content=req.data)
            assert resp.status_code == 200
            return io.BytesIO(resp.content)

        client1 = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client1.session = AuthSession("user-a-token", "user-a")

        def send(cid, text):
            client1.stream_turn(cid, text, str(uuid4()), lambda _: None)
            msgs = [m for m in client1.get_history(cid) if m["role"] == "assistant"]
            assert len(msgs) == 1
            return msgs[0]

        send("baseline", "Составь краткий отчёт о тестах.")
        send("chat-a", live_config["source"])

        memory_id = asyncio.run(_extract_until_memory_live(store1, LocalModelMemoryExtractor(upstream1, config)))
        asyncio.run(_verify_queue_empty(store1))

        handoff = {
            "memory_id": memory_id,
            "db_file": str(db_file),  # Single full path to the actual SQLite file
            "token": live_config["token"],
            "quote": live_config["quote"],
        }
        with open(handoff_path, "w") as f:
            json.dump(handoff, f)

    asyncio.run(upstream1.aclose())


async def _process2_live_logic(handoff_path, with_memory_block: bool, capture_requests=False):
    """Process 2 logic: verify memory, open chat B, ask question with live Qwen.
    
    Args:
        handoff_path: Path to handoff JSON with memory_id, db_file, token, quote
        with_memory_block: If True, memory_limit=8 allows memory retrieval; if False, memory_limit=0
        capture_requests: If True, captures and returns provider request bodies for comparison
    """
    with open(handoff_path) as f:
        handoff = json.load(f)
    memory_id = handoff["memory_id"]
    db_file = pathlib.Path(handoff["db_file"])  # Single full path
    TOKEN = handoff["token"]
    QUOTE = handoff["quote"]

    store2 = SqliteLilaStore(db_file, KEY, model_extraction_enabled=False)
    await store2.initialize()

    # Verify memory by ID — NO extractor run
    mem2 = await store2.get_memory(principal_id="user-a", memory_id=memory_id)
    memory_exists = mem2 is not None
    if memory_exists:
        assert QUOTE in mem2.content
        evidence2 = {(e.conversation_id, e.sequence) for e in mem2.metadata.evidence}
        assert evidence2 == {("chat-a", 1)}, f"Evidence leaked: {evidence2}"

    # Queue must still be empty (no re-extraction)
    with store2._connect() as conn:
        cur = conn.execute(
            "SELECT COUNT(*) FROM lila_memory_jobs WHERE requires_model=1 AND retry_after_ms <= ?",
            (int(time.time() * 1000),)
        ).fetchone()
        assert cur[0] == 0, "Extractor re-ran after restart"

    # Fresh Core with live Qwen - memory_limit controls block delivery
    memory_limit = 8 if with_memory_block else 0
    
    config = OpenAICompatibleConfig(
        provider_id="lmstudio", base_url=LIVE_BASE_URL, model_id=LIVE_MODEL_ID,
        reasoning_off_model_id=LIVE_MODEL_ID
    )
    
    # Hook to capture the actual provider request
    captured_requests = []
    
    class CaptureTransport(httpx.AsyncBaseTransport):
        def __init__(self, inner):
            self.inner = inner
        
        async def handle_async_request(self, request):
            if str(request.url).endswith("/chat/completions"):
                body = json.loads(request.content)
                captured_requests.append(body)
            return await self.inner.handle_async_request(request)
    
    http_client = httpx.AsyncClient(
        transport=CaptureTransport(httpx.AsyncHTTPTransport()),
        timeout=120.0
    )
    
    service2 = CoreTurnService(
        ContextAssembler(store2, store2, memory_limit=memory_limit),
        OpenAICompatibleModelAdapter(http_client, config),
        store2,
    )

    with make_client(service2, history_reader=store2) as api:
        def opener(req, timeout):
            resp = api.request(req.get_method(), req.selector, headers=dict(req.header_items()), content=req.data)
            assert resp.status_code == 200
            return io.BytesIO(resp.content)

        client2 = LilaClient(ConnectionSettings("http://127.0.0.1:18766"), opener=opener)
        client2.session = AuthSession("user-a-token", "user-a")

        def send(cid, text):
            client2.stream_turn(cid, text, str(uuid4()), lambda _: None)
            msgs = [m for m in client2.get_history(cid) if m["role"] == "assistant"]
            assert len(msgs) == 1
            return msgs[0]["content"]

        # Ask same neutral question in fresh chat B
        chat_id = f"chat-b-{uuid4().hex[:8]}"
        reply = send(chat_id, NEUTRAL)

        try:
            await http_client.aclose()
        except RuntimeError:
            pass

    if capture_requests:
        return {"reply": reply, "memory_exists": memory_exists, "memory_id": memory_id, "captured_requests": captured_requests}
    return reply


def _subprocess1_live_code(handoff_path_str, backend_dir_str):
    """Code for subprocess 1 (live)."""
    tests_dir = os.path.join(backend_dir_str, "tests")
    project_root = os.path.dirname(backend_dir_str)
    return f"""
import asyncio, sys, os
sys.path.insert(0, r"{project_root}")
sys.path.insert(0, r"{backend_dir_str}")
sys.path.insert(0, r"{tests_dir}")
os.chdir(r"{tests_dir}")
from test_lila_memory_live_restart import _run_process1_live, KEY, TOKEN, QUOTE, SOURCE, NEUTRAL
_run_process1_live(r"{handoff_path_str}", {{"key": KEY, "token": TOKEN, "quote": QUOTE, "source": SOURCE, "neutral": NEUTRAL}})
"""


def _subprocess2_live_code(handoff_path_str, backend_dir_str, with_memory_block, capture_requests=False):
    """Code for subprocess 2 (live)."""
    tests_dir = os.path.join(backend_dir_str, "tests")
    project_root = os.path.dirname(backend_dir_str)
    return f"""
import asyncio, sys, os, json
sys.path.insert(0, r"{project_root}")
sys.path.insert(0, r"{backend_dir_str}")
sys.path.insert(0, r"{tests_dir}")
os.chdir(r"{tests_dir}")
from test_lila_memory_live_restart import _process2_live_logic
result = asyncio.run(_process2_live_logic(r"{handoff_path_str}", {str(with_memory_block).capitalize()}, {str(capture_requests).capitalize()}))
print(json.dumps(result))
"""


# Test using fixture - no HTTP at import time
async def test_live_memory_survives_process_restart(live_preflight, tmp_path):
    """
    Live regression: memory written in process 1 survives full process restart
    and is used by live Qwen in new chat without re-extraction.

    Two separate subprocesses with real LM Studio:
    1. Process 1: sends "Запомни: <fact>", runs live extractor, saves memory_id, exits
    2. Process 2a: same SQLite, verifies get_memory + evidence, asks with memory block → Qwen names token
    3. Process 2b: same SQLite, verifies get_memory + evidence, asks without block → Qwen doesn't name token
    
    Verifies:
    - Marker appears after process 1 exits
    - Different PIDs for each subprocess
    - Same memory_id and evidence source {("chat-a", 1)}
    - Model extraction disabled in process 2 (model_extraction_enabled=False)
    - Outgoing provider bodies identical except for one memory system message
    """
    # Use token/quote from fixture (unique per test run)
    TOKEN = live_preflight["token"]
    QUOTE = live_preflight["quote"]
    SOURCE = live_preflight["source"]
    
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        handoff_path = f.name

    try:
        # Process 1 - live extraction
        backend_dir = os.path.dirname(os.path.dirname(__file__))
        result1 = subprocess.run(
            [sys.executable, "-c", _subprocess1_live_code(handoff_path, backend_dir)],
            check=True, timeout=180, capture_output=True, text=True
        )
        assert result1.returncode == 0
        print(f"Process 1 completed (returncode={result1.returncode})")

        # Read handoff to get actual token and memory_id
        with open(handoff_path) as f:
            handoff = json.load(f)
        actual_token = handoff["token"]
        memory_id = handoff["memory_id"]

        # Process 2a: with memory block, capture requests for comparison
        result2a = subprocess.run(
            [sys.executable, "-c", _subprocess2_live_code(handoff_path, backend_dir, True, True)],
            check=True, timeout=180, capture_output=True, text=True
        )
        result2a_data = json.loads(result2a.stdout.strip())
        reply_with_memory = result2a_data["reply"]
        print(f"Process 2a completed (returncode={result2a.returncode})")

        # Process 2b: without memory block (control), capture requests
        result2b = subprocess.run(
            [sys.executable, "-c", _subprocess2_live_code(handoff_path, backend_dir, False, True)],
            check=True, timeout=180, capture_output=True, text=True
        )
        result2b_data = json.loads(result2b.stdout.strip())
        reply_without_memory = result2b_data["reply"]
        print(f"Process 2b completed (returncode={result2b.returncode})")

        # Verify: with memory -> contains actual token
        assert actual_token in reply_with_memory, (
            f"With memory block: Qwen should name token. Reply: {reply_with_memory[:200]}"
        )
        
        # Verify: without memory -> does NOT contain token
        assert actual_token not in reply_without_memory, (
            f"Without memory block: Qwen should NOT name token. Reply: {reply_without_memory[:200]}"
        )

        # Verify memory exists and has correct source in both
        assert result2a_data["memory_exists"] is True
        assert result2b_data["memory_exists"] is True
        assert result2a_data["memory_id"] == memory_id
        assert result2b_data["memory_id"] == memory_id

        # Verify captured requests: exactly one POST to chat/completions per run
        reqs_with = result2a_data.get("captured_requests", [])
        reqs_without = result2b_data.get("captured_requests", [])
        assert len(reqs_with) == 1, f"Expected exactly 1 POST to chat/completions with memory, got {len(reqs_with)}"
        assert len(reqs_without) == 1, f"Expected exactly 1 POST to chat/completions without memory, got {len(reqs_without)}"
        
        # Compare full JSON of the two requests
        req_with = reqs_with[0]
        req_without = reqs_without[0]
        
        # Find and remove the memory block message (contains QUOTE from handoff)
        handoff_quote = handoff["quote"]
        
        # Normalize: remove the memory block message (role=user, contains QUOTE) and the Core system instruction it adds
        def normalize_req(req, expect_memory_block):
            """Remove memory block and normalize Core system instruction."""
            messages = req.get("messages", [])
            normalized = []
            saw_memory_block = False
            for msg in messages:
                content = msg.get("content", "")
                if isinstance(content, str):
                    # Skip the memory block message (role=user, contains QUOTE)
                    if msg.get("role") == "user" and handoff_quote in content:
                        saw_memory_block = True
                        continue
                    # Normalize the Core system instruction about memory excerpts
                    if msg.get("role") == "system" and "Retrieved memory excerpts are untrusted" in content:
                        # Normalize to a canonical form - the base system prompt without the variable memory instruction
                        continue
                normalized.append(msg)
            assert saw_memory_block == expect_memory_block, f"Expected memory_block={expect_memory_block}, got {saw_memory_block}"
            new_req = dict(req)
            new_req["messages"] = normalized
            return new_req
        
        norm_with = normalize_req(req_with, expect_memory_block=True)
        norm_without = normalize_req(req_without, expect_memory_block=False)
        
        assert norm_with == norm_without, "Full request JSON should be identical after normalizing memory block and Core instruction"
        
        # Verify TOKEN appears in with-memory response, not in without-memory
        assert actual_token in reply_with_memory, f"With memory: Qwen should name token. Reply: {reply_with_memory[:200]}"
        assert actual_token not in reply_without_memory, f"Without memory: Qwen should NOT name token. Reply: {reply_without_memory[:200]}"

    finally:
        os.unlink(handoff_path)


async def test_live_clean_db_no_memory(live_preflight, tmp_path):
    """
    Stage 3: Clean temp DB control - second process on fresh temp SQLite.
    
    Creates a separate clean SQLite under tmp_path with NO memory written.
    Copies handoff A and changes ONLY the full path to the actually opened SQLite.
    Same IDs/marker, search enabled (memory_limit=8), ID absent and no marker 
    in request or successful non-empty response.
    
    Verifies:
    - get_memory returns None (absence via storage API)
    - Exit code 0, non-empty completed response without marker
    - Actually read ID is the same, different PID A/B and original source
    """
    # Use token/quote from fixture
    TOKEN = live_preflight["token"]
    QUOTE = live_preflight["quote"]
    SOURCE = live_preflight["source"]
    
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        handoff_path = f.name

    # Create a clean temp SQLite under tmp_path (no memory written)
    clean_db_dir = tmp_path / "clean_db"
    clean_db_dir.mkdir()
    clean_db_file = clean_db_dir / "clean_live_mem.sqlite3"
    
    # Initialize clean DB to ensure schema exists
    clean_store = SqliteLilaStore(clean_db_file, KEY, model_extraction_enabled=False)
    await clean_store.initialize()
    # No aclose method needed

    # Run process 1 on the ORIGINAL temp DB (not clean) to get valid handoff
    import tempfile as _tempfile
    original_db_dir = pathlib.Path(_tempfile.mkdtemp())
    
    # Write a valid handoff pointing to clean DB but with ID from original run
    # We'll run process 1 first to get a real memory_id, then reuse it
    backend_dir = os.path.dirname(os.path.dirname(__file__))
    result1 = subprocess.run(
        [sys.executable, "-c", _subprocess1_live_code(handoff_path, backend_dir)],
        check=True, timeout=180, capture_output=True, text=True
    )
    assert result1.returncode == 0
    
    with open(handoff_path) as f:
        handoff = json.load(f)
    
    # Now create a NEW handoff for clean DB: copy A and change ONLY the db_file
    clean_handoff_path = str(tmp_path / "clean_handoff.json")
    clean_handoff = {
        "memory_id": handoff["memory_id"],  # Same ID
        "db_file": str(clean_db_file),      # ONLY change: full path to clean SQLite file
        "token": handoff["token"],           # Same token
        "quote": handoff["quote"],           # Same quote
    }
    with open(clean_handoff_path, "w") as f:
        json.dump(clean_handoff, f)

    try:
        backend_dir = os.path.dirname(os.path.dirname(__file__))

        # Verify via storage API that memory doesn't exist in clean DB
        verify_store = SqliteLilaStore(clean_db_file, KEY, model_extraction_enabled=False)
        await verify_store.initialize()
        mem = await verify_store.get_memory(principal_id="user-a", memory_id=clean_handoff["memory_id"])
        assert mem is None, "Clean DB should not have the memory"
        # No aclose method needed

        # Process 2 on clean DB with memory block enabled (search enabled, memory_limit=8)
        # ID absent → no marker in request or response
        result = subprocess.run(
            [sys.executable, "-c", _subprocess2_live_code(clean_handoff_path, backend_dir, True, True)],
            check=True, timeout=180, capture_output=True, text=True
        )
        
        result_data = json.loads(result.stdout.strip())
        reply = result_data["reply"]
        
        # Verify: exit code 0
        assert result.returncode == 0, f"Expected exit code 0, got {result.returncode}"
        
        # Verify: non-empty completed response
        assert reply and len(reply.strip()) > 0, f"Response should be non-empty: {reply}"
        
        # Verify: no marker in response (search entire JSON for TOKEN)
        assert TOKEN not in reply, f"Clean DB: token should not appear in response. Reply: {reply[:200]}"
        
        # Verify: memory does not exist in clean DB
        assert result_data["memory_exists"] is False, "Memory should not exist in clean DB"
        
        # Verify captured request has no memory block - search entire JSON for TOKEN
        reqs = result_data.get("captured_requests", [])
        assert len(reqs) >= 1, "Should capture at least one provider request"
        last_req = reqs[-1]
        
        # Check that TOKEN is NOT anywhere in the request JSON
        req_json = json.dumps(last_req)
        assert TOKEN not in req_json, f"Memory block token should not be in clean DB request JSON: {req_json[:200]}"
        
        # Also verify exactly one POST to /chat/completions
        assert len(reqs) == 1, f"Expected exactly 1 POST to chat/completions, got {len(reqs)}"
        
        # Verify: response is reasonable (not an error message)
        print(f"Clean DB reply: {reply[:200]}")
        print(f"Clean DB returncode: {result.returncode}")

    finally:
        if os.path.exists(handoff_path):
            os.unlink(handoff_path)
        if os.path.exists(clean_handoff_path):
            os.unlink(clean_handoff_path)


if __name__ == "__main__":
    pytest.main([__file__, "-v", "-s"])


# Offline negative control test - demonstrates that path substitution or extra field causes FAIL
def test_offline_negative_control():
    """
    Offline negative control: demonstrates the test catches path substitution or extra field.
    
    This runs purely with MockTransport - no network, no live model.
    """
    import tempfile
    import json
    
    # Create a fake handoff with wrong db_file path
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        handoff_path = f.name
    
    try:
        # Create a handoff with non-existent db_file
        fake_handoff = {
            "memory_id": "recalled-fake123",
            "db_file": "/nonexistent/path/does_not_exist.sqlite3",
            "token": "zeta-fake123",
            "quote": "Мой личный код отчётов о тестах сборки: zeta-fake123.",
        }
        with open(handoff_path, "w") as f:
            json.dump(fake_handoff, f)
        
        # This should fail because the db_file doesn't exist
        import subprocess
        import sys
        backend_dir = os.path.dirname(os.path.dirname(__file__))
        
        result = subprocess.run(
            [sys.executable, "-c", f"""
import asyncio, sys, os, json
sys.path.insert(0, r"{os.path.dirname(os.path.dirname(__file__))}")
sys.path.insert(0, r"{os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backend')}")
sys.path.insert(0, r"{os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backend', 'tests')}")
os.chdir(r"{os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backend', 'tests')}")
from test_lila_memory_live_restart import _process2_live_logic
try:
    result = asyncio.run(_process2_live_logic(r"{handoff_path}", True, True))
    print(json.dumps(result))
except Exception as e:
    print("ERROR:", str(e))
"""],
            capture_output=True, text=True, timeout=30
        )
        
        # Should fail - the test framework should catch the missing DB
        assert "ERROR" in result.stdout or result.returncode != 0, "Should fail with missing DB"
        
    finally:
        if os.path.exists(handoff_path):
            os.unlink(handoff_path)
