# Shared (all steps): every table of the contract, its columns, keys and enums.
# Input -> output: -> table specs.
# Called by: the reader, the export, the fixtures, the engine.
"""Tables of the data contract (`docs/reference/data-contract.md` Part A + B4), one definition for
all.

The synthetic generator writes these schemas and the importer checks a package against them,
so the same code reads synthetic and real exports. Column names and types are copied from the
contract generated on the silver Mac; enums take the values the contract and the data
dictionary (§4, §9, §10) list. Cyberplan and BOM tables stay text, exactly as exported.
"""

from dataclasses import dataclass, field

import pyarrow as pa

CONTRACT_DIR = "contract"
MANIFEST = "MANIFEST.json"
# the document revision (docs/reference/data-contract.md v3); the manifest must match
CONTRACT_VERSION = "3"

STR = pa.string()
F64 = pa.float64()
I64 = pa.int64()
I32 = pa.int32()
DATE = pa.date32()
BOOL = pa.bool_()

# DuckDB type names a Parquet column may have, per Arrow type (HUGEINT counts as an integer).
DUCKDB_TYPES: dict[pa.DataType, frozenset[str]] = {
    STR: frozenset({"VARCHAR"}),
    F64: frozenset({"DOUBLE"}),
    I64: frozenset({"BIGINT", "HUGEINT"}),
    I32: frozenset({"INTEGER"}),
    DATE: frozenset({"DATE"}),
    BOOL: frozenset({"BOOLEAN"}),
}

PO_KEY = ("a", "s", "n", "r")

# Every DATE column must fall in this range. ERP views often fill "no date" with a placeholder
# (9999-12-31): the engine adds days to the dates it reads, and near the end of the calendar
# that overflows in the middle of a run (27 Nov 2026, docs/reference/live-readiness.md). The real
# export's latest date is in 2090 (an end-state column), its earliest in 2023.
DATE_MIN = "1900-01-01"
DATE_MAX = "2100-12-31"


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[tuple[str, pa.DataType], ...]
    key: tuple[str, ...]
    required: tuple[str, ...] = ()  # never null (besides the key)
    enums: dict[str, frozenset[str]] = field(default_factory=dict)
    optional: bool = False  # the package may leave this table out
    optional_columns: tuple[str, ...] = ()  # may be missing from the file: read as all null
    nonnegative: tuple[str, ...] = ()  # numeric columns that must be >= 0 when not null
    # VARCHAR columns the engine parses (Cyberplan and BOM stay text, as exported): a value that
    # does not parse is read as null and the row silently drops out of the join, so every
    # non-null value must parse. Dates: `TRY_CAST(left(x, 10) AS DATE)`; numbers: `TRY_CAST(x AS
    # DOUBLE)` (a decimal comma does not parse).
    text_dates: tuple[str, ...] = ()
    text_numbers: tuple[str, ...] = ()
    # groups of columns of which each row needs at least one not null (the engine coalesces them)
    required_any: tuple[tuple[str, ...], ...] = ()
    # the ERP master and order tables are never empty in a real export: an empty one means the
    # view or its filter broke, and the engine would run on it and find no demand at all
    nonempty: bool = False

    @property
    def schema(self) -> pa.Schema:
        return pa.schema(list(self.columns))

    @property
    def file(self) -> str:
        return f"{self.name}.parquet"


def _cols(spec: str, kind: pa.DataType = STR) -> tuple[tuple[str, pa.DataType], ...]:
    return tuple((c, kind) for c in spec.split())


EVENT_TYPES = frozenset(
    [
        "order_confirmation",
        "new_delivery_date",
        "delay_notice",
        "shipping_notice",
        "arrival_notice",
        "partial_delivery",
        "anticipation",
        "solicitation",
        "cancellation",
        "quality_issue",
        "question_or_info",
        "acknowledgement",
        "other",
    ]
)
REASONS = frozenset(
    [
        "none",
        "production_capacity",
        "logistics",
        "holidays_closure",
        "material_shortage",
        "customs",
        "weather_force_majeure",
        "strike",
        "quality_rework",
        "customer_request",
        "admin_payment",
        "documentation_missing",
        "minimum_quantity",
        "other",
    ]
)
MATCH_LEVELS = frozenset(
    [
        "rule_link",
        "order_level_rule",
        "llm_order+rule_link",
        "order_level_llm",
        "llm_order",
        "supplier_item_qty",
        "supplier_item_multi",
        "thread_link",
        "item_main_supplier_unique",
        "supplier_item_unique",
        "item_any_supplier_unique",
        "item_any_supplier_multi",
    ]
)
CONFIDENCE = frozenset({"high", "medium"})
DATE_KINDS = frozenset({"arrival", "ship", "unknown"})
YES_NO = frozenset({"S", "C"})

DELAY_EVENTS = TableSpec(
    name="delay_events",
    columns=(
        ("email_id", STR),
        ("line_no", I32),
        ("sent_date", DATE),
        ("event_type", STR),
        ("selection_reason", STR),
        ("sender_role", STR),
        ("reason_category", STR),
        ("affects_delivery", BOOL),
        ("supplier_tag", STR),
        ("order_number_raw", STR),
        ("order_number", STR),
        ("order_n", I32),
        ("order_years", STR),
        ("item", STR),
        ("supplier_item_code", STR),
        ("quantity", F64),
        ("unit", STR),
        ("qty_status", STR),
        ("old_date", DATE),
        ("new_date_model", DATE),
        ("new_date", DATE),
        ("date_status", STR),
        ("new_date_weekend", BOOL),
        ("date_kind", STR),
        ("qty_now", F64),
        ("date_now", DATE),
        ("qty_later", F64),
        ("date_later", DATE),
        ("split_status", STR),
        ("item_raw", STR),
        ("item_fix", STR),
        ("event_scope", STR),
        ("a", STR),
        ("s", STR),
        ("n", STR),
        ("r", STR),
        ("po_supplier", STR),
        ("po_qty", F64),
        ("d_order", DATE),
        ("d_original", DATE),
        ("d_received", DATE),
        ("n_candidates", I64),
        ("po_after_email", BOOL),
        ("match_level", STR),
        ("match_confidence", STR),
        ("slip_days_vs_original", I64),
        ("actual_minus_new_date", I64),
        ("qty_above_po", BOOL),
        ("qty_scope", STR),
        ("qty_used", F64),
    ),
    key=("email_id", "line_no", *PO_KEY),
    required=(
        "sent_date",
        "event_type",
        "sender_role",
        "new_date",
        "date_kind",
        "split_status",
        "event_scope",
        "po_supplier",
        "match_confidence",
        "qty_used",
    ),
    nonnegative=("qty_used",),
    enums={
        "event_type": EVENT_TYPES,
        "selection_reason": frozenset(
            {"change_of_plan", "v1_quoted_history", "error_pattern", "v2_error"}
        ),
        "sender_role": frozenset({"supplier", "forwarder", "internal"}),
        "reason_category": REASONS,
        "qty_status": frozenset({"in_text", "not_in_text", "none"}),
        "date_status": frozenset({"explicit", "relative_ok", "relative_recomputed"}),
        "date_kind": DATE_KINDS,
        "split_status": frozenset({"none", "split", "copy_removed", "partial_fields"}),
        "event_scope": frozenset({"line", "order"}),
        "match_level": MATCH_LEVELS,
        "match_confidence": CONFIDENCE,
        "qty_scope": frozenset(
            [
                "line",
                "order_line",
                "none",
                "not_in_text",
                "mismatch",
                "number_format_fix",
                "po_item_total",
                "open_total",
            ]
        ),
    },
)

PO_LINES = TableSpec(
    name="po_lines",
    nonempty=True,
    columns=(
        ("order_code", STR),
        *_cols("a s n r supplier supplier_group item warehouse"),
        *_cols("qty price line_value", F64),
        ("closed_flag", STR),
        *_cols("d_order d_original d_due d_first_receipt d_received", DATE),
        ("n_receipts", I64),
        ("qty_received", F64),
        *_cols("lt_planned_days lt_actual_days days_late_vs_original days_late_vs_due", I64),
        *_cols("received late_vs_original late_vs_due date_changed date_pushed_out", BOOL),
        ("days_moved", I64),
        *_cols("partial_delivery short_quantity", BOOL),
    ),
    key=PO_KEY,
    required=("supplier", "supplier_group", "item", "qty", "d_order", "d_original"),
    enums={"closed_flag": YES_NO},
    nonnegative=("qty",),
)

PRODUCTION_ORDERS = TableSpec(
    name="production_orders",
    nonempty=True,
    columns=(
        ("order_code", STR),
        *_cols("a s n r account"),
        ("subcontracted", BOOL),
        *_cols("item warehouse"),
        ("qty", F64),
        ("closed_flag", STR),
        *_cols(
            "d_order d_plan_start d_plan_end d_original d_due d_first_receipt d_completed", DATE
        ),
        ("qty_produced", F64),
        *_cols("days_late_vs_original days_late_vs_due", I64),
        *_cols("late_vs_original date_changed", BOOL),
    ),
    key=PO_KEY,
    required=("item", "qty", "d_order", "d_original"),
    enums={"closed_flag": YES_NO},
    nonnegative=("qty",),
)

PRODUCTION_COMPONENTS = TableSpec(
    name="production_components",
    nonempty=True,
    columns=(
        *_cols("a s n r production_order component"),
        ("qty_required", F64),
        *_cols("d_needed d_first_issue d_issued", DATE),
        ("qty_issued", F64),
        ("days_issue_vs_needed", I64),
    ),
    key=PO_KEY,
    required=("production_order", "component", "qty_required", "d_needed"),
    nonnegative=("qty_required",),
)

CUSTOMER_LINES = TableSpec(
    name="customer_lines",
    nonempty=True,
    columns=(
        *_cols("order_code a s n r customer item warehouse"),
        *_cols("qty price line_value", F64),
        ("closed_flag", STR),
        *_cols("d_order d_requested d_confirmed d_original d_due d_first_shipment d_shipped", DATE),
        ("n_shipments", I64),
        ("qty_shipped", F64),
        *_cols(
            "days_late_vs_requested days_late_vs_confirmed days_late_vs_original "
            "days_late_vs_due confirmed_minus_requested",
            I64,
        ),
        *_cols(
            "shipped late_vs_requested late_vs_confirmed date_changed date_pushed_out "
            "partial_delivery",
            BOOL,
        ),
    ),
    key=PO_KEY,
    required=("customer", "item", "qty", "d_order"),
    enums={"closed_flag": YES_NO},
    nonnegative=("qty",),
    # customer due = coalesce(d_original, d_requested): a line with neither has no due date and
    # left the engine's BOM demand and slack without a word
    required_any=(("d_original", "d_requested"),),
)

PROD_TO_CUSTOMER = TableSpec(
    name="prod_to_customer",
    columns=_cols("a s n r ic_type ic_a ic_n ic_r"),
    key=(*PO_KEY, "ic_a", "ic_n", "ic_r"),
    enums={"ic_type": frozenset({"R"})},
)

SUPPLIER_ITEM_LEADTIMES = TableSpec(
    name="supplier_item_leadtimes",
    columns=(
        *_cols("supplier item"),
        ("received_lines", I64),
        *_cols("median_lt_planned median_lt_actual p80_lt_actual lt_gap_days pct_late", F64),
    ),
    key=("supplier", "item"),
    required=("received_lines", "p80_lt_actual"),
)

MRP_PEGGING = TableSpec(
    name="mrp_pegging",
    columns=_cols("ID ERPDOC CORDER ITEM_CODE M_B QTY STDATE DUEDATE EXPDATE"),
    key=("ID",),
    required=("ITEM_CODE", "M_B", "QTY", "DUEDATE", "EXPDATE"),
    enums={"M_B": frozenset({"M", "D", "X"})},
    text_dates=("STDATE", "DUEDATE", "EXPDATE"),
    text_numbers=("QTY",),
)

MRP_MOVES = TableSpec(
    name="mrp_moves",
    columns=_cols("ID CODE CORDER ITEM_CODE QTY STDATE DUEDATE EXPDATE"),
    key=("ID",),
    required=("CODE", "ITEM_CODE", "QTY", "DUEDATE", "EXPDATE"),
    text_dates=("STDATE", "DUEDATE", "EXPDATE"),
    text_numbers=("QTY",),
)

# ar_famprod (product family, artico.ar_famprod; 3 Nov 2026, #7) is optional: the time terms
# (`time_terms`) are per family of the produced item. Missing column = no family known (T2 = 0).
ITEM_MASTER = TableSpec(
    name="item_master",
    nonempty=True,
    columns=_cols(
        "ar_codart ar_coddb ar_tipo ar_makebuy ar_forn ar_forn2 ar_codappr ar_unmis ar_famprod"
    ),
    key=("ar_codart",),
    optional_columns=("ar_famprod",),
)

BOM_HEADER = TableSpec(
    name="bom_header",
    nonempty=True,
    columns=_cols("db_coddb db_fantasma db_verscorr"),
    key=("db_coddb",),
    enums={"db_fantasma": frozenset({"S", "N"})},
)

# md_riga (the BOM line number) is in the key: the real data holds the same child twice in one
# BOM with the same validity (110 groups, #20) and the reference engine reads every row.
BOM_LINE = TableSpec(
    name="bom_line",
    nonempty=True,
    columns=_cols(
        "md_coddb md_riga md_codfigli md_quant md_unmis md_sfrido md_dtinval md_dtfival md_ritardo"
    ),
    key=("md_coddb", "md_codfigli", "md_dtinval", "md_riga"),
    text_dates=("md_dtinval", "md_dtfival"),
    text_numbers=("md_quant",),
)

# App side (contract Part B4): not exported by silver yet; absent = stock-unknown mode.
STOCK_PROJECTION = TableSpec(
    name="stock_projection",
    columns=(
        ("snapshot_on", DATE),
        *_cols("item warehouse"),
        ("day", DATE),
        *_cols("on_hand safety_stock", F64),
        # app side (27 Nov 2026, B15): 'reconstructed' (silver's table) or 'backfilled' (the
        # app's `stock-backfill`, before the anchor, our estimate (backfilled)); may be absent
        ("source", STR),
    ),
    key=("snapshot_on", "item", "warehouse", "day"),
    required=("on_hand",),
    optional=True,
    optional_columns=("source",),
    enums={"source": frozenset({"reconstructed", "backfilled"})},
)

# App side (contract Part B6, agreed with silver on 31 Oct, columns added 2 Nov, #3): the weekly
# supplier risk list. One row per scored open PO line, scoring date and score set. `as_of` =
# scoring date (a Monday on silver; the score is known from that day on). `p_late` in [0, 1] =
# probability the line is received more than 7 days after `d_original`. `expected_slip_days` =
# expected days late (may be null). `top_reasons` = up to three feature names, most important
# first, joined with ';' (null allowed). `scored_by` = the score set: `tuned_train_only` is the
# honest set (scored only on weeks outside its training data; the 2025 replay/demo default),
# `v2_final_in_sample` is the final model on every week, in sample. `model_version` = the model
# that produced the row (silver's export: 'risk_v2_2026-11-01'). Absent table = email delays only.
RISK_SCORED_BY = frozenset({"tuned_train_only", "v2_final_in_sample"})

RISK_SCORES = TableSpec(
    name="risk_scores",
    columns=(
        ("as_of", DATE),
        *_cols("a s n r"),
        ("p_late", F64),
        ("expected_slip_days", F64),
        ("top_reasons", STR),
        ("scored_by", STR),
        ("model_version", STR),
    ),
    key=("as_of", *PO_KEY, "scored_by"),
    required=("p_late", "scored_by", "model_version"),
    enums={"scored_by": RISK_SCORED_BY},
    optional=True,
)

# App side (contract Part B7, 3 Nov 2026, #12): reference data, one row per supplier account (the
# 8-digit `po_lines.supplier`), as-of agnostic. `language` = the language the supplier writes in,
# ISO 639-1 lower case; it sets the default language of the supplier draft. Absent table or
# account = unknown (the draft starts in the UI language).
SUPPLIER_LANGUAGES = frozenset({"it", "en", "de", "fr", "es"})

SUPPLIER_PROFILE = TableSpec(
    name="supplier_profile",
    columns=_cols("supplier language"),
    key=("supplier",),
    required=("language",),
    enums={"language": SUPPLIER_LANGUAGES},
    optional=True,
)

# App side (contract Part B8, 3 Nov 2026, #7): the T2 time term per product family, production
# completed -> customer shipped, in calendar days, measured by silver on the as-built history.
# `family` = `item_master.ar_famprod` of the produced item. `n_links` = the links measured (null
# allowed). Reference data, as-of agnostic. Absent table or family = T2 of 0 (reference slack).
TIME_TERMS = TableSpec(
    name="time_terms",
    columns=(
        ("family", STR),
        *_cols("t2_median_days t2_p80_days", F64),
        ("n_links", I64),
    ),
    key=("family",),
    required=("t2_median_days", "t2_p80_days"),
    optional=True,
    nonnegative=("t2_median_days", "t2_p80_days", "n_links"),
)

# App side (contract Part B9, 3 Nov 2026, #12): the text of an email, for the on-prem or demo
# run only. Read-only, shown in the event detail only with SHOW_EMAIL_TEXT=true; never logged,
# never exported. Absent table (the default) = no text anywhere.
EMAIL_BODIES = TableSpec(
    name="email_bodies",
    columns=_cols("email_id body"),
    key=("email_id",),
    required=("body",),
    optional=True,
)

# App side (contract Part B17, 28 Nov 2026): the message key of each package email, so the mail
# listener's copy of an email the package already holds is left to the package (a package email
# id is the export's number; the listener's is a hash). `message_key` = "m-" + the first 32 hex
# characters of sha256(normalised Message-ID) (`mail_store.email_id_for`): a hash, never the
# Message-ID itself. Absent table = only ids that are already message keys match.
EMAIL_IDS = TableSpec(
    name="email_ids",
    columns=_cols("email_id message_key"),
    key=("email_id",),
    required=("message_key",),
    optional=True,
)

TABLES: tuple[TableSpec, ...] = (
    DELAY_EVENTS,
    PO_LINES,
    PRODUCTION_ORDERS,
    PRODUCTION_COMPONENTS,
    CUSTOMER_LINES,
    PROD_TO_CUSTOMER,
    SUPPLIER_ITEM_LEADTIMES,
    MRP_PEGGING,
    MRP_MOVES,
    ITEM_MASTER,
    BOM_HEADER,
    BOM_LINE,
    STOCK_PROJECTION,
    RISK_SCORES,
    SUPPLIER_PROFILE,
    TIME_TERMS,
    EMAIL_BODIES,
    EMAIL_IDS,
)
BY_NAME = {t.name: t for t in TABLES}

# Freshness (27 Nov 2026, live): the latest day each feed reaches, as SQL on the table, and how
# many days before the manifest's `export_date` it may end. Later = a warning, never a failure:
# the night still publishes, but the log and `make contract-check` say which feed is behind (a
# Cyberplan export that stopped, a stock snapshot from before a long weekend, no risk list this
# week). The stock limit matches the engine's default STOCK_MAX_AGE_DAYS (3): past it, every
# event's stock is `unknown_stale`.
FRESHNESS: tuple[tuple[str, str, int], ...] = (
    ("mrp_pegging", "max(TRY_CAST(left(EXPDATE, 10) AS DATE))", 3),
    ("mrp_moves", "max(TRY_CAST(left(EXPDATE, 10) AS DATE))", 7),  # changes only: quiet days
    ("stock_projection", "max(day)", 3),
    ("risk_scores", "max(as_of)", 7),
)

# Links checked for orphans (child table, columns, parent table, columns). Components join the
# production order on its header (a, s, n): the component `r` is the component line, not the
# production-order line (Phase 1 finding on the real export).
LINKS: tuple[tuple[str, tuple[str, ...], str, tuple[str, ...]], ...] = (
    ("delay_events", PO_KEY, "po_lines", PO_KEY),
    ("production_components", ("a", "s", "n"), "production_orders", ("a", "s", "n")),
    ("prod_to_customer", PO_KEY, "production_orders", PO_KEY),
    ("prod_to_customer", ("ic_a", "ic_n", "ic_r"), "customer_lines", ("a", "n", "r")),
    ("risk_scores", PO_KEY, "po_lines", PO_KEY),
)
