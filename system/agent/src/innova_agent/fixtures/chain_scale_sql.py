"""The SQL steps of the real-scale synthetic package (`chain_scale`), one function per table group.

Everything runs inside one DuckDB connection, vectorised: no Python loop touches a row. Random
draws are seeded hashes (`u(tag, k)` in [0, 1), `ri(tag, k, lo, hi)` an integer in [lo, hi]), so
the package is deterministic for a seed and independent of thread scheduling. Working-day
arithmetic uses the Italian calendar (`workdays`) through two list variables: `wd` (the working
days in order) and `cum` (working days on or before each calendar day).

Shapes follow the small generator (`chain_world` / `chain_tables`): customer line -> production
order (due = customer due - 3 wd, created 15 wd before, components needed 5 wd before) ->
components exploded through phantom kits -> one PO line per component and bucket of need dates,
grouped into POs per supplier and week. Common parts follow a power law (a few components sit in
almost every BOM, as screws and labels do). All codes are invented.
"""

from datetime import date, timedelta

import duckdb
import holidays

from innova_agent.fixtures.chain_tables import (
    LATE_DAYS,
    RISK_BASE,
    RISK_HONEST_NOISE,
    RISK_HONEST_SET,
    RISK_IN_SAMPLE_SET,
    RISK_LATE_END_W,
    RISK_LATE_RATE_W,
    RISK_MODEL_VERSION,
    RISK_NOISE,
    RISK_P_MAX,
    RISK_P_MIN,
    RISK_REASONS,
    RISK_SLIP_DAYS,
)

Con = duckdb.DuckDBPyConnection
CAL_START = date(2022, 1, 1)
CAL_END = date(2028, 12, 31)
COMMON_PART_POWER = 2.5  # component index = n * u^power: small indexes are the common parts
BUCKET_CANDIDATES = (7, 10, 14, 21, 28, 35, 42, 56, 70, 91, 112, 140, 182, 273, 365)
TS = "strftime({}, '%Y-%m-%d') || ' 00:00:00.000'"


def ts(expr: str) -> str:
    return TS.format(expr)


# ---- helpers -----------------------------------------------------------------------------------
def setup(con: Con, seed: int) -> None:
    """Seeded random macros and the working-day calendar."""
    years = range(CAL_START.year, CAL_END.year + 1)
    closed = sorted(holidays.country_holidays("IT", years=list(years)).keys())
    con.execute("CREATE TABLE hol AS SELECT unnest(?::DATE[]) AS d", [closed])
    con.execute(f"""
        CREATE TABLE cal AS
        SELECT d, dayofweek(d) NOT IN (0, 6) AND d NOT IN (SELECT d FROM hol) AS wd
        FROM (SELECT unnest(range(DATE '{CAL_START}', DATE '{CAL_END}' + 1, INTERVAL 1 DAY))::DATE
              AS d)""")  # noqa: S608
    con.execute("SET VARIABLE wd = (SELECT list(d ORDER BY d) FROM cal WHERE wd)")
    con.execute(
        "SET VARIABLE cum = (SELECT list(c ORDER BY d) FROM "
        "(SELECT d, sum(wd::INT) OVER (ORDER BY d)::BIGINT AS c FROM cal))"
    )
    con.execute(f"CREATE MACRO cum(d) AS getvariable('cum')[(d - DATE '{CAL_START}') + 1]")
    con.execute("CREATE MACRO wd_at(i) AS getvariable('wd')[(i)::BIGINT]")
    # as `workdays.add_working_days`: n working days strictly after / before d (n = 0: d)
    con.execute("""
        CREATE MACRO add_wd(d, n) AS CASE WHEN n = 0 THEN d
            WHEN n > 0 THEN wd_at(cum(d) + n) ELSE wd_at(cum(d - 1) + n + 1) END""")
    con.execute("CREATE MACRO wd_back(d) AS wd_at(cum(d))")  # working day on or before d
    con.execute(f"CREATE MACRO u(tag, k) AS (hash(tag, k, {int(seed)}) % 1000003) / 1000003.0")
    con.execute("CREATE MACRO ri(tag, k, lo, hi) AS (lo + floor(u(tag, k) * (hi - lo + 1)))::INT")


# ---- master data -------------------------------------------------------------------------------
def master(con: Con, n: dict[str, int], bom_lines: tuple[int, int]) -> None:
    """Suppliers, customers, items and BOMs (product BOMs: components, maybe a sub-assembly
    ('N', issued as an item) and maybe a phantom kit ('S', exploded through))."""
    con.execute(f"""
        CREATE TABLE sup AS
        SELECT i, lpad((2000 + i // 3)::VARCHAR, 4, '0') || lpad(i::VARCHAR, 4, '0') AS account,
               0.05 + 0.40 * u('late', i) AS late_rate, (20 + (i * 3) % 25)::INT AS lead
        FROM range({n["suppliers"]}) t(i)""")  # noqa: S608
    con.execute(f"""
        CREATE TABLE comp AS
        SELECT c.i, 'C' || lpad(c.i::VARCHAR, 7, '0') || 'A' AS item, sup.account AS supplier
        FROM range({n["components"]}) c(i)
        JOIN sup ON sup.i = ri('csup', c.i, 0, {n["suppliers"] - 1})""")  # noqa: S608
    con.execute(f"""
        CREATE TABLE made AS
        SELECT 'PD' || lpad(i::VARCHAR, 6, '0') || 'AA' AS item, 'product' AS kind, i
          FROM range({n["products"]}) t(i)
        UNION ALL SELECT 'M' || lpad(i::VARCHAR, 6, '0') || 'AA', 'sub', i
          FROM range({n["subs"]}) t(i)
        UNION ALL SELECT 'K' || lpad(i::VARCHAR, 6, '0') || 'AA', 'kit', i
          FROM range({n["kits"]}) t(i)""")  # noqa: S608
    lo, hi = bom_lines
    nc = n["components"]
    # candidate slots per BOM, distinct components, first `size` kept (power-law popularity)
    con.execute(f"""
        CREATE TABLE bom AS
        WITH m AS (SELECT item, kind, i,
                          CASE kind WHEN 'product' THEN ri('bsize', item, {lo}, {hi})
                                    WHEN 'sub' THEN least(10, {nc}) ELSE least(4, {nc}) END
                            AS size FROM made),
        slots AS (SELECT m.item, m.kind, m.size, s,
                         least({nc - 1}, floor({nc} * pow(u('slot', m.item || ':' || s),
                                                          {COMMON_PART_POWER})))::INT AS ci
                  FROM m, range(0, 3 * {hi} + 30) r(s)),
        firsts AS (SELECT item, kind, size, ci, min(s) AS s FROM slots GROUP BY ALL),
        kept AS (SELECT *, row_number() OVER (PARTITION BY item ORDER BY s) AS k FROM firsts)
        SELECT kept.item AS bom, comp.item AS child, ri('bq', kept.item || comp.item, 1, 3)::DOUBLE
                 AS qty, k AS riga
        FROM kept JOIN comp ON comp.i = kept.ci WHERE k <= size""")  # noqa: S608
    con.execute(f"""
        INSERT INTO bom
        SELECT p.item, s.item, 1.0, 1000 FROM made p JOIN made s
          ON s.kind = 'sub' AND s.i = p.i % {n["subs"]}
        WHERE p.kind = 'product' AND u('hassub', p.item) < 0.6
        UNION ALL
        SELECT p.item, k.item, 1.0, 1001 FROM made p JOIN made k
          ON k.kind = 'kit' AND k.i = p.i % {n["kits"]}
        WHERE p.kind = 'product' AND u('haskit', p.item) < 0.3""")  # noqa: S608
    # what a production order issues: phantom kits exploded, sub-assemblies as an item
    con.execute("""
        CREATE TABLE issue AS
        SELECT b.bom AS item, b.child, b.qty, b.riga * 100 AS ord FROM bom b
        WHERE b.child NOT IN (SELECT item FROM made WHERE kind = 'kit')
        UNION ALL
        SELECT b.bom, k.child, b.qty * k.qty, b.riga * 100 + k.riga FROM bom b
        JOIN bom k ON k.bom = b.child
        WHERE b.child IN (SELECT item FROM made WHERE kind = 'kit')""")


# ---- demand: customer lines, production orders, components ------------------------------------
def demand(con: Con, n: dict[str, int], start: date, export: date, mto_share: float) -> None:
    days = (export - start).days
    con.execute(f"""
        CREATE TABLE cl AS
        WITH base AS (
          SELECT t.i, wd_back(DATE '{start}' + ri('cld', t.i, 0, {days})) AS d_order, made.item
          FROM range({n["customer_lines"]}) t(i)
          JOIN made ON made.kind = 'product' AND made.i = least({n["products"] - 1},
                        floor({n["products"]} * pow(u('clp', t.i), 1.6))::INT))
        SELECT i, year(d_order)::VARCHAR AS a, '' AS s, (50000 + i)::VARCHAR AS n, '1' AS r,
               (2100000 + ri('cust', i, 0, {n["customers"] - 1}))::VARCHAR AS customer,
               item, ri('clq', i, 1, 8)::DOUBLE AS qty, d_order,
               d_order + ri('clr', i, 25, 45) AS d_requested,
               CASE WHEN u('clc', i) < 0.1 THEN NULL
                    ELSE d_order + ri('clr', i, 25, 45) + ri('clc2', i, 0, 7) END AS d_confirmed,
               u('mto', i) < {mto_share} AS mto
        FROM base""")  # noqa: S608
    con.execute("""
        CREATE TABLE prod_raw AS
        SELECT 'c' || i AS src, item, qty, i AS cl_i,
               add_wd(wd_back(coalesce(d_confirmed, d_requested)), -3) AS due,
               add_wd(d_order, 1) AS not_before
        FROM cl WHERE mto""")
    exp_days = (export - start).days
    con.execute(f"""
        INSERT INTO prod_raw
        SELECT 's' || t.i, made.item, ri('soq', t.i, 5, 40)::DOUBLE, NULL,
               wd_back(DATE '{start}' + ri('sod', t.i, 20, {exp_days + 40})), NULL
        FROM range({n["sub_orders"]}) t(i)
        JOIN made ON made.kind = 'sub' AND made.i = ri('soi', t.i, 0, {n["subs"] - 1})""")  # noqa: S608
    con.execute(f"""
        CREATE TABLE prod AS
        WITH p AS (SELECT *, greatest(add_wd(due, -15), coalesce(not_before, DATE '1900-01-01'))
                     AS d_order, add_wd(due, -5) AS start FROM prod_raw),
        k AS (SELECT *, row_number() OVER (ORDER BY d_order, src) AS k FROM p
              WHERE d_order <= DATE '{export}')
        SELECT k, src, item, qty, cl_i, due, d_order, start,
               year(d_order)::VARCHAR AS a,
               CASE WHEN cl_i IS NOT NULL AND k % 15 = 14 THEN 'C' ELSE '' END AS s,
               (20000 + k)::VARCHAR AS n, '1' AS r
        FROM k""")  # noqa: S608
    con.execute("""
        CREATE TABLE dem AS
        SELECT p.k, row_number() OVER (PARTITION BY p.k ORDER BY i.ord, i.child) - 1 AS seq,
               i.child AS component, p.qty * i.qty AS qty, p.start AS d_needed
        FROM prod p JOIN issue i ON i.item = p.item""")


# ---- supply: PO lines --------------------------------------------------------------------------
def _po_line_count(con: Con, start: date, bucket: int) -> int:
    row = con.execute(f"""
        SELECT count(*) FROM (SELECT DISTINCT d.component, (d.d_needed - DATE '{start}') // {bucket}
                              FROM dem d JOIN comp c ON c.item = d.component)""").fetchone()  # noqa: S608
    return int(row[0]) if row else 0


def pick_bucket(con: Con, start: date, target: int) -> int:
    """The bucket of need dates (days) whose PO-line count is closest to `target`."""
    return min(BUCKET_CANDIDATES, key=lambda b: abs(_po_line_count(con, start, b) - target))


def supply(con: Con, start: date, export: date, bucket: int) -> None:
    con.execute(f"""
        CREATE TABLE plan AS
        SELECT d.component AS item, c.supplier, (d.d_needed - DATE '{start}') // {bucket} AS b,
               min(d.d_needed) AS need, 5 * ceil(sum(d.qty) / 5) AS qty
        FROM dem d JOIN comp c ON c.item = d.component GROUP BY ALL""")  # noqa: S608
    con.execute(f"""
        CREATE TABLE pol AS
        WITH p AS (SELECT plan.*, wd_back(need - 2) AS d_original, sup.lead, sup.late_rate
                   FROM plan JOIN sup ON sup.account = plan.supplier),
        q AS (SELECT *, wd_back(d_original - lead) AS placed FROM p),
        w AS (SELECT *, wd_back(placed - (dayofweek(placed) - 2)::INT) AS d_order FROM q),
        g AS (SELECT *, dense_rank() OVER (ORDER BY d_order, supplier) AS po,
                     row_number() OVER (PARTITION BY d_order, supplier ORDER BY item, b) AS line
              FROM w WHERE d_order <= DATE '{export}')
        SELECT row_number() OVER (ORDER BY po, line) AS id, year(d_order)::VARCHAR AS a,
               '' AS s, (1000 + po)::VARCHAR AS n, line::VARCHAR AS r, supplier, item, b, qty,
               d_order, d_original, late_rate,
               CASE WHEN u('late', item || b) < late_rate THEN ri('lsh', item || b, 8, 30)
                    ELSE ri('osh', item || b, -3, 5) END AS shift
        FROM g""")  # noqa: S608
    con.execute(f"""
        ALTER TABLE pol ADD COLUMN received DATE;
        UPDATE pol SET received = CASE WHEN wd_back(d_original + shift) <= DATE '{export}'
                                       THEN wd_back(d_original + shift) END""")  # noqa: S608


# ---- delay events ------------------------------------------------------------------------------
def events(con: Con, n_events: int, start: date, export: date, anchor: date, busy: int) -> None:
    """`n_events` delay events on PO lines open when sent; `busy` of them sent on the anchor day.
    The delayed lines' receipts are moved to agree with the announced dates (end state)."""
    first = start + timedelta(days=30)
    con.execute(f"""
        CREATE TABLE ev_pick AS
        WITH busy AS (SELECT id, DATE '{anchor}' AS sent FROM pol
                      WHERE d_order < DATE '{anchor}' AND d_original + 5 > DATE '{anchor}'
                        AND (received IS NULL OR received > DATE '{anchor}')
                      ORDER BY u('busy', id) LIMIT {busy}),
        rest AS (SELECT id, wd_back(d_order + 1 + ri('sent', id, 0,
                        greatest(0, (least(d_original + 5, DATE '{export}') - d_order - 2)::INT)))
                          AS sent
                 FROM pol WHERE d_original >= DATE '{first}' AND d_order < DATE '{export}' - 5
                   AND id NOT IN (SELECT id FROM busy)
                 ORDER BY u('ev', id) LIMIT {max(n_events - busy, 0)})
        SELECT * FROM busy UNION ALL SELECT * FROM rest""")  # noqa: S608
    con.execute("""
        CREATE TABLE ev AS
        SELECT row_number() OVER (ORDER BY x.sent, x.id) AS k, x.id, x.sent,
               greatest(p.d_original, x.sent) + ri('slip', x.id, 5, 40) AS new_date,
               CASE WHEN u('dk', x.id) < 0.8 THEN 'arrival' WHEN u('dk', x.id) < 0.95 THEN 'ship'
                    ELSE 'unknown' END AS date_kind,
               u('split', x.id) < 0.05 AS split, u('scope', x.id) < 0.05 AS order_scope,
               CASE WHEN u('conf', x.id) < 0.85 THEN 'high' ELSE 'medium' END AS confidence,
               ri('reslip', x.id, -3, 15) AS reslip
        FROM ev_pick x JOIN pol p USING (id)""")
    con.execute(f"""
        UPDATE pol SET received = CASE WHEN ev.new_date + ev.reslip <= DATE '{export}'
                                            AND ev.new_date + ev.reslip > ev.sent
                                       THEN ev.new_date + ev.reslip END
        FROM ev WHERE ev.id = pol.id""")  # noqa: S608


EVENT_SQL = """
    SELECT 'syn' || lpad(ev.k::VARCHAR, 7, '0') AS email_id, 1 AS line_no, ev.sent AS sent_date,
           'new_delivery_date' AS event_type, 'change_of_plan' AS selection_reason,
           'supplier' AS sender_role, 'production_capacity' AS reason_category,
           TRUE AS affects_delivery, right(p.supplier, 4) AS supplier_tag,
           right(p.a, 2) || '/' || lpad(p.n, 5, '0') AS order_number_raw,
           right(p.a, 2) || '/' || lpad(p.n, 5, '0') AS order_number, p.n::INT AS order_n,
           p.a AS order_years, p.item, NULL AS supplier_item_code, p.qty AS quantity,
           'pz' AS unit, 'in_text' AS qty_status, p.d_original AS old_date,
           ev.new_date AS new_date_model, ev.new_date, 'explicit' AS date_status,
           dayofweek(ev.new_date) IN (0, 6) AS new_date_weekend, ev.date_kind,
           CASE WHEN ev.split THEN round(p.qty * 0.4) END AS qty_now,
           CASE WHEN ev.split THEN ev.sent + 5 END AS date_now,
           CASE WHEN ev.split THEN p.qty - round(p.qty * 0.4) END AS qty_later,
           CASE WHEN ev.split THEN ev.new_date END AS date_later,
           CASE WHEN ev.split THEN 'split' ELSE 'none' END AS split_status,
           p.item AS item_raw, NULL AS item_fix,
           CASE WHEN ev.order_scope THEN 'order' ELSE 'line' END AS event_scope,
           p.a, p.s, p.n, p.r, p.supplier AS po_supplier, p.qty AS po_qty, p.d_order, p.d_original,
           p.received AS d_received, 1 AS n_candidates, FALSE AS po_after_email,
           'rule_link' AS match_level, ev.confidence AS match_confidence,
           (ev.new_date - p.d_original) AS slip_days_vs_original,
           (p.received - ev.new_date) AS actual_minus_new_date, FALSE AS qty_above_po,
           'line' AS qty_scope, p.qty AS qty_used
    FROM ev JOIN pol p USING (id) ORDER BY ev.k"""


# ---- end state ---------------------------------------------------------------------------------
def end_state(con: Con, start: date, export: date, bucket: int) -> None:
    """Completion of each production order (max(due, last supply receipt + 1 wd), unknown while
    any supply is open) and each demand's supplying PO line."""
    con.execute(f"""
        CREATE TABLE dem_sup AS
        SELECT d.k, d.seq, p.received
        FROM dem d JOIN pol p ON p.item = d.component
         AND p.b = (d.d_needed - DATE '{start}') // {bucket}""")  # noqa: S608
    con.execute(f"""
        CREATE TABLE done AS
        WITH a AS (SELECT k, bool_or(received IS NULL) AS open, max(received) AS last
                   FROM dem_sup GROUP BY k),
        c AS (SELECT p.k, p.due, CASE WHEN a.open THEN NULL
                     WHEN a.last IS NULL THEN p.due ELSE greatest(p.due, add_wd(a.last, 1)) END AS c
              FROM prod p LEFT JOIN a USING (k))
        SELECT k, CASE WHEN c <= DATE '{export}' THEN c END AS completed FROM c""")  # noqa: S608


# ---- risk scores -------------------------------------------------------------------------------
def risk(con: Con, start: date, export: date, honest_from: date, per_week: int) -> None:
    first = start + timedelta(days=(7 - start.weekday()) % 7)
    reasons = repr(list(RISK_REASONS))
    con.execute(f"""
        CREATE TABLE risk AS
        WITH m AS (SELECT unnest(range(DATE '{first}', DATE '{export}' + 1, INTERVAL 7 DAY))::DATE
                     AS monday),
        o AS (SELECT m.monday, p.* FROM m JOIN pol p
                ON p.d_order <= m.monday AND (p.received IS NULL OR p.received > m.monday)),
        k AS (SELECT *, row_number() OVER (PARTITION BY monday ORDER BY u('rk', id || monday), id)
                     AS rk FROM o),
        s AS (SELECT monday, a, s, n, r, id,
                     {RISK_BASE} + {RISK_LATE_RATE_W} * late_rate
                     + {RISK_LATE_END_W} * (received IS NOT NULL
                                            AND received - d_original > {LATE_DAYS})::INT
                     + (u('rn', id || monday) * 2 - 1) * {RISK_NOISE} AS raw
              FROM k WHERE rk <= {per_week}),
        sets AS (SELECT *, '{RISK_IN_SAMPLE_SET}' AS scored_by, raw AS v FROM s
                 UNION ALL
                 SELECT *, '{RISK_HONEST_SET}', raw + (u('hn', id || monday) * 2 - 1)
                   * {RISK_HONEST_NOISE} FROM s WHERE monday >= DATE '{honest_from}')
        SELECT monday AS as_of, a, s, n, r, p_late,
               round(p_late * {RISK_SLIP_DAYS}, 1) AS expected_slip_days,
               {reasons}[1 + rr] || ';' || {reasons}[1 + (rr + 1) % 6] || ';'
                 || {reasons}[1 + (rr + 3) % 6] AS top_reasons,
               scored_by, '{RISK_MODEL_VERSION}' AS model_version, id
        FROM (SELECT *, round(least({RISK_P_MAX}, greatest({RISK_P_MIN}, v)), 3) AS p_late,
                     ri('r1', id || monday, 0, 5) AS rr FROM sets)""")  # noqa: S608


# ---- stock -------------------------------------------------------------------------------------
def stock(con: Con, start: date, export: date, n_items: int, horizon: int) -> None:
    con.execute(f"""
        CREATE TABLE stk AS
        WITH snaps AS (SELECT min(d) AS snapshot_on FROM cal
                       WHERE wd AND d BETWEEN DATE '{start}' AND DATE '{export}'
                       GROUP BY year(d), month(d))
        SELECT s.snapshot_on, c.item, '1' AS warehouse, s.snapshot_on + h.k::INT AS day,
               ri('oh', c.item || s.snapshot_on, 0, 500)::DOUBLE AS on_hand, 0.0 AS safety_stock,
               'reconstructed' AS source
        FROM snaps s, (SELECT item FROM comp ORDER BY i LIMIT {n_items}) c,
             range({horizon}) h(k)""")  # noqa: S608
