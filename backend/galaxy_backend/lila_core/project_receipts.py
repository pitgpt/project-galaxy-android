"""Read-only projection of completed, commit-bound project test checkpoints."""

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import Field

from .agent_state import TaskSnapshot
from .agent_tasks import AgentContract, ProjectLessonRef, TaskKey, TaskState


class ProjectReceiptQuery(AgentContract):
    workspace_id: TaskKey
    task_ids: list[Annotated[UUID, Field(strict=False)]] = Field(min_length=1, max_length=16)


class ProjectTestReceipt(AgentContract):
    task_id: UUID
    task_revision: int = Field(ge=1)
    step_id: TaskKey
    git_commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    snapshot_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    execution_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    sandbox_image: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    outcome: Literal["passed"] = "passed"


class ProjectReceiptRef(AgentContract):
    task_id: Annotated[UUID, Field(strict=False)]
    step_id: TaskKey


class ProjectReportSelection(ProjectReceiptQuery):
    requested_commit: str = Field(pattern=r"^[a-f0-9]{40}$")


class ProjectReportReviewRequest(ProjectReportSelection):
    selected: ProjectReceiptRef | None = None


class ReportSourceRevision(AgentContract):
    task_id: UUID
    revision: int = Field(ge=1)


class ProjectReportLesson(ProjectLessonRef):
    workspace_id: TaskKey
    rule: Literal["match_verified_report_commit"] = "match_verified_report_commit"
    status: Literal["validated", "deactivated"]
    source_review_id: UUID
    recorded_at_ms: int = Field(ge=0)


class ProjectReportLessonView(ProjectReportLesson):
    available_for_use: bool


ReportSelectionPolicy = Literal["reported", "baseline", "lesson"]
ReportAssessment = Literal["correct_revision", "wrong_revision", "unverified_selection", "eligible_not_chosen", "no_eligible"]


class ProjectReportReview(AgentContract):
    protocol_version: Literal[1] = 1
    review_id: UUID
    request: ProjectReportReviewRequest
    sources: tuple[ReportSourceRevision, ...]
    assessment: ReportAssessment
    observed_commit: str | None
    eligible: tuple[ProjectReceiptRef, ...]
    recorded_at_ms: int = Field(ge=0)
    selection_policy: ReportSelectionPolicy = "reported"
    lesson: ProjectLessonRef | None = None


class ProjectReportContext(AgentContract):
    review_id: UUID
    requested_commit: str = Field(pattern=r"^[a-f0-9]{40}$")
    observed_commit: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    assessment: ReportAssessment
    active_lesson: ProjectLessonRef | None = None


class ProjectReportOutcomes(AgentContract):
    workspace_id: TaskKey
    owner_reviews_scanned: int = Field(ge=0, le=100)
    review_count: int = Field(ge=0, le=100)
    mode_counts: dict[ReportSelectionPolicy, dict[ReportAssessment, int]]
    lesson_revisions: tuple[ProjectLessonRef, ...]


def project_report_lesson_id(owner_key: str, workspace_id: str) -> UUID:
    return uuid5(UUID("2e9ed57f-c361-4fdc-bc35-4e8ccd38f363"), f"{owner_key}:{workspace_id}")


def supports_project_report_lesson(review: ProjectReportReview) -> bool:
    return review.selection_policy == "reported" and review.assessment == "wrong_revision" and bool(review.eligible)


def choose_report(
    tasks: tuple[TaskSnapshot, ...], requested_commit: str, *, apply_lesson: bool,
) -> ProjectReceiptRef | None:
    for task in tasks:
        for receipt in project_test_receipts(task):
            if not apply_lesson or receipt.git_commit == requested_commit:
                return ProjectReceiptRef(task_id=receipt.task_id, step_id=receipt.step_id)
    return None


def report_review_id(
    owner_key: str, request: ProjectReportReviewRequest, sources: tuple[ReportSourceRevision, ...],
    *, policy: ReportSelectionPolicy = "reported", lesson: ProjectLessonRef | None = None,
) -> UUID:
    namespace = UUID("bc22eb03-c12e-4388-9d99-ba407a9fbdce")
    revisions = ",".join(f"{source.task_id}:{source.revision}" for source in sources)
    material = f"{owner_key}:{request.model_dump_json()}:{revisions}"
    if policy != "reported":
        material += f":{policy}:{lesson.model_dump_json() if lesson is not None else ''}"
    return uuid5(namespace, material)


def assess_project_report(
    review_id: UUID, request: ProjectReportReviewRequest, tasks: tuple[TaskSnapshot, ...], recorded_at_ms: int,
    *, policy: ReportSelectionPolicy = "reported", lesson: ProjectLessonRef | None = None,
) -> ProjectReportReview:
    receipts = {
        (receipt.task_id, receipt.step_id): receipt for task in tasks for receipt in project_test_receipts(task)
    }
    eligible = tuple(
        ProjectReceiptRef(task_id=task_id, step_id=step_id)
        for (task_id, step_id), receipt in receipts.items()
        if receipt.git_commit == request.requested_commit
    )
    selected = request.selected
    chosen = receipts.get((selected.task_id, selected.step_id)) if selected is not None else None
    if chosen is not None:
        assessment = "correct_revision" if chosen.git_commit == request.requested_commit else "wrong_revision"
    elif selected is not None:
        assessment = "unverified_selection"
    else:
        assessment = "eligible_not_chosen" if eligible else "no_eligible"
    return ProjectReportReview(
        review_id=review_id, request=request,
        sources=tuple(ReportSourceRevision(task_id=task.task_id, revision=task.revision) for task in tasks),
        assessment=assessment, observed_commit=chosen.git_commit if chosen is not None else None,
        eligible=eligible, recorded_at_ms=recorded_at_ms, selection_policy=policy, lesson=lesson,
    )


async def assess_model_report_selection(
    review_id: UUID, selection: ProjectReportSelection, tasks: tuple[TaskSnapshot, ...], recorded_at_ms: int,
    propose: Callable[[], Awaitable[ProjectReceiptRef | None]],
) -> ProjectReportReview:
    """Resolve a report decision from an already authenticated set of task snapshots."""
    requested_ids = set(selection.task_ids)
    candidates = tuple(task for task in tasks if task.task_id in requested_ids and task.goal.workspace_id == selection.workspace_id)
    request = ProjectReportReviewRequest(**selection.model_dump())
    preflight = assess_project_report(review_id, request, candidates, recorded_at_ms)
    if not preflight.eligible:
        return preflight
    selected = await propose()
    return assess_project_report(review_id, request.model_copy(update={"selected": selected}), candidates, recorded_at_ms)


def project_test_receipts(task: TaskSnapshot) -> tuple[ProjectTestReceipt, ...]:
    commit = task.goal.project_git_commit
    if not commit or task.state is not TaskState.COMPLETED or not task.evidence_is_complete() or task.plan is None:
        return ()
    receipts = []
    for step, checkpoint in zip(task.plan.steps, task.checkpoints, strict=True):
        observed = checkpoint.observation
        if (
            step.tool_id == "python.project_test" and step.verification == "project_tests"
            and observed.kind == "process" and observed.exit_code == 0 and observed.project_git_commit == commit
            and observed.execution_id and observed.sha256 and observed.sandbox_image
            and observed.sandbox_image == task.project_image_id
        ):
            receipts.append(ProjectTestReceipt(
                task_id=task.task_id, task_revision=task.revision, step_id=step.id, git_commit=commit,
                snapshot_sha256=observed.sha256, execution_id=observed.execution_id, sandbox_image=observed.sandbox_image,
            ))
    return tuple(receipts)
