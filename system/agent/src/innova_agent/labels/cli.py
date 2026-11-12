"""`innova-agent label-score`: registered by `cli.build_parser`.

Prints only the report path and a one-line summary; never a row value. On MACHINE=laptop the
sheets folder must carry a `MANIFEST.json` with `"synthetic": true` (`innova_agent.machine`).
"""

import argparse
import sys
import zipfile
from pathlib import Path

DEFAULT_OUT = "label-score-out"


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("label-score", help="score the hand-labelled email sample (aggregates only)")
    p.add_argument("--dir", type=str, required=True, help="folder with labelling_part*.xlsx")
    p.add_argument("--key", type=str, required=True, help="labelling_key.csv")
    p.add_argument(
        "--out",
        type=str,
        default=DEFAULT_OUT,
        help=f"output folder, outside --dir (default ./{DEFAULT_OUT})",
    )
    p.set_defaults(func=_run)


def is_inside(path: Path, folder: Path) -> bool:
    resolved, base = path.resolve(), folder.resolve()
    return resolved == base or base in resolved.parents


def _run(args: argparse.Namespace) -> int:
    from openpyxl.utils.exceptions import InvalidFileException

    from innova_agent.machine import (
        MANIFEST,
        MachineLockError,
        ensure_allowed,
        read_synthetic_flag,
    )
    from steps.s02_delay_event.labels.read import load_sample
    from steps.s02_delay_event.labels.report import write_report
    from steps.s02_delay_event.labels.score import score, summary_line

    sheets_dir, key_path, out_dir = Path(args.dir), Path(args.key), Path(args.out)
    if not sheets_dir.is_dir():
        print("label-score: --dir is not a folder", file=sys.stderr)
        return 2
    if not key_path.is_file():
        print("label-score: --key file not found", file=sys.stderr)
        return 2
    if is_inside(out_dir, sheets_dir):
        print(
            "label-score refused: --out must be outside --dir (the sheets folder)", file=sys.stderr
        )
        return 2
    try:  # MACHINE=laptop: only a folder marked synthetic (MANIFEST.json) is read
        ensure_allowed(read_synthetic_flag(sheets_dir / MANIFEST), sheets_dir, "labelling folder")
    except MachineLockError as exc:
        print(f"label-score refused: {exc}", file=sys.stderr)
        return 2
    try:
        sample = load_sample(sheets_dir, key_path)
    except (ValueError, OSError, zipfile.BadZipFile, InvalidFileException) as exc:
        print(f"label-score: {exc}", file=sys.stderr)
        return 2
    records = score(sample)
    md_path = write_report(records, out_dir)
    print(md_path)
    print(summary_line(records))
    return 0
