"""Authenticated access to an owner's Core experience records."""

import sqlite3
from collections.abc import Awaitable
from typing import Annotated, Callable
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path as FieldPath, Query, Request, Response

from .agent_tasks import TaskConflict, TaskKey
from .chat_lessons import ChatLesson, ChatLessonConfirmation, ChatLessonConflict, ChatLessonObservation, ChatLessonProposal
from .experience import ChatExperience, ChatFeedback, TaskExperience
from .project_receipts import (
    ProjectReceiptQuery, ProjectReportLessonView, ProjectReportOutcomes, ProjectReportReview, ProjectReportReviewRequest,
    ProjectReportSelection, ProjectTestReceipt,
)
from .reflection import TaskExperienceReview, TaskReflection
from .sqlite_store import SqliteLilaStore
from .workspace_lessons import WorkspaceChecksumLesson


def experience_router(current_user: Callable) -> APIRouter:
    router = APIRouter(prefix="/v1/lila/experiences")
    Owner = Annotated[str, Depends(current_user)]

    async def require_store(request: Request, owner: Owner) -> SqliteLilaStore:
        store = request.app.state.lila_store
        if not isinstance(store, SqliteLilaStore):
            raise HTTPException(503, "Experience storage is not configured")
        await request.app.state.lila_turn_result_rate_limiter.check(owner)
        return store

    Store = Annotated[SqliteLilaStore, Depends(require_store)]

    def workspace_binding(request: Request, owner: str, workspace: str) -> str:
        runtime = request.app.state.lila_agent_runtime
        binding = runtime.execution.policy.workspace_binding(owner, workspace) if runtime is not None else None
        if binding is None:
            raise HTTPException(404, "Workspace lesson not found")
        return binding

    @router.get("/workspace-checksum-lessons/{workspace}", response_model=WorkspaceChecksumLesson)
    async def get_workspace_lesson(request: Request, workspace: TaskKey, owner: Owner, store: Store):
        binding = workspace_binding(request, owner, workspace)
        try:
            lesson = await store.get_workspace_checksum_lesson(owner, workspace, binding)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Workspace lesson storage is temporarily unavailable") from None
        if lesson is None:
            raise HTTPException(404, "Workspace lesson not found")
        return lesson

    @router.post("/workspace-checksum-lessons/{workspace}/deactivate", response_model=WorkspaceChecksumLesson)
    async def deactivate_workspace_lesson(
        request: Request, workspace: TaskKey, revision: Annotated[int, Query(ge=1, le=2**63 - 1)],
        owner: Owner, store: Store,
    ):
        binding = workspace_binding(request, owner, workspace)
        try:
            lesson = await store.deactivate_workspace_checksum_lesson(owner, workspace, binding, revision)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Workspace lesson storage is temporarily unavailable") from None
        if lesson is None:
            raise HTTPException(409, "Workspace lesson is absent or has changed")
        return lesson

    @router.get("", response_model=list[TaskExperience])
    async def list_experiences(owner: Owner, store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 20):
        try:
            return await store.list_experiences(owner, limit=limit)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Experience storage is temporarily unavailable") from None

    @router.get("/tasks/{task_id}/{revision}", response_model=TaskExperienceReview)
    async def task_review(task_id: UUID, revision: Annotated[int, FieldPath(ge=1,le=2**63-1)],
                          response: Response, owner: Owner, store: Store):
        try:
            review=await store.get_task_experience_review(owner,task_id,revision)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503,"Task experience is temporarily unavailable") from None
        if review is None:
            raise HTTPException(404,"Task experience not found")
        response.headers["Cache-Control"]="no-store"
        return review

    @router.get("/chat-feedback", response_model=list[ChatExperience])
    async def list_chat_feedback(owner: Owner, store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 20):
        try:
            return await store.list_chat_feedback(owner, limit=limit)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Experience storage is temporarily unavailable") from None

    @router.post("/chat-feedback", response_model=ChatExperience, status_code=201)
    async def record_chat_feedback(feedback: ChatFeedback, owner: Owner, store: Store):
        try:
            result = await store.record_chat_feedback(owner, feedback)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Experience storage is temporarily unavailable") from None
        if result is None:
            raise HTTPException(404, "Feedback source not found")
        return result

    async def chat_lesson_result(operation: Awaitable[ChatLesson | None]) -> ChatLesson:
        try:
            lesson = await operation
        except ChatLessonConflict:
            raise HTTPException(409, "Chat lesson needs the current revision and available evidence") from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Chat lesson storage is temporarily unavailable") from None
        if lesson is None:
            raise HTTPException(404, "Chat lesson or supporting correction not found")
        return lesson

    @router.get("/chat-lessons/{scope}", response_model=ChatLesson)
    async def get_chat_lesson(scope: TaskKey, owner: Owner, store: Store):
        return await chat_lesson_result(store.get_chat_lesson(owner, scope))

    @router.post("/chat-lessons/{scope}/evidence", response_model=ChatLesson, status_code=201)
    async def propose_chat_lesson(scope: TaskKey, proposal: ChatLessonProposal, owner: Owner, store: Store):
        return await chat_lesson_result(store.propose_chat_lesson(owner, scope, proposal))

    @router.post("/chat-lessons/{scope}/confirm", response_model=ChatLesson)
    async def confirm_chat_lesson(scope: TaskKey, confirmation: ChatLessonConfirmation, owner: Owner, store: Store):
        return await chat_lesson_result(store.confirm_chat_lesson(
            owner, scope, confirmation.revision, confirmation.response_format,
        ))

    @router.post("/chat-lessons/{scope}/deactivate", response_model=ChatLesson)
    async def deactivate_chat_lesson(
        scope: TaskKey, owner: Owner, store: Store, revision: Annotated[int, Query(ge=1, le=2**63 - 1)],
    ):
        return await chat_lesson_result(store.deactivate_chat_lesson(owner, scope, revision))

    @router.get("/chat-lesson-outcomes/{conversation}/{sequence}", response_model=ChatLessonObservation)
    async def get_chat_lesson_observation(
        conversation: Annotated[str, FieldPath(min_length=1, max_length=128)],
        sequence: Annotated[int, FieldPath(ge=2, le=2**63 - 1)], owner: Owner, store: Store,
    ):
        try:
            observation = await store.get_chat_lesson_observation(owner, conversation, sequence)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Chat lesson outcomes are temporarily unavailable") from None
        if observation is None:
            raise HTTPException(404, "Chat lesson outcome not found")
        return observation

    @router.post("/test-receipts/lookup", response_model=list[ProjectTestReceipt])
    async def lookup_test_receipts(query: ProjectReceiptQuery, owner: Owner, store: Store):
        try:
            return await store.load_project_test_receipts(owner, query.workspace_id, query.task_ids)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Test receipts are temporarily unavailable") from None

    @router.post("/test-receipts/reviews", response_model=ProjectReportReview, status_code=201)
    async def record_report_review(query: ProjectReportReviewRequest, owner: Owner, store: Store):
        try:
            return await store.record_project_report_review(owner, query)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report review storage is temporarily unavailable") from None

    @router.get("/test-receipts/reviews/{review_id}", response_model=ProjectReportReview)
    async def get_report_review(review_id: UUID, owner: Owner, store: Store):
        try:
            review = await store.get_project_report_review(owner, review_id)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report review storage is temporarily unavailable") from None
        if review is None:
            raise HTTPException(404, "Report review not found")
        return review

    @router.post("/test-receipts/select", response_model=ProjectReportReview)
    async def select_report(selection: ProjectReportSelection, owner: Owner, store: Store, apply_lessons: bool = True):
        try:
            return await store.choose_project_report(owner, selection, apply_lessons=apply_lessons)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report selection is temporarily unavailable") from None

    @router.get("/test-receipts/lessons/{workspace}", response_model=ProjectReportLessonView)
    async def get_report_lesson(workspace: TaskKey, owner: Owner, store: Store):
        try:
            lesson = await store.get_project_report_lesson(owner, workspace)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report lesson storage is temporarily unavailable") from None
        if lesson is None:
            raise HTTPException(404, "Report lesson not found")
        return lesson

    @router.post("/test-receipts/lessons/{workspace}/deactivate", response_model=ProjectReportLessonView)
    async def deactivate_report_lesson(
        workspace: TaskKey, revision: Annotated[int, Query(ge=1, le=2**63 - 1)], owner: Owner, store: Store,
    ):
        try:
            lesson = await store.deactivate_project_report_lesson(owner, workspace, revision)
        except TaskConflict:
            raise HTTPException(409, "Report lesson revision has changed") from None
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report lesson storage is temporarily unavailable") from None
        if lesson is None:
            raise HTTPException(404, "Report lesson not found")
        return ProjectReportLessonView(**lesson.model_dump(), available_for_use=False)

    @router.get("/test-receipts/outcomes/{workspace}", response_model=ProjectReportOutcomes)
    async def report_outcomes(workspace: TaskKey, owner: Owner, store: Store,
                              limit: Annotated[int, Query(ge=1, le=100)] = 100):
        try:
            return await store.project_report_outcomes(owner, workspace, limit=limit)
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Report outcomes are temporarily unavailable") from None

    async def find_reflection(store: Store, owner: Owner, experience_id: UUID, action: str) -> TaskReflection:
        try:
            if action == "read":
                result = await store.get_reflection(owner, experience_id)
            else:
                result = await store.resolve_task_reflection(owner, experience_id, cancel=action == "cancel")
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            raise HTTPException(503, "Reflection storage is temporarily unavailable") from None
        if result is None:
            raise HTTPException(404, "Reflection not found")
        return result

    @router.get("/{experience_id}/reflection", response_model=TaskReflection)
    async def get_reflection(experience_id: UUID, owner: Owner, store: Store):
        return await find_reflection(store, owner, experience_id, "read")

    @router.post("/{experience_id}/reflection", response_model=TaskReflection)
    async def reflect(experience_id: UUID, owner: Owner, store: Store):
        return await find_reflection(store, owner, experience_id, "reflect")

    @router.post("/{experience_id}/reflection/cancel", response_model=TaskReflection)
    async def cancel_reflection(experience_id: UUID, owner: Owner, store: Store):
        result = await find_reflection(store, owner, experience_id, "cancel")
        if result.status != "cancelled":
            raise HTTPException(409, "Reflection already completed")
        return result

    return router
