"""Authenticated task controls using the Core principal and store."""

import sqlite3
from typing import Annotated, Callable, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import Field

from .agent_state import TaskView
from .agent_tasks import AgentContract, AgentGoal, TaskConflict, TaskState
from .agent_planning import PlanRejected, PolicyDenied, TOOL_CONTRACTS
from .agent_runtime import AgentRuntime
from .sqlite_store import SqliteLilaStore


class TaskDirectorySummary(AgentContract):
    task_id: UUID
    revision: int = Field(ge=1)
    identity_revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)
    state: TaskState
    objective: str = Field(min_length=1,max_length=2048)
    autonomy: Literal["A0","A1","A2"]
    conversation_id: str | None = Field(default=None,max_length=128)
    checkpoint_count: int = Field(ge=0,le=16)
    plan_steps: int = Field(ge=0,le=16)
    active_step: str | None = None
    error_code: str | None = None


class TaskDirectoryPage(AgentContract):
    tasks: list[TaskDirectorySummary] = Field(max_length=50)
    next_cursor: UUID | None = None


class TaskEventSummary(AgentContract):
    revision: int = Field(ge=1)
    recorded_at_ms: int = Field(ge=0)
    state: TaskState
    active_step: str | None = None
    checkpoint_count: int = Field(ge=0,le=16)
    error_code: str | None = None


class TaskEventPage(AgentContract):
    task_id: UUID
    events: list[TaskEventSummary] = Field(max_length=50)
    next_after: int | None = Field(default=None,ge=1)


class TaskExecutionOptions(AgentContract):
    workspaces: list[str] = Field(max_length=8)
    checks: list[str] = Field(max_length=32)


class TaskRevisionRequest(AgentContract):
    revision: int = Field(ge=1)


class ApprovalRequest(TaskRevisionRequest):
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    decision: Literal["approve", "reject", "revoke"]
    ttl_seconds: int = Field(default=120, ge=1, le=600)


class PrivateTaskRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid task request") from None
            except TaskConflict:
                raise HTTPException(409, "Task request conflicts with stored state") from None
            except PolicyDenied:
                raise HTTPException(403, "Task is outside the authorized workspace scope") from None
            except PlanRejected:
                raise HTTPException(422, "Task does not have a supported plan or verification contract") from None
            except LookupError:
                raise HTTPException(404, "Task not found") from None
            except (OSError, sqlite3.Error, ValueError, RuntimeError):
                raise HTTPException(503, "Task storage is temporarily unavailable") from None

        return handle


def task_router(current_user: Callable) -> APIRouter:
    router = APIRouter(prefix="/v1/lila/tasks", route_class=PrivateTaskRoute)
    Owner = Annotated[str, Depends(current_user)]

    async def require_store(request: Request, owner: Owner) -> SqliteLilaStore:
        store = request.app.state.lila_store
        if not isinstance(store, SqliteLilaStore):
            raise HTTPException(503, "Task storage is not configured")
        await request.app.state.lila_turn_result_rate_limiter.check(owner)
        return store

    Store = Annotated[SqliteLilaStore, Depends(require_store)]

    def require_runtime(request: Request, owner: str) -> AgentRuntime:
        runtime = request.app.state.lila_agent_runtime
        if runtime is None:
            raise HTTPException(503, "Task execution is not configured")
        if owner not in runtime.execution.roots:
            raise HTTPException(403, "Task execution is not enabled for this owner")
        return runtime

    @router.get("/workspaces", response_model=list[str])
    async def workspaces(request: Request, owner: Owner, store: Store):
        return sorted(require_runtime(request, owner).execution.roots[owner])

    @router.get("/checks", response_model=list[str])
    async def evidence_checks(request: Request, owner: Owner, store: Store):
        projects = require_runtime(request, owner).execution.project_runner is not None
        return sorted({
            check for contract in TOOL_CONTRACTS.values()
            if projects or contract.capability != "workspace.project"
            for check in contract.verification
        })

    @router.get("/execution-options",response_model=TaskExecutionOptions)
    async def execution_options(request:Request,response:Response,owner:Owner,store:Store,
                                autonomy:Literal["A1","A2"]="A1"):
        runtime=require_runtime(request,owner)
        # Match the planner's mode-specific capabilities. Project tools require
        # an already configured runner; no permissions are granted by discovery.
        projects=runtime.execution.project_runner is not None
        response.headers["Cache-Control"]="no-store"
        return TaskExecutionOptions(workspaces=sorted(runtime.execution.roots[owner]),checks=sorted({
            check for contract in TOOL_CONTRACTS.values()
            if (autonomy=="A2" or contract.capability=="workspace.read")
            and (projects or contract.capability!="workspace.project")
            for check in contract.verification
        }))

    @router.post("", response_model=TaskView, status_code=201)
    async def create_task(
        request: Request, goal: AgentGoal, owner: Owner, store: Store,
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        runtime = request.app.state.lila_agent_runtime
        if runtime is not None:
            runtime = require_runtime(request, owner)
            if goal.autonomy != "A0" and goal.workspace_id not in runtime.execution.roots[owner]:
                raise PolicyDenied("Unknown workspace")
        task = await store.create_agent_task(owner, str(idempotency_key), goal)
        if runtime is not None:
            runtime.wake()
        return task

    @router.get("", response_model=list[TaskView])
    async def list_tasks(
        owner: Owner, store: Store, cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        return await store.list_agent_tasks(owner, limit=limit, cursor=cursor)

    @router.get("/directory", response_model=TaskDirectoryPage)
    async def task_directory(
        owner: Owner, store: Store, response: Response, cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1,le=50)] = 25,
    ):
        # No plan arguments, capabilities, grants or leases are returned in a list.
        rows=await store.list_agent_tasks(owner,limit=limit+1,cursor=cursor)
        shown=rows[:limit]
        response.headers["Cache-Control"]="no-store"
        return TaskDirectoryPage(tasks=[
            TaskDirectorySummary(task_id=row.task_id,revision=row.revision,identity_revision=row.identity_revision,
                recorded_at_ms=row.recorded_at_ms,state=row.state,objective=row.goal.objective,
                autonomy=row.goal.autonomy,conversation_id=row.goal.conversation_id,checkpoint_count=len(row.checkpoints),
                plan_steps=len(row.plan.steps) if row.plan is not None else 0,
                active_step=row.active_step,error_code=row.error_code)
            for row in shown],next_cursor=shown[-1].task_id if len(rows)>limit else None)

    @router.get("/{task_id}", response_model=TaskView)
    async def inspect_task(task_id: UUID, owner: Owner, store: Store):
        task = await store.get_agent_task(owner, task_id)
        if task is None:
            raise HTTPException(404, "Task not found")
        return task

    @router.get("/{task_id}/events", response_model=list[TaskView])
    async def inspect_events(
        task_id: UUID, owner: Owner, store: Store,
        after: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        await inspect_task(task_id, owner, store)
        return await store.list_agent_task_events(owner, task_id, after=after, limit=limit)

    @router.get("/{task_id}/event-directory", response_model=TaskEventPage)
    async def task_event_directory(
        task_id: UUID, owner: Owner, store: Store, response: Response,
        after: Annotated[int, Query(ge=0,le=2**63-1)] = 0,
        limit: Annotated[int, Query(ge=1,le=50)] = 25,
    ):
        await inspect_task(task_id,owner,store)
        rows=await store.list_agent_task_events(owner,task_id,after=after,limit=limit+1)
        shown=rows[:limit]
        response.headers["Cache-Control"]="no-store"
        return TaskEventPage(task_id=task_id,events=[
            TaskEventSummary(revision=row.revision,recorded_at_ms=row.recorded_at_ms,state=row.state,
                active_step=row.active_step,checkpoint_count=len(row.checkpoints),error_code=row.error_code)
            for row in shown],next_after=shown[-1].revision if len(rows)>limit else None)

    @router.post("/{task_id}/cancel", response_model=TaskView)
    async def cancel_task(task_id: UUID, change: TaskRevisionRequest, owner: Owner, store: Store):
        return await store.cancel_agent_task(owner, task_id, change.revision)

    @router.post("/{task_id}/approvals", response_model=TaskView)
    async def review_task(task_id: UUID, review: ApprovalRequest, request: Request, owner: Owner, store: Store):
        task = await inspect_task(task_id, owner, store)
        runtime = require_runtime(request, owner)
        if task.revision != review.revision or task.plan is None or task.plan.digest != review.digest:
            raise TaskConflict("Approval no longer matches the task")
        if review.decision == "approve":
            task = await runtime.execution.approve(owner, task, review.digest, ttl_seconds=review.ttl_seconds)
            runtime.wake()
            return task
        if review.decision == "reject" and task.state is TaskState.AWAITING_APPROVAL:
            return await runtime.change(owner, task, TaskState.CANCELLED, grant=None)
        if review.decision == "revoke" and task.grant is not None:
            return await runtime.change(owner, task, TaskState.AWAITING_APPROVAL, grant=None)
        raise TaskConflict("This task has no matching approval to reject or revoke")

    @router.post("/{task_id}/{action}", response_model=TaskView)
    async def control_task(
        task_id: UUID, action: Literal["pause", "resume", "replan"],
        change: TaskRevisionRequest, request: Request, owner: Owner, store: Store,
    ):
        task = await inspect_task(task_id, owner, store)
        runtime = require_runtime(request, owner)
        if task.revision != change.revision:
            raise TaskConflict("Task revision has changed")
        if action == "replan":
            return await runtime.request_replan(owner, task)
        if action == "pause":
            return await runtime.change(owner, task, TaskState.PAUSED)
        if task.state is not TaskState.PAUSED:
            raise TaskConflict("Only paused tasks can be resumed")
        if task.grant is None:
            return await runtime.change(owner, task, TaskState.AWAITING_APPROVAL)
        return await runtime.change(owner, task, TaskState.QUEUED)

    return router
