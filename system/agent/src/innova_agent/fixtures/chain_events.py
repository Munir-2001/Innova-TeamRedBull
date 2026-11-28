"""Named cases and delay events for the synthetic chain (see `chain_world`).

Each case is recorded in `World.cases` with the keys a test needs; the cases go to the truth
folder, never into the contract package. Delay events follow the silver `delay_events` columns
(`docs/reference/data-contract.md` Part A). End-state fields (receipts, `actual_minus_new_date`)
agree with the announced dates, so the backtest can score them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, cast

from innova_agent.fixtures.catalog import INTERMEDIARY_ACCOUNT
from innova_agent.fixtures.chain_tables import RISK_PREDICTED_P, is_open_on
from innova_agent.fixtures.chain_world import PoKey, PoLine, World, working_day_on_or_before
from steps.shared.workdays import add_working_days

if TYPE_CHECKING:
    from innova_agent.fixtures.chain_world import _Builder

Row = dict[str, object]
TRANSIT_DAYS = 5  # ship date → arrival
WINDOW_DAYS = (7, 45)  # case lines: original date between anchor + 7 and anchor + 45 days
BACKGROUND_EVENTS = 40
LATE_DAYS = 7  # dictionary: late = received more than 7 days after the reference date
RISK_WINDOW_DAYS = 60  # risk_predicted: original date within this many days after the anchor
RISK_WINDOW_RELAXED_DAYS = 120  # fallback when no line fits the narrow window
NO_STOCK_CASES = ("forwarder_eta", "ship_date", "risk_predicted", "bom_version", "unit_mismatch")
"""Named cases whose delayed items get zero free stock (`_stock`)."""


def add_cases_and_events(b: _Builder) -> World:
    w = b.w
    b.production()
    _fan_out(b)
    _bom_only(b)
    fan = {c for c in w.items if c.startswith("F9")}
    b.supply(skip=fan)
    _fan_po(b)
    plan = _pick_cases(b)
    b.receipts({key: rec for key, (rec, _e) in plan.items()})
    by_key = {line.key: line for line in w.po_lines}
    email = 90000
    for key, (_rec, spec) in sorted(plan.items(), key=lambda kv: (str(kv[1][1]["email"]), kv[0])):
        email = int(str(spec["email"]))
        w.events.append(event_row(by_key[key], spec))
    _background_events(b, email + 1, set(plan))
    b.duplicate_bom_child()
    _risk_predicted(b)
    _stock(b)
    w.events.sort(key=lambda e: (str(e["sent_date"]), str(e["email_id"]), int(str(e["line_no"]))))
    return w


# ------------------------------------------------------------------- fan-out case
def _fan_out(b: _Builder) -> None:
    w, anchor = b.w, b.cfg.anchor
    created = add_working_days(anchor, -5)
    orders, lines = [], []
    for i, customer in enumerate(w.customers[:4]):
        start = add_working_days(anchor, 8 + 2 * i)
        due = add_working_days(start, 5)
        cl = b.customer_line(
            f"FP{7100 + i:04d}AA",
            float(4 + i),
            add_working_days(anchor, -10),
            add_working_days(due, 4),
            add_working_days(due, 4),
            customer=customer,
        )
        order = b.prod_order(cl.item, cl.qty, cl, due=due, created=created)
        orders.append(order.key)
        lines.append(cl.key)
    w.cases["fan_out"] = {
        "supplier": b.buyers[0].account,
        "components": sorted(c for c in w.items if c.startswith("F9")),
        "production_orders": orders,
        "customer_lines": lines,
        "customers": list(w.customers[:4]),
    }


def _fan_po(b: _Builder) -> None:
    w = b.w
    fan = sorted(c for c in w.items if c.startswith("F9"))
    rows = []
    for comp in fan:
        ds = [d for d in w.demands if d.component == comp]
        need = min(d.d_needed for d in ds)
        rows.append(
            (comp, working_day_on_or_before(need - timedelta(days=2)), sum(d.qty for d in ds), ds)
        )
    d_order = working_day_on_or_before(b.cfg.anchor - timedelta(days=20))
    po = b.purchase_order(b.buyers[0].account, d_order, rows)
    w.cases["fan_out"]["po_lines"] = [line.key for line in po]


def _bom_only(b: _Builder) -> None:
    """A customer line known at the anchor whose production order is created later."""
    anchor = b.cfg.anchor
    req = add_working_days(anchor, 30)
    cl = b.customer_line("PD0812AA", 6.0, add_working_days(anchor, -10), req, req)
    order = b.prod_order(cl.item, cl.qty, cl)
    b.w.cases["bom_only"] = {
        "customer_line": cl.key,
        "production_order": order.key,
        "production_created": order.d_order.isoformat(),
    }


# ------------------------------------------------------------------- case lines
def _open_in_window(b: _Builder, used: set[PoKey]) -> list[PoLine]:
    anchor = b.cfg.anchor
    lo, hi = (anchor + timedelta(days=d) for d in WINDOW_DAYS)
    return [
        line
        for line in b.w.po_lines
        if line.d_order <= anchor
        and lo <= line.d_original <= hi
        and line.key not in used
        and not line.item.startswith("F9")
    ]


def _spec(email: int, **kw: object) -> Row:
    return {"email": email, **kw}


def _pick_cases(b: _Builder) -> dict[PoKey, tuple[tuple[tuple[date, float], ...], Row]]:
    """Choose the PO lines for every named event; returns fixed receipts and event specs."""
    w, anchor = b.w, b.cfg.anchor
    plan: dict[PoKey, tuple[tuple[tuple[date, float], ...], Row]] = {}
    sent = [add_working_days(anchor, k) for k in range(6)]

    def delayed(line: PoLine, days: int) -> date:
        return working_day_on_or_before(line.d_original + timedelta(days=days))

    def take(name: str, line: PoLine, spec: Row, receipts: tuple[tuple[date, float], ...]) -> None:
        plan[line.key] = (receipts, spec)
        w.cases.setdefault(name, {})["po_line"] = line.key
        w.cases[name]["email_id"] = str(spec["email"])
        w.cases[name]["item"] = line.item

    fan_lines = cast("list[PoKey]", w.cases["fan_out"]["po_lines"])
    by_key = {line.key: line for line in w.po_lines}
    for i, key in enumerate(fan_lines):
        line = by_key[key]
        new = delayed(line, 15)
        plan[key] = (
            ((add_working_days(new, 1), line.qty),),
            _spec(
                90001,
                line_no=i + 1,
                sent=sent[0],
                event_type="delay_notice",
                new_date=new,
                reason="production_capacity",
            ),
        )
    w.cases["fan_out"]["email_id"] = "90001"

    used: set[PoKey] = set(plan)
    p0_comps = [c for c, _q in b.explode("PD0812AA", 1.0, anchor)]
    candidates = _open_in_window(b, used)
    by_item: dict[str, list[PoLine]] = {}
    for line in candidates:
        by_item.setdefault(line.item, []).append(line)

    y = _first(
        (c for c in p0_comps if c in by_item), "open PO line for a PD0812AA part", b.cfg.seed
    )
    x, z = [c for c in sorted(by_item) if c not in p0_comps][:2]
    two = max((c for c in sorted(by_item) if c not in {x, z, y}), key=lambda c: len(by_item[c]))
    email = 90002
    for name, comp, days in (
        ("stock_short", y, 35),
        ("stock_covered", x, 12),
        ("stock_unknown", z, 12),
    ):
        line = by_item[comp][0]
        new = delayed(line, days)
        take(
            name,
            line,
            _spec(
                email,
                sent=sent[1],
                event_type="new_delivery_date",
                new_date=new,
                old_date=line.d_original,
            ),
            ((add_working_days(new, 1), line.qty),),
        )
        email += 1
    w.cases["stock_short"]["in_bom_of"] = "PD0812AA"
    if len(by_item[two]) < 2:
        raise RuntimeError("no component with two open PO lines in the window")
    first, second = sorted(by_item[two], key=lambda ln: ln.d_original)[:2]
    new = working_day_on_or_before(max(second.d_original, first.d_original) + timedelta(days=14))
    take(
        "two_pos_one_item",
        first,
        _spec(email, sent=sent[1], event_type="delay_notice", new_date=new),
        ((add_working_days(new, 1), first.qty),),
    )
    w.cases["two_pos_one_item"]["other_po_line"] = second.key
    email += 1
    used = set(plan) | {second.key}
    rest = [ln for ln in _open_in_window(b, used) if ln.item not in {x, y, z, two}]
    _event_cases(b, rest, plan, sent, email)
    return plan


def _event_cases(
    b: _Builder,
    rest: list[PoLine],
    plan: dict[PoKey, tuple[tuple[tuple[date, float], ...], Row]],
    sent: list[date],
    email: int,
) -> None:
    w = b.w
    via_agent = {s.account for s in b.buyers if s.via_agent}
    taken: set[PoKey] = set()

    def pick(cond: Callable[[PoLine], bool]) -> PoLine:
        line = _first(
            (ln for ln in rest if ln.key not in taken and cond(ln)), "case line", b.cfg.seed
        )
        taken.add(line.key)
        return line

    def record(name: str, line: PoLine, spec: Row, rec: tuple[tuple[date, float], ...]) -> None:
        plan[line.key] = (rec, spec)
        w.cases[name] = {"po_line": line.key, "email_id": str(spec["email"]), "item": line.item}

    line = pick(lambda ln: ln.qty >= 10)
    now_q = float(int(line.qty * 0.4))
    later = working_day_on_or_before(line.d_original + timedelta(days=20))
    record(
        "partial_split",
        line,
        _spec(
            email,
            sent=sent[2],
            event_type="partial_delivery",
            new_date=later,
            split=(now_q, line.d_original, line.qty - now_q, later),
        ),
        ((line.d_original, now_q), (add_working_days(later, 1), line.qty - now_q)),
    )
    line = pick(lambda ln: ln.supplier in via_agent)
    eta = working_day_on_or_before(line.d_original + timedelta(days=12))
    record(
        "forwarder_eta",
        line,
        _spec(
            email + 1,
            sent=sent[2],
            event_type="shipping_notice",
            new_date=eta,
            sender_role="forwarder",
            tag=INTERMEDIARY_ACCOUNT[-4:],
            reason="logistics",
        ),
        ((eta, line.qty),),
    )
    line = pick(lambda ln: True)
    ship = working_day_on_or_before(line.d_original + timedelta(days=6))
    record(
        "ship_date",
        line,
        _spec(
            email + 2, sent=sent[3], event_type="new_delivery_date", new_date=ship, date_kind="ship"
        ),
        ((add_working_days(ship, TRANSIT_DAYS), line.qty),),
    )
    line = pick(lambda ln: True)
    record(
        "medium_confidence",
        line,
        _spec(
            email + 3,
            sent=sent[3],
            event_type="delay_notice",
            new_date=working_day_on_or_before(line.d_original + timedelta(days=9)),
            match_level="supplier_item_multi",
            confidence="medium",
            candidates=2,
        ),
        ((working_day_on_or_before(line.d_original + timedelta(days=10)), line.qty),),
    )
    line = pick(lambda ln: True)
    record(
        "on_time_confirmation",
        line,
        _spec(
            email + 4,
            sent=sent[0],
            event_type="order_confirmation",
            new_date=line.d_original,
            affects=False,
        ),
        ((line.d_original, line.qty),),
    )
    line = pick(lambda ln: True)
    early = working_day_on_or_before(line.d_original - timedelta(days=4))
    record(
        "anticipation",
        line,
        _spec(email + 5, sent=sent[0], event_type="anticipation", new_date=early, affects=False),
        ((early, line.qty),),
    )
    _order_level(b, rest, taken, plan, sent, email + 6)


def _order_level(
    b: _Builder,
    rest: list[PoLine],
    taken: set[PoKey],
    plan: dict[PoKey, tuple[tuple[tuple[date, float], ...], Row]],
    sent: list[date],
    email: int,
) -> None:
    by_po: dict[tuple[str, str, str], list[PoLine]] = {}
    for ln in rest:
        if ln.key not in taken:
            by_po.setdefault(ln.key[:3], []).append(ln)
    found = [v for _k, v in sorted(by_po.items()) if 2 <= len(v) <= 3]
    lines = found[0] if found else _dedicated_po(b)
    new = working_day_on_or_before(max(ln.d_original for ln in lines) + timedelta(days=10))
    for ln in lines:
        plan[ln.key] = (
            ((add_working_days(new, 1), ln.qty),),
            _spec(
                email,
                sent=sent[4],
                event_type="delay_notice",
                new_date=new,
                scope="order",
                match_level="order_level_rule",
                item_present=False,
            ),
        )
    b.w.cases["order_level"] = {"po_lines": [ln.key for ln in lines], "email_id": str(email)}


def _dedicated_po(b: _Builder) -> list[PoLine]:
    """Fallback when no open PO fits: a two-line PO of one supplier, open at the anchor."""
    by_sup: dict[str, list[str]] = {}
    for item in sorted(b.w.items.values(), key=lambda i: i.code):
        if item.kind == "component" and item.supplier and not item.code.startswith("F9"):
            by_sup.setdefault(item.supplier, []).append(item.code)
    sup, comps = next((s, c) for s, c in sorted(by_sup.items()) if len(c) >= 2)
    due = add_working_days(b.cfg.anchor, 15)
    d_order = working_day_on_or_before(b.cfg.anchor - timedelta(days=20))
    return b.purchase_order(sup, d_order, [(c, due, 10.0, []) for c in comps[:2]])


def _first[T](items: Iterable[T], what: str, seed: int) -> T:
    for item in items:
        return item
    raise RuntimeError(f"synthetic chain (seed {seed}): no {what}")


# ------------------------------------------------------------------- event rows
def event_row(line: PoLine, spec: Row) -> Row:
    new = spec["new_date"]
    assert isinstance(new, date)
    sent = spec["sent"]
    assert isinstance(sent, date)
    split = spec.get("split")
    received = (
        line.receipts[-1][0]
        if line.receipts and sum(q for _d, q in line.receipts) >= line.qty
        else None
    )
    item = line.item if spec.get("item_present", True) else None
    qty_now, date_now, qty_later, date_later = split if isinstance(split, tuple) else (None,) * 4
    return {
        "email_id": str(spec["email"]),
        "line_no": int(str(spec.get("line_no", 1))),
        "sent_date": sent,
        "event_type": spec["event_type"],
        "selection_reason": "change_of_plan",
        "sender_role": spec.get("sender_role", "supplier"),
        "reason_category": spec.get("reason", "none"),
        "affects_delivery": spec.get("affects", True),
        "supplier_tag": str(spec.get("tag", line.supplier[-4:])),
        "order_number_raw": f"{line.key[0][2:]}/{int(line.key[2]):05d}",
        "order_number": f"{line.key[0][2:]}/{int(line.key[2]):05d}",
        "order_n": int(line.key[2]),
        "order_years": line.key[0],
        "item": item,
        "supplier_item_code": None,
        "quantity": line.qty if item else None,
        "unit": "pz" if item else None,
        "qty_status": "in_text" if item else "none",
        "old_date": spec.get("old_date"),
        "new_date_model": new,
        "new_date": new,
        "date_status": "explicit",
        "new_date_weekend": new.weekday() >= 5,
        "date_kind": spec.get("date_kind", "arrival"),
        "qty_now": qty_now,
        "date_now": date_now,
        "qty_later": qty_later,
        "date_later": date_later,
        "split_status": "split" if split else "none",
        "item_raw": item,
        "item_fix": None,
        "event_scope": spec.get("scope", "line"),
        "a": line.key[0],
        "s": line.key[1],
        "n": line.key[2],
        "r": line.key[3],
        "po_supplier": line.supplier,
        "po_qty": line.qty,
        "d_order": line.d_order,
        "d_original": line.d_original,
        "d_received": received,
        "n_candidates": int(str(spec.get("candidates", 1))),
        "po_after_email": False,
        "match_level": spec.get("match_level", "rule_link"),
        "match_confidence": spec.get("confidence", "high"),
        "slip_days_vs_original": (new - line.d_original).days,
        "actual_minus_new_date": (received - new).days if received else None,
        "qty_above_po": False,
        "qty_scope": "line" if item else "order_line",
        "qty_used": line.qty,
    }


def _background_events(b: _Builder, email: int, skip: set[PoKey]) -> None:
    """Supplier messages spread over the year, for the backtest.

    Delay notices on lines that arrived late, with an imperfect announced date (the real
    announced date is within 7 days of the receipt ~70% of the time), plus on-time
    confirmations on lines that arrived on time, so the sample is not only late lines.
    """
    rng, w = b.rng, b.w
    received = [
        ln
        for ln in w.po_lines
        if ln.key not in skip and ln.receipts and not ln.item.startswith("F9")
    ]
    late = [ln for ln in received if (ln.receipts[-1][0] - ln.d_original).days > LATE_DAYS]
    on_time = [ln for ln in received if (ln.receipts[-1][0] - ln.d_original).days <= LATE_DAYS]
    picked = [(ln, True) for ln in rng.sample(late, min(BACKGROUND_EVENTS, len(late)))]
    picked += [(ln, False) for ln in rng.sample(on_time, min(BACKGROUND_EVENTS // 4, len(on_time)))]
    for i, (line, is_late) in enumerate(picked):
        sent = working_day_on_or_before(line.d_original - timedelta(days=rng.randint(0, 6)))
        if sent < line.d_order:
            continue
        if is_late:
            noise = rng.randint(-12, 4)
            new = working_day_on_or_before(line.receipts[-1][0] + timedelta(days=noise))
            kind = rng.choice(("delay_notice", "new_delivery_date"))
        else:
            new, kind = line.d_original, "order_confirmation"
        w.events.append(
            event_row(
                line,
                _spec(
                    email + i,
                    sent=sent,
                    event_type=kind,
                    new_date=max(new, sent),
                    old_date=line.d_original,
                    reason=rng.choice(("none", "production_capacity")) if is_late else "none",
                    affects=is_late,
                ),
            )
        )


# ------------------------------------------------------------------- risk
def _risk_predicted(b: _Builder) -> None:
    """A PO line with no delay email that the risk model flags at the anchor Monday (#3, #11).

    Open at the anchor, feeding at least one demand, due within `RISK_WINDOW_DAYS` after it
    (relaxed to `RISK_WINDOW_RELAXED_DAYS` when no line fits). Picked by sorted key, without
    the shared rng, so the rest of the world is unchanged; `chain_tables.risk_rows` forces its
    score at the anchor.
    """
    w, anchor = b.w, b.cfg.anchor
    with_events = {(str(e["a"]), str(e["s"]), str(e["n"]), str(e["r"])) for e in w.events}
    supplying = set(w.supplied_by.values())

    def eligible(window: int) -> list[PoLine]:
        return [
            ln
            for ln in sorted(w.po_lines, key=lambda x: x.key)
            if ln.key not in with_events
            and ln.key in supplying
            and is_open_on(ln, anchor)
            and anchor <= ln.d_original <= anchor + timedelta(days=window)
        ]

    lines = eligible(RISK_WINDOW_DAYS) or eligible(RISK_WINDOW_RELAXED_DAYS)
    line = _first(iter(lines), "open PO line without a delay email for risk_predicted", b.cfg.seed)
    a, s, n, r = line.key
    w.cases["risk_predicted"] = {
        "a": a,
        "s": s,
        "n": n,
        "r": r,
        "as_of": anchor,
        "p_late": RISK_PREDICTED_P,
        "item": line.item,
    }


# ------------------------------------------------------------------- stock
def _stock(b: _Builder) -> None:
    """Free stock per item at the anchor: 0 (short), plenty (covered), half, or unknown (None)."""
    w, rng = b.w, b.rng
    monthly: dict[str, float] = {}
    for d in w.demands:
        monthly[d.component] = monthly.get(d.component, 0.0) + d.qty / 12
    fixed: dict[str, float | None] = {c: 0.0 for c in w.items if c.startswith("F9")}
    fixed[str(w.cases["stock_short"]["item"])] = 0.0
    fixed[str(w.cases["stock_unknown"]["item"])] = None
    fixed[str(w.cases["two_pos_one_item"]["item"])] = 0.0
    cov = str(w.cases["stock_covered"]["item"])
    fixed[cov] = round(sum(d.qty for d in w.demands if d.component == cov) + 10.0)
    for item in sorted(c for c, i in w.items.items() if i.kind == "component"):
        if item in fixed:
            w.stock[item] = fixed[item]
            continue
        kind = rng.choices(("covered", "short", "half", "unknown"), (4, 2, 2, 2))[0]
        base = monthly.get(item, 1.0)
        w.stock[item] = {"covered": round(base * 3), "short": 0.0, "half": round(base * 0.5)}.get(
            kind
        )
    # After the draw, so the other items' random stock stays the same: these cases test
    # something other than stock and must still hit customers with stock on (the eval cases).
    for name in NO_STOCK_CASES:
        for key in ("item", "until", "from"):
            if isinstance(w.cases[name].get(key), str):
                w.stock[str(w.cases[name][key])] = 0.0
