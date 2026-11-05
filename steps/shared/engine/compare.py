# Shared (parity): compares our run with silver's reference, aggregates only.
# Input -> output: two runs -> report.
# Called by: make impact-compare.
"""Compare two runs of the impact engine (ours vs silver's reference) in aggregates only.

Both sides are a folder with `impact_links.parquet` + `impact_events.parquet`, or a DuckDB file
holding tables of those names (silver's `impact_v0.duckdb`). The reference writes pandas output
(TIMESTAMP dates, 64-bit ints); ours writes DATE and the contract's int widths, so every table is
normalised to DATE / BIGINT before the comparison.

PARITY means: every event id on both sides, every impact-link key on both sides, and every column
shared by the two sides equal on every joined row (floats within a tolerance, nulls equal to
nulls). The report is Markdown with counts, proposals, demand sources, levels and event ids only:
no item or order codes, no supplier or customer accounts (silver sends it back as text).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

TABLES = ("impact_links", "impact_events")
# need_item is in the key since 2 Nov (#10): without it the level-2 rows of one parent order
# needing two different children were paired crosswise on the real data.
LINK_KEY = ("event_id", "level", "demand_source", "need_item", "pa", "ps", "pn", "ca", "cn", "cr")
EVENT_KEY = ("event_id",)
ALIGNMENT_COLUMNS = ("as_of", "item")  # same event_id, another event: the ids are misaligned
ABS_TOLERANCE = 1e-6
REL_TOLERANCE = 1e-9
ID_SAMPLE = 20
DELAY_BINS = (("0", 0, 0), ("1-3", 1, 3), ("4-7", 4, 7), ("8-30", 8, 30), (">30", 31, None))

Row = tuple[Any, ...]
Section = tuple[list[str], int]  # report lines, number of differences found


@dataclass(frozen=True)
class Column:
    name: str
    is_float: bool


# ---- loading -----------------------------------------------------------------------------------
def _normalise(table: pa.Table) -> pa.Table:
    """TIMESTAMP -> DATE and every integer -> BIGINT, so both sides compare by value."""
    columns = []
    for field in table.schema:
        column = table[field.name]
        if pa.types.is_timestamp(field.type):
            column = column.cast(pa.date32(), safe=False)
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


def _shared_columns(ours: pa.Table, reference: pa.Table, key: tuple[str, ...]) -> list[Column]:
    """Columns present on both sides, in our order, without the join key."""
    names = set(reference.column_names)
    return [
        Column(field.name, pa.types.is_floating(field.type))
        for field in ours.schema
        if field.name in names and field.name not in key
    ]


# ---- SQL helpers -------------------------------------------------------------------------------
def _row(con: duckdb.DuckDBPyConnection, sql: str) -> Row:
    row = con.execute(sql).fetchone()
    return tuple(row) if row else ()


def _ints(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[int, ...]:
    return tuple(int(v) for v in _row(con, sql))


def _rows(con: duckdb.DuckDBPyConnection, sql: str) -> list[Row]:
    return [tuple(r) for r in con.execute(sql).fetchall()]


def _equal_sql(column: Column) -> str:
    """SQL truth of "ours equals reference" for one column of a joined view, null-safe; floats
    within the tolerance."""
    a, b = f"o_{column.name}", f"r_{column.name}"
    if not column.is_float:
        return f"{a} IS NOT DISTINCT FROM {b}"
    return (
        f"(({a} IS NULL AND {b} IS NULL) OR ({a} IS NOT NULL AND {b} IS NOT NULL AND"
        f" (abs({a} - {b}) <= {ABS_TOLERANCE}"
        f" OR abs({a} - {b}) <= {REL_TOLERANCE} * greatest(abs({a}), abs({b})))))"
    )


def _differs_sql(column: Column) -> str:
    return f"NOT coalesce({_equal_sql(column)}, false)"


def _column_counts(
    con: duckdb.DuckDBPyConnection, joined: str, columns: Sequence[Column]
) -> list[tuple[str, int, int]]:
    """(column, equal rows, different rows) over the matched rows of a joined view."""
    if not columns:
        return []
    selects = ", ".join(
        f"count(*) FILTER (WHERE {_equal_sql(c)}), count(*) FILTER (WHERE {_differs_sql(c)})"
        for c in columns
    )
    counts = _ints(con, f"SELECT {selects} FROM {joined} WHERE both_sides")  # noqa: S608
    return [(c.name, counts[2 * i], counts[2 * i + 1]) for i, c in enumerate(columns)]


def _full_outer_join(
    con: duckdb.DuckDBPyConnection,
    name: str,
    ours: str,
    reference: str,
    key: tuple[str, ...],
    columns: Sequence[Column],
) -> None:
    """One FULL OUTER JOIN view on `key`: the key coalesced, `in_ours` / `in_ref` / `both_sides`
    flags, and every shared column twice as `o_<col>` (ours) and `r_<col>` (reference)."""
    on = " AND ".join(f"a.{k} IS NOT DISTINCT FROM b.{k}" for k in key)
    key_cols = ", ".join(f"coalesce(a.{k}, b.{k}) AS {k}" for k in key)
    pairs = "".join(f", a.{c.name} AS o_{c.name}, b.{c.name} AS r_{c.name}" for c in columns)
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW {name} AS
            SELECT {key_cols},
                   a.{key[0]} IS NOT NULL AS in_ours, b.{key[0]} IS NOT NULL AS in_ref,
                   a.{key[0]} IS NOT NULL AND b.{key[0]} IS NOT NULL AS both_sides{pairs}
            FROM {ours} a FULL OUTER JOIN {reference} b ON {on}"""  # noqa: S608
    )


# ---- report helpers ----------------------------------------------------------------------------
def _sample(rows: Sequence[Row]) -> str:
    """The first ids of a sorted result, for the report."""
    ids = [str(r[0]) for r in rows[:ID_SAMPLE]]
    return ", ".join(ids) if ids else "-"


def _table(header: tuple[str, ...], rows: Sequence[Row]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join("-" if v is None else str(v) for v in r) + " |" for r in rows]
    return lines


def _tolerance_note(columns: Sequence[Column]) -> str:
    floats = ", ".join(c.name for c in columns if c.is_float) or "none"
    return (
        f"Floats ({floats}) compared with an absolute tolerance of {ABS_TOLERANCE}"
        f" or a relative one of {REL_TOLERANCE}; dates as DATE; nulls equal nulls."
    )


# ---- sections ----------------------------------------------------------------------------------
def _events_section(con: duckdb.DuckDBPyConnection, _c: Sequence[Column]) -> Section:
    n_ours, n_ref = _ints(
        con,
        "SELECT count(*) FILTER (WHERE in_ours), count(*) FILTER (WHERE in_ref) FROM events_joined",
    )
    only_ours = _rows(con, "SELECT event_id FROM events_joined WHERE NOT in_ref ORDER BY 1")
    only_ref = _rows(con, "SELECT event_id FROM events_joined WHERE NOT in_ours ORDER BY 1")
    lines = [
        "## Events",
        "",
        f"- ours: {n_ours} events, reference: {n_ref} events",
        f"- only in ours: {len(only_ours)} (first ids: {_sample(only_ours)})",
        f"- only in reference: {len(only_ref)} (first ids: {_sample(only_ref)})",
        "",
    ]
    return lines, len(only_ours) + len(only_ref)


def _alignment_section(con: duckdb.DuckDBPyConnection, columns: Sequence[Column]) -> Section:
    present = [c for c in columns if c.name in ALIGNMENT_COLUMNS]
    counts = _column_counts(con, "events_joined", present)
    parts = [f"{name} differs: {different} events" for name, _, different in counts]
    lines = [
        "## Alignment (joined events)",
        "",
        "Same event_id, another event? A count above zero means the ids are misaligned.",
        "",
        "- " + ("; ".join(parts) if parts else "no alignment column shared"),
        "",
    ]
    return lines, sum(different for _, _, different in counts)


def _proposal_section(con: duckdb.DuckDBPyConnection, _c: Sequence[Column]) -> Section:
    agree, differ = _ints(
        con,
        "SELECT count(*) FILTER (WHERE o_proposal IS NOT DISTINCT FROM r_proposal),"
        " count(*) FILTER (WHERE o_proposal IS DISTINCT FROM r_proposal)"
        " FROM events_joined WHERE both_sides",
    )
    confusion = _rows(
        con,
        "SELECT o_proposal, r_proposal, count(*) FROM events_joined WHERE both_sides"
        " GROUP BY 1, 2 ORDER BY 1, 2",
    )
    lines = [
        "## Proposals (joined events)",
        "",
        f"- agree: {agree}, differ: {differ}",
        "",
        *_table(("ours", "reference", "events"), confusion),
        "",
    ]
    return lines, differ


def _event_columns_section(con: duckdb.DuckDBPyConnection, columns: Sequence[Column]) -> Section:
    counts = _column_counts(con, "events_joined", columns)
    lines = [
        "## Event columns (joined events)",
        "",
        _tolerance_note(columns),
        "",
        *_table(("column", "equal", "different"), counts),
        "",
    ]
    return lines, sum(different for _, _, different in counts)


def _links_count_section(con: duckdb.DuckDBPyConnection, _c: Sequence[Column]) -> Section:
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


def _delay_histogram(con: duckdb.DuckDBPyConnection) -> list[Row]:
    bins = ", ".join(
        f"count(*) FILTER (WHERE diff >= {lo}" + (f" AND diff <= {hi})" if hi is not None else ")")
        for _, lo, hi in DELAY_BINS
    )
    hist = _ints(
        con,
        f"SELECT {bins} FROM (SELECT abs(o_delay_days - r_delay_days) AS diff"  # noqa: S608
        " FROM links_joined WHERE o_delay_days IS NOT NULL AND r_delay_days IS NOT NULL)",
    )
    return [(label, n) for (label, _, _), n in zip(DELAY_BINS, hist, strict=True)]


def _links_join_section(con: duckdb.DuckDBPyConnection, columns: Sequence[Column]) -> Section:
    joined, only_ours, only_ref = _ints(
        con,
        "SELECT count(*) FILTER (WHERE both_sides), count(*) FILTER (WHERE NOT in_ref),"
        " count(*) FILTER (WHERE NOT in_ours) FROM links_joined",
    )
    counts = _column_counts(con, "links_joined", columns)
    by_name = {name: different for name, _, different in counts}
    any_differs = " OR ".join(_differs_sql(c) for c in columns) or "false"
    differing = _rows(
        con,
        f"SELECT DISTINCT event_id FROM links_joined WHERE both_sides AND ({any_differs})"  # noqa: S608
        " ORDER BY 1",
    )
    lines = [
        "## Impact links joined on"
        " (event_id, level, demand_source, production order, customer line)",
        "",
        f"- joined rows: {joined}; only in ours: {only_ours}; only in reference: {only_ref}",
        f"- delay_days differs: {by_name.get('delay_days', 'n/a')} rows;"
        f" customer_slack differs: {by_name.get('customer_slack', 'n/a')} rows",
        "",
        _tolerance_note(columns),
        "",
        *_table(("column", "equal", "different"), counts),
        "",
        "Histogram of |delay_days ours - reference| (joined rows with both values):",
        "",
        *_table(("bin", "rows"), _delay_histogram(con)),
        "",
        f"First differing event ids: {_sample(differing)}",
        "",
    ]
    return lines, only_ours + only_ref + sum(different for _, _, different in counts)


_EVENT_SECTIONS = (_events_section, _alignment_section, _proposal_section, _event_columns_section)
_LINK_SECTIONS = (_links_count_section, _links_join_section)


def compare_runs(ours: Path, reference: Path) -> str:
    """Markdown report of the differences between two runs; ends with PARITY or DIFFERENCES."""
    ours_links, ours_events = load_outputs(ours)
    ref_links, ref_events = load_outputs(reference)
    event_columns = _shared_columns(ours_events, ref_events, EVENT_KEY)
    link_columns = _shared_columns(ours_links, ref_links, LINK_KEY)
    con = duckdb.connect()
    try:
        con.register("ours_links", ours_links)
        con.register("ours_events", ours_events)
        con.register("ref_links", ref_links)
        con.register("ref_events", ref_events)
        _full_outer_join(
            con, "events_joined", "ours_events", "ref_events", EVENT_KEY, event_columns
        )
        _full_outer_join(con, "links_joined", "ours_links", "ref_links", LINK_KEY, link_columns)
        sections = [section(con, event_columns) for section in _EVENT_SECTIONS]
        sections += [section(con, link_columns) for section in _LINK_SECTIONS]
    finally:
        con.close()
    lines = ["# Impact run comparison", ""]
    for section_lines, _ in sections:
        lines += section_lines
    verdict = "PARITY" if all(n == 0 for _, n in sections) else "DIFFERENCES"
    lines.append(f"Verdict: {verdict}")
    return "\n".join(lines) + "\n"
