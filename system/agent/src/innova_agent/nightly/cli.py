# App (steps 1, 2, 8): the `innova-agent nightly` command.
# Input -> output: CLI args -> run_nightly.
# Called by: innova_agent/cli.py.
"""`innova-agent nightly`: registered by `cli.build_parser`. Prints step counts, never values."""

import argparse
import sys
from datetime import date
from pathlib import Path


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "nightly", help="run the nightly jobs: export, extract, score (docs/reference/nightly.md)"
    )
    p.add_argument(
        "--config", required=True, help="nightly YAML (system/config/nightly.example.yaml)"
    )
    p.add_argument("--steps", help="comma-separated subset of export,extract,score (default all)")
    p.add_argument("--as-of", help="run date YYYY-MM-DD (default today in Rome)")
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    from innova_agent.machine import CloudLockError, MachineLockError
    from innova_agent.nightly.runner import NightlyError, run_nightly
    from steps.s02_delay_event.readings_store import ReadingKey
    from steps.s03_po_line.store_inputs import LazyStoreEventInputs
    from steps.shared.nightly.config import NightlyConfigError, load_config, parse_steps
    from steps.shared.stores.lock import RunLockedError
    from steps.shared.workdays import today_in_rome

    reader: LazyStoreEventInputs | None = None
    try:
        cfg = load_config(Path(args.config))
        steps = parse_steps(args.steps)
        # Rome, not the host's zone: the API and the web use Rome, and a UTC host before
        # midnight would skip the day's mail as `after_as_of`
        as_of = date.fromisoformat(args.as_of) if args.as_of else today_in_rome()
        key, mail, readings = cfg.delay_events.reading_key, cfg.stores.mail, cfg.stores.readings
        if cfg.delay_events.source == "store" and key and mail and readings:  # the config checks
            reader = LazyStoreEventInputs(
                mail, readings, ReadingKey(key.provider, key.model, key.prompt_version)
            )
        if reader is None:
            outcome = run_nightly(cfg, steps, as_of)
        else:
            outcome = run_nightly(cfg, steps, as_of, events_reader=reader)
    except (
        NightlyConfigError,
        NightlyError,
        MachineLockError,
        CloudLockError,
        RunLockedError,
        ValueError,
    ) as exc:
        print(f"nightly refused: {exc}", file=sys.stderr)
        return 2
    finally:
        if reader is not None:
            reader.close()
    for step, counts in outcome.steps.items():
        print(f"{step}: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    if not outcome.ok:
        print(
            f"nightly failed at {outcome.failed_step}: {outcome.error}; previous package kept",
            file=sys.stderr,
        )
        return 1
    where = f"current -> packages/{outcome.package.name}" if outcome.package else "no package"
    print(f"nightly ok ({outcome.run_id}): {where}; log {cfg.log_path}")
    return 0
