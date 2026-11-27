# App (step 5): the `innova-agent stock-backfill` command.
# Input -> output: a data folder (contract package with stock_projection) + the cleaned ERP
#   movement files -> a NEW data folder whose stock_projection also covers the days before its
#   anchor ("our estimate (backfilled)").
# Called by: innova_agent/cli.py.
"""Extend the reconstructed stock back before its anchor (`steps.s05_stock_and_other_supply.
backfill`). Prints counts and dates only, never a code or a balance."""

import argparse
import sys
from pathlib import Path

from innova_agent.machine import ensure_package_allowed, repo_root
from steps.s05_stock_and_other_supply.backfill import BackfillError, write_package


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "stock-backfill",
        help="copy a data folder with stock_projection extended back before its anchor",
    )
    p.add_argument("--data-dir", required=True, help="source data folder (holds contract/); read")
    p.add_argument(
        "--raw-dir",
        required=True,
        help="folder of movmag/testmag/tabcaum _clean.parquet (read only)",
    )
    p.add_argument("--out", required=True, help="new data folder; must not exist, outside the repo")
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    data_dir, out = Path(args.data_dir).expanduser(), Path(args.out).expanduser()
    ensure_package_allowed(data_dir)
    repo = repo_root()
    if repo is not None and (out.resolve() == repo or repo in out.resolve().parents):
        print("stock-backfill refused: --out must be outside the repo", file=sys.stderr)
        return 1
    try:
        result = write_package(data_dir, Path(args.raw_dir), out)
    except BackfillError as exc:
        print(f"stock-backfill failed: {exc}", file=sys.stderr)
        return 1
    print(f"anchor: {result.anchor}; backfilled from: {result.first_day}")
    print(f"item x warehouse pairs: {result.pairs}")
    print(
        f"forward check (the table recomputed from its opening rows and the movements): "
        f"{result.forward_equal} of {result.forward_rows} rows equal, "
        f"{result.forward_missing} missing, {result.forward_extra} extra"
    )
    print(f"rows: {result.rows_before} reconstructed + {result.rows_backfilled} backfilled")
    print(f"stock-moving legs: {result.legs} ({result.legs_before_anchor} known by the anchor)")
    print(f"wrote {out}")
    return 0
