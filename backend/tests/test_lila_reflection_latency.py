"""Paired Windows staging measurement for foreground chat during durable reflection."""

import asyncio
import ctypes
import json
import os
import statistics
import subprocess
import time
from ctypes import wintypes

import httpx
import pytest

from galaxy_backend.lila_core.context import ContextAssembler
from galaxy_backend.lila_core.contracts import CoreTurnRequest, CoreTurnResponse
from galaxy_backend.lila_core.openai_compatible import OpenAICompatibleConfig, OpenAICompatibleModelAdapter
from galaxy_backend.lila_core.service import CoreTurnService
from galaxy_backend.lila_core.sqlite_store import SqliteLilaStore
from test_lila_reflection import KEY, fail_during_planning


_OWNER = "latency-fixture"
_PROMPT = "Reply with the single word READY."


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("page_fault_count", wintypes.DWORD),
        *((name, ctypes.c_size_t) for name in (
            "peak_working_set", "working_set", "peak_paged_pool", "paged_pool",
            "peak_nonpaged_pool", "nonpaged_pool", "pagefile", "peak_pagefile",
        )),
    ]


def _working_set():
    counters = _ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not ctypes.windll.psapi.GetProcessMemoryInfo(
        ctypes.c_void_p(-1), ctypes.byref(counters), counters.cb,
    ):
        raise OSError("Could not read Windows process memory counters")
    return counters.working_set


async def _sample_gpu():
    process = await asyncio.create_subprocess_exec(
        "nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0
    gpu, memory = output.decode("ascii").splitlines()[0].split(",")
    return int(gpu), int(memory)


async def _measure_resources(stop):
    previous_cpu, previous_time = time.process_time(), time.perf_counter()
    cpu_peak, ram_peak, gpu_peak, vram_peak, samples = 0, 0, 0, 0, 0
    while not stop.is_set():
        gpu, memory = await _sample_gpu()
        if stop.is_set():
            break
        now_cpu, now_time = time.process_time(), time.perf_counter()
        cpu_peak = max(cpu_peak, 100 * (now_cpu - previous_cpu) / (now_time - previous_time))
        ram_peak = max(ram_peak, _working_set())
        gpu_peak, vram_peak = max(gpu_peak, gpu), max(vram_peak, memory)
        previous_cpu, previous_time = now_cpu, now_time
        samples += 1
        try:
            await asyncio.wait_for(stop.wait(), 0.10)
        except TimeoutError:
            continue
    return {"cpu_one_core_pct": cpu_peak if samples else None, "ram_bytes": ram_peak if samples else None,
            "gpu_device_pct": gpu_peak if samples else None, "gpu_device_mib": vram_peak if samples else None,
            "samples": samples}


async def _compare(tmp_path, adapter, *, pairs, measure=None):
    results = {"idle": [], "reflection": []}
    for pair in range(pairs):
        order = ("idle", "reflection") if pair % 2 == 0 else ("reflection", "idle")
        for arm in order:
            store = SqliteLilaStore(tmp_path / f"{pair}-{arm}.sqlite3", KEY)
            for index in range(12):
                await fail_during_planning(store, _OWNER, f"experience-{index}")
            started, stop = asyncio.Event(), asyncio.Event()
            completed_during_turn = 0

            class ForegroundAdapter:
                async def generate(self, context):
                    started.set()
                    return await adapter.generate(context.model_copy(update={"max_output_tokens": 128}))

            async def reflect():
                nonlocal completed_during_turn
                await started.wait()
                while not stop.is_set() and await store.reflect_next():
                    if not stop.is_set():
                        completed_during_turn += 1
                    await asyncio.sleep(0)

            service = CoreTurnService(ContextAssembler(store, store, history_limit=0), ForegroundAdapter(), store)
            worker = asyncio.create_task(reflect()) if arm == "reflection" else None
            sampler = asyncio.create_task(measure(stop)) if measure else None
            before = time.perf_counter()
            row = {"pair": pair, "success": False}
            try:
                response = await service.handle(
                    CoreTurnRequest(conversation_id="foreground", message=_PROMPT), principal_id=_OWNER,
                )
                row["success"] = response.text.strip().upper() == "READY"
            except Exception as error:
                if measure is None:
                    raise
                row["error"] = type(error).__name__
            finally:
                row["latency_ms"] = 1000 * (time.perf_counter() - before)
                stop.set()
                started.set()
                if worker:
                    await worker
                if sampler:
                    row["resources"] = await sampler
            row["overlapping_jobs"] = completed_during_turn
            results[arm].append(row)
    return results


def _summarize(results):
    idle, loaded = results["idle"], results["reflection"]
    paired = list(zip(idle, loaded, strict=True))
    assert all(plain["pair"] == busy["pair"] for plain, busy in paired)
    ratios = [busy["latency_ms"] / plain["latency_ms"] for plain, busy in paired]
    return {
        "paired_median_increase_pct": 100 * (statistics.median(ratios) - 1),
        "median_ms": {arm: statistics.median(row["latency_ms"] for row in rows) for arm, rows in results.items()},
        "successes": {arm: sum(row["success"] for row in rows) for arm, rows in results.items()},
        "foreground_regressions": sum(plain["success"] and not busy["success"] for plain, busy in paired),
        "overlap_pairs": sum(row["overlapping_jobs"] > 0 for row in loaded),
        "trials": results,
    }


@pytest.mark.asyncio
async def test_reflection_latency_protocol_with_fixture_model(tmp_path, monkeypatch):
    async def fixture_gpu():
        return 17, 256

    monkeypatch.setattr(__name__ + "._sample_gpu", fixture_gpu)
    monkeypatch.setattr(__name__ + "._working_set", lambda: 1024)

    class FixtureModel:
        async def generate(self, context):
            assert context.max_output_tokens == 128
            await asyncio.sleep(0.35)
            return CoreTurnResponse(conversation_id=context.conversation_id, text="READY")

    summary = _summarize(await _compare(tmp_path, FixtureModel(), pairs=2, measure=_measure_resources))
    assert summary["successes"] == {"idle": 2, "reflection": 2}
    assert summary["overlap_pairs"] == 2
    assert all(row["overlapping_jobs"] == 0 for row in summary["trials"]["idle"])
    for rows in summary["trials"].values():
        for row in rows:
            assert row["resources"]["samples"] > 0
            assert row["resources"]["ram_bytes"] == 1024
            assert row["resources"]["gpu_device_pct"] == 17
            assert row["resources"]["gpu_device_mib"] == 256


@pytest.mark.asyncio
async def test_live_windows_reflection_latency(tmp_path):
    model = os.getenv("LILA_REFLECTION_LATENCY_MODEL")
    if os.name != "nt" or not model:
        pytest.skip("Set a local model for the opt-in Windows staging benchmark")
    async with httpx.AsyncClient(trust_env=False) as client:
        adapter = OpenAICompatibleModelAdapter(client, OpenAICompatibleConfig(
            provider_id="loopback", base_url="http://127.0.0.1:1234/v1", model_id=model,
            reasoning_off_model_id=model if model.startswith("qwen") else None,
        ))
        await adapter.generate(await _warmup_context(tmp_path))
        summary = _summarize(await _compare(tmp_path, adapter, pairs=12, measure=_measure_resources))
    print("LIVE_REFLECTION_LATENCY " + json.dumps(summary, sort_keys=True))


async def _warmup_context(tmp_path):
    store = SqliteLilaStore(tmp_path / "warmup.sqlite3", KEY)
    context = await ContextAssembler(store, store).assemble(
        CoreTurnRequest(conversation_id="warmup", message=_PROMPT), principal_id=_OWNER,
    )
    return context.model_copy(update={"max_output_tokens": 128})
