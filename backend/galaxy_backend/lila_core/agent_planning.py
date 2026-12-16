"""Deterministic plan validation and authorization, independent of inference."""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from types import MappingProxyType
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StringConstraints, ValidationError, field_validator

from .agent_tasks import AgentContract, AgentGoal, PlanningLessonRef, TaskKey, TaskText


class PlanRejected(ValueError):
    """A proposal cannot be represented as a supported, bounded plan."""


class PolicyDenied(RuntimeError):
    """Current owner permissions do not authorize the exact action."""


_PATH_COMPONENT = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_. -]{0,127}\Z")
_DEVICE_NAMES = frozenset({"con", "aux", "prn", "nul", *(f"com{i}" for i in range(10)),
                           *(f"lpt{i}" for i in range(10))})
_SENSITIVE_NAMES = frozenset({"id_rsa", "id_ed25519", "credentials", "secrets", "kubeconfig"})
_SENSITIVE_SUFFIXES = frozenset({"env", "pem", "pfx", "p12", "key", "sqlite", "sqlite3", "db"})


class WorkspacePath(AgentContract):
    path: Annotated[str, StringConstraints(min_length=1, max_length=240)]

    @field_validator("path")
    @classmethod
    def safe_relative_path(cls, value: str) -> str:
        if value == ".":
            return value
        parts = value.split("/")
        if len(parts) > 12:
            raise ValueError("Path exceeds the supported depth")
        for part in parts:
            stem, _, suffix = part.lower().partition(".")
            if (
                not _PATH_COMPONENT.fullmatch(part) or part.endswith((".", " "))
                or stem.rstrip(" .") in _DEVICE_NAMES | _SENSITIVE_NAMES
                or suffix.rsplit(".", 1)[-1] in _SENSITIVE_SUFFIXES
            ):
                raise ValueError("Path is outside the supported workspace scope")
        return value


class PlanStep(AgentContract):
    id: TaskKey
    tool_id: TaskKey
    tool_version: int = Field(ge=1, le=100)
    arguments: WorkspacePath
    dependencies: list[TaskKey] = Field(default_factory=list, max_length=16)
    expected_result: TaskText
    verification: TaskKey
    timeout_seconds: int = Field(ge=1, le=30)
    retry_limit: int = Field(default=0, ge=0, le=2)


class AgentPlanProposal(AgentContract):
    protocol_version: Literal[1] = 1
    steps: list[PlanStep] = Field(min_length=1, max_length=16)


class AgentPlan(AgentPlanProposal):
    plan_id: UUID
    revision: int = Field(ge=1, le=3)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    planning_lesson: PlanningLessonRef | None = None
    recovery_generation: UUID | None = None


@dataclass(frozen=True)
class ToolContract:
    version: int
    capability: str
    verification: frozenset[str]
    timeout_seconds: int
    output_bytes: int
    risk: Literal["low", "moderate"] = "low"
    side_effects: Literal["none", "workspace_create"] = "none"
    idempotent: bool = True
    cancellable: bool = True


TOOL_CONTRACTS = MappingProxyType({
    "workspace.inspect": ToolContract(1, "workspace.read", frozenset({"directory"}), 5, 8192),
    "workspace.metadata": ToolContract(1, "workspace.read", frozenset({"regular_file", "directory"}), 5, 1024),
    "workspace.read": ToolContract(1, "workspace.read", frozenset({"sha256"}), 5, 8192),
    "python.syntax_test": ToolContract(1, "workspace.test", frozenset({"exit_zero"}), 10, 1024, risk="moderate"),
    "workspace.create_empty": ToolContract(
        1, "workspace.create", frozenset({"created_empty_file"}), 5, 1024,
        risk="moderate", side_effects="workspace_create", idempotent=False, cancellable=False,
    ),
    "git.info": ToolContract(1, "workspace.read", frozenset({"git_head"}), 5, 1024),
    "git.status": ToolContract(1, "workspace.read", frozenset({"git_status"}), 10, 1024),
    "git.diff": ToolContract(1, "workspace.read", frozenset({"git_diff"}), 10, 1024),
    "python.project_build": ToolContract(1, "workspace.project", frozenset({"project_build"}), 30, 1024, risk="moderate"),
    "python.project_test": ToolContract(1, "workspace.project", frozenset({"project_tests"}), 30, 1024, risk="moderate"),
})


def _digest(goal: AgentGoal, plan: AgentPlan) -> str:
    goal_data = goal.model_dump(mode="json")
    for requirement in goal_data["evidence"]:
        # Preserve digest compatibility for existing plans and grants.
        if requirement["expected_git_commit"] is None:
            del requirement["expected_git_commit"]
    plan_data = plan.model_dump(mode="json", exclude={"digest"})
    if plan.planning_lesson is None:
        del plan_data["planning_lesson"]
    if plan.recovery_generation is None:
        del plan_data["recovery_generation"]
    payload = {
        "goal": goal_data,
        "plan": plan_data,
    }
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False,
    ).encode("ascii")).hexdigest()


def validate_plan(
    goal: AgentGoal, proposal: AgentPlanProposal, *, revision: int, plan_id: UUID | None = None,
    planning_lesson: PlanningLessonRef | None = None,
    recovery_generation: UUID | None = None,
) -> AgentPlan:
    if not 1 <= revision <= 3 or len(proposal.steps) > goal.budget.steps:
        raise PlanRejected("Plan exceeds its step or revision budget")
    seconds = output_bytes = 0
    seen: set[str] = set()
    creation_paths: set[str] = set()
    for step in proposal.steps:
        contract = TOOL_CONTRACTS.get(step.tool_id)
        if (
            contract is None or step.tool_version != contract.version
            or step.timeout_seconds > contract.timeout_seconds or step.verification not in contract.verification
        ):
            raise PlanRejected("Unsupported tool, version, verification or timeout")
        if contract.capability == "workspace.test" and (
            goal.autonomy != "A2" or not step.arguments.path.lower().endswith(".py")
        ):
            raise PlanRejected("The approved syntax test only accepts Python source under A2")
        if contract.capability == "workspace.project" and (
            goal.autonomy != "A2" or step.arguments.path != "." or step.retry_limit
        ):
            raise PlanRejected("Project commands require A2, a registered root and no automatic retries")
        if (step.tool_id == "git.diff" and step.arguments.path == ".") or (
            step.tool_id == "git.info" and step.arguments.path != "."
        ):
            raise PlanRejected("Git diff requires a file and Git information requires the workspace root")
        if contract.side_effects != "none":
            path = step.arguments.path
            if (
                goal.autonomy != "A2" or step.retry_limit or path == "." or path.casefold() in creation_paths
                or not any(item.path == path and item.check == step.verification for item in goal.evidence)
            ):
                raise PlanRejected("Creation requires an explicit owner path, A2 and no automatic retries")
            creation_paths.add(path.casefold())
        if step.id in seen or not set(step.dependencies) <= seen:
            raise PlanRejected("Steps must have unique identifiers and use earlier dependencies")
        try:
            WorkspacePath.model_validate(step.arguments.model_dump())
        except ValidationError:
            raise PlanRejected("Unsupported tool arguments") from None
        seen.add(step.id)
        seconds += step.timeout_seconds * (step.retry_limit + 1)
        output_bytes += contract.output_bytes * (step.retry_limit + 1)
    if seconds > goal.budget.seconds or output_bytes > goal.budget.output_bytes:
        raise PlanRejected("Plan exceeds the owner's time or output budget")
    plan = AgentPlan(
        plan_id=plan_id or uuid4(), revision=revision, steps=proposal.steps,
        digest="0" * 64, planning_lesson=planning_lesson, recovery_generation=recovery_generation,
    )
    return plan.model_copy(update={"digest": _digest(goal, plan)}, deep=True)


class StepGrant(AgentContract):
    grant_id: UUID
    owner: str = Field(min_length=1, max_length=256)
    task_id: str = Field(min_length=1, max_length=36)
    plan_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    workspace_id: TaskKey
    workspace_binding: str = Field(pattern=r"^[a-f0-9]{64}$")
    project_image: str | None = Field(default=None, pattern=r"^sha256:[a-f0-9]{64}$")
    step_ids: list[TaskKey] = Field(min_length=1, max_length=16)
    expires_ms: int = Field(ge=0)
    revoked: bool = False


class PolicyGate:
    def __init__(
        self, owner_workspaces: dict[str, dict[str, str]], *, stop_file: Path | None = None,
        project_image: str | None = None,
    ) -> None:
        self._owner_workspaces = {
            owner: {key: hashlib.sha256(root.encode("utf-8")).hexdigest() for key, root in roots.items()}
            for owner, roots in owner_workspaces.items()
        }
        self._stopped = Event()
        self._stop_file = stop_file
        self._project_image = project_image

    def stop(self) -> None:
        self._stopped.set()

    def workspace_binding(self, owner: str, workspace: str | None) -> str | None:
        return self._owner_workspaces.get(owner, {}).get(workspace) if workspace is not None else None

    def is_stopped(self) -> bool:
        if self._stopped.is_set() or self._stop_file is None:
            return self._stopped.is_set()
        from .agent_workspace import stop_marker_present

        if stop_marker_present(self._stop_file):
            self.stop()
        return self._stopped.is_set()

    def _check_scope(self, owner: str, goal: AgentGoal, plan: AgentPlan) -> None:
        if (
            self.is_stopped() or goal.autonomy not in {"A1", "A2"}
            or goal.workspace_id not in self._owner_workspaces.get(owner, ())
            or not hmac.compare_digest(_digest(goal, plan), plan.digest)
        ):
            raise PolicyDenied("Execution is outside the authorized owner scope")

    def grant(
        self, *, owner: str, task_id: str, goal: AgentGoal, plan: AgentPlan,
        step_ids: list[str], now_ms: int, ttl_seconds: int,
    ) -> StepGrant:
        self._check_scope(owner, goal, plan)
        if (
            not 1 <= ttl_seconds <= 600 or not step_ids
            or len(step_ids) != len(set(step_ids))
            or not set(step_ids) <= {step.id for step in plan.steps}
        ):
            raise PolicyDenied("Grant duration or step scope is invalid")
        project_steps = any(
            step.id in step_ids and TOOL_CONTRACTS[step.tool_id].capability == "workspace.project"
            for step in plan.steps
        )
        if project_steps and self._project_image is None:
            raise PolicyDenied("Project isolation is unavailable")
        return StepGrant(
            grant_id=uuid4(), owner=owner, task_id=task_id, plan_digest=plan.digest,
            workspace_id=goal.workspace_id,
            workspace_binding=self._owner_workspaces[owner][goal.workspace_id],
            project_image=self._project_image if project_steps else None,
            step_ids=step_ids, expires_ms=now_ms + ttl_seconds * 1000,
        )

    def authorize(
        self, *, owner: str, task_id: str, goal: AgentGoal, plan: AgentPlan,
        step: PlanStep, grant: StepGrant | None, now_ms: int,
    ) -> None:
        self._check_scope(owner, goal, plan)
        contract = TOOL_CONTRACTS.get(step.tool_id)
        if (
            grant is None or grant.revoked or now_ms >= grant.expires_ms
            or owner != grant.owner or task_id != grant.task_id
            or goal.workspace_id != grant.workspace_id or plan.digest != grant.plan_digest
            or grant.workspace_binding != self._owner_workspaces[owner][goal.workspace_id]
            or step not in plan.steps or step.id not in grant.step_ids
            or contract is None or step.tool_version != contract.version
            or (contract.capability == "workspace.project" and (
                self._project_image is None or grant.project_image != self._project_image
            ))
            or (
                contract.capability != "workspace.read"
                and (contract.capability not in {"workspace.test", "workspace.create", "workspace.project"}
                     or goal.autonomy != "A2")
            )
        ):
            raise PolicyDenied("No active grant matches this tool invocation")
