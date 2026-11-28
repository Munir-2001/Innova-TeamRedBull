"""`innova-agent connections`: the ERP export from the command line (cron / launchd).

    innova-agent connections export            # one run now
    innova-agent connections export --if-due   # only when the Settings schedule has a slot due
    innova-agent connections status            # the connections' states and the last run

Uses the connection an admin saved in Settings (DATABASE_URL, CONNECTIONS_KEY, ERP_EXPORT_ROOT
from the environment). Prints counts, table names and error classes only.
"""

import argparse
import json
import sys
from typing import Any

from innova_agent.config import get_settings
from innova_agent.connections import runs, store
from innova_agent.connections.erp import ErpConfig
from innova_agent.connections.schedule import is_due
from innova_agent.db import session_scope
from innova_agent.models import Job

ACTOR = "cli:connections"


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("connections", help="ERP export of the Settings connection (cron)")
    commands = p.add_subparsers(dest="connections_command", required=True)
    export = commands.add_parser("export", help="run the ERP export now (or --if-due)")
    export.add_argument("--if-due", action="store_true", help="only when a schedule slot is due")
    export.set_defaults(func=run_export)
    status = commands.add_parser("status", help="connection states and the last export run")
    status.set_defaults(func=show_status)


def _print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, default=str, sort_keys=True))


def run_export(args: argparse.Namespace) -> int:
    settings = get_settings()
    with session_scope() as session:
        row = store.get(session, "erp_db")
        if args.if_due:
            schedule = ErpConfig.model_validate(row.config).schedule if row else None
            last = runs.last_started(session)
            if schedule is None or not is_due(
                schedule, store.now(), last.started_at if last else None
            ):
                _print({"due": False})
                return 0
        try:
            job = runs.queue(
                session, settings, trigger="schedule" if args.if_due else "cli", actor=ACTOR
            )
        except runs.RunRefused as exc:
            print(f"export refused: {exc}", file=sys.stderr)
            return 2
        job_id = job.id
    runs.execute(job_id, settings, actor=ACTOR)
    with session_scope() as session:
        done = session.get(Job, job_id)
        result = dict(done.result or {}) if done else {}
    _print({"job": job_id, **result})
    return 0 if result.get("status") == "succeeded" else 1


def show_status(args: argparse.Namespace) -> int:
    with session_scope() as session:
        out: dict[str, Any] = {}
        for kind in store.KINDS:
            row = store.get(session, kind)
            out[kind] = {
                "status": row.status if row else "not_configured",
                "last_error_class": row.last_error_class if row else None,
            }
        last = runs.last_run(session)
        out["last_export"] = (
            {"status": last.status.value, "result": last.result, "finished_at": last.finished_at}
            if last
            else None
        )
    _print(out)
    return 0
