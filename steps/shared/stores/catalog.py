# Shared (steps 1, 2, 3, 8): the run catalog: which run read which files and what it produced.
# Input -> output: a run's lineage (as_of, commit, config hash, step counts, input checksums)
#   -> catalog.duckdb tables runs, run_steps, run_inputs.
# Called by: innova_agent/originals_cli.py (`stores info`); the nightly runner later (not wired).
"""The catalog store (audit 5, rules 3 and 5), insert-only.

- `runs`: one row per finished run, written once at the end with its final `status` (ok |
  failed): rows are never updated, so a run that is still going has no row yet. `git_commit` is
  the repo commit (`commit` is a reserved word the migration guard refuses), `dirty` = the tree
  had uncommitted changes, `config_hash` = the checksum of the nightly config.
- `run_steps`: one row per step of a run: status, counts (JSON, counts only, never text from
  the data) and seconds. Written as each step ends.
- `run_inputs`: each input file of a run: path, bytes, sha256, class.
- view `runs_ok`: the runs whose status is ok (other stores ignore run ids missing from it).
"""

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path

from steps.shared.stores.core import open_store, table_counts

NAME = "catalog"
MIGRATIONS = Path(__file__).parent / "migrations" / "catalog"
TABLES = ["runs", "run_steps", "run_inputs", "runs_ok"]
RUN_STATUSES = frozenset({"ok", "failed"})


class CatalogStore:
    def __init__(self, path: Path) -> None:
        self._con = open_store(path, NAME, MIGRATIONS)

    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "CatalogStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def insert_run(
        self,
        run_id: str,
        *,
        kind: str,
        status: str,
        as_of: date | None = None,
        data_through: date | None = None,
        git_commit: str | None = None,
        dirty: bool | None = None,
        config_hash: str | None = None,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
    ) -> None:
        """The run's one row, written when it ends."""
        if status not in RUN_STATUSES:
            raise ValueError(f"run status must be one of {sorted(RUN_STATUSES)}: {status!r}")
        self._con.execute(
            "INSERT INTO runs (run_id, kind, as_of, data_through, git_commit, dirty, config_hash,"
            " status, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                run_id,
                kind,
                as_of,
                data_through,
                git_commit,
                dirty,
                config_hash,
                status,
                started_at,
                finished_at,
            ],
        )

    def insert_step(
        self,
        run_id: str,
        step: str,
        *,
        status: str,
        counts: Mapping[str, int] | None = None,
        seconds: float | None = None,
    ) -> None:
        self._con.execute(
            "INSERT INTO run_steps (run_id, step, status, counts_json, seconds)"
            " VALUES (?, ?, ?, ?, ?)",
            [run_id, step, status, json.dumps(dict(counts or {}), sort_keys=True), seconds],
        )

    def insert_inputs(self, run_id: str, inputs: Sequence[Mapping[str, object]]) -> None:
        """Each input file as {path, bytes, sha256, class} (an originals registry entry fits)."""
        if inputs:
            self._con.executemany(
                "INSERT INTO run_inputs (run_id, path, bytes, sha256, class)"
                " VALUES (?, ?, ?, ?, ?)",
                [[run_id, i["path"], i["bytes"], i["sha256"], i.get("class")] for i in inputs],
            )

    def ok_run_ids(self) -> set[str]:
        return {r[0] for r in self._con.execute("SELECT run_id FROM runs_ok").fetchall()}

    def counts(self) -> dict[str, int]:
        return table_counts(self._con, TABLES)
