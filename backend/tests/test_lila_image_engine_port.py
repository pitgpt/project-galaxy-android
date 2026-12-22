import asyncio


import hashlib


import json


import os


import sqlite3


import struct


import threading


import time


from dataclasses import replace


from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


from urllib.parse import urlsplit


from uuid import uuid4


import httpx


import jwt


import pytest


from cryptography.hazmat.primitives.asymmetric import rsa


from fastapi import HTTPException


from fastapi.testclient import TestClient


from galaxy_backend.config import Settings


from galaxy_backend.lila_core.image_generation import (
    ComfyUiFailure,
    ComfyUiImageAdapter,
    ComfyUiProviderConfigRequest,
    ComfyUiWorkflowConfig,
    IMAGE_PROVIDER_RECOVERY_GRACE_SECONDS,
    ImageGenerationRequest,
    image_seed_for_idempotency_key,
    ImageJobNotCancellable,
    LilaImageGenerationService,
)


from galaxy_backend.lila_core.image_store import (
    ImageIdempotencyConflict,
    ImageJobNotFound,
    SqliteLilaImageStore,
)


from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore


from galaxy_backend.main import create_app


KEY = bytes.fromhex("3031323334353637383961626364656630313233343536373839616263646566")


def run(coro):
    return asyncio.run(coro)


def png_bytes(width=64, height=64):
    return (
        b"\x89PNG\r\n\x1a\n"
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x06\x00\x00\x00"
        + b"\x00\x00\x00\x00"
    )


def workflow_config():
    return ComfyUiWorkflowConfig(
        workflow_id="basic-v1",
        workflow_json=(
            '{"3":{"inputs":{"text":""}},'
            '"4":{"inputs":{"width":512,"height":512,"seed":1}}}'
        ),
        positive_prompt={"node_id": "3", "input_name": "text"},
        width={"node_id": "4", "input_name": "width"},
        height={"node_id": "4", "input_name": "height"},
        seed={"node_id": "4", "input_name": "seed"},
    )


def sdxl_workflow_config(checkpoint="models/sdxl.safetensors"):
    graph = {
        "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["4", 1]}},
        "7": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "seed": 0, "steps": 30, "cfg": 5.5, "sampler_name": "dpmpp_2m",
                "scheduler": "karras", "denoise": 1.0, "model": ["4", 0],
                "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
            },
        },
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "lila"}},
    }
    return ComfyUiWorkflowConfig(
        workflow_id="lila.sdxl.v1",
        workflow_json=json.dumps(graph, separators=(",", ":")),
        positive_prompt={"node_id": "5", "input_name": "text"},
        negative_prompt={"node_id": "6", "input_name": "text"},
        width={"node_id": "7", "input_name": "width"},
        height={"node_id": "7", "input_name": "height"},
        seed={"node_id": "3", "input_name": "seed"},
    )


def provider_payload(token="comfy-secret"):
    return ComfyUiProviderConfigRequest(
        base_url="http://127.0.0.1:8188",
        bearer_token=token,
        workflow=workflow_config(),
    )


def request_payload(conversation_id="conversation-a", prompt="A quiet observatory"):
    return ImageGenerationRequest(
        conversation_id=conversation_id,
        prompt=prompt,
        negative_prompt="blurry",
        width=64,
        height=64,
        seed=7,
    )


def make_handler(mode):
    state = {
        "mode": mode,
        "prompt_id": None,
        "post_prompt": 0,
        "post_queue": 0,
        "requests": [],
        "checkpoint_names": ["sdxl.safetensors", "models/sdxl-refiner.safetensors"],
        "checkpoint_discovery_status": 200,
    }
    image = png_bytes()

    async def handler(request: httpx.Request):
        state["requests"].append((request.method, request.url.path))
        if request.url.path == "/system_stats":
            return httpx.Response(200, json={"system": {}, "devices": []})
        if request.url.path == "/object_info/CheckpointLoaderSimple":
            discovery_status = state["checkpoint_discovery_status"]
            if discovery_status != 200:
                return httpx.Response(discovery_status, json={})
            return httpx.Response(200, json={
                "CheckpointLoaderSimple": {
                    "input": {"required": {"ckpt_name": [state["checkpoint_names"], {}]}}
                }
            })
        if request.url.path == "/prompt" and request.method == "POST":
            state["post_prompt"] += 1
            body = __import__("json").loads(request.content)
            state["prompt_id"] = body["prompt_id"]
            if state["mode"] == "submit-unknown":
                return httpx.Response(500, json={"error": "private provider detail"})
            return httpx.Response(200, json={"prompt_id": body["prompt_id"], "number": 1})
        if request.url.path == "/queue" and request.method == "GET":
            prompt_id = state["prompt_id"] or "not-submitted"
            if state["mode"] == "queued":
                return httpx.Response(200, json={
                    "queue_running": [],
                    "queue_pending": [[1, prompt_id, {}, {}]],
                })
            if state["mode"] == "running":
                return httpx.Response(200, json={
                    "queue_running": [[1, prompt_id, {}, {}]],
                    "queue_pending": [],
                })
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        if request.url.path.startswith("/history/"):
            if state["mode"] in {"completed", "result-unavailable"}:
                prompt_id = request.url.path.rsplit("/", 1)[-1]
                return httpx.Response(200, json={
                    prompt_id: {
                        "status": {"status_str": "success", "completed": True},
                        "outputs": {
                            "9": {"images": [{"filename": "result.png", "subfolder": "", "type": "output"}]}
                        },
                    }
                })
            return httpx.Response(404, json={})
        if request.url.path == "/queue" and request.method == "POST":
            state["post_queue"] += 1
            state["mode"] = "cancelled"
            return httpx.Response(200, json={"deleted": [state["prompt_id"]]})
        if request.url.path == "/view":
            if state["mode"] == "result-unavailable":
                return httpx.Response(503, json={"error": "temporary result outage"})
            return httpx.Response(200, content=image, headers={"content-type": "image/png"})
        return httpx.Response(404, json={})

    return state, handler


def make_service(tmp_path, mode="queued"):
    state, handler = make_handler(mode)

    def client_factory(*, timeout_seconds, local_allowed_ports):
        assert set(local_allowed_ports) == {8188}
        return httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            timeout=timeout_seconds,
            follow_redirects=False,
        )

    store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    service = LilaImageGenerationService(store, client_factory=client_factory)
    return service, store, state


def test_workflow_mapping_validation_and_prompt_building():
    workflow = workflow_config()
    request = request_payload()
    graph = workflow.build_prompt(request)
    assert graph["3"]["inputs"]["text"] == "A quiet observatory"
    assert graph["4"]["inputs"]["width"] == 64
    assert graph["4"]["inputs"]["height"] == 64
    assert graph["4"]["inputs"]["seed"] == 7

    with pytest.raises(ValueError, match="mapped node input"):
        ComfyUiWorkflowConfig(
            workflow_id="bad",
            workflow_json='{"3":{"inputs":{"text":""}}}',
            positive_prompt={"node_id": "3", "input_name": "missing"},
        )


def test_builtin_sdxl_workflow_validates_graph_and_builds_prompt():
    workflow = sdxl_workflow_config()
    request = ImageGenerationRequest(
        conversation_id="sdxl-conversation",
        prompt="A moonlit observatory",
        negative_prompt="blurry",
        width=1024,
        height=1024,
        seed=42,
    )
    graph = workflow.build_prompt(request)
    assert graph["4"]["inputs"]["ckpt_name"] == "models/sdxl.safetensors"
    assert graph["5"]["inputs"]["text"] == "A moonlit observatory"
    assert graph["6"]["inputs"]["text"] == "blurry"
    assert graph["3"]["inputs"]["seed"] == 42
    assert graph["7"]["inputs"]["width"] == 1024
    assert graph["7"]["inputs"]["height"] == 1024


def test_builtin_sdxl_workflow_rejects_disconnected_or_non_sdxl_graph():
    graph = json.loads(sdxl_workflow_config().workflow_json)
    graph["9"]["inputs"]["images"] = ["3", 0]
    with pytest.raises(ValueError, match="built-in SDXL workflow"):
        ComfyUiWorkflowConfig(
            workflow_id="lila.sdxl.v1",
            workflow_json=json.dumps(graph),
            positive_prompt={"node_id": "5", "input_name": "text"},
            negative_prompt={"node_id": "6", "input_name": "text"},
            width={"node_id": "7", "input_name": "width"},
            height={"node_id": "7", "input_name": "height"},
            seed={"node_id": "3", "input_name": "seed"},
        )

    graph = json.loads(sdxl_workflow_config().workflow_json)
    graph["3"]["inputs"]["sampler_name"] = "euler"
    with pytest.raises(ValueError, match="built-in SDXL workflow"):
        ComfyUiWorkflowConfig(
            workflow_id="lila.sdxl.v1",
            workflow_json=json.dumps(graph),
            positive_prompt={"node_id": "5", "input_name": "text"},
            negative_prompt={"node_id": "6", "input_name": "text"},
            width={"node_id": "7", "input_name": "width"},
            height={"node_id": "7", "input_name": "height"},
            seed={"node_id": "3", "input_name": "seed"},
        )


def test_builtin_sdxl_workflow_rejects_unsafe_checkpoint_and_wrong_mappings():
    with pytest.raises(ValueError, match="unsafe checkpoint"):
        sdxl_workflow_config("../outside.safetensors")

    with pytest.raises(ValueError, match="built-in SDXL workflow mappings"):
        ComfyUiWorkflowConfig(
            workflow_id="lila.sdxl.v1",
            workflow_json=sdxl_workflow_config().workflow_json,
            positive_prompt={"node_id": "6", "input_name": "text"},
            negative_prompt={"node_id": "6", "input_name": "text"},
            width={"node_id": "7", "input_name": "width"},
            height={"node_id": "7", "input_name": "height"},
            seed={"node_id": "3", "input_name": "seed"},
        )


def test_image_store_is_encrypted_owner_scoped_and_survives_recreation(tmp_path):
    path = tmp_path / "lila.sqlite3"
    store = SqliteLilaImageStore(path, KEY)
    config = {
        "base_url": "http://127.0.0.1:8188",
        "bearer_token": "do-not-store-in-plaintext",
        "timeout_seconds": 30.0,
        "workflow": workflow_config().model_dump(mode="json"),
    }
    run(store.save_provider_config(principal_id="owner-a", config=config))
    assert run(store.get_provider_config(principal_id="owner-a")) == config
    assert run(store.get_provider_config(principal_id="owner-b")) is None

    request = request_payload()
    job, created = run(store.create_job(
        principal_id="owner-a",
        conversation_id=request.conversation_id,
        idempotency_key=str(uuid4()),
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config=config,
    ))
    assert created is True
    assert job["state"] == "prepared"
    assert run(store.claim_submission(principal_id="owner-a", job_id=job["job_id"])) is True
    assert run(store.claim_submission(principal_id="owner-a", job_id=job["job_id"])) is False
    run(store.update_job(principal_id="owner-a", job_id=job["job_id"], state="queued"))
    run(store.update_job(principal_id="owner-a", job_id=job["job_id"], state="provider_completed"))
    image = png_bytes()
    run(store.save_asset(
        principal_id="owner-a", job_id=job["job_id"], mime_type="image/png",
        width=64, height=64, image_bytes=image,
    ))

    assert run(store.get_job(principal_id="owner-b", job_id=job["job_id"])) is None
    assert run(store.get_asset(principal_id="owner-b", job_id=job["job_id"])) is None

    raw = b"".join(
        candidate.read_bytes()
        for candidate in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm"))
        if candidate.exists()
    )
    for secret in (
        b"owner-a",
        b"conversation-a",
        b"A quiet observatory",
        b"do-not-store-in-plaintext",
        b"result.png",
        image,
    ):
        assert secret not in raw

    reopened = SqliteLilaImageStore(path, KEY)
    restored = run(reopened.get_job(principal_id="owner-a", job_id=job["job_id"]))
    asset = run(reopened.get_asset(principal_id="owner-a", job_id=job["job_id"]))
    assert restored["state"] == "completed"
    assert restored["asset"]["sha256"] == asset["sha256"]
    assert asset["bytes"] == image


def test_image_store_idempotency_conflict_and_state_machine(tmp_path):
    store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    request = request_payload()
    key = str(uuid4())
    first, created = run(store.create_job(
        principal_id="owner",
        conversation_id=request.conversation_id,
        idempotency_key=key,
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config={"base_url": "http://127.0.0.1:8188"},
    ))
    duplicate, created_again = run(store.create_job(
        principal_id="owner",
        conversation_id=request.conversation_id,
        idempotency_key=key,
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config={"base_url": "http://127.0.0.1:8188"},
    ))
    assert created is True
    assert created_again is False
    assert duplicate["job_id"] == first["job_id"]

    with pytest.raises(ImageIdempotencyConflict):
        run(store.create_job(
            principal_id="owner",
            conversation_id=request.conversation_id,
            idempotency_key=key,
            request={**request.model_dump(mode="json", exclude={"conversation_id"}), "prompt": "different"},
            provider_config={"base_url": "http://127.0.0.1:8188"},
        ))
    with pytest.raises(ValueError, match="state transition"):
        run(store.update_job(
            principal_id="owner", job_id=first["job_id"], state="completed"
        ))


def test_comfyui_synthetic_adapter_lifecycle_and_encrypted_result(tmp_path):
    service, store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    summary = run(service.provider_summary(principal_id="owner"))
    assert summary.configured is True
    assert summary.workflow_id == "basic-v1"
    assert summary.has_bearer_token is True
    assert "base_url" not in summary.model_dump()
    assert "bearer_token" not in summary.model_dump()

    tested = run(service.test_provider(principal_id="owner"))
    assert tested.connection_reachable is True
    assert tested.checkpoint_discovery_supported is True
    assert tested.available_checkpoints == ["sdxl.safetensors", "models/sdxl-refiner.safetensors"]
    assert tested.checkpoint_list_truncated is False
    assert "bearer_token" not in tested.model_dump()
    assert "base_url" not in tested.model_dump()

    job = run(service.submit(
        principal_id="owner",
        idempotency_key=str(uuid4()),
        request=request_payload(),
    ))
    assert job.state == "queued"
    assert state["post_prompt"] == 1

    state["mode"] = "completed"
    completed = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert completed.state == "completed"
    assert completed.asset is not None
    assert completed.asset.byte_size == len(png_bytes())

    asset = run(service.asset(principal_id="owner", job_id=job.job_id))
    assert asset["bytes"] == png_bytes()
    history = run(service.history(
        principal_id="owner", conversation_id="conversation-a"
    ))
    assert len(history.jobs) == 1
    assert history.jobs[0].state == "completed"

    with pytest.raises(ImageJobNotFound):
        run(service.get_job(principal_id="other-owner", job_id=job.job_id))


def test_comfyui_checkpoint_discovery_filters_paths_and_caps_results(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    state["checkpoint_names"] = [
        "sdxl.safetensors",
        "models/sdxl-refiner.safetensors",
        "../outside.safetensors",
        "/outside.safetensors",
        "models/../outside.safetensors",
        "bad\\path.safetensors",
        "",
        "x" * 513,
        "sdxl.safetensors",
        *[f"extra-{index}.safetensors" for index in range(300)],
    ]

    result = run(service.test_provider(principal_id="owner"))

    assert result.connection_reachable is True
    assert result.checkpoint_discovery_supported is True
    assert result.available_checkpoints[:2] == [
        "sdxl.safetensors",
        "models/sdxl-refiner.safetensors",
    ]
    assert len(result.available_checkpoints) == 256
    assert result.checkpoint_list_truncated is True
    assert all(".." not in name.split("/") for name in result.available_checkpoints)
    assert all("\\" not in name for name in result.available_checkpoints)


def test_comfyui_checkpoint_discovery_is_optional_for_older_runtimes(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    state["checkpoint_discovery_status"] = 404

    result = run(service.test_provider(principal_id="owner"))

    assert result.connection_reachable is True
    assert result.checkpoint_discovery_supported is False
    assert result.available_checkpoints == []
    assert result.checkpoint_list_truncated is False


def test_prepared_image_job_is_submitted_after_service_restart(tmp_path):
    service, store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    request = request_payload()
    provider_config = run(store.get_provider_config(principal_id="owner"))
    job, created = run(store.create_job(
        principal_id="owner",
        conversation_id=request.conversation_id,
        idempotency_key=str(uuid4()),
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config=provider_config,
    ))
    assert created is True
    assert job["state"] == "prepared"
    assert state["post_prompt"] == 0

    restarted_store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    restarted = LilaImageGenerationService(
        restarted_store, client_factory=service.client_factory
    )
    recovered = run(restarted.get_job(principal_id="owner", job_id=job["job_id"]))
    assert recovered.state == "queued"
    assert state["post_prompt"] == 1

    repeated = run(restarted.get_job(principal_id="owner", job_id=job["job_id"]))
    assert repeated.state == "queued"
    assert state["post_prompt"] == 1


def test_interrupted_submission_is_not_retried_after_service_restart(tmp_path):
    service, store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    request = request_payload()
    idempotency_key = str(uuid4())
    provider_config = run(store.get_provider_config(principal_id="owner"))
    job, created = run(store.create_job(
        principal_id="owner",
        conversation_id=request.conversation_id,
        idempotency_key=idempotency_key,
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config=provider_config,
    ))
    assert created is True
    assert run(store.claim_submission(principal_id="owner", job_id=job["job_id"])) is True
    assert state["post_prompt"] == 0

    restarted_store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    restarted = LilaImageGenerationService(
        restarted_store, client_factory=service.client_factory
    )
    recovered = run(restarted.get_job(principal_id="owner", job_id=job["job_id"]))
    assert recovered.state == "submission_unknown"
    assert state["post_prompt"] == 0

    repeated = run(restarted.submit(
        principal_id="owner",
        idempotency_key=idempotency_key,
        request=request,
    ))
    assert repeated.job_id == job["job_id"]
    assert repeated.state == "submission_unknown"
    assert state["post_prompt"] == 0


def test_remote_accepted_submission_recovers_after_local_state_write_failure(tmp_path, monkeypatch):
    service, store, runtime_state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    request = request_payload()
    idempotency_key = str(uuid4())
    provider_config = run(store.get_provider_config(principal_id="owner"))
    job, created = run(store.create_job(
        principal_id="owner",
        conversation_id=request.conversation_id,
        idempotency_key=idempotency_key,
        request=request.model_dump(mode="json", exclude={"conversation_id"}),
        provider_config=provider_config,
    ))
    assert created is True

    original_update_job = store.update_job
    failed_queue_write = False

    async def fail_first_queued_transition(
        *, principal_id, job_id, state, error_code=None
    ):
        nonlocal failed_queue_write
        if state == "queued" and not failed_queue_write:
            failed_queue_write = True
            raise sqlite3.OperationalError("simulated local state write failure")
        return await original_update_job(
            principal_id=principal_id,
            job_id=job_id,
            state=state,
            error_code=error_code,
        )

    monkeypatch.setattr(store, "update_job", fail_first_queued_transition)

    with pytest.raises(
        sqlite3.OperationalError,
        match="simulated local state write failure",
    ):
        run(service.submit(
            principal_id="owner",
            idempotency_key=idempotency_key,
            request=request,
        ))

    # The provider accepted the prompt, but persisting the queued transition failed.
    # The durable "submitting" record must be reconciled, never resubmitted.
    assert failed_queue_write is True
    assert runtime_state["post_prompt"] == 1
    persisted = run(store.get_job(principal_id="owner", job_id=job["job_id"]))
    assert persisted["state"] == "submitting"

    restarted_store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    restarted = LilaImageGenerationService(
        restarted_store, client_factory=service.client_factory
    )
    recovered = run(restarted.get_job(principal_id="owner", job_id=job["job_id"]))
    assert recovered.state == "queued"
    assert runtime_state["post_prompt"] == 1

    repeated = run(restarted.submit(
        principal_id="owner",
        idempotency_key=idempotency_key,
        request=request,
    ))
    assert repeated.job_id == job["job_id"]
    assert repeated.state == "queued"
    assert runtime_state["post_prompt"] == 1


def test_queued_image_job_recovers_and_persists_result_after_service_restart(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner",
        idempotency_key=str(uuid4()),
        request=request_payload(),
    ))
    assert job.state == "queued"
    assert state["post_prompt"] == 1

    restarted_store = SqliteLilaImageStore(tmp_path / "lila.sqlite3", KEY)
    restarted = LilaImageGenerationService(
        restarted_store, client_factory=service.client_factory
    )
    state["mode"] = "completed"
    recovered = run(restarted.get_job(principal_id="owner", job_id=job.job_id))
    assert recovered.state == "completed"
    assert recovered.asset is not None
    assert state["post_prompt"] == 1

    asset = run(restarted.asset(principal_id="owner", job_id=job.job_id))
    assert asset["bytes"] == png_bytes()
    history = run(restarted.history(
        principal_id="owner", conversation_id="conversation-a"
    ))
    assert len(history.jobs) == 1
    assert history.jobs[0].job_id == job.job_id
    assert history.jobs[0].state == "completed"


def test_confirmed_queued_job_missing_from_provider_fails_after_recovery_grace(tmp_path):
    service, _store, state = make_service(tmp_path, mode="missing")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()
    ))
    assert job.state == "queued"
    clock = [job.updated_at_epoch_millis]
    service.clock_ms = lambda: clock[0]

    clock[0] += (IMAGE_PROVIDER_RECOVERY_GRACE_SECONDS - 1) * 1000
    still_queued = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert still_queued.state == "queued"

    clock[0] += 2_000
    failed = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert failed.state == "failed"
    assert failed.error_code == "provider_job_missing"
    assert state["post_prompt"] == 1


def test_result_pending_recovers_when_provider_asset_returns_before_grace(tmp_path):
    service, _store, state = make_service(tmp_path, mode="result-unavailable")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()
    ))
    pending = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert pending.state == "result_pending"

    clock = [pending.updated_at_epoch_millis + (IMAGE_PROVIDER_RECOVERY_GRACE_SECONDS - 1) * 1000]
    service.clock_ms = lambda: clock[0]
    state["mode"] = "completed"
    recovered = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert recovered.state == "completed"
    assert recovered.asset is not None
    assert state["post_prompt"] == 1


def test_result_pending_becomes_terminal_after_recovery_grace(tmp_path):
    service, _store, state = make_service(tmp_path, mode="result-unavailable")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()
    ))
    pending = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert pending.state == "result_pending"

    clock = [pending.updated_at_epoch_millis + IMAGE_PROVIDER_RECOVERY_GRACE_SECONDS * 1000]
    service.clock_ms = lambda: clock[0]
    failed = run(service.get_job(principal_id="owner", job_id=job.job_id))
    assert failed.state == "failed"
    assert failed.error_code == "provider_result_unavailable"
    assert state["post_prompt"] == 1


def test_submission_unknown_is_never_resubmitted_on_idempotent_retry(tmp_path):
    service, store, state = make_service(tmp_path, mode="submit-unknown")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    key = str(uuid4())
    first = run(service.submit(
        principal_id="owner", idempotency_key=key, request=request_payload()
    ))
    second = run(service.submit(
        principal_id="owner", idempotency_key=key, request=request_payload()
    ))
    assert first.job_id == second.job_id
    assert first.state == "submission_unknown"
    assert second.state == "submission_unknown"

    persisted = run(store.get_job(principal_id="owner", job_id=first.job_id))
    service.clock_ms = lambda: persisted["updated_at_epoch_millis"] + (
        IMAGE_PROVIDER_RECOVERY_GRACE_SECONDS + 1
    ) * 1000
    still_unknown = run(service.get_job(principal_id="owner", job_id=first.job_id))
    assert still_unknown.state == "submission_unknown"
    assert state["post_prompt"] == 1


def test_missing_image_seed_is_stable_for_idempotency_key_and_explicit_seed_is_preserved(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))

    request_key = "00000000-0000-0000-0000-000000000001"
    request_without_seed = request_payload().model_copy(update={"seed": None})
    first = run(service.submit(
        principal_id="owner", idempotency_key=request_key, request=request_without_seed
    ))
    retry = run(service.submit(
        principal_id="owner", idempotency_key=request_key,
        request=request_payload().model_copy(update={"seed": None}),
    ))

    assert image_seed_for_idempotency_key(request_key) == 2059516119
    assert first.seed == 2059516119
    assert retry.seed == first.seed
    assert retry.job_id == first.job_id
    assert state["post_prompt"] == 1

    explicit = run(service.submit(
        principal_id="owner",
        idempotency_key="00000000-0000-0000-0000-000000000002",
        request=request_payload().model_copy(update={"seed": 1234}),
    ))
    assert explicit.seed == 1234
    assert state["post_prompt"] == 2


def test_only_confirmed_queued_jobs_can_be_cancelled(tmp_path):
    service, _store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(
        principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()
    ))
    cancelled = run(service.cancel(principal_id="owner", job_id=job.job_id))
    assert cancelled.state == "cancelled"
    assert state["post_queue"] == 1

    service2, _store2, state2 = make_service(tmp_path / "running", mode="running")
    run(service2.configure_provider(principal_id="owner", payload=provider_payload()))
    running_job = run(service2.submit(
        principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()
    ))
    with pytest.raises(ImageJobNotCancellable):
        run(service2.cancel(principal_id="owner", job_id=running_job.job_id))
    assert state2["post_queue"] == 0
    assert state2["post_prompt"] == 1
    # The pinned ComfyUI v0.46.0 /interrupt route checks a queue snapshot,
    # then calls global interrupt_processing(); never invoke it on a shared runtime.
    assert ("POST", "/interrupt") not in state2["requests"]
    assert ("POST", "/queue") not in state2["requests"]
    persisted_running = run(_store2.get_job(principal_id="owner", job_id=running_job.job_id))
    assert persisted_running["state"] == "running"


def test_comfyui_redirects_and_oversized_responses_are_rejected():
    config = {
        "base_url": "http://127.0.0.1:8188",
        "bearer_token": None,
        "timeout_seconds": 5,
        "workflow": workflow_config().model_dump(mode="json"),
    }

    async def redirect_handler(request):
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8188/other"})

    async def redirect_case():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(redirect_handler), follow_redirects=False
        ) as client:
            with pytest.raises(ComfyUiFailure) as error:
                await ComfyUiImageAdapter(config, client).test_connection()
            assert error.value.code == "redirect_not_allowed"

    run(redirect_case())

    async def oversized_handler(request):
        return httpx.Response(
            200,
            content=b"{" + (b" " * (1024 * 1024 + 1)) + b"}",
            headers={"content-type": "application/json"},
        )

    async def oversized_case():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(oversized_handler), follow_redirects=False
        ) as client:
            with pytest.raises(ComfyUiFailure) as error:
                await ComfyUiImageAdapter(config, client).test_connection()
            assert error.value.code == "provider_response_too_large"

    run(oversized_case())


def test_image_history_cursor_is_stable_when_newer_jobs_are_added(tmp_path):
    service, _store, _state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    created_ids = []
    for index in range(3):
        job = run(service.submit(
            principal_id="owner",
            idempotency_key=str(uuid4()),
            request=request_payload(prompt=f"observatory {index}"),
        ))
        created_ids.append(job.job_id)
        run(asyncio.sleep(0.005))

    first_page = run(service.history(
        principal_id="owner", conversation_id="conversation-a", limit=2
    ))
    assert [job.job_id for job in first_page.jobs] == [created_ids[2], created_ids[1]]
    assert first_page.next_cursor is not None

    run(service.submit(
        principal_id="owner",
        idempotency_key=str(uuid4()),
        request=request_payload(prompt="newest observatory"),
    ))
    second_page = run(service.history(
        principal_id="owner",
        conversation_id="conversation-a",
        limit=2,
        cursor=first_page.next_cursor,
    ))
    assert [job.job_id for job in second_page.jobs] == [created_ids[0]]
    assert second_page.next_cursor is None

    with pytest.raises(ValueError, match="cursor is invalid"):
        run(service.history(
            principal_id="another-owner",
            conversation_id="conversation-a",
            limit=2,
            cursor=first_page.next_cursor,
        ))


def test_comfyui_credentials_are_not_carried_to_a_new_endpoint(tmp_path):
    service, _store, _state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload("endpoint-secret")))

    same_endpoint = ComfyUiProviderConfigRequest(
        base_url="http://127.0.0.1:8188",
        workflow=workflow_config(),
    )
    preserved = run(service.configure_provider(principal_id="owner", payload=same_endpoint))
    assert preserved.has_bearer_token is True

    changed_endpoint = ComfyUiProviderConfigRequest(
        base_url="http://localhost:8188",
        workflow=workflow_config(),
    )
    replaced = run(service.configure_provider(principal_id="owner", payload=changed_endpoint))
    assert replaced.has_bearer_token is False
    stored = run(service.store.get_provider_config(principal_id="owner"))
    assert stored["bearer_token"] is None


def test_comfyui_endpoint_rejects_public_and_non_allowlisted_targets(tmp_path):
    service, _store, _state = make_service(tmp_path, mode="queued")
    payload = ComfyUiProviderConfigRequest(
        base_url="https://images.example.net",
        workflow=workflow_config(),
    )
    with pytest.raises(ValueError):
        run(service.configure_provider(principal_id="owner", payload=payload))


def test_image_jobs_share_the_existing_lila_core_database_without_breaking_chat_history(tmp_path):
    path = tmp_path / "lila.sqlite3"
    core_store = SqliteLilaStore(path, KEY)
    run(core_store.append_turn(
        principal_id="owner",
        conversation_id="shared-conversation",
        user_message="Draw an observatory",
        assistant_message="I will prepare an image",
    ))

    image_store = SqliteLilaImageStore(path, KEY)
    run(image_store.save_provider_config(
        principal_id="owner",
        config={
            "base_url": "http://127.0.0.1:8188",
            "bearer_token": None,
            "timeout_seconds": 30.0,
            "workflow": workflow_config().model_dump(mode="json"),
        },
    ))

    reopened_core = SqliteLilaStore(path, KEY)
    messages = run(reopened_core.load_recent_messages(
        principal_id="owner", conversation_id="shared-conversation", limit=10
    ))
    assert [message.content for message in messages] == [
        "Draw an observatory",
        "I will prepare an image",
    ]



def test_image_store_uses_core_windows_directory_and_file_acl_checks(tmp_path, monkeypatch):
    from galaxy_backend.lila_core import sqlite_store
    checked=[]
    monkeypatch.setattr(sqlite_store, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(sqlite_store, "_windows_acl_is_private", lambda path: checked.append(path) or True)
    # Windows path must not use POSIX fchmod; simulate Windows ACL validation on Linux.
    monkeypatch.setattr(os, "fchmod", lambda *args: pytest.fail("POSIX fchmod was called in Windows branch"))
    path=tmp_path / "lila.sqlite3"
    run(SqliteLilaImageStore(path, KEY).initialize())
    assert checked[:2] == [tmp_path, path]


def test_image_store_refuses_broad_windows_acl_before_creating_database(tmp_path, monkeypatch):
    from galaxy_backend.lila_core import sqlite_store
    monkeypatch.setattr(sqlite_store, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(sqlite_store, "_windows_acl_is_private", lambda path: False)
    path=tmp_path / "lila.sqlite3"
    with pytest.raises(RuntimeError, match="private"):
        run(SqliteLilaImageStore(path, KEY).initialize())
    assert not path.exists()


def test_image_job_tampered_state_cannot_reopen_submission(tmp_path):
    from galaxy_backend.lila_core.image_store import ImageStoreIntegrityError
    service, store, state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()))
    assert state["post_prompt"] == 1
    with sqlite3.connect(str(store._path)) as conn:
        conn.execute("UPDATE lila_image_jobs SET state='prepared'")
    with pytest.raises(ImageStoreIntegrityError):
        run(store.claim_submission(principal_id="owner", job_id=job.job_id))
    assert state["post_prompt"] == 1


def test_image_job_tampered_recovery_timestamp_is_rejected(tmp_path):
    from galaxy_backend.lila_core.image_store import ImageStoreIntegrityError
    service, store, _state = make_service(tmp_path, mode="queued")
    run(service.configure_provider(principal_id="owner", payload=provider_payload()))
    job = run(service.submit(principal_id="owner", idempotency_key=str(uuid4()), request=request_payload()))
    with sqlite3.connect(str(store._path)) as conn:
        conn.execute("UPDATE lila_image_jobs SET updated_at_ms=updated_at_ms-1000")
    with pytest.raises(ImageStoreIntegrityError):
        run(store.get_job(principal_id="owner", job_id=job.job_id))


def test_older_image_schema_is_not_silently_adopted(tmp_path):
    path = tmp_path / "lila.sqlite3"
    run(SqliteLilaImageStore(path, KEY).initialize())
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE lila_image_meta SET schema_version=1")
    with pytest.raises(RuntimeError, match="Unsupported Lila image storage schema version"):
        run(SqliteLilaImageStore(path, KEY).initialize())
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT schema_version FROM lila_image_meta").fetchone()[0] == 1


def test_core_backup_authenticates_stored_image_records(tmp_path):
    from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError
    path=tmp_path / "lila.sqlite3"
    core=SqliteLilaStore(path, KEY)
    run(core.append_turn(principal_id="owner",conversation_id="conversation-a",user_message="Draw observatory",assistant_message="Test"))
    service, store, state=make_service(tmp_path,mode="queued")
    run(service.configure_provider(principal_id="owner",payload=provider_payload()))
    job=run(service.submit(principal_id="owner",idempotency_key=str(uuid4()),request=request_payload()))
    state["mode"]="completed"
    assert run(service.get_job(principal_id="owner",job_id=job.job_id)).state=="completed"
    snapshot=tmp_path / "snapshot.sqlite3"
    run(core.backup_to(snapshot))
    assert SqliteLilaStore(snapshot,KEY).verify_backup()==SqliteLilaStore._SCHEMA_VERSION
    assert run(SqliteLilaImageStore(snapshot,KEY).get_asset(principal_id="owner",job_id=job.job_id))["bytes"]==png_bytes()
    # Separate snapshots to check each encrypted record, without initializing the snapshot through the image store.
    for table in ("lila_image_providers","lila_image_jobs","lila_image_assets"):
        damaged=tmp_path / f"damaged-{table}.sqlite3"
        run(core.backup_to(damaged))
        with sqlite3.connect(damaged) as conn:
            conn.execute(f"UPDATE {table} SET ciphertext=zeroblob(length(ciphertext))")
        with pytest.raises(LilaStoreIntegrityError):
            SqliteLilaStore(damaged,KEY).verify_backup()


def test_core_backup_rejects_partial_image_schema(tmp_path):
    from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError
    path=tmp_path / "lila.sqlite3"
    core=SqliteLilaStore(path, KEY)
    run(core.append_turn(principal_id="owner",conversation_id="conversation-a",user_message="Hello",assistant_message="Test"))
    run(SqliteLilaImageStore(path,KEY).initialize())
    snapshot=tmp_path / "partial.sqlite3"
    run(core.backup_to(snapshot))
    with sqlite3.connect(snapshot) as conn:
        conn.execute("DROP TABLE lila_image_assets")
    with pytest.raises(LilaStoreIntegrityError):
        SqliteLilaStore(snapshot,KEY).verify_backup()


def test_restored_unfinished_image_never_becomes_a_new_submission(tmp_path):
    core=SqliteLilaStore(tmp_path / "lila.sqlite3",KEY)
    run(core.append_turn(principal_id="owner",conversation_id="conversation-a",user_message="Draw",assistant_message="Test"))
    service, store, state=make_service(tmp_path,mode="queued")
    run(service.configure_provider(principal_id="owner",payload=provider_payload()))
    config=run(store.get_provider_config(principal_id="owner"))
    job,_=run(store.create_job(principal_id="owner",conversation_id="conversation-a",idempotency_key=str(uuid4()),request=request_payload().model_dump(mode="json",exclude={"conversation_id"}),provider_config=config))
    assert job["state"]=="prepared"
    backup=tmp_path / "backup.sqlite3"
    restored=tmp_path / "restored.sqlite3"
    run(core.backup_to(backup))
    before=backup.read_bytes()
    SqliteLilaStore(backup,KEY).stage_restore(restored)
    assert backup.read_bytes()==before
    assert SqliteLilaStore(restored,KEY).verify_backup()==SqliteLilaStore._SCHEMA_VERSION
    resumed=SqliteLilaImageStore(restored,KEY)
    assert run(resumed.get_job(principal_id="owner",job_id=job["job_id"]))["state"]=="failed"
    assert run(resumed.claim_submission(principal_id="owner",job_id=job["job_id"])) is False
    assert state["post_prompt"]==0
    assert run(store.get_job(principal_id="owner",job_id=job["job_id"]))["state"]=="prepared"


def test_activated_image_store_marker_rejects_complete_schema_removal(tmp_path):
    from galaxy_backend.lila_core.sqlite_store import LilaStoreIntegrityError
    path=tmp_path / "lila.sqlite3"
    core=SqliteLilaStore(path,KEY)
    run(core.initialize())
    run(core.enable_image_storage())
    snapshot=tmp_path / "snapshot.sqlite3"
    run(core.backup_to(snapshot))
    assert SqliteLilaStore(snapshot,KEY).verify_backup()==29
    with sqlite3.connect(snapshot) as conn:
        for table in ("lila_image_assets","lila_image_jobs","lila_image_providers","lila_image_meta"):
            conn.execute(f"DROP TABLE {table}")
    with pytest.raises(LilaStoreIntegrityError):
        SqliteLilaStore(snapshot,KEY).verify_backup()


def test_unactivated_core_never_creates_image_tables(tmp_path):
    path=tmp_path / "lila.sqlite3"
    core=SqliteLilaStore(path,KEY)
    run(core.initialize())
    with sqlite3.connect(path) as conn:
        names={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "lila_image_activation" in names
    assert not {"lila_image_jobs","lila_image_assets","lila_image_providers","lila_image_meta"} & names
