"""Application orchestration for one authenticated Lila Core turn."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from .adapters import ModelAdapter, ModelAdapterContractError, ModelProviderRejected
from .chat_lessons import ChatLessonObservation, matches_response_format
from .context import AssembledContext, ContextAssembler
from .contracts import CoreTurnRequest, CoreTurnResponse
from .continuity import RuntimeSelfModel
from .memory import ConversationHistoryWriter
from .provider_routing import ExpectedRouteMismatch, ProviderSelectionRequired, SelectedProviderUnavailable
from .runtime_claims import direct_runtime_answer, render_verified_claims, requested_runtime_claims


class CoreTurnService:
    """Assemble context, generate a response, then durably commit the complete turn.

    Without an emit_delta callback, callers receive a response only after both
    messages are durably committed. Streaming callers receive provisional text
    as generated, followed by a response only after the owner-scoped commit.
    Authentication and provider execution remain outside the persistence adapter.
    """

    def __init__(
        self,
        context_assembler: ContextAssembler,
        model_adapter: ModelAdapter | None,
        history_writer: ConversationHistoryWriter,
        *,
        model_adapter_resolver: Callable[[str, str], Awaitable[ModelAdapter]] | None = None,
    ) -> None:
        if model_adapter is None and model_adapter_resolver is None:
            raise ValueError("CoreTurnService requires a model adapter or resolver")
        self._context_assembler = context_assembler
        self._model_adapter = model_adapter
        self._model_adapter_resolver = model_adapter_resolver
        self._history_writer = history_writer

    async def handle(
        self,
        request: CoreTurnRequest,
        *,
        principal_id: str,
        idempotency_key: str | None = None,
        emit_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> CoreTurnResponse:
        if idempotency_key is None:
            adapter = (await self._resolve_turn_adapter(principal_id, request)
                       if request.expected_route is not None else None)
            context = await self._context_assembler.assemble(
                request,
                principal_id=principal_id,
            )
            if adapter is None:
                adapter = await self._resolve_turn_adapter(principal_id, request)
            response = await self._generate_response(context, adapter, emit_delta=emit_delta)
            await self._history_writer.append_turn(
                principal_id=principal_id,
                conversation_id=request.conversation_id,
                user_message=request.message,
                assistant_message=response.text,
                provider_id=response.provider_id,
                model_id=response.model_id,
                **({"chat_lesson_observation": response.chat_lesson_observation}
                   if response.chat_lesson_observation is not None else {}),
            )
            return response

        request_binding = {
            field: value for field, value in (
                ("report_review_id", request.report_review_id),
                ("lesson_scope", request.effective_lesson_scope),
                ("expected_route", request.expected_route.pair if request.expected_route is not None else None),
            ) if value is not None
        }
        cached_response = await self._history_writer.reserve_idempotent_turn(
            principal_id=principal_id,
            conversation_id=request.conversation_id,
            idempotency_key=idempotency_key,
            user_message=request.message,
            model_id=request.model_id,
            **request_binding,
        )
        if cached_response is not None:
            if emit_delta is not None:
                await emit_delta(cached_response.text)
            return cached_response

        try:
            # For an explicit expectation, reject a mismatch even before any
            # memory-context or embedding work. Legacy turns keep their order.
            adapter = (await self._resolve_turn_adapter(principal_id, request)
                       if request.expected_route is not None else None)
            context = await self._context_assembler.assemble(
                request,
                principal_id=principal_id,
            )
        except BaseException:
            # No provider call has started, so releasing this reservation is safe.
            try:
                await self._history_writer.release_idempotent_turn(
                    principal_id=principal_id,
                    conversation_id=request.conversation_id,
                    idempotency_key=idempotency_key,
                    user_message=request.message,
                    model_id=request.model_id,
                    **request_binding,
                )
            except Exception:
                pass
            raise

        # Resolve configuration before provider execution. Any resolver failure
        # is safe to release; once generation starts, ambiguous failures retain the
        # reservation so a retry cannot trigger a second potentially billable call.
        try:
            if adapter is None:
                adapter = await self._resolve_turn_adapter(principal_id, request)
        except BaseException:
            try:
                await self._history_writer.release_idempotent_turn(
                    principal_id=principal_id,
                    conversation_id=request.conversation_id,
                    idempotency_key=idempotency_key,
                    user_message=request.message,
                    model_id=request.model_id,
                    **request_binding,
                )
            except Exception:
                pass
            raise

        try:
            response = await self._generate_response(context, adapter, emit_delta=emit_delta)
        except ModelProviderRejected:
            # Authentication/model/endpoint rejection is definitive; after the
            # operator fixes configuration, the same key can safely be retried.
            try:
                await self._history_writer.release_idempotent_turn(
                    principal_id=principal_id,
                    conversation_id=request.conversation_id,
                    idempotency_key=idempotency_key,
                    user_message=request.message,
                    model_id=request.model_id,
                    **request_binding,
                )
            except Exception:
                pass
            raise
        await self._history_writer.complete_idempotent_turn(
            principal_id=principal_id,
            conversation_id=request.conversation_id,
            idempotency_key=idempotency_key,
            user_message=request.message,
            model_id=request.model_id,
            assistant_message=response.text,
            response=response,
            **request_binding,
        )
        return response

    async def _resolve_turn_adapter(self, principal_id: str, request: CoreTurnRequest) -> ModelAdapter:
        try:
            adapter = await self._resolve_model_adapter(principal_id, request.conversation_id)
        except (ProviderSelectionRequired, SelectedProviderUnavailable):
            if request.expected_route is not None:
                raise ExpectedRouteMismatch("Conversation model selection changed or is unavailable") from None
            raise
        if (request.expected_route is not None
                and getattr(adapter, "owner_selected_route", None) != request.expected_route.pair):
            raise ExpectedRouteMismatch("Conversation model selection changed")
        return adapter

    async def _resolve_model_adapter(
        self, principal_id: str, conversation_id: str
    ) -> ModelAdapter:
        if self._model_adapter_resolver is not None:
            return await self._model_adapter_resolver(principal_id, conversation_id)
        if self._model_adapter is None:
            raise ModelAdapterContractError("No Lila model adapter is configured")
        return self._model_adapter

    async def _generate_response(
        self,
        context: AssembledContext,
        adapter: ModelAdapter,
        *,
        emit_delta: Callable[[str], Awaitable[None]] | None = None,
    ) -> CoreTurnResponse:
        stream = getattr(adapter, "generate_stream", None)
        runtime = RuntimeSelfModel(
            selected_provider_id=getattr(adapter, "provider_id", None),
            selected_model_id=getattr(adapter, "model_id", None),
        )
        message = context.messages[-1].content if context.messages else ""
        if direct := direct_runtime_answer(message, runtime=runtime):
            response = CoreTurnResponse(
                conversation_id=context.conversation_id, text=direct,
                provider_id=runtime.selected_provider_id, model_id=runtime.selected_model_id,
            )
            if emit_delta is not None:
                await emit_delta(response.text)
            return response
        claims = requested_runtime_claims(message, runtime=runtime)
        if emit_delta is not None and callable(stream):
            raw_response = await stream(context, emit_delta=None if claims else emit_delta)
        else:
            raw_response = await adapter.generate(context)
        response = CoreTurnResponse.model_validate(raw_response)
        if response.conversation_id != context.conversation_id:
            raise ModelAdapterContractError(
                "The model adapter returned a response for a different conversation."
            )
        if claims:
            response = response.model_copy(update={"text": render_verified_claims(response.text, claims)})
        guide = context.chat_lesson_guide
        observation = None
        if guide is not None and getattr(adapter, "permits_local_task_planning", False):
            observation = ChatLessonObservation(
                **guide.model_dump(), observed_matches_format=matches_response_format(response.text, guide.response_format),
            )
        if observation is not None or response.chat_lesson_observation is not None:
            response = response.model_copy(update={"chat_lesson_observation": observation})
        if emit_delta is not None and (claims or not callable(stream)):
            await emit_delta(response.text)
        return response
