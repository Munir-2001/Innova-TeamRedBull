"""Command-line entry point: `innova-agent <command>`."""

import argparse
import getpass
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from innova_agent.config import get_settings
from innova_agent.logging_setup import configure_logging

log = logging.getLogger("innova_agent.cli")


def _seed_synthetic(args: argparse.Namespace) -> int:
    from innova_agent.fixtures.scenario import GeneratorConfig
    from innova_agent.fixtures.writer import write_dataset

    cfg = GeneratorConfig(
        seed=args.seed, n_suppliers=args.suppliers, n_lines=args.lines, n_emails=args.emails
    )
    out_dir = Path(args.out or get_settings().data_dir)
    counts = write_dataset(cfg, out_dir)
    log.info("synthetic dataset written", extra={"out_dir": str(out_dir), "counts": counts})
    return 0


def _create_user(args: argparse.Namespace) -> int:
    from innova_agent import users
    from innova_agent.db import session_scope
    from innova_agent.models import Role

    password = os.environ.get("INNOVA_NEW_USER_PASSWORD") or getpass.getpass("Password: ")
    try:
        with session_scope() as session:
            user = users.create_user(
                session,
                email=args.email,
                display_name=args.name,
                role=Role(args.role),
                password=password,
                actor="cli",
            )
            log.info("user created", extra={"user_id": user.id, "role": args.role})
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def _import(args: argparse.Namespace) -> int:
    from innova_agent.importer.run import ImportCheckError, run_import

    data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
    try:
        result = run_import(data_dir, actor="cli")
    except ImportCheckError as exc:
        print(f"import refused: {exc}", file=sys.stderr)
        return 1
    for table, count in result.counts.items():
        print(f"{table:14s} {count:>8,}")
    return 0


def _worker(_args: argparse.Namespace) -> int:
    from innova_agent.worker import run_forever

    run_forever()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="innova-agent")
    sub = parser.add_subparsers(dest="command", required=True)

    seed = sub.add_parser("seed-synthetic", help="generate the synthetic analytics store")
    seed.add_argument("--out", help="output folder (default: DATA_DIR)")
    seed.add_argument("--seed", type=int, default=42)
    seed.add_argument("--suppliers", type=int, default=20)
    seed.add_argument("--lines", type=int, default=500)
    seed.add_argument("--emails", type=int, default=2000)
    seed.set_defaults(func=_seed_synthetic)

    user = sub.add_parser(
        "create-user", help="create an app user (password from prompt or INNOVA_NEW_USER_PASSWORD)"
    )
    user.add_argument("--email", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--role", choices=["planner", "controller", "admin"], required=True)
    user.set_defaults(func=_create_user)

    imp = sub.add_parser(
        "import", help="load reference data from DATA_DIR (read-only) into Postgres"
    )
    imp.add_argument("--data-dir", help="data folder (default: DATA_DIR)")
    imp.set_defaults(func=_import)

    worker = sub.add_parser("worker", help="run the job worker")
    worker.set_defaults(func=_worker)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    configure_logging(get_settings().log_level)
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
