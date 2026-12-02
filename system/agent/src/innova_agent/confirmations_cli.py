# App (step 3): the `innova-agent confirmations import-reading|check|seed-synthetic|auto-record`
#   commands.
# Input -> output: a reader's reading file, a confirmations store, a contract package -> readings
#   stored, checks stored (the nightly step alone), or the synthetic store; counts on stdout.
# Called by: innova_agent/cli.py.
"""Order confirmations from the command line (#53). No LLM call; stdout holds counts only.

- `confirmations import-reading --store S --email-id ID --sent-date D FILE`: stores one reading
  written by the reader (`try_confirmation_reader.py --out`, a `ConfirmationReading` as JSON)
  for the mail store's email ID. First copy wins.
- `confirmations check --store S --package DIR [--as-of D] [--readings R --reading-key
  provider/model/prompt] [--ship-days N]`: the nightly `confirmations` step alone, e.g. into a
  scratch store.
- `confirmations seed-synthetic --data-dir DIR --out S`: generated readings on a synthetic
  package, checked into S (e2e, demos); refused on a package not marked synthetic.
- `confirmations auto-record [--as-of D]`: records every matched confirmation of the configured
  CONFIRMATIONS_STORE never acted on, as the Confirmations list does when opened (run it after
  the nightly or the listener so Today sees the promises before anyone opens the list). Writes
  only our `confirmed_promise` table and the audit log; prints the count.

Real files are opened under the machine lock: the package by its manifest, a reading file and
a store as real data (no synthetic mark there), so MACHINE=laptop refuses them.
"""

import argparse
import sys
from datetime import date
from pathlib import Path

from innova_agent.machine import CONTRACT_MANIFEST, ensure_allowed, read_synthetic_flag


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "confirmations", help="order confirmations: import readings, check them against the PO"
    )
    csub = p.add_subparsers(dest="confirmations_command", required=True)
    imp = csub.add_parser("import-reading", help="store one reading file for an email")
    imp.add_argument("--store", required=True, type=Path, help="confirmations.duckdb")
    imp.add_argument("--email-id", required=True, help="the mail store's email id")
    imp.add_argument("--sent-date", required=True, type=date.fromisoformat)
    imp.add_argument("file", type=Path)
    imp.set_defaults(func=_import)

    chk = csub.add_parser("check", help="check the stored readings (the nightly step alone)")
    chk.add_argument("--store", required=True, type=Path, help="confirmations.duckdb")
    chk.add_argument("--package", required=True, type=Path, help="DATA_DIR with contract/")
    chk.add_argument("--as-of", type=date.fromisoformat, default=None)
    chk.add_argument("--readings", type=Path, default=None, help="readings.duckdb (counts)")
    chk.add_argument("--reading-key", default=None, help="provider/model/prompt_version")
    chk.add_argument("--ship-days", type=int, default=None)
    chk.add_argument("--run-id", default="cli")
    chk.set_defaults(func=_check)

    seed = csub.add_parser("seed-synthetic", help="synthetic readings, checked (e2e, demos)")
    seed.add_argument("--data-dir", required=True, type=Path)
    seed.add_argument("--out", required=True, type=Path, help="confirmations.duckdb")
    seed.set_defaults(func=_seed)

    auto = csub.add_parser("auto-record", help="record the matched confirmations (our table)")
    auto.add_argument("--as-of", type=date.fromisoformat, default=None)
    auto.set_defaults(func=_auto_record)


def _print(counts: dict[str, int]) -> None:
    print(", ".join(f"{k} {v}" for k, v in sorted(counts.items())))


def _import(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from steps.confirmations.read import ConfirmationReading
    from steps.s03_po_line.confirmations_store import ConfirmationsStore

    ensure_allowed(None, args.file, "reading file")
    ensure_allowed(None, args.store, "confirmations store")
    try:
        reading = ConfirmationReading.model_validate_json(args.file.read_text("utf-8"))
    except (OSError, ValidationError) as exc:
        print(f"import refused: {type(exc).__name__}", file=sys.stderr)
        return 2
    with ConfirmationsStore(args.store) as store:
        stored = store.insert_reading(
            args.email_id, args.sent_date, reading, source="import", synthetic=False
        )
    print(f"readings stored {int(stored)}, already stored {int(not stored)}")
    return 0


def _check(args: argparse.Namespace) -> int:
    from steps.s01_email_in.package import read_manifest
    from steps.s02_delay_event.readings_store import ReadingKey
    from steps.s03_po_line.confirmations_nightly import run_confirmations
    from steps.shared.engine.schema import EngineConfig
    from steps.shared.stores.current import follow_pointer
    from steps.shared.workdays import today_in_rome

    args.package = follow_pointer(args.package)  # the nightly's `current`, also as a pointer file
    synthetic = read_synthetic_flag(args.package / CONTRACT_MANIFEST)
    ensure_allowed(synthetic, args.package, "contract package")
    ensure_allowed(synthetic, args.store, "confirmations store")
    key = None
    if args.reading_key:
        parts = args.reading_key.split("/")
        if len(parts) != 3 or not all(parts):
            print("--reading-key must be provider/model/prompt_version", file=sys.stderr)
            return 2
        key = ReadingKey(*parts)
    if args.readings is not None:
        ensure_allowed(synthetic, args.readings, "readings store")
    as_of = args.as_of
    if as_of is None:
        export = read_manifest(args.package).get("export_date")
        as_of = date.fromisoformat(export) if export else today_in_rome()
    # None = the app's CONFIRMATION_SHIP_DAYS (run_confirmations' default)
    engine = None if args.ship_days is None else EngineConfig(ship_days=args.ship_days)
    counts = run_confirmations(
        args.store,
        args.package,
        as_of,
        run_id=args.run_id,
        synthetic=synthetic is True,
        engine=engine,
        readings=args.readings,
        reading_key=key,
    )
    _print(counts)
    return 0


def _seed(args: argparse.Namespace) -> int:
    from innova_agent.fixtures.confirmations import NotSyntheticError, seed_confirmations

    try:
        counts = seed_confirmations(args.data_dir, args.out)
    except NotSyntheticError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    _print(counts)
    return 0


def _auto_record(args: argparse.Namespace) -> int:
    from fastapi import HTTPException

    from innova_agent.api.confirmations import stored_checks
    from innova_agent.config import get_settings
    from innova_agent.db import session_scope
    from innova_agent.promises import auto_record
    from steps.shared.workdays import today_in_rome

    settings = get_settings()
    if not settings.confirmations_store:
        print("CONFIRMATIONS_STORE is not set", file=sys.stderr)
        return 2
    as_of = args.as_of or today_in_rome()
    try:
        checks = stored_checks(Path(settings.confirmations_store).expanduser(), as_of)
    except HTTPException as exc:  # the store cannot be opened, or the machine lock refuses it
        print(f"refused: {exc.detail}", file=sys.stderr)
        return 2
    with session_scope() as session:
        written = auto_record(session, checks, settings, as_of)
    print(f"recorded {written}")
    return 0
