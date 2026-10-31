"""Compare two runs of the impact engine (ours vs silver's reference) in aggregates only.

Both sides are a folder with `impact_links.parquet` + `impact_events.parquet`, or a DuckDB file
holding tables of those names (silver's `impact_v0.duckdb`). The reference writes pandas output
(TIMESTAMP dates, 64-bit ints); ours writes DATE and the contract's int widths, so every table is
normalised to DATE / BIGINT before the comparison.

The report is Markdown with counts, proposals, demand sources, levels and event ids only: no item
or order codes, no supplier or customer accounts (silver sends it back as text).
"""

from collections.abc import Sequence
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

TABLES = ("impact_links", "impact_events")
LINK_KEY = ("event_id", "level", "demand_source", "pa", "ps", "pn", "ca", "cn", "cr")
EVENT_METRICS = (
    "demands",
    "demands_hit",
    "customer_lines_hit",
    "max_delay_days",
    "short_qty",
    "priority",
)
PRIORITY_TOLERANCE = 1e-6
ID_SAMPLE = 20
DELAY_BINS = (("0", 0, 0), ("1-3", 1, 3), ("4-7", 4, 7), ("8-30", 8, 30), (">30", 31, None))

_METRIC_EQUAL = {
    metric: f"a.{metric} IS NOT DISTINCT FROM b.{metric}" for metric in EVENT_METRICS
} | {
    "priority": (
        "(a.priority IS NULL AND b.priority IS NULL)"
        f" OR abs(a.priority - b.priority) <= {PRIORITY_TOLERANCE}"
    )
}


def _normalise(table: pa.Table) -> pa.Table:
    """TIMESTAMP -> DATE and every integer -> BIGINT, so both sides compare by value."""
    columns = []
    for field in table.schema:
        column = table[field.name]
        if pa.types.is_timestamp(field.type):
            column = column.cast(pa.date32())
        elif pa.types.is_integer(field.type):
            column = column.cast(pa.int64())
        columns.append(column)
    return pa.table(columns, names=table.column_names)


def load_outputs(path: Path) -> tuple[pa.Table, pa.Table]:
    """(impact_links, impact_events) from a folder of parquet files or a DuckDB file."""
    if path.is_dir():
        tables = [pq.read_table(path / f"{name}.parquet") for name in TABLES]
    elif path.is_file():
        con = duckdb.connect(str(path), read_only=True)
        try:
            tables = [con.table(name).to_arrow_table() for name in TABLES]
        finally:
            con.close()
    else:
        raise FileNotFoundError(f"no run at {path}")
    links, events = (_normalise(t) for t in tables)
    return links, events


def _row(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[object, ...]:
    row = con.execute(sql).fetchone()
    return tuple(row) if row else ()


def _rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[tuple[object, ...]]:
    return [tuple(r) for r in con.execute(sql).fetchall()]


def _sample(rows: Sequence[tuple[object, ...]]) -> str:
    """The first ids of a sorted result, for the report."""
    ids = [str(r[0]) for r in rows[:ID_SAMPLE]]
    return ", ".join(ids) if ids else "-"


def _table(header: tuple[str, ...], rows: Sequence[tuple[object, ...]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join("-" if v is None else str(v) for v in r) + " |" for r in rows]
    return lines


def _events_section(con: duckdb.DuckDBPyConnection) -> tuple[list[str], int]:
    n_ours, n_ref = (
        _row(con, "SELECT count(*) FROM ours_events")[0],
        _row(con, "SELECT count(*) FROM ref_events")[0],
    )
    missing_ref = _rows(
        con,
        "SELECT event_id FROM ours_events WHERE event_id NOT IN (SELECT event_id FROM ref_events)"
        " ORDER BY 1",
    )
    missing_ours = _rows(
        con,
        "SELECT event_id FROM ref_events WHERE event_id NOT IN (SELECT event_id FROM ours_events)"
        " ORDER BY 1",
    )
    lines = [
        "## Events",
        "",
        f"- ours: {n_ours} events, reference: {n_ref} events",
        f"- only in ours: {len(missing_ref)} (first ids: {_sample(missing_ref)})",
        f"- only in reference: {len(missing_ours)} (first ids: {_sample(missing_ours)})",
        "",
    ]
    return lines, len(missing_ref) + len(missing_ours)


def _proposal_section(con: duckdb.DuckDBPyConnection) -> tuple[list[str], int]:
    agree, differ = _row(
        con,
        "SELECT count(*) FILTER (WHERE a.proposal IS NOT DISTINCT FROM b.proposal),"
        " count(*) FILTER (WHERE a.proposal IS DISTINCT FROM b.proposal)"
        " FROM ours_events a JOIN ref_events b USING (event_id)",
    )
    confusion = _rows(
        con,
        "SELECT a.proposal, b.proposal, count(*) FROM ours_events a JOIN ref_events b"
        " USING (event_id) GROUP BY 1, 2 ORDER BY 1, 2",
    )
    lines = [
        "## Proposals (joined events)",
        "",
        f"- agree: {agree}, differ: {differ}",
        "",
        *_table(("ours", "reference", "events"), confusion),
        "",
    ]
    return lines, int(differ)  # type: ignore[call-overload]


def _metrics_section(con: duckdb.DuckDBPyConnection) -> tuple[list[str], int]:
    selects = ", ".join(
        f"count(*) FILTER (WHERE {cond}), count(*) FILTER (WHERE NOT coalesce({cond}, false))"
        for cond in _METRIC_EQUAL.values()
    )
    counts = _row(con, f"SELECT {selects} FROM ours_events a JOIN ref_events b USING (event_id)")  # noqa: S608
    rows: list[tuple[object, ...]] = [
        (metric, counts[2 * i], counts[2 * i + 1]) for i, metric in enumerate(_METRIC_EQUAL)
    ]
    total_diff = sum(int(r[2]) for r in rows)  # type: ignore[call-overload]
    lines = [
        "## Event metrics (joined events)",
        "",
        f"Priority compared with an absolute tolerance of {PRIORITY_TOLERANCE}.",
        "",
        *_table(("metric", "equal", "different"), rows),
        "",
    ]
    return lines, total_diff


def _links_count_section(con: duckdb.DuckDBPyConnection) -> tuple[list[str], int]:
    rows = _rows(
        con,
        """WITH a AS (SELECT demand_source, level, count(*) AS n FROM ours_links GROUP BY ALL),
                b AS (SELECT demand_source, level, count(*) AS n FROM ref_links GROUP BY ALL)
           SELECT coalesce(a.demand_source, b.demand_source), coalesce(a.level, b.level),
                  coalesce(a.n, 0), coalesce(b.n, 0)
           FROM a FULL OUTER JOIN b
             ON a.demand_source IS NOT DISTINCT FROM b.demand_source
            AND a.level IS NOT DISTINCT FROM b.level
           ORDER BY 1, 2""",
    )
    differing = sum(1 for r in rows if r[2] != r[3])
    lines = [
        "## Impact links per demand source and level",
        "",
        *_table(("demand_source", "level", "ours", "reference"), rows),
        "",
    ]
    return lines, differing


def _links_join_section(con: duckdb.DuckDBPyConnection) -> tuple[list[str], int]:
    on = " AND ".join(f"a.{k} IS NOT DISTINCT FROM b.{k}" for k in LINK_KEY)
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW joined AS
            SELECT a.event_id, a.delay_days AS dd_ours, b.delay_days AS dd_ref,
                   a.customer_slack AS slack_ours, b.customer_slack AS slack_ref
            FROM ours_links a JOIN ref_links b ON {on}"""  # noqa: S608
    )
    unmatched_ours = _row(
        con,
        f"SELECT count(*) FROM ours_links a WHERE NOT EXISTS (SELECT 1 FROM ref_links b WHERE {on})",  # noqa: E501, S608
    )[0]
    unmatched_ref = _row(
        con,
        f"SELECT count(*) FROM ref_links b WHERE NOT EXISTS (SELECT 1 FROM ours_links a WHERE {on})",  # noqa: E501, S608
    )[0]
    joined, dd_diff, slack_diff = _row(
        con,
        "SELECT count(*), count(*) FILTER (WHERE dd_ours IS DISTINCT FROM dd_ref),"
        " count(*) FILTER (WHERE slack_ours IS DISTINCT FROM slack_ref) FROM joined",
    )
    bins = ", ".join(
        f"count(*) FILTER (WHERE diff >= {lo}" + (f" AND diff <= {hi})" if hi is not None else ")")
        for _, lo, hi in DELAY_BINS
    )
    hist = _row(
        con,
        f"SELECT {bins} FROM (SELECT abs(dd_ours - dd_ref) AS diff FROM joined"  # noqa: S608
        " WHERE dd_ours IS NOT NULL AND dd_ref IS NOT NULL)",
    )
    differing = _rows(
        con,
        "SELECT DISTINCT event_id FROM joined WHERE dd_ours IS DISTINCT FROM dd_ref"
        " OR slack_ours IS DISTINCT FROM slack_ref ORDER BY 1",
    )
    histogram = [(label, n) for (label, _, _), n in zip(DELAY_BINS, hist, strict=True)]
    lines = [
        "## Impact links joined on"
        " (event_id, level, demand_source, production order, customer line)",
        "",
        f"- joined rows: {joined}; only in ours: {unmatched_ours};"
        f" only in reference: {unmatched_ref}",
        f"- delay_days differs: {dd_diff} rows; customer_slack differs: {slack_diff} rows",
        "",
        "Histogram of |delay_days ours - reference| (joined rows with both values):",
        "",
        *_table(("bin", "rows"), histogram),
        "",
        f"First differing event ids: {_sample(differing)}",
        "",
    ]
    total = int(unmatched_ours) + int(unmatched_ref) + int(dd_diff) + int(slack_diff)  # type: ignore[call-overload]
    return lines, total


def compare_runs(ours: Path, reference: Path) -> str:
    """Markdown report of the differences between two runs; ends with PARITY or DIFFERENCES."""
    ours_links, ours_events = load_outputs(ours)
    ref_links, ref_events = load_outputs(reference)
    con = duckdb.connect()
    try:
        con.register("ours_links", ours_links)
        con.register("ours_events", ours_events)
        con.register("ref_links", ref_links)
        con.register("ref_events", ref_events)
        sections = [
            section(con)
            for section in (
                _events_section,
                _proposal_section,
                _metrics_section,
                _links_count_section,
                _links_join_section,
            )
        ]
    finally:
        con.close()
    lines = ["# Impact run comparison", ""]
    for section_lines, _ in sections:
        lines += section_lines
    differences = sum(n for _, n in sections)
    verdict = "PARITY" if differences == 0 else "DIFFERENCES"
    lines.append(f"Verdict: {verdict}")
    return "\n".join(lines) + "\n"
