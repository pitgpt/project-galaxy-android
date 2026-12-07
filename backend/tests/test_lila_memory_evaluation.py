"""Reproducible lexical recall and provenance evaluation with synthetic data."""

import json
import math
import statistics
import time

import pytest

from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest
from galaxy_backend.lila_core.memory import MemorySnippet
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


CASES = (
    ("lighthouse lantern", "cobalt glass"),
    ("orchard irrigation", "copper valve"),
    ("harbor radio", "amber dial"),
    ("expedition compass", "silver needle"),
    ("observatory shutters", "linen cord"),
    ("mountain cabin", "cedar latch"),
    ("weaving shuttle", "maple handle"),
    ("railway signal", "indigo lens"),
    ("river crossing", "granite marker"),
    ("glasshouse thermometer", "brass sleeve"),
    ("archive catalogue", "violet card"),
    ("garden sundial", "basalt pedestal"),
)
CORPUS_SIZE = 1000
MEMORY_BUDGET = 8192
OWNER = "evaluation-owner"


@pytest.mark.asyncio
async def test_long_term_memory_against_conversation_history(tmp_path):
    path = tmp_path / "synthetic-memory.sqlite3"
    key = bytes(range(32))
    store = SqliteLilaStore(path, key)
    for index, (topic, answer) in enumerate(CASES):
        source_chat = f"source-{index}"
        old_message = f"The {topic} uses {answer}."
        await store.append_turn(
            principal_id=OWNER, conversation_id=source_chat,
            user_message=f"Remember that {old_message}", assistant_message="Understood.",
        )
        await store.save_memory(
            principal_id="unrelated-owner",
            memory=MemorySnippet(memory_id=source_chat, content=f"The {topic} uses counterfeit material."),
        )

    for index in range(CORPUS_SIZE - len(CASES)):
        topic, _ = CASES[index % len(CASES)]
        term = topic.split()[index // len(CASES) % 2]
        await store.save_memory(
            principal_id=OWNER,
            memory=MemorySnippet(memory_id=f"distractor-{index}", content=(
                f"Inventory note {index}: {term} equipment was inspected on route {index % 17}."
            )),
        )

    # Put the original fact outside the normal 20-message history window
    # for half the cases. The remainder use unrelated conversation IDs.
    for index in range(0, len(CASES), 2):
        for offset in range(11):
            await store.append_turn(
                principal_id=OWNER, conversation_id=f"source-{index}",
                user_message=f"Routine log entry {offset}.", assistant_message="Logged.",
            )
        await store.search_relevant_memories(principal_id=OWNER, query=CASES[index][0], limit=5)

    reopened = SqliteLilaStore(path, key)
    await reopened.initialize()
    baseline = ContextAssembler(reopened, reopened, memory_context_bytes=0)
    with_memory = ContextAssembler(reopened, reopened, memory_limit=5, memory_context_bytes=MEMORY_BUDGET)
    baseline_hits = memory_hits = precise_sources = 0
    longest_payload = 0
    queries = []
    for index, (topic, answer) in enumerate(CASES):
        conversation_id = f"source-{index}" if index % 2 == 0 else f"recall-{index}"
        query = f"What material does the {topic} use?"
        queries.append(query)
        request = CoreTurnRequest(conversation_id=conversation_id, message=query)
        recent_context = await baseline.assemble(request, principal_id=OWNER)
        recall_context = await with_memory.assemble(request, principal_id=OWNER)
        baseline_hits += any(answer in item.content for item in recent_context.messages)
        matching = [item for item in recall_context.relevant_memories if answer in item.content]
        memory_hits += bool(matching)
        for item in matching:
            assert item.metadata is not None
            assert [(ref.conversation_id, ref.sequence) for ref in item.metadata.evidence] == [
                (f"source-{index}", 1)
            ]
            precise_sources += 1
        assert all("counterfeit material" not in item.content for item in recall_context.relevant_memories)
        if recall_context.relevant_memories:
            longest_payload = max(longest_payload, len(recall_context.render_memory_message().encode("utf-8")))

    samples = []
    for _ in range(3):
        for query in queries:
            start = time.perf_counter()
            await reopened.search_relevant_memories(principal_id=OWNER, query=query, limit=5)
            samples.append((time.perf_counter() - start) * 1000)
    history_recall = baseline_hits / len(CASES)
    memory_recall = memory_hits / len(CASES)
    p95_ms = sorted(samples)[math.ceil(len(samples) * 0.95) - 1]
    metrics = {
        "owner_corpus_records": CORPUS_SIZE,
        "queries": len(CASES),
        "history_recall_at_5": history_recall,
        "memory_recall_at_5": memory_recall,
        "verified_source_count": precise_sources,
        "retrieval_p50_ms": round(statistics.median(samples), 2),
        "retrieval_p95_ms": round(p95_ms, 2),
        "largest_memory_message_bytes": longest_payload,
    }
    print(json.dumps(metrics, sort_keys=True))
    assert memory_recall >= 0.90
    assert memory_recall - history_recall >= 0.20
    assert precise_sources == memory_hits
    assert longest_payload <= MEMORY_BUDGET
    assert p95_ms < 250
