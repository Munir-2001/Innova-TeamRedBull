"""Builds the UI read API responses (docs/ui-api-contract.md) from the store and the pure
domain rules. Per-as_of results are cached; a new data version gets a new service."""

import threading
from collections import OrderedDict, defaultdict
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

import holidays

from innova_agent.drafting import compose_reply
from innova_agent.engine import priority
from innova_agent.exports.labels import Lang
from innova_agent.exports.render import to_csv
from innova_agent.exports.tables import suppliers_table
from innova_agent.llm.provider import FakeProvider, LLMProvider
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel import schemas as s
from innova_agent.readmodel import supplier_stats
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import LineView, build_view, is_at_risk, is_open
from innova_agent.readmodel.store import DataStore, Row
from innova_agent.workdays import add_working_days, working_days_between

ROME = ZoneInfo("Europe/Rome")
CACHE_SIZE = 64
KPI_WEEKS = 8
TREND_WEEKS = 12
SENT_WINDOW_WD = 20
THREAD_CONTEXT = 5
TODAY_APPROVE = 5
TODAY_AT_RISK = 8
TODAY_WAITING = 10
AT_RISK_WEEK_WD = 5
SEARCH_LINES = 8
SEARCH_OTHERS = 5
NOT_FOLLOW_UPS = ("purchase_order", "cancellation", "reply")
SENT_TRIGGERS: dict[str, tuple[fu.Trigger, str]] = {
    "solicitation": ("no_confirmation", "Reminder sent"),
    "expedite_request": ("promise_after_need", "Expedite request"),
    "status_request": ("need_date_near", "Delivery check"),
}
OUTBOUND_SUMMARY = {
    "purchase_order": "Purchase order sent",
    "solicitation": "Reminder: asked for the order confirmation",
    "expedite_request": "Asked to bring the delivery forward",
    "status_request": "Asked to confirm the delivery date",
    "cancellation": "Line cancelled",
    "reply": "Innova answered the supplier",
}
EVENT_TITLES = {
    "order_confirmation": "Order confirmed",
    "new_delivery_date": "Delivery date",
    "delay_notice": "Delay notice",
    "shipping_notice": "Shipping notice",
    "arrival_notice": "Arrival notice",
    "partial_delivery": "Partial delivery",
    "anticipation": "Earlier delivery offer",
    "solicitation": "Supplier message",
    "cancellation": "Cancellation",
    "quality_issue": "Quality issue",
    "question_or_info": "Question",
    "purchase_order": "Purchase order sent",
    "expedite_request": "Expedite request",
    "status_request": "Delivery check",
    "reply": "Reply sent",
}

T = TypeVar("T")


class _LruCache:
    """LRU cache whose concurrent misses on one key build the value once: the layout and the
    page of one navigation ask for the same as_of in parallel, and every build is a full
    DuckDB load serialised on the store's connection."""

    def __init__(self, size: int) -> None:
        self.size = size
        self._data: OrderedDict[tuple[object, ...], object] = OrderedDict()
        self._lock = threading.Lock()
        self._building: dict[tuple[object, ...], threading.Lock] = {}

    def _hit(self, key: tuple[object, ...]) -> tuple[bool, object]:
        if key in self._data:
            self._data.move_to_end(key)
            return True, self._data[key]
        return False, None

    def get(self, key: tuple[object, ...], build: Callable[[], T]) -> T:
        with self._lock:
            found, value = self._hit(key)
            if found:
                return value  # type: ignore[return-value]
            key_lock = self._building.setdefault(key, threading.Lock())
        with key_lock:
            with self._lock:
                found, value = self._hit(key)
            if found:
                return value  # type: ignore[return-value]
            try:
                built = build()
                with self._lock:
                    self._data[key] = built
                    while len(self._data) > self.size:
                        self._data.popitem(last=False)
            finally:
                with self._lock:
                    if self._building.get(key) is key_lock:
                        del self._building[key]
        return built


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=ROME)


# Most severe first when listing the PO lines behind a customer delivery.
STATE_SEVERITY = {"overdue": 0, "confirmed_late": 1, "at_risk": 2, "awaiting_confirmation": 3,
                  "ordered": 4, "confirmed_on_time": 5}  # fmt: skip


class ReadService:
    def __init__(
        self, store: DataStore, cfg: RulesConfig, provider: LLMProvider | None = None
    ) -> None:
        self.provider: LLMProvider = provider or FakeProvider()
        self.store = store
        self.cfg = cfg
        self._cache = _LruCache(CACHE_SIZE)

    # -- cached building blocks -----------------------------------------------------------
    def open_views(self, as_of: date) -> list[LineView]:
        return self._cache.get(
            ("open", as_of), lambda: self._views(as_of, open_only=True, with_downstream=True)
        )

    def all_views(self, as_of: date) -> list[LineView]:
        return self._cache.get(
            ("all", as_of), lambda: self._views(as_of, open_only=False, with_downstream=False)
        )

    def candidates(self, as_of: date) -> list[fu.Candidate]:
        """Engine selection: trigger rules, then guards, most urgent (priority) first."""
        return self._cache.get(("cand", as_of), lambda: self._select(as_of))

    def _select(self, as_of: date) -> list[fu.Candidate]:
        from innova_agent.engine import guards

        views = self.open_views(as_of)
        found = [c for v in views if (c := fu.evaluate(v, self.cfg)) is not None]
        # Innova's own chasers in the data count toward the weekly cap (as_of-safe).
        start = add_working_days(as_of, -guards.WEEK_WD)
        sent = tuple((row["supplier"], row["sent_on"]) for row in self.store.chasers(start, as_of))
        return guards.apply(found, guards.History(sent=sent), self.cfg, as_of).kept

    def _views(self, as_of: date, *, open_only: bool, with_downstream: bool) -> list[LineView]:
        end = self.store.meta.data_end
        facts = self.store.load_facts(as_of, open_only=open_only, with_downstream=with_downstream)
        return [build_view(f, as_of, end, self.cfg) for f in facts]

    # -- mapping --------------------------------------------------------------------------
    def supplier_ref(self, account: str, group: str | None = None) -> s.SupplierRef:
        return s.SupplierRef(
            account=account,
            name=self.store.supplier_names.get(account),
            group=group or account[:4],
        )

    def item_ref(self, code: str) -> s.ItemRef:
        return s.ItemRef(code=code, description=self.store.item_descriptions.get(code))

    def row(self, view: LineView) -> s.LineRow:
        f = view.facts
        last = next((e for e in reversed(f.emails) if e.direction != "other"), None)
        return s.LineRow(
            key=f.key,
            display=f.display,
            a=f.a,
            s=f.s,
            n=f.n,
            r=f.r,
            order_code=f.order_code,
            supplier=self.supplier_ref(f.supplier, f.supplier_group),
            item=self.item_ref(f.item),
            qty=f.qty,
            d_order=f.d_order,
            need_date=f.need_date,
            need_wd=view.need_wd,
            promise=s.PromiseOut(**view.promise.__dict__),
            gap_wd=view.gap_wd,
            state=view.state,
            risk=s.Risk(
                score=view.risk_score,
                reasons=[s.RiskReasonOut(code=r.code, text=r.text) for r in view.reasons],
            ),
            downstream=s.Downstream(
                prod_orders=f.prod_orders,
                customer_lines=f.customer_lines,
                earliest_customer_due=f.earliest_customer_due,
            ),
            last_email=None
            if last is None
            else s.LastEmail(
                email_id=last.email_id,
                sent_at=last.sent_at,
                direction=last.direction,
                summary=self._summary(last.direction, last.event, last.summary),
            ),
            thread=s.Thread(state=view.thread_state, since=view.thread_since),
        )

    def lite(self, view: LineView) -> s.LineLite:
        f = view.facts
        return s.LineLite(
            key=f.key,
            display=f.display,
            supplier=self.supplier_ref(f.supplier, f.supplier_group),
            item=self.item_ref(f.item),
            qty=f.qty,
            need_date=f.need_date,
            state=view.state,
        )

    @staticmethod
    def _summary(direction: str, event: str | None, summary: str | None) -> str | None:
        if direction == "innova_to_supplier":
            return OUTBOUND_SUMMARY.get(event or "", summary)
        return summary

    def _thread(self, view: LineView, until: datetime | None = None) -> list[s.ThreadEmail]:
        """The last THREAD_CONTEXT emails of the line, optionally only those sent by `until`."""
        emails = [
            e
            for e in view.facts.emails
            if e.direction != "other" and (until is None or e.sent_at <= until)
        ][-THREAD_CONTEXT:]
        return [
            s.ThreadEmail(
                email_id=e.email_id,
                sent_at=e.sent_at,
                direction=e.direction,
                summary=self._summary(e.direction, e.event, e.summary),
            )
            for e in emails
        ]

    def _facts(self, view: LineView) -> s.Facts:
        f = view.facts
        return s.Facts(
            po=f.display.split("·")[0],
            line=f.r,
            item=f.item,
            qty=f.qty,
            need_date=f.need_date,
            last_promise=view.promise.date,
        )

    def followup(self, candidate: fu.Candidate) -> s.FollowUp:
        view = candidate.view
        language = fu.language_for(view.facts.supplier_group)
        subject, body = fu.render(view, candidate.trigger, language)
        return s.FollowUp(
            id=f"{view.facts.key}:{candidate.trigger}",
            status="to_approve",
            trigger=candidate.trigger,
            trigger_label=candidate.label,
            line=self.lite(view),
            language=language,
            subject=subject,
            body=body,
            facts=self._facts(view),
            created_on=candidate.fired_on,
            thread=self._thread(view),
            stage=candidate.stage,
            priority=priority.score(view),
        )

    # -- endpoints ------------------------------------------------------------------------
    def meta(self, today: date) -> s.MetaResponse:
        m = self.store.meta
        return s.MetaResponse(
            today=today,
            data_start=m.data_start,
            data_end=m.data_end,
            synthetic=m.synthetic,
            need_date_source="d_original",
        )

    def lines(
        self,
        as_of: date,
        *,
        scope: str = "at_risk",
        horizon_wd: int | None = None,
        suppliers: list[str] | None = None,
        group: str | None = None,
        states: list[str] | None = None,
        risk_min: int | None = None,
        q: str | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> s.LinesResponse:
        horizon = self.cfg.horizon_wd if horizon_wd is None else horizon_wd
        if scope == "all":
            # all_views skips the downstream join (it is costly over every line); reuse the
            # open views, which carry it, so an open line shows the same counts in every scope.
            with_downstream = {v.facts.key: v for v in self.open_views(as_of)}
            views = [with_downstream.get(v.facts.key, v) for v in self.all_views(as_of)]
        else:
            views = self.open_views(as_of)
            if scope == "at_risk":
                views = [v for v in views if is_at_risk(v, horizon, self.cfg)]
        views = self._filter(views, suppliers, group, states, risk_min, q)
        # Biggest gap first within a need date; no promise sorts last (a gap of 0 is a gap).
        views.sort(
            key=lambda v: (
                v.facts.need_date,
                -(v.gap_wd if v.gap_wd is not None else -10_000),
                v.facts.key,
            )
        )
        page = views[offset : offset + limit]
        return s.LinesResponse(as_of=as_of, total=len(views), items=[self.row(v) for v in page])

    def _filter(
        self,
        views: list[LineView],
        suppliers: list[str] | None,
        group: str | None,
        states: list[str] | None,
        risk_min: int | None,
        q: str | None,
    ) -> list[LineView]:
        result = list(views)
        if suppliers:
            result = [v for v in result if v.facts.supplier in suppliers]
        if group:
            result = [v for v in result if v.facts.supplier_group == group]
        if states:
            result = [v for v in result if v.state in states]
        if risk_min is not None:
            result = [v for v in result if (v.risk_score or 0) >= risk_min]
        if q:
            needle = q.lower()
            result = [v for v in result if needle in self._haystack(v)]
        return result

    def _haystack(self, view: LineView) -> str:
        f = view.facts
        name = self.store.supplier_names.get(f.supplier, "")
        return " ".join((f.display, f.order_code, f.item, f.supplier, name)).lower()

    def line_detail(self, key: str, as_of: date) -> s.LineDetail | None:
        facts = self.store.load_facts(as_of, keys=[key])
        if not facts:
            return None
        view = build_view(facts[0], as_of, self.store.meta.data_end, self.cfg)
        prods, customers = self.store.downstream_detail(view.facts, as_of)
        candidate = fu.evaluate(view, self.cfg) if is_open(view.facts, as_of) else None
        return s.LineDetail(
            **self.row(view).model_dump(),
            warehouse=view.facts.warehouse,
            price=view.facts.price,
            received_on=view.received_on,
            promises=[s.PromisePointOut(**p.__dict__) for p in view.history],
            timeline=self._timeline(view),
            downstream_detail=s.DownstreamDetail(
                prod_orders=[s.ProdOrderOut(**p) for p in prods],
                customer_lines=[s.CustomerLineOut(**c) for c in customers],
            ),
            followups=[self.followup(candidate)] if candidate else [],
        )

    def _timeline(self, view: LineView) -> list[s.TimelineEntry]:
        f, as_of = view.facts, view.as_of
        entries = [
            s.TimelineEntry(
                id="erp:order", at=_midnight(f.d_order), kind="erp", event="order_placed",
                title="Order placed", summary=f"Need date {f.need_date:%d %b %Y}",
                confidence=None, email_id=None,
            )
        ]  # fmt: skip
        if f.d_first_receipt and f.d_first_receipt <= as_of and f.d_first_receipt != f.d_received:
            entries.append(self._erp("erp:first_receipt", f.d_first_receipt, "Partial receipt"))
        if view.received_on:
            entries.append(self._erp("erp:receipt", view.received_on, "Received"))
        erp_due = next((p for p in view.history if p.source == "erp"), None)
        if erp_due is not None:
            entries.append(
                s.TimelineEntry(
                    id="erp:due", at=_midnight(erp_due.known_on), kind="erp",
                    event="due_changed", title="ERP delivery date",
                    summary=f"ERP date set to {erp_due.date:%d %b %Y}", confidence=None,
                    email_id=None,
                )
            )  # fmt: skip
        for e in f.emails:
            if e.direction == "other":
                continue
            entries.append(
                s.TimelineEntry(
                    id=f"email:{e.email_id}",
                    at=e.sent_at,
                    kind="email_in" if e.direction == "supplier_to_innova" else "email_out",
                    event=e.event or "other",
                    title=EVENT_TITLES.get(e.event or "", "Email"),
                    summary=self._summary(e.direction, e.event, e.summary),
                    confidence=e.link_confidence,
                    email_id=e.email_id,
                )
            )
        return sorted(entries, key=lambda t: (t.at, t.id))

    @staticmethod
    def _erp(entry_id: str, day: date, title: str) -> s.TimelineEntry:
        return s.TimelineEntry(
            id=entry_id, at=_midnight(day), kind="erp", event="receipt", title=title,
            summary=None, confidence=None, email_id=None,
        )  # fmt: skip

    def queued(self, rows: list[Any], as_of: date) -> list[s.FollowUp]:
        """Persisted follow-ups (engine runs) as API items; lines unknown at as_of are skipped."""
        keys = sorted({r.key for r in rows})
        views = (
            {
                v.facts.key: v
                for v in (
                    build_view(f, as_of, self.store.meta.data_end, self.cfg)
                    for f in self.store.load_facts(as_of, keys=keys, with_downstream=True)
                )
            }
            if keys
            else {}
        )
        items = []
        for r in rows:
            view = views.get(r.key)
            if view is None:
                continue
            items.append(
                s.FollowUp(
                    id=str(r.id), status="sent" if r.status == "sent" else "to_approve",
                    trigger=r.trigger, trigger_label=r.label, line=self.lite(view),
                    language=r.language, subject=r.subject, body=r.body,
                    facts=self._facts(view), created_on=r.fired_on, thread=self._thread(view),
                    stage=r.stage, priority=r.priority,
                )
            )  # fmt: skip
        return items

    def followups(self, as_of: date, status: str) -> s.FollowUpsResponse:
        if status == "sent":
            return s.FollowUpsResponse(as_of=as_of, items=self._sent(as_of))
        return s.FollowUpsResponse(
            as_of=as_of, items=[self.followup(c) for c in self.candidates(as_of)]
        )

    def _sent(self, as_of: date) -> list[s.FollowUp]:
        start = add_working_days(as_of, -SENT_WINDOW_WD)
        rows = self.store.outbound(start, as_of, NOT_FOLLOW_UPS)
        if not rows:
            return []
        keys = sorted({r["key"] for r in rows})
        views = {
            v.facts.key: v
            for v in (
                build_view(f, as_of, self.store.meta.data_end, self.cfg)
                for f in self.store.load_facts(as_of, keys=keys, with_downstream=False)
            )
        }
        items = []
        for row in rows:
            view = views.get(row["key"])
            if view is None:
                continue
            trigger, label = SENT_TRIGGERS.get(row["event"] or "", ("no_reply", "Follow-up sent"))
            items.append(
                s.FollowUp(
                    id=f"sent:{row['email_id']}",
                    status="sent",
                    trigger=trigger,
                    trigger_label=label,
                    line=self.lite(view),
                    language=fu.language_for(view.facts.supplier_group),
                    subject=row["subject"] or "",
                    body=row["body"] or "",
                    facts=self._facts(view),
                    created_on=row["sent_on"],
                    thread=self._thread(view, until=row["sent_at"]),
                )
            )
        return items

    def inbox(self, as_of: date) -> s.InboxResponse:
        return s.InboxResponse(as_of=as_of, items=self._inbox_items(as_of))

    def _inbox_items(self, as_of: date) -> list[s.InboxItem]:
        items = []
        for view in self.open_views(as_of):
            if not self._waits_on_us(view) or view.thread_since is None:
                continue
            waiting = [
                e
                for e in view.facts.emails
                if e.direction == "supplier_to_innova" and e.sent_on >= view.thread_since
            ]
            language = fu.language_for(view.facts.supplier_group)
            items.append(
                s.InboxItem(
                    line=self.lite(view),
                    thread_id=waiting[-1].thread_id if waiting else "",
                    since=view.thread_since,
                    age_wd=working_days_between(view.thread_since, as_of),
                    emails=[
                        s.InboxEmail(
                            email_id=e.email_id,
                            sent_at=e.sent_at,
                            event_type=e.event or "other",
                            summary=e.summary,
                        )
                        for e in waiting
                    ],
                    suggested_reply=s.SuggestedReply(
                        language=language, body=compose_reply(view, language, self.provider).body
                    ),
                )
            )
        return sorted(items, key=lambda i: (i.since, i.line.key))

    @staticmethod
    def _waits_on_us(view: LineView) -> bool:
        """Same rule as `_inbox_items`, without building the items (and their reply drafts)."""
        return view.thread_state == "waiting_on_innova" and view.thread_since is not None

    def counts(self, as_of: date) -> s.CountsResponse:
        """Sidebar badges: one as_of, instead of the eight weeks of KPIs `/today` computes."""
        return s.CountsResponse(
            as_of=as_of,
            followups=len(self.candidates(as_of)),
            inbox=sum(self._waits_on_us(v) for v in self.open_views(as_of)),
        )

    def _kpi_values(self, as_of: date) -> dict[str, int]:
        views = self.open_views(as_of)
        return {
            "to_approve": len(self.candidates(as_of)),
            "waiting_on_supplier": sum(v.thread_state == "waiting_on_supplier" for v in views),
            "waiting_on_us": sum(self._waits_on_us(v) for v in views),
            "at_risk": sum(is_at_risk(v, self.cfg.horizon_wd, self.cfg) for v in views),
        }

    def today(self, as_of: date) -> s.TodayResponse:
        points = [
            self._kpi_values(as_of - timedelta(days=7 * k)) for k in range(KPI_WEEKS - 1, -1, -1)
        ]
        kpis = {
            name: s.Kpi(
                value=points[-1][name],
                delta=points[-1][name] - points[-2][name],
                series=[p[name] for p in points],
            )
            for name in points[-1]
        }
        views = self.open_views(as_of)
        week = [v for v in views if is_at_risk(v, AT_RISK_WEEK_WD, self.cfg)][:TODAY_AT_RISK]
        waiting = sorted(
            (v for v in views if v.thread_state == "waiting_on_supplier" and v.thread_since),
            key=lambda v: (v.thread_since, v.facts.key),
        )[:TODAY_WAITING]
        inbox = self._inbox_items(as_of)
        return s.TodayResponse(
            as_of=as_of,
            greeting=s.Greeting(weekday=f"{as_of:%A}", date=f"{as_of.day} {as_of:%B}"),
            kpis=s.Kpis(**kpis),
            suppliers_waiting_on_us=len({i.line.supplier.account for i in inbox}),
            approve_now=[self.followup(c) for c in self.candidates(as_of)[:TODAY_APPROVE]],
            at_risk_week=[self.row(v) for v in week],
            waiting_on_supplier=[
                s.WaitingLine(
                    **self.row(v).model_dump(),
                    waiting_wd=working_days_between(v.thread_since, as_of) if v.thread_since else 0,
                )
                for v in waiting
            ],
        )

    def customer_deliveries(self, as_of: date) -> s.CustomerDeliveriesResponse:
        """Reverse impact view: customer lines that wait on PO lines at risk, earliest due first."""
        at_risk = {
            v.facts.key: v
            for v in self.open_views(as_of)
            if is_at_risk(v, self.cfg.horizon_wd, self.cfg)
        }
        grouped: dict[str, list[Row]] = {}
        for link in self.store.customer_links(list(at_risk), as_of):
            grouped.setdefault(link["customer_line"], []).append(link)
        items = []
        for line_id, links in grouped.items():
            views = sorted(
                (at_risk[x["key"]] for x in links),
                key=lambda v: (STATE_SEVERITY.get(v.state, 9), -(v.gap_wd or -10_000)),
            )
            gaps = [v.gap_wd for v in views if v.gap_wd is not None]
            first = links[0]
            items.append(
                s.CustomerDelivery(
                    customer_line=line_id,
                    customer=s.SupplierRef(account=first["customer"], name=None, group=""),
                    due=min((x["due"] for x in links if x["due"]), default=None),
                    product=first["product"],
                    lines_at_risk=len(views),
                    worst_state=views[0].state,
                    worst_gap_wd=max(gaps) if gaps else None,
                    lines=[self.lite(v) for v in views[:5]],
                )
            )
        items.sort(key=lambda i: (i.due is None, i.due or as_of, i.customer_line))
        return s.CustomerDeliveriesResponse(as_of=as_of, total=len(items), items=items)

    def _supplier_rows(self, as_of: date) -> list[s.SupplierRow]:
        stats = supplier_stats.compute(self.all_views(as_of))
        open_by_supplier: dict[str, list[LineView]] = defaultdict(list)
        for view in self.open_views(as_of):
            open_by_supplier[view.facts.supplier].append(view)
        affected: dict[str, set[str]] = {}
        for delivery in self.customer_deliveries(as_of).items:
            for line in delivery.lines:
                affected.setdefault(line.supplier.account, set()).add(delivery.customer_line)
        rows = []
        for account, group in self.store.suppliers():
            st = stats.get(account)
            mine = open_by_supplier.get(account, [])
            rows.append(
                s.SupplierRow(
                    **self.supplier_ref(account, group).model_dump(),
                    open_lines=len(mine),
                    at_risk=sum(is_at_risk(v, self.cfg.horizon_wd, self.cfg) for v in mine),
                    received_lines=st.received_lines if st else 0,
                    late_rate=st.late_rate if st else None,
                    median_reply_wd=st.median_reply_wd if st else None,
                    confirmation_lag_wd=st.confirmation_lag_wd if st else None,
                    warning_lead_wd=st.warning_lead_wd if st else None,
                    revised_promise_reliability=st.revised_promise_reliability if st else None,
                    customer_deliveries_affected=len(affected.get(account, ())),
                )
            )
        return rows

    def suppliers_csv(self, as_of: date, lang: Lang = "it") -> bytes:
        """Supplier KPIs as CSV in `lang` (headers, decimal mark, `;` in Italian, UTF-8 BOM), as
        the Today and decision exports: account and group only, never a name (spec Phase 4)."""
        rows = [r.model_dump() for r in self.suppliers(as_of).items]
        return to_csv(suppliers_table(rows, lang, as_of), lang)

    def suppliers(self, as_of: date) -> s.SuppliersResponse:
        rows = self._cache.get(("suppliers", as_of), lambda: self._supplier_rows(as_of))
        return s.SuppliersResponse(as_of=as_of, items=rows)

    def supplier(self, account: str, as_of: date) -> s.SupplierDetail | None:
        row = next((r for r in self.suppliers(as_of).items if r.account == account), None)
        if row is None:
            return None
        mine = [v for v in self.all_views(as_of) if v.facts.supplier == account]
        open_rows = [v for v in self.open_views(as_of) if v.facts.supplier == account]
        return s.SupplierDetail(
            **row.model_dump(),
            trend=[
                s.TrendPoint(week=week, late_rate=rate, received=n)
                for week, rate, n in supplier_stats.weekly_trend(mine, as_of, TREND_WEEKS)
            ],
            reasons=[
                s.ReasonCount(category=c, count=n) for c, n in supplier_stats.reason_counts(mine)
            ],
            open_line_items=[self.row(v) for v in open_rows],
        )

    def search(self, q: str, as_of: date) -> s.SearchResponse:
        needle = q.strip()
        if not needle:
            return s.SearchResponse(lines=[], suppliers=[], items=[])
        keys = self.store.search_keys(needle, as_of, SEARCH_LINES)
        facts = self.store.load_facts(as_of, keys=keys, with_downstream=False) if keys else []
        end = self.store.meta.data_end
        lines = [self.lite(build_view(f, as_of, end, self.cfg)) for f in facts]
        low = needle.lower()
        suppliers = [
            self.supplier_ref(account, group)
            for account, group in self.store.suppliers()
            if low in account or low in self.store.supplier_names.get(account, "").lower()
        ][:SEARCH_OTHERS]
        items = [self.item_ref(code) for code in self.store.items(needle, SEARCH_OTHERS)]
        return s.SearchResponse(lines=lines, suppliers=suppliers, items=items)

    def settings_overview(self, as_of: date, users: list[s.UserOut]) -> s.SettingsOverview:
        fired: set[tuple[str, str]] = set()
        for k in range(5):
            day = add_working_days(as_of, -k)
            fired |= {(c.view.facts.key, c.trigger) for c in self.candidates(day)}
        preview = {trigger: 0 for trigger in fu.PRIORITY}
        for _key, trigger in fired:
            preview[trigger] += 1  # type: ignore[index]
        names = self.store.suppliers()
        groups = dict(names)
        return s.SettingsOverview(
            thresholds=s.Thresholds(**self.cfg.thresholds()),
            preview_last_week=preview,
            do_not_chase=[
                self.supplier_ref(a, groups.get(a)) for a in sorted(self.cfg.do_not_chase)
            ],
            holidays=sorted(holidays.country_holidays("IT", years=as_of.year)),
            users=users,
        )
