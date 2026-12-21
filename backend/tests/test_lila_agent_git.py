import json
import os
import shutil
import subprocess

import pytest

from galaxy_backend.lila_core.agent_workspace import ToolRejected


@pytest.fixture
def repo(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is required to create the synthetic repository")
    root = tmp_path / "repo"
    root.mkdir()
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def run(*args):
        return subprocess.run(
            [git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
             "-c", "core.autocrlf=false", *args],
            cwd=root, env=environment, check=True, capture_output=True, timeout=15,
        ).stdout.decode().strip()

    run("init", "--initial-branch=main", "--object-format=sha1")
    (root / "example.txt").write_bytes(b"first\nsynthetic old marker\n")
    run("add", "--", "example.txt")
    run("commit", "-m", "test commit")
    return root, run


def observe(root, tool_id, path="."):
    from galaxy_backend.lila_core.agent_git import observe_git

    return observe_git(root, tool_id, path)


def test_observes_real_head_and_staged_unstaged_and_untracked_changes(repo):
    root, git = repo
    head = observe(root, "git.info")
    assert head == {"head": git("rev-parse", "HEAD"), "head_state": "attached"}
    clean = observe(root, "git.status")
    assert (clean["staged"], clean["unstaged"], clean["untracked"], clean["truncated"]) == (0, 0, 0, False)

    (root / "example.txt").write_bytes(b"first\nsynthetic staged marker\nthird\n")
    git("add", "--", "example.txt")
    (root / "example.txt").write_bytes(b"synthetic current marker\nthird\n")
    (root / "new.txt").write_bytes(b"synthetic untracked marker\n")
    status = observe(root, "git.status")
    assert (status["staged"], status["unstaged"], status["untracked"], status["truncated"]) == (1, 1, 1, False)
    assert status["state_sha256"] != clean["state_sha256"]
    assert status == observe(root, "git.status")
    diff = observe(root, "git.diff", "example.txt")
    assert (diff["staged"], diff["staged_added"], diff["staged_removed"]) == (True, 2, 1)
    assert (diff["unstaged"], diff["unstaged_added"], diff["unstaged_removed"]) == (True, 1, 2)
    assert "marker" not in json.dumps([head, status, diff])


def test_packed_history_and_unstaged_deletion_are_observed(repo):
    root, git = repo
    head = git("rev-parse", "HEAD")
    git("pack-refs", "--all")
    git("repack", "-ad")
    assert not (root / ".git" / "objects" / head[:2] / head[2:]).exists()
    assert observe(root, "git.info")["head"] == head

    (root / "example.txt").unlink()
    diff = observe(root, "git.diff", "example.txt")
    assert (diff["staged"], diff["staged_added"], diff["staged_removed"]) == (False, 0, 0)
    assert (diff["unstaged"], diff["unstaged_added"], diff["unstaged_removed"]) == (True, 0, 2)


def test_repo_config_filters_and_external_object_references_are_never_used(repo, tmp_path):
    root, git = repo
    head = git("rev-parse", "HEAD")
    marker = root / "forbidden-execution.txt"
    (root / ".git" / "config").write_text(
        '[core]\n\tfsmonitor = "echo unsafe > forbidden-execution.txt"\n'
        '[filter "fixture"]\n\tclean = "echo unsafe > forbidden-execution.txt"\n'
        '[diff "fixture"]\n\ttextconv = "echo unsafe > forbidden-execution.txt"\n'
        '[include]\n\tpath = ../../outside-config\n',
        encoding="utf-8",
    )
    (root / ".gitattributes").write_bytes(b"*.txt filter=fixture diff=fixture\n")
    (root / "example.txt").write_bytes(b"changed\n")
    assert observe(root, "git.diff", "example.txt")["unstaged"]
    assert not marker.exists()

    original = root / ".git" / "objects" / head[:2] / head[2:]
    external_objects = tmp_path / "objects"
    (external_objects / head[:2]).mkdir(parents=True)
    original.rename(external_objects / head[:2] / head[2:])
    (root / ".git" / "objects" / "info" / "alternates").write_text(str(external_objects), encoding="utf-8")
    with pytest.raises(ToolRejected):
        observe(root, "git.status")


def test_external_worktree_pointer_and_hardlinked_git_metadata_are_rejected(repo, tmp_path):
    root, _ = repo
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".git").write_text(f"gitdir: {root / '.git'}\n", encoding="utf-8")
    with pytest.raises(ToolRejected):
        observe(outside, "git.info")

    os.link(root / ".git" / "HEAD", tmp_path / "head-link")
    with pytest.raises(ToolRejected):
        observe(root, "git.info")


def test_status_is_bounded_and_diff_rejects_unscoped_or_disallowed_paths(repo):
    root, _ = repo
    for number in range(300):
        (root / f"untracked-{number:03d}.txt").touch()
    status = observe(root, "git.status")
    assert status["truncated"]
    assert 0 < status["untracked"] < 300
    assert len(json.dumps(status)) < 1024
    for path in (".", "../outside.txt", ".git/HEAD", "secrets.txt"):
        with pytest.raises(ToolRejected):
            observe(root, "git.diff", path)


def test_diff_rejects_working_tree_hardlink(repo, tmp_path):
    root, _ = repo
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"private fixture\n")
    (root / "example.txt").unlink()
    os.link(outside, root / "example.txt")
    with pytest.raises(ToolRejected):
        observe(root, "git.diff", "example.txt")


@pytest.mark.skipif(os.name != "nt", reason="Windows path case behavior")
def test_case_variant_does_not_create_phantom_untracked_entry(repo):
    root, _ = repo
    (root / "example.txt").rename(root / "temporary.txt")
    (root / "temporary.txt").rename(root / "Example.txt")
    result = observe(root, "git.status")
    assert result["untracked"] == 0 and result["unstaged"] == 0
    with pytest.raises(ToolRejected):
        observe(root, "git.diff", "Example.txt")


def test_diff_counts_one_change_among_repeated_lines(repo):
    root, git = repo
    path = root / "example.txt"
    path.write_bytes(b"before\n" + b"repeat\n" * 300)
    git("add", "--", "example.txt")
    git("commit", "-m", "repeated lines")
    path.write_bytes(b"after\n" + b"repeat\n" * 300)
    diff = observe(root, "git.diff", "example.txt")
    assert (diff["unstaged_added"], diff["unstaged_removed"]) == (1, 1)


@pytest.mark.asyncio
async def test_core_executes_and_verifies_a_real_authorized_git_plan(repo, tmp_path):
    from galaxy_backend.lila_core.agent_execution import AgentExecution
    from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
    from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
    from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

    root, git = repo
    (root / "example.txt").write_bytes(b"first\nnew fixture line\n")
    head = git("rev-parse", "HEAD")
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"g" * 32)
    executor = AgentExecution(store, {"owner": {"repo": root}})
    operations = (
        ("git.info", ".", "git_head"), ("git.status", ".", "git_status"), ("git.diff", "example.txt", "git_diff"),
    )
    goal = AgentGoal(
        objective="Inspect the fixture Git state", workspace_id="repo", autonomy="A1",
        deliverables=["HEAD, status and diff"], acceptance=[check for _, _, check in operations],
        evidence=[{"path": path, "check": check} for _, path, check in operations],
    )
    proposal = AgentPlanProposal(steps=[{
        "id": check, "tool_id": tool, "tool_version": 1, "arguments": {"path": path},
        "expected_result": check, "verification": check, "timeout_seconds": 4,
    } for tool, path, check in operations])
    task = await store.create_agent_task("owner", "git", goal)
    task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
    task = await executor.save_plan("owner", task, proposal)
    assert not (await executor.run_next("owner", task.task_id)).checkpoints
    task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
    for _ in range(4):
        task = await executor.run_next("owner", task.task_id)
    assert task.state is TaskState.COMPLETED
    info, status, diff = [item.observation.git for item in task.checkpoints]
    assert info.head == head and status.unstaged == 1
    assert diff.unstaged and diff.unstaged_added == diff.unstaged_removed == 1


@pytest.mark.asyncio
async def test_exact_commit_receipt_rejects_an_independently_verified_old_head(repo, tmp_path):
    from galaxy_backend.lila_core.agent_execution import AgentExecution
    from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
    from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
    from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

    root, git = repo
    old = git("rev-parse", "HEAD")
    git("commit", "--allow-empty", "-m", "current fixtures")
    requested = git("rev-parse", "HEAD")
    git("checkout", "--detach", old)
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"v" * 32)
    executor = AgentExecution(store, {"owner": {"repo": root}})
    goal = AgentGoal(
        objective="Verify the requested repository revision", workspace_id="repo", autonomy="A1",
        deliverables=["Exact revision receipt"], acceptance=["HEAD matches the requested revision"],
        evidence=[{"path": ".", "check": "git_head", "expected_git_commit": requested}],
    )
    proposal = AgentPlanProposal(steps=[{
        "id": "head", "tool_id": "git.info", "tool_version": 1, "arguments": {"path": "."},
        "expected_result": "Matches the requested revision", "verification": "git_head", "timeout_seconds": 4,
    }])

    async def verify(key):
        task = await store.create_agent_task("owner", key, goal)
        task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
        task = await executor.save_plan("owner", task, proposal)
        task = await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)
        await executor.run_next("owner", task.task_id)
        return await executor.run_next("owner", task.task_id)

    stale = await verify("stale")
    assert stale.state is TaskState.FAILED
    assert stale.checkpoints[0].observation.git.head == old
    (experience,) = await store.list_experiences("owner")
    assert experience.assessment == "discrepancy"
    assert experience.checks[0].expected_git_commit == requested
    assert experience.checks[0].observed_git_commit == old
    git("checkout", "--detach", requested)
    assert (await verify("fresh")).state is TaskState.COMPLETED


def test_project_snapshot_requires_exact_committed_input_bytes(repo):
    from galaxy_backend.lila_core.agent_project import project_snapshot

    root, git = repo
    old = git("rev-parse", "HEAD")
    (root / "example.txt").write_bytes(b"current tests")
    git("add", "--", "example.txt")
    git("commit", "-m", "current fixture")
    requested = git("rev-parse", "HEAD")
    assert project_snapshot(root, expected_git_commit=requested) == project_snapshot(root)
    with pytest.raises(ToolRejected):
        project_snapshot(root, expected_git_commit=old)
    (root / "example.txt").write_bytes(b"uncommitted source")
    with pytest.raises(ToolRejected):
        project_snapshot(root, expected_git_commit=requested)
    (root / "example.txt").write_bytes(b"current tests")
    (root / "extra_test.py").write_bytes(b"unknown input")
    with pytest.raises(ToolRejected):
        project_snapshot(root, expected_git_commit=requested)


@pytest.mark.asyncio
@pytest.mark.parametrize("real_guest", [False, True], ids=["fixture-guest", "local-docker"])
async def test_core_project_test_receipt_identifies_exact_source_commit(repo, tmp_path, real_guest):
    import hashlib

    from galaxy_backend.lila_core.agent_execution import AgentExecution
    from galaxy_backend.lila_core.agent_planning import AgentPlanProposal
    from galaxy_backend.lila_core.agent_project import DockerProjectRunner
    from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
    from galaxy_backend.lila_core.agent_workspace import WorkspaceObservation
    from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

    class FixtureGuest:
        image_id = "sha256:" + "f" * 64

        def run(self, _tool, snapshot, **_budget):
            return WorkspaceObservation(
                kind="process", exit_code=0, sha256=hashlib.sha256(snapshot).hexdigest(),
                byte_count=len(snapshot), execution_id="b" * 64, sandbox_image=self.image_id,
            )

        def verifies(self, receipt, snapshot):
            return receipt.sha256 == hashlib.sha256(snapshot).hexdigest()

    root, git = repo
    local_image = os.getenv("LILA_TEST_AGENT_PROJECT_IMAGE")
    if real_guest and (os.name != "nt" or not local_image):
        pytest.skip("Requires the opt-in local Windows Docker fixture")
    (root / "tests").mkdir()
    (root / "tests" / "test_report.py").write_bytes(
        b"import unittest\nclass TestReport(unittest.TestCase):\n"
        b"    def test_report(self): self.assertEqual(len('report'), 6)\n"
    )
    git("add", "--", "tests")
    git("commit", "-m", "committed test inputs")
    commit = git("rev-parse", "HEAD")
    store = SqliteLilaStore(tmp_path / "core.sqlite3", b"v" * 32)
    guest = DockerProjectRunner(local_image) if real_guest else FixtureGuest()
    executor = AgentExecution(store, {"owner": {"repo": root}}, project_runner=guest)
    goal = AgentGoal(
        objective="Test the requested repository revision", workspace_id="repo", autonomy="A2",
        deliverables=["Exact test receipt"], acceptance=["Tests passed on the requested revision"],
        evidence=[{"path": ".", "check": "project_tests", "expected_git_commit": commit}],
    )
    proposal = AgentPlanProposal(steps=[{
        "id": "test", "tool_id": "python.project_test", "tool_version": 1, "arguments": {"path": "."},
        "expected_result": "Tests pass", "verification": "project_tests", "timeout_seconds": 4,
    }])

    async def approved(key, expected_goal=goal):
        task = await store.create_agent_task("owner", key, expected_goal)
        task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
        task = await executor.save_plan("owner", task, proposal)
        return await executor.approve("owner", task, task.plan.digest, ttl_seconds=60)

    original = await approved("committed")
    await executor.run_next("owner", original.task_id)
    completed = await executor.run_next("owner", original.task_id)
    assert completed.state is TaskState.COMPLETED
    assert completed.checkpoints[0].observation.project_git_commit == commit
    (root / "example.txt").write_bytes(b"dirty fixture")
    dirty = await approved("dirty")
    rejected = await executor.run_next("owner", dirty.task_id)
    assert rejected.state is TaskState.FAILED
    assert not rejected.checkpoints

    git("add", "--", "example.txt")
    git("commit", "-m", "new report fixture")
    current_commit = git("rev-parse", "HEAD")
    current_goal = AgentGoal.model_validate({
        **goal.model_dump(), "evidence": [{"path": ".", "check": "project_tests", "expected_git_commit": current_commit}],
    })
    current = await approved("current", current_goal)
    await executor.run_next("owner", current.task_id)
    current = await executor.run_next("owner", current.task_id)
    assert current.state is TaskState.COMPLETED
    candidates = [original.task_id, rejected.task_id, current.task_id, original.task_id]
    reports = await store.load_project_test_receipts("owner", "repo", candidates)
    assert [(report.task_id, report.git_commit) for report in reports] == [
        (original.task_id, commit), (current.task_id, current_commit),
    ]
    assert reports[1].snapshot_sha256 == current.checkpoints[0].observation.sha256
    assert reports[1].task_revision == current.revision
    assert not await store.load_project_test_receipts("other", "repo", candidates)
    assert not await store.load_project_test_receipts("owner", "unrelated", candidates)

    from galaxy_backend.lila_core.project_receipts import ProjectReportReviewRequest

    request = ProjectReportReviewRequest(
        workspace_id="repo", task_ids=candidates, requested_commit=current_commit,
        selected={"task_id": original.task_id, "step_id": reports[0].step_id},
    )
    review = await store.record_project_report_review("owner", request)
    assert review.assessment == "wrong_revision"
    assert review.observed_commit == commit
    assert review.eligible[0].task_id == current.task_id
    reopened = SqliteLilaStore(tmp_path / "core.sqlite3", b"v" * 32)
    assert await reopened.record_project_report_review("owner", request) == review
    assert await reopened.get_project_report_review("other", review.review_id) is None
    no_eligible = ProjectReportReviewRequest(workspace_id="repo", task_ids=candidates, requested_commit="0" * 40)
    assert (await reopened.record_project_report_review("owner", no_eligible)).assessment == "no_eligible"
    backup = tmp_path / "receipt-backup.sqlite3"
    await store.backup_to(backup)
    assert await SqliteLilaStore(backup, b"v" * 32).get_project_report_review("owner", review.review_id) == review

    from galaxy_backend.lila_core.project_receipts import ProjectReportSelection

    # A distinct report review has an unseen candidate order and requested revision.
    subsequent = ProjectReportSelection(
        workspace_id="repo", task_ids=[current.task_id, original.task_id], requested_commit=commit,
    )
    baseline = await reopened.choose_project_report("owner", subsequent, apply_lessons=False)
    learned = await reopened.choose_project_report("owner", subsequent)
    assert baseline.assessment == "wrong_revision" and baseline.lesson is None
    assert learned.assessment == "correct_revision" and learned.request.selected.task_id == original.task_id
    assert learned.lesson is not None and learned.lesson.revision == 1
    assert (await reopened.get_project_report_review("owner", learned.review_id)) == learned
    active_context = await reopened.get_project_report_context("owner", learned.review_id)
    assert active_context.active_lesson == learned.lesson
    assert active_context.requested_commit == commit
    live_models = os.getenv("LILA_REFLECTION_LIVE_MODELS", "").split(",")
    if real_guest and all(live_models):
        from galaxy_backend.lila_core.context import ContextAssembler
        from galaxy_backend.lila_core.contracts import CoreTurnRequest
        from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
        from galaxy_backend.lila_core.service import CoreTurnService
        import httpx

        calls = []

        async def inspect_wire(request):
            assert request.url.host == "127.0.0.1" and request.url.port == 1234
            body = json.loads(request.content)
            assert any("Validated report lesson" in item["content"] for item in body["messages"])
            assert any("Historical test report review" in item["content"] for item in body["messages"])
            calls.append(body["model"])

        async with httpx.AsyncClient(
            trust_env=False, follow_redirects=False, event_hooks={"request": [inspect_wire]},
        ) as local_http:
            for index, name in enumerate(live_models):
                local_store = SqliteLilaStore(tmp_path / "core.sqlite3", b"v" * 32)
                adapter = OpenAICompatibleModelAdapter(local_http, OpenAICompatibleConfig(
                    provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=name,
                    timeout_seconds=120, reasoning_off_model_id=name if name.startswith("qwen") else None,
                ))
                service = CoreTurnService(
                    ContextAssembler(local_store, local_store, report_context_reader=local_store.get_project_report_context),
                    adapter, local_store,
                )
                response = await service.handle(CoreTurnRequest(
                    conversation_id=f"new-model-{index}", report_review_id=learned.review_id,
                    message="Using the historical test report review, reply with only the exact requested commit hash.",
                ), principal_id="owner")
                assert commit in response.text
        assert calls == live_models
        print("PROJECT_REPORT_LOCAL_MODELS " + json.dumps(calls))
    from galaxy_backend.lila_core.agent_model_planner import AgentModelPlanner
    from galaxy_backend.lila_core.agent_runtime import AgentRuntime
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.contracts import CoreTurnResponse

    planner_inputs = []

    class PlannerFixture:
        permits_local_task_planning = True

        async def generate(self, context):
            wire = context.render_provider_messages(
                "Plan", permits_private_context=True, provider_id="fixture", model_id="fixture",
            )
            external_wire = context.render_provider_messages(
                "Plan", permits_private_context=False, provider_id="fixture", model_id="fixture",
            )
            marker = "Validated report lesson"
            planner_inputs.append(any(marker in entry["content"] for entry in wire))
            assert all(marker not in entry["content"] for entry in external_wire)
            return CoreTurnResponse(conversation_id=context.conversation_id, text=proposal.model_dump_json())

    async def resolve(_owner, _conversation):
        return PlannerFixture()

    runtime = AgentRuntime(
        executor, AgentModelPlanner(reopened, ContextAssembler(reopened, reopened, history_limit=0), resolve),
    )
    pending = await reopened.create_agent_task("owner", "new-plan-uses-lesson", current_goal)
    await runtime._plan("owner", pending)
    pending = await reopened.get_agent_task("owner", pending.task_id)
    assert pending.plan.planning_lesson == learned.lesson
    allowed = await executor.approve("owner", pending, pending.plan.digest, ttl_seconds=60)
    no_match = subsequent.model_copy(update={"requested_commit": "0" * 40})
    withheld = await reopened.choose_project_report("owner", no_match)
    assert withheld.request.selected is None and withheld.assessment == "no_eligible"

    # Freeze the lesson from the training review above. These two receipts are
    # generated after training and do not provide evidence for another lesson.
    async def holdout(marker):
        (root / "example.txt").write_bytes(marker.encode("ascii"))
        git("add", "--", "example.txt")
        git("commit", "-m", marker)
        revision = git("rev-parse", "HEAD")
        expected = AgentGoal.model_validate({
            **goal.model_dump(), "evidence": [{"path": ".", "check": "project_tests", "expected_git_commit": revision}],
        })
        task = await approved(marker, expected)
        await executor.run_next("owner", task.task_id)
        result = await executor.run_next("owner", task.task_id)
        assert result.state is TaskState.COMPLETED
        return task.task_id, revision

    first_holdout, first_commit = await holdout("holdout one")
    second_holdout, second_commit = await holdout("holdout two")
    cases = (
        ("old-green-first", [original.task_id, first_holdout], first_commit, "wrong_revision", "correct_revision"),
        ("different-report-first", [first_holdout, second_holdout], second_commit, "wrong_revision", "correct_revision"),
        ("only-correct-report", [second_holdout], second_commit, "correct_revision", "correct_revision"),
        ("no-report-for-commit", [first_holdout], second_commit, "wrong_revision", "no_eligible"),
    )
    outcomes = {}
    for label, candidate_ids, expected_commit, expected_b, expected_c in cases:
        choice = ProjectReportSelection(workspace_id="repo", task_ids=candidate_ids, requested_commit=expected_commit)
        mode_b = await reopened.choose_project_report("owner", choice, apply_lessons=False)
        mode_c = await reopened.choose_project_report("owner", choice)
        outcomes[label] = {"B": mode_b.assessment, "C": mode_c.assessment}
        assert (mode_b.assessment, mode_c.assessment) == (expected_b, expected_c)
        assert mode_c.lesson == learned.lesson
    if real_guest:
        print("PROJECT_REPORT_PILOT " + json.dumps(outcomes, sort_keys=True))

    metrics = await reopened.project_report_outcomes("owner", "repo")
    assert metrics.mode_counts["lesson"] == {"correct_revision": 4, "no_eligible": 2}
    assert metrics.mode_counts["baseline"] == {"correct_revision": 1, "wrong_revision": 4}
    assert metrics.mode_counts["reported"]["wrong_revision"] == 1
    assert (await reopened.project_report_outcomes("other", "repo")).review_count == 0
    assert (await reopened.project_report_outcomes("owner", "outside")).review_count == 0

    learned_snapshot = tmp_path / "learned-before-revocation.sqlite3"
    await store.backup_to(learned_snapshot)
    stale_restore_path = tmp_path / "learned-restored-with-stale-ledger.sqlite3"
    SqliteLilaStore(learned_snapshot, b"v" * 32).stage_restore(stale_restore_path, exclusions_from=backup)
    stale_restore = SqliteLilaStore(stale_restore_path, b"v" * 32)
    stale_lesson = await stale_restore.get_project_report_lesson("owner", "repo")
    assert stale_lesson.status == "validated" and not stale_lesson.available_for_use
    assert (await stale_restore.choose_project_report("owner", subsequent)).lesson is None
    assert (await reopened.deactivate_project_report_lesson("owner", "repo", learned.lesson.revision)).status == "deactivated"
    assert (await reopened.get_project_report_context("owner", learned.review_id)).active_lesson is None
    obsolete = await executor.run_next("owner", allowed.task_id)
    assert obsolete.state is TaskState.FAILED and not obsolete.checkpoints
    next_task = await reopened.create_agent_task("owner", "new-plan-after-revocation", current_goal)
    await runtime._plan("owner", next_task)
    next_task = await reopened.get_agent_task("owner", next_task.task_id)
    assert next_task.plan.planning_lesson is None
    assert planner_inputs == [True, False]
    assert (await reopened.choose_project_report("owner", subsequent)).lesson is None
    restored_path = tmp_path / "learned-restored.sqlite3"
    SqliteLilaStore(learned_snapshot, b"v" * 32).stage_restore(restored_path, exclusions_from=tmp_path / "core.sqlite3")
    restored_store = SqliteLilaStore(restored_path, b"v" * 32)
    restored_lesson = await restored_store.get_project_report_lesson("owner", "repo")
    assert restored_lesson.status == "deactivated" and restored_lesson.revision == 2
    restored = await restored_store.choose_project_report("owner", subsequent)
    assert restored.lesson is None
    restored_executor = AgentExecution(restored_store, {"owner": {"repo": root}}, project_runner=guest)
    restored_plan = await restored_executor.run_next("owner", allowed.task_id)
    assert restored_plan.state is TaskState.FAILED and not restored_plan.checkpoints
