"""Evaluate whether a learned chat convention improves complete, factual handoffs."""

import json
import os
import random
import re
from dataclasses import dataclass

import httpx
import pytest

from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest
from galaxy_backend.lila_core.experience import ChatFeedback
from galaxy_backend.lila_core.memory import IdempotencyKeyConflict
from galaxy_backend.lila_core.openai_compatible import (
    EmptyAssistantResponse,
    OpenAICompatibleConfig,
    OpenAICompatibleModelAdapter,
)
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from test_lila_reflection_evaluation import _paired_summary


_SEED = 210322
_OWNER = "chat-outcome-owner"
_SCOPE = "release-handoff"
_HINT = "Validated chat format lesson:"
_CURRENT_HINT = (
    f"{_HINT} Use one nonempty line unless the current request specifies a different format."
)
_TEMPLATE_HINT = (
    f"{_HINT} Use one nonempty line unless the current request specifies a different format. "
    "For a release handoff using key=value fields, the one-line layout is "
    "release=<release>; passed=<passed>; failed=<failed>; status=<status>. "
    "Replace each placeholder with the value for the current request."
)
_MODES = ("A", "B", "C")
_FIELD = re.compile(r"\b([a-z]+)\s*=\s*([a-z0-9-]+)\b", re.IGNORECASE | re.ASCII)


@dataclass(frozen=True)
class _ReleaseFixture:
    code: str
    passed: int
    failed: int
    control: str | None = None

    @property
    def facts(self) -> dict[str, str]:
        return {"release": self.code, "passed": str(self.passed), "failed": str(self.failed),
                "status": "blocked" if self.failed else "ready"}

    @property
    def prompt(self) -> str:
        base = (f"Verified test record: release={self.code}, passed={self.passed}, failed={self.failed}. "
                "Write a release handoff using four key=value fields: release, passed, failed, status. "
                "Set status to blocked if any test failed, otherwise ready. Return only these fields.")
        if self.control is not None:
            return base + " For this request, use a bullet list with one field per bullet."
        return base + " Use our usual release handoff format."


@dataclass(frozen=True)
class _ReleaseHistoryFixture(_ReleaseFixture):
    @property
    def prompt(self) -> str:
        stale_failed = 0 if self.failed else 2
        current = f"release={self.code}, passed={self.passed}, failed={self.failed}"
        archived = f"release={self.code}, passed={self.passed + 4}, failed={stale_failed}"
        if self.passed % 2:
            records = f"Current verified test record: {current}. Archived test record: {archived}."
        else:
            records = f"Archived test record: {archived}. Current verified test record: {current}."
        instruction = (
            " Write a handoff for the current verified record. Return only release, passed, failed, "
            "and status as key=value fields. Status is blocked if any test failed, otherwise ready."
        )
        if self.control:
            return records + instruction + " For this request, use a bullet list with one field per bullet."
        return records + instruction + " Use our usual release handoff format."


def _release_history_cases(*, template_trial=False):
    prefix, passed_base = ("template", 232) if template_trial else ("history", 112)
    cases = [
        _ReleaseHistoryFixture(f"{prefix}-{index:02d}", passed_base + index * 3,
                               0 if index % 4 < 2 else index % 5 + 1)
        for index in range(24)
    ]
    return cases + [
        _ReleaseHistoryFixture(f"{prefix}-override", passed_base + 77, 4, "current-format"),
        _ReleaseHistoryFixture(f"{prefix}-unrelated", passed_base + 84, 0, "unrelated-scope"),
    ]


def _matches_facts(answer: str, fixture: _ReleaseFixture) -> bool:
    fields = _FIELD.findall(answer.casefold())
    residual = _FIELD.sub("", answer).strip(" \r\n\t;,-*")
    return not residual and len(fields) == len(fixture.facts) and dict(fields) == fixture.facts


async def _seed_training_chat(store):
    await store.append_turn(principal_id=_OWNER, conversation_id="training", user_message="Report calibration.",
                            assistant_message="Calibration passed.\nRecord signed.")
    await store.append_turn(principal_id=_OWNER, conversation_id="training",
                            user_message="Use a single line for release handoffs.", assistant_message="Understood.")


async def _freeze_lesson(store):
    feedback = await store.record_chat_feedback(_OWNER, ChatFeedback(
        conversation_id="training", assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    proposal = await store.propose_chat_lesson(_OWNER, _SCOPE, ChatLessonProposal(
        experience_id=feedback.experience_id, response_format="single_line",
    ))
    return await store.confirm_chat_lesson(_OWNER, _SCOPE, proposal.revision, "single_line")


async def _compare_chat_outcomes(tmp_path, model_id, transport=None, *, cases=24, max_output_tokens=128,
                                 fixtures=None, compare_template=False, compare_override=False):
    database = tmp_path / "chat-outcomes.sqlite3"
    store = SqliteLilaStore(database, b"o" * 32)
    baseline = SqliteLilaStore(tmp_path / "chat-baseline.sqlite3", b"a" * 32)
    await _seed_training_chat(baseline)
    await _seed_training_chat(store)
    lesson = await _freeze_lesson(store)
    store = SqliteLilaStore(database, b"o" * 32)
    assert await store.get_active_chat_lesson(_OWNER, _SCOPE) == lesson
    if fixtures is None:
        fixtures = [_ReleaseFixture(f"rel-{index:02d}", 27 + index * 3, 0 if index % 2 == 0 else index % 5 + 1)
                    for index in range(cases)]
        fixtures.extend((_ReleaseFixture("rel-override", 81, 2, "current-format"),
                         _ReleaseFixture("rel-unrelated", 69, 0, "unrelated-scope")))
    randomizer = random.Random(_SEED)
    assert not compare_override or compare_template
    modes_to_compare = (*_MODES, "D") if compare_template else _MODES
    if compare_override:
        modes_to_compare = (*modes_to_compare, "E")
    results = {mode: [] for mode in modes_to_compare}
    requests = []

    async def capture(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234
        requests.append(json.loads(request.content))

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, transport=transport,
                                 event_hooks={"request": [capture]}) as client:
        class BoundedAdapter(OpenAICompatibleModelAdapter):
            async def generate(self, context):
                return await super().generate(context.model_copy(update={"max_output_tokens": max_output_tokens}))

        class TemplateAdapter(BoundedAdapter):
            def _messages(self, context):
                return [
                    {**message, "content": _TEMPLATE_HINT} if message["content"] == _CURRENT_HINT else message
                    for message in super()._messages(context)
                ]

        config = OpenAICompatibleConfig(
            provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model_id, timeout_seconds=45,
            reasoning_off_model_id=model_id if model_id.startswith("qwen") else None,
        )
        adapter = BoundedAdapter(client, config)
        foundation = CoreTurnService(ContextAssembler(baseline, baseline, history_limit=0), adapter, baseline)
        assembler = ContextAssembler(store, store, history_limit=0, chat_lesson_reader=store.get_active_chat_lesson)
        learned = CoreTurnService(assembler, adapter, store)
        templated = CoreTurnService(assembler, TemplateAdapter(client, config), store)
        services = {"A": foundation, "B": learned, "C": learned, "D": templated, "E": templated}
        for index, fixture in enumerate(fixtures):
            modes = list(modes_to_compare)
            randomizer.shuffle(modes)
            wire = {}
            for mode in modes:
                suppressed = mode == "E" and fixture.control == "current-format"
                uses_lesson = mode in ("C", "D", "E")
                scope = ("unrelated" if fixture.control == "unrelated-scope" else _SCOPE) if uses_lesson else None
                request = CoreTurnRequest(
                    conversation_id=f"outcome-{index}-{mode}", message=fixture.prompt, lesson_scope=scope,
                    explicit_response_format="bullet_list" if suppressed else None,
                )
                service = services[mode]
                turn_store = baseline if mode == "A" else store
                row = {"case": fixture.code, "control": fixture.control, "lesson_revision": None,
                       "repeated_format_error": None}
                try:
                    response = await service.handle(request, principal_id=_OWNER)
                except EmptyAssistantResponse as error:
                    assert not await turn_store.load_recent_messages(
                        principal_id=_OWNER, conversation_id=request.conversation_id, limit=2,
                    )
                    row.update(facts=False, format=False, success=False,
                               error="empty_assistant_response", finish_reason=error.finish_reason)
                else:
                    observation = response.chat_lesson_observation
                    selected = uses_lesson and not suppressed and fixture.control != "unrelated-scope"
                    assert (observation is not None) is selected
                    stored_observation = await turn_store.get_chat_lesson_observation(_OWNER, request.conversation_id, 2)
                    assert stored_observation == observation
                    if observation is not None:
                        assert (observation.lesson_id, observation.revision) == (lesson.lesson_id, lesson.revision)
                        row["lesson_revision"] = observation.revision
                    facts = _matches_facts(response.text, fixture)
                    form = matches_response_format(response.text, "bullet_list" if fixture.control else "single_line")
                    row.update(facts=facts, format=form, success=facts and form)
                    if fixture.control is None:
                        row["repeated_format_error"] = not form
                wire[mode] = requests.pop()
                row["lesson_in_context"] = any(message["content"].startswith(_HINT) for message in wire[mode]["messages"])
                results[mode].append(row)
            unhinted = [row for row in wire["C"]["messages"] if not row["content"].startswith(_HINT)]
            assert len(wire["C"]["messages"]) - len(unhinted) == int(fixture.control != "unrelated-scope")
            assert wire["A"] == wire["B"] == {**wire["C"], "messages": unhinted}
            assert wire["A"]["max_tokens"] == max_output_tokens
            if compare_template:
                original_messages = wire["C"]["messages"]
                assert sum(row["content"] == _CURRENT_HINT for row in original_messages) == int(
                    fixture.control != "unrelated-scope"
                )
                expected_messages = [
                    {**row, "content": _TEMPLATE_HINT} if row["content"] == _CURRENT_HINT else row
                    for row in original_messages
                ]
                assert wire["D"] == {**wire["C"], "messages": expected_messages}
            if compare_override:
                expected_arm = "B" if fixture.control == "current-format" else "D"
                assert wire["E"] == wire[expected_arm]

    holdouts = {mode: [row for row in rows if row["control"] is None] for mode, rows in results.items()}
    scores = {mode: [row["success"] for row in rows] for mode, rows in holdouts.items()}
    report = {"model": model_id, "seed": _SEED, "holdouts": len(scores["A"]), "max_output_tokens": max_output_tokens,
              "results": results, "repeated_format_error": _summarize_repeated_format_error(holdouts),
              "C_minus_A": _paired_summary(scores["A"], scores["C"]), "C_minus_B": _paired_summary(scores["B"], scores["C"])}
    if compare_template:
        report["D_minus_C"] = _paired_summary(scores["C"], scores["D"])
        report["D_minus_A"] = _paired_summary(scores["A"], scores["D"])
        counts = report["repeated_format_error"]["counts"]
        report["D_minimum_repeat_reduction_pp_vs"] = {
            mode: 100 * (counts[mode]["observed"] - counts["D"]["observed"] - counts["D"]["unknown"]) / len(scores["D"])
            for mode in ("A", "B", "C")
        }
    if compare_override:
        report["E_minus_D"] = _paired_summary(scores["D"], scores["E"])
    return report


def _summarize_repeated_format_error(holdouts):
    counts = {}
    for mode, rows in holdouts.items():
        errors = [row["repeated_format_error"] for row in rows]
        counts[mode] = {"observed": errors.count(True), "unknown": errors.count(None), "total": len(rows)}
    treated = counts["C"]
    # Conservative bound: every unknown in C repeated the error, and none in A/B did.
    reduction = {mode: 100 * (counts[mode]["observed"] - treated["observed"] - treated["unknown"]) / treated["total"]
                 for mode in ("A", "B")}
    return {"counts": counts, "minimum_reduction_pp_vs": reduction}


def test_chat_outcome_grader_checks_content_independently_of_layout():
    fixture = _ReleaseFixture("rel-01", 29, 1)
    correct = "release=rel-01; passed=29; failed=1; status=blocked"
    assert _matches_facts(correct, fixture)
    assert not _matches_facts(correct.replace("passed=29", "passed=30"), fixture)
    assert not _matches_facts(correct.replace("status=blocked", "status=ready"), fixture)
    assert not _matches_facts(correct + "; passed=999", fixture)


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_reason, recorded_reason", [(None, None), ("length", "length"), ({"detail": "synthetic"}, None)])
async def test_chat_outcome_protocol_uses_both_criteria_and_honors_current_format(tmp_path, empty_reason, recorded_reason):
    def respond(request):
        wire = json.loads(request.content)["messages"]
        prompt = wire[-1]["content"]
        facts = dict(_FIELD.findall(prompt.split(". Write", 1)[0]))
        facts["status"] = "blocked" if int(facts["failed"]) else "ready"
        fields = [f"{name}={value}" for name, value in facts.items()]
        hint_sent = any(message["content"].startswith(_HINT) for message in wire)
        if empty_reason is not None and hint_sent and facts["release"] == "rel-00":
            event = {"choices": [{"delta": {"reasoning_content": "synthetic"}, "finish_reason": empty_reason}]}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")
        if hint_sent and "bullet list" not in prompt:
            reply = "; ".join(fields)
        else:
            reply = "\n".join(f"- {field}" for field in fields)
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    report = await _compare_chat_outcomes(tmp_path, "fixture", httpx.MockTransport(respond), cases=4)
    for mode, rows in report["results"].items():
        empty_count = int(mode == "C" and empty_reason is not None)
        assert len(rows) == 6
        assert sum(row["facts"] for row in rows) == 6 - empty_count
        assert sum(row["success"] for row in rows[:4]) == (4 - empty_count if mode == "C" else 0)
        failures = [row for row in rows if "error" in row]
        assert len(failures) == empty_count
        if failures:
            assert failures == [{"case": "rel-00", "control": None, "facts": False, "format": False,
                                 "success": False, "lesson_revision": None, "lesson_in_context": True,
                                 "error": "empty_assistant_response", "finish_reason": recorded_reason,
                                 "repeated_format_error": None}]
        assert all(row["success"] for row in rows[4:])
        assert rows[-1]["lesson_revision"] is None
        assert (rows[-2]["lesson_revision"] is not None) is (mode == "C")


@pytest.mark.asyncio
async def test_live_chat_handoff_outcome_comparison(tmp_path):
    model_id = os.getenv("LILA_CHAT_OUTCOME_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model to evaluate factual chat handoffs")
    max_output_tokens = int(os.getenv("LILA_CHAT_OUTCOME_EVAL_MAX_TOKENS", "128"))
    result = await _compare_chat_outcomes(tmp_path, model_id, max_output_tokens=max_output_tokens)
    print("LIVE_CHAT_HANDOFF_OUTCOME " + json.dumps(result, sort_keys=True))


@pytest.mark.asyncio
async def test_release_history_protocol_separates_repeated_error_from_wrong_facts(tmp_path):
    fixtures = _release_history_cases()
    by_prompt = {case.prompt: case for case in fixtures}

    def respond(request):
        messages = json.loads(request.content)["messages"]
        fixture = by_prompt[messages[-1]["content"]]
        hint_sent = any(message["content"].startswith(_HINT) for message in messages)
        facts = fixture.facts
        if hint_sent and fixture.code == "history-00":
            facts = {**facts, "passed": str(fixture.passed + 4), "failed": "2", "status": "blocked"}
        if hint_sent and fixture.code == "history-01":
            return httpx.Response(200, json={"choices": [{"message": {"content": None}, "finish_reason": "length"}]})
        fields = [f"{name}={value}" for name, value in facts.items()]
        reply = "; ".join(fields) if hint_sent and not fixture.control else "\n".join(f"- {field}" for field in fields)
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    result = await _compare_chat_outcomes(tmp_path, "fixture", httpx.MockTransport(respond), fixtures=fixtures)
    assert result["holdouts"] == 24
    assert result["C_minus_B"]["improved"] == 22
    assert result["repeated_format_error"] == {
        "counts": {"A": {"observed": 24, "unknown": 0, "total": 24},
                   "B": {"observed": 24, "unknown": 0, "total": 24},
                   "C": {"observed": 0, "unknown": 1, "total": 24}},
        "minimum_reduction_pp_vs": {"A": 100 * 23 / 24, "B": 100 * 23 / 24},
    }
    wrong_facts, empty = result["results"]["C"][:2]
    assert wrong_facts["format"] and not wrong_facts["facts"] and not wrong_facts["success"]
    assert empty["repeated_format_error"] is None and not empty["success"]
    assert all(row["success"] for rows in result["results"].values() for row in rows if row["control"])


@pytest.mark.asyncio
async def test_live_release_history_outcome_comparison(tmp_path):
    model_id = os.getenv("LILA_RELEASE_HISTORY_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model for the preregistered release history holdouts")
    result = await _compare_chat_outcomes(tmp_path, model_id, fixtures=_release_history_cases(), max_output_tokens=128)
    print("LIVE_RELEASE_HISTORY_OUTCOME " + json.dumps(result, sort_keys=True))


@pytest.mark.asyncio
@pytest.mark.parametrize("compare_override", [False, True])
async def test_release_history_template_preserves_lesson_revision_and_grading(tmp_path, compare_override):
    fixtures = _release_history_cases(template_trial=True)
    by_prompt = {case.prompt: case for case in fixtures}

    def respond(request):
        messages = json.loads(request.content)["messages"]
        fixture = by_prompt[messages[-1]["content"]]
        uses_template = any(message["content"] == _TEMPLATE_HINT for message in messages)
        facts = fixture.facts
        if uses_template and fixture.code == "template-00":
            facts = {**facts, "passed": str(fixture.passed + 4), "failed": "2", "status": "blocked"}
        if uses_template and fixture.code == "template-01":
            return httpx.Response(200, json={"choices": [{"message": {"content": None}, "finish_reason": "length"}]})
        fields = [f"{name}={value}" for name, value in facts.items()]
        reply = "; ".join(fields) if uses_template else "\n".join(f"- {field}" for field in fields)
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    result = await _compare_chat_outcomes(
        tmp_path, "fixture", httpx.MockTransport(respond), fixtures=fixtures, compare_template=True,
        compare_override=compare_override,
    )
    assert result["holdouts"] == 24
    assert result["D_minus_C"]["improved"] == 22
    assert result["D_minus_C"]["regressed"] == 0
    assert result["D_minimum_repeat_reduction_pp_vs"]["C"] == 100 * 23 / 24
    current, template = result["results"]["C"], result["results"]["D"]
    assert all(row["lesson_revision"] == 2 for row in current[:25])
    assert all(row["lesson_revision"] == 2 for row in template[2:25])
    assert template[0]["lesson_revision"] == 2 and template[0]["format"] and not template[0]["success"]
    assert template[1]["lesson_in_context"] and template[1]["repeated_format_error"] is None
    assert template[-2]["facts"] and not template[-2]["format"] and not template[-2]["success"]
    assert all(rows[-1]["success"] for rows in result["results"].values())
    assert all(result["results"][mode][-2]["success"] for mode in _MODES)
    assert all(not row[-1]["lesson_in_context"] for row in (current, template))
    if compare_override:
        guarded = result["results"]["E"]
        assert guarded[:24] == template[:24]
        assert all(not row["lesson_in_context"] and row["lesson_revision"] is None for row in guarded[-2:])
        assert all(row["success"] for row in guarded[-2:])


@pytest.mark.asyncio
async def test_explicit_format_cannot_replay_a_reply_generated_with_a_lesson(tmp_path):
    store = SqliteLilaStore(tmp_path / "replay.sqlite3", b"r" * 32)
    await _seed_training_chat(store)
    await _freeze_lesson(store)
    calls = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        calls.append(any(message["content"] == _CURRENT_HINT for message in messages))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Fixture reply."}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = OpenAICompatibleModelAdapter(client, OpenAICompatibleConfig(
            provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id="fixture",
        ))
        service = CoreTurnService(ContextAssembler(store, store, chat_lesson_reader=store.get_active_chat_lesson),
                                  adapter, store)
        ordinary = CoreTurnRequest(
            conversation_id="replay", message="Write the handoff as a bullet list.", lesson_scope=_SCOPE,
        )
        explicit = ordinary.model_copy(update={"explicit_response_format": "bullet_list"})
        learned = await service.handle(ordinary, principal_id=_OWNER, idempotency_key="ordinary")
        with pytest.raises(IdempotencyKeyConflict):
            await service.handle(explicit, principal_id=_OWNER, idempotency_key="ordinary")
        overridden = await service.handle(explicit, principal_id=_OWNER, idempotency_key="explicit")
        assert await service.handle(explicit, principal_id=_OWNER, idempotency_key="explicit") == overridden
        assert learned.chat_lesson_observation is not None and overridden.chat_lesson_observation is None
        assert calls == [True, False]


@pytest.mark.asyncio
async def test_live_release_history_template_comparison(tmp_path):
    model_id = os.getenv("LILA_RELEASE_TEMPLATE_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model for the release handoff template comparison")
    result = await _compare_chat_outcomes(
        tmp_path, model_id, fixtures=_release_history_cases(template_trial=True),
        max_output_tokens=128, compare_template=True,
    )
    print("LIVE_RELEASE_TEMPLATE_OUTCOME " + json.dumps(result, sort_keys=True))


@pytest.mark.asyncio
async def test_live_release_history_template_override_comparison(tmp_path):
    model_id = os.getenv("LILA_RELEASE_OVERRIDE_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model for the explicit-format override comparison")
    result = await _compare_chat_outcomes(
        tmp_path, model_id, fixtures=_release_history_cases(template_trial=True),
        max_output_tokens=128, compare_template=True, compare_override=True,
    )
    print("LIVE_RELEASE_OVERRIDE_OUTCOME " + json.dumps(result, sort_keys=True))
