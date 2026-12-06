"""Performance budget of the reconciliation engine (opt-in: ``ASSETRA_PERF=1``, PostgreSQL).

10'000 objects of the fake kind: first run <= 180 s, unchanged second run <= 20 s with no inventory writes,
100 changed objects <= 30 s, resident memory growth <= 200 MB. Prints the measured numbers.
"""

from __future__ import annotations

import os
import resource
import sys
import time

import httpx
import pytest
from connkit import make_instance, run_connector
from fakekind import FEED, obj
from sqlalchemy import func, select

from assetra.core.models import Asset, ChangeEvent
from assetra.core.runtime import Runtime

N = int(os.environ.get("ASSETRA_PERF_OBJECTS", "10000"))

pytestmark = pytest.mark.skipif(os.environ.get("ASSETRA_PERF") != "1", reason="set ASSETRA_PERF=1")


def rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


async def counts(rt: Runtime) -> tuple[int, int]:
    async with rt.db.sessionmaker() as s:
        assets = int(await s.scalar(select(func.count()).select_from(Asset)) or 0)
        history = int(  # asset events only: the run itself adds connector and connector_run events
            await s.scalar(
                select(func.count()).select_from(ChangeEvent).where(ChangeEvent.entity_type == "asset")
            )
            or 0
        )
    return assets, history


def feed(changed: int = 0) -> list[object]:
    return [
        obj(
            f"box-{i}",
            name=f"Box {i:05d}",
            serial=f"S{i:06d}",
            os="Windows" if i < changed else "Linux",
            ram_gb=i % 64,
            status="active",
        )
        for i in range(N)
    ]


async def test_engine_performance_budget(api: httpx.AsyncClient, runtime: Runtime, database_url: str) -> None:
    if not database_url.startswith("postgresql"):
        pytest.skip("the budget is defined for PostgreSQL")
    await make_instance(runtime, "perf", stale_guard_percent=None)
    rss0 = rss_mb()

    FEED["perf"] = feed()
    t = time.perf_counter()
    first = await run_connector(runtime, "perf")
    first_s = time.perf_counter() - t
    assert first.status == "succeeded", (first.error, first.counts)
    assert first.counts["created"] == N
    assets1, history1 = await counts(runtime)

    t = time.perf_counter()
    second = await run_connector(runtime, "perf")
    second_s = time.perf_counter() - t
    assets2, history2 = await counts(runtime)
    assert second.counts["unchanged"] == N and second.counts["updated"] == 0
    assert (assets2, history2) == (assets1, history1)  # zero inventory writes

    FEED["perf"] = feed(changed=100)
    t = time.perf_counter()
    third = await run_connector(runtime, "perf")
    third_s = time.perf_counter() - t
    assert third.counts["updated"] == 100
    growth = rss_mb() - rss0

    print(
        f"\nPERF objects={N} first_run={first_s:.1f}s second_run_unchanged={second_s:.1f}s "
        f"changed_100={third_s:.1f}s rss_growth={growth:.0f}MB"
    )
    assert first_s <= 180 and second_s <= 20 and third_s <= 30 and growth <= 200
