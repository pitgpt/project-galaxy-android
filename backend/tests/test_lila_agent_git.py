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
