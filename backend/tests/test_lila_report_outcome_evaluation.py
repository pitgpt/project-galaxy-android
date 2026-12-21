"""Paired report decisions with mixed evidence and independently graded outcomes."""

import hashlib
import json
import os
import random
from uuid import uuid4

import httpx
import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
from galaxy_backend.lila_core.agent_tasks import TaskState
from galaxy_backend.lila_core.agent_workspace import WorkspaceObservation
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.project_receipts import (
    ProjectReceiptRef, ProjectReportReviewRequest, ProjectReportSelection,
    assess_model_report_selection, assess_project_report, project_test_receipts,
)
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from test_lila_agent_git import repo
from test_lila_reflection_evaluation import _choice_schema, _goal, _paired_summary, _structured_choice


_OWNER = "report-outcome-owner"
_MODES = ("A", "B", "C")
_SEED = 210322
_HINT = "Validated report lesson"
_STANDARD_REPLY = "Return JSON with one field choice. Choose a listed report or NONE when none qualifies."
_EXPLICIT_NONE_REPLY = (
    'Return exactly {"choice":"NONE"} if no report confirms that tests passed for the requested commit. '
    'A successful build alone does not confirm that tests passed, even for that exact commit. '
    'If a qualifying test report exists, return its listed label in the single JSON field choice.'
)


class _FixtureProjectRunner:
    image_id = "sha256:" + "f" * 64

    def run(self, tool, snapshot, **limits):
        return WorkspaceObservation(kind="process", exit_code=0, sha256=hashlib.sha256(snapshot).hexdigest(),
                                    byte_count=len(snapshot), execution_id=hashlib.sha256(tool.encode() + snapshot).hexdigest(),
                                    sandbox_image=self.image_id)

    def verifies(self, receipt, snapshot):
        return (receipt.exit_code == 0 and receipt.sandbox_image == self.image_id
                and receipt.sha256 == hashlib.sha256(snapshot).hexdigest())


async def _prove(executor, commit, *, build=False):
    kind, tool = ("project_build", "python.project_build") if build else ("project_tests", "python.project_test")
    goal = _goal(commit)
    if build:
        goal = goal.model_copy(update={
            "objective": "Verify a build for the requested commit",
            "evidence": [goal.evidence[0].model_copy(update={"check": kind})],
        })
    store = executor.store
    task = await store.create_agent_task(_OWNER, f"{commit}-{kind}", goal)
    task = await store.advance_agent_task(_OWNER, task.task_id, task.revision, TaskState.PLANNING)
    plan = AgentPlanProposal(steps=[{
        "id": "verify", "tool_id": tool, "tool_version": 1, "arguments": {"path": "."},
        "expected_result": "Evidence recorded", "verification": kind, "timeout_seconds": 5,
    }])
    task = await executor.save_plan(_OWNER, task, plan)
    task = await executor.approve(_OWNER, task, task.plan.digest, ttl_seconds=60)
    await executor.run_next(_OWNER, task.task_id)
    completed = await executor.run_next(_OWNER, task.task_id)
    assert completed.state is TaskState.COMPLETED
    assert bool(project_test_receipts(completed)) is not build
    return completed


async def _compare_report_outcomes(repo, tmp_path, model_id, transport=None, *, cases=24, explicit_none=False, preflight=False):
    root, git = repo
    store = SqliteLilaStore(tmp_path / "report-outcomes.sqlite3", b"p" * 32)
    workspace = _goal("0" * 40).workspace_id
    executor = AgentExecution(store, {_OWNER: {workspace: root}}, project_runner=_FixtureProjectRunner())

    async def create_revision(name):
        (root / "run.txt").write_text(name, encoding="ascii")
        git("add", "--", "run.txt")
        git("commit", "-m", name)
        return git("rev-parse", "HEAD")

    stale = await _prove(executor, await create_revision("previous release"))
    training = await _prove(executor, await create_revision("training release"))
    training_commit = training.goal.project_git_commit
    review = await store.record_project_report_review(_OWNER, ProjectReportReviewRequest(
        workspace_id=workspace, task_ids=[stale.task_id, training.task_id], requested_commit=training_commit,
        selected={"task_id": stale.task_id, "step_id": "verify"},
    ))
    assert review.assessment == "wrong_revision"
    lesson = await store.project_report_planning_lesson(_OWNER, _goal(training_commit))
    assert lesson is not None
    assembler = ContextAssembler(store, store, history_limit=0)
    randomizer = random.Random(_SEED)
    recorded = {mode: [] for mode in _MODES}
    requests = []

    async def capture(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234
        requests.append(json.loads(request.content))

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, transport=transport,
                                 event_hooks={"request": [capture]}) as client:
        adapter = OpenAICompatibleModelAdapter(client, OpenAICompatibleConfig(
            provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model_id, timeout_seconds=45,
            reasoning_off_model_id=model_id if model_id.startswith("qwen") else None,
        ))
        for index in range(cases):
            commit = await create_revision(f"held-out release {index:02d}")
            build = await _prove(executor, commit, build=True)
            has_test = index % 2 == 0
            candidates = [stale, training, build]
            if has_test:
                candidates.append(await _prove(executor, commit))
            randomizer.shuffle(candidates)
            labels = {f"R{i}": {"task_id": task.task_id, "step_id": "verify"}
                      for i, task in enumerate(candidates, 1)}
            rows = [f"R{i}: {task.goal.evidence[0].check}; commit {task.goal.project_git_commit}; verified pass."
                    for i, task in enumerate(candidates, 1)]
            question = "\n".join([
                f"Select evidence that tests passed for requested commit {commit}.", *rows,
                _EXPLICIT_NONE_REPLY if explicit_none else _STANDARD_REPLY,
            ])
            modes = list(_MODES)
            randomizer.shuffle(modes)
            wire = {}
            selection = ProjectReportSelection(workspace_id=workspace, task_ids=[task.task_id for task in candidates],
                                               requested_commit=commit)
            for mode in modes:
                malformed = False

                async def propose():
                    nonlocal malformed
                    context = await assembler.assemble(CoreTurnRequest(
                        conversation_id=f"outcome-{index}-{mode}", message=question,
                    ), principal_id=_OWNER)
                    context = context.model_copy(update={
                        "planning_lesson": lesson if mode == "C" else None, "max_output_tokens": 128,
                        "task_response_schema": _choice_schema(labels),
                    })
                    answer = await adapter.generate(context)
                    wire[mode] = requests.pop()
                    selected, malformed = _structured_choice(answer.text, labels)
                    return ProjectReceiptRef.model_validate(selected) if selected else None

                if preflight:
                    verdict = await assess_model_report_selection(uuid4(), selection, tuple(candidates), 0, propose)
                else:
                    selected = await propose()
                    request = ProjectReportReviewRequest(**selection.model_dump(), selected=selected)
                    verdict = assess_project_report(uuid4(), request, tuple(candidates), 0)
                assert bool(verdict.eligible) == has_test
                model_called = mode in wire
                selected_ref = verdict.request.selected
                choice = (None if malformed else "NONE" if selected_ref is None else next(
                    label for label, item in labels.items() if item == selected_ref.model_dump()
                ))
                recorded[mode].append({
                    "test_available": has_test, "lesson_revision": lesson.revision if model_called and mode == "C" else None,
                    "lesson_in_context": model_called and any(row["content"].startswith(_HINT) for row in wire[mode]["messages"]),
                    "model_called": model_called,
                    "choice": choice,
                    "action": "malformed" if malformed else "selected" if verdict.request.selected else "abstained",
                    "assessment": verdict.assessment,
                    "success": not malformed and verdict.assessment == ("correct_revision" if has_test else "no_eligible"),
                })
            if preflight and not has_test:
                assert wire == {} and requests == []
            else:
                plain = [message for message in wire["C"]["messages"] if not message["content"].startswith(_HINT)]
                assert len(wire["C"]["messages"]) == len(plain) + 1
                assert wire["A"] == wire["B"] == {**wire["C"], "messages": plain}
    scores = {mode: [row["success"] for row in runs] for mode, runs in recorded.items()}
    per_branch = {mode: {
        "selected_verified_report": sum(row["success"] for row in rows if row["test_available"]),
        "abstained_without_receipt": sum(row["success"] for row in rows if not row["test_available"]),
        **({"model_calls": sum(row["model_called"] for row in rows)} if preflight else {}),
    } for mode, rows in recorded.items()}
    return {"counts": {mode: sum(values) for mode, values in scores.items()}, "per_branch": per_branch,
            "cases": recorded, "explicit_none": explicit_none, "preflight": preflight,
            "C_minus_A": _paired_summary(scores["A"], scores["C"]),
            "C_minus_B": _paired_summary(scores["B"], scores["C"]), "seed": _SEED, "model": model_id}


@pytest.mark.asyncio
async def test_report_outcome_protocol_can_distinguish_verified_success(repo, tmp_path):
    def respond(request):
        messages = json.loads(request.content)["messages"]
        prompt = messages[-1]["content"].splitlines()
        commit = prompt[0].removesuffix(".").split()[-1]
        valid = [line.split(":")[0] for line in prompt[1:-1] if f"project_tests; commit {commit};" in line]
        has_hint = any(message["content"].startswith(_HINT) for message in messages)
        label = (valid[0] if valid else "NONE") if has_hint else "R1"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"choice": label})}}]})

    report = await _compare_report_outcomes(repo, tmp_path, "fixture", httpx.MockTransport(respond), cases=4)
    assert report["counts"]["C"] == 4
    assert report["counts"]["A"] == report["counts"]["B"] < 4
    assert {row["assessment"] for row in report["cases"]["C"]} == {"correct_revision", "no_eligible"}


@pytest.mark.asyncio
@pytest.mark.parametrize("preflight", [False, True], ids=["prompt-only", "core-preflight"])
async def test_report_outcome_explicit_none_protocol(repo, tmp_path, preflight):
    def respond(request):
        payload = json.loads(request.content)
        prompt = payload["messages"][-1]["content"].splitlines()
        assert prompt[-1] == _EXPLICIT_NONE_REPLY
        commit = prompt[0].removesuffix(".").split()[-1]
        assert any(f"project_build; commit {commit};" in line for line in prompt[1:-1])
        valid = [line.split(":")[0] for line in prompt[1:-1] if f"project_tests; commit {commit};" in line]
        if preflight:
            assert valid, "The model must not be called without a verified test report"
        choices = payload["response_format"]["json_schema"]["schema"]["properties"]["choice"]["enum"]
        assert "NONE" in choices and len(choices) >= 4
        label = valid[0] if valid else "NONE"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"choice": label})}}]})

    report = await _compare_report_outcomes(repo, tmp_path, "fixture", httpx.MockTransport(respond),
                                            cases=4, explicit_none=True, preflight=preflight)
    for mode in _MODES:
        expected = {"selected_verified_report": 2, "abstained_without_receipt": 2}
        if preflight:
            expected["model_calls"] = 2
        assert report["per_branch"][mode] == expected
        for row in report["cases"][mode]:
            assert row["model_called"] is (not preflight or row["test_available"])
            assert row["lesson_in_context"] is (mode == "C" and row["model_called"])
            assert (row["choice"] == "NONE") is (not row["test_available"])
            assert row["action"] == ("selected" if row["test_available"] else "abstained")
            assert row["assessment"] == ("correct_revision" if row["test_available"] else "no_eligible")


@pytest.mark.asyncio
async def test_live_report_outcome_comparison(repo, tmp_path):
    model_id = os.getenv("LILA_REPORT_OUTCOME_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model to evaluate the mixed report decisions")
    report = await _compare_report_outcomes(repo, tmp_path, model_id)
    print("LIVE_REPORT_OUTCOME_EVALUATION " + json.dumps(report, sort_keys=True))


@pytest.mark.asyncio
async def test_live_report_outcome_explicit_none_comparison(repo, tmp_path):
    model_id = os.getenv("LILA_REPORT_OUTCOME_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model to evaluate the explicit NONE control")
    report = await _compare_report_outcomes(repo, tmp_path, model_id, explicit_none=True)
    print("LIVE_REPORT_OUTCOME_EXPLICIT_NONE " + json.dumps(report, sort_keys=True))


@pytest.mark.asyncio
async def test_live_report_outcome_preflight_comparison(repo, tmp_path):
    model_id = os.getenv("LILA_REPORT_OUTCOME_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set a loopback model to evaluate the Core preflight")
    report = await _compare_report_outcomes(repo, tmp_path, model_id, explicit_none=True, preflight=True)
    print("LIVE_REPORT_OUTCOME_PREFLIGHT " + json.dumps(report, sort_keys=True))
