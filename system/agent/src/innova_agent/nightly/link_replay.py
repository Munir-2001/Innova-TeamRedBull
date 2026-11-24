# App (step 3): the `innova-agent link-replay` command: silver's saved v3 readings through the
#   app's linking, compared with the package's `delay_events`, no LLM.
# Input -> output: readings DuckDB + emails parquet + package + nightly YAML -> report.md and
#   summary.json (aggregates only).
# Called by: innova_agent/cli.py (make link-replay).
"""Link replay (plan-app-email-pipeline.md S7): validation of the app's linking on live data.

Feeds silver's stored v3 readings (`llm_v3_runs` + `llm_v3_lines`, rows with `error IS NULL` of
one run) and every email of the mailbox parse (also unread ones: they feed the thread memory)
through `build_delay_events`, then compares the events with the package's `delay_events`
(silver's reference):

- line events match on `(email_id, line_no)`, order-level events on `(email_id, a, s, n, r)`;
- per reference `match_level`: matched, same PO line, same line with another PO line, missing;
  ours-only per our `match_level`; confidence x scope on both sides; agreement on `new_date`,
  `qty_used`, the slip and `item` for the matched rows; the builder's counts; planner groups;
- the same comparison restricted to the emails the reference has (silver built its table from
  part of the readings only), and our app-only events per the readings' `selection_reason`;
- a truth proxy from ERP receipts (`d_received` of the PO line): received, received late vs
  `d_original`, and the working-day gap to `new_date`. This is hindsight, used only in this
  report; the linking never reads it.

The report and the summary hold counts and category values only: never an email id, an order or
item code, an account, a date list, a name or any text. The package lock applies (refused on
`MACHINE=laptop` unless the package is synthetic); every input is opened read-only.
"""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import duckdb
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from steps.s01_email_in.sender import sender_domain, sender_key
from steps.s02_delay_event.llm_v3 import V3Line, V3Reading
from steps.s03_po_line.delay_events import EmailInput, Mode, Row, build_delay_events
from steps.s03_po_line.groups import PLANNER_GROUPS, planner_group
from steps.s03_po_line.link import PackageIndex
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import LinkingConfig, NightlyConfigError, SenderConfig, load_config
from steps.shared.workdays import working_days_between

REPORT_FILE, SUMMARY_FILE = "report.md", "summary.json"
MODES: tuple[Mode, ...] = ("strict", "silver")
_MSG_ID = re.compile(r"<([^<>\s]+)>")
_LINE_FIELDS = tuple(V3Line.model_fields)
_DATE_FIELDS = ("old_date", "new_date", "date_now", "date_later")
_REF_COLUMNS = (
    "email_id",
    "line_no",
    "event_scope",
    "match_level",
    "match_confidence",
    "a",
    "s",
    "n",
    "r",
    "new_date",
    "qty_used",
    "slip_days_vs_original",
    "item",
)
_AGREEMENT = ("new_date", "qty_used", "slip_days_vs_original", "item")
# |d_received - new_date| in working days: upper bound of each bucket (the last is open)
GAP_BUCKETS: tuple[tuple[str, int | None], ...] = (
    ("<=3", 3),
    ("4-10", 10),
    ("11-30", 30),
    (">30", None),
)
CLOSER = ("ours", "reference", "tie", "no_receipt")
NO_READING, NO_REASON = "(no reading)", "(none)"
NOT_FULL_ARRIVAL = (
    "Groups compare the line's `new_date` with `d_original`; this is not the full announced "
    "arrival (ship days, the last part of a split), so a ship date on the promise day counts "
    "as confirmed here."
)


class ReplayError(RuntimeError):
    """An input is missing or has the wrong shape. Messages name files and columns, never
    values from the data."""


# ---- config --------------------------------------------------------------------------------------
class _ReplayExtract(BaseModel):
    """The part of `extract` the replay needs, for a minimal YAML (no `output_root`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    own_domains: tuple[str, ...] = ()
    linking: LinkingConfig = Field(default_factory=LinkingConfig)
    sender: SenderConfig = Field(default_factory=SenderConfig)


@dataclass(frozen=True)
class ReplayConfig:
    own_domains: frozenset[str]
    linking: LinkingConfig
    sender: SenderConfig


def load_replay_config(path: Path) -> ReplayConfig:
    """`extract.own_domains`, `extract.linking`, `extract.sender` from a nightly YAML. A full
    config (with `output_root`) is validated whole; a minimal one may hold only those keys."""
    try:
        raw = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ReplayError(f"cannot read config: {type(exc).__name__}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("extract"), dict):
        raise ReplayError("config needs an `extract` mapping")
    if "output_root" in raw:
        try:
            full = load_config(Path(path)).extract
        except NightlyConfigError as exc:
            raise ReplayError(str(exc)) from None
        assert full is not None  # noqa: S101 - checked above
        part = _ReplayExtract(
            own_domains=full.own_domains, linking=full.linking, sender=full.sender
        )
    else:
        try:
            part = _ReplayExtract.model_validate(raw["extract"])
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
            )
            raise ReplayError(f"invalid config extract: {problems}") from None
    return ReplayConfig(frozenset(part.own_domains), part.linking, part.sender)


# ---- readings ------------------------------------------------------------------------------------
@dataclass
class Readings:
    by_email: dict[str, V3Reading]
    line_nos: dict[str, list[int]]  # the stored line numbers, in the order given to the builder
    counts: Counter[str]
    # `llm_v3_runs.selection_reason` per email; None when the column does not exist
    selection: dict[str, str] | None = None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _text_list(value: Any) -> list[str]:
    """`order_numbers` / `supplier_refs`: a list, JSON text of a list, or one plain value."""
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return [value] if value.strip() else []
    if isinstance(value, list | tuple):
        return [str(v) for v in value if v is not None]
    return [str(value)]


def _line(row: dict[str, Any]) -> dict[str, Any]:
    line = {name: row.get(name) for name in _LINE_FIELDS}
    for name in _DATE_FIELDS:
        line[name] = _iso(line[name])
    line["date_kind"] = line["date_kind"] or "unknown"
    return line


def _fetch(con: duckdb.DuckDBPyConnection, sql: str, params: list[Any]) -> list[dict[str, Any]]:
    cursor = con.execute(sql, params)
    names = [d[0] for d in cursor.description or ()]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def load_readings(path: Path, run_id: str) -> Readings:
    """One `V3Reading` per email of the run (`error IS NULL`; the latest `processed_at` when an
    email was read twice), its lines in `line_no` order."""
    if not Path(path).is_file():
        raise ReplayError(f"no readings file at {path}")
    counts: Counter[str] = Counter()
    con = duckdb.connect(str(path), read_only=True)
    try:
        runs = _fetch(
            con,
            "SELECT * FROM llm_v3_runs WHERE run_id = ? AND error IS NULL "
            "QUALIFY row_number() OVER (PARTITION BY email_id "
            "ORDER BY processed_at DESC NULLS LAST) = 1",
            [run_id],
        )
        counts["readings_duplicate_runs"] = int(
            con.execute(
                "SELECT count(*) - count(DISTINCT email_id) FROM llm_v3_runs "
                "WHERE run_id = ? AND error IS NULL",
                [run_id],
            ).fetchone()[0]  # type: ignore[index]
        )
        counts["readings_error_runs"] = int(
            con.execute(
                "SELECT count(*) FROM llm_v3_runs WHERE run_id = ? AND error IS NOT NULL",
                [run_id],
            ).fetchone()[0]  # type: ignore[index]
        )
        lines = _fetch(
            con,
            "SELECT * FROM llm_v3_lines WHERE run_id = ? ORDER BY email_id, line_no",
            [run_id],
        )
    finally:
        con.close()
    by_email_lines: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, int]] = set()
    for row in lines:
        key = (str(row["email_id"]).strip(), int(row["line_no"]))
        if key in seen:
            counts["readings_duplicate_lines"] += 1
            continue
        seen.add(key)
        by_email_lines.setdefault(key[0], []).append(row)
    by_email: dict[str, V3Reading] = {}
    line_nos: dict[str, list[int]] = {}
    has_reason = bool(runs) and "selection_reason" in runs[0]
    selection: dict[str, str] | None = {} if has_reason else None
    for run in runs:
        email_id = str(run["email_id"]).strip()
        if selection is not None:
            selection[email_id] = _txt(run["selection_reason"]) or NO_REASON
        rows = by_email_lines.get(email_id, [])
        try:
            reading = V3Reading.model_validate(
                {
                    "event_type": run["event_type"],
                    "sender_role": run["sender_role"],
                    "affects_delivery": run["affects_delivery"],
                    "reason_category": run["reason_category"],
                    "reason_summary": run["reason_summary"] or "",  # never read nor printed
                    "order_numbers": _text_list(run["order_numbers"]),
                    "supplier_refs": _text_list(run["supplier_refs"]),
                    "lines": [_line(r) for r in rows],
                    "proposed_date": _iso(run["proposed_date"]),
                    "confidence": run["confidence"],
                }
            )
        except ValidationError:
            counts["readings_invalid"] += 1  # the email is replayed as unread
            continue
        by_email[email_id] = reading
        line_nos[email_id] = [int(r["line_no"]) for r in rows]
        counts["readings"] += 1
        counts["reading_lines"] += len(rows)
    return Readings(by_email, line_nos, counts, selection)


# ---- emails --------------------------------------------------------------------------------------
def _msg_id(value: Any) -> str:
    text = str(value or "").strip()
    found = _MSG_ID.search(text)
    return found.group(1) if found else text.strip("<>")


def _sent_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        found = value
    elif isinstance(value, str) and value.strip():
        try:
            found = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            try:
                found = datetime.fromisoformat(value.strip())
            except ValueError:
                return None
    else:
        return None
    # comparable with the zoned dates, as mailbox.parse_message
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def read_email_rows(path: Path) -> list[dict[str, Any]]:
    """The mailbox parse's columns the replay and the import use; `from_` only to derive the
    sender key and domain (To and Cc are never read)."""
    if not Path(path).is_file():
        raise ReplayError(f"no emails file at {path}")
    con = duckdb.connect()
    try:
        return _fetch(
            con,
            'SELECT i, message_id, thread_id, "date", from_, subject, in_reply_to, body, error '
            "FROM read_parquet(?)",
            [str(path)],
        )
    finally:
        con.close()


def thread_of(row: dict[str, Any]) -> str:
    """The row's thread; an email without thread or message id is its own thread."""
    return str(row["thread_id"] or "").strip() or _msg_id(row["message_id"]) or f"email:{row['i']}"


def _stored_line_nos(
    line_nos: dict[str, list[int]] | None, email_id: str, readings: dict[str, V3Reading]
) -> tuple[int, ...] | None:
    if line_nos is None or email_id not in readings:
        return None
    return tuple(line_nos.get(email_id, ()))


def load_emails(
    path: Path,
    sender_cfg: SenderConfig,
    readings: dict[str, V3Reading],
    line_nos: dict[str, list[int]] | None = None,
) -> tuple[list[EmailInput], Counter[str]]:
    """An `EmailInput` for every email with a send date; `in_reply_to` becomes the `email_id`
    of the email with that message id ('' when unknown). `line_nos` are the stored line numbers
    per reading, so the builder keeps them in the event key."""
    counts: Counter[str] = Counter()
    rows = read_email_rows(path)
    by_message: dict[str, str] = {}
    for row in rows:
        mid = _msg_id(row["message_id"])
        if mid:
            by_message.setdefault(mid, str(row["i"]))
    emails: list[EmailInput] = []
    for row in rows:
        email_id = str(row["i"])
        counts["emails_in_file"] += 1
        counts["emails_with_parse_error"] += bool(row["error"])
        sent_at = _sent_at(row["date"])
        if sent_at is None:
            # cannot be placed in send order: left out, counted
            counts["emails_without_date"] += 1
            counts["readings_without_date"] += email_id in readings
            continue
        parent = _msg_id(row["in_reply_to"])
        reply_to = by_message.get(parent, "") if parent else ""
        counts["replies_resolved"] += bool(reply_to)
        counts["replies_unresolved"] += bool(parent) and not reply_to
        emails.append(
            EmailInput(
                email_id=email_id,
                sent_at=sent_at,
                thread_id=thread_of(row),
                in_reply_to=reply_to,
                sender_key=sender_key(row["from_"], sender_cfg),
                sender_domain=sender_domain(row["from_"]),
                subject=str(row["subject"] or ""),
                body=str(row["body"] or ""),
                reading=readings.get(email_id),
                line_nos=_stored_line_nos(line_nos, email_id, readings),
            )
        )
    known = {e.email_id for e in emails}
    counts["readings_without_email"] = (
        sum(1 for e in readings if e not in known) - counts["readings_without_date"]
    )
    return emails, counts


# ---- reference -----------------------------------------------------------------------------------
def load_reference(package: Path) -> list[Row]:
    path = Path(package) / cs.CONTRACT_DIR / cs.DELAY_EVENTS.file
    if not path.is_file():
        raise ReplayError(f"no reference delay_events at {path}")
    con = duckdb.connect()
    try:
        columns = ", ".join(f'"{c}"' for c in _REF_COLUMNS)
        return _fetch(con, f"SELECT {columns} FROM read_parquet(?)", [str(path)])  # noqa: S608
    finally:
        con.close()


# ---- comparison ----------------------------------------------------------------------------------
def _txt(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _po(row: Row) -> tuple[str, str, str, str]:
    return (_txt(row["a"]), _txt(row["s"]), _txt(row["n"]), _txt(row["r"]))


def _scope(row: Row) -> str:
    return _txt(row["event_scope"]) or "line"


def _key(row: Row) -> tuple[Any, ...]:
    """Line events: (email, line); order-level events: (email, PO line)."""
    email = _txt(row["email_id"])
    if _scope(row) == "order":
        return ("order", email, *_po(row))
    line_no = row["line_no"]
    return ("line", email, int(line_no) if line_no is not None else None)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, datetime):
        a = a.date()
    if isinstance(b, datetime):
        b = b.date()
    if isinstance(a, int | float) and isinstance(b, int | float):
        return float(a) == float(b)
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().upper() == b.strip().upper()  # codes compare on upper(trim())
    return bool(a == b)


def _level(row: Row) -> str:
    return _txt(row["match_level"]) or "(none)"


def _grid(rows: Iterable[Row]) -> dict[str, dict[str, int]]:
    grid: dict[str, dict[str, int]] = {}
    for row in rows:
        conf = _txt(row["match_confidence"]) or "(none)"
        cell = grid.setdefault(conf, {})
        cell[_scope(row)] = cell.get(_scope(row), 0) + 1
    return {k: dict(sorted(v.items())) for k, v in sorted(grid.items())}


def _ours_only(ours: list[Row], reference: list[Row]) -> list[Row]:
    ref_keys = {_key(r) for r in reference}
    return [r for r in ours if _key(r) not in ref_keys]


def compare(ours: list[Row], reference: list[Row]) -> dict[str, Any]:
    by_key = {_key(r): r for r in ours}
    # (email, PO line) of our events, any scope: a missing reference row found on the other scope
    ours_po = {(_txt(r["email_id"]), _po(r)) for r in ours}
    levels: dict[str, Counter[str]] = {}
    agreement: Counter[str] = Counter()
    for ref in reference:
        tally = levels.setdefault(_level(ref), Counter())
        tally["reference"] += 1
        mine = by_key.get(_key(ref))
        if mine is None:
            tally["missing_in_ours"] += 1
            tally["other_scope_same_po_line"] += (_txt(ref["email_id"]), _po(ref)) in ours_po
            continue
        tally["ours_same_key"] += 1
        tally["same_po_line" if _po(mine) == _po(ref) else "other_po_line"] += 1
        agreement["joined"] += 1
        for column in _AGREEMENT:
            agreement[column] += _same(mine[column], ref[column])
    fields = (
        "reference",
        "ours_same_key",
        "same_po_line",
        "other_po_line",
        "missing_in_ours",
        "other_scope_same_po_line",
    )
    ours_only = Counter(_level(r) for r in _ours_only(ours, reference))
    return {
        "by_reference_level": {
            level: {f: int(tally[f]) for f in fields} for level, tally in sorted(levels.items())
        },
        "ours_only_by_level": dict(sorted(ours_only.items())),
        "confidence_scope": {"reference": _grid(reference), "ours": _grid(ours)},
        "agreement": {k: int(agreement[k]) for k in ("joined", *_AGREEMENT)},
    }


def compare_on_reference_emails(
    ours: list[Row], reference: list[Row], selection: dict[str, str] | None
) -> dict[str, Any]:
    """The fair comparison: our events restricted to the emails the reference holds (silver
    built it from part of the readings). The email set comes from the reference file itself.
    Per reference level the counts equal the full comparison's by construction; the ours-only
    and confidence numbers are the ones that change. With `selection`, every app-only event is
    also counted per its reading's `selection_reason`, on and off the reference emails."""
    ref_emails = {_txt(r["email_id"]) for r in reference}
    restricted = [r for r in ours if _txt(r["email_id"]) in ref_emails]
    result: dict[str, Any] = {
        "reference_emails": len(ref_emails),
        "our_events_on_reference_emails": len(restricted),
        "our_events_on_other_emails": len(ours) - len(restricted),
        **compare(restricted, reference),
    }
    if selection is not None:
        table: dict[str, dict[str, int]] = {}
        for row in _ours_only(ours, reference):
            email = _txt(row["email_id"])
            cell = table.setdefault(
                selection.get(email, NO_READING), {"reference_emails": 0, "other_emails": 0}
            )
            cell["reference_emails" if email in ref_emails else "other_emails"] += 1
        result["ours_only_by_selection_reason"] = dict(sorted(table.items()))
    return result


# ---- truth proxy from ERP receipts (hindsight: this report only, never the linking) -------------
PoKey = tuple[str, str, str, str]
Receipts = dict[PoKey, tuple[date | None, date | None]]  # PO line -> (d_received, d_original)


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def receipts_by_po(index: PackageIndex) -> Receipts:
    return {
        (_txt(po.a), _txt(po.s), _txt(po.n), _txt(po.r)): (po.d_received, po.d_original)
        for lines in index.by_item.values()
        for po in lines
    }


def _gap(row: Row, receipts: Receipts) -> int | None:
    """|d_received - new_date| in working days; None without a receipt or a new date."""
    received = receipts.get(_po(row), (None, None))[0]
    new_date = _as_date(row["new_date"])
    if received is None or new_date is None:
        return None
    return abs(working_days_between(new_date, received))


def _bucket(gap: int) -> str:
    return next(label for label, top in GAP_BUCKETS if top is None or gap <= top)


def _receipt_stats(rows: Iterable[Row], receipts: Receipts) -> dict[str, dict[str, Any]]:
    """match_level -> match_confidence -> events, received, received late (> 0 calendar days
    after `d_original`), its share, and the gap buckets (`no_new_date`: received, no date)."""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        conf = _txt(row["match_confidence"]) or "(none)"
        stats = out.setdefault(_level(row), {}).setdefault(
            conf,
            {
                "events": 0,
                "received": 0,
                "received_late": 0,
                "late_share": None,
                "gap_workdays": {label: 0 for label, _ in GAP_BUCKETS} | {"no_new_date": 0},
            },
        )
        stats["events"] += 1
        received, original = receipts.get(_po(row), (None, None))
        if received is None:
            continue
        stats["received"] += 1
        stats["received_late"] += original is not None and received > original
        gap = _gap(row, receipts)
        stats["gap_workdays"]["no_new_date" if gap is None else _bucket(gap)] += 1
    for by_conf in out.values():
        for stats in by_conf.values():
            if stats["received"]:
                stats["late_share"] = round(stats["received_late"] / stats["received"], 3)
    return {lvl: dict(sorted(v.items())) for lvl, v in sorted(out.items())}


def _closer(mine: Row, ref: Row, receipts: Receipts) -> str:
    """Which side's PO line was received closer to its announced `new_date` (each side's own;
    on the joined rows they almost always agree). `no_receipt` when either side has no gap."""
    ours_gap, ref_gap = _gap(mine, receipts), _gap(ref, receipts)
    if ours_gap is None or ref_gap is None:
        return "no_receipt"
    if ours_gap == ref_gap:
        return "tie"
    return "ours" if ours_gap < ref_gap else "reference"


def receipt_proxy(ours: list[Row], reference: list[Row], receipts: Receipts) -> dict[str, Any]:
    by_key = {_key(r): r for r in ours}
    closer: Counter[str] = Counter()
    for ref in reference:
        mine = by_key.get(_key(ref))
        if mine is not None and _po(mine) != _po(ref):
            closer[_closer(mine, ref, receipts)] += 1
    return {
        "ours": _receipt_stats(ours, receipts),
        "reference": _receipt_stats(reference, receipts),
        "other_po_line_closer": {k: int(closer[k]) for k in CLOSER},
    }


# ---- run -----------------------------------------------------------------------------------------
def _commit() -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            ["git", "rev-parse", "--short", "HEAD"],  # noqa: S607
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return done.stdout.strip() or "unknown"


def run_replay(
    *,
    readings_path: Path,
    run_id: str,
    emails_path: Path,
    package: Path,
    config_path: Path,
    mode: Mode,
    out_dir: Path,
) -> dict[str, Any]:
    """Run the replay; write `report.md` and `summary.json` into `out_dir`; return the summary.
    The caller checks the machine lock first."""
    if mode not in MODES:
        raise ReplayError(f"unknown mode {mode!r}")
    cfg = load_replay_config(config_path)
    readings = load_readings(readings_path, run_id)
    emails, email_counts = load_emails(
        emails_path, cfg.sender, readings.by_email, readings.line_nos
    )
    index = PackageIndex.load(Path(package), cfg.linking)
    reference = load_reference(package)
    result = build_delay_events(
        emails, index, cfg.linking, cfg.sender, own_domains=cfg.own_domains, mode=mode
    )
    ours = [dict(row) for row in result.events]
    groups = Counter(planner_group(r["event_type"], r["new_date"], r["d_original"]) for r in ours)
    summary: dict[str, Any] = {
        "mode": mode,
        "run_id": run_id,
        "commit": _commit(),
        "totals": {
            "emails": len(emails),
            "emails_read": int(result.counts["emails_read"]),
            "lines": int(result.counts["lines"]),
            "our_events": len(ours),
            "reference_events": len(reference),
        },
        "inputs": dict(sorted((readings.counts + email_counts).items())),
        **compare(ours, reference),
        "on_reference_emails": compare_on_reference_emails(ours, reference, readings.selection),
        "receipt_proxy": receipt_proxy(ours, reference, receipts_by_po(index)),
        "excluded": {
            "solicitation": int(result.counts["excluded_solicitation"]),
            "unknown_type": int(result.counts["excluded_unknown_type"]),
        },
        "builder_counts": {k: int(v) for k, v in sorted(result.counts.items())},
        "planner_groups": {g: int(groups[g]) for g in PLANNER_GROUPS},
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / SUMMARY_FILE).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out_dir / REPORT_FILE).write_text(render(summary), encoding="utf-8")
    return summary


# ---- report --------------------------------------------------------------------------------------
def _table(header: Iterable[str], rows: Iterable[Iterable[Any]]) -> list[str]:
    head = list(header)
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(str(v) for v in row) + " |" for row in rows]
    return [*out, ""]


def _grid_table(grid: dict[str, dict[str, int]]) -> list[str]:
    scopes = sorted({s for cell in grid.values() for s in cell} | {"line", "order"})
    return _table(
        ["match_confidence", *scopes],
        ([c, *(cell.get(s, 0) for s in scopes)] for c, cell in grid.items()),
    )


def _level_table(by_level: dict[str, dict[str, int]]) -> list[str]:
    return _table(
        [
            "match_level",
            "reference",
            "ours (same key)",
            "same PO line",
            "another PO line",
            "missing in ours",
            "of which: ours on the other scope, same PO line",
        ],
        ([lvl, *v.values()] for lvl, v in by_level.items()),
    )


def _fair_section(fair: dict[str, Any]) -> list[str]:
    out = [
        "## Fair comparison: only the emails the reference has",
        "",
        "The reference was built from part of the readings; emails read later cannot be in it. "
        "Here our events are kept only on the emails that appear in the reference file.",
        "",
        *_table(
            ["what", "count"],
            (
                (k, fair[k])
                for k in (
                    "reference_emails",
                    "our_events_on_reference_emails",
                    "our_events_on_other_emails",
                )
            ),
        ),
        "Per reference match_level (equal to the full table by construction):",
        "",
        *_level_table(fair["by_reference_level"]),
        "Ours only, per our match_level, on those emails:",
        "",
        *_table(["match_level", "events"], fair["ours_only_by_level"].items()),
        "Ours, match_confidence x event_scope, on those emails:",
        "",
        *_grid_table(fair["confidence_scope"]["ours"]),
    ]
    by_reason = fair.get("ours_only_by_selection_reason")
    if by_reason is not None:
        out += [
            "All app-only events per the reading's `selection_reason`:",
            "",
            *_table(
                ["selection_reason", "on reference emails", "on other emails"],
                ([k, v["reference_emails"], v["other_emails"]] for k, v in by_reason.items()),
            ),
        ]
    return out


def _share(stats: dict[str, Any]) -> str:
    share = stats["late_share"]
    return "-" if share is None else f"{100 * share:.1f}%"


def _receipt_table(by_level: dict[str, dict[str, dict[str, Any]]]) -> list[str]:
    buckets = [label for label, _ in GAP_BUCKETS]
    return _table(
        [
            "match_level",
            "confidence",
            "events",
            "received",
            "received late",
            "late share",
            *(f"gap {b}" for b in buckets),
            "received, no new_date",
        ],
        (
            [
                lvl,
                conf,
                s["events"],
                s["received"],
                s["received_late"],
                _share(s),
                *(s["gap_workdays"][b] for b in buckets),
                s["gap_workdays"]["no_new_date"],
            ]
            for lvl, by_conf in by_level.items()
            for conf, s in by_conf.items()
        ),
    )


def _receipt_section(proxy: dict[str, Any]) -> list[str]:
    return [
        "## Truth proxy from ERP receipts (hindsight, this report only)",
        "",
        "Per event, the PO line's receipt date from the ERP. `received late`: received more "
        "than 0 calendar days after `d_original`. `gap`: |receipt - new_date| in Italian working "
        "days. The linking never reads receipts; they are used here only.",
        "",
        "Ours:",
        "",
        *_receipt_table(proxy["ours"]),
        "Reference:",
        "",
        *_receipt_table(proxy["reference"]),
        "Same key, different PO line: whose PO line was received closer to its `new_date` "
        "(`no_receipt`: one side or both not received):",
        "",
        *_table(["closer", "rows"], proxy["other_po_line_closer"].items()),
    ]


def render(summary: dict[str, Any]) -> str:
    t, a = summary["totals"], summary["agreement"]
    lines = [
        "# Link replay",
        "",
        f"Mode: {summary['mode']} · run: {summary['run_id']} · code: {summary['commit']}",
        "",
        "Aggregates only: no ids, codes, accounts, dates or text.",
        "",
        "## Totals",
        "",
        *_table(["what", "count"], ((k, v) for k, v in t.items())),
        "## Inputs",
        "",
        *_table(["what", "count"], ((k, v) for k, v in summary["inputs"].items())),
        "## Per reference match_level",
        "",
        "Line events match on (email, line), order-level events on (email, PO line). "
        "Reference `rule_link` rows include silver's v1 `supplier_item_open` links, which the "
        "app does not reproduce (decision 16 Nov).",
        "",
        *_level_table(summary["by_reference_level"]),
        "## Ours only, per our match_level",
        "",
        *_table(["match_level", "events"], summary["ours_only_by_level"].items()),
        "## match_confidence x event_scope",
        "",
        "Reference:",
        "",
        *_grid_table(summary["confidence_scope"]["reference"]),
        "Ours:",
        "",
        *_grid_table(summary["confidence_scope"]["ours"]),
        "## Agreement on the matched rows (exact equal)",
        "",
        *_table(
            ["column", "equal", "of"],
            ((c, a[c], a["joined"]) for c in _AGREEMENT),
        ),
        *_fair_section(summary["on_reference_emails"]),
        *_receipt_section(summary["receipt_proxy"]),
        "## Excluded event types",
        "",
        *_table(["what", "count"], summary["excluded"].items()),
        "## Planner groups (our events)",
        "",
        NOT_FULL_ARRIVAL,
        "",
        *_table(["group", "events"], summary["planner_groups"].items()),
        "## Builder counts",
        "",
        *_table(["count", "value"], summary["builder_counts"].items()),
    ]
    return "\n".join(lines).rstrip("\n") + "\n"


# ---- CLI -----------------------------------------------------------------------------------------
def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser(
        "link-replay",
        help="silver's saved v3 readings through the app's linking vs the package's "
        "delay_events (no LLM, aggregates only)",
    )
    p.add_argument("--readings", required=True, help="DuckDB with llm_v3_runs / llm_v3_lines")
    p.add_argument("--run-id", required=True, help="run id of the readings to replay")
    p.add_argument("--emails", required=True, help="emails parquet (mailbox parse, column i)")
    p.add_argument("--package", required=True, help="data folder with contract/ (reference)")
    p.add_argument("--config", required=True, help="nightly YAML (extract.linking / sender)")
    p.add_argument("--mode", choices=MODES, default="strict")
    p.add_argument("--out", required=True, help="folder for report.md and summary.json")
    p.set_defaults(func=_run)


def _run(args: argparse.Namespace) -> int:
    from innova_agent.machine import ensure_package_allowed

    package = Path(args.package).expanduser()
    out_dir = Path(args.out).expanduser()
    if out_dir.resolve().is_relative_to(package.resolve()):
        print("link replay refused: --out must be outside the package (read-only)", file=sys.stderr)
        return 1
    ensure_package_allowed(package)  # MachineLockError: cli.main prints it, exit 2
    try:
        summary = run_replay(
            readings_path=Path(args.readings).expanduser(),
            run_id=args.run_id,
            emails_path=Path(args.emails).expanduser(),
            package=package,
            config_path=Path(args.config).expanduser(),
            mode=args.mode,
            out_dir=out_dir,
        )
    except ReplayError as exc:
        print(f"link replay failed: {exc}", file=sys.stderr)
        return 1
    except (duckdb.Error, ValueError) as exc:
        # DuckDB messages can quote data values: the class name only
        print(f"link replay failed: {type(exc).__name__} (details withheld)", file=sys.stderr)
        return 1
    t = summary["totals"]
    print(", ".join(f"{k} {v}" for k, v in t.items()))
    matched = sum(v["same_po_line"] for v in summary["by_reference_level"].values())
    print(f"same PO line {matched} of {t['reference_events']} reference events")
    fair = summary["on_reference_emails"]
    print(
        f"ours only on reference emails {sum(fair['ours_only_by_level'].values())}, "
        f"our events on other emails {fair['our_events_on_other_emails']}"
    )
    print(f"wrote {out_dir / REPORT_FILE}")
    return 0
