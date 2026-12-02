# App (steps 1, 2, 3, 8): runs export -> extract -> events -> score -> confirmations -> analytics
#   in order and switches `current` only if all pass.
# Input -> output: nightly config -> a new contract package.
# Called by: innova_agent/nightly/cli.py (make nightly).
"""The nightly runner: export → extract → events → score → confirmations → analytics, then an
atomic switch of `current`. The `events` step runs only with `delay_events.source: store`: it
rebuilds the package's `delay_events` from the stored readings (`s03_po_line/package_events.py`).
With `source: export` (the default) the package is exactly the export's. The `confirmations`
step runs only with a `confirmations:` section: it checks the stored order-confirmation readings
against the night's package (or `current`) into `<stores.root>/confirmations.duckdb`
(`s03_po_line/confirmations_nightly.py`) and never changes the package.

Layout under `output_root`:

    packages/<run_id>/contract/…   one contract package per successful night
    packages/<run_id>/innova_analytics.duckdb, emails/, model/, MANIFEST.json
                                   the app's analytics store, derived from contract/ (analytics.py)
    current -> packages/<run_id>   DATA_DIR of the app (a relative symlink; on Windows the
                                   pointer file current.txt, read the same way)
    extraction/extract.duckdb      the insert-only extraction store
    <stores.root>/*.duckdb         mail, readings (extract.readings v2) and the run catalog,
                                   only when stores.root is set
    logs/nightly.jsonl             one JSON line per step: status, seconds, counts

The night's package is built in a new folder: by the export, or as a copy of `current` when only
`score` runs. The first failure stops the run, deletes the new folder and leaves `current` on
yesterday's package. Otherwise the package is checked and `current` is replaced by `os.replace`
of a fresh symlink (atomic on POSIX), or on Windows of a fresh pointer file `current.txt`
(steps/shared/stores/current.py). Old packages beyond `keep_packages` are removed.
"""

import hashlib
import json
import logging
import shutil
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from innova_agent.agents import factory
from innova_agent.config import get_settings
from innova_agent.machine import (
    CONTRACT_MANIFEST,
    CloudLockError,
    MachineLockError,
    ensure_allowed,
    ensure_package_allowed,
    read_synthetic_flag,
)
from innova_agent.readmodel.store import DataStore
from steps.s01_email_in.export import ExportError, run_export
from steps.s01_email_in.mailbox import MailboxError
from steps.s01_email_in.package import copy_package, replace_table
from steps.s01_email_in.sqlguard import UnsafeSqlError
from steps.s02_delay_event.extract import ExtractError, build_extractor, reading_key, run_extract
from steps.s02_delay_event.readings_store import ReadingKey
from steps.s03_po_line.confirmations_nightly import run_confirmations
from steps.s03_po_line.package_events import EventInputs, EventsError, write_delay_events
from steps.s08_supplier_score.score import ScoreError, run_score
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import ContractError, check_package
from steps.shared.engine.schema import EngineConfig
from steps.shared.llm.haiku import HaikuProvider
from steps.shared.llm.provider import JsonExtractor
from steps.shared.nightly.analytics import build_store
from steps.shared.nightly.config import (
    ConfirmationsConfig,
    NightlyConfig,
    NightlyConfigError,
    ScoreConfig,
)
from steps.shared.stores import originals
from steps.shared.stores.catalog import CatalogStore
from steps.shared.stores.current import CurrentError, read_current, switch_current
from steps.shared.stores.lock import LOCK_FILE, RunLockedError, exclusive

log = logging.getLogger("innova_agent.nightly")


class OriginalsError(RuntimeError):
    """An original is missing or changed, or the registry cannot be read. The message holds
    counts and kinds only, never a path or checksum."""


# Errors whose message holds only names and counts (safe to log); any other error is logged by
# its class name only, since database and parser messages can quote data values.
SAFE_ERRORS = (
    NightlyConfigError,
    ExportError,
    UnsafeSqlError,
    ContractError,
    ScoreError,
    MailboxError,
    MachineLockError,
    CloudLockError,
    EventsError,
    ExtractError,
    RunLockedError,
    OriginalsError,
)


class NightlyError(RuntimeError):
    """The run cannot proceed (layout problem); the message names paths only."""


@dataclass
class RunOutcome:
    run_id: str
    ok: bool
    package: Path | None = None
    failed_step: str | None = None
    error: str | None = None
    steps: dict[str, dict[str, Any]] = field(default_factory=dict)
    catalog_error: str | None = None


class StepLog:
    """Appends one JSON object per line to the nightly log (counts and timings only)."""

    def __init__(self, path: Path, run_id: str, as_of: date) -> None:
        self.path, self.run_id, self.as_of = path, run_id, as_of
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, step: str, status: str, **fields: Any) -> None:
        record = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "run_id": self.run_id,
            "as_of": self.as_of.isoformat(),
            "step": step,
            "status": status,
            **fields,
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, (*SAFE_ERRORS, NightlyError)):
        return f"{type(exc).__name__}: {exc}"
    return f"{type(exc).__name__} (details withheld)"


def verify_originals(registry: Path) -> list[dict[str, Any]]:
    """The registry's entries when every original is present and unchanged; else OriginalsError.
    A configured registry that does not exist fails too: a typo must not switch the check off."""
    if not registry.is_file():
        raise OriginalsError("originals_registry is set but the file does not exist")
    try:
        problems = originals.verify(registry)
        entries = originals.load(registry)
    except (originals.RegistryError, OSError, KeyError, TypeError):
        raise OriginalsError("originals registry cannot be read") from None
    if problems:
        kinds = Counter(f"{p.kind}_{p.detail}" if p.detail else p.kind for p in problems)
        found = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))
        raise OriginalsError(f"{len(problems)} of {len(entries)} originals changed: {found}")
    return entries


class RunCatalog:
    """Records the night in `catalog.duckdb` (`stores.root`): a row per step as it ends, the
    verified originals, the run row at the end. A write that fails is logged by class name and
    never raised: the night's own outcome and error stand. After one failure it stops writing,
    so the catalog lacks the run's row (`runs_ok` ignores it) rather than holding half of it."""

    def __init__(self, path: Path | None, run_id: str, journal: "StepLog") -> None:
        self.path, self.run_id, self.journal = path, run_id, journal
        self.error: str | None = None

    def _write(self, action: Callable[[CatalogStore], None]) -> None:
        if self.path is None or self.error is not None:
            return
        try:
            with CatalogStore(self.path) as catalog:
                action(catalog)
        except Exception as exc:
            self.error = describe_error(exc)
            self.journal.write("catalog", "failed", error=self.error)

    def step(self, name: str, status: str, counts: dict[str, Any], seconds: float) -> None:
        self._write(
            lambda c: c.insert_step(
                self.run_id, name, status=status, counts=counts, seconds=seconds
            )
        )

    def inputs(self, entries: list[dict[str, Any]]) -> None:
        self._write(lambda c: c.insert_inputs(self.run_id, entries))

    def run(
        self, cfg: NightlyConfig, outcome: "RunOutcome", as_of: date, started: datetime
    ) -> None:
        through = (outcome.steps.get("package") or {}).get("data_through")
        self._write(
            lambda c: c.insert_run(
                self.run_id,
                kind="nightly",
                status="ok" if outcome.ok else "failed",
                as_of=as_of,
                data_through=date.fromisoformat(through) if isinstance(through, str) else None,
                git_commit=_git_commit(),
                config_hash=config_hash(cfg),
                started_at=started.replace(tzinfo=None),
                finished_at=datetime.now(UTC).replace(tzinfo=None),
            )
        )


def config_hash(cfg: NightlyConfig) -> str:
    """sha256 of the validated config (paths resolved), not of the file's text."""
    return hashlib.sha256(cfg.model_dump_json().encode("utf-8")).hexdigest()


def _git_commit() -> str:
    from innova_agent.nightly.link_replay import _commit  # one git helper for both jobs

    return _commit()


def _require_sections(cfg: NightlyConfig, steps: tuple[str, ...]) -> None:
    missing = [s for s in steps if getattr(cfg, s) is None]
    if missing:
        raise NightlyConfigError(f"steps {missing} have no section in the config")


def current_package(cfg: NightlyConfig) -> Path | None:
    """The package `current` points at (symlink or pointer file), or None before the first."""
    try:
        return read_current(cfg.current)
    except CurrentError as exc:
        raise NightlyError(f"{exc}; refusing to replace it") from None


def swap_current(cfg: NightlyConfig, package: Path) -> None:
    """Point `current` at `package` atomically: a new symlink, or on Windows a new pointer file
    (`current.txt`), renamed over the old one (CURRENT_LINK, steps/shared/stores/current.py)."""
    current_package(cfg)  # refuses a real folder named `current`
    switch_current(cfg.current, package, get_settings().current_link)


def prune_packages(cfg: NightlyConfig) -> int:
    """Delete the oldest packages beyond `keep_packages`; never the current one. A package a
    reader still holds open cannot be deleted on Windows: it is left for the next prune and
    logged, and the night stays successful (its package is already current)."""
    keep = current_package(cfg)
    folders = sorted(p for p in cfg.packages_dir.iterdir() if p.is_dir())
    old = [p for p in folders[: max(0, len(folders) - cfg.keep_packages)] if p.resolve() != keep]
    removed = 0
    for folder in old:
        try:
            shutil.rmtree(folder)
        except PermissionError:
            log.warning("prune: %s is still open by a reader; kept until the next run", folder)
            continue
        removed += 1
    return removed


def _carry_risk_scores(previous: Path | None, package: Path) -> int:
    """Keep the weekly scores when the export has no risk_scores view (they are made here)."""
    if previous is None or (package / cs.CONTRACT_DIR / cs.RISK_SCORES.file).exists():
        return 0
    source = previous / cs.CONTRACT_DIR / cs.RISK_SCORES.file
    if not source.is_file():
        return 0
    table = pq.read_table(source)
    replace_table(package, cs.RISK_SCORES.name, table)
    return int(table.num_rows)


def _synthetic(cfg: NightlyConfig, previous: Path | None) -> bool:
    """The night's data is marked synthetic: the export's flag, else the current package's."""
    if cfg.export is not None:
        return cfg.export.synthetic
    return previous is not None and read_synthetic_flag(previous / CONTRACT_MANIFEST) is True


def require_machine(cfg: NightlyConfig, steps: tuple[str, ...], previous: Path | None) -> None:
    """The machine lock, before any step: refuse when the night would open real data this
    machine may not (MACHINE=laptop: any; MACHINE=local: outside REAL_DATA_ROOT). The export's
    own `synthetic` flag decides for an export; otherwise the package it builds on (`current`)
    must be allowed. The mailbox of an `extract` night is an opening point of its own: it is
    checked too, with or without a `current`. Raises MachineLockError (names the path only)."""
    if "export" in steps and cfg.export is not None:
        ensure_allowed(cfg.export.synthetic, cfg.output_root, "nightly export (export.synthetic)")
    elif previous is not None:
        ensure_package_allowed(previous)
    if "extract" in steps and cfg.extract is not None:
        mailbox = cfg.extract.mailbox.path or cfg.output_root
        ensure_allowed(_synthetic(cfg, previous), mailbox, "mailbox")


def require_real_provider(
    cfg: NightlyConfig,
    steps: tuple[str, ...],
    previous: Path | None,
    extractor: JsonExtractor | None,
) -> None:
    """Refuse the whole night before any step when `extract` would read real mail with the fake
    provider: its empty readings are stored as `ok`, so those emails would never be read again.
    Exempt: an injected extractor (tests, evals) and data marked synthetic. The machine is no
    exemption: an unset MACHINE is `laptop`, and the mail itself carries no synthetic marker."""
    if "extract" not in steps or cfg.extract is None or cfg.extract.provider != "fake":
        return
    if extractor is not None or _synthetic(cfg, previous):
        return
    raise NightlyConfigError(
        "extract.provider is fake on data not marked synthetic: the fake reading would mark "
        "real emails as read. Set extract.provider (e.g. ollama) or drop extract from --steps"
    )


def require_cloud(
    cfg: NightlyConfig, steps: tuple[str, ...], extractor: JsonExtractor | None
) -> HaikuProvider | None:
    """The cloud guard, before any step: the provider of an `extract` night with
    `extract.provider: haiku` (agent `intake`), or None when the night uses no cloud or an
    extractor is injected (tests, evals). Building it makes no network call. A refusal of the
    guard raises `CloudLockError`; a missing SDK raises `NightlyConfigError`: both before the
    export, so a night that cannot read does not build a package first."""
    if "extract" not in steps or cfg.extract is None or cfg.extract.provider != "haiku":
        return None
    if extractor is not None:
        return None
    try:
        return factory.cloud_provider("intake", get_settings(), model=cfg.extract.model)
    except RuntimeError as exc:
        if isinstance(exc.__cause__, ImportError):
            raise NightlyConfigError(
                "extract.provider haiku needs the optional 'cloud' extra: uv sync --extra cloud"
            ) from None
        raise


def thread_context_provider(
    cfg: NightlyConfig, steps: tuple[str, ...], injected: JsonExtractor | None
) -> tuple[JsonExtractor | None, str | None]:
    """The provider of the thread-context pass (`extract.thread_context`, issue #57) and, when
    there is none, the reason code. Haiku only, always through the cloud guard (agent
    `intake`); `injected` is for tests and evals. A refusal does not fail the night: the first
    readings are made as before and the emails that needed the second one are counted."""
    extract = cfg.extract
    if "extract" not in steps or extract is None or not extract.thread_context.enabled:
        return None, None
    if injected is not None:
        return injected, None
    try:
        model = extract.thread_context.model
        return factory.cloud_provider("intake", get_settings(), model=model), None
    except CloudLockError as exc:
        log.warning(
            "thread context: cloud refused, second pass skipped", extra={"reason": str(exc)}
        )
        return None, "guard"
    except RuntimeError as exc:
        if isinstance(exc.__cause__, ImportError):
            log.warning("thread context: the 'cloud' extra is missing, second pass skipped")
            return None, "sdk_missing"
        raise


def _cloud_counts(provider: HaikuProvider, prefix: str = "cloud") -> dict[str, int]:
    """Cloud use of the night for the extract step's counts; calls count failed ones too."""
    usage = provider.usage
    return {
        f"{prefix}_calls": usage.calls,
        f"{prefix}_input_tokens": usage.input_tokens,
        f"{prefix}_output_tokens": usage.output_tokens,
    }


def _cloud_record(provider: HaikuProvider) -> dict[str, Any]:
    """The journal line's `cloud` field: who called, which model, under which consent (the
    reference text, as in the audit rows; not a secret) and the use so far, so a failed step
    shows it too."""
    usage = provider.usage
    return {
        "cloud": {
            "agent": provider.clearance.agent,
            "model": provider.model,
            "consent": provider.clearance.consent,
            "calls": usage.calls,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
        }
    }


def run_nightly(
    cfg: NightlyConfig,
    steps: tuple[str, ...],
    as_of: date,
    *,
    extractor: JsonExtractor | None = None,
    events_reader: EventInputs | None = None,
    context_extractor: JsonExtractor | None = None,
) -> RunOutcome:
    """Run `steps` in order; stop at the first failure and keep the previous package.

    One run at a time: the run holds `<output_root>/.lock` (`steps/shared/stores/lock.py`) from
    before its first write to its end; a second run is refused (`RunLockedError`) and writes
    nothing. `events_reader` feeds the `events` step (`delay_events.source: store`; the CLI
    builds it over the stores, `store_inputs.LazyStoreEventInputs`); without one that step fails
    the night.

    With `originals_registry` the originals are verified first, after the lock and before any
    read; a missing or changed file fails the night (`current` kept). With `stores.root` the
    night is recorded in `catalog.duckdb` (`RunCatalog`).

    With `extract.provider: haiku` the cloud provider is built before any step
    (`require_cloud`); the extract step's counts and journal line then carry the cloud use.
    With `extract.thread_context.enabled` the second pass's provider is built there too
    (`thread_context_provider`, `context_extractor` in tests); a refusal skips that pass only."""
    _require_sections(cfg, steps)
    with exclusive(cfg.output_root / LOCK_FILE):
        return _run_locked(cfg, steps, as_of, extractor, events_reader, context_extractor)


def _run_locked(
    cfg: NightlyConfig,
    steps: tuple[str, ...],
    as_of: date,
    extractor: JsonExtractor | None,
    events_reader: EventInputs | None,
    context_extractor: JsonExtractor | None = None,
) -> RunOutcome:
    run_id = f"{as_of.isoformat()}_{datetime.now(UTC):%H%M%S}_{uuid.uuid4().hex[:6]}"
    outcome = RunOutcome(run_id=run_id, ok=False)
    journal = StepLog(cfg.log_path, run_id, as_of)
    catalog = RunCatalog(cfg.stores.catalog, run_id, journal)
    started_at = datetime.now(UTC)
    started = time.monotonic()

    def step(
        name: str,
        action: Callable[[], dict[str, Any]],
        record: Callable[[], dict[str, Any]] = dict,
    ) -> None:
        """`record` gives extra fields of the step's journal line, read when the step ends."""
        t0 = time.monotonic()
        try:
            counts = action()
        except Exception as exc:
            seconds = round(time.monotonic() - t0, 3)
            journal.write(name, "failed", seconds=seconds, error=describe_error(exc), **record())
            catalog.step(name, "failed", {}, seconds)
            outcome.failed_step, outcome.error = name, describe_error(exc)
            raise
        seconds = round(time.monotonic() - t0, 3)
        outcome.steps[name] = counts
        journal.write(name, "ok", seconds=seconds, counts=counts, **record())
        catalog.step(name, "ok", counts, seconds)
        log.info("nightly step done", extra={"step": name, "counts": counts})

    def failed() -> RunOutcome:
        journal.write(
            "run",
            "failed",
            seconds=round(time.monotonic() - started, 3),
            failed_step=outcome.failed_step,
        )
        catalog.run(cfg, outcome, as_of, started_at)
        outcome.catalog_error = catalog.error
        return outcome

    # the originals first, before anything is read: a changed original fails the night
    registry = cfg.originals_registry
    if registry is not None:
        entries: list[dict[str, Any]] = []

        def check() -> dict[str, Any]:
            entries.extend(verify_originals(registry))
            return {"originals": len(entries)}

        try:
            step("originals", check)
        except Exception:
            return failed()
        catalog.inputs(entries)
    try:
        previous = current_package(cfg)
        require_machine(cfg, steps, previous)
        require_real_provider(cfg, steps, previous, extractor)
        cloud = require_cloud(cfg, steps, extractor)
        ctx_provider, ctx_refused = thread_context_provider(cfg, steps, context_extractor)
    except Exception:
        catalog.run(cfg, outcome, as_of, started_at)  # a refusal is recorded as failed
        raise
    builds = "export" in steps or "score" in steps
    package = cfg.packages_dir / run_id if builds else None

    try:
        if package is not None:
            step("package", lambda: _prepare(cfg, steps, package, previous, as_of))
        if "extract" in steps and cfg.extract is not None:
            extract_cfg = cfg.extract
            linked = package if package is not None else previous
            provider = extractor or cloud or build_extractor(extract_cfg)

            def read() -> dict[str, Any]:
                counts = run_extract(
                    extract_cfg,
                    store_path=cfg.store_path,
                    package_dir=linked,
                    as_of=as_of,
                    provider=provider,
                    stores_root=cfg.stores.root,
                    run_id=run_id,
                    context_provider=ctx_provider,
                    context_refused=ctx_refused,
                ).counts
                if isinstance(ctx_provider, HaikuProvider):
                    counts |= _cloud_counts(ctx_provider, "ctx_cloud")
                return counts | _cloud_counts(cloud) if cloud is not None else counts

            if cloud is None:
                step("extract", read)
            else:
                step("extract", read, lambda: _cloud_record(cloud))
        if cfg.delay_events.source == "store" and package is not None:
            events_package = package
            step(
                "events",
                lambda: _events(cfg, events_package, events_reader, as_of),
            )
        if "score" in steps and cfg.score is not None and package is not None:
            score_cfg, target = cfg.score, package
            step("score", lambda: _score(score_cfg, target, as_of))
        checked = package if package is not None else previous
        if cfg.confirmations is not None and checked is not None:
            conf_cfg, conf_package = cfg.confirmations, checked
            step(
                "confirmations", lambda: _confirmations(cfg, conf_cfg, conf_package, as_of, run_id)
            )
        if package is not None:
            step("analytics", lambda: build_store(package))
            step("swap", lambda: _swap(cfg, package))
    except Exception:
        if package is not None:
            shutil.rmtree(package, ignore_errors=True)
        return failed()
    outcome.ok, outcome.package = True, package
    journal.write(
        "run",
        "ok",
        seconds=round(time.monotonic() - started, 3),
        package=package.name if package else None,
    )
    catalog.run(cfg, outcome, as_of, started_at)
    outcome.catalog_error = catalog.error
    return outcome


def _prepare(
    cfg: NightlyConfig, steps: tuple[str, ...], package: Path, previous: Path | None, as_of: date
) -> dict[str, Any]:
    if "export" in steps and cfg.export is not None:
        from_store = cfg.delay_events.source == "store"
        result = run_export(cfg.export, package, as_of, events_from_store=from_store)
        carried = _carry_risk_scores(previous, package)
        dates = {
            "export_date": result.export_date.isoformat() if result.export_date else None,
            "data_through": result.data_through.isoformat() if result.data_through else None,
        }
        return {
            **result.counts,
            "orphan_warnings": len(result.warnings),
            "stale_feeds": len(result.stale),
            "risk_carried": carried,
            **dates,
        }
    if previous is None:
        raise NightlyError("no current package to score: run the export step first")
    copy_package(previous, package)
    return {"copied_from_current": 1}


def _events(
    cfg: NightlyConfig, package: Path, reader: EventInputs | None, as_of: date
) -> dict[str, int]:
    """The events step, plus `extract_key_differs`: 1 when the night's own readings go under
    another key than `delay_events.reading_key`. Shown, not refused: an imported key or a
    shadow run of another model is a legitimate setup."""
    counts = write_delay_events(package, reader, cfg.extract, as_of)
    linked = cfg.delay_events.reading_key
    if cfg.extract is not None and linked is not None:
        own = reading_key(cfg.extract)
        counts["extract_key_differs"] = int(
            own.params() != [linked.provider, linked.model, linked.prompt_version]
        )
    return counts


def _confirmations(
    cfg: NightlyConfig, conf: ConfirmationsConfig, package: Path, as_of: date, run_id: str
) -> dict[str, Any]:
    """The stored confirmation readings checked against the night's package (or `current`
    when the night builds none), into `<stores.root>/confirmations.duckdb`. No LLM call."""
    store = cfg.stores.confirmations
    if store is None:  # the config refuses `confirmations` without stores.root
        raise NightlyError("confirmations needs stores.root")
    # None = the app's CONFIRMATION_SHIP_DAYS (run_confirmations' default)
    engine = None if conf.ship_days is None else EngineConfig(ship_days=conf.ship_days)
    key = conf.reading_key
    return run_confirmations(
        store,
        package,
        as_of,
        run_id=run_id,
        synthetic=read_synthetic_flag(package / CONTRACT_MANIFEST) is True,
        engine=engine,
        readings=cfg.stores.readings,
        reading_key=ReadingKey(key.provider, key.model, key.prompt_version) if key else None,
    )


def _score(score_cfg: ScoreConfig, package: Path, as_of: date) -> dict[str, Any]:
    result = run_score(score_cfg, package, as_of)
    return {**result.counts, "skipped": int(result.skipped), "as_of": result.as_of.isoformat()}


def _swap(cfg: NightlyConfig, package: Path) -> dict[str, Any]:
    checked = check_package(package)
    DataStore(package).close()  # the app opens the folder: the store must open too
    swap_current(cfg, package)
    return {"tables": len(checked.tables), "pruned": prune_packages(cfg)}
