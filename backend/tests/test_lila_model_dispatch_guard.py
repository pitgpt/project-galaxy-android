import asyncio
import json
from contextlib import contextmanager
from threading import Event, get_ident

import pytest
import httpx

from galaxy_backend.lila_core.model_dispatch_guard import guarded_model_body, stream_model_request


@pytest.mark.asyncio
async def test_guard_spans_the_body_write_and_releases_before_response_reading():
    thread_ids = []

    @contextmanager
    def guard():
        thread_ids.append(get_ident())
        try:
            yield
        finally:
            thread_ids.append(get_ident())

    async with guarded_model_body(b"fixture", guard) as body:
        chunks = aiter(body)
        assert await anext(chunks) == b"fixture"
        assert len(thread_ids) == 1 and thread_ids[0] != get_ident()
        with pytest.raises(StopAsyncIteration):
            await anext(chunks)
        assert thread_ids == [thread_ids[0]] * 2
        with pytest.raises(RuntimeError, match="cannot be replayed"):
            await anext(aiter(body))


@pytest.mark.asyncio
async def test_revocation_before_first_body_pull_delivers_no_bytes():
    @contextmanager
    def revoked():
        raise PermissionError("Lesson was revoked")
        yield

    with pytest.raises(PermissionError, match="revoked"):
        async with guarded_model_body(b"fixture", revoked) as body:
            await anext(aiter(body))


@pytest.mark.asyncio
async def test_failed_body_write_releases_even_without_a_second_pull():
    released = Event()

    @contextmanager
    def guard():
        try:
            yield
        finally:
            released.set()

    with pytest.raises(OSError, match="write interrupted"):
        async with guarded_model_body(b"fixture", guard) as body:
            chunks = aiter(body)
            assert await anext(chunks) == b"fixture"
            raise OSError("write interrupted")
    assert released.is_set()
    await chunks.aclose()


@pytest.mark.asyncio
async def test_cancelled_acquisition_does_not_leave_the_worker_holding_the_guard():
    started, allow_acquisition, released = Event(), Event(), Event()

    @contextmanager
    def guard():
        started.set()
        assert allow_acquisition.wait(5)
        try:
            yield
        finally:
            released.set()

    async with guarded_model_body(b"fixture", guard) as body:
        pull = asyncio.create_task(anext(aiter(body)))
        assert await asyncio.to_thread(started.wait, 5)
        pull.cancel()
        allow_acquisition.set()
        with pytest.raises(asyncio.CancelledError):
            await pull
    assert released.is_set()


@pytest.mark.asyncio
async def test_http_request_writes_the_full_body_while_guarded_then_reads_response():
    held = Event()

    @contextmanager
    def guard():
        held.set()
        try:
            yield
        finally:
            held.clear()

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            delivered = bytearray()
            async for chunk in request.stream:
                assert held.is_set()
                delivered.extend(chunk)
            assert not held.is_set()
            assert len(delivered) == int(request.headers["Content-Length"])
            assert json.loads(delivered) == {"message": "Проверка"}
            return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=Transport()) as client:
        async with stream_model_request(client, "http://127.0.0.1/chat", {"message": "Проверка"}, {}, 5, guard) as response:
            assert not held.is_set()
            await response.aread()
            assert response.json() == {"ok": True}
