"""Synthetic supply chain for the impact engine: items, BOMs, customers, production, POs.

Deterministic by seed. Builds a year of background demand (customer lines → production orders
→ exploded BOM components → PO lines bucketed per component) plus named cases the engine tests
rely on (`previous-materials/docs-archive/impact-engine-plan.md` §3.6): the fan-out (1 supplier → 3
components → 4 production orders → 4 customers), stock covering / short / unknown, partial split,
ship vs arrival date, forwarder ETA, order-level event, two POs for one item, shared / phantom /
non-phantom BOMs, a BOM version change, a missing unit conversion and a customer line whose
production order does not exist yet (BOM demand). Delay events are added in `chain_events`.
All names and codes are invented.
"""

import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from innova_agent.fixtures.catalog import INTERMEDIARY_ACCOUNT, SupplierProfile, build_suppliers
from innova_agent.workdays import add_working_days, is_working_day

PoKey = tuple[str, str, str, str]
OPEN_ENDED = date(2999, 12, 31)
BOM_START = date(1900, 1, 1)
BUCKET_DAYS = 14
PROD_RELEASE_WD = 15  # production order created this many wd before its due date
PROD_START_WD = 5  # components needed this many wd before the production due date
CUSTOMER_DUE_GAP_WD = 3  # production due = customer due − 3 wd


@dataclass(frozen=True)
class ChainConfig:
    seed: int = 7
    start: date = date(2025, 1, 2)
    export_date: date = date(2025, 12, 31)
    anchor: date = date(2025, 6, 16)  # Monday: the named delay events are sent this week
    customer_lines_per_month: int = 30


@dataclass(frozen=True)
class Item:
    code: str
    kind: str  # component | kit (phantom) | sub (non-phantom sub-assembly) | product
    unit: str
    supplier: str | None = None  # main supplier (ar_forn) for bought components
    bom: str | None = None  # ar_coddb


@dataclass(frozen=True)
class BomLine:
    bom: str
    child: str
    qty: float
    unit: str
    valid_from: date = BOM_START
    valid_to: date = OPEN_ENDED


@dataclass(frozen=True)
class CustomerLine:
    key: PoKey
    customer: str
    item: str
    qty: float
    d_order: date
    requested: date
    confirmed: date | None

    @property
    def due(self) -> date:
        return self.confirmed or self.requested


@dataclass(frozen=True)
class ProdOrder:
    key: PoKey
    item: str
    qty: float
    d_order: date  # created (= d_plan_start = d_plan_end, as in the export)
    start: date  # components needed
    due: date  # d_original (Cyberplan due date)
    customer_line: PoKey | None
    account: str = "19010001"
    subcontracted: bool = False

    @property
    def header(self) -> str:
        return f"H{self.key[0]}{int(self.key[2]):08d}"


@dataclass(frozen=True)
class Demand:
    prod: PoKey
    seq: int
    component: str
    qty: float
    d_needed: date


@dataclass(frozen=True)
class PoLine:
    key: PoKey
    supplier: str
    item: str
    qty: float
    d_order: date
    d_original: date
    receipts: tuple[tuple[date, float], ...] = ()  # end state, by the export date


@dataclass
class World:
    cfg: ChainConfig
    suppliers: list[SupplierProfile]
    items: dict[str, Item] = field(default_factory=dict)
    bom_kind: dict[str, str] = field(default_factory=dict)  # bom code -> "S" | "N"
    bom_lines: list[BomLine] = field(default_factory=list)
    customers: list[str] = field(default_factory=list)
    customer_lines: list[CustomerLine] = field(default_factory=list)
    prod_orders: list[ProdOrder] = field(default_factory=list)
    demands: list[Demand] = field(default_factory=list)
    po_lines: list[PoLine] = field(default_factory=list)
    supplied_by: dict[tuple[PoKey, int], PoKey] = field(default_factory=dict)  # demand -> PO line
    stock: dict[str, float | None] = field(
        default_factory=dict
    )  # item -> free stock; None = unknown
    events: list[dict[str, object]] = field(default_factory=list)
    cases: dict[str, dict[str, object]] = field(default_factory=dict)


def working_day_on_or_before(day: date) -> date:
    while not is_working_day(day):
        day -= timedelta(days=1)
    return day


def code(prefix: str, a: str, n: str, r: str | None = None) -> str:
    base = f"{prefix}{a}{int(n):08d}"
    return base if r is None else f"{base} /{r}"


class _Builder:
    def __init__(self, cfg: ChainConfig) -> None:
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        suppliers = build_suppliers([self.rng.random() for _ in range(80)])
        self.w = World(cfg=cfg, suppliers=suppliers)
        self.buyers = [s for s in suppliers if s.account != INTERMEDIARY_ACCOUNT]
        self._n = {"O": 1000, "H": 20000, "R": 5000}

    def next_n(self, kind: str) -> str:
        self._n[kind] += 1
        return str(self._n[kind])

    # ---------------------------------------------------------------- items and BOMs
    def items(self) -> None:
        w, idx = self.w, 0
        fan, *others = self.buyers
        for i, f in enumerate(("A", "B", "C")):
            self._item(Item(f"F90010{i}{f}", "component", "NR", supplier=fan.account))
        for s_idx, sup in enumerate(others):
            for _ in range((3, 2, 1)[s_idx % 3]):
                idx += 1
                unit = {5: "MT", 9: "KG"}.get(idx, "NR")
                self._item(Item(f"C{100100 + idx * 7:06d}A", "component", unit, sup.account))
        comps = [c for c in w.items.values() if c.kind == "component" and c.code[0] == "C"]
        kits = []
        for k in range(2):
            kit = self._item(Item(f"K{51000 + k}AA", "kit", "NR", bom=f"K{51000 + k}AA"))
            self._bom(kit.bom or "", "S", [(comps[10 + 2 * k], 1.0), (comps[11 + 2 * k], 2.0)])
            kits.append(kit)
        sub = self._item(Item("M61000AA", "sub", "NR", bom="M61000AA"))
        self._bom("M61000AA", "N", [(comps[14], 1.0), (comps[15], 4.0)])
        self.products(comps, kits, sub)
        w.cases["unit_mismatch"] = {"item": comps[8].code, "item_unit": "KG", "bom_unit": "NR"}

    def products(self, comps: list[Item], kits: list[Item], sub: Item) -> None:
        w, rng = self.w, self.rng
        pool = comps[:8] + comps[9:10] + comps[18:]  # no duplicates with the fixed lines below
        for p in range(8):
            prod = self._item(Item(f"PD{812 + p * 4:04d}AA", "product", "NR"))
            picked = rng.sample(pool, 3)
            if p == 1:
                picked[0] = comps[8]  # the KG component, used per piece in the BOM
            lines = [(c, float(rng.randint(1, 3))) for c in picked]
            if p < 2:
                lines.append((kits[p], 1.0))
            if p == 3:
                lines.append((sub, 1.0))
            self._bom(prod.code, "S", lines)
            w.items[prod.code] = replace(prod, bom=prod.code)
        v1, v2 = comps[16], comps[17]
        w.bom_lines.extend(
            [
                BomLine("PD0828AA", v1.code, 1.0, "NR", valid_to=date(self.cfg.start.year, 5, 1)),
                BomLine("PD0828AA", v2.code, 1.0, "NR", valid_from=date(self.cfg.start.year, 5, 1)),
            ]
        )
        w.cases["bom_version"] = {"bom": "PD0828AA", "until": v1.code, "from": v2.code}
        self._item(Item("PD0840AB", "product", "NR", bom="PD0840AA"))  # shares PD0840AA's BOM
        w.cases["shared_bom"] = {"bom": "PD0840AA", "items": ["PD0840AA", "PD0840AB"]}
        w.cases["phantom_bom"] = {"item": "PD0812AA", "kit": kits[0].code}
        w.cases["non_phantom_bom"] = {"item": "PD0824AA", "sub": sub.code}
        fan = [c for c in w.items.values() if c.code.startswith("F9")]
        fan_boms = (
            [(fan[0], 1.0), (fan[1], 2.0)],
            [(fan[0], 1.0)],
            [(fan[1], 1.0), (fan[2], 1.0)],
            [(fan[2], 2.0)],
        )
        for i, pairs in enumerate(fan_boms):
            fp = f"FP{7100 + i:04d}AA"
            self._item(Item(fp, "product", "NR", bom=fp))
            self._bom(fp, "S", pairs)

    def duplicate_bom_child(self) -> None:
        """The same child twice in one BOM (real data, #20): two rows, two line numbers. Added
        after the demand is built, so the product is never ordered and the world is unchanged."""
        comps = [c for c in self.w.items.values() if c.kind == "component" and c.code[0] == "C"]
        self._item(Item("PD0852AA", "product", "NR", bom="PD0852AA"))
        self._bom("PD0852AA", "S", [(comps[18], 1.0), (comps[19], 1.0), (comps[18], 3.0)])
        self.w.cases["duplicate_bom_child"] = {
            "bom": "PD0852AA",
            "child": comps[18].code,
            "rows": 2,
        }

    def _item(self, item: Item) -> Item:
        self.w.items[item.code] = item
        return item

    def _bom(self, bom: str, kind: str, lines: list[tuple[Item, float]]) -> None:
        self.w.bom_kind[bom] = kind
        self.w.bom_lines.extend(BomLine(bom, c.code, q, "NR") for c, q in lines)

    def explode(self, item: str, qty: float, on: date) -> list[tuple[str, float]]:
        """Phantom-aware explosion valid on `on`: through kits ('S'), stop at 'N' sub-assemblies."""
        bom = self.w.items[item].bom
        out: list[tuple[str, float]] = []
        for line in self.w.bom_lines:
            if line.bom != bom or not line.valid_from <= on < line.valid_to:
                continue
            child = self.w.items[line.child]
            if child.kind == "kit":
                out.extend(self.explode(child.code, qty * line.qty, on))
            else:
                out.append((child.code, qty * line.qty))
        return out

    # ---------------------------------------------------------------- demand
    def customers(self) -> None:
        self.w.customers = [f"2100{c:03d}" for c in range(101, 113)]

    def customer_line(
        self,
        item: str,
        qty: float,
        d_order: date,
        requested: date,
        confirmed: date | None,
        customer: str | None = None,
    ) -> CustomerLine:
        n = self.next_n("R")
        line = CustomerLine(
            key=(str(d_order.year), "", n, "1"),
            customer=customer or self.rng.choice(self.w.customers),
            item=item,
            qty=qty,
            d_order=d_order,
            requested=requested,
            confirmed=confirmed,
        )
        self.w.customer_lines.append(line)
        return line

    def background_demand(self) -> None:
        cfg, rng = self.cfg, self.rng
        products = [c for c, i in self.w.items.items() if i.kind == "product" and c[0] == "P"]
        for month in range(1, 13):
            for _ in range(cfg.customer_lines_per_month):
                d_order = working_day_on_or_before(date(cfg.start.year, month, rng.randint(1, 28)))
                requested = d_order + timedelta(days=rng.randint(25, 45))
                confirmed = (
                    None if rng.random() < 0.1 else requested + timedelta(days=rng.randint(0, 7))
                )
                self.customer_line(
                    rng.choice(products), float(rng.randint(1, 8)), d_order, requested, confirmed
                )

    def production(self) -> None:
        for i, cl in enumerate(sorted(self.w.customer_lines, key=lambda c: c.key[2])):
            sub = i % 15 == 14
            self.prod_order(cl.item, cl.qty, cl, subcontracted=sub)
        for k in range(3):  # make-to-stock orders: no customer line
            due = working_day_on_or_before(date(self.cfg.start.year, 3 + 3 * k, 20))
            self.prod_order("PD0816AA", 5.0, None, due=due)
        export = self.cfg.export_date
        late = {o.key for o in self.w.prod_orders if o.d_order > export}
        self.w.prod_orders = [o for o in self.w.prod_orders if o.key not in late]
        self.w.demands = [d for d in self.w.demands if d.prod not in late]

    def prod_order(
        self,
        item: str,
        qty: float,
        cl: CustomerLine | None,
        *,
        due: date | None = None,
        created: date | None = None,
        subcontracted: bool = False,
    ) -> ProdOrder:
        if due is None:
            if cl is None:
                raise ValueError("a production order needs a due date or a customer line")
            due = add_working_days(working_day_on_or_before(cl.due), -CUSTOMER_DUE_GAP_WD)
        if created is None:
            created = add_working_days(due, -PROD_RELEASE_WD)
            if cl is not None:
                created = max(created, add_working_days(cl.d_order, 1))
        start = add_working_days(due, -PROD_START_WD)
        sup = self.rng.choice(self.buyers[1:]) if subcontracted else None
        order = ProdOrder(
            key=(str(created.year), "C" if subcontracted else "", self.next_n("H"), "1"),
            item=item,
            qty=qty,
            d_order=created,
            start=start,
            due=due,
            customer_line=cl.key if cl else None,
            account=sup.account if sup else "19010001",
            subcontracted=subcontracted,
        )
        self.w.prod_orders.append(order)
        for seq, (comp, q) in enumerate(self.explode(item, qty, start)):
            self.w.demands.append(Demand(order.key, seq, comp, q, start))
        return order

    # ---------------------------------------------------------------- supply
    def supply(self, skip: set[str]) -> None:
        """One PO line per component per 14-day bucket of need dates, grouped into POs."""
        by_comp: dict[str, list[Demand]] = {}
        for d in self.w.demands:
            if self.w.items[d.component].kind == "component" and d.component not in skip:
                by_comp.setdefault(d.component, []).append(d)
        planned: list[tuple[str, date, float, list[Demand]]] = []
        for comp, ds in sorted(by_comp.items()):
            buckets: dict[int, list[Demand]] = {}
            for d in ds:
                buckets.setdefault((d.d_needed - self.cfg.start).days // BUCKET_DAYS, []).append(d)
            for b in sorted(buckets.values(), key=lambda x: x[0].d_needed):
                need = min(x.d_needed for x in b)
                qty = float(5 * -(-sum(x.qty for x in b) // 5))
                planned.append((comp, need, qty, b))
        self._place_orders(planned)

    def _place_orders(self, planned: list[tuple[str, date, float, list[Demand]]]) -> None:
        pos: dict[tuple[str, date], list[tuple[str, date, float, list[Demand]]]] = {}
        for p in planned:
            sup = self.w.items[p[0]].supplier or ""
            d_original = working_day_on_or_before(p[1] - timedelta(days=2))
            lead = 20 + (self.buyers.index(self._sup(sup)) * 3) % 25
            d_order = working_day_on_or_before(d_original - timedelta(days=lead))
            week = d_order - timedelta(days=d_order.weekday())
            pos.setdefault((sup, week), []).append((p[0], d_original, p[2], p[3]))
        for (sup, week), lines in sorted(pos.items(), key=lambda x: (x[0][1], x[0][0])):
            d_order = working_day_on_or_before(week + timedelta(days=1))
            if d_order <= self.cfg.export_date:  # nothing the export could not know
                self.purchase_order(sup, d_order, lines)

    def purchase_order(
        self, supplier: str, d_order: date, lines: list[tuple[str, date, float, list[Demand]]]
    ) -> list[PoLine]:
        n, out = self.next_n("O"), []
        for r, (comp, d_original, qty, ds) in enumerate(lines, start=1):
            line = PoLine(
                (str(d_order.year), "", n, str(r)), supplier, comp, qty, d_order, d_original
            )
            self.w.po_lines.append(line)
            for d in ds:
                self.w.supplied_by[(d.prod, d.seq)] = line.key
            out.append(line)
        return out

    def _sup(self, account: str) -> SupplierProfile:
        return next(s for s in self.buyers if s.account == account)

    def receipts(self, fixed: dict[PoKey, tuple[tuple[date, float], ...]]) -> None:
        """End state: received on time, or late by the supplier's late rate; open after export."""
        out = []
        for line in self.w.po_lines:
            if line.key in fixed:
                rec = fixed[line.key]
            else:
                late = self.rng.random() < self._sup(line.supplier).late_rate
                shift = self.rng.randint(8, 30) if late else self.rng.randint(-3, 5)
                day = working_day_on_or_before(line.d_original + timedelta(days=shift))
                rec = ((day, line.qty),)
            out.append(
                replace(line, receipts=tuple(r for r in rec if r[0] <= self.cfg.export_date))
            )
        self.w.po_lines = out


def build_world(cfg: ChainConfig = ChainConfig()) -> World:  # noqa: B008
    from innova_agent.fixtures.chain_events import add_cases_and_events

    b = _Builder(cfg)
    b.items()
    b.customers()
    b.background_demand()
    return add_cases_and_events(b)
