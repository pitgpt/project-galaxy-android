"""Test reproducing the delay between task completion and lesson application in Lila Core."""

import hashlib
import pytest

from galaxy_backend.lila_core.agent_execution import AgentExecution
from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PlanStep, WorkspacePath
from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskEvidenceRequirement, TaskState, WorkspaceLessonRef
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore

KEY = b"r" * 32
OWNER = "reflection-delay-test"
WORKSPACE = "fixtures"


@pytest.mark.asyncio
async def test_reflection_delay_between_completion_and_lesson_application(tmp_path):
    """
    Reproduces the delay between task completion and lesson availability.

    Steps:
    1. Create and complete a source task (A2, sha256 evidence) via AgentExecution.run_next()
    2. Verify that approve() is NOT completion - task must reach COMPLETED state
    3. Before reflection processing:
       - get_reflection() returns None (pending)
       - agent_planning_lesson() for new task returns None (no lesson yet)
    4. Process the specific experience via resolve_task_reflection(owner, experience_id)
    5. After reflection processing:
       - get_reflection() returns TaskReflection with verified_outcome
       - agent_planning_lesson() for new task returns WorkspaceLessonRef
    6. Note: any plan created before reflection is NOT re-checked; we don't claim it's updated.
    """
    root = tmp_path / "files"
    root.mkdir()
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    roots = {OWNER: {WORKSPACE: root}}
    execution = AgentExecution(store, roots)
    binding = execution.policy.workspace_binding(OWNER, WORKSPACE)

    async def prepare_and_run(path: str, payload: bytes) -> tuple:
        """Create task, plan, approve, and run to COMPLETED via run_next(). Returns (task, experience_id)."""
        (root / path).write_bytes(payload)
        goal = AgentGoal(
            objective="Verify the fixture",
            deliverables=["Digest"],
            acceptance=["Digest matches"],
            workspace_id=WORKSPACE,
            autonomy="A2",
            evidence=[TaskEvidenceRequirement(
                path=path,
                check="sha256",
                expected_sha256=hashlib.sha256(payload).hexdigest(),
            )],
        )
        task = await store.create_agent_task(OWNER, path, goal)
        task = await store.advance_agent_task(OWNER, task.task_id, task.revision, TaskState.PLANNING)

        proposal = AgentPlanProposal(steps=[PlanStep(
            id="digest",
            tool_id="workspace.read",
            tool_version=1,
            arguments=WorkspacePath(path=path),
            expected_result="Digest",
            verification="sha256",
            timeout_seconds=5,
        )])

        # Check lesson before any reflection (should be None)
        reference_before = await store.agent_planning_lesson(OWNER, goal, binding)
        assert reference_before is None, "No lesson should exist before source task completes"

        task = await execution.save_plan(OWNER, task, proposal, planning_lesson=reference_before)
        task = await execution.approve(OWNER, task, task.plan.digest, ttl_seconds=60)

        # Run to completion via run_next() - NOT background worker
        for _ in range(4):
            task = await execution.run_next(OWNER, task.task_id)
            if task.state == TaskState.COMPLETED:
                break

        assert task.state == TaskState.COMPLETED, f"Task did not complete: {task.state}"

        # Get the experience_id from the completed task's experience record
        experiences = await store.list_experiences(OWNER, limit=10)
        assert len(experiences) > 0, "No experience recorded for completed task"
        source_experience = experiences[0]
        assert source_experience.state == TaskState.COMPLETED
        assert source_experience.assessment == "verified"
        experience_id = source_experience.experience_id

        return task, experience_id

    # --- Step 1-2: Complete source task ---
    source_task, source_experience_id = await prepare_and_run("source.txt", b"first payload")

    # --- Step 3: BEFORE reflection processing ---
    # get_reflection should return None (reflection is pending)
    reflection_before = await store.get_reflection(OWNER, source_experience_id)
    assert reflection_before is None, "Reflection should be pending (None) before resolve_task_reflection"

    # agent_planning_lesson for a NEW suitable task should return None (no lesson yet)
    new_goal = AgentGoal(
        objective="Verify another fixture",
        deliverables=["Digest"],
        acceptance=["Digest matches"],
        workspace_id=WORKSPACE,
        autonomy="A2",
        evidence=[TaskEvidenceRequirement(
            path="different.txt",
            check="sha256",
            expected_sha256=hashlib.sha256(b"second payload").hexdigest(),
        )],
    )
    lesson_before = await store.agent_planning_lesson(OWNER, new_goal, binding)
    assert lesson_before is None, "Lesson should not be available before reflection is processed"

    # --- Step 4: Process the SPECIFIC experience via resolve_task_reflection ---
    # NOT reflect_next() - we target the specific experience_id
    reflection_result = await store.resolve_task_reflection(OWNER, source_experience_id, cancel=False)
    assert reflection_result is not None, "resolve_task_reflection should return the reflection"
    assert reflection_result.experience_id == source_experience_id
    assert reflection_result.findings == ("verified_outcome",), f"Expected verified_outcome, got {reflection_result.findings}"

    # --- Step 5: AFTER reflection processing ---
    # get_reflection should now return the completed reflection
    reflection_after = await store.get_reflection(OWNER, source_experience_id)
    assert reflection_after is not None, "Reflection should be available after processing"
    assert reflection_after.experience_id == source_experience_id
    assert reflection_after.findings == ("verified_outcome",)

    # agent_planning_lesson for a NEW suitable task should NOW return the lesson
    lesson_after = await store.agent_planning_lesson(OWNER, new_goal, binding)
    assert lesson_after is not None, "Lesson should be available after reflection processing"
    assert isinstance(lesson_after, WorkspaceLessonRef)
    assert lesson_after.lesson_id is not None
    assert lesson_after.revision >= 1
    assert lesson_after.workspace_binding == binding

    # --- Step 6: Verify the lesson works for a new task ---
    # Create a new task and verify it gets the lesson in its plan
    (root / "different.txt").write_bytes(b"second payload")
    target_task = await store.create_agent_task(OWNER, "different", new_goal)
    target_task = await store.advance_agent_task(OWNER, target_task.task_id, target_task.revision, TaskState.PLANNING)

    reference = await store.agent_planning_lesson(OWNER, new_goal, binding)
    assert reference is not None
    assert reference.lesson_id == lesson_after.lesson_id

    target_task = await execution.save_plan(OWNER, target_task, AgentPlanProposal(steps=[PlanStep(
        id="digest",
        tool_id="workspace.read",
        tool_version=1,
        arguments=WorkspacePath(path="different.txt"),
        expected_result="Digest",
        verification="sha256",
        timeout_seconds=5,
    )]), planning_lesson=reference)

    assert target_task.plan.planning_lesson is not None
    assert target_task.plan.planning_lesson.lesson_id == lesson_after.lesson_id

    # NOTE: The source_task's plan (created BEFORE reflection) is NOT re-checked here.
    # We do NOT claim it was updated. Only new tasks after reflection get the lesson.


@pytest.mark.asyncio
async def test_early_plan_unchanged_after_reflection_processed(tmp_path):
    """
    Verifies that a plan saved BEFORE reflection processing is NOT updated retroactively.

    Steps:
    1. Complete a source task (A2, sha256) to COMPLETED via run_next()
    2. BEFORE processing its reflection:
       - Create and save a plan for another suitable task (early_task)
       - Verify early_task has no lesson (planning_lesson is None)
       - Record its revision and digest
    3. Process the source task's reflection via resolve_task_reflection
    4. Re-read early_task from storage:
       - revision, digest, planning_lesson must be UNCHANGED (still None)
    5. Create a FRESH task AFTER reflection and verify it gets the lesson
       through normal agent_planning_lesson selection (not manually injected)
    """
    root = tmp_path / "files"
    root.mkdir()
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    roots = {OWNER: {WORKSPACE: root}}
    execution = AgentExecution(store, roots)
    binding = execution.policy.workspace_binding(OWNER, WORKSPACE)

    # Helper to create and run a task to COMPLETED
    async def complete_task(path: str, payload: bytes, key: str) -> tuple:
        (root / path).write_bytes(payload)
        goal = AgentGoal(
            objective=f"Verify {key}",
            deliverables=["Digest"],
            acceptance=["Digest matches"],
            workspace_id=WORKSPACE,
            autonomy="A2",
            evidence=[TaskEvidenceRequirement(
                path=path,
                check="sha256",
                expected_sha256=hashlib.sha256(payload).hexdigest(),
            )],
        )
        task = await store.create_agent_task(OWNER, key, goal)
        task = await store.advance_agent_task(OWNER, task.task_id, task.revision, TaskState.PLANNING)
        proposal = AgentPlanProposal(steps=[PlanStep(
            id="digest",
            tool_id="workspace.read",
            tool_version=1,
            arguments=WorkspacePath(path=path),
            expected_result="Digest",
            verification="sha256",
            timeout_seconds=5,
        )])
        # Get lesson (may be None if reflection not processed yet)
        reference = await store.agent_planning_lesson(OWNER, goal, binding)
        task = await execution.save_plan(OWNER, task, proposal, planning_lesson=reference)
        task = await execution.approve(OWNER, task, task.plan.digest, ttl_seconds=60)
        for _ in range(4):
            task = await execution.run_next(OWNER, task.task_id)
            if task.state == TaskState.COMPLETED:
                break
        assert task.state == TaskState.COMPLETED
        experiences = await store.list_experiences(OWNER, limit=10)
        source_exp = next(e for e in experiences if e.source_id == task.task_id)
        return task, source_exp.experience_id

    # --- Step 1: Complete source task ---
    source_task, source_experience_id = await complete_task("source.txt", b"first payload", "source")

    # --- Step 2: BEFORE reflection - create and save early_task plan ---
    early_goal = AgentGoal(
        objective="Verify early fixture",
        deliverables=["Digest"],
        acceptance=["Digest matches"],
        workspace_id=WORKSPACE,
        autonomy="A2",
        evidence=[TaskEvidenceRequirement(
            path="early.txt",
            check="sha256",
            expected_sha256=hashlib.sha256(b"early payload").hexdigest(),
        )],
    )
    (root / "early.txt").write_bytes(b"early payload")
    early_task = await store.create_agent_task(OWNER, "early", early_goal)
    early_task = await store.advance_agent_task(OWNER, early_task.task_id, early_task.revision, TaskState.PLANNING)
    early_proposal = AgentPlanProposal(steps=[PlanStep(
        id="digest",
        tool_id="workspace.read",
        tool_version=1,
        arguments=WorkspacePath(path="early.txt"),
        expected_result="Digest",
        verification="sha256",
        timeout_seconds=5,
    )])
    # Lesson should be None before reflection
    early_reference = await store.agent_planning_lesson(OWNER, early_goal, binding)
    assert early_reference is None, "No lesson before reflection processed"
    early_task = await execution.save_plan(OWNER, early_task, early_proposal, planning_lesson=early_reference)
    early_task = await execution.approve(OWNER, early_task, early_task.plan.digest, ttl_seconds=60)

    # Record early_task's plan state BEFORE reflection processing
    early_revision = early_task.revision
    early_digest = early_task.plan.digest
    early_lesson = early_task.plan.planning_lesson
    assert early_lesson is None

    # --- Step 3: Process the source task's reflection ---
    reflection_result = await store.resolve_task_reflection(OWNER, source_experience_id, cancel=False)
    assert reflection_result is not None
    assert reflection_result.findings == ("verified_outcome",)

    # --- Step 4: Re-read early_task from storage - must be UNCHANGED ---
    reloaded_early_list = await store.list_agent_task_events(OWNER, early_task.task_id, after=0, limit=100)
    assert len(reloaded_early_list) >= 1
    reloaded_early = reloaded_early_list[-1]  # Latest revision is last (ordered ASC by revision)
    assert reloaded_early.revision == early_revision, "Early task revision must not change"
    assert reloaded_early.plan.digest == early_digest, "Early task plan digest must not change"
    assert reloaded_early.plan.planning_lesson is None, "Early task planning_lesson must remain None (no retroactive update)"

    # --- Step 5: Fresh task AFTER reflection gets lesson via normal selection ---
    fresh_goal = AgentGoal(
        objective="Verify fresh fixture",
        deliverables=["Digest"],
        acceptance=["Digest matches"],
        workspace_id=WORKSPACE,
        autonomy="A2",
        evidence=[TaskEvidenceRequirement(
            path="fresh.txt",
            check="sha256",
            expected_sha256=hashlib.sha256(b"fresh payload").hexdigest(),
        )],
    )
    (root / "fresh.txt").write_bytes(b"fresh payload")
    fresh_task = await store.create_agent_task(OWNER, "fresh", fresh_goal)
    fresh_task = await store.advance_agent_task(OWNER, fresh_task.task_id, fresh_task.revision, TaskState.PLANNING)
    # This call uses the store's normal lesson selection logic (not manually injected)
    fresh_reference = await store.agent_planning_lesson(OWNER, fresh_goal, binding)
    assert fresh_reference is not None, "Fresh task should get lesson via normal selection"
    assert isinstance(fresh_reference, WorkspaceLessonRef)
    fresh_task = await execution.save_plan(OWNER, fresh_task, AgentPlanProposal(steps=[PlanStep(
        id="digest",
        tool_id="workspace.read",
        tool_version=1,
        arguments=WorkspacePath(path="fresh.txt"),
        expected_result="Digest",
        verification="sha256",
        timeout_seconds=5,
    )]), planning_lesson=fresh_reference)
    assert fresh_task.plan.planning_lesson is not None
    assert fresh_task.plan.planning_lesson.lesson_id == fresh_reference.lesson_id