"""Owner-scoped P1 routes, activated only with an explicit Core image service."""
from typing import Annotated
from uuid import UUID
from fastapi import Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import Response
from .image_generation import (
    ComfyUiFailure, ComfyUiProviderConfigRequest, ImageGenerationHistoryResponse,
    ImageGenerationJobResponse, ImageGenerationRequest, ImageProviderConnectionTestResponse,
    ImageProviderConfigurationResponse, ImageProviderNotConfigured, ImageProviderSummary,
    ImageJobNotCancellable,
)
from .image_store import ImageIdempotencyConflict, ImageJobNotFound
from .contracts import ConversationDirectoryPage


def register_image_routes(app, current_user):
    async def require_lila_image_service(request: Request, user_id: str):
        service = request.app.state.lila_image_service
        if service is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image generation is not configured",
            )
        return service

    async def check_lila_image_rate_limit(request: Request, user_id: str):
        try:
            await request.app.state.lila_turn_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image service is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    async def check_lila_image_read_rate_limit(request: Request, user_id: str):
        try:
            await request.app.state.lila_image_read_rate_limiter.check(user_id)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image reads are temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/image-providers/comfyui",
        response_model=ImageProviderSummary,
    )
    async def get_lila_comfyui_provider(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.provider_summary(principal_id=user_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider settings are temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get(
        "/v1/lila/image-providers/comfyui/config",
        response_model=ImageProviderConfigurationResponse,
    )
    async def get_lila_comfyui_provider_configuration(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await service.provider_configuration(principal_id=user_id)
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider configuration is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.put(
        "/v1/lila/image-providers/comfyui",
        response_model=ImageProviderSummary,
    )
    async def put_lila_comfyui_provider(
        payload: ComfyUiProviderConfigRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.configure_provider(principal_id=user_id, payload=payload)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="ComfyUI provider configuration is invalid or outside the local endpoint allowlist",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image provider settings could not be saved",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/image-providers/comfyui/test",
        response_model=ImageProviderConnectionTestResponse,
    )
    async def test_lila_comfyui_provider(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.test_provider(principal_id=user_id)
        except ImageProviderNotConfigured:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configure a ComfyUI endpoint and workflow before testing the provider",
            ) from None
        except ComfyUiFailure:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ComfyUI connection test failed",
                headers={"Retry-After": "5"},
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ComfyUI connection test is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/images",
        response_model=ImageGenerationJobResponse,
    )
    async def create_lila_image(
        payload: ImageGenerationRequest,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.submit(
                principal_id=user_id,
                idempotency_key=str(idempotency_key),
                request=payload,
            )
        except ImageProviderNotConfigured:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Configure a ComfyUI image provider before generating an image",
            ) from None
        except ImageIdempotencyConflict:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key was already used for a different image request",
            ) from None
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Image generation request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image generation is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get("/v1/lila/image-conversations", response_model=ConversationDirectoryPage)
    async def list_lila_image_conversations(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
        limit: int = Query(default=30,ge=1,le=50),
        offset: int = Query(default=0,ge=0,le=10_000),
    ):
        service=await require_lila_image_service(request,user_id)
        await check_lila_image_read_rate_limit(request,user_id)
        try:
            entries,following=await service.recent_conversations(principal_id=user_id,limit=limit,offset=offset)
            response.headers["Cache-Control"]="no-store"
            return ConversationDirectoryPage(conversations=entries,next_offset=following)
        except Exception:
            raise HTTPException(503,"Lila image conversation directory is temporarily unavailable") from None

    @app.get(
        "/v1/lila/images",
        response_model=ImageGenerationHistoryResponse,
    )
    async def get_lila_image_history(
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
        conversation_id: str = Query(min_length=1, max_length=128),
        limit: int = Query(default=50, ge=1, le=50),
        cursor: str | None = Query(default=None, max_length=256),
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.history(
                principal_id=user_id,
                conversation_id=conversation_id,
                limit=limit,
                cursor=cursor,
            )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Image history request is invalid",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image history is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get("/v1/lila/image-requests", response_model=ImageGenerationJobResponse)
    async def get_lila_image_receipt(
        request: Request,
        response: Response,
        user_id: Annotated[str, Depends(current_user)],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
        conversation_id: str = Query(min_length=1, max_length=128),
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        response.headers["Cache-Control"] = "no-store"
        try:
            return await service.receipt(
                principal_id=user_id, conversation_id=conversation_id,
                idempotency_key=str(idempotency_key),
            )
        except ImageJobNotFound:
            raise HTTPException(status_code=404, detail="Image request not found") from None
        except ValueError:
            raise HTTPException(status_code=422, detail="Image request scope is invalid") from None
        except Exception:
            raise HTTPException(status_code=503, detail="Image request lookup is temporarily unavailable",
                                headers={"Retry-After": "5"}) from None

    @app.get(
        "/v1/lila/images/{job_id}",
        response_model=ImageGenerationJobResponse,
    )
    async def get_lila_image_job(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            return await service.get_job(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image job not found") from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image job status is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.post(
        "/v1/lila/images/{job_id}/cancel",
        response_model=ImageGenerationJobResponse,
    )
    async def cancel_lila_image_job(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_rate_limit(request, user_id)
        try:
            return await service.cancel(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image job not found") from None
        except ImageJobNotCancellable:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only a confirmed queued ComfyUI image job can be cancelled",
            ) from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image cancellation is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None

    @app.get("/v1/lila/images/{job_id}/asset")
    async def get_lila_image_asset(
        job_id: UUID,
        request: Request,
        user_id: Annotated[str, Depends(current_user)],
    ):
        service = await require_lila_image_service(request, user_id)
        await check_lila_image_read_rate_limit(request, user_id)
        try:
            asset = await service.asset(principal_id=user_id, job_id=str(job_id))
        except ImageJobNotFound:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image asset not found") from None
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Lila image asset is temporarily unavailable",
                headers={"Retry-After": "5"},
            ) from None
        if asset is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image asset not found")
        return Response(
            content=asset["bytes"],
            media_type=asset["mime_type"],
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Length": str(asset["byte_size"]),
            },
        )
