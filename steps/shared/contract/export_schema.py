# Shared: writes the schema out as Markdown.
# Input -> output: schema -> docs/reference/contract_v3_schema.md.
# Called by: innova-agent contract-schema.
"""Renders the contract schema (`schema.py`) as Markdown: tables, columns, keys, enums, manifest.

Schema only, no data. The silver Mac writes the real package from this document, so what the
reader checks and what the document says must be the same thing: both come from `schema.py`,
and a test keeps `docs/reference/contract_v3_schema.md` equal to this output.
"""

import pyarrow as pa

from steps.shared.contract import schema as cs

ARROW_NAMES: dict[pa.DataType, str] = {
    cs.STR: "VARCHAR",
    cs.F64: "DOUBLE",
    cs.I64: "BIGINT",
    cs.I32: "INTEGER",
    cs.DATE: "DATE",
    cs.BOOL: "BOOLEAN",
}

MANIFEST_EXAMPLE = f"""{{
  "contract_version": "{cs.CONTRACT_VERSION}",
  "synthetic": false,
  "export_date": "2026-10-31",
  "row_counts": {{"delay_events": 816, "po_lines": 123456, "...": 0}}
}}"""


def _table(spec: cs.TableSpec) -> list[str]:
    key = set(spec.key)
    required = set(spec.required)
    lines = [
        f"## {spec.name}",
        "",
        f"File `{cs.CONTRACT_DIR}/{spec.file}`"
        + (" (optional: may be absent)" if spec.optional else "")
        + f". Key: ({', '.join(spec.key)}).",
        "",
        "| column | type | rule | allowed values |",
        "|---|---|---|---|",
    ]
    for name, kind in spec.columns:
        rule = "key" if name in key else ("required" if name in required else "")
        if name in spec.optional_columns:
            rule = "optional column"
        if name in spec.nonnegative:
            rule = f"{rule}, >= 0" if rule else ">= 0"
        for parsed, label in ((spec.text_dates, "date text"), (spec.text_numbers, "number text")):
            if name in parsed:
                rule = f"{rule}, {label}" if rule else label
        allowed = ", ".join(sorted(spec.enums[name])) if name in spec.enums else ""
        lines.append(f"| {name} | {ARROW_NAMES[kind]} | {rule} | {allowed} |")
    lines.append("")
    if spec.nonempty:
        lines += ["Never empty: a real export always has rows here.", ""]
    for group in spec.required_any:
        lines += [f"Each row needs at least one of ({', '.join(group)}) not null.", ""]
    return lines


def render() -> str:
    """The whole schema document as Markdown."""
    accepted = "; ".join(
        f"{ARROW_NAMES[k]}: {', '.join(sorted(v))}" for k, v in cs.DUCKDB_TYPES.items()
    )
    head = [
        f"# Contract v{cs.CONTRACT_VERSION} schema (generated from `contract/schema.py`)",
        "",
        "Schema only, no data. Generated with `innova-agent contract-schema`; do not edit by hand.",
        "",
        "## Package layout",
        "",
        f"- Folder `$DATA_DIR/{cs.CONTRACT_DIR}/`: one Parquet file per table and `{cs.MANIFEST}`.",
        "- Every table below is required unless marked optional.",
        "- Column names are exact. Extra columns are ignored. Column order does not matter.",
        f"- Types are the Parquet types DuckDB reports; accepted: {accepted}.",
        "- `key` columns: unique together, never null or empty (`s` may be `''`).",
        "- `required` columns: never null; DOUBLE never NaN; VARCHAR never empty after trim.",
        "- `allowed values`: the column holds only these values (null allowed unless required).",
        "- Dates are DATE (no time). Codes are compared with `upper(trim())`.",
        "",
        "## MANIFEST.json",
        "",
        "A JSON object with exactly these fields (other fields are ignored):",
        "",
        "| field | type | rule |",
        "|---|---|---|",
        f'| contract_version | string | must equal `"{cs.CONTRACT_VERSION}"` |',
        "| synthetic | boolean | `false` for the real export |",
        "| export_date | string | ISO date, e.g. `2026-10-31`; no row is dated after it |",
        "| run_date | string | optional: ISO date the nightly export ran (its as_of) |",
        "| data_through | string or null | optional: latest order / receipt / completion / "
        "shipment date not after `run_date`; never after `export_date` |",
        "| row_counts | object | table name → row count, one entry per table present |",
        "",
        "```json",
        MANIFEST_EXAMPLE,
        "```",
        "",
        "## Checks the reader runs (`contract.reader.check_package`)",
        "",
        "1. Manifest present, valid JSON object, version equal, fields as above.",
        "2. Every non-optional table file present.",
        "3. Every listed column present with the listed type (an `optional column` may be "
        "absent: it is read as all null).",
        "4. Key columns not null, unique together; required columns not null.",
        "5. Enum columns hold only the allowed values; `>= 0` columns hold no negative value; "
        f"every DATE lies in {cs.DATE_MIN} .. {cs.DATE_MAX} (send null, not a placeholder); "
        "every non-null `date text` value parses as `TRY_CAST(left(x, 10) AS DATE)` (ISO "
        "`YYYY-MM-DD`, a time may follow) and every `number text` value as a DOUBLE (decimal "
        "point, no comma).",
        "6. Row count of each table equals `row_counts[table]`.",
        "7. Links below: rows whose parent is missing are reported as warnings (not fatal).",
        "",
        "All problems are reported together; nothing is read before the check passes.",
        "",
        "## Links checked for orphans",
        "",
        "| child table | child columns | parent table | parent columns |",
        "|---|---|---|---|",
    ]
    for child, child_cols, parent, parent_cols in cs.LINKS:
        head.append(
            f"| {child} | ({', '.join(child_cols)}) | {parent} | ({', '.join(parent_cols)}) |"
        )
    head += ["", "## Tables", ""]
    head += [f"- `{t.name}`" + (" (optional)" if t.optional else "") for t in cs.TABLES]
    head.append("")
    body: list[str] = []
    for spec in cs.TABLES:
        body += _table(spec)
    return "\n".join(head + body).rstrip() + "\n"
