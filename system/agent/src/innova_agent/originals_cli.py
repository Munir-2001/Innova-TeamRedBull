# App (steps 1, 2): the `innova-agent originals register|verify` and `stores info` commands.
# Input -> output: file paths + a REGISTRY.json -> the registry updated, or the problems found;
#   a store file -> its schema version and row counts (opened read-only).
# Called by: innova_agent/cli.py.
"""Originals registry and store checks from the command line (#50, audit 5 rules 1 and 6).

`originals register --registry R [--class C] [--replace] PATH…` hashes the files and adds them;
`originals verify --registry R` re-hashes every registered file and exits 1 on any problem,
printing path and kind only. `stores info --store catalog|mail|readings|confirmations PATH`
prints the version and row counts of a store, never its rows.
"""

import argparse
import sys
from pathlib import Path

from steps.s01_email_in import mail_store
from steps.s02_delay_event import readings_store
from steps.s03_po_line import confirmations_store
from steps.shared.stores import catalog, originals
from steps.shared.stores.core import open_read_only, store_version, table_counts

STORES = {
    catalog.NAME: catalog.TABLES,
    mail_store.NAME: mail_store.TABLES,
    readings_store.NAME: readings_store.TABLES,
    confirmations_store.NAME: confirmations_store.TABLES,
}


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("originals", help="register or verify the checksums of the original files")
    osub = p.add_subparsers(dest="originals_command", required=True)
    reg = osub.add_parser("register", help="hash files and add them to the registry")
    reg.add_argument("--registry", required=True, help="REGISTRY.json (created if absent)")
    reg.add_argument("--class", dest="file_class", default=originals.DEFAULT_CLASS)
    reg.add_argument(
        "--replace", action="store_true", help="accept a new checksum for a registered path"
    )
    reg.add_argument("paths", nargs="+")
    reg.set_defaults(func=_register)
    ver = osub.add_parser("verify", help="re-hash every registered file; exit 1 on a problem")
    ver.add_argument("--registry", required=True)
    ver.set_defaults(func=_verify)

    s = sub.add_parser("stores", help="inspect one of our DuckDB stores (read-only)")
    ssub = s.add_subparsers(dest="stores_command", required=True)
    info = ssub.add_parser("info", help="schema version and row counts of a store")
    info.add_argument("--store", required=True, choices=sorted(STORES))
    info.add_argument("path")
    info.set_defaults(func=_info)


def _register(args: argparse.Namespace) -> int:
    try:
        added = originals.register(
            Path(args.registry),
            [Path(p) for p in args.paths],
            args.file_class,
            replace=args.replace,
        )
    except (originals.RegistryError, OSError) as exc:
        print(f"originals register failed: {exc}", file=sys.stderr)
        return 1
    print(f"registered {len(added)} file(s) in {args.registry}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    registry = Path(args.registry)
    if not registry.is_file():
        print(f"originals verify failed: no registry at {registry}", file=sys.stderr)
        return 1
    try:
        n = len(originals.load(registry))
        problems = originals.verify(registry)
    except (originals.RegistryError, OSError) as exc:
        print(f"originals verify failed: {exc}", file=sys.stderr)
        return 1
    for p in problems:
        print(f"{p.kind}{' (' + p.detail + ')' if p.detail else ''}: {p.path}", file=sys.stderr)
    print(f"{n - len(problems)} of {n} original(s) ok")
    return 1 if problems else 0


def _info(args: argparse.Namespace) -> int:
    try:
        con = open_read_only(Path(args.path))
    except FileNotFoundError as exc:
        print(f"stores info failed: {exc}", file=sys.stderr)
        return 1
    try:
        print(f"{args.store}: schema version {store_version(con, args.store)}")
        for table, n in table_counts(con, STORES[args.store]).items():
            print(f"  {table}: {n:,}")
    finally:
        con.close()
    return 0
