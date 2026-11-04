"""`innova-agent bench`: wall time, peak memory and API latency on one contract package.

Each measurement runs in its own Python process (`python -m innova_agent.bench <step> <json>`),
so peak RSS is per step and "cold" really means empty caches:

- `impact`: the full reference engine over every event (`reference.run.run_reference`), per mode
- `daily`: open the package, `run_daily_triage` for the busy day (cold: builds the engine tables),
  again (warm), then every working day of its week
- `api`: one endpoint through the FastAPI app (TestClient, no network): the first request is
  cold, then `repeat` warm requests over the day's items (p50 / p95 / max)
- `today`: the agent requests the Today page makes server-side (`/ui/events-meta`, then
  `/ui/events?limit=1000`), cold then warm

The report holds aggregates only (seconds, MB, row counts): never a code, a key or a name.
Targets (the issue): nightly run (impact-run + run_daily_triage for the day) < 120 s; API p95
< 1 s.
"""

import json
import os
import platform
import resource
import secrets
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import duckdb

from innova_agent.machine import ensure_package_allowed

Result = dict[str, Any]
Runner = Callable[[str, dict[str, Any]], Result]

NIGHTLY_TARGET_S = 120.0
API_P95_TARGET_S = 1.0
QUESTIONS = (
    "why is this urgent?",
    "which customers are late?",
    "what if they deliver 3 days earlier?",
)
ENDPOINTS = ("events", "detail", "links", "assistant")
MODES = ("announced", "risk")


@dataclass(frozen=True)
class BenchConfig:
    data_dir: Path
    day: date | None = None  # default: the day with the most delay events
    repeat: int = 20


# ---- helpers ------------------------------------------------------------------------------------
def peak_rss_mb() -> float:
    """Peak resident memory of this process (macOS reports bytes, Linux KiB)."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1e6 if platform.system() == "Darwin" else 1e3), 1)


def busiest_day(data_dir: Path) -> date:
    path = Path(data_dir) / "contract" / "delay_events.parquet"
    with duckdb.connect() as con:
        row = con.execute(
            "SELECT sent_date FROM read_parquet(?) GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1",
            [str(path)],
        ).fetchone()
    if row is None:
        raise ValueError("the package has no delay events")
    day: date = row[0]
    return day


def week_of(day: date, last: date) -> list[date]:
    """Monday to Friday of `day`'s week, never after `last` (the export date)."""
    monday = day - timedelta(days=day.weekday())
    return [d for d in (monday + timedelta(days=k) for k in range(5)) if d <= last]


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (q in [0, 1]); 0.0 when empty."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(-(-q * len(ordered) // 1))))
    return ordered[rank - 1]


def _timed[T](fn: Callable[[], T]) -> tuple[T, float]:
    start = time.perf_counter()
    out = fn()
    return out, round(time.perf_counter() - start, 3)


# ---- steps (each runs in a fresh process) -------------------------------------------------------
def step_impact(data_dir: Path, mode: str) -> Result:
    from innova_agent.reference.run import run_reference
    from innova_agent.reference.schema import ArrivalMode, EngineConfig

    arrival: ArrivalMode = "risk" if mode == "risk" else "announced"
    result, wall = _timed(lambda: run_reference(data_dir, EngineConfig(arrival=arrival)))
    return {
        "mode": mode,
        "wall_s": wall,
        "peak_rss_mb": peak_rss_mb(),
        "events": result.events.num_rows,
        "links": result.links.num_rows,
        "impact_links": result.impact_links.num_rows,
    }


def step_daily(data_dir: Path, day: date) -> Result:
    from innova_agent.data.contract_data import ContractData
    from innova_agent.pipeline.run import run_daily_triage

    data, open_s = _timed(lambda: ContractData(data_dir))
    with data:
        run, cold_s = _timed(lambda: run_daily_triage(data, day))
        _again, warm_s = _timed(lambda: run_daily_triage(data, day))
        week = week_of(day, data.export_date)
        per_day = [_timed(partial(run_daily_triage, data, d))[1] for d in week]
    return {
        "open_s": open_s,
        "busy_day_cold_s": cold_s,
        "busy_day_warm_s": warm_s,
        "busy_day_items": len(run.items),
        "week_days": len(week),
        "week_total_s": round(sum(per_day), 3),
        "week_max_day_s": max(per_day, default=0.0),
        "peak_rss_mb": peak_rss_mb(),
    }


def _client(data_dir: Path) -> tuple[Any, dict[str, str]]:
    token = secrets.token_hex(16)
    os.environ.update(
        DATA_DIR=str(data_dir),
        INTERNAL_API_TOKEN=token,
        LLM_PROVIDER="fake",
        ASSISTANT_MODE="rules",
        OLLAMA_URL="http://127.0.0.1:9",
        LOG_LEVEL="WARNING",
    )
    from fastapi.testclient import TestClient

    from innova_agent.api import events as events_api
    from innova_agent.api.main import create_app
    from innova_agent.config import get_settings

    get_settings.cache_clear()
    events_api.clear_caches()
    return TestClient(create_app()), {"X-Internal-Token": token}


def _request(
    client: Any, headers: dict[str, str], endpoint: str, day: date, key: str, k: int
) -> Any:
    params = {"as_of": day.isoformat(), "mode": "announced"}
    if endpoint == "events":
        response = client.get("/ui/events", headers=headers, params={**params, "limit": 1000})
    elif endpoint == "meta":
        response = client.get("/ui/events-meta", headers=headers)
    elif endpoint == "assistant":
        body = {"question": QUESTIONS[k % len(QUESTIONS)]}
        response = client.post(
            f"/ui/events/{key}/assistant", headers=headers, params=params, json=body
        )
    else:
        suffix = "/links" if endpoint == "links" else ""
        response = client.get(f"/ui/events/{key}{suffix}", headers=headers, params=params)
    if response.status_code != 200:
        raise RuntimeError(f"{endpoint}: HTTP {response.status_code}")
    return response.json()


def _key(keys: list[str], k: int) -> str:
    return keys[k % len(keys)] if keys else ""


def step_api(data_dir: Path, day: date, endpoint: str, keys: list[str], repeat: int) -> Result:
    client, headers = _client(data_dir)
    first = keys[0] if keys else ""
    payload, cold = _timed(lambda: _request(client, headers, endpoint, day, first, 0))
    warm = [
        _timed(partial(_request, client, headers, endpoint, day, _key(keys, k), k))[1]
        for k in range(repeat)
    ]
    out: Result = {
        "endpoint": endpoint,
        "cold_s": cold,
        "warm_p50_s": percentile(warm, 0.5),
        "warm_p95_s": percentile(warm, 0.95),
        "warm_max_s": max(warm, default=0.0),
        "n": len(warm),
        "peak_rss_mb": peak_rss_mb(),
    }
    if endpoint == "events":
        out["items"] = len(payload["items"])
        out["_keys"] = [i["key"] for i in payload["items"]]  # internal: never written
    return out


def step_today(data_dir: Path, day: date, repeat: int) -> Result:
    client, headers = _client(data_dir)

    def page() -> None:
        _request(client, headers, "meta", day, "", 0)
        _request(client, headers, "events", day, "", 0)

    _none, cold = _timed(page)
    warm = [_timed(page)[1] for _ in range(repeat)]
    return {
        "cold_s": cold,
        "warm_p50_s": percentile(warm, 0.5),
        "warm_p95_s": percentile(warm, 0.95),
        "n": len(warm),
    }


def child(step: str, args: dict[str, Any]) -> Result:
    """Dispatch one step (in this process)."""
    data_dir = Path(args["data_dir"])
    day = date.fromisoformat(args["day"]) if "day" in args else None
    if step == "impact":
        return step_impact(data_dir, str(args["mode"]))
    if day is None:
        raise ValueError(f"{step} needs a day")
    if step == "daily":
        return step_daily(data_dir, day)
    if step == "api":
        return step_api(
            data_dir, day, str(args["endpoint"]), list(args["keys"]), int(args["repeat"])
        )
    if step == "today":
        return step_today(data_dir, day, int(args["repeat"]))
    raise ValueError(f"unknown bench step {step!r}")


def run_child(step: str, args: dict[str, Any]) -> Result:  # pragma: no cover - subprocess
    proc = subprocess.run(  # noqa: S603 - our own module, arguments built here
        [sys.executable, "-m", "innova_agent.bench", step, json.dumps(args)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"bench step {step} failed (exit {proc.returncode})")
    result: Result = json.loads(proc.stdout.strip().splitlines()[-1])
    return result


# ---- the whole bench --------------------------------------------------------------------------
def run_bench(cfg: BenchConfig, runner: Runner = run_child) -> Result:
    data_dir = str(Path(cfg.data_dir).resolve())
    ensure_package_allowed(Path(data_dir))  # MACHINE=laptop: synthetic packages only
    day = cfg.day or busiest_day(Path(data_dir))
    base = {"data_dir": data_dir, "day": day.isoformat()}
    impact = {m: runner("impact", {"data_dir": data_dir, "mode": m}) for m in MODES}
    daily = runner("daily", base)
    events = runner("api", {**base, "endpoint": "events", "keys": [], "repeat": cfg.repeat})
    keys = list(events.pop("_keys", []))
    api = {"events": events}
    for endpoint in ENDPOINTS[1:]:
        args = {**base, "endpoint": endpoint, "keys": keys, "repeat": cfg.repeat}
        api[endpoint] = runner("api", args) if keys else {"endpoint": endpoint, "skipped": True}
    today = runner("today", {**base, "repeat": cfg.repeat})
    nightly = round(impact["announced"]["wall_s"] + daily["open_s"] + daily["busy_day_cold_s"], 3)
    p95 = max(float(a.get("warm_p95_s", 0.0)) for a in api.values())
    return {
        "day": day.isoformat(),
        "impact": impact,
        "daily": daily,
        "api": api,
        "today": today,
        "nightly_s": nightly,
        "targets": {
            "nightly_under_120s": nightly < NIGHTLY_TARGET_S,
            "api_warm_p95_under_1s": p95 < API_P95_TARGET_S,
        },
    }


def render(result: Result, counts: dict[str, int]) -> str:
    """Markdown report (aggregates only)."""
    imp, daily, today = result["impact"], result["daily"], result["today"]
    lines = [
        "# Bench",
        "",
        f"- busy day: {result['day']} ({daily['busy_day_items']} items)",
        "- package: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()),
        "",
        "| measure | value |",
        "|---|---|",
        *(
            f"| impact-run {m}: wall / peak RSS | {imp[m]['wall_s']} s / "
            f"{imp[m]['peak_rss_mb']} MB |"
            for m in MODES
        ),
        f"| daily: open package | {daily['open_s']} s |",
        f"| daily: busy day cold / warm | {daily['busy_day_cold_s']} s / "
        f"{daily['busy_day_warm_s']} s |",
        f"| daily: week ({daily['week_days']} days) total / worst day | "
        f"{daily['week_total_s']} s / {daily['week_max_day_s']} s |",
        f"| daily: peak RSS | {daily['peak_rss_mb']} MB |",
        *(
            f"| API {name}: cold / warm p50 / p95 | {a['cold_s']} s / {a['warm_p50_s']} s / "
            f"{a['warm_p95_s']} s |"
            for name, a in result["api"].items()
            if not a.get("skipped")
        ),
        f"| Today (agent side): cold / warm p95 | {today['cold_s']} s / {today['warm_p95_s']} s |",
        f"| nightly (impact-run + open + busy day) | {result['nightly_s']} s |",
        "",
        "Targets: "
        + ", ".join(f"{k} {'met' if v else 'NOT met'}" for k, v in result["targets"].items()),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:  # pragma: no cover - the child process entry
    step, args = argv[0], json.loads(argv[1])
    print(json.dumps(child(step, args), default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
