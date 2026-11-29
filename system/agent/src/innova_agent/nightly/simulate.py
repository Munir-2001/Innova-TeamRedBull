# App (steps 3, 9): the `innova-agent simulate` and `sim-compare` commands: the daily run replayed
#   day by day on a private copy of a package, no LLM.
# Input -> output: a contract package + a date range -> <root>/<sim_id>/ with one day file of
#   counts per calendar day; two such folders -> a comparison of counts.
# Called by: innova_agent/cli.py (make simulate).
"""Simulation core (#51; design: plans_2026-11-16/audits/4-simulations-ui.md §2).

Layout under `--root`:

    <sim_id>/sim.json              range, source kind, source manifest hash, commit, config, status
    <sim_id>/package/contract/…    ONE copy of the source package (never the source itself)
    <sim_id>/days/<YYYY-MM-DD>.json   the day's counts and the sha256 of its ranked event keys
    <sim_id>/digests/<YYYY-MM-DD>.json   per event: sha256(key) -> sha256(state), for sim-compare
    <sim_id>/logs/sim.jsonl        one line per day: status and counts

`sim_id` hashes the config, the range, the source package's manifest, the source kind and the code
commit: a change of any of them is another simulation, never a mix in one folder.

Per calendar day D:
- `source: export`: `run_daily_triage(D)` on the copy; its `delay_events` are the export's.
- `source: store`: first `write_delay_events` rebuilds the copy's `delay_events` from an
  `EventInputs` reader as of D (every email sent on or before D), then the daily run. The open
  package reads the new table again (`ContractData.reload_delay_events`): the engine runs only
  on the events whose row is new since the day before.
  `run_simulation` takes any `EventInputs` (tests pass `InMemoryEventInputs`); the CLI builds
  `LazyStoreEventInputs` from `--mail-store`, `--readings-store` and `--reading-key` (plan S8). The
  stores are only read; the reading key is part of the simulation's identity, their content not.

Days run in parallel with `workers` > 1 (`--workers`, setting SIM_WORKERS; default
`default_workers()`): a pool of spawned processes, each with its own `ContractData` (and, for
`source: store`, its own copy of the package under `<sim_id>/.work/`, since a store day rewrites
`delay_events`). Days are handed out in chunks, the results come back in day order and only this
process writes the day files and the log, so a parallel run writes the same bytes as a serial
one, and an interrupted run leaves a prefix of done days for `--resume`. The number of workers is
not part of `sim_id`: it never changes a result.

Rules: the source package is opened read-only (copied once) and no `current` is touched; a root
inside the source package, inside DATA_DIR or inside the repo is refused (and a root holding the
package or DATA_DIR); nothing holds a wall-clock value, so a rerun writes byte-equal day files; a
day with a valid file of the same `sim_id` is skipped on `--resume`; the machine lock is checked on
the source before anything is read; files and logs hold counts and hashes, never ids, codes,
dates of events or text. No LLM is called: the daily run uses the fake provider.
"""

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Generator, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

from innova_agent.config import get_settings
from innova_agent.machine import ensure_package_allowed, repo_root
from innova_agent.nightly.link_replay import _commit
from innova_agent.pipeline.models import DailyRun, DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from steps.s01_email_in.mail_store import MailStore
from steps.s01_email_in.package import copy_package
from steps.s02_delay_event.readings_store import ReadingKey, ReadingsStore
from steps.s03_po_line.link import PackageIndex
from steps.s03_po_line.package_events import EventInputs, EventsError, write_delay_events
from steps.s03_po_line.store_inputs import LazyStoreEventInputs
from steps.shared.contract import schema as cs
from steps.shared.data.contract_data import ContractData
from steps.shared.engine.schema import EngineConfig
from steps.shared.nightly.config import ExtractConfig, NightlyConfigError, load_config
from steps.shared.stores.core import MigrationError

Source = Literal["export", "store"]
SOURCES: tuple[Source, ...] = ("export", "store")
SIM_FILE, PACKAGE_DIR, DAYS_DIR, DIGESTS_DIR, LOG_FILE = (
    "sim.json",
    "package",
    "days",
    "digests",
    "logs/sim.jsonl",
)
WORK_DIR = ".work"  # the workers' package copies (store source), removed after the run
MAX_CHUNK_DAYS = 7  # days per task handed to a worker
# scalar counts of a day file, compared one by one by sim-compare
DAY_COUNTS = ("emails", "events", "announced", "predicted", "link_by_hand")
DAY_GROUPS = ("by_urgency", "by_proposal", "by_group")


class SimError(RuntimeError):
    """The simulation cannot run. Messages name paths, settings and counts, never data values."""


@dataclass(frozen=True)
class SimConfig:
    package: Path
    root: Path
    start: date
    end: date
    source: Source = "export"
    options: PipelineOptions = field(default_factory=PipelineOptions)
    extract: ExtractConfig | None = None  # store: the linking and sender settings
    reading_key: str | None = None  # store: provider/model/prompt of the readings used


@dataclass(frozen=True)
class SimOutcome:
    sim_id: str
    folder: Path
    days_run: int
    days_skipped: int


# ---- placement -----------------------------------------------------------------------------------
def _inside(path: Path, folder: Path) -> bool:
    resolved, root = path.expanduser().resolve(), folder.expanduser().resolve()
    return resolved == root or resolved.is_relative_to(root)


def check_root(root: Path, package: Path) -> None:
    """Refuse a root that could reach the source, the app's data or the repo."""
    data_dir = Path(get_settings().data_dir)
    for name, folder in (("the source package", package), ("DATA_DIR", data_dir)):
        if _inside(root, folder) or _inside(folder, root):
            raise SimError(f"simulate refused: --root {root} overlaps {name} ({folder})")
    repo = repo_root()
    if repo is not None and _inside(root, repo):
        raise SimError(f"simulate refused: --root {root} is inside the repo ({repo})")


# ---- identity ------------------------------------------------------------------------------------
def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dumps(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, indent=2, default=str) + "\n"


def config_record(cfg: SimConfig) -> dict[str, Any]:
    """Every setting that changes a day's result (no path: the same run anywhere is the same)."""
    settings = get_settings()
    record: dict[str, Any] = {
        "options": asdict(cfg.options),
        "margin_t2": settings.margin_t2,
        "workdays": settings.workdays,
        "stock_mode": settings.stock_mode,
        "stock_max_age_days": settings.stock_max_age_days,
        "stock_max_age_basis": settings.stock_max_age_basis,
        "stock_overdue_max_days": settings.stock_overdue_max_days,
        "overdue_supply_max_days": settings.overdue_supply_max_days,
        "stock_overdue": EngineConfig().stock_overdue,
        "stock_overlap": settings.stock_overlap,
        "stock_item": settings.stock_item,
        "stock_backfill": settings.stock_backfill,
    }
    if settings.stock_warehouses.strip():  # only when set: earlier simulations keep their id
        record["stock_warehouses"] = settings.stock_warehouses
    if cfg.source == "store" and cfg.extract is not None:
        record["linking"] = cfg.extract.linking.model_dump(mode="json")
        record["sender"] = cfg.extract.sender.model_dump(mode="json")
        record["own_domains"] = sorted(cfg.extract.own_domains)
    if cfg.source == "store" and cfg.reading_key is not None:
        record["reading_key"] = cfg.reading_key
    return record


def manifest_sha(package: Path) -> str:
    manifest = package / cs.CONTRACT_DIR / cs.MANIFEST
    try:
        return hashlib.sha256(manifest.read_bytes()).hexdigest()
    except OSError:
        raise SimError(f"no contract manifest at {manifest}") from None


def sim_identity(cfg: SimConfig) -> dict[str, Any]:
    return {
        "from": cfg.start.isoformat(),
        "to": cfg.end.isoformat(),
        "source": cfg.source,
        "source_manifest_sha256": manifest_sha(cfg.package),
        "commit": _commit(),
        "config": config_record(cfg),
    }


def sim_id_of(identity: dict[str, Any]) -> str:
    return _sha(json.dumps(identity, sort_keys=True, default=str))[:16]


# ---- one day -------------------------------------------------------------------------------------
def _days(start: date, end: date) -> Iterator[date]:
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def _event_token(item: DayItem) -> str:
    return f"{item.source}:{item.event_key}"


def _state(item: DayItem) -> str:
    """What sim-compare calls a change: PO line, new date, qty, proposal, urgency."""
    e = item.event
    return _sha(
        json.dumps(
            [*e.po_line.key, e.new_date.isoformat(), e.qty_used, item.proposal.action, item.urgency]
        )
    )


def day_record(sim_id: str, run: DailyRun, events_step: dict[str, int] | None) -> dict[str, Any]:
    """The day file: counts and one hash, nothing that names an email, an order or a party."""
    s = run.summary
    record: dict[str, Any] = {
        "sim_id": sim_id,
        "day": run.as_of.isoformat(),
        "emails": len(run.triage),
        "events": len(run.items),
        "announced": s.announced,
        "predicted": s.predicted,
        "link_by_hand": s.link_by_hand,
        "by_urgency": dict(s.by_urgency),
        "by_proposal": dict(s.by_proposal),
        "by_group": dict(s.by_group),
        "event_keys_sha256": _sha("\n".join(_event_token(i) for i in run.items)),
    }
    if events_step is not None:
        record["events_step"] = dict(sorted(events_step.items()))
    return record


def digest_record(sim_id: str, run: DailyRun) -> dict[str, Any]:
    events = {_sha(_event_token(i))[:16]: _state(i)[:16] for i in run.items}
    return {"sim_id": sim_id, "day": run.as_of.isoformat(), "events": dict(sorted(events.items()))}


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(_dumps(payload), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _done(folder: Path, sim_id: str, day: date) -> bool:
    name = f"{day.isoformat()}.json"
    return all(
        (rec := _read(folder / sub / name)) is not None
        and rec.get("sim_id") == sim_id
        and rec.get("day") == day.isoformat()
        for sub in (DAYS_DIR, DIGESTS_DIR)
    )


def _log(folder: Path, record: dict[str, Any]) -> None:
    path = folder / LOG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")


def _copy_once(source: Path, folder: Path) -> Path:
    """The simulation's own package: copied in full to a staging folder, then renamed."""
    package = folder / PACKAGE_DIR
    if (package / cs.CONTRACT_DIR / cs.MANIFEST).is_file():
        return package
    staging = folder / f".{PACKAGE_DIR}.tmp"
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(package, ignore_errors=True)
    copy_package(source, staging)
    os.replace(staging, package)
    return package


# ---- the days: here or in a pool ----------------------------------------------------------------
DayFiles = tuple[dict[str, Any], dict[str, Any]]  # (day record, digest record)


def default_workers() -> int:
    """SIM_WORKERS when set (> 0), else min(4, CPUs - 1), at least 1. Each worker loads the
    package into memory (about 1-1.5 GB on the live package), hence the cap."""
    configured = get_settings().sim_workers
    if configured > 0:
        return configured
    return max(1, min(4, (os.cpu_count() or 2) - 1))


class _DayRunner:
    """Simulates days on one package copy: the serial run, or one worker of the pool."""

    def __init__(
        self, package: Path, cfg: SimConfig, sim_id: str, reader: EventInputs | None
    ) -> None:
        self._package, self._cfg, self._sim_id, self._reader = package, cfg, sim_id, reader
        self._data: ContractData | None = None
        # store: the linking's index of po_lines and the catalogue, which no day changes
        self._index: PackageIndex | None = None

    def day(self, day: date) -> DayFiles:
        events_step = None
        if self._cfg.source == "store":
            if self._index is None and self._cfg.extract is not None:
                self._index = PackageIndex.load(self._package, self._cfg.extract.linking)
            events_step = write_delay_events(
                self._package, self._reader, self._cfg.extract, day, index=self._index
            )
            if self._data is not None:  # the table is rewritten: read it again
                self._data.reload_delay_events()
        if self._data is None:
            self._data = ContractData(self._package)
        run = run_daily_triage(self._data, day, self._cfg.options)
        return day_record(self._sim_id, run, events_step), digest_record(self._sim_id, run)

    def close(self) -> None:
        if self._data is not None:
            self._data.close()
            self._data = None


_worker: _DayRunner | None = None  # one per pool process


def _worker_init(folder: Path, cfg: SimConfig, sim_id: str, reader: EventInputs | None) -> None:
    global _worker
    package = folder / PACKAGE_DIR
    if cfg.source == "store":  # a store day rewrites delay_events: one copy per worker
        work = Path(tempfile.mkdtemp(prefix="worker-", dir=folder / WORK_DIR))
        copy_package(package, work / PACKAGE_DIR)
        package = work / PACKAGE_DIR
    _worker = _DayRunner(package, cfg, sim_id, reader)


def _worker_days(days: list[date]) -> list[DayFiles]:
    if _worker is None:
        raise SimError("the simulation worker was not initialised")
    return [_worker.day(day) for day in days]


def _chunks(days: list[date], workers: int) -> list[list[date]]:
    size = max(1, min(MAX_CHUNK_DAYS, math.ceil(len(days) / max(workers, 1))))
    return [days[i : i + size] for i in range(0, len(days), size)]


def _day_files(
    folder: Path,
    cfg: SimConfig,
    sim_id: str,
    reader: EventInputs | None,
    days: list[date],
    workers: int,
) -> Generator[DayFiles]:
    """The files of `days`, in day order: computed here, or by a pool of `workers` processes."""
    chunks = _chunks(days, workers)
    if workers <= 1 or len(chunks) <= 1:
        runner = _DayRunner(folder / PACKAGE_DIR, cfg, sim_id, reader)
        try:
            for day in days:
                yield runner.day(day)
        finally:
            runner.close()
        return
    work = folder / WORK_DIR
    shutil.rmtree(work, ignore_errors=True)  # a crashed run's copies
    work.mkdir()
    pool = ProcessPoolExecutor(
        max_workers=min(workers, len(chunks)),
        # spawn, never fork: this process may hold DuckDB connections and threads
        mp_context=multiprocessing.get_context("spawn"),
        initializer=_worker_init,
        initargs=(folder, cfg, sim_id, reader),
    )
    try:
        for files in pool.map(_worker_days, chunks):  # in submission (= day) order
            yield from files
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        shutil.rmtree(work, ignore_errors=True)


# ---- the run -------------------------------------------------------------------------------------
def run_simulation(
    cfg: SimConfig,
    *,
    events_reader: EventInputs | None = None,
    resume: bool = False,
    workers: int | None = None,
) -> SimOutcome:
    """Simulate every calendar day of [start, end]. The caller passes the `EventInputs` reader for
    `source: store` (`store_inputs.LazyStoreEventInputs`, plan S8); with `workers` > 1 it is
    pickled to each worker. `workers` None = `default_workers()`."""
    if cfg.end < cfg.start:
        raise SimError("simulate refused: --to is before --from")
    if cfg.source not in SOURCES:
        raise SimError(f"unknown source {cfg.source!r}")
    if cfg.source == "store" and (events_reader is None or cfg.extract is None):
        raise SimError(
            "source store needs an events reader and the extract section (linking, sender); "
            "the CLI builds the store-backed reader (plan S8)"
        )
    if workers is not None and workers < 1:
        raise SimError("simulate refused: --workers must be at least 1")
    ensure_package_allowed(cfg.package)  # MachineLockError before any table is read
    check_root(cfg.root, cfg.package)
    identity = sim_identity(cfg)
    sim_id = sim_id_of(identity)
    folder = cfg.root / sim_id
    if folder.exists() and not resume:
        raise SimError(f"simulate refused: {folder} exists; pass --resume to continue it")
    folder.mkdir(parents=True, exist_ok=True)
    days = list(_days(cfg.start, cfg.end))
    _write(folder / SIM_FILE, {"sim_id": sim_id, **identity, "status": "running"})
    _copy_once(cfg.package, folder)

    skip = {day for day in days if resume and _done(folder, sim_id, day)}
    todo = [day for day in days if day not in skip]
    n_workers = default_workers() if workers is None else workers
    files = _day_files(folder, cfg, sim_id, events_reader, todo, n_workers)
    ran = 0
    try:
        for day in days:
            if day in skip:
                _log(folder, {"day": day.isoformat(), "status": "skipped"})
                continue
            record, digest = next(files)
            _write(folder / DIGESTS_DIR / f"{day.isoformat()}.json", digest)
            _write(folder / DAYS_DIR / f"{day.isoformat()}.json", record)
            ran += 1
            counts = {k: record[k] for k in DAY_COUNTS}
            _log(folder, {"day": day.isoformat(), "status": "done", "counts": counts})
    except Exception as exc:
        from innova_agent.nightly.runner import describe_error

        _log(folder, {"status": "failed", "error": describe_error(exc)})
        raise
    finally:
        files.close()
    _write(
        folder / SIM_FILE,
        {"sim_id": sim_id, **identity, "status": "done", "days": len(days)},
    )
    return SimOutcome(sim_id=sim_id, folder=folder, days_run=ran, days_skipped=len(skip))


# ---- compare -------------------------------------------------------------------------------------
def _load(folder: Path, sub: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for path in sorted((folder / sub).glob("*.json")):
        rec = _read(path)
        if rec is not None and isinstance(rec.get("day"), str):
            out[rec["day"]] = rec
    return out


def _counts(rec: dict[str, Any] | None) -> dict[str, int]:
    if rec is None:
        return {}
    flat = {k: int(rec.get(k, 0)) for k in DAY_COUNTS}
    for group in DAY_GROUPS:
        for name, value in (rec.get(group) or {}).items():
            flat[f"{group}.{name}"] = int(value)
    return flat


def _event_diff(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, int]:
    ea: dict[str, str] = (a or {}).get("events", {})
    eb: dict[str, str] = (b or {}).get("events", {})
    both = ea.keys() & eb.keys()
    return {
        "only_a": len(ea.keys() - eb.keys()),
        "only_b": len(eb.keys() - ea.keys()),
        "changed": sum(ea[k] != eb[k] for k in both),
        "same": sum(ea[k] == eb[k] for k in both),
    }


def compare_sims(a: Path, b: Path) -> dict[str, Any]:
    """Per day and in total: counts of A and B, and events only in A / only in B / changed.
    Aggregates only: the digests are compared, never shown."""
    days_a, days_b = _load(a, DAYS_DIR), _load(b, DAYS_DIR)
    dig_a, dig_b = _load(a, DIGESTS_DIR), _load(b, DIGESTS_DIR)
    if not days_a or not days_b:
        raise SimError("sim compare: a folder has no day files")
    per_day: dict[str, Any] = {}
    total_a: Counter[str] = Counter()
    total_b: Counter[str] = Counter()
    total_ev: Counter[str] = Counter()
    for day in sorted(days_a.keys() | days_b.keys()):
        ca, cb = _counts(days_a.get(day)), _counts(days_b.get(day))
        ev = _event_diff(dig_a.get(day), dig_b.get(day))
        names = sorted(ca.keys() | cb.keys())
        per_day[day] = {
            "in_a": day in days_a,
            "in_b": day in days_b,
            "counts": {n: [ca.get(n, 0), cb.get(n, 0)] for n in names},
            "events": ev,
        }
        total_a.update(ca)
        total_b.update(cb)
        total_ev.update(ev)
    names = sorted(total_a.keys() | total_b.keys())
    return {
        "days": len(per_day),
        "days_only_a": sum(not d["in_b"] for d in per_day.values()),
        "days_only_b": sum(not d["in_a"] for d in per_day.values()),
        "totals": {n: [total_a[n], total_b[n]] for n in names},
        "events": {k: total_ev[k] for k in ("only_a", "only_b", "changed", "same")},
        "per_day": per_day,
    }


def render_compare(report: dict[str, Any]) -> str:
    ev = report["events"]
    lines = [
        f"days {report['days']} (only A {report['days_only_a']}, only B {report['days_only_b']})",
        f"events: same {ev['same']}, changed {ev['changed']}, "
        f"only A {ev['only_a']}, only B {ev['only_b']}",
        "",
        "| count | A | B |",
        "|---|---|---|",
        *(f"| {n} | {a} | {b} |" for n, (a, b) in report["totals"].items()),
        "",
        "| day | events A | events B | only A | only B | changed |",
        "|---|---|---|---|---|---|",
    ]
    for day, d in report["per_day"].items():
        a, b = d["counts"].get("events", [0, 0])
        e = d["events"]
        lines.append(f"| {day} | {a} | {b} | {e['only_a']} | {e['only_b']} | {e['changed']} |")
    return "\n".join(lines) + "\n"


# ---- CLI -----------------------------------------------------------------------------------------
def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "simulate",
        help="replay the daily run day by day on a private copy of a package (no LLM, counts)",
    )
    p.add_argument("--package", required=True, help="data folder with contract/ (read-only)")
    p.add_argument(
        "--root", required=True, help="simulation root (outside package, repo, DATA_DIR)"
    )
    p.add_argument("--from", dest="start", required=True, help="first day YYYY-MM-DD")
    p.add_argument("--to", dest="end", required=True, help="last day YYYY-MM-DD")
    p.add_argument("--source", choices=SOURCES, default="export")
    p.add_argument("--config", help="nightly YAML (its extract section; needed for --source store)")
    p.add_argument("--resume", action="store_true", help="continue an existing simulation")
    p.add_argument("--mail-store", help="mail.duckdb (read-only; needed for --source store)")
    p.add_argument(
        "--readings-store", help="readings.duckdb (read-only; needed for --source store)"
    )
    p.add_argument(
        "--reading-key", help="PROVIDER/MODEL/PROMPT of the readings (needed for --source store)"
    )
    p.add_argument(
        "--workers",
        type=int,
        help="processes that run days in parallel (default SIM_WORKERS, else min(4, CPUs - 1)); "
        "1 = serial. Never changes a result",
    )
    p.set_defaults(func=_run)

    c = sub.add_parser("sim-compare", help="compare two simulations (aggregates only)")
    c.add_argument("a", help="simulation folder <root>/<sim_id>")
    c.add_argument("b", help="simulation folder <root>/<sim_id>")
    c.add_argument("--out", help="also write the comparison as JSON to this file")
    c.set_defaults(func=_compare)


def _run(args: argparse.Namespace) -> int:
    try:
        start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    except ValueError:
        print("simulate failed: --from and --to must be YYYY-MM-DD", file=sys.stderr)
        return 1
    try:
        extract = load_config(Path(args.config).expanduser()).extract if args.config else None
    except NightlyConfigError as exc:
        print(f"simulate failed: {exc}", file=sys.stderr)
        return 1
    key = _reading_key(args.reading_key) if args.reading_key else None
    stores = (args.mail_store, args.readings_store)
    if args.source == "store" and (key is None or not all(stores)):
        print(
            "simulate failed: --source store needs --mail-store, --readings-store and "
            "--reading-key PROVIDER/MODEL/PROMPT (plan S8)",
            file=sys.stderr,
        )
        return 1
    cfg = SimConfig(
        package=Path(args.package).expanduser(),
        root=Path(args.root).expanduser(),
        start=start,
        end=end,
        source=args.source,
        options=PipelineOptions.from_settings(get_settings()),
        extract=extract,
        reading_key=args.reading_key if args.source == "store" else None,
    )
    reader: LazyStoreEventInputs | None = None
    try:
        if args.source == "store" and key is not None:
            mail_path = Path(args.mail_store).expanduser()
            readings_path = Path(args.readings_store).expanduser()
            if not readings_path.is_file():
                raise SimError(f"simulate refused: no readings store at {readings_path}")
            # opened here once to refuse a missing or outdated store with its own message; the
            # run reads through a lazy reader, which a worker process can take and open itself
            MailStore.read_only(mail_path).close()
            ReadingsStore.read_only(readings_path).close()
            reader = LazyStoreEventInputs(mail_path, readings_path, key)
        outcome = run_simulation(
            cfg, events_reader=reader, resume=args.resume, workers=args.workers
        )
    except (SimError, FileNotFoundError, MigrationError, EventsError) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if reader is not None:
            reader.close()
    print(
        f"sim {outcome.sim_id}: {outcome.days_run} days run, {outcome.days_skipped} skipped; "
        f"wrote {outcome.folder}"
    )
    return 0


def _reading_key(text: str) -> ReadingKey | None:
    parts = text.split("/")
    if len(parts) != 3 or not all(p.strip() for p in parts):
        return None
    return ReadingKey(*(p.strip() for p in parts))


def _compare(args: argparse.Namespace) -> int:
    try:
        report = compare_sims(Path(args.a).expanduser(), Path(args.b).expanduser())
    except SimError as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.out:
        Path(args.out).expanduser().write_text(_dumps(report), encoding="utf-8")
    print(render_compare(report), end="")
    return 0
