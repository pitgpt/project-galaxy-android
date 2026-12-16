import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient

from galaxy_backend.lila_core.agent_tasks import AgentGoal, TaskState
from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError, SqliteLilaStore
from galaxy_backend.main import create_app
from test_lila_core_api import FakeAuthenticator, FakeHttpClient, make_settings


KEY = b"r" * 32


def test_ref01_maintenance_and_startup_use_the_same_configured_authority(tmp_path, monkeypatch):
    from dataclasses import replace

    from galaxy_backend.config import read_lila_revocation_configuration
    from galaxy_backend.lila_core.create_backup import main as create_backup
    from galaxy_backend.lila_core.ref01_maintenance import main as maintain
    from galaxy_backend.lila_core.verify_backup import main as verify_backup

    for folder in ("data", "retained", "backups", "recovery"):
        (tmp_path / folder).mkdir()
    database = tmp_path / "data" / "core.sqlite3"
    stored = SqliteLilaStore(database, KEY)
    asyncio.run(stored.append_turn(principal_id="owner", conversation_id="original", user_message="I prefer observatories.",
                                   assistant_message="OK"))
    monkeypatch.setenv("LILA_STORAGE_ENCRYPTION_KEY", KEY.hex())
    monkeypatch.delenv("LILA_STORAGE_ENCRYPTION_KEY_FILE", raising=False)
    monkeypatch.setenv("LILA_REVOCATION_STATE_DIR", str(tmp_path / "retained"))
    monkeypatch.setenv("LILA_REVOCATION_INSTALLATION_ID", "fixture-installation")
    maintain(["enroll", str(database), "owner"])

    backup = tmp_path / "backups" / "bound.sqlite3"
    create_backup([str(database), str(backup), "--ref01-owner", "owner"])
    assert backup.with_name(backup.name + ".ref01.json").is_file()
    settings = replace(make_settings(), lila_database_path=str(database), lila_storage_encryption_key=KEY,
                       lila_revocation_configuration=read_lila_revocation_configuration())
    app = create_app(settings=settings, authenticator=FakeAuthenticator(), http_client=FakeHttpClient())
    with TestClient(app) as client:
        startup_store = app.state.lila_store
        memory, = client.portal.call(lambda: startup_store.search_relevant_memories(
            principal_id="owner", query="observatories", limit=8,
        ))
        assert client.portal.call(lambda: startup_store.delete_memory(principal_id="owner", memory_id=memory.memory_id))
        with startup_store.retained_revocation_authority("owner").verified(authority_retained=True) as verification:
            assert verification.status == "current" and len(verification.revoked) == 3
        client.portal.call(lambda: startup_store.append_turn(
            principal_id="owner", conversation_id="another-chat", user_message="I prefer workshops.", assistant_message="OK",
        ))
        another, = client.portal.call(lambda: startup_store.search_relevant_memories(
            principal_id="owner", query="workshops", limit=8,
        ))

    unconfigured = SqliteLilaStore(database, KEY)
    with pytest.raises(LilaStoreIntegrityError, match="requires the retained REF-01 journal"):
        asyncio.run(unconfigured.delete_memory(principal_id="owner", memory_id=another.memory_id))
    assert asyncio.run(unconfigured.search_relevant_memories(principal_id="owner", query="workshops", limit=8)) == (another,)

    restored = tmp_path / "recovery" / "core.sqlite3"
    verify_backup([str(backup), "--restore-to", str(restored), "--ref01-owner", "owner"])
    recovered = SqliteLilaStore(restored, KEY, revocation_configuration=read_lila_revocation_configuration())
    assert not asyncio.run(recovered.search_relevant_memories(principal_id="owner", query="observatories", limit=8))


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_source", [False, True])
async def test_ref01_restore_activates_only_an_independent_lesson(tmp_path, revoke_source):
    from uuid import uuid4

    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.revocation_ledger import RevocationLedger, RevocationTarget
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)

    async def teach(scope, text):
        await store.append_turn(principal_id="owner", conversation_id=scope, user_message=text, assistant_message="Two\nlines")
        await store.append_turn(principal_id="owner", conversation_id=scope, user_message="Use one line", assistant_message="OK")
        feedback = await store.record_chat_feedback("owner", ChatFeedback(
            conversation_id=scope, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))
        candidate = await store.propose_chat_lesson("owner", scope, ChatLessonProposal(
            experience_id=feedback.experience_id, response_format="single_line",
        ))
        return await store.confirm_chat_lesson("owner", scope, candidate.revision, "single_line")

    first = await teach("first-lesson", "I prefer observatories.")
    independent = await teach("independent-lesson", "Summarize the fixture.")
    memory, = await store.search_relevant_memories(principal_id="owner", query="observatories", limit=8)
    service_dir = tmp_path / "retained-state"
    service_dir.mkdir()
    initial = store.build_revocation_enrollment("owner", "fixture-installation")
    authority = RevocationServiceState(service_dir, initial.scope)
    authority.enroll(initial)
    snapshot_path = tmp_path / "bound.sqlite3"
    binding = store.backup_with_revocation_binding(snapshot_path, authority, authority_retained=True)
    connected = SqliteLilaStore(database, KEY, revocation_authority=lambda owner: authority)
    if revoke_source:
        assert await connected.delete_memory(principal_id="owner", memory_id=memory.memory_id)
    else:
        assert await connected.deactivate_chat_lesson("owner", first.scope, first.revision)

    stale_dir = tmp_path / "stale-state"
    stale_dir.mkdir()
    stale = RevocationServiceState(stale_dir, initial.scope)
    stale.enroll(RevocationLedger(scope=initial.scope, entries=()))
    shutil.copyfile(authority.ledger_path, stale.ledger_path)
    snapshot = SqliteLilaStore(snapshot_path, KEY)
    for label, retained_authority in (("current", authority), ("absent", None), ("stale", stale)):
        restored = tmp_path / f"{label}.sqlite3"
        snapshot.stage_restore(restored, retained_authority=retained_authority, authority_retained=True,
                               snapshot_binding=binding, activate_lessons=True)
        reopened = SqliteLilaStore(restored, KEY, revocation_authority=lambda owner: retained_authority)
        assert await reopened.get_active_chat_lesson("owner", first.scope) is None
        assert await reopened.get_active_chat_lesson("owner", independent.scope) == (independent if label == "current" else None)
        assert await reopened.get_active_chat_lesson("other", independent.scope) is None

    recovered = SqliteLilaStore(tmp_path / "current.sqlite3", KEY, revocation_authority=lambda owner: authority)
    unrelated = RevocationTarget(kind="source", namespace="memory", identifier="f" * 64)
    authority.revoke(uuid4(), lambda: (unrelated,), lambda _, targets: store.project_retained_revocations(initial.scope, targets))
    assert await recovered.get_active_chat_lesson("owner", independent.scope) == independent
    turn_key = store._resource_key("conversation", independent.scope, 128)
    late = RevocationTarget(kind="source", namespace="chat-turn", identifier=f"{turn_key}:2")
    authority.revoke(uuid4(), lambda: (late,), lambda _, targets: store.project_retained_revocations(initial.scope, targets))
    assert await recovered.get_active_chat_lesson("owner", independent.scope) is None


def test_ref01_dispatch_guard_blocks_open_and_process_launch_after_initial_check(tmp_path, monkeypatch):
    import os
    from contextlib import contextmanager

    from galaxy_backend.lila_core import agent_project, agent_workspace
    from galaxy_backend.lila_core.agent_planning import WorkspacePath

    def forbidden(*args, **kwargs):
        pytest.fail("Dispatch crossed the guard after withdrawal")

    @contextmanager
    def withdrawn():
        raise agent_workspace.ToolNotApplied("Lesson revoked after the initial check")
        yield

    monkeypatch.setattr(agent_workspace, "_windows_target" if os.name == "nt" else "_posix_target", forbidden)
    monkeypatch.setattr(agent_workspace.subprocess, "Popen", forbidden)
    with pytest.raises(agent_workspace.ToolNotApplied, match="Lesson revoked"):
        agent_workspace.observe_workspace(tmp_path, "workspace.read", WorkspacePath(path="fixture.txt"),
                                          stop_requested=lambda: False, effect_guard=withdrawn)
    with pytest.raises(agent_workspace.ToolNotApplied, match="Lesson revoked"):
        agent_workspace._python_syntax_test(b"pass", 1, lambda: False, withdrawn)
    with pytest.raises(agent_workspace.ToolNotApplied, match="Lesson revoked"):
        agent_project._attach([], {}, tmp_path, "fixture-container", b"fixture", 0, lambda: False, withdrawn)


@pytest.mark.asyncio
async def test_ref01_pending_intent_withholds_live_lessons_before_sql_commit(tmp_path, monkeypatch):
    import httpx

    from galaxy_backend.lila_core.adapters import ModelProviderRejected
    from galaxy_backend.lila_core import revocation_service_state
    from galaxy_backend.lila_core.chat_lessons import ChatLessonProposal
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.contracts import CoreTurnRequest
    from galaxy_backend.lila_core.experience import ChatFeedback
    from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    await store.append_turn(principal_id="owner", conversation_id="chat", user_message="Report", assistant_message="Two\nlines")
    await store.append_turn(principal_id="owner", conversation_id="chat", user_message="Use one line", assistant_message="OK")
    feedback = await store.record_chat_feedback("owner", ChatFeedback(
        conversation_id="chat", assistant_sequence=2, verdict="correction", correction_sequence=3,
    ))
    candidate = await store.propose_chat_lesson("owner", "fixture", ChatLessonProposal(
        experience_id=feedback.experience_id, response_format="single_line",
    ))
    lesson = await store.confirm_chat_lesson("owner", "fixture", candidate.revision, "single_line")
    directory = tmp_path / "retained-state"
    directory.mkdir()
    initial = store.build_revocation_enrollment("owner", "fixture-installation")
    authority = RevocationServiceState(directory, initial.scope)
    authority.enroll(initial, record_enrollment=store.record_revocation_enrollment)
    connected = SqliteLilaStore(database, KEY, revocation_authority=lambda owner: authority)
    assert await connected.get_active_chat_lesson("owner", "fixture") == lesson
    assert await SqliteLilaStore(database, KEY).get_active_chat_lesson("owner", "fixture") is None
    assembler = ContextAssembler(
        connected, connected, chat_lesson_reader=connected.get_active_chat_lesson,
        lesson_dispatch_guard=connected.model_lesson_dispatch_guard,
    )
    context = await assembler.assemble(
        CoreTurnRequest(conversation_id="new-chat", message="Report the state", lesson_scope="fixture"),
        principal_id="owner",
    )
    assert context.model_dispatch_guard is not None
    publish = revocation_service_state._publish

    def interrupt_after_journal(path, payload):
        publish(path, payload)
        if path == authority.ledger_path:
            raise OSError("simulated interruption")

    with monkeypatch.context() as patch:
        patch.setattr(revocation_service_state, "_publish", interrupt_after_journal)
        with pytest.raises(OSError, match="simulated interruption"):
            await connected.deactivate_chat_lesson("owner", "fixture", lesson.revision)
    assert await connected.get_chat_lesson("owner", "fixture") == lesson
    assert await connected.get_active_chat_lesson("owner", "fixture") is None
    def rejected_dispatch(request):
        pytest.fail("The transport received a learned request during revocation")

    async with httpx.AsyncClient(transport=httpx.MockTransport(rejected_dispatch)) as client:
        adapter = OpenAICompatibleModelAdapter(client, OpenAICompatibleConfig(
            provider_id="fixture", base_url="http://127.0.0.1:1234/v1", model_id="fixture",
        ))
        with pytest.raises(ModelProviderRejected, match="changed before model dispatch"):
            await adapter.generate(context)
    assert await connected.load_recent_messages(principal_id="owner", conversation_id="chat", limit=10)
    authority.recover(lambda _, targets: connected.project_retained_revocations(initial.scope, targets))
    assert (await connected.get_chat_lesson("owner", "fixture")).status == "deactivated"
    assert await connected.get_active_chat_lesson("owner", "fixture") is None


@pytest.mark.asyncio
async def test_ref01_records_explicit_and_background_source_exclusions(tmp_path):
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    message = "I prefer observatories."
    await store.append_turn(principal_id="owner", conversation_id="original", user_message=message, assistant_message="OK")
    memory, = await store.search_relevant_memories(principal_id="owner", query="observatories", limit=8)
    state_dir = tmp_path / "retained-state"
    state_dir.mkdir()
    initial = store.build_revocation_enrollment("owner", "fixture-installation")
    authority = RevocationServiceState(state_dir, initial.scope)
    authority.enroll(initial)
    journaled = SqliteLilaStore(database, KEY, revocation_authority=lambda owner: authority)
    assert await journaled.delete_memory(principal_id="owner", memory_id=memory.memory_id)
    assert not await journaled.delete_memory(principal_id="owner", memory_id=memory.memory_id)
    with authority.verified(authority_retained=True) as verification:
        assert verification.status == "current"
        assert sorted(target.namespace for target in verification.revoked) == ["chat-turn", "chat-turn", "memory"]

    await journaled.append_turn(principal_id="owner", conversation_id="repeated", user_message=message, assistant_message="OK")
    assert not await journaled.search_relevant_memories(principal_id="owner", query="observatories", limit=8)
    with authority.verified(authority_retained=True) as verification:
        assert verification.status == "current"
        assert sorted(target.namespace for target in verification.revoked) == ["chat-turn"] * 4 + ["memory"]


@pytest.mark.asyncio
async def test_ref01_snapshot_binding_covers_exact_bytes_and_a_retained_prefix(tmp_path):
    import sqlite3
    from contextlib import closing
    from uuid import uuid4

    from galaxy_backend.lila_core.revocation_ledger import RevocationLedger, RevocationTarget
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    store = SqliteLilaStore(tmp_path / "core.sqlite3", KEY)
    await store.append_turn(principal_id="owner", conversation_id="fixture", user_message="First", assistant_message="OK")
    service_dir = tmp_path / "service-state"
    service_dir.mkdir()
    initial = store.build_revocation_enrollment("owner", "installation")
    authority = RevocationServiceState(service_dir, initial.scope)
    authority.enroll(initial)
    path = tmp_path / "bound.sqlite3"
    binding = store.backup_with_revocation_binding(path, authority, authority_retained=True)
    snapshot = SqliteLilaStore(path, KEY)

    change = RevocationTarget(kind="source", namespace="memory", identifier="a" * 64)
    authority.revoke(uuid4(), lambda: (change,), lambda _, targets: store.project_retained_revocations(initial.scope, targets))
    await store.append_turn(principal_id="owner", conversation_id="fixture", user_message="Later", assistant_message="OK")
    different_path = tmp_path / "different.sqlite3"
    await store.backup_to(different_path)
    with authority.verified(authority_retained=True) as verification:
        assert snapshot.verify_revocation_snapshot_binding(binding, verification)
        assert not SqliteLilaStore(different_path, KEY).verify_revocation_snapshot_binding(binding, verification)
        tampered = binding.model_copy(update={"seal": "0" * 64})
        assert not snapshot.verify_revocation_snapshot_binding(tampered, verification)

    other_scope = initial.scope.model_copy(update={"installation_id": "other-installation"})
    other = RevocationServiceState(service_dir, other_scope)
    other.enroll(RevocationLedger(scope=other_scope, entries=()))
    with other.verified(authority_retained=True) as verification:
        assert not snapshot.verify_revocation_snapshot_binding(binding, verification)
    with pytest.raises(LilaStoreIntegrityError, match="quarantined database"):
        snapshot.backup_with_revocation_binding(tmp_path / "rebound.sqlite3", authority, authority_retained=True)
    later_change = RevocationTarget(kind="source", namespace="memory", identifier="b" * 64)
    authority.revoke(uuid4(), lambda: (later_change,),
                     lambda _, targets: store.project_retained_revocations(initial.scope, targets))
    for candidate, source, expected in (("bound", snapshot, True), ("other", SqliteLilaStore(different_path, KEY), False)):
        restored = tmp_path / f"recovered-{candidate}.sqlite3"
        source.stage_restore(restored, retained_authority=authority, authority_retained=True, snapshot_binding=binding)
        with closing(sqlite3.connect(restored)) as connection:
            recorded = connection.execute("SELECT 1 FROM lila_memory_exclusions WHERE owner_key=? AND memory_key=?",
                                          (initial.scope.owner_id, later_change.identifier)).fetchone()
        assert bool(recorded) is expected


def test_workspace_checksum_lesson_requires_a_verified_owned_checkpoint():
    from uuid import uuid4

    from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PolicyGate, PlanStep, WorkspacePath, validate_plan
    from galaxy_backend.lila_core.agent_state import StepCheckpoint, TaskSnapshot
    from galaxy_backend.lila_core.agent_tasks import TaskEvidenceRequirement
    from galaxy_backend.lila_core.agent_workspace import WorkspaceObservation
    from galaxy_backend.lila_core.workspace_lessons import checksum_evidence, checksum_requirement

    goal = AgentGoal(objective="Verify the fixture", deliverables=["Digest"], acceptance=["Digest matches"],
                     workspace_id="fixtures", autonomy="A2", evidence=[TaskEvidenceRequirement(
                         path="original.txt", check="sha256", expected_sha256="a" * 64,
                     )])
    step = PlanStep(id="digest", tool_id="workspace.read", tool_version=1,
                    arguments=WorkspacePath(path="original.txt"), expected_result="Digest",
                    verification="sha256", timeout_seconds=5)
    plan = validate_plan(goal, AgentPlanProposal(steps=[step]), revision=1)
    task = TaskSnapshot(task_id=uuid4(), identity_id=uuid4(), identity_revision=1, revision=8,
                        recorded_at_ms=100, state=TaskState.COMPLETED, goal=goal, plan=plan,
                        checkpoints=[StepCheckpoint(step_id=step.id, observation=WorkspaceObservation(
                            kind="file", sha256="a" * 64,
                        ))])
    grant = PolicyGate({"owner": {"fixtures": "fixture-root"}}).grant(
        owner="owner", task_id=str(task.task_id), goal=goal, plan=plan, step_ids=[step.id], now_ms=10, ttl_seconds=60,
    )
    verifying = task.model_copy(update={"state": TaskState.VERIFYING, "revision": 7, "grant": grant})
    assert checksum_evidence(task, verifying) == grant.workspace_binding
    assert checksum_evidence(task, verifying.model_copy(update={"grant": None})) is None
    assert checksum_evidence(task, verifying.model_copy(update={"checkpoints": []})) is None
    assert checksum_evidence(task.model_copy(update={"checkpoints": []}), verifying) is None
    assert checksum_requirement(goal.model_copy(update={"autonomy": "A1"})) is None
    assert checksum_requirement(goal.model_copy(update={"evidence": []})) is None


@pytest.mark.asyncio
async def test_workspace_checksum_lesson_transfers_and_withdrawal_survives_restore(tmp_path, monkeypatch):
    import hashlib

    from galaxy_backend.lila_core.agent_execution import AgentExecution
    from galaxy_backend.lila_core.agent_planning import AgentPlanProposal, PlanStep, WorkspacePath, validate_plan
    from galaxy_backend.lila_core.agent_tasks import TaskConflict, TaskEvidenceRequirement, WorkspaceLessonRef

    root = tmp_path / "files"
    root.mkdir()
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    roots = {"owner": {"fixtures": root}}
    execution = AgentExecution(store, roots)
    binding = execution.policy.workspace_binding("owner", "fixtures")

    async def prepare(path, payload):
        (root / path).write_bytes(payload)
        goal = AgentGoal(objective="Verify the fixture", deliverables=["Digest"], acceptance=["Digest matches"],
                         workspace_id="fixtures", autonomy="A2", evidence=[TaskEvidenceRequirement(
                             path=path, check="sha256", expected_sha256=hashlib.sha256(payload).hexdigest(),
                         )])
        task = await store.create_agent_task("owner", path, goal)
        task = await store.advance_agent_task("owner", task.task_id, task.revision, TaskState.PLANNING)
        proposal = AgentPlanProposal(steps=[PlanStep(
            id="digest", tool_id="workspace.read", tool_version=1, arguments=WorkspacePath(path=path),
            expected_result="Digest", verification="sha256", timeout_seconds=5,
        )])
        reference = await store.agent_planning_lesson("owner", goal, binding)
        task = await execution.save_plan("owner", task, proposal, planning_lesson=reference)
        return await execution.approve("owner", task, task.plan.digest, ttl_seconds=60)

    source = await prepare("source.txt", b"first")
    assert source.plan.planning_lesson is None
    for _ in range(4):
        source = await execution.run_next("owner", source.task_id)
        if source.state == TaskState.COMPLETED:
            break
    assert source.state == TaskState.COMPLETED
    assert await store.reflect_next()
    target = await prepare("different.txt", b"second")
    reference = target.plan.planning_lesson
    assert isinstance(reference, WorkspaceLessonRef)
    assert await store.agent_planning_lesson("other", target.goal, binding) is None
    assert await store.agent_planning_lesson("owner", target.goal, "b" * 64) is None
    for _ in range(4):
        target = await execution.run_next("owner", target.task_id)
        if target.state == TaskState.COMPLETED:
            break
    assert target.state == TaskState.COMPLETED
    assert target.checkpoints[0].observation.sha256 == target.goal.evidence[0].expected_sha256
    assert await store.reflect_next()
    pending = await prepare("pending.txt", b"third")
    assert pending.plan.planning_lesson.lesson_id == reference.lesson_id
    assert pending.plan.planning_lesson.revision == reference.revision + 1
    assert pending.plan.recovery_generation is None

    backup = tmp_path / "before.sqlite3"
    await store.backup_to(backup)
    stale = tmp_path / "stale-ledger.sqlite3"
    shutil.copyfile(backup, stale)
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    service_dir = tmp_path / "workspace-service-state"
    service_dir.mkdir()
    initial = store.build_revocation_enrollment("owner", "fixture-installation")
    authority = RevocationServiceState(service_dir, initial.scope)
    authority.enroll(initial)
    journaled_store = SqliteLilaStore(database, KEY, revocation_authority=lambda owner: authority)
    from galaxy_backend.lila_core.adapters import ModelProviderRejected
    from galaxy_backend.lila_core.context import AssembledContext

    guard = journaled_store.model_lesson_dispatch_guard(
        "owner", AssembledContext(conversation_id="fixture", messages=(), planning_lesson=pending.plan.planning_lesson),
        goal=pending.goal, workspace_binding=binding,
    )
    assert guard is not None
    with guard():
        pass
    assert await journaled_store.deactivate_workspace_checksum_lesson("owner", "fixtures", binding, 999) is None
    withdrawn = await journaled_store.deactivate_workspace_checksum_lesson(
        "owner", "fixtures", binding, pending.plan.planning_lesson.revision,
    )
    assert withdrawn.status == "deactivated"
    with pytest.raises(ModelProviderRejected, match="changed before model dispatch"), guard():
        pytest.fail("Revoked planning lesson reached the dispatch boundary")
    with authority.verified(authority_retained=True) as verification:
        assert [(target.namespace, target.identifier) for target in verification.revoked] == [
            ("workspace-checksum", str(withdrawn.lesson_id)),
        ]
    assert await store.agent_planning_lesson("owner", target.goal, binding) is None
    enrollment = store.build_revocation_enrollment("owner", "fixture-installation")
    assert [(entry.target.kind, entry.target.namespace, entry.target.identifier) for entry in enrollment.entries] == [
        ("lesson", "workspace-checksum", str(withdrawn.lesson_id)),
    ]
    assert not store.build_revocation_enrollment("other", "fixture-installation").entries
    def unexpected_dispatch(*args, **kwargs):
        pytest.fail("A revoked or quarantined lesson reached the action simulator")

    monkeypatch.setattr(AgentExecution, "_observe", unexpected_dispatch)
    live = AgentExecution(SqliteLilaStore(database, KEY), roots)
    aborted = await live.run_next("owner", pending.task_id)
    assert aborted.state == TaskState.FAILED and aborted.error_code == "policy" and not aborted.checkpoints

    replanning = await live.store.advance_agent_task("owner", aborted.task_id, aborted.revision, TaskState.PLANNING)
    metadata = PlanStep(id="metadata", tool_id="workspace.metadata", tool_version=1,
                        arguments=WorkspacePath(path="pending.txt"), expected_result="Regular file",
                        verification="regular_file", timeout_seconds=4)
    replacement = await live.save_plan("owner", replanning, AgentPlanProposal(steps=[metadata, *pending.plan.steps]))
    assert replacement.plan.planning_lesson is None and replacement.plan.digest != pending.plan.digest
    with pytest.raises(TaskConflict, match="Approval no longer matches"):
        await live.approve("owner", replacement, pending.plan.digest, ttl_seconds=60)
    unchanged = await live.run_next("owner", replacement.task_id)
    assert unchanged.state == TaskState.AWAITING_APPROVAL and unchanged.grant is None
    approved = await live.approve("owner", replacement, replacement.plan.digest, ttl_seconds=60)
    assert approved.grant.plan_digest == replacement.plan.digest

    generations = set()
    for name, ledger in (("with-ledger", database), ("no-ledger", None), ("stale-ledger-restore", stale)):
        recovered = tmp_path / f"{name}.sqlite3"
        SqliteLilaStore(backup, KEY).stage_restore(recovered, exclusions_from=ledger)
        reopened = SqliteLilaStore(recovered, KEY)
        generation = await reopened.agent_recovery_generation()
        assert generation is not None and generation not in generations
        generations.add(generation)
        rebuilt = validate_plan(
            pending.goal, AgentPlanProposal(steps=pending.plan.steps), plan_id=pending.plan.plan_id,
            revision=pending.plan.revision, planning_lesson=pending.plan.planning_lesson, recovery_generation=generation,
        )
        assert rebuilt.digest != pending.plan.digest
        assert await reopened.agent_planning_lesson("owner", target.goal, binding) is None
        async def exposed_reference(*args):
            return pending.plan.planning_lesson

        with monkeypatch.context() as patch:
            patch.setattr(reopened, "agent_planning_lesson", exposed_reference)
            aborted = await AgentExecution(reopened, roots).run_next("owner", pending.task_id)
        assert aborted.state == TaskState.FAILED and aborted.error_code == "policy" and not aborted.checkpoints
        lesson = await reopened.get_workspace_checksum_lesson("owner", "fixtures", binding)
        assert lesson.status == ("deactivated" if ledger == database else "validated")
        if ledger is None:
            targets = tuple(entry.target for entry in enrollment.entries)
            reopened.project_retained_revocations(enrollment.scope, targets)
            projected = await reopened.get_workspace_checksum_lesson("owner", "fixtures", binding)
            assert projected.status == "deactivated" and projected.revision == lesson.revision + 1
            reopened.project_retained_revocations(enrollment.scope, targets)
            assert await reopened.get_workspace_checksum_lesson("owner", "fixtures", binding) == projected


@pytest.mark.asyncio
async def test_chat_lessons_consolidate_owned_corrections_and_require_review_for_conflicts(tmp_path):
    from galaxy_backend.lila_core.chat_lessons import ChatLessonConflict, ChatLessonProposal
    from galaxy_backend.lila_core.experience import ChatFeedback

    database = tmp_path / "chat-learning.sqlite3"
    store = SqliteLilaStore(database, KEY)

    async def source(owner, chat, user, reply, correction):
        await store.append_turn(principal_id=owner, conversation_id=chat, user_message=user, assistant_message=reply)
        await store.append_turn(principal_id=owner, conversation_id=chat, user_message=correction,
                                assistant_message="Understood.")
        return await store.record_chat_feedback(owner, ChatFeedback(
            conversation_id=chat, assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))

    first = await source("owner", "first", "I prefer observatories.", "Line one.\nLine two.", "Give me one line.")
    second = await source("owner", "second", "Report another result.", "Two\nlines.", "Use a single line.")
    conflict = await source("owner", "third", "Summarize the result.", "Looks good.", "Use two bullet points.")
    unrelated = await source("other", "first", "Report progress.", "Line one.\nLine two.", "Give me one line.")
    scope = "fixture-review"
    proposal = ChatLessonProposal(experience_id=first.experience_id, response_format="single_line")
    assert await store.propose_chat_lesson("owner", scope, ChatLessonProposal(
        experience_id=unrelated.experience_id, response_format="single_line",
    )) is None
    candidate = await store.propose_chat_lesson("owner", scope, proposal)
    assert candidate.status == "candidate" and not candidate.approved_format
    assert await store.propose_chat_lesson("owner", scope, proposal) == candidate
    assert await store.get_active_chat_lesson("owner", scope) is None
    agreed = await store.confirm_chat_lesson("owner", scope, candidate.revision, "single_line")
    assert await store.get_active_chat_lesson("owner", scope) == agreed
    with pytest.raises(ChatLessonConflict):
        await store.confirm_chat_lesson("owner", scope, candidate.revision, "single_line")
    merged = await store.propose_chat_lesson("owner", scope, ChatLessonProposal(
        experience_id=second.experience_id, response_format="single_line",
    ))
    assert merged.status == "validated" and merged.revision == agreed.revision + 1
    assert len(merged.evidence) == 2 and merged.lesson_id == agreed.lesson_id
    disputed = await store.propose_chat_lesson("owner", scope, ChatLessonProposal(
        experience_id=conflict.experience_id, response_format="bullet_list",
    ))
    assert disputed.status == "disputed" and await store.get_active_chat_lesson("owner", scope) is None
    await store.confirm_chat_lesson("owner", scope, disputed.revision, "bullet_list")

    snapshot = tmp_path / "chat-learning-before-exclusion.sqlite3"
    await store.backup_to(snapshot)
    stale = tmp_path / "chat-stale-ledger.sqlite3"
    shutil.copyfile(snapshot, stale)
    excluded = await store.search_relevant_memories(principal_id="owner", query="observatories", limit=8)
    assert await store.delete_memory(principal_id="owner", memory_id=excluded[0].memory_id)
    independent = await store.propose_chat_lesson("owner", "withdrawn-scope", ChatLessonProposal(
        experience_id=second.experience_id, response_format="single_line",
    ))
    withdrawn = await store.deactivate_chat_lesson("owner", independent.scope, independent.revision)
    enrollment = store.build_revocation_enrollment("owner", "fixture-installation")
    assert {entry.target.namespace for entry in enrollment.entries} == {"memory", "chat-turn", "chat"}
    assert [entry.target.identifier for entry in enrollment.entries if entry.target.kind == "lesson"] == [
        str(withdrawn.lesson_id),
    ]
    assert "observatories" not in enrollment.model_dump_json() and "first:" not in enrollment.model_dump_json()
    assert not store.build_revocation_enrollment("other", "fixture-installation").entries
    from galaxy_backend.lila_core.revocation_ledger import RevocationLedger, RevocationTarget
    from galaxy_backend.lila_core.revocation_service_state import RevocationServiceState

    service_dir = tmp_path / "retained-service-state"
    service_dir.mkdir()
    authority = RevocationServiceState(service_dir, enrollment.scope)
    assert authority.enroll(enrollment) == enrollment.checkpoint()
    with authority.verified(authority_retained=True) as verification:
        assert verification.status == "current"
        assert not verification.allows(
            RevocationTarget(kind="lesson", namespace="chat", identifier=str(withdrawn.lesson_id)),
            (RevocationTarget(kind="source", namespace="chat-turn", identifier="another-turn"),),
        )
    reopened = SqliteLilaStore(database, KEY)
    assert await reopened.get_active_chat_lesson("other", scope) is None
    assert await reopened.get_active_chat_lesson("owner", scope) is None
    retained_path = tmp_path / "chat-recovered-with-retained-authority.sqlite3"
    SqliteLilaStore(snapshot, KEY).stage_restore(retained_path, retained_authority=authority, authority_retained=True)
    retained_store = SqliteLilaStore(retained_path, KEY)
    assert first.experience_id not in {item.experience_id for item in await retained_store.list_chat_feedback("owner")}
    assert await retained_store.get_active_chat_lesson("owner", scope) is None
    stale_dir = tmp_path / "stale-service-state"
    stale_dir.mkdir()
    stale_authority = RevocationServiceState(stale_dir, enrollment.scope)
    stale_authority.enroll(RevocationLedger(scope=enrollment.scope, entries=()))
    shutil.copyfile(authority.ledger_path, stale_authority.ledger_path)
    stale_retained_path = tmp_path / "chat-recovered-with-stale-authority.sqlite3"
    SqliteLilaStore(snapshot, KEY).stage_restore(
        stale_retained_path, retained_authority=stale_authority, authority_retained=True,
    )
    stale_store = SqliteLilaStore(stale_retained_path, KEY)
    assert first.experience_id in {item.experience_id for item in await stale_store.list_chat_feedback("owner")}
    assert await stale_store.get_active_chat_lesson("owner", scope) is None
    for name, ledger in (("current", database), ("absent", None), ("stale", stale)):
        restored_path = tmp_path / f"chat-learning-recovered-{name}.sqlite3"
        SqliteLilaStore(snapshot, KEY).stage_restore(restored_path, exclusions_from=ledger)
        restored = SqliteLilaStore(restored_path, KEY)
        with pytest.raises(LilaStoreIntegrityError, match="verified current live database"):
            restored.build_revocation_enrollment("owner", "fixture-installation")
        assert await restored.get_chat_lesson("owner", scope) is not None
        assert await restored.get_active_chat_lesson("owner", scope) is None
        feedback = await restored.list_chat_feedback("owner")
        assert (first.experience_id in {item.experience_id for item in feedback}) == (ledger != database)
        assert second.experience_id in {item.experience_id for item in feedback}
        if ledger is None:
            targets = tuple(entry.target for entry in enrollment.entries)
            malformed = RevocationTarget(kind="source", namespace="chat-turn", identifier="malformed")
            with pytest.raises(ValueError, match="Unsupported revocation target"):
                restored.project_retained_revocations(enrollment.scope, (*targets, malformed))
            assert first.experience_id in {item.experience_id for item in await restored.list_chat_feedback("owner")}
            restored.project_retained_revocations(enrollment.scope, targets)
            restored.project_retained_revocations(enrollment.scope, targets)
            assert first.experience_id not in {item.experience_id for item in await restored.list_chat_feedback("owner")}
            assert unrelated.experience_id in {item.experience_id for item in await restored.list_chat_feedback("other")}


async def fail_during_planning(store, owner, key):
    task = await store.create_agent_task(
        owner, key, AgentGoal(objective="Review fixture", deliverables=["Review"], acceptance=["Review returned"]),
    )
    task = await store.advance_agent_task(owner, task.task_id, task.revision, TaskState.PLANNING)
    await store.mutate_agent_task(
        owner, task.task_id, task.revision, lambda _: {"state": TaskState.FAILED, "error_code": "planner"},
    )
    return (await store.list_experiences(owner))[0]


@pytest.mark.asyncio
async def test_pending_reflection_recovers_once_after_reopening_and_concurrent_processing(tmp_path):
    database = tmp_path / "core.sqlite3"
    experience = await fail_during_planning(SqliteLilaStore(database, KEY), "owner", "review")
    reopened = SqliteLilaStore(database, KEY)
    assert await reopened.get_reflection("owner", experience.experience_id) is None

    results = await asyncio.gather(reopened.reflect_next(), SqliteLilaStore(database, KEY).reflect_next())
    assert sum(results) == 1
    result = await SqliteLilaStore(database, KEY).get_reflection("owner", experience.experience_id)
    assert result.findings == ("missing_verification", "cause_unconfirmed")
    assert result.experience_id == experience.experience_id
    assert await reopened.get_reflection("other", experience.experience_id) is None
    assert not await reopened.reflect_next()


@pytest.mark.asyncio
async def test_foreground_chat_commits_while_reflection_is_running(tmp_path, monkeypatch):
    from threading import Event

    from galaxy_backend.lila_core import sqlite_store
    from galaxy_backend.lila_core.context import ContextAssembler
    from galaxy_backend.lila_core.contracts import CoreTurnRequest, CoreTurnResponse
    from galaxy_backend.lila_core.service import CoreTurnService

    store = SqliteLilaStore(tmp_path / "core.sqlite3", KEY)
    experience = await fail_during_planning(store, "owner", "reflection-under-load")
    entered, finish = Event(), Event()
    original = sqlite_store.reflect_task

    def held_reflection(*args, **kwargs):
        entered.set()
        assert finish.wait(10), "Foreground chat did not commit during reflection"
        return original(*args, **kwargs)

    class FixtureModel:
        async def generate(self, context):
            assert entered.is_set() and not finish.is_set()
            return CoreTurnResponse(conversation_id=context.conversation_id, text="Foreground response")

    monkeypatch.setattr(sqlite_store, "reflect_task", held_reflection)
    service = CoreTurnService(ContextAssembler(store, store), FixtureModel(), store)
    background = asyncio.create_task(store.reflect_next())
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        response = await asyncio.wait_for(service.handle(
            CoreTurnRequest(conversation_id="foreground", message="Please give the fixture status"),
            principal_id="owner", idempotency_key="foreground-while-reflecting",
        ), timeout=5)
        history = await store.load_recent_messages(principal_id="owner", conversation_id="foreground", limit=2)
        assert history[-1].content == response.text == "Foreground response"
        assert not background.done()
    finally:
        finish.set()
        processed = await background
    assert processed and (await store.get_reflection("owner", experience.experience_id)) is not None


@pytest.mark.asyncio
async def test_cancellation_prevents_pending_reflection_after_restart_and_backup(tmp_path):
    database = tmp_path / "core.sqlite3"
    store = SqliteLilaStore(database, KEY)
    experience = await fail_during_planning(store, "owner", "cancel")
    assert await store.resolve_task_reflection("other", experience.experience_id, cancel=True) is None
    result = await store.resolve_task_reflection("owner", experience.experience_id, cancel=True)
    assert result.status == "cancelled"
    assert result.findings == ()
    backup = tmp_path / "backup.sqlite3"
    await store.backup_to(backup)
    reopened = SqliteLilaStore(backup, KEY)
    assert not await reopened.reflect_next()
    assert await reopened.resolve_task_reflection("owner", experience.experience_id) == result


def test_chat_correction_references_owned_committed_messages_and_respects_newer_exclusions(tmp_path):
    database = tmp_path / "core.sqlite3"
    backup = tmp_path / "before-exclusion.sqlite3"
    restore = tmp_path / "restored.sqlite3"
    store = SqliteLilaStore(database, KEY)

    async def seed():
        await store.append_turn(
            principal_id="user-a", conversation_id="fixture", user_message="I prefer observatories.",
            assistant_message="I recorded the opposite.",
        )
        await store.append_turn(
            principal_id="user-a", conversation_id="fixture", user_message="I asked for observatories.",
            assistant_message="Understood.",
        )
        return await store.search_relevant_memories(principal_id="user-a", query="observatories", limit=8)

    memories = asyncio.run(seed())
    app = create_app(
        settings=make_settings(), authenticator=FakeAuthenticator(), http_client=FakeHttpClient(), lila_store=store,
    )
    a = {"Authorization": "Bearer user-a-token"}
    b = {"Authorization": "Bearer user-b-token"}
    path = "/v1/lila/experiences/chat-feedback"
    payload = {"conversation_id": "fixture", "assistant_sequence": 2, "verdict": "correction", "correction_sequence": 3}
    with TestClient(app) as client:
        assert client.post(path, json=payload).status_code == 401
        assert client.post(path, headers=b, json=payload).status_code == 404
        forged = {**payload, "correction_sequence": 5}
        assert client.post(path, headers=a, json=forged).status_code == 404
        assistant_as_correction = {**payload, "correction_sequence": 4}
        assert client.post(path, headers=a, json=assistant_as_correction).status_code == 404
        result = client.post(path, headers=a, json=payload)
        assert result.status_code == 201
        record = result.json()
        assert record["verdict"] == "correction" and record["correction_sequence"] == 3
        assert "I asked for observatories." not in result.text
        assert client.post(path, headers=a, json=payload).json() == record
        assert client.get(path, headers=a).json() == [record]
        assert client.get(path, headers=b).json() == []
        asyncio.run(store.backup_to(backup))
        memory = next(
            item for item in memories
            if item.metadata and any(ref.conversation_id == "fixture" and ref.sequence == 1
                                     for ref in item.metadata.evidence)
        )
        assert asyncio.run(store.delete_memory(principal_id="user-a", memory_id=memory.memory_id))
        assert client.get(path, headers=a).json() == []
        assert client.post(path, headers=a, json=payload).status_code == 404
    SqliteLilaStore(backup, KEY).stage_restore(restore, exclusions_from=database)
    restored = SqliteLilaStore(restore, KEY)
    assert not asyncio.run(restored.list_chat_feedback("user-a"))


def test_report_selection_http_keeps_unknown_receipt_and_lesson_owner_scoped(tmp_path):
    from uuid import uuid4

    app = create_app(
        settings=make_settings(), authenticator=FakeAuthenticator(), http_client=FakeHttpClient(),
        lila_store=SqliteLilaStore(tmp_path / "core.sqlite3", KEY),
    )
    a = {"Authorization": "Bearer user-a-token"}
    b = {"Authorization": "Bearer user-b-token"}
    prefix = "/v1/lila/experiences/test-receipts"
    payload = {"workspace_id": "repo", "task_ids": [str(uuid4())], "requested_commit": "0" * 40}
    with TestClient(app) as client:
        assert client.post(f"{prefix}/select", json=payload).status_code == 401
        response = client.post(f"{prefix}/select", headers=a, json=payload)
        assert response.status_code == 200
        result = response.json()
        assert result["assessment"] == "no_eligible"
        assert result["request"]["selected"] is None and result["lesson"] is None
        assert client.get(f"{prefix}/reviews/{result['review_id']}", headers=a).json() == result
        assert client.get(f"{prefix}/reviews/{result['review_id']}", headers=b).status_code == 404
        assert client.post(f"{prefix}/lessons/repo/deactivate?revision=1", headers=b).status_code == 404
        outcome = client.get(f"{prefix}/outcomes/repo", headers=a).raise_for_status().json()
        assert outcome["mode_counts"] == {"baseline": {"no_eligible": 1}}
        assert client.get(f"{prefix}/outcomes/repo", headers=b).raise_for_status().json()["review_count"] == 0
        assert client.get(f"{prefix}/outcomes/repo", headers=a, params={"limit": 101}).status_code == 422


def test_fresh_chat_can_reference_an_owned_review_without_changing_idempotent_request(tmp_path):
    import json
    from dataclasses import replace
    from uuid import uuid4

    import httpx

    store = SqliteLilaStore(tmp_path / "core.sqlite3", KEY)
    calls = []

    async def provider(request):
        body = json.loads(request.content)
        calls.append(body["messages"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "Fixture reply"}}]})

    settings = replace(
        make_settings(), lila_provider_base_url="http://127.0.0.1:1234/v1", lila_provider_model_id="fixture",
    )
    app = create_app(
        settings=settings, authenticator=FakeAuthenticator(), lila_store=store,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(provider)),
    )
    a = {"Authorization": "Bearer user-a-token"}
    b = {"Authorization": "Bearer user-b-token"}
    with TestClient(app) as client:
        selection = {"workspace_id": "repo", "task_ids": [str(uuid4())], "requested_commit": "a" * 40}
        review = client.post("/v1/lila/experiences/test-receipts/select", headers=a, json=selection).json()
        payload = {"conversation_id": "fresh-chat", "message": "What did the review find?",
                   "report_review_id": review["review_id"]}
        auth_with_key = {**a, "Idempotency-Key": str(uuid4())}
        assert client.post("/v1/lila/turns", headers=auth_with_key, json=payload).status_code == 200
        assert len(calls) == 1
        assert any("no_eligible" in item["content"] and "Historical test report review" in item["content"]
                   for item in calls[0])
        assert client.post("/v1/lila/turns", headers=auth_with_key, json=payload).status_code == 200
        assert client.post("/v1/lila/turns", headers=auth_with_key,
                           json={**payload, "report_review_id": str(uuid4())}).status_code == 409
        assert len(calls) == 1
        assert client.post("/v1/lila/turns", headers=b, json=payload).status_code == 200
        assert all("Historical test report review" not in item["content"] for item in calls[1])


def test_confirmed_chat_lesson_is_used_only_for_matching_owner_and_scope(tmp_path):
    import json
    from dataclasses import replace
    from uuid import uuid4

    import httpx

    from galaxy_backend.lila_core.experience import ChatFeedback

    store = SqliteLilaStore(tmp_path / "chat-corrections.sqlite3", KEY)
    calls = []

    async def seed():
        await store.append_turn(principal_id="user-a", conversation_id="old", user_message="Progress?",
                                assistant_message="First line.\nSecond line.")
        await store.append_turn(principal_id="user-a", conversation_id="old", user_message="One line please.",
                                assistant_message="Understood.")
        return await store.record_chat_feedback("user-a", ChatFeedback(
            conversation_id="old", assistant_sequence=2, verdict="correction", correction_sequence=3,
        ))

    async def provider(request):
        body = json.loads(request.content)
        calls.append(any("Validated chat format lesson" in item["content"] for item in body["messages"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Done."}}]})

    evidence = asyncio.run(seed())
    settings = replace(
        make_settings(), lila_provider_base_url="http://127.0.0.1:1234/v1", lila_provider_model_id="fixture",
    )
    app = create_app(settings=settings, authenticator=FakeAuthenticator(), lila_store=store,
                     http_client=httpx.AsyncClient(transport=httpx.MockTransport(provider)))
    owner = {"Authorization": "Bearer user-a-token"}
    other = {"Authorization": "Bearer user-b-token"}
    path = "/v1/lila/experiences/chat-lessons/project-updates"
    payload = {"conversation_id": "new", "message": "Any news?", "lesson_scope": "project-updates"}
    with TestClient(app) as client:
        body = {"experience_id": str(evidence.experience_id), "response_format": "single_line"}
        assert client.post(f"{path}/evidence", headers=other, json=body).status_code == 404
        candidate = client.post(f"{path}/evidence", headers=owner, json=body).raise_for_status().json()
        assert client.post("/v1/lila/turns", headers=owner, json=payload).status_code == 200
        confirmation = {"revision": candidate["revision"], "response_format": "single_line"}
        lesson = client.post(f"{path}/confirm", headers=owner, json=confirmation).raise_for_status().json()
        assert client.get(path, headers=other).status_code == 404
        auth_with_key = {**owner, "Idempotency-Key": str(uuid4())}
        applied = client.post("/v1/lila/turns", headers=auth_with_key, json=payload).raise_for_status().json()
        assert applied["chat_lesson_observation"]["lesson_id"] == lesson["lesson_id"]
        assert applied["chat_lesson_observation"]["observed_matches_format"] is True
        assert client.post("/v1/lila/turns", headers=auth_with_key, json=payload).json() == applied
        assert client.post("/v1/lila/turns", headers=auth_with_key,
                           json={**payload, "lesson_scope": "other-scope"}).status_code == 409
        audit = "/v1/lila/experiences/chat-lesson-outcomes/new/4"
        assert client.get(audit, headers=owner).json() == applied["chat_lesson_observation"]
        assert client.get(audit, headers=other).status_code == 404
        procedure = {
            "kind": "self_model_fact", "domain": "procedure", "status": "evidence_backed",
            "statement": "Core can supply a confirmed response-format lesson for its scope and check the returned format.",
            "evidence": [{"conversation_id": "new", "sequence": 4}],
            "chat_lesson": {
                "lesson_id": lesson["lesson_id"], "revision": lesson["revision"], "scope": "project-updates",
            },
        }
        continuity = "/v1/lila/continuity/state"
        def transition(value):
            return {"changes": [{"record_id": "confirmed-format-procedure", "expected_revision": 0, "value": value}]}
        assert client.put(continuity, headers=owner, json=transition({
            **procedure, "statement": "Core can grant itself new permissions.",
        })).status_code == 409
        accepted = client.put(continuity, headers=owner, json=transition(procedure)).raise_for_status().json()
        assert accepted[0]["value"]["chat_lesson"] == procedure["chat_lesson"]
        assert client.post("/v1/lila/turns", headers=other, json=payload).status_code == 200
        assert client.post(f"{path}/deactivate", headers=owner, params={"revision": lesson["revision"]}).status_code == 200
        assert client.post("/v1/lila/turns", headers=owner, json=payload).status_code == 200
        self_model = client.get("/v1/lila/self-model", headers=owner).raise_for_status().json()
        recorded = next(item for item in self_model["records"] if item["record_id"] == "confirmed-format-procedure")
        assert recorded["value"]["status"] == "unknown"
    assert calls == [False, True, False, False]
    snapshot = tmp_path / "chat-lesson-audit.sqlite3"
    asyncio.run(store.backup_to(snapshot))
    restored = SqliteLilaStore(snapshot, KEY)
    historical = asyncio.run(restored.get_chat_lesson_observation("user-a", "new", 4))
    assert historical is not None and historical.revision == lesson["revision"]
    assert asyncio.run(restored.get_active_chat_lesson("user-a", "project-updates")) is None
