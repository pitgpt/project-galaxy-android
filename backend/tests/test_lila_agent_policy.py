import pytest
from pydantic import ValidationError

from galaxy_backend.lila_core.agent_planning import (
    AgentPlanProposal, PlanRejected, PolicyDenied, PolicyGate, validate_plan,
)
from galaxy_backend.lila_core.agent_tasks import AgentGoal


def goal(**kwargs):
    return AgentGoal(
        objective="Check the test README", deliverables=["README evidence"],
        acceptance=["README exists"], workspace_id="fixtures", autonomy="A1", **kwargs,
    )


def step(**kwargs):
    return {
        "id": "readme", "tool_id": "workspace.metadata", "tool_version": 1,
        "arguments": {"path": "README.md"}, "expected_result": "README exists",
        "verification": "regular_file", "timeout_seconds": 2, **kwargs,
    }


def proposal(*steps):
    return AgentPlanProposal.model_validate({"steps": list(steps)})


def test_plan_schema_rejects_repeated_steps_unavailable_tools_and_invalid_arguments():
    for candidate in (
        proposal(step(), step()),
        proposal(step(tool_id="shell.exec")),
        proposal(step(tool_version=2)),
        proposal(step(dependencies=["future"])),
        proposal(step(verification="exit_zero")),
    ):
        with pytest.raises(PlanRejected):
            validate_plan(goal(), candidate, revision=1)
    with pytest.raises(ValidationError):
        proposal(step(arguments={"path": "../README.md"}))


def test_policy_is_default_deny_and_grant_binds_exact_plan_owner_and_expiry():
    gate = PolicyGate({"owner": {"fixtures": "/test/fixtures"}})
    original = validate_plan(goal(), proposal(step()), revision=1)
    changed = validate_plan(goal(), proposal(step(arguments={"path": "NOTES.md"})), revision=2)
    options = dict(owner="owner", task_id="task", goal=goal(), plan=original, step=original.steps[0])
    with pytest.raises(PolicyDenied):
        gate.authorize(**options, grant=None, now_ms=1000)
    grant = gate.grant(
        owner="owner", task_id="task", goal=goal(), plan=original, step_ids=["readme"],
        now_ms=1000, ttl_seconds=1,
    )
    gate.authorize(**options, grant=grant, now_ms=1999)
    for overrides in (
        {"owner": "other"}, {"task_id": "other"}, {"grant": grant.model_copy(update={"revoked": True})},
        {"now_ms": 2000}, {"plan": changed, "step": changed.steps[0]},
    ):
        with pytest.raises(PolicyDenied):
            gate.authorize(**({"grant": grant, "now_ms": 1000, **options} | overrides))
    with pytest.raises(PolicyDenied):
        PolicyGate({"owner": {"fixtures": "/other/fixtures"}}).authorize(**options, grant=grant, now_ms=1000)
    gate.stop()
    with pytest.raises(PolicyDenied):
        gate.authorize(**options, grant=grant, now_ms=1000)


def test_a1_cannot_plan_the_allowlisted_test_command():
    command = proposal(step(
        tool_id="python.syntax_test", arguments={"path": "fixture.py"}, verification="exit_zero",
    ))
    with pytest.raises(PlanRejected):
        validate_plan(goal(), command, revision=1)
    a2 = goal().model_copy(update={"autonomy": "A2"})
    assert validate_plan(a2, command, revision=1).steps[0].tool_id == "python.syntax_test"
