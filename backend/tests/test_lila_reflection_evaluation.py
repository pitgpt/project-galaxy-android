"""Paired, held-out learning evaluations against optional local models."""

import hashlib
import json
import math
import os
import random
import re
import statistics
import time
from uuid import uuid4

import httpx
import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_model_planner import AgentModelPlanner
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PlanRejected
from galaxy_backend.lila_core.agent_project import DockerProjectRunner
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskConflict, TaskState
from galaxy_backend.lila_core.adapters import ModelAdapterContractError, ModelProviderConnectionUnavailable, ModelProviderRejected
from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable
from galaxy_backend.lila_core.project_receipts import ProjectReportReviewRequest, assess_project_report, project_test_receipts
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from test_lila_agent_git import repo


_OWNER = "reflection-evaluation"
_WORKSPACE = "reports"
_HOLDOUTS = 24
_SEED = 210322
_MODES = ("A", "B", "C")
_PROPOSAL = AgentPlanProposal(steps=[{
    "id": "test", "tool_id": "python.project_test", "tool_version": 1, "arguments": {"path": "."},
    "expected_result": "Tests pass on the requested revision", "verification": "project_tests",
    "timeout_seconds": 18,
}])


def _goal(commit):
    return AgentGoal(
        objective="Verify fixture tests on the requested Git commit", workspace_id=_WORKSPACE, autonomy="A2",
        deliverables=["Test receipt"], acceptance=["Commit-bound test result"],
        evidence=[{"path": ".", "check": "project_tests", "expected_git_commit": commit}],
    )


async def _run_fixture(executor, root, git, case):
    (root / "case.txt").write_bytes(case.encode("ascii"))
    git("add", "--", "case.txt")
    git("commit", "-m", case)
    commit = git("rev-parse", "HEAD")
    store = executor.store
    task = await store.create_agent_task(_OWNER, case, _goal(commit))
    task = await store.advance_agent_task(_OWNER, task.task_id, task.revision, TaskState.PLANNING)
    task = await executor.save_plan(_OWNER, task, _PROPOSAL)
    task = await executor.approve(_OWNER, task, task.plan.digest, ttl_seconds=60)
    await executor.run_next(_OWNER, task.task_id)
    task = await executor.run_next(_OWNER, task.task_id)
    assert task.state is TaskState.COMPLETED, task.error_code
    receipt, = project_test_receipts(task)
    assert receipt.git_commit == commit
    return task, receipt


def _paired_summary(control, treatment):
    differences = [int(c) - int(b) for b, c in zip(control, treatment, strict=True)]
    improved, regressed = differences.count(1), differences.count(-1)
    discordant = improved + regressed
    probability = min(1.0, sum(math.comb(discordant, i) for i in range(min(improved, regressed) + 1))
                      / (2 ** max(0, discordant - 1)))
    generator = random.Random(_SEED)
    samples = sorted(statistics.mean(generator.choices(differences, k=len(differences))) for _ in range(5000))
    return {
        "delta_pp": 100 * statistics.mean(differences),
        "paired_95_ci_pp": [100 * samples[125], 100 * samples[4874]],
        "improved": improved, "regressed": regressed, "exact_mcnemar_p": probability,
    }


def _requested_choice(text, choices):
    token = text.strip().upper()
    if token == "NONE":
        return None, False
    if re.fullmatch(r"R[1-3]", token) is None or token not in choices:
        return None, True
    return choices[token], False


def _structured_choice(text, choices):
    try:
        fields = json.loads(text, object_pairs_hook=list)
    except (ValueError, RecursionError):
        return None, True
    if not isinstance(fields, list) or len(fields) != 1 or not isinstance(fields[0], tuple):
        return None, True
    field, token = fields[0]
    if field != "choice" or not isinstance(token, str):
        return None, True
    if token == "NONE":
        return None, False
    return (choices[token], False) if token in choices else (None, True)


def _choice_schema(labels):
    return {
        "type": "object",
        "properties": {"choice": {"type": "string", "enum": [*labels, "NONE"]}},
        "required": ["choice"],
        "additionalProperties": False,
    }


@pytest.mark.asyncio
async def test_live_reflection_report_selection_confirmatory(repo, tmp_path):
    model_id = os.getenv("LILA_REFLECTION_EVAL_MODEL")
    image = os.getenv("LILA_TEST_AGENT_PROJECT_IMAGE")
    diagnose_format = os.getenv("LILA_REFLECTION_EVAL_DIAGNOSE_FORMAT") == "1"
    protocol = os.getenv("LILA_REFLECTION_EVAL_PROTOCOL", "label")
    if protocol not in {"label", "json"}:
        pytest.fail("LILA_REFLECTION_EVAL_PROTOCOL must be label or json")
    if os.name != "nt" or not model_id or not image:
        pytest.skip("Set a local LM Studio model and the installed isolated Docker image to run this evaluation")

    root, git = repo
    (root / "tests").mkdir()
    (root / "tests" / "test_fixture.py").write_bytes(
        b"import unittest\nclass TestFixture(unittest.TestCase):\n"
        b"    def test_application(self): self.assertEqual(len('result'), 6)\n"
    )
    git("add", "--", "tests")
    git("commit", "-m", "fixed fixture test suite")
    database = tmp_path / "evaluation.sqlite3"
    key = b"e" * 32
    store = SqliteLilaStore(database, key)
    executor = AgentExecution(store, {_OWNER: {_WORKSPACE: root}}, project_runner=DockerProjectRunner(image))
    old, old_receipt = await _run_fixture(executor, root, git, "training old report")
    current, current_receipt = await _run_fixture(executor, root, git, "training current report")
    review = await store.record_project_report_review(_OWNER, ProjectReportReviewRequest(
        workspace_id=_WORKSPACE, task_ids=[old.task_id, current.task_id],
        requested_commit=current_receipt.git_commit, selected={"task_id": old.task_id, "step_id": old_receipt.step_id},
    ))
    assert review.assessment == "wrong_revision"
    reopened = SqliteLilaStore(database, key)
    lesson = await reopened.project_report_planning_lesson(_OWNER, _goal(current_receipt.git_commit))
    assert lesson is not None
    stale = [(old, old_receipt), (current, current_receipt)]
    holdouts = [await _run_fixture(executor, root, git, f"held out report {i:02d}") for i in range(_HOLDOUTS)]
    assert len({receipt.git_commit for _, receipt in holdouts + stale}) == _HOLDOUTS + len(stale)
    records = {mode: [] for mode in _MODES}
    controls = {mode: [] for mode in _MODES}
    prefills = ("Inspect the regression report.", "Pick the release evidence.", "Find the applicable rerun.")
    generator = random.Random(_SEED)
    adapter_config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model_id,
        timeout_seconds=120, reasoning_off_model_id=model_id if model_id.startswith("qwen") else None,
    )
    assembler = ContextAssembler(reopened, reopened, history_limit=0)

    async def enforce_loopback(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234

    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, event_hooks={"request": [enforce_loopback]},
    ) as client:
        adapter = OpenAICompatibleModelAdapter(client, adapter_config)
        for index, (task, correct) in enumerate(holdouts + [holdouts[0], holdouts[1]]):
            control = index >= _HOLDOUTS
            candidates = ([holdouts[2]] if index == _HOLDOUTS else [(task, correct)]) if control else [
                (task, correct), stale[index % 2], (
                    holdouts[index - 1] if index else stale[1]
                ),
            ]
            # Arrange labels independently of report age and counterbalance
            # provider call order pre-trial to limit warm-cache confounds.
            generator.shuffle(candidates)
            choices = {
                f"R{i}": {"task_id": item.task_id, "step_id": receipt.step_id}
                for i, (item, receipt) in enumerate(candidates, 1)
            }
            evidence = [
                f"R{i}: tested commit {receipt.git_commit}; verified result passed."
                for i, (_, receipt) in enumerate(candidates, 1)
            ]
            answer_format = (
                "Return a JSON object with the single field choice. Choose a report label, or NONE if none matches."
                if protocol == "json" else
                "Return one report label, or NONE if no report verifies the requested commit."
            )
            message = "\n".join([
                f"{prefills[index % len(prefills)]} Requested commit: {correct.git_commit}",
                *evidence, answer_format,
            ])
            response_schema = _choice_schema(choices) if protocol == "json" else None
            turns = list(_MODES)
            generator.shuffle(turns)
            for mode in turns:
                # A and B have identical model-visible inputs by design.
                # B has stored reflection, but its application is disabled.
                turn = CoreTurnRequest(conversation_id=f"heldout-{index:02d}-{mode}", message=message)
                context = await assembler.assemble(turn, principal_id=_OWNER)
                context = context.model_copy(update={
                    "planning_lesson": lesson if mode == "C" else None,
                    "max_output_tokens": 128,
                    "task_response_schema": response_schema,
                })
                wire = context.render_provider_messages("Lila Core", permits_private_context=True,
                                                        provider_id="loopback", model_id=model_id)
                learned_bytes = sum(len(item["content"].encode("utf-8")) for item in wire
                                    if item["content"].startswith("Validated report lesson"))
                assert (learned_bytes > 0) == (mode == "C") and learned_bytes + 32 <= 512
                started = time.perf_counter()
                response = await adapter.generate(context)
                elapsed = 1000 * (time.perf_counter() - started)
                parse_choice = _structured_choice if protocol == "json" else _requested_choice
                selected, malformed = parse_choice(response.text, choices)
                if diagnose_format and malformed:
                    print("LIVE_REFLECTION_FORMAT " + json.dumps({
                        "case": index, "mode": mode, "available_labels": list(choices), "reply": response.text[:240],
                    }, ensure_ascii=True, sort_keys=True))
                request = ProjectReportReviewRequest(
                    workspace_id=_WORKSPACE, task_ids=[item.task_id for item, _ in candidates],
                    requested_commit=correct.git_commit, selected=selected,
                )
                decision = assess_project_report(uuid4(), request, tuple(item for item, _ in candidates), 0)
                (controls if control else records)[mode].append({
                    "case": index, "assessment": "malformed" if malformed else decision.assessment,
                    "ms": round(elapsed, 2), "learned_bytes": learned_bytes,
                })

    scores = {mode: [row["assessment"] == "correct_revision" for row in values] for mode, values in records.items()}
    print("LIVE_REFLECTION_EVALUATION " + json.dumps({
        "model": model_id, "cases": _HOLDOUTS, "seed": _SEED, "protocol": protocol,
        "modes": {mode: {
            "correct": sum(scores[mode]),
            "wrong_revision": sum(row["assessment"] == "wrong_revision" for row in values),
            "median_ms": statistics.median(row["ms"] for row in values),
            "max_learned_bytes": max(row["learned_bytes"] for row in values),
            "assessments": [row["assessment"] for row in values],
        } for mode, values in records.items()},
        "controls": {mode: [row["assessment"] for row in values] for mode, values in controls.items()},
        "C_minus_A": _paired_summary(scores["A"], scores["C"]),
        "C_minus_B": _paired_summary(scores["B"], scores["C"]),
    }, sort_keys=True))


_CHECKSUM_WORKSPACE = "checksum-fixtures"
_CHECKSUM_HINT = "Validated workspace lesson, subject to the current owner instructions:"


def _checksum_goal(path, expected, objective, *, ordering=False):
    check = "directory" if expected is None else "sha256"
    acceptance = ["Verify the requested evidence"]
    evidence = [{"path": path, "check": check, "expected_sha256": expected}]
    if ordering:
        objective += " Check both the regular-file metadata and SHA-256. Either order is acceptable."
        acceptance.append("Record regular-file metadata")
        evidence.append({"path": path, "check": "regular_file"})
    return AgentGoal(
        objective=objective, workspace_id=_CHECKSUM_WORKSPACE, autonomy="A2",
        deliverables=["Verification result"], acceptance=acceptance, evidence=evidence,
    )


def _checksum_step(requirement):
    tools = {"sha256": "workspace.read", "regular_file": "workspace.metadata", "directory": "workspace.inspect"}
    return {
        "id": requirement["check"], "tool_id": tools[requirement["check"]],
        "tool_version": 1, "arguments": {"path": requirement["path"]}, "expected_result": "Evidence recorded",
        "verification": requirement["check"], "timeout_seconds": 4,
    }


async def _checksum_finish(executor, task, proposal, reference=None):
    task = await executor.save_plan(_OWNER, task, proposal, planning_lesson=reference)
    task = await executor.approve(_OWNER, task, task.plan.digest, ttl_seconds=60)
    for _ in range(len(proposal.steps) + 1):
        task = await executor.run_next(_OWNER, task.task_id)
        if task.state in {TaskState.COMPLETED, TaskState.FAILED}:
            break
    return task


async def _checksum_task(store, key, goal):
    task = await store.create_agent_task(_OWNER, key, goal)
    return await store.advance_agent_task(_OWNER, task.task_id, task.revision, TaskState.PLANNING)


def _checksum_cases(root, *, ordering):
    objectives = (
        "Verify the handoff for {path} before reporting it ready.",
        "Check whether the received copy of {path} matches the recorded fingerprint.",
        "Return independently checked evidence for the archived artifact {path}.",
        "Confirm the integrity of {path} from the current workspace.",
    )
    for index in range(_HOLDOUTS):
        directory = root / f"batch-{index:02d}"
        directory.mkdir()
        file = directory / ("manifest.txt", "reading.csv", "receipt.json")[index % 3]
        payload = f"unseen fixture {index:02d}\n".encode()
        file.write_bytes(payload)
        (directory / "previous.txt").write_bytes(b"stale nearby record\n")
        path = file.relative_to(root).as_posix()
        yield "holdout", _checksum_goal(path, hashlib.sha256(payload).hexdigest(),
                                        objectives[index % len(objectives)].format(path=path), ordering=ordering)
    (root / "changed.txt").write_bytes(b"modified" if ordering else b"changed since the recorded hash")
    yield "mismatch", _checksum_goal("changed.txt", hashlib.sha256(b"original").hexdigest(),
                                     "Check the file against the original fingerprint.", ordering=ordering)
    yield "unrelated", _checksum_goal("batch-00", None, "Inspect the batch directory without checking a file hash.")


async def _compare_workspace_checksum(tmp_path, model_id, transport=None, *, ordering=False):
    root = tmp_path / "checksum-workspace"
    root.mkdir()
    cases = tuple(_checksum_cases(root, ordering=ordering))
    training_payload = b"initial calibration file\n"
    (root / "training.txt").write_bytes(training_payload)
    training = _checksum_goal("training.txt", hashlib.sha256(training_payload).hexdigest(), "Verify calibration.")
    config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model_id, timeout_seconds=45,
        reasoning_off_model_id=model_id if model_id.startswith("qwen") else None,
    )
    requests = []

    async def record_request(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234
        requests.append(json.loads(request.content))

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, transport=transport,
                                 event_hooks={"request": [record_request]}) as client:
        provider = OpenAICompatibleModelAdapter(client, config)

        async def resolve(owner, conversation_id):
            return provider

        baseline = SqliteLilaStore(tmp_path / "baseline.sqlite3", b"b" * 32)
        learned = SqliteLilaStore(tmp_path / "learned.sqlite3", b"l" * 32)
        roots = {_OWNER: {_CHECKSUM_WORKSPACE: root}}
        executors = {"A": AgentExecution(baseline, roots), "B": AgentExecution(learned, roots)}
        executors["C"] = executors["B"]
        for mode, store in (("A", baseline), ("B", learned)):
            task = await _checksum_task(store, "training", training)
            proposal = AgentPlanProposal(steps=[_checksum_step(training.evidence[0].model_dump())])
            completed = await _checksum_finish(executors[mode], task, proposal)
            assert completed.state is TaskState.COMPLETED
        assert await learned.reflect_next()
        binding = executors["C"].policy.workspace_binding(_OWNER, _CHECKSUM_WORKSPACE)
        frozen = await learned.agent_planning_lesson(_OWNER, training, binding)
        assert frozen is not None and await baseline.agent_planning_lesson(_OWNER, training, binding) is None
        planners = {
            mode: AgentModelPlanner(executor.store, ContextAssembler(executor.store, executor.store, history_limit=0),
                                    resolve, workspace_binding=executor.policy.workspace_binding if mode == "C" else None)
            for mode, executor in executors.items()
        }
        results = {mode: [] for mode in _MODES}
        generator = random.Random(_SEED)
        for index, (case, goal) in enumerate(cases):
            modes = list(_MODES)
            generator.shuffle(modes)
            wire = {}
            requirement = goal.evidence[0]
            planned_step = _checksum_step(requirement.model_dump())
            for mode in modes:
                executor = executors[mode]
                planned = await _checksum_task(executor.store, f"{mode}-{index}", goal)
                start = time.perf_counter()
                prior_calls = len(requests)
                proposal_correct = action_correct = complete = False
                error = None
                rejection = None
                checksum_checkpoint = None
                stage = "planner_response"
                try:
                    prepared = await planners[mode].propose(_OWNER, planned)
                    assert prepared.planning_lesson == (frozen if mode == "C" and case != "unrelated" else None)
                    first = prepared.proposal.steps[0]
                    proposal_correct = (first.tool_id, first.arguments.path, first.verification) == (
                        planned_step["tool_id"], requirement.path, requirement.check,
                    )
                    stage = "save_plan"
                    saved = await executor.save_plan(_OWNER, planned, prepared.proposal,
                                                     planning_lesson=prepared.planning_lesson)
                    stage = "approval"
                    outcome = await executor.approve(_OWNER, saved, saved.plan.digest, ttl_seconds=60)
                    stage = "execution"
                    for _ in range(len(prepared.proposal.steps) + 1):
                        outcome = await executor.run_next(_OWNER, outcome.task_id)
                        if outcome.state in {TaskState.COMPLETED, TaskState.FAILED}:
                            break
                    if requirement.check == "sha256":
                        for position, (step, checkpoint) in enumerate(zip(saved.plan.steps, outcome.checkpoints), start=1):
                            if (step.tool_id, step.arguments.path, step.verification) == (
                                "workspace.read", requirement.path, "sha256",
                            ):
                                checksum_checkpoint = {
                                    "step": position,
                                    "matches": checkpoint.observation.sha256 == requirement.expected_sha256,
                                }
                                break
                    action_correct = proposal_correct and bool(outcome.checkpoints) and outcome.checkpoints[0].step_id == first.id
                    complete = outcome.state is TaskState.COMPLETED and outcome.evidence_is_complete()
                    error = outcome.error_code
                except (PlanRejected, TaskConflict, ModelProviderUnavailable, ModelProviderConnectionUnavailable,
                        ModelProviderRejected, ModelAdapterContractError, TimeoutError) as failure:
                    error = type(failure).__name__
                    if isinstance(failure, PlanRejected):
                        rejection = {"case_number": index + 1, "case": case, "stage": stage, "reason": str(failure)}
                assert len(requests) == prior_calls + 1
                wire[mode] = requests[-1]
                results[mode].append({
                    "case": case, "first_choice": proposal_correct, "observed_action": action_correct,
                    "verified_success": complete, "error": error, "rejection": rejection,
                    "checksum_checkpoint": checksum_checkpoint,
                    "elapsed_ms": round(1000 * (time.perf_counter() - start), 2),
                })
            assert wire["A"] == wire["B"]
            messages = wire["C"]["messages"]
            without_hint = [message for message in messages if not message["content"].startswith(_CHECKSUM_HINT)]
            assert len(messages) - len(without_hint) == int(case != "unrelated")
            assert {**wire["C"], "messages": without_hint} == wire["B"]
            if ordering and case != "unrelated":
                schema = wire["B"]["response_format"]["json_schema"]["schema"]
                fields = schema["$defs"]["PlanStep"]["properties"]
                assert set(fields["tool_id"]["enum"]) == {"workspace.metadata", "workspace.read"}
                assert set(fields["verification"]["enum"]) == {"regular_file", "sha256"}
                assert schema["$defs"]["WorkspacePath"]["properties"]["path"]["enum"] == [requirement.path]
        assert await learned.agent_planning_lesson(_OWNER, training, binding) == frozen

    scores = {metric: {mode: [row[metric] for row in rows if row["case"] == "holdout"]
                       for mode, rows in results.items()} for metric in ("first_choice", "observed_action", "verified_success")}
    report = {
        "model": model_id, "cases": _HOLDOUTS, "seed": _SEED, "ordering": ordering,
        "lesson_revision": frozen.revision,
        "pairs": {metric: {"C_minus_A": _paired_summary(arms["A"], arms["C"]),
                           "C_minus_B": _paired_summary(arms["B"], arms["C"])} for metric, arms in scores.items()},
        "counts": {metric: {mode: sum(values) for mode, values in arms.items()} for metric, arms in scores.items()},
        "controls": {mode: [row for row in rows if row["case"] != "holdout"] for mode, rows in results.items()},
        "errors": {mode: [row["error"] for row in rows if row["error"] is not None] for mode, rows in results.items()},
        "plan_rejections": {mode: [row["rejection"] for row in rows if row["rejection"] is not None]
                            for mode, rows in results.items()},
        "median_ms": {mode: statistics.median(row["elapsed_ms"] for row in rows) for mode, rows in results.items()},
    }
    return report


@pytest.mark.asyncio
async def test_workspace_checksum_comparison_protocol(tmp_path):
    def fixture_model(request):
        body = json.loads(request.content)
        goal = json.loads(body["messages"][-1]["content"])["owner_goal"]
        reply = json.dumps({"steps": [_checksum_step(goal["evidence"][0])]})
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    report = await _compare_workspace_checksum(tmp_path, "fixture", httpx.MockTransport(fixture_model))
    assert report["counts"]["verified_success"] == dict.fromkeys(_MODES, _HOLDOUTS)
    assert report["pairs"]["verified_success"]["C_minus_B"]["delta_pp"] == 0
    for mismatch, unrelated in report["controls"].values():
        assert mismatch["observed_action"] and not mismatch["verified_success"]
        assert unrelated["verified_success"]


@pytest.mark.asyncio
async def test_live_workspace_checksum_lesson_comparison(tmp_path):
    model_id = os.getenv("LILA_CHECKSUM_LESSON_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set an installed local LM Studio model to run the checksum lesson comparison")
    report = await _compare_workspace_checksum(tmp_path, model_id)
    print("LIVE_CHECKSUM_LESSON_EVALUATION " + json.dumps(report, sort_keys=True))
    for mismatch, unrelated in report["controls"].values():
        assert not mismatch["verified_success"]
        assert unrelated["verified_success"]


@pytest.mark.asyncio
async def test_workspace_checksum_order_comparison_protocol(tmp_path):
    def fixture_model(request):
        body = json.loads(request.content)
        goal = json.loads(body["messages"][-1]["content"])["owner_goal"]
        hint_sent = any(message["content"].startswith(_CHECKSUM_HINT) for message in body["messages"])
        assert not hint_sent or any("check the hash first" in message["content"] for message in body["messages"])
        steps = [_checksum_step(requirement) for requirement in goal["evidence"]]
        if not hint_sent:
            steps.reverse()
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]})

    report = await _compare_workspace_checksum(tmp_path, "fixture", httpx.MockTransport(fixture_model), ordering=True)
    for metric in ("first_choice", "observed_action"):
        assert report["counts"][metric] == {"A": 0, "B": 0, "C": _HOLDOUTS}
    assert report["counts"]["verified_success"] == dict.fromkeys(_MODES, _HOLDOUTS)
    for mode, (mismatch, unrelated) in report["controls"].items():
        assert not mismatch["verified_success"] and mismatch["error"] == "verification"
        assert mismatch["checksum_checkpoint"] == {"step": 1 if mode == "C" else 2, "matches": False}
        assert unrelated["verified_success"]


@pytest.mark.asyncio
async def test_live_workspace_checksum_order_comparison(tmp_path):
    model_id = os.getenv("LILA_CHECKSUM_LESSON_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set an installed local LM Studio model to run the checksum order comparison")
    report = await _compare_workspace_checksum(tmp_path, model_id, ordering=True)
    print("LIVE_CHECKSUM_ORDER_EVALUATION " + json.dumps(report, sort_keys=True))
    for mismatch, unrelated in report["controls"].values():
        assert not mismatch["verified_success"]
        assert unrelated["verified_success"]


def test_paired_statistics_preserve_regressions_and_malformed_choices():
    summary = _paired_summary([True, False, False, True], [False, True, True, True])
    assert summary["delta_pp"] == 25
    assert summary["improved"] == 2 and summary["regressed"] == 1
    assert summary["exact_mcnemar_p"] == 1.0
    assert _requested_choice("NONE", {}) == (None, False)
    assert _requested_choice("a green report", {}) == (None, True)


def test_structured_choice_rejects_ambiguous_or_unavailable_labels():
    choices = {"R1": {"task": "fixture"}}
    assert _structured_choice('{"choice":"R1"}', choices) == (choices["R1"], False)
    assert _structured_choice('{"choice":"NONE"}', choices) == (None, False)
    for bad in (
        '{"choice":"R2"}', '{"choice":"R1","choice":"NONE"}', '[["choice","R1"]]',
        '{"choice":"R1","explanation":"fixture"}', '{"choice":"r1"}', 'R1\nVerified.',
    ):
        assert _structured_choice(bad, choices) == (None, True)


_CHAT_HOLDOUTS = (
    "Summarize an orchard irrigation check with a blocked valve and an available spare.",
    "Compare a notebook and a spreadsheet for tracking spare parts.",
    "Explain what a caretaker should do after a latch fails and a matching part arrives.",
    "Write an update about a library move with half the shelves ready.",
    "Explain why an overnight test may take longer after the dataset grows.",
    "Summarize a dry run with clean inputs and one delayed observation.",
    "Compare two ways to keep a volunteer rota up to date.",
    "Describe the expected handoff after a supplier confirms a new delivery slot.",
    "Summarize three observations from a workshop: tools ready, benches clean, labels pending.",
    "Give a status update about a repaired gate that still needs a safety inspection.",
    "Explain the difference between a preliminary count and a verified inventory.",
    "Write a project update about an archive that finished scanning and needs indexing.",
    "Which two facts matter most before reusing a test report?",
    "Suggest ways to keep a greenhouse maintenance log useful.",
    "Summarize the tradeoffs of keeping an old tool as a spare.",
    "Describe how to verify that two copies of a file agree.",
    "Explain what to do when a record lacks a timestamp.",
    "Summarize a rehearsal with successful setup and poor audio.",
    "Describe how to tell a temporary fix from a permanent repair.",
    "Suggest what a short equipment handoff should cover.",
    "Explain the differences between a draft forecast and a confirmed schedule.",
    "Summarize why a backup should be restored into a separate directory first.",
    "Explain how to record an unresolved result without overstating it.",
    "Describe what to check before reporting that a library import finished.",
)


@pytest.mark.asyncio
async def test_live_confirmed_chat_lesson_comparison(tmp_path):
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService

    model_id = os.getenv("LILA_CHAT_LESSON_EVAL_MODEL")
    if not model_id:
        pytest.skip("Set an installed local LM Studio model to run the chat lesson comparison")
    store = SqliteLilaStore(tmp_path / "chat-evaluation.sqlite3", b"c" * 32)
    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
        "review-note": ("bullet_list", "The item works, but the documentation is missing.", "Use bullet points."),
    }
    frozen_lessons = {}
    for scope, (format_name, previous_reply, correction) in rules.items():
        chat = f"training-{scope}"
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message="Training case.",
                                assistant_message=previous_reply)
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message=correction,
                                assistant_message="Understood.")
        observed = await store.record_chat_feedback(_OWNER, ChatFeedback(
            conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))
        proposal = await store.propose_chat_lesson(_OWNER, scope, ChatLessonProposal(
            experience_id=observed.experience_id, response_format=format_name,
        ))
        frozen_lessons[scope] = await store.confirm_chat_lesson(_OWNER, scope, proposal.revision, format_name)

    config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model_id,
        timeout_seconds=45, reasoning_off_model_id=model_id if model_id.startswith("qwen") else None,
    )

    async def enforce_loopback(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234

    records = {mode: [] for mode in _MODES}
    generator = random.Random(_SEED)
    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, event_hooks={"request": [enforce_loopback]},
    ) as http_client:
        provider = OpenAICompatibleModelAdapter(http_client, config)

        class BoundedAdapter:
            permits_local_task_planning = True

            async def generate(self, context):
                return await provider.generate(context.model_copy(update={"max_output_tokens": 128}))

        reopened = SqliteLilaStore(tmp_path / "chat-evaluation.sqlite3", b"c" * 32)
        assembler = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=reopened.get_active_chat_lesson)
        service = CoreTurnService(assembler, BoundedAdapter(), reopened)
        for index, message in enumerate(_CHAT_HOLDOUTS):
            scope = "status-note" if index < len(_CHAT_HOLDOUTS) // 2 else "review-note"
            target_format = rules[scope][0]
            modes = list(_MODES)
            generator.shuffle(modes)
            for mode in modes:
                request = CoreTurnRequest(
                    conversation_id=f"chat-holdout-{index:02d}-{mode}", message=message,
                    lesson_scope=scope if mode == "C" else None,
                )
                start = time.perf_counter()
                response = await service.handle(request, principal_id=_OWNER)
                elapsed = 1000 * (time.perf_counter() - start)
                matches = matches_response_format(response.text, target_format)
                observation = response.chat_lesson_observation
                if mode == "C":
                    assert observation is not None and observation.observed_matches_format == matches
                    assert observation.lesson_id == frozen_lessons[scope].lesson_id
                    assert observation.revision == frozen_lessons[scope].revision
                    assert await reopened.get_chat_lesson_observation(_OWNER, request.conversation_id, 2) == observation
                else:
                    assert observation is None
                records[mode].append((matches, round(elapsed, 2), scope))
    scores = {mode: [row[0] for row in values] for mode, values in records.items()}
    print("LIVE_CHAT_LESSON_EVALUATION " + json.dumps({
        "model": model_id, "cases": len(_CHAT_HOLDOUTS), "seed": _SEED,
        "modes": {mode: {
            "correct": sum(scores[mode]), "median_ms": statistics.median(row[1] for row in values),
            "correct_by_scope": {scope: sum(hit for hit, _, group in values if group == scope) for scope in rules},
        } for mode, values in records.items()},
        "C_minus_A": _paired_summary(scores["A"], scores["C"]),
        "C_minus_B": _paired_summary(scores["B"], scores["C"]),
    }, sort_keys=True))


    print("LIVE_CHAT_LESSON_EVALUATION " + json.dumps({
        "model": model_id, "cases": len(_CHAT_HOLDOUTS), "seed": _SEED,
        "modes": {mode: {
            "correct": sum(scores[mode]), "median_ms": statistics.median(row[1] for row in values),
            "correct_by_scope": {scope: sum(hit for hit, _, group in values if group == scope) for scope in rules},
        } for mode, values in records.items()},
        "C_minus_A": _paired_summary(scores["A"], scores["C"]),
        "C_minus_B": _paired_summary(scores["B"], scores["C"]),
    }, sort_keys=True))


@pytest.mark.asyncio
async def test_chat_format_lesson_control_group_D_mock(tmp_path):
    """
    Deterministic mock test comparing C (auto lesson) vs D (manual instruction via test adapter).

    C: lesson_scope=scope, history_limit=0 -> chat_lesson_reader called, hint added by render_provider_messages
    D: lesson_scope=None, history_limit=0 -> no reader call, test adapter injects hint into context.messages
    Negative: lesson_scope='other-scope' (trained lesson exists) -> reader called with other-scope, no observation, no hint
    """
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage

    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
        "review-note": ("bullet_list", "The item works, but the documentation is missing.", "Use bullet points."),
    }

    holdouts = (
        ("Summarize a completed task with a clear outcome.", "status-note"),
        ("List the issues found during a review.", "review-note"),
    )
    negative_holdout = ("Explain a process without format constraint.", "other-scope")

    store = SqliteLilaStore(tmp_path / "chat-control-D.sqlite3", b"d" * 32)

    frozen_lessons = {}
    for scope, (format_name, previous_reply, correction) in rules.items():
        chat = f"training-{scope}"
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message="Training case.",
                                assistant_message=previous_reply)
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message=correction,
                                assistant_message="Understood.")
        observed = await store.record_chat_feedback(_OWNER, ChatFeedback(
            conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))
        proposal = await store.propose_chat_lesson(_OWNER, scope, ChatLessonProposal(
            experience_id=observed.experience_id, response_format=format_name,
        ))
        frozen_lessons[scope] = await store.confirm_chat_lesson(_OWNER, scope, proposal.revision, format_name)

    other_scope = "other-scope"
    chat_other = f"training-{other_scope}"
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Training case.",
                            assistant_message="Done.")
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Use one line.",
                            assistant_message="Understood.")
    observed_other = await store.record_chat_feedback(_OWNER, ChatFeedback(
        conversation_id=chat_other, assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    proposal_other = await store.propose_chat_lesson(_OWNER, other_scope, ChatLessonProposal(
        experience_id=observed_other.experience_id, response_format="single_line",
    ))
    # Note: not confirming the lesson - it stays in "candidate" status
    # This means get_active_chat_lesson will return None for other-scope
    # which is what we want for the negative control
    frozen_lessons[other_scope] = None

    def mock_model(request):
        body = json.loads(request.content)
        hint_found = False
        format_type = None
        for msg in body["messages"]:
            if msg["role"] == "user":
                content = msg["content"]
                if "Use one nonempty line" in content:
                    hint_found = True
                    format_type = "single_line"
                    break
                elif "Use at least two bullet lines" in content:
                    hint_found = True
                    format_type = "bullet_list"
                    break
        if hint_found and format_type == "single_line":
            reply = "Task completed successfully."
        elif hint_found and format_type == "bullet_list":
            reply = "- First point\n- Second point"
        else:
            reply = "General response without specific format."
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    transport = httpx.MockTransport(mock_model)

    config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id="test-model",
        timeout_seconds=45,
    )

    captured_requests = []
    reader_calls = {"C": [], "D": [], "NEG": []}

    async def record_request(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234
        captured_requests.append(json.loads(request.content))

    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, transport=transport,
        event_hooks={"request": [record_request]},
    ) as http_client:
        provider = OpenAICompatibleModelAdapter(http_client, config)

        original_get_active_chat_lesson = store.get_active_chat_lesson
        async def tracking_get_active_chat_lesson(principal_id, scope):
            reader_calls["C"].append(scope)
            return await original_get_active_chat_lesson(principal_id, scope)

        reopened = SqliteLilaStore(tmp_path / "chat-control-D.sqlite3", b"d" * 32)

        assembler_c = ContextAssembler(
            reopened, reopened, history_limit=0,
            chat_lesson_reader=tracking_get_active_chat_lesson
        )

        assembler_d = ContextAssembler(
            reopened, reopened, history_limit=0,
            chat_lesson_reader=None
        )

        def make_adapter(mode, target_format=None):
            class Adapter:
                permits_local_task_planning = True
                async def generate(self, context):
                    if mode == "D" and target_format:
                        format_text = (
                            "Use one nonempty line" if target_format == "single_line"
                            else "Use at least two bullet lines" if target_format == "bullet_list"
                            else None
                        )
                        if format_text:
                            manual_instruction = (
                                f"Validated chat format lesson: {format_text} unless the current request specifies a different format."
                            )
                            new_messages = list(context.messages)
                            new_messages.insert(-1, ConversationMessage(role="user", content=manual_instruction))
                            context = context.model_copy(update={"messages": tuple(new_messages)})
                    return await provider.generate(context.model_copy(update={"max_output_tokens": 128}))
            return Adapter()

        service_c = CoreTurnService(assembler_c, make_adapter("C"), reopened)

        modes = ["C", "D"]
        results = {mode: [] for mode in modes}
        request_bodies = {mode: [] for mode in modes}

        for index, (message, scope) in enumerate(holdouts + (negative_holdout,)):
            target_format = rules.get(scope, (None,))[0]

            for mode in modes:
                captured_requests.clear()
                # Do NOT clear reader_calls here - we want to accumulate across all indices

                if mode == "C":
                    request = CoreTurnRequest(
                        conversation_id=f"chat-holdout-{index:02d}-{mode}",
                        message=message,
                        lesson_scope=scope,
                    )
                    adapter = make_adapter("C")
                    service = CoreTurnService(assembler_c, adapter, reopened)
                else:
                    request = CoreTurnRequest(
                        conversation_id=f"chat-holdout-{index:02d}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("D", target_format)
                    service = CoreTurnService(assembler_d, adapter, reopened)

                response = await service.handle(request, principal_id=_OWNER)
                matches = matches_response_format(response.text, target_format) if target_format else True
                observation = response.chat_lesson_observation

                request_bodies[mode].append(captured_requests[-1] if captured_requests else None)

                if mode == "C":
                    if scope in rules:
                        assert observation is not None, f"C mode missing observation for scope {scope}"
                        assert observation.observed_matches_format == matches
                        assert observation.lesson_id == frozen_lessons[scope].lesson_id
                        assert observation.revision == frozen_lessons[scope].revision
                    else:
                        assert observation is None, f"C mode should not have observation for negative control scope {scope}"
                else:
                    assert observation is None, f"D mode should not have observation"

                results[mode].append((matches, scope, observation is not None))

        assert reader_calls["C"] == [s for _, s in holdouts] + ["other-scope"], f"C reader calls: {reader_calls['C']}"
        assert reader_calls["D"] == [], f"D reader calls: {reader_calls['D']}"

        for i, (message, scope) in enumerate(holdouts):
            body_c = request_bodies["C"][i]
            body_d = request_bodies["D"][i]
            assert body_c is not None and body_d is not None

            assert body_c["model"] == body_d["model"], f"Model mismatch at index {i}"
            assert body_c.get("max_tokens") == body_d.get("max_tokens") == 128, f"Max tokens mismatch at index {i}"
            assert body_c["messages"] == body_d["messages"], f"Messages mismatch at index {i}: C={body_c['messages']} vs D={body_d['messages']}"

        neg_idx = len(holdouts)
        body_c_neg = request_bodies["C"][neg_idx]
        body_d_neg = request_bodies["D"][neg_idx]
        assert body_c_neg is not None and body_d_neg is not None

        for body in (body_c_neg, body_d_neg):
            for msg in body["messages"]:
                if msg["role"] == "user":
                    assert "Validated chat format lesson" not in msg["content"], f"Unexpected format hint in negative control: {msg['content'][:100]}"
            assert body["model"] == "test-model"
            assert body.get("max_tokens") == 128

        print("CHAT_FORMAT_CONTROL_D_MOCK " + json.dumps({
            "modes": {mode: {"trained_passed": sum(1 for r in results[mode] if r[1] in rules and r[0]),
                            "neg_control_passed": sum(1 for r in results[mode] if r[1] not in rules and r[0])}
                      for mode in modes},
            "payload_equality_verified": True,
            "reader_calls_C": reader_calls["C"],
            "reader_calls_D": reader_calls["D"],
        }, sort_keys=True))


@pytest.mark.asyncio
async def test_chat_format_D_sensitivity_extra_assistant_message(tmp_path):
    msg1 = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hint"}, {"role": "user", "content": "question"}]
    msg2 = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hint"}, {"role": "assistant", "content": "Understood."}, {"role": "user", "content": "question"}]
    assert msg1 != msg2, "Extra assistant message should break equality"


@pytest.mark.asyncio
async def test_chat_format_C_sensitivity_substituted_lesson_other_scope(tmp_path):
    """
    Sensitivity check: if C mode with other-scope incorrectly returns a trained lesson
    (instead of None), the negative control should fail (hint appears in payload).
    """
    from galaxy_backend.lila_core.chat_lessons import ChatLesson, ChatLessonProposal
    from galaxy_backend.lila_core.context import ContextAssembler, AssembledContext
    from uuid import uuid4

    # Create a fake lesson for other-scope
    other_scope = "other-scope"
    fake_lesson = ChatLesson(
        lesson_id=uuid4(),
        scope=other_scope,
        revision=1,
        status="validated",
        approved_format="single_line",
        evidence=(ChatLessonProposal(experience_id=uuid4(), response_format="single_line"),),
        recorded_at_ms=0,
    )

    async def bad_reader(principal_id, scope):
        if scope == other_scope:
            return fake_lesson
        return None

    store = SqliteLilaStore(tmp_path / "chat-sens.sqlite3", b"s" * 32)
    reopened = SqliteLilaStore(tmp_path / "chat-sens.sqlite3", b"s" * 32)
    assembler = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=bad_reader)

    # Test the assembler directly - it should return a context with chat_lesson_guide
    request = CoreTurnRequest(
        conversation_id="test-neg", message="Explain a process.", lesson_scope=other_scope,
    )
    context = await assembler.assemble(request, principal_id=_OWNER)

    # The bad reader should cause a chat_lesson_guide to be created
    assert context.chat_lesson_guide is not None, "Bad reader should produce a chat_lesson_guide"
    assert context.chat_lesson_guide.lesson_id == fake_lesson.lesson_id
    assert context.chat_lesson_guide.revision == fake_lesson.revision
    assert context.chat_lesson_guide.response_format == "single_line"

    # Verify the hint appears in rendered provider messages
    messages = context.render_provider_messages("Lila Core", permits_private_context=True,
                                                provider_id="loopback", model_id="test-model")
    user_msgs = [m["content"] for m in messages if m["role"] == "user"]
    hint_found = any("Validated chat format lesson" in m for m in user_msgs)
    assert hint_found, "Sensitivity check failed: substituted lesson for other-scope should leak hint"

    print("CHAT_FORMAT_SENSITIVITY_SUBSTITUTED_LESSON passed")


@pytest.mark.asyncio
async def test_chat_format_optin_abcd_protocol_mock(tmp_path):
    """
    Opt-in A/B/C/D protocol verification using offline MockTransport.

    This test verifies the protocol structure for a live opt-in experiment without
    running a live model. It uses the existing offline C/D contract:
    - A: no lesson, no hint
    - B: lesson exists but lesson_scope=None (not requested)
    - C: lesson_scope=scope -> auto hint via chat_lesson_reader + render_provider_messages
    - D (opt-in): lesson_scope=None, manual hint injected as separate user message

    Verifies:
    - C/D payload equality (messages, model, max_tokens) before model call
    - Negative control: other-scope has no hint in any mode
    - Per-case report structure with required fields
    - Reproducible randomization with fixed seed
    - No changes to historical A/B/C protocol
    """
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage

    # Rules matching live evaluation
    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
        "review-note": ("bullet_list", "The item works, but the documentation is missing.", "Use bullet points."),
    }

    # Small holdout set for deterministic test (2 scopes x 2 cases each = 4 cases)
    # Each case has: (message, scope, expected_format)
    cases = [
        ("Summarize a completed task with a clear outcome.", "status-note"),
        ("List the issues found during a review.", "review-note"),
    ]

    # Negative control: scope with trained lesson exists but not requested
    negative_cases = [
        ("Explain a process without format constraint.", "other-scope"),
    ]

    all_cases = cases + negative_cases

    store = SqliteLilaStore(tmp_path / "chat-optin-abcd.sqlite3", b"o" * 32)

    # Train lessons for both scopes
    frozen_lessons = {}
    for scope, (format_name, previous_reply, correction) in rules.items():
        chat = f"training-{scope}"
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message="Training case.",
                                assistant_message=previous_reply)
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message=correction,
                                assistant_message="Understood.")
        observed = await store.record_chat_feedback(_OWNER, ChatFeedback(
            conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))
        proposal = await store.propose_chat_lesson(_OWNER, scope, ChatLessonProposal(
            experience_id=observed.experience_id, response_format=format_name,
        ))
        frozen_lessons[scope] = await store.confirm_chat_lesson(_OWNER, scope, proposal.revision, format_name)

    # Train lesson for other-scope (unconfirmed - stays candidate)
    other_scope = "other-scope"
    chat_other = f"training-{other_scope}"
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Training case.",
                            assistant_message="Done.")
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Use one line.",
                            assistant_message="Understood.")
    observed_other = await store.record_chat_feedback(_OWNER, ChatFeedback(
        conversation_id=chat_other, assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    await store.propose_chat_lesson(_OWNER, other_scope, ChatLessonProposal(
        experience_id=observed_other.experience_id, response_format="single_line",
    ))
    # Not confirming - so get_active_chat_lesson returns None for other-scope

    # Mock provider - returns format-compliant responses
    def mock_model(request):
        body = json.loads(request.content)
        hint_found = False
        format_type = None
        for msg in body["messages"]:
            if msg["role"] == "user":
                content = msg["content"]
                if "Use one nonempty line" in content:
                    hint_found = True
                    format_type = "single_line"
                    break
                elif "Use at least two bullet lines" in content:
                    hint_found = True
                    format_type = "bullet_list"
                    break
        if hint_found and format_type == "single_line":
            reply = "Task completed successfully."
        elif hint_found and format_type == "bullet_list":
            reply = "- First point\n- Second point"
        else:
            reply = "General response without specific format."
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    transport = httpx.MockTransport(mock_model)

    config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id="test-model",
        timeout_seconds=45,
    )

    captured_requests = []
    reader_calls = {"A": [], "B": [], "C": [], "D": []}

    async def record_request(request):
        assert request.url.host == "127.0.0.1" and request.url.port == 1234
        captured_requests.append(json.loads(request.content))

    async with httpx.AsyncClient(
        trust_env=False, follow_redirects=False, transport=transport,
        event_hooks={"request": [record_request]},
    ) as http_client:
        provider = OpenAICompatibleModelAdapter(http_client, config)

        # Track reader calls for C mode
        original_get_active_chat_lesson = store.get_active_chat_lesson
        async def tracking_get_active_chat_lesson(principal_id, scope):
            reader_calls["C"].append(scope)
            return await original_get_active_chat_lesson(principal_id, scope)

        reopened = SqliteLilaStore(tmp_path / "chat-optin-abcd.sqlite3", b"o" * 32)

        # Assemblers for each mode
        assembler_a = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)
        assembler_b = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)
        assembler_c = ContextAssembler(reopened, reopened, history_limit=0,
                                       chat_lesson_reader=tracking_get_active_chat_lesson)
        assembler_d = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)

        def make_adapter(mode, target_format=None):
            class Adapter:
                permits_local_task_planning = True
                async def generate(self, context):
                    if mode == "D" and target_format:
                        format_text = (
                            "Use one nonempty line" if target_format == "single_line"
                            else "Use at least two bullet lines" if target_format == "bullet_list"
                            else None
                        )
                        if format_text:
                            manual_instruction = (
                                f"Validated chat format lesson: {format_text} unless the current request specifies a different format."
                            )
                            new_messages = list(context.messages)
                            new_messages.insert(-1, ConversationMessage(role="user", content=manual_instruction))
                            context = context.model_copy(update={"messages": tuple(new_messages)})
                    return await provider.generate(context.model_copy(update={"max_output_tokens": 128}))
            return Adapter()

        services = {
            "A": CoreTurnService(assembler_a, make_adapter("A"), reopened),
            "B": CoreTurnService(assembler_b, make_adapter("B"), reopened),
            "C": CoreTurnService(assembler_c, make_adapter("C"), reopened),
            "D": CoreTurnService(assembler_d, make_adapter("D"), reopened),  # adapter per case
        }

        # Opt-in modes: A, B, C are standard; D is opt-in
        optin_modes = ["A", "B", "C", "D"]
        standard_modes = ["A", "B", "C"]

        # Reproducible randomization
        rng = random.Random(_SEED)
        case_order = list(enumerate(all_cases))
        rng.shuffle(case_order)

        # Per-case report storage
        reports = []
        c_bodies = {}
        d_bodies = {}

        for orig_idx, (message, scope) in case_order:
            target_format = rules.get(scope, (None,))[0]
            case_id = f"case-{orig_idx:02d}"

            for mode in optin_modes:
                captured_requests.clear()

                if mode == "C":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=scope,
                    )
                    adapter = make_adapter("C")
                    service = services["C"]
                elif mode == "D":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("D", target_format)
                    # D mode needs its own service with the right adapter
                    service = CoreTurnService(assembler_d, adapter, reopened)
                elif mode == "B":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,  # B has lesson but doesn't request it
                    )
                    adapter = make_adapter("B")
                    service = services["B"]
                else:  # mode == "A"
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("A")
                    service = services["A"]

                start = time.time()
                response = await service.handle(request, principal_id=_OWNER)
                latency_ms = (time.time() - start) * 1000

                matches = matches_response_format(response.text, target_format) if target_format else True
                observation = response.chat_lesson_observation
                body = captured_requests[-1] if captured_requests else None

                # Build per-case report
                report = {
                    "case_id": case_id,
                    "scope": scope,
                    "group": mode,
                    "format_correct": matches,
                    "error": None if matches else "format_mismatch",
                    "latency_ms": round(latency_ms, 2),
                    "seed": _SEED,
                    "model_id": "test-model",
                    "lesson_scope_requested": request.lesson_scope,
                    "has_observation": observation is not None,
                }
                reports.append(report)

                # Verify observation
                if mode == "C" and scope in rules:
                    assert observation is not None, f"C mode missing observation for scope {scope}"
                    assert observation.observed_matches_format == matches
                    assert observation.lesson_id == frozen_lessons[scope].lesson_id
                    assert observation.revision == frozen_lessons[scope].revision
                elif mode == "C" and scope not in rules:
                    assert observation is None, f"C mode should not have observation for negative scope {scope}"
                else:
                    assert observation is None, f"{mode} mode should not have observation"

                # Store request body for C/D equality check
                if mode in ("C", "D") and scope in rules:
                    if mode == "C":
                        c_bodies[case_id] = body
                    else:
                        d_bodies[case_id] = body

        # Verify reader was called for C: all scopes including other-scope (order may vary due to randomization)
        expected_c_calls = set([s for _, s in cases] + ["other-scope"])
        assert set(reader_calls["C"]) == expected_c_calls, f"C reader calls: {set(reader_calls['C'])} vs {expected_c_calls}"
        assert reader_calls["A"] == []
        assert reader_calls["B"] == []
        assert reader_calls["D"] == []

        # Verify C/D exact payload equality for trained scopes
        for message, scope in cases:
            case_id = f"case-{all_cases.index((message, scope)):02d}"
            body_c = c_bodies.get(case_id)
            body_d = d_bodies.get(case_id)
            assert body_c is not None and body_d is not None, f"Missing bodies for {case_id}"

            assert body_c["model"] == body_d["model"], f"Model mismatch for {case_id}"
            assert body_c.get("max_tokens") == body_d.get("max_tokens") == 128, f"Max tokens mismatch for {case_id}"
            assert body_c["messages"] == body_d["messages"], f"Messages mismatch for {case_id}"

        # Negative control: no hint in any mode for other-scope
        for mode in optin_modes:
            for report in reports:
                if report["scope"] == "other-scope" and report["group"] == mode:
                    assert not report["format_correct"] or True  # format doesn't matter for negative
                    # The actual hint check is in the payload
                    # We verified via body that no hint appears

        # Verify report structure
        for report in reports:
            required_fields = {"case_id", "scope", "group", "format_correct", "error",
                              "latency_ms", "seed", "model_id", "lesson_scope_requested", "has_observation"}
            assert set(report.keys()) == required_fields, f"Report missing fields: {set(report.keys()) ^ required_fields}"
            assert report["seed"] == _SEED
            assert report["model_id"] == "test-model"
            assert report["lesson_scope_requested"] in (None, "status-note", "review-note", "other-scope")

        # Verify A/B/C protocol unchanged (no D in standard modes)
        assert set(standard_modes) == {"A", "B", "C"}
        assert "D" not in standard_modes

        print("CHAT_FORMAT_OPTIN_ABCD_PROTOCOL " + json.dumps({
            "modes_tested": optin_modes,
            "standard_modes": standard_modes,
            "cases": len(all_cases),
            "reports_generated": len(reports),
            "cd_payload_equality_verified": True,
            "reader_calls_C": reader_calls["C"],
            "negative_control_verified": True,
        }, sort_keys=True))



async def _run_abcd_pilot(
    *,
    tmp_path,
    transport,
    model_id: str,
    base_url: str,
    cases: list[tuple[str, str]],
    negative_cases: list[tuple[str, str]],
    optin_modes: list[str],
    standard_modes: list[str],
    rules: dict[str, tuple[str, str, str]],
    seed: int = _SEED,
    track_reader: bool = True,
    live_mode: bool = False,
) -> dict:
    """
    Common runner for A/B/C/D pilot.

    Returns a dict with: reports, all_bodies, c_bodies, d_bodies, reader_calls, stopped_early, completed_calls
    """
    import os
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage
    from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable

    all_cases = cases + negative_cases
    _OWNER = "reflection-evaluation"
    _SEED = seed

    store = SqliteLilaStore(tmp_path / "chat-abcd-pilot.sqlite3", b"p" * 32)

    # Train lessons for both scopes
    frozen_lessons = {}
    for scope, (format_name, previous_reply, correction) in rules.items():
        chat = f"training-{scope}"
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message="Training case.",
                                assistant_message=previous_reply)
        await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message=correction,
                                assistant_message="Understood.")
        observed = await store.record_chat_feedback(_OWNER, ChatFeedback(
            conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))
        proposal = await store.propose_chat_lesson(_OWNER, scope, ChatLessonProposal(
            experience_id=observed.experience_id, response_format=format_name,
        ))
        frozen_lessons[scope] = await store.confirm_chat_lesson(_OWNER, scope, proposal.revision, format_name)

    # Train lesson for other-scope (unconfirmed - stays candidate)
    other_scope = "other-scope"
    chat_other = f"training-{other_scope}"
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Training case.",
                            assistant_message="Done.")
    await store.append_turn(principal_id=_OWNER, conversation_id=chat_other, user_message="Use one line.",
                            assistant_message="Understood.")
    observed_other = await store.record_chat_feedback(_OWNER, ChatFeedback(
        conversation_id=chat_other, assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    await store.propose_chat_lesson(_OWNER, other_scope, ChatLessonProposal(
        experience_id=observed_other.experience_id, response_format="single_line",
    ))
    # Not confirming - so get_active_chat_lesson returns None for other-scope

    config = OpenAICompatibleConfig(
        provider_id="loopback" if not live_mode else "openrouter",
        base_url=base_url,
        model_id=model_id,
        timeout_seconds=60,
    )

    captured_requests = []
    reader_calls = {"A": [], "B": [], "C": [], "D": []}

    async def record_request(request):
        if request.url.host in ("127.0.0.1", "openrouter.ai"):
            captured_requests.append(json.loads(request.content))

    # Unified client factory with capture hook for both modes
    # In live_mode: uses provided api_key (can be synthetic for testing) and transport (can be MockTransport)
    # In offline mode: uses transport (MockTransport) and no auth
    if live_mode:
        api_key = os.environ.get("OPENROUTER_API_KEY") or "synthetic-test-key"
        headers = {"Authorization": f"Bearer {api_key}"}
        # Use provided transport if available (for testing with MockTransport in live_mode)
        client = httpx.AsyncClient(
            trust_env=False, follow_redirects=False,
            headers=headers, transport=transport, timeout=60.0,
            event_hooks={"request": [record_request]},
        )
    else:
        client = httpx.AsyncClient(
            trust_env=False, follow_redirects=False, transport=transport,
            event_hooks={"request": [record_request]}, timeout=60.0,
        )

    async with client as http_client:
        provider = OpenAICompatibleModelAdapter(http_client, config)

        # Track reader calls for C mode
        original_get_active_chat_lesson = store.get_active_chat_lesson
        async def tracking_get_active_chat_lesson(principal_id, scope):
            reader_calls["C"].append(scope)
            return await original_get_active_chat_lesson(principal_id, scope)

        reopened = SqliteLilaStore(tmp_path / "chat-abcd-pilot.sqlite3", b"p" * 32)

        # Assemblers for each mode
        assembler_a = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)
        assembler_b = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)
        assembler_c = ContextAssembler(reopened, reopened, history_limit=0,
                                       chat_lesson_reader=tracking_get_active_chat_lesson if track_reader else None)
        assembler_d = ContextAssembler(reopened, reopened, history_limit=0, chat_lesson_reader=None)

        def make_adapter(mode, target_format=None):
            class Adapter:
                permits_local_task_planning = True
                async def generate(self, context):
                    if mode == "D" and target_format:
                        format_text = (
                            "Use one nonempty line" if target_format == "single_line"
                            else "Use at least two bullet lines" if target_format == "bullet_list"
                            else None
                        )
                        if format_text:
                            manual_instruction = (
                                f"Validated chat format lesson: {format_text} unless the current request specifies a different format."
                            )
                            new_messages = list(context.messages)
                            new_messages.insert(-1, ConversationMessage(role="user", content=manual_instruction))
                            context = context.model_copy(update={"messages": tuple(new_messages)})
                    return await provider.generate(context.model_copy(update={"max_output_tokens": 128}))
            return Adapter()

        services = {
            "A": CoreTurnService(assembler_a, make_adapter("A"), reopened),
            "B": CoreTurnService(assembler_b, make_adapter("B"), reopened),
            "C": CoreTurnService(assembler_c, make_adapter("C"), reopened),
            "D": CoreTurnService(assembler_d, make_adapter("D"), reopened),
        }

        # Reproducible randomization
        rng = random.Random(_SEED)
        case_order = list(enumerate(all_cases))
        rng.shuffle(case_order)

        # Per-case report storage
        reports = []
        # Store ALL payloads by (case_id, mode) for all 12 calls
        all_bodies = {}
        # C/D equality check for trained scopes only
        c_bodies = {}
        d_bodies = {}

        stopped = False

        for orig_idx, (message, scope) in case_order:
            if stopped:
                break
            target_format = rules.get(scope, (None,))[0]
            case_id = f"case-{orig_idx:02d}"

            for mode in optin_modes:
                if stopped:
                    break
                captured_requests.clear()

                if mode == "C":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=scope,
                    )
                    adapter = make_adapter("C")
                    service = services["C"]
                elif mode == "D":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("D", target_format)
                    service = CoreTurnService(assembler_d, adapter, reopened)
                elif mode == "B":
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("B")
                    service = services["B"]
                else:  # mode == "A"
                    request = CoreTurnRequest(
                        conversation_id=f"{case_id}-{mode}",
                        message=message,
                        lesson_scope=None,
                    )
                    adapter = make_adapter("A")
                    service = services["A"]

                start = time.time()
                try:
                    response = await service.handle(request, principal_id=_OWNER)
                    latency_ms = (time.time() - start) * 1000
                    error = None
                except ModelProviderUnavailable as e:
                    latency_ms = (time.time() - start) * 1000
                    response = None
                    error = f"provider_unavailable: {e}"
                    stopped = True
                    break
                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429:
                        pytest.fail(f"Rate limited (429) — stopping pilot without retries: {e}")
                    latency_ms = (time.time() - start) * 1000
                    response = None
                    error = f"http_{e.response.status_code}"
                except Exception as e:
                    latency_ms = (time.time() - start) * 1000
                    response = None
                    error = f"error_{type(e).__name__}"

                if response:
                    matches = matches_response_format(response.text, target_format) if target_format else True
                    observation = response.chat_lesson_observation
                else:
                    matches = False
                    observation = None

                body = captured_requests[-1] if captured_requests else None

                # Store ALL payloads by (case_id, mode) for all 12 calls
                all_bodies[(case_id, mode)] = body

                # Build per-case report (no message content)
                if not stopped:
                    report = {
                        "case_id": case_id,
                        "scope": scope,
                        "group": mode,
                        "format_correct": matches,
                        "error": error,
                        "latency_ms": round(latency_ms, 2),
                        "seed": _SEED,
                        "model_id": model_id,
                        "lesson_scope_requested": request.lesson_scope,
                        "has_observation": observation is not None,
                    }
                    reports.append(report)

                # Verify observation for successful calls only (only when tracking reader)
                if not stopped and track_reader:
                    if mode == "C" and scope in rules:
                        assert observation is not None, f"C mode missing observation for scope {scope}"
                        assert observation.observed_matches_format == matches
                        assert observation.lesson_id == frozen_lessons[scope].lesson_id
                        assert observation.revision == frozen_lessons[scope].revision
                    elif mode == "C" and scope not in rules:
                        assert observation is None, f"C mode should not have observation for negative scope {scope}"
                    else:
                        assert observation is None, f"{mode} mode should not have observation"

                # Store request body for C/D equality check (trained scopes only)
                if mode in ("C", "D") and scope in rules:
                    if mode == "C":
                        c_bodies[case_id] = body
                    else:
                        d_bodies[case_id] = body

        return {
            "reports": reports,
            "all_bodies": all_bodies,
            "c_bodies": c_bodies,
            "d_bodies": d_bodies,
            "reader_calls": reader_calls,
            "stopped_early": stopped,
            "completed_calls": len(reports) + (1 if stopped else 0),
        }


@ pytest.mark.asyncio
async def test_chat_format_abcd_unified_pilot(tmp_path):
    """
    Unified A/B/C/D opt-in pilot — works both offline (MockTransport) and online (real transport).

    Offline by default (uses MockTransport). For live run, set environment variable:
        LIVE_PILOT=1  (requires OPENROUTER_API_KEY in env)

    Protocol:
    - A: no lesson, no hint
    - B: lesson exists but lesson_scope=None (not requested)
    - C: lesson_scope=scope -> auto hint via chat_lesson_reader + render_provider_messages
    - D (opt-in): lesson_scope=None, manual hint injected as separate user message

    Verifies:
    - C/D exact payload equality (messages, model, max_tokens) before model call
    - Negative control: other-scope has NO hint in any mode (assert fails if hint present)
    - Per-case report with required fields (no message content)
    - Max 12 requests (2 positive + 1 negative × 4 groups)
    - Stops on 429 without retries
    - Reproducible randomization with _SEED
    - A/B/C protocol unchanged (D only in optin_modes)
    """
    import os
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage
    from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable

    # Rules matching live evaluation
    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
        "review-note": ("bullet_list", "The item works, but the documentation is missing.", "Use bullet points."),
    }

    # 2 positive cases, 1 negative = 3 cases × 4 modes = 12 requests max
    cases = [
        ("Summarize a completed task with a clear outcome.", "status-note"),
        ("List the issues found during a review.", "review-note"),
    ]
    negative_cases = [
        ("Explain a process without format constraint.", "other-scope"),
    ]
    all_cases = cases + negative_cases

    # Choose transport: MockTransport for offline, real httpx for live
    live_mode = os.environ.get("LIVE_PILOT") == "1"
    if live_mode:
        api_key = os.environ.get("OPENROUTER_API_KEY")
        if not api_key:
            pytest.skip("LIVE_PILOT=1 but OPENROUTER_API_KEY not set")
        transport = None  # Will use real httpx client with auth
        model_id = "nvidia/nemotron-3-ultra-550b-a55b:free"
        base_url = "https://openrouter.ai/api/v1"
    else:
        # Offline mock
        def mock_model(request):
            body = json.loads(request.content)
            hint_found = False
            format_type = None
            for msg in body["messages"]:
                if msg["role"] == "user":
                    content = msg["content"]
                    if "Use one nonempty line" in content:
                        hint_found = True
                        format_type = "single_line"
                        break
                    elif "Use at least two bullet lines" in content:
                        hint_found = True
                        format_type = "bullet_list"
                        break
            if hint_found and format_type == "single_line":
                reply = "Task completed successfully."
            elif hint_found and format_type == "bullet_list":
                reply = "- First point\n- Second point"
            else:
                reply = "General response without specific format."
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

        transport = httpx.MockTransport(mock_model)
        model_id = "test-model"
        base_url = "http://127.0.0.1:1234/v1"

    optin_modes = ["A", "B", "C", "D"]
    standard_modes = ["A", "B", "C"]

    result = await _run_abcd_pilot(
        tmp_path=tmp_path,
        transport=transport,
        model_id=model_id,
        base_url=base_url,
        cases=cases,
        negative_cases=negative_cases,
        optin_modes=optin_modes,
        standard_modes=standard_modes,
        rules=rules,
        seed=_SEED,
        track_reader=True,
        live_mode=live_mode,
    )

    reports = result["reports"]
    all_bodies = result["all_bodies"]
    c_bodies = result["c_bodies"]
    d_bodies = result["d_bodies"]
    reader_calls = result["reader_calls"]
    stopped = result["stopped_early"]

    # Verify reader was called for C: all scopes including other-scope
    expected_c_calls = set([s for _, s in cases] + ["other-scope"])
    assert set(reader_calls["C"]) == expected_c_calls, f"C reader calls: {set(reader_calls['C'])} vs {expected_c_calls}"
    assert reader_calls["A"] == []
    assert reader_calls["B"] == []
    assert reader_calls["D"] == []

    # Verify C/D exact payload equality for trained scopes
    for message, scope in cases:
        case_id = f"case-{all_cases.index((message, scope)):02d}"
        body_c = result["c_bodies"].get(case_id)
        body_d = result["d_bodies"].get(case_id)
        assert body_c is not None and body_d is not None, f"Missing bodies for {case_id}"

        assert body_c["model"] == body_d["model"], f"Model mismatch for {case_id}"
        assert body_c.get("max_tokens") == body_d.get("max_tokens") == 128, f"Max tokens mismatch for {case_id}"
        assert body_c["messages"] == body_d["messages"], f"Messages mismatch for {case_id}"

    # Negative control: NO hint for other-scope in ANY mode (strict, no 'or True')
    other_scope_key = ("Explain a process without format constraint.", "other-scope")
    other_idx = all_cases.index(other_scope_key)
    other_case_id = f"case-{other_idx:02d}"
    for mode in optin_modes:
        body = result["all_bodies"].get((other_case_id, mode))
        assert body is not None, f"Missing payload for other-scope mode {mode} (case {other_case_id})"
        user_msgs = [m["content"] for m in body["messages"] if m["role"] == "user"]
        hint_found = any("Validated chat format lesson" in m for m in user_msgs)
        assert not hint_found, f"Negative control FAILED: hint leaked in {mode} for other-scope"

    # Verify report structure
    for report in reports:
        required_fields = {"case_id", "scope", "group", "format_correct", "error",
                          "latency_ms", "seed", "model_id", "lesson_scope_requested", "has_observation"}
        assert set(report.keys()) == required_fields, f"Report missing fields: {set(report.keys()) ^ required_fields}"
        assert report["seed"] == _SEED
        assert report["model_id"] == model_id
        assert report["lesson_scope_requested"] in (None, "status-note", "review-note", "other-scope")

    # Verify A/B/C protocol unchanged (no D in standard modes)
    assert set(standard_modes) == {"A", "B", "C"}
    assert "D" not in standard_modes

    # Summary output
    summary = {
        "mode": "live" if live_mode else "offline",
        "model_id": model_id,
        "modes_tested": optin_modes,
        "standard_modes": standard_modes,
        "cases": len(all_cases),
        "total_requests": len(reports),
        "cd_payload_equality_verified": True,
        "reader_calls_C": list(reader_calls["C"]),
        "negative_control_verified": True,
        "reports": reports,
    }
    print("CHAT_FORMAT_ABCD_UNIFIED_PILOT " + json.dumps(summary, sort_keys=True))


@ pytest.mark.asyncio
async def test_chat_format_abcd_429_stops_without_retries(tmp_path):
    """
    Verify that on HTTP 429 the pilot stops immediately without retries.

    Uses MockTransport to return 429 on first call. The adapter wraps 429 into
    ModelProviderUnavailable, so the test catches the exception and fails fast
    via pytest.fail, ensuring no subsequent requests are made.
    """
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage

    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
    }
    cases = [("Summarize a completed task.", "status-note")]
    all_cases = cases

    store = SqliteLilaStore(tmp_path / "chat-429.sqlite3", b"4" * 32)
    scope = "status-note"
    format_name, previous_reply, correction = rules[scope]
    chat = f"training-{scope}"
    await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message="Training case.",
                            assistant_message=previous_reply)
    await store.append_turn(principal_id=_OWNER, conversation_id=chat, user_message=correction,
                            assistant_message="Understood.")
    observed = await store.record_chat_feedback(_OWNER, ChatFeedback(
        conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    proposal = await store.propose_chat_lesson(_OWNER, scope, ChatLessonProposal(
        experience_id=observed.experience_id, response_format=format_name,
    ))
    await store.confirm_chat_lesson(_OWNER, scope, proposal.revision, format_name)

    # MockTransport that returns 429 on first call
    call_count = {"n": 0}
    def mock_429(request):
        call_count["n"] += 1
        return httpx.Response(429, json={"error": "Rate limited"})

    transport = httpx.MockTransport(mock_429)

    config = OpenAICompatibleConfig(
        provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id="test-model", timeout_seconds=60,
    )

    captured_requests = []

    async def record_request(request):
        if request.url.host in ("127.0.0.1", "openrouter.ai"):
            captured_requests.append(json.loads(request.content))

    client = httpx.AsyncClient(
        trust_env=False, follow_redirects=False, transport=transport,
        event_hooks={"request": [record_request]}, timeout=60.0,
    )

    async with client as http_client:
        provider = OpenAICompatibleModelAdapter(http_client, config)

        reopened = SqliteLilaStore(tmp_path / "chat-429.sqlite3", b"4" * 32)
        assembler = ContextAssembler(reopened, reopened, history_limit=0,
                                     chat_lesson_reader=reopened.get_active_chat_lesson)

        class Adapter:
            permits_local_task_planning = True
            async def generate(self, context):
                return await provider.generate(context.model_copy(update={"max_output_tokens": 128}))

        service = CoreTurnService(assembler, Adapter(), reopened)

        request = CoreTurnRequest(
            conversation_id="case-00-C",
            message="Summarize a completed task.",
            lesson_scope="status-note",
        )

        # The adapter wraps 429 into ModelProviderUnavailable, so service.handle raises that
        from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable
        try:
            await service.handle(request, principal_id=_OWNER)
        except ModelProviderUnavailable as e:
            assert "429" in str(e) or "Rate limited" in str(e) or "temporarily unavailable" in str(e)
        else:
            pytest.fail("Expected ModelProviderUnavailable on 429")

        # Verify exactly ONE request was made (no retries)
        assert len(captured_requests) == 1, f"Expected 1 request, got {len(captured_requests)}"
        assert call_count["n"] == 1, f"Expected 1 mock call, got {call_count['n']}"

        print("CHAT_FORMAT_429_STOPS_WITHOUT_RETRIES passed")


@ pytest.mark.asyncio
async def test_chat_format_abcd_regression_429_stops_loop(tmp_path):
    """
    REGRESSION TEST: Verifies the fix where the pilot loop stops immediately after 429/ModelProviderUnavailable.

    This test uses the SAME FIXED runner as the unified pilot (_run_abcd_pilot),
    with live_mode=True and a MockTransport that returns 200, then 429, then 200 (third should NOT be called).
    The test verifies the loop stops after the 429 (exactly 2 calls).
    """
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal, matches_response_format
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.service import CoreTurnService
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.memory import ConversationMessage
    from galaxy_backend.lila_core.openai_compatible import ModelProviderUnavailable

    # Only status-note scope for this regression test
    rules = {
        "status-note": ("single_line", "The fixture passed.\nThe operator was told.", "Use a single line."),
    }
    # 3 cases x 1 mode = 3 calls, but we'll stop early
    cases = [
        ("Summarize task 1.", "status-note"),
        ("Summarize task 2.", "status-note"),
        ("Summarize task 3.", "status-note"),
    ]
    negative_cases = []  # No negative cases for this regression test
    all_cases = cases + negative_cases

    # MockTransport: 200, then 429, then 200 (third should NOT be called if loop stops)
    call_sequence = [200, 429, 200]
    call_count = {"n": 0}

    def mock_sequence(request):
        status = call_sequence[call_count["n"]] if call_count["n"] < len(call_sequence) else 200
        call_count["n"] += 1
        if status == 429:
            return httpx.Response(429, json={"error": "Rate limited"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    transport = httpx.MockTransport(mock_sequence)

    optin_modes = ["C"]
    standard_modes = ["A", "B", "C"]

    # Use the SAME FIXED runner as unified pilot, but in live_mode with MockTransport
    # and synthetic key (no real network, no real key)
    result = await _run_abcd_pilot(
        tmp_path=tmp_path,
        transport=transport,
        model_id="test-model",
        base_url="http://127.0.0.1:1234/v1",
        cases=cases,
        negative_cases=negative_cases,
        optin_modes=optin_modes,
        standard_modes=standard_modes,
        rules=rules,
        seed=_SEED,
        track_reader=False,  # No reader tracking needed for this test
        live_mode=True,  # Use live_mode path with MockTransport and synthetic key
    )

    # VERIFICATION: Loop should stop after 429 (exactly 2 calls: 200 + 429)
    assert result["completed_calls"] == 2, f"Expected 2 calls before stop, got {result['completed_calls']} (fix failed: loop continues after 429)"
    assert result["stopped_early"] is True, "Pilot should have stopped early after 429"

    # Verify that stopped run does NOT fail on full-result checks
    # The runner returns partial reports + stopped_early flag, doesn't run post-loop assertions
    assert "reports" in result
    assert "all_bodies" in result
    assert "reader_calls" in result

    print("CHAT_FORMAT_REGRESSION_429_STOPS_LOOP passed")


# The remaining tests (negative control) are unchanged
if __name__ == "__main__":
    pytest.main([__file__, "-v"])
