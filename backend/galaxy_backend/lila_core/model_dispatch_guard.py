"""Hold a synchronous authority guard while an async transport writes a request body."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, asynccontextmanager
from threading import Event

import httpx


class _GuardedModelBody(httpx.AsyncByteStream):
    def __init__(self, payload: bytes, guard: Callable[[], AbstractContextManager[None]]) -> None:
        self._payload = payload
        self._guard = guard
        self._release = Event()
        self._worker: asyncio.Task[None] | None = None

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._release.is_set() or self._worker is not None:
            raise RuntimeError("Guarded model request bodies cannot be replayed")
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[None] = loop.create_future()

        def finish_acquisition(error: BaseException | None = None) -> None:
            if not ready.done():
                if error is None:
                    ready.set_result(None)
                else:
                    ready.set_exception(error)

        def hold() -> None:
            try:
                with self._guard():
                    loop.call_soon_threadsafe(finish_acquisition)
                    self._release.wait()
            except BaseException as error:
                loop.call_soon_threadsafe(finish_acquisition, error)
                raise

        self._worker = asyncio.create_task(asyncio.to_thread(hold))
        try:
            await ready
            yield self._payload
        finally:
            await self.aclose()

    async def aclose(self) -> None:
        self._release.set()
        if self._worker is not None:
            await asyncio.shield(self._worker)


@asynccontextmanager
async def guarded_model_body(
    payload: bytes, guard: Callable[[], AbstractContextManager[None]],
) -> AsyncIterator[httpx.AsyncByteStream]:
    """Use a single body write with an explicit cleanup boundary on failed sends.

    The guard is entered at the first body pull, on one worker thread. The
    installed HTTP transport writes that chunk before pulling again. Advancing
    to end-of-body releases the guard before response reading or streaming.
    Wrap the entire HTTP request in this context so a failed body write releases
    the worker even if the transport never pulls the next chunk.
    """
    body = _GuardedModelBody(payload, guard)
    try:
        yield body
    finally:
        await body.aclose()


@asynccontextmanager
async def stream_model_request(
    client: httpx.AsyncClient, endpoint: str, payload: dict, headers: dict[str, str], timeout: float,
    guard: Callable[[], AbstractContextManager[None]] | None,
) -> AsyncIterator[httpx.Response]:
    if guard is None:
        async with client.stream("POST", endpoint, json=payload, headers=headers,
                                 timeout=timeout, follow_redirects=False) as response:
            yield response
        return

    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    request_headers = httpx.Headers(headers)
    request_headers["Content-Type"] = "application/json"
    request_headers["Content-Length"] = str(len(encoded))
    async with guarded_model_body(encoded, guard) as body:
        async with client.stream("POST", endpoint, content=body, headers=request_headers,
                                 timeout=timeout, follow_redirects=False) as response:
            yield response
