"""Simulates purchase orders and the supplier email traffic around them.

This module is the simulation core: it produces internal records (`Sim`) in which every fact
carries the day it became known. `fixtures/export.py` turns them into the exact tables of
`docs/reference/data-dictionary.md`. All randomness comes from one seeded `random.Random`, so the
same seed always produces the same dataset.
"""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from innova_agent.fixtures.catalog import (
    DELAY_REASONS,
    ITEM_FAMILIES,
    SNIPPETS,
    SupplierProfile,
    build_suppliers,
)
from steps.shared.workdays import add_working_days, is_working_day

Row = dict[str, Any]
PO_SERIES = "1"
PO_NUMBER_BASE = 6000
ITEMS_PER_FAMILY = 8
MAX_LINES_PER_PO = 3
CANCEL_RATE = 0.02
PARTIAL_RATE = 0.1
SHORT_RATE = 0.03
ACK_RATE = 0.4
STATUS_CHECK_RATE = 0.5
VIA_AGENT_RATE = 0.7
QUESTION_RATE = 0.45
PROPOSAL_RATE = 0.15
ANSWER_RATE = 0.5  # share of supplier questions/proposals Innova answers by email
CLOSURES_PER_SUPPLIER = 2
FILLER_KINDS = ("price_update", "certificate")
LINK_MISS_RATE = 0.03
LLM_DATE_ERROR_RATE = 0.05
DEFAULT_START = date(2024, 10, 1)
DEFAULT_EXPORT_DATE = date(2025, 12, 31)


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 42
    n_suppliers: int = 20
    n_lines: int = 500
    n_emails: int = 2000
    start: date = DEFAULT_START
    export_date: date = DEFAULT_EXPORT_DATE


# (known_on, promised_date, source): every promise with the day Innova learned it.
PromiseHistory = list[tuple[date, date, str]]


@dataclass
class Sim:
    """Internal simulation output, consumed by `export.build_tables`."""

    cfg: GeneratorConfig
    suppliers: list[SupplierProfile]
    items: dict[str, tuple[str, str]]  # code -> (description, uom)
    lines: list[Row] = field(default_factory=list)
    emails: list[Row] = field(default_factory=list)
    allocations: list[Row] = field(default_factory=list)  # PO line -> production need
    truth_po_lines: list[Row] = field(default_factory=list)
    truth_promises: list[Row] = field(default_factory=list)


def promise_known_at(history: PromiseHistory, day: date) -> date | None:
    known = [promised for known_on, promised, _ in history if known_on <= day]
    return known[-1] if known else None


def line_key(line: Row) -> tuple[str, str, str, str]:
    return (line["a"], line["s"], line["n"], line["r"])


def po_ref(line: Row) -> str:
    """How a PO is written in emails, e.g. 25/06485."""
    return f"{line['a'][2:]}/{int(line['n']):05d}"


class _Builder:
    def __init__(self, cfg: GeneratorConfig) -> None:
        if not 1 <= cfg.n_suppliers <= 20:
            raise ValueError("n_suppliers must be between 1 and 20")
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.suppliers = build_suppliers([self.rng.random() for _ in range(80)])[: cfg.n_suppliers]
        self.items_by_supplier, items = self._build_items()
        self.sim = Sim(cfg=cfg, suppliers=self.suppliers, items=items)
        self._email_seq = 0
        self._po_seq: dict[str, int] = {}

    # -- reference data -------------------------------------------------------------------
    def _build_items(self) -> tuple[dict[str, list[str]], dict[str, tuple[str, str]]]:
        by_supplier: dict[str, list[str]] = {s.account: [] for s in self.suppliers}
        items: dict[str, tuple[str, str]] = {}
        for f_idx, (prefix, desc, uom) in enumerate(ITEM_FAMILIES):
            for i in range(ITEMS_PER_FAMILY):
                supplier = self.suppliers[(f_idx * 3 + i) % len(self.suppliers)]
                code = f"{prefix}-{1000 + f_idx * 100 + i:04d}"
                by_supplier[supplier.account].append(code)
                items[code] = (f"{desc} {i + 1}", uom)
        return by_supplier, items

    def _random_day(self, lo: date, hi: date) -> date:
        """A random Italian working day in [lo, hi] (assumes the range has one)."""
        day = lo + timedelta(days=self.rng.randint(0, max(0, (hi - lo).days)))
        if is_working_day(day):
            return day
        after = add_working_days(day, 1)
        return after if after <= hi else add_working_days(day, -1)

    # -- emails ---------------------------------------------------------------------------
    def _email(
        self,
        *,
        kind: str,
        supplier: SupplierProfile,
        day: date,
        thread: str,
        inbound: bool,
        fmt: dict[str, Any],
        lines: list[Row],
        dates: list[date] | None = None,
        note: Row | None = None,
        whole_po: bool = True,
    ) -> Row:
        self._email_seq += 1
        subject, body = SNIPPETS[kind][supplier.language]
        sent_at = datetime.combine(day, time(8 + self.rng.randint(0, 9), self.rng.randint(0, 59)))
        linked = [] if self.rng.random() < LINK_MISS_RATE else list(lines)
        via_agent = inbound and supplier.via_agent and self.rng.random() < VIA_AGENT_RATE
        row: Row = {
            "email_id": self._email_seq,
            "thread_id": thread,
            "sent_at": sent_at,
            "inbound": inbound,
            "supplier": supplier.account,
            "via_agent": via_agent,
            "language": supplier.language,
            "subject": subject.format(**fmt),
            "body": body.format(**fmt),
            "kind": kind,  # ground truth; exported only to truth/
            "lines": linked,
            "whole_po": whole_po,
            "dates": list(dates or []),
            "note": self._note(note) if inbound else None,
        }
        self.sim.emails.append(row)
        return row

    def _note(self, note: Row | None) -> Row:
        """LLM reading of a supplier email, with the occasional wrong date on purpose."""
        result = dict(note or {"event_type": "other", "summary": "General supplier message."})
        new_date = result.get("new_delivery_date")
        if new_date is not None and self.rng.random() < LLM_DATE_ERROR_RATE:
            shift = self.rng.choice([-7, -1, 1, 30, 3650])  # 3650: implausible year
            result["new_delivery_date"] = new_date + timedelta(days=shift)
        result.setdefault("affects_delivery", "unclear")
        result.setdefault("reason_category", "none_stated")
        result["confidence"] = round(0.7 + 0.29 * self.rng.random(), 2)
        return result

    # -- purchase orders ------------------------------------------------------------------
    def _new_lines(self, supplier: SupplierProfile, order_date: date, n: int) -> list[Row]:
        a = str(order_date.year)
        self._po_seq[a] = self._po_seq.get(a, 0) + 1
        number = str(PO_NUMBER_BASE + self._po_seq[a])
        pool = self.items_by_supplier[supplier.account] or list(self.sim.items)
        codes = self.rng.sample(pool, min(n, len(pool)))  # no repeated item within a PO
        return [
            {
                "a": a,
                "s": PO_SERIES,
                "n": number,
                "r": str(idx + 1),
                "order_code": f"O{a}{int(number):08d} /{a[2:]}",
                "supplier": supplier.account,
                "item": code,
                "qty": float(self.rng.choice([10, 20, 50, 100, 200, 500])),
                "price": round(2 + 398 * self.rng.random(), 2),
                "d_order": order_date,
                "d_original": add_working_days(order_date, self.rng.randint(15, 45)),
            }
            for idx, code in enumerate(codes)
        ]

    def _simulate_po(self, supplier: SupplierProfile, lines: list[Row]) -> list[Row]:
        rng, order_date = self.rng, lines[0]["d_order"]
        ref = po_ref(lines[0])
        thread = f"T-{lines[0]['order_code']}"
        lines_text = "\n".join(f"- {x['r']}: {x['item']} x {x['qty']:g}" for x in lines)
        self._email(
            kind="po_sent",
            supplier=supplier,
            day=order_date,
            thread=thread,
            inbound=False,
            fmt={"po": ref, "lines": lines_text},
            lines=lines,
        )
        if rng.random() < ACK_RATE:
            self._email(
                kind="ack",
                supplier=supplier,
                day=order_date,
                thread=thread,
                inbound=True,
                fmt={"po": ref},
                lines=lines,
                note={
                    "event_type": "solicitation",  # mimics the known labelling issue
                    "affects_delivery": "no",
                    "summary": "Supplier acknowledges the order; confirmation to follow.",
                },
            )

        # Initial promise per line: on time (with room for transit), or late from the start.
        late = [rng.random() < supplier.late_rate for _ in lines]
        late_at_confirm = [lt and rng.random() < 0.5 for lt in late]
        promise = [
            add_working_days(x["d_original"], rng.randint(3, 15))
            if lc
            else add_working_days(x["d_original"], -rng.randint(3, 6))
            for x, lc in zip(lines, late_at_confirm, strict=True)
        ]
        confirmed_on = self._confirm(supplier, lines, promise, thread)
        return [
            self._line_lifecycle(
                supplier,
                line,
                promise[idx],
                late[idx] and not late_at_confirm[idx],
                confirmed_on,
                thread,
            )
            for idx, line in enumerate(lines)
        ]

    def _confirm(
        self, supplier: SupplierProfile, lines: list[Row], promise: list[date], thread: str
    ) -> date | None:
        """Supplier confirms (maybe after reminders). Returns the confirmation day, if any."""
        rng, ref = self.rng, po_ref(lines[0])
        confirmed_on: date | None = None
        day = lines[0]["d_order"]
        if rng.random() < supplier.confirm_rate:
            confirmed_on = add_working_days(day, supplier.confirm_lag_days)
        else:
            for attempt in (1, 2):
                day = add_working_days(day, 3 if attempt == 1 else 2)
                if day > self.cfg.export_date:
                    break
                self._email(
                    kind="reminder",
                    supplier=supplier,
                    day=day,
                    thread=thread,
                    inbound=False,
                    fmt={"po": ref},
                    lines=lines,
                )
                if rng.random() < supplier.reply_rate:
                    confirmed_on = add_working_days(day, rng.randint(1, 2))
                    break
        if confirmed_on is None or confirmed_on > self.cfg.export_date:
            return None
        lines_text = "\n".join(
            f"- {x['r']}: {x['item']} {p.strftime('%d/%m/%Y')}"
            for x, p in zip(lines, promise, strict=True)
        )
        latest = max(promise)
        self._email(
            kind="confirmation",
            supplier=supplier,
            day=confirmed_on,
            thread=thread,
            inbound=True,
            fmt={"po": ref, "lines": lines_text},
            lines=lines,
            dates=sorted(set(promise)),
            note={
                "event_type": "order_confirmation",
                "affects_delivery": "yes",
                "new_delivery_date": latest,
                "summary": f"Supplier confirms the order, delivery by {latest:%d %b %Y}.",
            },
        )
        return confirmed_on

    def _line_lifecycle(
        self,
        supplier: SupplierProfile,
        line: Row,
        first_promise: date,
        slips: bool,
        confirmed_on: date | None,
        thread: str,
    ) -> Row:
        rng = self.rng
        history: PromiseHistory = []
        if confirmed_on is not None:
            history.append((confirmed_on, first_promise, "order_confirmation"))
        if rng.random() < CANCEL_RATE:
            return self._cancel(supplier, line, history, confirmed_on, thread)

        final_promise = self._maybe_slip(
            supplier, line, first_promise, slips, confirmed_on, history, thread
        )
        is_late = slips or first_promise > line["d_original"]
        noise = rng.randint(0, 3) if is_late else -rng.randint(0, 2)
        ship = add_working_days(final_promise, noise)
        receipts = self._receipts(ship)
        self._maybe_propose(supplier, line, confirmed_on, first_promise, thread)
        self._status_check(supplier, line, history, final_promise, thread)
        if ship <= self.cfg.export_date and rng.random() < 0.7:
            eta = add_working_days(ship, 2)
            ddt = f"{rng.randint(100, 9999)}/{ship.year % 100}"
            self._email(
                kind="shipping",
                supplier=supplier,
                day=ship,
                thread=thread,
                inbound=True,
                fmt={"po": po_ref(line), "date": ship.strftime("%d/%m/%Y"), "ddt": ddt},
                lines=[line],
                whole_po=False,
                dates=[ship],
                note={
                    "event_type": "shipping_notice",
                    "affects_delivery": "unclear",
                    "new_delivery_date": eta,
                    "summary": f"Goods shipped on {ship:%d %b}, delivery note {ddt}.",
                },
            )
        known = [d for d in receipts if d <= self.cfg.export_date]
        complete = len(known) == len(receipts)
        qty_received = line["qty"] * (0.9 if rng.random() < SHORT_RATE else 1.0)
        self._record_truth(line, history, receipts[-1], slipped=slips)
        return {
            **line,
            "status": "closed" if complete else "open",
            "erp_promise": self._erp_view(history, self.cfg.export_date),
            "receipts": known,
            "qty_received": qty_received if complete else 0.0,
            "cancelled_on": None,
        }

    def _receipts(self, ship: date) -> list[date]:
        first = add_working_days(ship, self.rng.randint(1, 3))
        if self.rng.random() < PARTIAL_RATE:
            return [first, add_working_days(first, self.rng.randint(3, 8))]
        return [first]

    def _cancel(
        self,
        supplier: SupplierProfile,
        line: Row,
        history: PromiseHistory,
        confirmed_on: date | None,
        thread: str,
    ) -> Row:
        start = confirmed_on or line["d_order"]
        cancelled_on = min(add_working_days(start, self.rng.randint(2, 10)), self.cfg.export_date)
        self._email(
            kind="cancellation",
            supplier=supplier,
            day=cancelled_on,
            thread=thread,
            inbound=False,
            fmt={"po": po_ref(line), "line": line["r"], "item": line["item"]},
            lines=[line],
            whole_po=False,
        )
        self._record_truth(line, history, None, slipped=False)
        return {
            **line,
            "status": "cancelled",
            "erp_promise": self._erp_view(history, cancelled_on),
            "receipts": [],
            "qty_received": 0.0,
            "cancelled_on": cancelled_on,
        }

    def _erp_view(self, history: PromiseHistory, until: date) -> date | None:
        """The promise a planner had typed into the ERP by `until` (one working day after the
        email that announced it). Becomes `d_due`."""
        typed = [p for known_on, p, _ in history if add_working_days(known_on, 1) <= until]
        return typed[-1] if typed else None

    def _record_truth(
        self, line: Row, history: PromiseHistory, arrival: date | None, *, slipped: bool
    ) -> None:
        key = {"a": line["a"], "s": line["s"], "n": line["n"], "r": line["r"]}
        is_late = arrival is not None and (arrival - line["d_original"]).days > 7
        self.sim.truth_po_lines.append({**key, "is_late7": is_late, "slipped": slipped})
        for known_on, promised, source in history:
            self.sim.truth_promises.append(
                {**key, "promised_date": promised, "known_on": known_on, "source": source}
            )

    def _maybe_slip(
        self,
        supplier: SupplierProfile,
        line: Row,
        promise: date,
        slips: bool,
        confirmed_on: date | None,
        history: PromiseHistory,
        thread: str,
    ) -> date:
        if not slips or confirmed_on is None:
            return promise
        rng, ref = self.rng, po_ref(line)
        notice_day = max(
            add_working_days(promise, -rng.randint(1, 6)), add_working_days(confirmed_on, 1)
        )
        new_promise = add_working_days(promise, rng.randint(3, 20))
        if notice_day > self.cfg.export_date:
            return new_promise  # the supplier has not told us yet
        reason = rng.choice(list(DELAY_REASONS))
        reason_text = DELAY_REASONS[reason][0 if supplier.language == "it" else 1]
        self._email(
            kind="delay",
            supplier=supplier,
            day=notice_day,
            thread=thread,
            inbound=True,
            fmt={
                "po": ref,
                "reason": reason_text,
                "item": line["item"],
                "date": new_promise.strftime("%d/%m/%Y"),
            },
            lines=[line],
            whole_po=False,
            dates=[new_promise],
            note={
                "event_type": "delay_notice",
                "affects_delivery": "yes",
                "new_delivery_date": new_promise,
                "reason_category": reason,
                "summary": f"Delivery of {line['item']} moves to {new_promise:%d %b} due to "
                f"{DELAY_REASONS[reason][1]}.",
            },
        )
        history.append((notice_day, new_promise, "delay_notice"))
        exp_day = add_working_days(notice_day, 1)
        if rng.random() >= 0.6 or exp_day > self.cfg.export_date:
            return new_promise
        self._email(
            kind="expedite",
            supplier=supplier,
            day=exp_day,
            thread=thread,
            inbound=False,
            fmt={
                "po": ref,
                "item": line["item"],
                "need": line["d_original"].strftime("%d/%m/%Y"),
            },
            lines=[line],
            whole_po=False,
            dates=[line["d_original"]],
        )
        q_day = add_working_days(exp_day, rng.randint(1, 3))
        if rng.random() < QUESTION_RATE and q_day <= self.cfg.export_date:
            partial = max(1, int(line["qty"] // 2))
            offer = add_working_days(q_day, 3)
            self._email(
                kind="question",
                supplier=supplier,
                day=q_day,
                thread=thread,
                inbound=True,
                fmt={
                    "po": ref,
                    "item": line["item"],
                    "qty": partial,
                    "date": offer.strftime("%d/%m/%Y"),
                },
                lines=[line],
                whole_po=False,
                dates=[offer],
                note={
                    "event_type": "question_or_info",
                    "affects_delivery": "no",
                    "new_delivery_date": offer,
                    "summary": f"Supplier proposes a partial delivery of {partial} pcs on "
                    f"{offer:%d %b}, balance the week after; asks us to confirm.",
                },
            )
            self._maybe_answer(supplier, line, q_day, thread)
        return new_promise

    def _maybe_answer(self, supplier: SupplierProfile, line: Row, asked: date, thread: str) -> None:
        day = add_working_days(asked, self.rng.randint(1, 3))
        if self.rng.random() < ANSWER_RATE and day <= self.cfg.export_date:
            self._email(
                kind="reply",
                supplier=supplier,
                day=day,
                thread=thread,
                inbound=False,
                fmt={"po": po_ref(line)},
                lines=[line],
                whole_po=False,
            )

    def _maybe_propose(
        self,
        supplier: SupplierProfile,
        line: Row,
        confirmed_on: date | None,
        promise: date,
        thread: str,
    ) -> None:
        """Supplier offers an earlier, split delivery and waits for Innova's answer."""
        if confirmed_on is None or self.rng.random() >= PROPOSAL_RATE:
            return
        day = add_working_days(confirmed_on, self.rng.randint(2, 8))
        earlier = add_working_days(promise, -3)
        if day > self.cfg.export_date or earlier <= day:
            return
        self._email(
            kind="proposal",
            supplier=supplier,
            day=day,
            thread=thread,
            inbound=True,
            fmt={"po": po_ref(line), "item": line["item"], "date": earlier.strftime("%d/%m/%Y")},
            lines=[line],
            whole_po=False,
            dates=[earlier],
            note={
                "event_type": "anticipation",
                "affects_delivery": "no",  # an offer, not a promise until we accept
                "new_delivery_date": earlier,
                "summary": f"Supplier offers to deliver {line['item']} earlier, on "
                f"{earlier:%d %b}, in two shipments; waiting for our answer.",
            },
        )
        self._maybe_answer(supplier, line, day, thread)

    def _status_check(
        self,
        supplier: SupplierProfile,
        line: Row,
        history: PromiseHistory,
        final_promise: date,
        thread: str,
    ) -> None:
        """Planner asks a few days before the expected delivery, quoting the promise known
        that day; the supplier usually confirms the promise valid on the reply day."""
        rng = self.rng
        day = add_working_days(final_promise, -rng.randint(3, 6))
        quoted = promise_known_at(history, day)
        if (
            not history
            or quoted is None
            or day <= history[0][0]
            or day > self.cfg.export_date
            or rng.random() >= STATUS_CHECK_RATE
        ):
            return
        ref = po_ref(line)
        self._email(
            kind="status_check",
            supplier=supplier,
            day=day,
            thread=thread,
            inbound=False,
            fmt={"po": ref, "item": line["item"], "date": quoted.strftime("%d/%m/%Y")},
            lines=[line],
            whole_po=False,
            dates=[quoted],
        )
        reply_day = add_working_days(day, rng.randint(1, 2))
        replied = promise_known_at(history, reply_day)
        if rng.random() < supplier.reply_rate and reply_day <= self.cfg.export_date and replied:
            self._email(
                kind="status_reply",
                supplier=supplier,
                day=reply_day,
                thread=thread,
                inbound=True,
                fmt={"po": ref, "date": replied.strftime("%d/%m/%Y")},
                lines=[line],
                whole_po=False,
                dates=[replied],
                note={
                    "event_type": "new_delivery_date",
                    "affects_delivery": "unclear",
                    "new_delivery_date": replied,
                    "summary": f"Supplier confirms delivery on {replied:%d %b}.",
                },
            )

    # -- downstream + filler --------------------------------------------------------------
    def _allocate(self, line: Row) -> None:
        if self.rng.random() < 0.3:
            return
        needed = add_working_days(line["d_original"], self.rng.randint(0, 3))
        self.sim.allocations.append({"line": line, "d_needed": needed})

    def _filler(self) -> None:
        """Non-order supplier mail: a few closure notices, then price lists / certificates."""
        closures_left = CLOSURES_PER_SUPPLIER * len(self.suppliers)
        while len(self.sim.emails) < self.cfg.n_emails:
            supplier = self.rng.choice(self.suppliers)
            start = self._random_day(self.cfg.start, self.cfg.export_date)
            end = add_working_days(start, self.rng.randint(2, 10))
            day = max(add_working_days(start, -self.rng.randint(5, 15)), self.cfg.start)
            kind = "closure" if closures_left > 0 else self.rng.choice(FILLER_KINDS)
            closures_left -= 1
            fmt = {
                "date": start.strftime("%d/%m/%Y"),
                "date_end": end.strftime("%d/%m/%Y"),
                "year": start.year,
            }
            is_closure = kind == "closure"
            summary = (
                f"Company closed {start:%d %b} – {end:%d %b}."
                if is_closure
                else "Commercial or quality document, no delivery impact."
            )
            self._email(
                kind=kind,
                supplier=supplier,
                day=day,
                thread=f"T-{kind}-{self._email_seq + 1}",
                inbound=True,
                fmt=fmt,
                lines=[],
                dates=[start, end] if is_closure else [start],
                note={
                    "event_type": "other",
                    "affects_delivery": "no",
                    "reason_category": "holidays_closure" if is_closure else "none_stated",
                    "summary": summary,
                },
            )

    def _chain_threads(self, emails: list[Row]) -> list[Row]:
        """Order each thread by day (creation order within a day), force strictly increasing
        timestamps, and point every reply at the previous message of its thread."""
        by_thread: dict[str, list[tuple[int, Row]]] = {}
        for seq, email in enumerate(emails):
            by_thread.setdefault(email["thread_id"], []).append((seq, email))
        chained: list[Row] = []
        for items in by_thread.values():
            items.sort(key=lambda t: (t[1]["sent_at"].date(), t[0]))
            prev: Row | None = None
            for _, email in items:
                sent_at = email["sent_at"]
                if prev is not None and sent_at <= prev["sent_at"]:
                    sent_at = prev["sent_at"] + timedelta(minutes=self.rng.randint(5, 90))
                reply_to = prev["email_id"] if prev else None
                row = {**email, "sent_at": sent_at, "in_reply_to": reply_to}
                chained.append(row)
                prev = row
        return sorted(chained, key=lambda e: (e["sent_at"], e["email_id"]))

    def build(self) -> Sim:
        cfg = self.cfg
        weights = [
            0.3 if s.is_intermediary else 1.0 + 2.0 * self.rng.random() for s in self.suppliers
        ]
        last_order_day = cfg.export_date - timedelta(days=20)
        n_done = 0
        while n_done < cfg.n_lines:
            supplier = self.rng.choices(self.suppliers, weights)[0]
            n = min(self.rng.randint(1, MAX_LINES_PER_PO), cfg.n_lines - n_done)
            order_date = self._random_day(cfg.start, last_order_day)
            new_lines = self._new_lines(supplier, order_date, n)
            for line in self._simulate_po(supplier, new_lines):
                self.sim.lines.append(line)
                self._allocate(line)
            n_done += len(new_lines)
        if len(self.sim.emails) > cfg.n_emails:
            raise ValueError(
                f"scenario produced {len(self.sim.emails)} emails, more than n_emails="
                f"{cfg.n_emails}; raise n_emails or lower n_lines"
            )
        self._filler()
        self.sim.emails = self._chain_threads(self.sim.emails)
        return self.sim


def simulate(cfg: GeneratorConfig) -> Sim:
    return _Builder(cfg).build()
