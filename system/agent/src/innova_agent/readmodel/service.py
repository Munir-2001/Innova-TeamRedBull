"""Builds the UI read API responses (docs/reference/ui-api-contract.md) from the store and the pure
domain rules. Per-as_of results are cached; a new data version gets a new service."""

import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import date, datetime, time
from typing import TypeVar
from zoneinfo import ZoneInfo

import holidays

from innova_agent.engine import priority
from innova_agent.llm.provider import FakeProvider, LLMProvider
from innova_agent.readmodel import followups as fu
from innova_agent.readmodel import schemas as s
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import LineView, build_view, is_at_risk, is_open
from innova_agent.readmodel.store import DataStore, Row
from innova_agent.workdays import add_working_days

ROME = ZoneInfo("Europe/Rome")
CACHE_SIZE = 64
THREAD_CONTEXT = 5
SEARCH_LINES = 8
SEARCH_OTHERS = 5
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
