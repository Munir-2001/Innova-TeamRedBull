"""Renders the synthetic chain (`chain_world`) as the contract tables (`contract.schema`).

End-state columns are computed at the export date, exactly like the real export. Cyberplan and
BOM tables are text with the real formats (`YYYY-MM-DD HH:MM:SS.000`, `4.0000`, literal NULL).
"""

import random
import statistics
from datetime import date, timedelta

from innova_agent.fixtures.chain_world import Demand, PoKey, PoLine, World, code
from steps.s01_email_in.mail_store import email_id_for
from steps.shared.contract import schema as cs
from steps.shared.workdays import add_working_days, is_working_day

Row = dict[str, object]
SHIP_AFTER_COMPLETION_WD = 2
STOCK_HORIZON_DAYS = 35
APPROVERS = ("128", "154", "145", "0")
LATE_DAYS = 7  # late = received more than 7 days after d_original (what p_late predicts)
RISK_BASE, RISK_LATE_RATE_W, RISK_LATE_END_W, RISK_NOISE = 0.10, 0.55, 0.25, 0.08
RISK_P_MIN, RISK_P_MAX = 0.01, 0.99
RISK_SLIP_DAYS = 14.0  # expected_slip_days = p_late × this (median ~4 at mean p ~0.28, as silver)
RISK_HONEST_NOISE = 0.05  # the honest set differs from the in-sample set by this much noise
RISK_MODEL_VERSION = "risk_v2_synthetic"
RISK_HONEST_SET, RISK_IN_SAMPLE_SET = "tuned_train_only", "v2_final_in_sample"
RISK_DEFAULT_LATE_RATE = 0.2
RISK_REASONS = (
    "supplier_late_rate_180",
    "lead_time_gap",
    "item_late_history",
    "open_qty_share",
    "order_age",
    "supplier_reslip_p80",
)
RISK_TOP_REASONS = 3
RISK_PREDICTED_P = 0.85  # the `risk_predicted` case at the anchor Monday


def ts(day: date) -> str:
    return f"{day.isoformat()} 00:00:00.000"


def _days(later: date | None, earlier: date | None) -> int | None:
    return None if later is None or earlier is None else (later - earlier).days


def _late(days: int | None) -> bool | None:
    return None if days is None else days > 7


def received_on(line: PoLine) -> date | None:
    """Last receipt date once the full quantity is in (end state)."""
    if not line.receipts or sum(q for _d, q in line.receipts) < line.qty:
        return None
    return line.receipts[-1][0]


def po_line_rows(w: World) -> list[Row]:
    rows: list[Row] = []
    for line in w.po_lines:
        a, s, n, r = line.key
        rec = received_on(line)
        qty_rec = sum(q for _d, q in line.receipts)
        due = rec or line.d_original
        rows.append(
            {
                "order_code": code("O", a, n, r),
                "a": a,
                "s": s,
                "n": n,
                "r": r,
                "supplier": line.supplier,
                "supplier_group": line.supplier[:4],
                "item": line.item,
                "warehouse": "1",
                "qty": line.qty,
                "price": 1.0,
                "line_value": line.qty,
                "closed_flag": "S" if rec else "C",
                "d_order": line.d_order,
                "d_original": line.d_original,
                "d_due": due,
                "d_first_receipt": line.receipts[0][0] if line.receipts else None,
                "d_received": rec,
                "n_receipts": len(line.receipts) or None,
                "qty_received": qty_rec or None,
                "lt_planned_days": _days(line.d_original, line.d_order),
                "lt_actual_days": _days(rec, line.d_order),
                "days_late_vs_original": _days(rec, line.d_original),
                "days_late_vs_due": _days(rec, due),
                "received": rec is not None,
                "late_vs_original": _late(_days(rec, line.d_original)),
                "late_vs_due": _late(_days(rec, due)),
                "date_changed": due != line.d_original,
                "date_pushed_out": due > line.d_original,
                "days_moved": (due - line.d_original).days,
                "partial_delivery": len(line.receipts) > 1,
                "short_quantity": None if rec is None else qty_rec < line.qty,
            }
        )
    return rows


def completions(w: World) -> dict[PoKey, date | None]:
    """Production order completed at max(due, last supply receipt + 1 wd); None if not yet."""
    lines = {line.key: line for line in w.po_lines}
    by_order: dict[PoKey, list[Demand]] = {}
    for d in w.demands:
        by_order.setdefault(d.prod, []).append(d)
    out: dict[PoKey, date | None] = {}
    for order in w.prod_orders:
        arrivals = [
            received_on(lines[w.supplied_by[(d.prod, d.seq)]])
            for d in by_order.get(order.key, [])
            if (d.prod, d.seq) in w.supplied_by
        ]
        if any(a is None for a in arrivals):
            out[order.key] = None
            continue
        last = max((a for a in arrivals if a), default=None)
        done = max(order.due, add_working_days(last, 1)) if last else order.due
        out[order.key] = done if done <= w.cfg.export_date else None
    return out


def production_rows(w: World, done: dict[PoKey, date | None]) -> list[Row]:
    rows: list[Row] = []
    for o in w.prod_orders:
        a, s, n, r = o.key
        comp = done[o.key]
        late = _days(comp, o.due)
        rows.append(
            {
                "order_code": code("H", a, n, r),
                "a": a,
                "s": s,
                "n": n,
                "r": r,
                "account": o.account,
                "subcontracted": o.subcontracted,
                "item": o.item,
                "warehouse": "1",
                "qty": o.qty,
                "closed_flag": "S" if comp else "C",
                "d_order": o.d_order,
                "d_plan_start": o.d_order,
                "d_plan_end": o.d_order,
                "d_original": o.due,
                "d_due": comp or o.due,
                "d_first_receipt": comp,
                "d_completed": comp,
                "qty_produced": o.qty if comp else None,
                "days_late_vs_original": late,
                "days_late_vs_due": 0 if comp else None,
                "late_vs_original": _late(late),
                "date_changed": comp is not None and comp != o.due,
            }
        )
    return rows


def component_rows(w: World) -> list[Row]:
    lines = {line.key: line for line in w.po_lines}
    orders = {o.key: o for o in w.prod_orders}
    rows: list[Row] = []
    for d in w.demands:
        o = orders[d.prod]
        sup = w.supplied_by.get((d.prod, d.seq))
        arrived = received_on(lines[sup]) if sup else None
        issued = max(d.d_needed, arrived) if arrived else None
        a, s, n, _r = o.key
        rows.append(
            {
                "a": a,
                "s": s,
                "n": n,
                "r": str(100 + 10 * d.seq),
                "production_order": o.header,
                "component": d.component,
                "qty_required": d.qty,
                "d_needed": d.d_needed,
                "d_first_issue": issued,
                "d_issued": issued,
                "qty_issued": d.qty if issued else None,
                "days_issue_vs_needed": _days(issued, d.d_needed),
            }
        )
    return rows


def customer_rows(w: World, done: dict[PoKey, date | None]) -> list[Row]:
    by_cl = {o.customer_line: o for o in w.prod_orders if o.customer_line}
    rows: list[Row] = []
    for cl in w.customer_lines:
        a, s, n, r = cl.key
        order = by_cl.get(cl.key)
        comp = done.get(order.key) if order else None
        shipped = add_working_days(comp, SHIP_AFTER_COMPLETION_WD) if comp else None
        shipped = shipped if shipped and shipped <= w.cfg.export_date else None
        original = cl.confirmed or cl.requested
        due = shipped or original
        rows.append(
            {
                "order_code": code("R", a, n, r),
                "a": a,
                "s": s,
                "n": n,
                "r": r,
                "customer": cl.customer,
                "item": cl.item,
                "warehouse": "1",
                "qty": cl.qty,
                "price": 1.0,
                "line_value": cl.qty,
                "closed_flag": "S" if shipped else "C",
                "d_order": cl.d_order,
                "d_requested": cl.requested,
                "d_confirmed": cl.confirmed,
                "d_original": original,
                "d_due": due,
                "d_first_shipment": shipped,
                "d_shipped": shipped,
                "n_shipments": 1 if shipped else None,
                "qty_shipped": cl.qty if shipped else None,
                "days_late_vs_requested": _days(shipped, cl.requested),
                "days_late_vs_confirmed": _days(shipped, cl.confirmed),
                "days_late_vs_original": _days(shipped, original),
                "days_late_vs_due": _days(shipped, due),
                "confirmed_minus_requested": _days(cl.confirmed, cl.requested),
                "shipped": shipped is not None,
                "late_vs_requested": _late(_days(shipped, cl.requested)),
                "late_vs_confirmed": _late(_days(shipped, cl.confirmed)),
                "date_changed": due != original,
                "date_pushed_out": due > original,
                "partial_delivery": False,
            }
        )
    return rows


def prod_to_customer_rows(w: World) -> list[Row]:
    out: list[Row] = [
        {
            "a": o.key[0],
            "s": o.key[1],
            "n": o.key[2],
            "r": o.key[3],
            "ic_type": "R",
            "ic_a": o.customer_line[0],
            "ic_n": o.customer_line[2],
            "ic_r": o.customer_line[3],
        }
        for o in w.prod_orders
        if o.customer_line
    ]
    return out


def leadtime_rows(w: World) -> list[Row]:
    groups: dict[tuple[str, str], list[PoLine]] = {}
    for line in w.po_lines:
        if received_on(line):
            groups.setdefault((line.supplier, line.item), []).append(line)
    rows: list[Row] = []
    for (sup, item), lines in sorted(groups.items()):
        if len(lines) < 3:
            continue
        planned = [float((ln.d_original - ln.d_order).days) for ln in lines]
        actual = sorted(float(((received_on(ln) or ln.d_order) - ln.d_order).days) for ln in lines)
        p80 = actual[min(len(actual) - 1, round(0.8 * (len(actual) - 1)))]
        late = sum(
            1 for ln in lines if ((received_on(ln) or ln.d_original) - ln.d_original).days > 7
        )
        rows.append(
            {
                "supplier": sup,
                "item": item,
                "received_lines": len(lines),
                "median_lt_planned": statistics.median(planned),
                "median_lt_actual": statistics.median(actual),
                "p80_lt_actual": p80,
                "lt_gap_days": statistics.median(actual) - statistics.median(planned),
                "pct_late": round(100.0 * late / len(lines), 1),
            }
        )
    return rows


def pegging_rows(w: World) -> list[Row]:
    """Cyberplan ORDER_NEW_HIS; one row deliberately pegs a different customer line."""
    codes = {cl.key: code("R", cl.key[0], cl.key[2], cl.key[3]) for cl in w.customer_lines}
    rows: list[Row] = []
    with_customer = [o for o in w.prod_orders if o.customer_line]
    odd = with_customer[10].key
    for i, o in enumerate(w.prod_orders, start=1):
        corder = "NULL" if o.customer_line is None else codes[o.customer_line]
        if o.key == odd:
            corder = codes[with_customer[11].customer_line or o.key]
        rows.append(
            {
                "ID": str(i),
                "ERPDOC": o.header,
                "CORDER": corder,
                "ITEM_CODE": o.item,
                "M_B": "M",
                "QTY": f"{o.qty:.4f}",
                "STDATE": ts(o.start),
                "DUEDATE": ts(o.due),
                "EXPDATE": ts(o.d_order),
            }
        )
    w.cases["pegging_disagrees"] = {"production_order": odd}
    return rows


def moves_rows(w: World, done: dict[PoKey, date | None]) -> list[Row]:
    codes = {cl.key: code("R", cl.key[0], cl.key[2], cl.key[3]) for cl in w.customer_lines}
    rows: list[Row] = []
    for o in w.prod_orders:
        comp = done[o.key]
        if comp is None or comp <= o.due:
            continue
        exp = max(o.d_order, comp - timedelta(days=5))
        rows.append(
            {
                "ID": str(len(rows) + 1),
                "CODE": code("H", o.key[0], o.key[2], o.key[3]),
                "CORDER": codes[o.customer_line] if o.customer_line else "NULL",
                "ITEM_CODE": o.item,
                "QTY": f"{o.qty:.4f}",
                "STDATE": ts(o.start),
                "DUEDATE": ts(comp),
                "EXPDATE": ts(exp),
            }
        )
    return rows


# Product family (ar_famprod) of the produced items and the T2 terms per family (#7). Fan
# products FC, kits and the sub-assembly KT (no time_terms row: T2 falls back to 0), the other
# products HP, except two slower families. Bought components have no family. Assigned by code,
# without the rng, so every other table is unchanged.
FAMILY_FAN, FAMILY_KIT, FAMILY_MAIN = "FC", "KT", "HP"
FAMILY_SLOW = {"PD0816AA": "AH", "PD0832AA": "AH", "PD0824AA": "CH"}
TIME_TERMS = (  # family, t2 median, t2 p80, links measured: mostly 2 / 8, two slower families
    ("HP", 2.0, 8.0, 1840),
    ("FC", 2.0, 8.0, 610),
    ("AH", 5.0, 14.0, 220),
    ("CH", 11.0, 32.0, 64),
)


def item_family(code_: str, kind: str) -> str | None:
    if kind == "component":
        return None
    if kind in ("kit", "sub"):
        return FAMILY_KIT
    if code_.startswith("FP"):
        return FAMILY_FAN
    return FAMILY_SLOW.get(code_, FAMILY_MAIN)


def time_terms_rows() -> list[Row]:
    return [
        {"family": f, "t2_median_days": med, "t2_p80_days": p80, "n_links": n}
        for f, med, p80, n in TIME_TERMS
    ]


EMAIL_BODY_TEMPLATE = (
    "Buongiorno,\nvi informiamo che la consegna dell'ordine {order} (articolo {item}) "
    "è prevista per il {day}.\nCi scusiamo per il disagio.\nCordiali saluti\nUfficio vendite"
)


def email_body_rows(w: World) -> list[Row]:
    """A short fake text per email of the delay events (the first line of each email)."""
    first: dict[str, Row] = {}
    for event in w.events:
        first.setdefault(str(event["email_id"]), event)
    rows: list[Row] = []
    for email_id, e in sorted(first.items()):
        new_date = e.get("new_date")
        day = new_date.strftime("%d/%m/%Y") if isinstance(new_date, date) else "?"
        order = e.get("order_number") or e.get("order_number_raw") or "?"
        body = EMAIL_BODY_TEMPLATE.format(order=order, item=e.get("item") or "?", day=day)
        rows.append({"email_id": email_id, "body": body})
    return rows


def email_id_rows(w: World) -> list[Row]:
    """The message key of each email of the delay events (contract B17), from an invented
    Message-ID."""
    emails = sorted({str(e["email_id"]) for e in w.events})
    return [{"email_id": e, "message_key": email_id_for(f"<{e}@redacted.invalid>")} for e in emails]


def item_rows(w: World) -> list[Row]:
    rows: list[Row] = []
    for i, item in enumerate(sorted(w.items.values(), key=lambda x: x.code)):
        bought = item.kind == "component"
        rows.append(
            {
                "ar_codart": item.code,
                "ar_coddb": item.bom or "NULL",
                "ar_tipo": "0",
                "ar_makebuy": "B" if bought else "M",
                "ar_forn": item.supplier or "0",
                "ar_forn2": "0",
                "ar_codappr": APPROVERS[i % len(APPROVERS)],
                "ar_unmis": item.unit,
                "ar_famprod": item_family(item.code, item.kind),
            }
        )
    return rows


def bom_rows(w: World) -> tuple[list[Row], list[Row]]:
    headers: list[Row] = [
        {"db_coddb": b, "db_fantasma": k, "db_verscorr": "000"}
        for b, k in sorted(w.bom_kind.items())
    ]
    riga: dict[str, int] = {}
    lines: list[Row] = []
    for ln in w.bom_lines:
        riga[ln.bom] = riga.get(ln.bom, 0) + 1
        lines.append(
            {
                "md_coddb": ln.bom,
                "md_riga": str(riga[ln.bom]),
                "md_codfigli": ln.child,
                "md_quant": f"{ln.qty:.9f}",
                "md_unmis": ln.unit,
                "md_sfrido": "0.000000000",
                "md_dtinval": ts(ln.valid_from),
                "md_dtfival": ts(ln.valid_to),
                "md_ritardo": "0",
            }
        )
    return headers, lines


def snapshot_days(w: World) -> list[date]:
    """First working day of each month, plus the Friday before the anchor."""
    days = []
    for month in range(1, 13):
        day = date(w.cfg.start.year, month, 1)
        while not is_working_day(day):
            day += timedelta(days=1)
        days.append(day)
    return sorted({*days, w.cfg.anchor - timedelta(days=3)})


def stock_rows(w: World) -> list[Row]:
    rows: list[Row] = []
    for snap in snapshot_days(w):
        for item, on_hand in sorted(w.stock.items()):
            if on_hand is None:
                continue
            rows.extend(
                {
                    "snapshot_on": snap,
                    "item": item,
                    "warehouse": "1",
                    "day": snap + timedelta(days=k),
                    "on_hand": on_hand,
                    "safety_stock": 0.0,
                    "source": "reconstructed",
                }
                for k in range(STOCK_HORIZON_DAYS)
            )
    return rows


def mondays(w: World) -> list[date]:
    """Every Monday from the first on or after `start` to the export date (silver scores weekly)."""
    first = w.cfg.start + timedelta(days=(7 - w.cfg.start.weekday()) % 7)
    out = []
    day = first
    while day <= w.cfg.export_date:
        out.append(day)
        day += timedelta(days=7)
    return out


def is_open_on(line: PoLine, day: date) -> bool:
    """Ordered by `day` and not fully received on or before it."""
    rec = received_on(line)
    return line.d_order <= day and (rec is None or rec > day)


def honest_from(w: World) -> date:
    """First day of the honest replay window: the honest set is scored from April on."""
    return date(w.cfg.start.year, 4, 1)


def risk_rows(w: World) -> list[Row]:
    """Synthetic weekly risk scores: one row per (Monday, open PO line, score set).

    A toy model with a hindsight signal (fine for synthetic data): the supplier's late rate,
    whether the line really ends up late, and noise. Each row draws from its own rng seeded by
    the world seed, the key and the date, so the world's shared rng is untouched and every other
    table stays the same. Two sets, as silver's export: `v2_final_in_sample` on every Monday and
    the honest `tuned_train_only` only from `honest_from` (Apr–Dec), with its own small noise so
    the sets differ. The `risk_predicted` case row is forced to `RISK_PREDICTED_P` in both.
    """
    late_rate = {s.account: s.late_rate for s in w.suppliers}
    case = w.cases.get("risk_predicted")
    case_key = tuple(str(case[c]) for c in cs.PO_KEY) if case else None
    honest_start = honest_from(w)
    rows: list[Row] = []
    for monday in mondays(w):
        for line in sorted(w.po_lines, key=lambda ln: ln.key):
            if not is_open_on(line, monday):
                continue
            a, s, n, r = line.key
            rng = random.Random(f"{w.cfg.seed}:{a}:{s}:{n}:{r}:{monday.isoformat()}")
            rec = received_on(line)
            late_end = 1.0 if rec is not None and (rec - line.d_original).days > LATE_DAYS else 0.0
            raw = (
                RISK_BASE
                + RISK_LATE_RATE_W * late_rate.get(line.supplier, RISK_DEFAULT_LATE_RATE)
                + RISK_LATE_END_W * late_end
                + rng.uniform(-RISK_NOISE, RISK_NOISE)
            )
            reasons = ";".join(rng.sample(RISK_REASONS, RISK_TOP_REASONS))
            forced = case is not None and line.key == case_key and monday == case["as_of"]
            sets = [(RISK_IN_SAMPLE_SET, raw)]
            if monday >= honest_start:
                rng2 = random.Random(f"{w.cfg.seed}:honest:{a}:{s}:{n}:{r}:{monday.isoformat()}")
                sets.append(
                    (RISK_HONEST_SET, raw + rng2.uniform(-RISK_HONEST_NOISE, RISK_HONEST_NOISE))
                )
            for scored_by, value in sets:
                p_late = RISK_PREDICTED_P if forced else _clip_p(value)
                rows.append(
                    {
                        "as_of": monday,
                        "a": a,
                        "s": s,
                        "n": n,
                        "r": r,
                        "p_late": p_late,
                        "expected_slip_days": round(p_late * RISK_SLIP_DAYS, 1),
                        "top_reasons": reasons,
                        "scored_by": scored_by,
                        "model_version": RISK_MODEL_VERSION,
                    }
                )
    return rows


def _clip_p(raw: float) -> float:
    return round(min(RISK_P_MAX, max(RISK_P_MIN, raw)), 3)


# supplier_profile: the catalog language ('it' domestic, 'en' abroad), 'de' for a GmbH (a known
# language that is not a draft language: the draft starts in English), and a few accounts left
# out (unknown language: the draft starts in the UI language).
PROFILE_MISSING_EVERY = 6
PROFILE_SUFFIX_LANGUAGE = (("GmbH", "de"),)


def supplier_profile_rows(w: World) -> list[Row]:
    rows: list[Row] = []
    for i, sup in enumerate(sorted(w.suppliers, key=lambda x: x.account)):
        if i % PROFILE_MISSING_EVERY == PROFILE_MISSING_EVERY - 1:
            continue
        language = next(
            (lang for suffix, lang in PROFILE_SUFFIX_LANGUAGE if sup.name.endswith(suffix)),
            sup.language,
        )
        rows.append({"supplier": sup.account, "language": language})
    return rows


def build_contract_tables(w: World) -> dict[str, list[Row]]:
    done = completions(w)
    headers, lines = bom_rows(w)
    tables = {
        cs.DELAY_EVENTS.name: list(w.events),
        cs.PO_LINES.name: po_line_rows(w),
        cs.PRODUCTION_ORDERS.name: production_rows(w, done),
        cs.PRODUCTION_COMPONENTS.name: component_rows(w),
        cs.CUSTOMER_LINES.name: customer_rows(w, done),
        cs.PROD_TO_CUSTOMER.name: prod_to_customer_rows(w),
        cs.SUPPLIER_ITEM_LEADTIMES.name: leadtime_rows(w),
        cs.MRP_PEGGING.name: pegging_rows(w),
        cs.MRP_MOVES.name: moves_rows(w, done),
        cs.ITEM_MASTER.name: item_rows(w),
        cs.BOM_HEADER.name: headers,
        cs.BOM_LINE.name: lines,
        cs.STOCK_PROJECTION.name: stock_rows(w),
        cs.RISK_SCORES.name: risk_rows(w),
        cs.SUPPLIER_PROFILE.name: supplier_profile_rows(w),
        cs.TIME_TERMS.name: time_terms_rows(),
        cs.EMAIL_BODIES.name: email_body_rows(w),
        cs.EMAIL_IDS.name: email_id_rows(w),
    }
    return tables
