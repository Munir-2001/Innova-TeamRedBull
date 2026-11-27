# Step 3 · PO line: turns the stored readings of the emails into `delay_events`, walking the
#   emails in send order so every link uses only what was known at the email date.
# Input -> output: emails (+ their v3 readings) + package index + linking / sender config ->
#   delay_events rows, cleaned lines, order-level events, candidates, counts.
# Called by: the link replay (plan-app-email-pipeline.md S7) and the nightly events step
#   (s03_po_line/package_events.py, S9).
"""The delay-event builder (plan S6): one pure, deterministic, chronological function.

Port of silver's `build_delay_events.py` (line cleaning, item fix, candidates, step 3 order-level
events, the final `delay_events` assembly) and of `relink_emails.py`'s thread inheritance, with
the app's replay rule: rule links, thread links, the sender → supplier map and the supplier-code
map are built only from emails sent before the one being linked. Silver learns the last three from
all emails (hindsight); here they are learners fed after each email with that email's evidence.

Per email, in `(sent_at, email_id)` order:
1. sender: forwarder flag and supplier accounts as of the send date (none for own domain or a
   forwarder);
2. rule links on subject + body (`rules.py`);
3. thread keys: orders linked by EARLIER emails of the thread, or of the parent's thread
   (`in_reply_to`); never a later email;
4. per reading line: `clean_line`, `fix_item`, `candidates`, `qty_scope`, `no_match_reason`;
5. order-level events for lines with a confirmed date but no item candidate (silver's step 3);
6. the learners take this email's evidence only.

Which rows become `delay_events`: usable line events (high / medium link and a confirmed date),
plus medium order-level events no line event of the same email already puts on that PO line.
Event types in `exclude_event_types` (solicitation) and types outside Part A are dropped and
counted; a "solicitation" from a supplier with an explicit date is a promise and is kept as
`new_delivery_date` (`keep_supplier_dated_solicitation`, 25 Nov). Before step 4, the
deterministic reading fixes of `reading_fixes.py` apply when their settings are on
(`quoted_reader`, `text_items`, `multi_items`); `misfiled_dates` moves a supplier's future old
date of a "solicitation" line to its new date when the linked line's current promise is earlier.
Contract mapping (decisions 16 Nov, S1): `selection_reason` is null; `sender_role` comes from
the sender (own domain → internal, forwarder → forwarder, else supplier), and the LLM's role
stays on the line row as `llm_sender_role`. A date confirmed only in the email's own PDF
(`explicit_pdf`) is written as `explicit`, which Part A lists; the line rows keep the detail.
With `quoted_dates` on, a date written only in the email's quoted / forwarded blocks confirms the
line too (`explicit_quoted` / `confirmed_quoted`, `clean.py`), also written as `explicit`.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal

from steps.s02_delay_event.clean import QUOTED_STATUS, CleanLine, clean_line, contract_date_status
from steps.s02_delay_event.llm_v3 import V3Reading, cut, quoted_blocks
from steps.s03_po_line.link import (
    Candidate,
    LineKey,
    OrderKey,
    PackageIndex,
    PoLine,
    SupplierCodeMap,
    candidates,
    qty_scope,
)
from steps.s03_po_line.reading_fixes import (
    OpenItems,
    line_numbers,
    misfiled_new_date,
    multi_items,
    quoted_reading,
    text_items,
)
from steps.s03_po_line.rules import RuleLink, rule_links
from steps.s03_po_line.sender_map import SenderHistory, quoted_sender_keys
from steps.shared.contract import schema as cs
from steps.shared.nightly.config import LinkingConfig, SenderConfig

Row = dict[str, Any]
Mode = Literal["strict", "silver"]

EVENT_COLUMNS = tuple(name for name, _ in cs.DELAY_EVENTS.columns)
USABLE_CONFIDENCE = frozenset({"high", "medium"})
_QUOTED = frozenset(QUOTED_STATUS.values())
# Float equality on quantities (as link.py), not a business tolerance.
_QTY_EPS = 0.01
# Silver's step 3 priorities: the LLM's order number at the sender's supplier beats a rule link.
ORDER_LEVEL_LLM, ORDER_LEVEL_RULE = "order_level_llm", "order_level_rule"
_REASON_FALLBACK = "other"
# v3 reason names that Part A spells differently (same meaning), before the fallback.
_REASON_TO_PART_A = {"quality": "quality_rework"}


@dataclass(frozen=True)
class EmailInput:
    """One email as the builder needs it. Independent of `MailMessage`, so the replay can build
    it from silver's saved readings and the nightly from its store. `reading` is None for mail
    that is not read (own domain, not read yet): it still counts for thread links.

    `line_nos` are the stored line numbers of the reading's lines, in the same order (a store can
    hold [1, 3, 4]). They make the event key the same whether `delay_events` comes from the
    export or from the store; without them the lines are numbered 1..n by position.

    `pdf_text` is the text of the email's OWN PDFs (`attachments.own_pdf_text`), never a
    forwarded one: a new date found only there is confirmed as `explicit_pdf`, as in step 2."""

    email_id: str
    sent_at: datetime
    thread_id: str
    in_reply_to: str
    sender_key: str
    sender_domain: str
    subject: str
    body: str
    reading: V3Reading | None = None
    line_nos: tuple[int, ...] | None = None
    pdf_text: str = ""


@dataclass
class DelayEventsResult:
    events: list[Row]  # exactly the `cs.DELAY_EVENTS` columns
    lines: list[Row]  # every cleaned line, with its pick or the reason for none
    order_events: list[Row]  # every order-level fan-out row (medium and low)
    candidates: list[Row]
    counts: Counter[str] = field(default_factory=Counter)


class _ThreadMemory:
    """Orders linked per thread, with the send time of the email that linked them, so a lookup
    sees only emails sent strictly before the asking one (replay rule)."""

    def __init__(self) -> None:
        self._by_thread: dict[str, list[tuple[datetime, frozenset[OrderKey]]]] = {}
        self._thread_of: dict[str, str] = {}

    def known(self, email: EmailInput) -> frozenset[OrderKey]:
        threads = {email.thread_id}
        parent = self._thread_of.get(email.in_reply_to) if email.in_reply_to else None
        if parent is not None:
            threads.add(parent)
        return frozenset(
            key
            for thread in sorted(threads)
            for sent_at, keys in self._by_thread.get(thread, ())
            if sent_at < email.sent_at
            for key in keys
        )

    def add(self, email: EmailInput, keys: frozenset[OrderKey]) -> None:
        self._thread_of[email.email_id] = email.thread_id
        if keys:
            self._by_thread.setdefault(email.thread_id, []).append((email.sent_at, keys))


@dataclass(frozen=True)
class _Sender:
    role: str  # Part A's sender_role, from the sender
    accounts: frozenset[str]  # empty: own domain, forwarder or unknown
    forwarder: bool
    own: bool
    # the accounts come from a quoted message's sender (`quoted_sender`), not from the sender
    quoted: bool = False


def _order_lines(index: PackageIndex, key: OrderKey) -> list[PoLine]:
    a, s, n = key
    if not n.strip().isdigit():
        return []
    return [p for p in index.by_order.get((a.strip(), int(n)), ()) if p.s == s]


def _open_at(po: PoLine, sent: date, cfg: LinkingConfig) -> bool:
    """Silver's candidate filter: ordered by sent + window, not fully received before sent."""
    if po.d_order is None or po.d_order > sent + timedelta(days=cfg.candidate_window_days):
        return False
    return po.d_received is None or po.d_received >= sent


def _llm_orders(index: PackageIndex, order_n: int | None, order_years: str | None) -> set[OrderKey]:
    """The orders (a, s, n) the LLM's order number points to, over its candidate years."""
    if order_n is None:
        return set()
    return {
        (p.a, p.s, p.n)
        for year in (order_years or "").split(",")
        if year
        for p in index.by_order.get((year, order_n), ())
    }


def _suppliers(index: PackageIndex, keys: Iterable[OrderKey]) -> frozenset[str]:
    return frozenset(p.supplier for key in keys for p in _order_lines(index, key))


def _sender_role(own: bool, forwarder: bool) -> str:
    return "internal" if own else ("forwarder" if forwarder else "supplier")


def _po_fields(po: PoLine | None) -> Row:
    return {
        "a": po.a if po else None,
        "s": po.s if po else None,
        "n": po.n if po else None,
        "r": po.r if po else None,
        "po_supplier": po.supplier if po else None,
        "po_qty": po.qty if po else None,
        "d_order": po.d_order if po else None,
        "d_original": po.d_original if po else None,
        # backtest-only (Part A): the receipt is hindsight, never read by the linking
        "d_received": po.d_received if po else None,
    }


def _line_numbers(email: EmailInput, reading: V3Reading) -> tuple[int, ...]:
    """The stored line numbers when given, else 1..n by position."""
    if email.line_nos is None:
        return tuple(range(1, len(reading.lines) + 1))
    numbers = tuple(int(n) for n in email.line_nos)
    if len(numbers) != len(reading.lines) or len(set(numbers)) != len(numbers):
        # a mismatch would put an event key on the wrong line
        raise ValueError("line_nos must give one distinct number per reading line")
    return numbers


def _days(later: date | None, earlier: date | None) -> int | None:
    return (later - earlier).days if later and earlier else None


class _Builder:
    def __init__(
        self,
        index: PackageIndex,
        linking: LinkingConfig,
        sender_cfg: SenderConfig,
        own_domains: frozenset[str],
        mode: Mode,
    ) -> None:
        self.index, self.cfg, self.sender_cfg, self.mode = index, linking, sender_cfg, mode
        self.own_domains = frozenset(d.lower() for d in own_domains)
        accounts = {p.supplier for lines in index.by_item.values() for p in lines}
        self.history = SenderHistory(sender_cfg, sorted(accounts))
        self.codes = SupplierCodeMap()
        self.threads = _ThreadMemory()
        # PO line -> (send time, new date) of earlier usable line events, in send order
        self.promises: dict[LineKey, list[tuple[datetime, date]]] = {}
        self._promise_cache: tuple[datetime | None, dict[LineKey, date]] = (None, {})
        self._open_items: OpenItems | None = None  # built on first use (text_items, multi_items)
        self.result = DelayEventsResult([], [], [], [], Counter())

    def _sender(self, email: EmailInput, sent: date) -> _Sender:
        own = email.sender_domain.lower() in self.own_domains
        if not own and self.history.ignores(email.sender_key):
            # a shared domain: an unknown sender, never a mapped one
            self.result.counts["sender_key_ignored"] += 1
        forwarder = not own and self.history.is_forwarder(email.sender_key, sent)
        accounts = (
            frozenset() if own or forwarder else self.history.accounts_for(email.sender_key, sent)
        )
        return _Sender(_sender_role(own, forwarder), accounts, forwarder, own)

    def _tag(self, email: EmailInput) -> str | None:
        # Silver's supplier_tag is the anonymised supplier code; the app has it only with the
        # pattern key. A domain is not a tag and is not written into the package.
        if self.sender_cfg.key == "pattern" and email.sender_key.isdigit():
            return email.sender_key
        return None

    def run(self, emails: Iterable[EmailInput]) -> DelayEventsResult:
        ordered = sorted(emails, key=lambda e: (e.sent_at, e.email_id))
        ids = Counter(e.email_id for e in ordered)
        duplicated = sorted(i for i, k in ids.items() if k > 1)
        if duplicated:
            # two inputs under one id would make the output depend on the input order
            raise ValueError(f"{len(duplicated)} email ids appear more than once")
        line_events: list[Row] = []
        order_events: list[Row] = []
        for email in ordered:
            lines, orders = self._email(email)
            line_events += [row for row in lines if row["usable"]]
            order_events += orders
        events = line_events + self._order_level_events(line_events, order_events)
        self.result.events = self._contract_rows(events)
        return self.result

    def _email(self, email: EmailInput) -> tuple[list[Row], list[Row]]:
        counts, sent = self.result.counts, email.sent_at.date()
        counts["emails"] += 1
        who = self._sender(email, sent)
        counts["forwarders"] += who.forwarder
        counts["own_domain"] += who.own
        counts["mapped_senders"] += bool(who.accounts)
        links = rule_links(
            (email.subject or "") + "\n" + (email.body or ""),
            sent,
            who.accounts or None,
            who.forwarder,
            self.index,
            self.cfg,
            mode=self.mode,
        )
        rule_keys = frozenset((link.a, link.s, link.n) for link in links)
        thread_keys = self.threads.known(email)
        counts["rule_links"] += len(links)
        counts.update(f"rule_link:{link.method}" for link in links)
        counts["emails_with_thread_keys"] += bool(thread_keys)
        # silver's R5: an email without rule links of its own inherits the thread's orders, of
        # the sender's supplier when it is known (a forwarder or unknown sender takes them all)
        inherited = frozenset() if rule_keys else self._inherit(thread_keys, who.accounts)

        lines: list[Row] = []
        orders: list[Row] = []
        email = self._fixed_reading(email, who, sent)
        # the accounts that rank this email's candidates (the sender's, else `quoted_sender`)
        link_who = self._quoted_sender(email, who, sent) if self.cfg.quoted_sender else who
        if email.reading is not None:
            counts["emails_read"] += 1
            text = (email.subject or "") + "\n" + cut(email.body)
            quoted = quoted_blocks(email.body, self.own_domains) if self.cfg.quoted_dates else ()
            fallback = self._fallback(email.reading)
            for line_no, model_line in zip(
                _line_numbers(email, email.reading), email.reading.lines, strict=True
            ):
                cleaned, _ = clean_line(
                    line_no,
                    model_line,
                    sent,
                    text,
                    email.pdf_text,
                    fallback=fallback,
                    quoted=quoted,
                )
                moved = (
                    misfiled_new_date(model_line, email.reading.event_type, sent)
                    if self.cfg.misfiled_dates and who.role == "supplier"
                    else None
                )
                if moved is not None:
                    alt, _ = clean_line(
                        line_no,
                        moved,
                        sent,
                        text,
                        email.pdf_text,
                        fallback=fallback,
                        quoted=quoted,
                    )
                    if self._after_promise(email, link_who, alt, rule_keys, thread_keys):
                        cleaned = alt
                        counts["misfiled_dates"] += 1
                counts["date_fallback"] += cleaned.new_date_model is None and bool(cleaned.new_date)
                if cleaned.date_status in _QUOTED:
                    counts[f"date_{cleaned.date_status}"] += 1
                row = self._line(email, link_who, cleaned, rule_keys, thread_keys)
                lines += self._load_lines(row, sent) if self.cfg.load_lines else [row]
                if row["match_confidence"] is None and cleaned.date_confirmed:
                    orders += self._order_level(row, cleaned, who, rule_keys or inherited)
        self.result.lines += lines
        self.result.order_events += orders
        self._learn(email, sent, who, links, lines)
        for row in lines:
            if row["usable"]:
                key = (row["a"], row["s"], row["n"], row["r"])
                self.promises.setdefault(key, []).append((email.sent_at, row["new_date"]))
        self.threads.add(email, rule_keys | inherited)
        return lines, orders

    def _fixed_reading(self, email: EmailInput, who: _Sender, sent: date) -> EmailInput:
        """The email with the deterministic reading fixes applied (`reading_fixes.py`): a rule
        reading of the quoted block for an own reply whose parent is missing (`quoted_reader`),
        the items the text names for a reading without one (`text_items`), one line per item the
        full email names (`multi_items`)."""
        counts = self.result.counts
        if (
            email.reading is None
            and self.cfg.quoted_reader
            and who.own
            and not email.in_reply_to
            and (quoted := quoted_reading(email.body, self.index.catalogue, sent)) is not None
        ):
            counts["quoted_reader"] += 1
            email = replace(email, reading=quoted, line_nos=None)
        if email.reading is None or not who.accounts:
            return email
        if self._open_items is None and (self.cfg.text_items or self.cfg.multi_items):
            self._open_items = OpenItems(self.index)
        if self.cfg.text_items and self._open_items is not None:
            text = (email.subject or "") + "\n" + cut(email.body) + "\n" + email.pdf_text
            fixed = text_items(
                email.reading, text, self.index, self._open_items, who.accounts, sent
            )
            if fixed is not None:
                counts["text_items"] += 1
                numbers = line_numbers(_line_numbers(email, email.reading), len(fixed))
                email = replace(
                    email,
                    reading=email.reading.model_copy(update={"lines": fixed}),
                    line_nos=numbers,
                )
        if self.cfg.multi_items and self._open_items is not None and email.reading is not None:
            # the full body: a forwarded / quoted copy often carries the item list
            text = (email.subject or "") + "\n" + (email.body or "") + "\n" + email.pdf_text
            out = multi_items(
                email.reading,
                text,
                _line_numbers(email, email.reading),
                self.index,
                self._open_items,
                who.accounts,
                sent,
                max_items=self.cfg.multi_items_max_items,
                require_value=self.cfg.multi_items_require_value,
            )
            if out is not None:
                lines, numbers = out
                counts["multi_items"] += 1
                counts["multi_items_added"] += len(lines) - len(email.reading.lines)
                email = replace(
                    email,
                    reading=email.reading.model_copy(update={"lines": lines}),
                    line_nos=numbers,
                )
        return email

    def _quoted_sender(self, email: EmailInput, who: _Sender, sent: date) -> _Sender:
        """`quoted_sender`: for an email whose sender gives no supplier account (Innova's own
        mail, a forwarder, a sender spread over many suppliers), the accounts of the first
        quoted / forwarded message's sender that the sender map knows at the email date (not
        a forwarder itself). They rank the PO candidates only, and a high pick that rests on
        them (a `supplier_item_*` level) becomes medium: the role, the do-not-chase flag and
        what the maps learn from this email stay the sender's."""
        if who.accounts:
            return who
        for key in quoted_sender_keys(email.body, self.own_domains, self.sender_cfg):
            if key == email.sender_key or self.history.is_forwarder(key, sent):
                continue
            accounts = self.history.accounts_for(key, sent)
            if accounts:
                self.result.counts["quoted_sender"] += 1
                return replace(who, accounts=accounts, quoted=True)
        return who

    def _pick(
        self,
        email: EmailInput,
        who: _Sender,
        cleaned: CleanLine,
        rule_keys: frozenset[OrderKey],
        thread_keys: frozenset[OrderKey],
    ) -> Candidate | None:
        """The PO line `cleaned` links to (rank 1), without recording anything."""
        sent = email.sent_at.date()
        item, _ = self.index.fix_item(
            cleaned.item,
            supplier_code=cleaned.supplier_item_code,
            accounts=who.accounts,
            sent=sent,
            codes=self.codes,
        )
        found = candidates(
            self.index,
            item=item,
            order_n=cleaned.order_n,
            order_years=cleaned.order_years,
            quantity=cleaned.quantity,
            old_date=cleaned.old_date,
            sent=sent,
            sender_accounts=who.accounts,
            rule_keys=rule_keys,
            thread_keys=thread_keys,
            promises=self._promises_before(email.sent_at),
            new_date=cleaned.new_date,
        )
        return found[0] if found else None

    def _after_promise(
        self,
        email: EmailInput,
        who: _Sender,
        moved: CleanLine,
        rule_keys: frozenset[OrderKey],
        thread_keys: frozenset[OrderKey],
    ) -> bool:
        """`misfiled_dates`: the moved date is confirmed by the email and links (high / medium)
        to a PO line whose current promise (the last earlier promise, else its original date)
        is before it. A date on or before the promise moves nothing: there the "old date" more
        likely is the current date quoted back (dev set: the same gain, 9 instead of 21 live
        events added)."""
        if not moved.date_confirmed or moved.new_date is None:
            return False
        pick = self._pick(email, who, moved, rule_keys, thread_keys)
        if pick is None or pick.match_confidence not in USABLE_CONFIDENCE:
            return False
        po = pick.po
        current = self._promises_before(email.sent_at).get((po.a, po.s, po.n, po.r))
        current = current or po.d_original
        return current is not None and current < moved.new_date

    def _promises_before(self, sent_at: datetime) -> dict[LineKey, date]:
        """The last promise per PO line from emails sent strictly before `sent_at` (computed
        once per send time: every line of an email asks)."""
        if self._promise_cache[0] != sent_at:
            out = {}
            for key, seen in self.promises.items():
                before = [new for at, new in seen if at < sent_at]
                if before:
                    out[key] = before[-1]
            self._promise_cache = (sent_at, out)
        return self._promise_cache[1]

    def _fallback(self, reading: V3Reading) -> tuple[str | None, ...] | None:
        """The email-level fallback dates of `clean_line` (None when the setting is off): the
        reading's proposed date, then the one new date its dated lines agree on."""
        if not self.cfg.date_fallback:
            return None
        dated = {line.new_date for line in reading.lines if line.new_date}
        return (reading.proposed_date, next(iter(dated)) if len(dated) == 1 else None)

    def _inherit(
        self, thread_keys: frozenset[OrderKey], accounts: frozenset[str]
    ) -> frozenset[OrderKey]:
        if not accounts:
            return thread_keys
        return frozenset(k for k in thread_keys if _suppliers(self.index, (k,)) & accounts)

    def _line(
        self,
        email: EmailInput,
        who: _Sender,
        cleaned: CleanLine,
        rule_keys: frozenset[OrderKey],
        thread_keys: frozenset[OrderKey],
    ) -> Row:
        index, sent, reading = self.index, email.sent_at.date(), email.reading
        assert reading is not None  # noqa: S101 - only called for read emails
        item, how = index.fix_item(
            cleaned.item,
            supplier_code=cleaned.supplier_item_code,
            accounts=who.accounts,
            sent=sent,
            codes=self.codes,
        )
        found = candidates(
            index,
            item=item,
            order_n=cleaned.order_n,
            order_years=cleaned.order_years,
            quantity=cleaned.quantity,
            old_date=cleaned.old_date,
            sent=sent,
            sender_accounts=who.accounts,
            rule_keys=rule_keys,
            thread_keys=thread_keys,
            promises=self._promises_before(email.sent_at),
            new_date=cleaned.new_date,
        )
        pick: Candidate | None = found[0] if found else None
        if (
            pick is not None
            and who.quoted
            and pick.match_level.startswith("supplier_item")
            and pick.match_confidence == "high"
        ):
            # the supplier that made this level comes from a quoted message: at most medium
            pick = replace(pick, match_confidence="medium")
        scope, used = qty_scope(index, cleaned.quantity, cleaned.qty_status, pick, sent=sent)
        po = pick.po if pick else None
        level = pick.match_level if pick else index.no_match_reason(item, sent=sent)
        counts = self.result.counts
        counts["lines"] += 1
        counts[f"match_level:{level}"] += 1
        if how:
            counts[f"item_fix:{how}"] += 1
        self.result.candidates += [
            {
                "email_id": email.email_id,
                "line_no": cleaned.line_no,
                "rank": c.rank,
                **_po_fields(c.po),
                "match_level": c.match_level,
                "match_confidence": c.match_confidence,
                "n_at_level": c.n_at_level,
                "llm_order_hit": c.llm_order_hit,
                "main_supplier": c.main_supplier,
                "qty_hit": c.qty_hit,
                "po_after_email": c.po_after_email,
                "same_supplier": c.same_supplier,
                "rule_link_hit": c.rule_link_hit,
                "thread_link_hit": c.thread_link_hit,
                "picked": c.rank == 1,
            }
            for c in found
        ]
        usable = bool(
            pick and pick.match_confidence in USABLE_CONFIDENCE and cleaned.date_confirmed
        )
        counts["usable"] += usable
        counts["sister_tie_medium"] += bool(pick and pick.sister_tie)
        quantity, po_qty = cleaned.quantity, po.qty if po else None
        return {
            **self._email_fields(email, who, reading),
            **asdict(cleaned),
            "item": item,
            "item_raw": cleaned.item,
            "item_fix": how,
            "event_scope": "line",
            **_po_fields(po),
            "n_candidates": pick.n_at_level if pick else 0,
            "po_after_email": pick.po_after_email if pick else False,
            "match_level": level,
            "match_confidence": pick.match_confidence if pick else None,
            "slip_days_vs_original": _days(cleaned.new_date, po.d_original if po else None),
            "actual_minus_new_date": _days(po.d_received if po else None, cleaned.new_date),
            "qty_above_po": bool(
                quantity is not None
                and po_qty is not None
                and quantity > po_qty * (1 + self.cfg.qty_over_tolerance)
            ),
            "qty_scope": scope,
            "qty_used": used,
            "usable": usable,
        }

    def _load_lines(self, row: Row, sent: date) -> list[Row]:
        """`load_lines`: the line event, plus the other lines of its load. When the email's
        quantity for the item is more than the linked PO line holds and equals the total of the
        item's lines on that order still open at the email date (ordered by then, not received
        before), the email delays all of them: each gets a row, its own quantity used. A split
        (qty_now by date_now, the rest later) is spread over the lines in original-date order,
        no line taking more than its quantity; a line left with all of it now or all of it later
        is a plain line at that date. The same cap applies to a single line's split."""
        if not row["usable"] or row["a"] is None or row["qty_used"] is None:
            return [row]
        key = (row["a"], row["s"], row["n"])
        pick = next((p for p in _order_lines(self.index, key) if p.r == row["r"]), None)
        if pick is None:
            return [row]
        load = [pick]
        quantity, tolerance = row["quantity"], 1 + self.cfg.qty_over_tolerance
        if quantity is not None and pick.qty and quantity > pick.qty * tolerance:
            sisters = [
                p
                for p in _order_lines(self.index, key)
                if p != pick
                and p.item == pick.item
                and p.supplier == pick.supplier
                and p.d_order is not None
                and p.d_order <= sent
                and (p.d_received is None or p.d_received >= sent)
            ]
            total = pick.qty + sum(p.qty or 0.0 for p in sisters)
            if sisters and abs(total - quantity) < _QTY_EPS:
                load = sorted(load + sisters, key=lambda p: (p.d_original or date.max, p.r))
                self.result.counts["load_lines"] += 1
                self.result.counts["load_lines_added"] += len(sisters)
        split = row["split_status"] == "split" and row["qty_now"] is not None
        now_left = float(row["qty_now"]) if split else 0.0
        out = []
        for po in load:
            out_row = dict(row) if po == pick else {**row, **_po_fields(po)}
            if len(load) > 1:
                out_row.update(qty_used=po.qty, qty_scope="po_item_total", qty_above_po=False)
            if split:
                used = float(out_row["qty_used"])
                now = min(now_left, used)
                now_left -= now
                if 0 < now < used:
                    later = row["qty_later"]
                    rest = used - now if later is None or len(load) > 1 else min(later, used - now)
                    out_row.update(qty_now=now, qty_later=rest)
                else:
                    when = out_row["date_now"] if now > 0 else out_row["date_later"]
                    out_row.update(
                        new_date=when or out_row["new_date"],
                        split_status="none",
                        qty_now=None,
                        date_now=None,
                        qty_later=None,
                        date_later=None,
                    )
                moved = (out_row["qty_now"], out_row["qty_later"])
                self.result.counts["split_capped"] += moved != (row["qty_now"], row["qty_later"])
            out_row["slip_days_vs_original"] = _days(out_row["new_date"], po.d_original)
            out_row["actual_minus_new_date"] = _days(po.d_received, out_row["new_date"])
            out.append(out_row)
        return out

    def _email_fields(self, email: EmailInput, who: _Sender, reading: V3Reading) -> Row:
        reason = reading.reason_category
        reason = _REASON_TO_PART_A.get(reason, reason) if reason is not None else reason
        if reason not in cs.REASONS:
            # a v3 reason Part A does not list and that has no rename: the catch-all
            self.result.counts[f"reason_mapped:{reason}"] += 1
            reason = _REASON_FALLBACK
        return {
            "email_id": email.email_id,
            "sent_date": email.sent_at.date(),
            "event_type": reading.event_type,
            "selection_reason": None,
            "sender_role": who.role,
            "llm_sender_role": reading.sender_role,
            "reason_category": reason,
            "affects_delivery": reading.affects_delivery,
            "supplier_tag": self._tag(email),
        }

    def _order_level(
        self,
        line: Row,
        cleaned: CleanLine,
        who: _Sender,
        email_links: frozenset[OrderKey],
    ) -> list[Row]:
        """Silver's step 3 for one line with a confirmed date and no item candidate: the LLM's
        order number at the sender's supplier (first), else the email's links when it points to
        at most `max_orders_per_email_for_order_event` orders. The new date applies to every
        line of the order still open at the email date, each row with that PO line's item; an
        order with more than `max_open_lines_order_event` such lines is a blanket order and
        stays low."""
        cfg, sent = self.cfg, line["sent_date"]
        keys: set[OrderKey] = set()
        how = ORDER_LEVEL_LLM
        if who.accounts:
            keys = {
                k
                for k in _llm_orders(self.index, cleaned.order_n, cleaned.order_years)
                if _suppliers(self.index, (k,)) & who.accounts
            }
        if not keys and 0 < len(email_links) <= cfg.max_orders_per_email_for_order_event:
            keys, how = set(email_links), ORDER_LEVEL_RULE
        fan_out = [
            po
            for key in sorted(keys)
            for po in _order_lines(self.index, key)
            if _open_at(po, sent, cfg)
        ]
        confidence = "low" if len(fan_out) > cfg.max_open_lines_order_event else "medium"
        rows = []
        for po in sorted(fan_out, key=lambda p: (p.a, p.s, p.n, p.r)):
            rows.append(
                {
                    **line,
                    "event_scope": "order",
                    # the fanned-out PO line's item, not the email line's: the engine reads
                    # `item` first, so the line's unknown or other item would compute impact
                    # for the wrong part (`item_raw` keeps what the email said)
                    "item": po.item,
                    **_po_fields(po),
                    "n_candidates": len(fan_out),
                    "po_after_email": po.d_order is not None and po.d_order > sent,
                    "match_level": how,
                    "match_confidence": confidence,
                    "slip_days_vs_original": _days(cleaned.new_date, po.d_original),
                    "actual_minus_new_date": _days(po.d_received, cleaned.new_date),
                    "qty_above_po": False,
                    "qty_scope": "order_line",
                    "qty_used": po.qty,
                    "usable": confidence == "medium",
                }
            )
        self.result.counts[f"order_level:{how}:{confidence}"] += bool(rows)
        return rows

    def _order_level_events(self, line_events: list[Row], order_events: list[Row]) -> list[Row]:
        """Medium order-level rows not already on a line event's PO line of the same email,
        one per (email, PO line), the lowest line number winning (silver's QUALIFY)."""
        taken = {(r["email_id"], r["a"], r["s"], r["n"], r["r"]) for r in line_events}
        out = []
        for row in sorted(order_events, key=lambda r: r["line_no"]):
            key = (row["email_id"], row["a"], row["s"], row["n"], row["r"])
            if row["match_confidence"] != "medium" or key in taken:
                continue
            taken.add(key)
            out.append(row)
        self.result.counts["order_level_events"] += len(out)
        return out

    def _contract_rows(self, rows: list[Row]) -> list[Row]:
        counts, out = self.result.counts, []
        for row in rows:
            kind = row["event_type"]
            if kind == "solicitation" and self._supplier_promise(row):
                # a supplier writing a date is promising it, whatever the reading calls it
                row = {**row, "event_type": "new_delivery_date"}
                kind = "new_delivery_date"
                counts["solicitation_kept"] += 1
            if kind in self.cfg.exclude_event_types:
                counts[f"excluded_{kind}"] += 1
            elif kind not in cs.EVENT_TYPES:
                counts["excluded_unknown_type"] += 1
            else:
                event = {column: row[column] for column in EVENT_COLUMNS}
                # Part A lists no `explicit_pdf` / quoted status: such a date is written in the
                # email (`contract_date_status`); `lines` keep the detail
                event["date_status"] = contract_date_status(event["date_status"])
                out.append(event)
        counts["events"] = len(out)
        counts.update(f"event_level:{row['match_level']}" for row in out)
        return out

    def _supplier_promise(self, row: Row) -> bool:
        """`keep_supplier_dated_solicitation`: sent by a supplier (not own domain, not a
        forwarder) with the new date written in the email or its own PDF."""
        return (
            self.cfg.keep_supplier_dated_solicitation
            and row["sender_role"] == "supplier"
            and row["date_status"] in ("explicit", "explicit_pdf")
        )

    def _learn(
        self, email: EmailInput, sent: date, who: _Sender, links: list[RuleLink], lines: list[Row]
    ) -> None:
        """This email's evidence, for the emails after it. The sender map takes only links made
        WITHOUT the sender's supplier (order number + date, an LLM order number that names one
        order); the supplier-code map takes catalogue items with the sender's accounts (none for
        a forwarder or own mail, whose codes are other suppliers')."""
        if who.own:
            return  # Innova's own mail is about every supplier: it would read as a forwarder
        independent = {(lk.a, lk.s, lk.n) for lk in links if lk.method == "order_number_date"}
        for line in lines:
            hits = _llm_orders(self.index, line["order_n"], line["order_years"])
            if len(hits) == 1:
                independent |= hits
        accounts = _suppliers(self.index, sorted(independent))
        if accounts and self.history.ignores(email.sender_key):
            self.result.counts["sender_evidence_not_learned"] += 1
        self.history.add(email.sender_key, sent, accounts)
        for line in lines:
            if line["item_raw"] in self.index.catalogue:
                for account in sorted(who.accounts):
                    self.codes.learn(sent, account, line["supplier_item_code"], line["item_raw"])


def build_delay_events(
    emails: Iterable[EmailInput],
    index: PackageIndex,
    linking: LinkingConfig,
    sender_cfg: SenderConfig,
    *,
    own_domains: frozenset[str],
    mode: Mode = "strict",
) -> DelayEventsResult:
    """`delay_events` from the emails' readings, linked as of each email's send date.

    The result does not depend on the order of `emails`; it is recomputed whole every night
    (the learned maps improve as history grows; the readings stay insert-only)."""
    if mode not in ("strict", "silver"):
        raise ValueError(f"unknown mode {mode!r}")
    if index.cfg != linking:
        # candidates() reads index.cfg and the order fan-out reads `linking`: one config only
        raise ValueError("build the PackageIndex with the same LinkingConfig as the builder")
    return _Builder(index, linking, sender_cfg, own_domains, mode).run(emails)
