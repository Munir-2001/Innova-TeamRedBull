"""Follow one delay email through every hop of the system (`make trace`).

Without `--event`: builds the synthetic package (`fixtures.chain_writer.write_contract`), takes
its fan-out email (1 supplier -> 3 components -> 4 production orders -> 4 customers), runs the
real code at every hop and writes `docs/follow-one-email.md`. `tests/test_trace_doc.py` re-runs
it in memory and fails `make test` when the page drifts.

With `--event KEY` (e.g. `announced-22`): opens the package in `--data-dir` (default DATA_DIR),
runs the day of that event and prints the same page to **stdout only**. This is how it runs on
the silver Mac for a real event: nothing is ever written to a file, and on a laptop the machine
lock refuses real data as everywhere else.

    uv run python scripts/trace.py                         # write docs/follow-one-email.md
    uv run python scripts/trace.py --check                 # exit 1 when the page is stale
    uv run python scripts/trace.py --event announced-22    # stdout only, any package
"""

import argparse
import json
import sys
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from innova_agent.api.events_schemas import EventCard
from innova_agent.config import get_settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.models import DayItem
from innova_agent.pipeline.options import PipelineOptions
from innova_agent.pipeline.run import run_daily_triage
from steps.s02_delay_event.clean import clean_line
from steps.s02_delay_event.extract import _parse
from steps.s02_delay_event.llm_v3 import V3Line
from steps.shared.data.contract_data import open_data
from steps.shared.engine.schema import EngineConfig, MarginT2
from steps.shared.llm.provider import FakeProvider

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs" / "follow-one-email.md"
CASE = "fan_out"
MARGIN_T2: MarginT2 = "median"  # the app's default (MARGIN_T2 in .env.example)
NONE = "—"
INTRO = (
    "How it works in 5 minutes: one delay email of the generated test fixtures, followed "
    "through every hop, with the real intermediate data the code produces at each one. Every "
    "code and date is invented (the fixtures' *fan-out* case: 1 supplier → 3 components → 4 "
    "production orders → 4 customers). On the live package, `make trace EVENT=<key>` prints "
    "the same page for a real event to the terminal only.\n"
)
SCREENSHOTS = ("today-light.png", "delay-event-light.png")
DELAY_COLUMNS = (
    "email_id", "line_no", "sent_date", "event_type", "reason_category", "order_n", "item",
    "quantity", "new_date", "date_kind", "split_status", "a", "s", "n", "r", "po_supplier",
    "d_original", "match_level", "match_confidence", "qty_used",
)  # fmt: skip


@dataclass(frozen=True)
class Trace:
    email_id: str
    as_of: date
    synthetic: bool
    delay_rows: tuple[dict[str, Any], ...]
    items: tuple[DayItem, ...]  # the email's items in Today order


# ---- running the real code ---------------------------------------------------------------------
def _trace(data_dir: Path, email_id: str | None, key: str | None) -> Trace:
    data = open_data(data_dir, EngineConfig(margin_t2=MARGIN_T2))
    try:
        if key is not None:
            event_id = int(key.rsplit("-", 1)[-1])
            event = data.event(event_id)
            if event is None and not key.startswith("predicted"):
                raise SystemExit(f"no event {key} in the package")
            as_of = event["as_of"] if event else None
            email_id = str(event["email_id"]) if event else None
        assert email_id is not None or key is not None
        rows = data.delay_events(email_id) if email_id else []
        if key is None:
            as_of = rows[0]["sent_date"]
        predicted = key is not None and key.startswith("predicted")
        if as_of is None:
            raise SystemExit(f"cannot find the day of {key}")
        run = run_daily_triage(data, as_of, PipelineOptions(include_predicted=predicted))
        synthetic = data.synthetic
    finally:
        data.close()
    items = tuple(i for i in run.items if (i.key == key if key else i.event.email_id == email_id))
    if not items:
        raise SystemExit(f"the day list of {as_of} has no item for {key or email_id}")
    return Trace(
        email_id=email_id or items[0].event.email_id,
        as_of=as_of,
        synthetic=synthetic,
        delay_rows=tuple({c: r.get(c) for c in DELAY_COLUMNS} for r in rows),
        items=items,
    )


def build_synthetic() -> Trace:
    with tempfile.TemporaryDirectory() as tmp:
        world, _ = write_contract(ChainConfig(), Path(tmp))
        return _trace(Path(tmp), str(world.cases[CASE]["email_id"]), None)


# ---- formatting ---------------------------------------------------------------------------------
def _v(value: object) -> str:
    if value is None:
        return NONE
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_v(c) for c in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def _code(rel: str, symbol: str) -> str:
    return f"[`{Path(rel).name}` → `{symbol}`](../{rel})"


A = "system/agent/src/innova_agent/"


def _email_text(t: Trace) -> str:
    """A synthetic email written from the package's delay facts (the package has no text)."""
    lines = [
        f"- riga {r['line_no']}: articolo {r['item']}, {_v(r['quantity'])} pz, nuova data di "
        f"consegna {r['new_date'].strftime('%d/%m/%Y')}"
        for r in t.delay_rows
    ]
    order = t.delay_rows[0]["order_n"]
    return (
        "    Oggetto: Ordine " + str(order) + " - nuove date di consegna\n\n"
        "    Buongiorno,\n    per un problema di capacità produttiva le seguenti righe "
        "dell'ordine "
        + str(order)
        + " slittano:\n"
        + "".join(f"    {line}\n" for line in lines)
        + "    Cordiali saluti\n"
    )


def _reading(t: Trace) -> dict[str, Any]:
    """The extraction in the LLM's output schema (prompt v3), built from the same facts."""
    return {
        "event_type": "delay_notice",
        "sender_role": "supplier",
        "affects_delivery": True,
        "reason_category": "production_capacity",
        "reason_summary": "capacità produttiva",
        "order_numbers": [str(t.delay_rows[0]["order_n"])],
        "supplier_refs": [],
        "lines": [
            {"order_number": str(r["order_n"]), "item_code": r["item"],
             "quantity": r["quantity"], "unit": "PZ",
             "new_date": r["new_date"].isoformat(), "date_kind": r["date_kind"]}
            for r in t.delay_rows
        ],
        "proposed_date": None,
        "confidence": "high",
    }  # fmt: skip


def _hop_extraction(t: Trace) -> str:
    fake = FakeProvider().extract_json("", "", {}, 1.0)
    reading = _parse(json.dumps(_reading(t)))  # the real schema check of the extraction step
    text = _email_text(t)
    cleaned = [
        clean_line(n, V3Line.model_validate(line.model_dump()), t.as_of, text)[0]
        for n, line in enumerate(reading.lines, start=1)
    ]
    return (
        "The app's fake provider (laptop, tests) never invents a fact; it returns an empty "
        "reading:\n\n```json\n" + json.dumps(json.loads(fake), indent=2) + "\n```\n\n"
        "On the silver Mac the local model returns a reading in this schema; here it is filled "
        "with the email's facts and passed through the real schema check (`_parse`) and the "
        "real line cleaning (`clean_line`):\n\n"
        + _table(
            ("line", "order", "item", "quantity", "new date", "date kind", "date status"),
            [
                (n, c.order_n, c.item, c.quantity, c.new_date, c.date_kind, c.date_status)
                for n, c in enumerate(cleaned, start=1)
            ],
        )  # fmt: skip
    )


def render(t: Trace) -> str:
    items = sorted(t.items, key=lambda i: i.event.line_no)
    first = t.items[0]
    links = [(i, link) for i in items for link in i.impact.links]
    parts: list[str] = [
        "# Follow one email through the system\n",
        "<!-- generated by `make trace`: do not edit by hand -->\n",
        INTRO
        if t.synthetic
        else f"Event trace on the package in use ({t.email_id}, {t.as_of}): "
        "printed to the terminal only, never written to a file.\n",
        "## Where the data goes\n",
        "```mermaid\nflowchart LR\n"
        '  subgraph SRC["Sources (Innova)"]\n    MAIL["purchasing mailbox"]\n'
        '    ERP["ERP views"]\n    CP["Cyberplan history"]\n  end\n'
        '  subgraph PKG["Contract package (parquet)"]\n    DE["delay_events"]\n'
        '    PO["po_lines"]\n    PROD["production_orders<br/>production_components"]\n'
        '    CUST["customer_lines<br/>prod_to_customer"]\n    PEG["mrp_pegging"]\n'
        '    BOM["bom_header, bom_line"]\n    RS["risk_scores"]\n    TT["time_terms"]\n  end\n'
        '  subgraph ENG["Engine outputs"]\n    EV["events"]\n    SDL["supply_demand_links"]\n'
        '    IL["impact_links"]\n    IE["impact_events"]\n    DAY["the day list"]\n  end\n'
        '  subgraph API["API"]\n    E1["GET /ui/events"]\n    E2["GET /ui/events/{key}, /links"]\n'
        '    E3["POST /ui/events/{key}/decision"]\n  end\n'
        '  subgraph UI["Screens"]\n    TODAY["Today"]\n    DET["Event detail"]\n  end\n'
        '  MAIL -->|"LLM extraction"| DE\n  ERP --> PO & PROD & CUST & BOM\n  CP --> PEG\n'
        "  ERP -->|risk model| RS\n  DE --> EV\n  PO --> EV\n  EV --> SDL\n  PROD --> SDL\n"
        "  CUST --> SDL\n  PEG --> SDL\n  BOM --> SDL\n  SDL --> IL --> IE\n  TT --> IL\n"
        "  RS --> DAY\n  IE --> DAY\n  DAY --> E1 --> TODAY\n  DAY --> E2 --> DET\n"
        '  DET --> E3 --> AUD[("audit_log")]\n```\n',
    ]

    def h(title: str, code: str) -> None:
        parts.append(f"## {title}\n\nCode: {code}\n")

    if t.synthetic:
        h(
            "Box 1 · Email in: the email arrives",
            _code("steps/s01_email_in/mailbox.py", "iter_messages"),
        )
        parts.append(
            "The test fixtures have no email text, so the trace writes one from the "
            "package's delay facts:\n\n" + _email_text(t)
        )
        h("Box 2 · Delay event: the LLM reads it (extraction JSON)",
          _code("steps/s02_delay_event/extract.py", "run_extract") + ", "
          + _code("steps/s02_delay_event/clean.py", "clean_line"))  # fmt: skip
        parts.append(_hop_extraction(t))
    h(
        "Box 2 · Delay event: the delay_events rows in the package",
        _code("steps/shared/data/base.py", "ChainData"),
    )
    parts.append(
        _table(DELAY_COLUMNS[:12], [[r[c] for c in DELAY_COLUMNS[:12]] for r in t.delay_rows])
    )
    h("Boxes 3–4 · PO line and new date",
      _code(A + "tools/find_po_line.py", "run") + ", "
      + _code("steps/s04_new_date/arrival.py", "delayed_arrivals"))  # fmt: skip
    parts.append(_table(
        ("PO line", "item", "qty", "original promise", "new date", "date kind",
         "expected arrival", "delay (days)", "link confidence"),
        [(f"{i.event.po_line.a}/{i.event.po_line.n} line {i.event.po_line.r}", i.event.item,
          i.event.qty_used, i.arrival.d_original, i.event.new_date, i.event.date_kind,
          ", ".join(f"{p.qty:g} on {p.on}" for p in i.arrival.arrivals), i.arrival.delay_days,
          i.link_confidence) for i in items],
    ))  # fmt: skip
    h("Box 5 · Stock and other supply",
      _code(A + "tools/stock_and_supply.py", "run") + ", "
      + _code("steps/s05_stock_and_other_supply/supply.py", "other_supply"))  # fmt: skip
    parts.append(
        "Stock is not read by the engine here: `STOCK_MODE=off` is the default (stock = 0, the "
        "stock-unknown mode). With `STOCK_MODE=on` the stock on hand at the end of the email day "
        "(our estimate, delivery warehouse of the delayed line) is one more arrival, with and "
        "without the delay (`steps/s05_stock_and_other_supply/stock.py`).\n\n"
        + _table(
            ("item", "stock in the package", "other open PO lines (line, original date, open qty)"),
            [
                (
                    i.event.item,
                    i.supply.stock,
                    "; ".join(
                        f"{s.po_line.n}/{s.po_line.r}, {s.d_original}, {s.open_qty:g}"
                        for s in i.supply.supply
                    )
                    or "none",
                )
                for i in items
            ],
        )  # fmt: skip
    )
    h("Box 5 · Allocation with and without the delay",
      _code("steps/s05_stock_and_other_supply/allocate.py", "allocate") + ", "
      + _code("steps/s05_stock_and_other_supply/shortage.py", "_level1"))  # fmt: skip
    parts.append(_table(
        ("item", "production order", "need date", "qty", "covered on (no delay)",
         "covered on (with delay)", "extra days short"),
        [(link.need_item, link.pn, link.need_date, link.qty_needed, link.cover_base,
          link.cover_new, link.delay_days)
         for _i, link in links if link.level == 1 or link.demand_source == "bom"],
    ))  # fmt: skip
    h("Boxes 6–7 · Production and customer orders: impact_links rows",
      _code("steps/pipeline/build_links.py", "build_links") + ", "
      + _code("steps/pipeline/impact_event.py", "_link_row"))  # fmt: skip
    parts.append(_table(
        ("event", "level", "need_item", "demand_source", "pn", "prod_item", "d_plan_end",
         "need_date", "delay_days", "new_completion", "cn", "customer", "customer_due",
         "customer_link_source", "t2_days", "customer_slack", "hit"),
        [(i.event_id, link.level, link.need_item, link.demand_source, link.pn, link.prod_item,
          link.d_plan_end, link.need_date, link.delay_days, link.new_completion, link.cn,
          link.customer, link.customer_due, link.customer_link_source, link.t2_days,
          link.customer_slack, link.hit) for i, link in links],
    ))  # fmt: skip
    h("Box 8 · Supplier score", _code(A + "tools/supplier_history.py", "run"))
    sup = first.supplier
    parts.append(
        "The urgency's Medium rule reads it; the fixtures' fan-out supplier has no line "
        "received before the email day, so its score is empty.\n\n"
        + _table(
            (
                "supplier",
                "lines received before as_of",
                "late share",
                "mean days late",
                "p80 re-slip",
            ),
            [(sup.supplier, sup.n_lines, sup.late_share, sup.mean_days_late, sup.p80_reslip_days)],
        )  # fmt: skip
    )
    h("Box 9 · Proposal: the impact_events row and the urgency",
      _code("steps/s09_proposal/proposal.py", "_event_row") + ", "
      + _code(A + "tools/propose_action.py", "run"))  # fmt: skip
    parts.append(_table(
        ("event", "item", "demands", "demands_hit", "prod_orders_hit", "customer_lines_hit",
         "short_qty", "worst_slack", "max_delay_days", "proposal", "partial_qty", "partial_by",
         "priority", "urgency"),
        [(i.event_id, s.item, s.demands, s.demands_hit, s.prod_orders_hit, s.customer_lines_hit,
          s.short_qty, s.worst_slack, s.max_delay_days, s.proposal, s.partial_qty, s.partial_by,
          s.priority, i.proposal.urgency) for i in items for s in (i.impact.summary,)],
    ))  # fmt: skip
    h("Box 10 · Planner decides: the JSON the Today screen receives",
      _code(A + "api/events.py", "events") + ", "
      + _code(A + "api/events_schemas.py", "EventCard"))  # fmt: skip
    card = EventCard.of(first).model_dump(mode="json")
    parts.append(
        f"`GET /ui/events?as_of={t.as_of}`: the first of {len(t.items)} cards of this email "
        "(the event detail, `GET /ui/events/{key}`, adds the links and the draft):\n\n"
        "```json\n" + json.dumps(card, indent=2, ensure_ascii=False) + "\n```\n"
    )
    h(
        "Box 10 · What the planner sees",
        "[Today](../system/web/src/app/%28app%29/page.tsx), "
        "[event detail](../system/web/src/app/%28app%29/events/%5Bkey%5D/page.tsx)",
    )
    parts.append(
        "Screenshots (test fixtures, `make screenshots`): "
        + ", ".join(f"[{n}](screenshots/presentation/{n})" for n in SCREENSHOTS)
        + ". The planner accepts, edits or rejects; the decision goes to the append-only "
        "audit log (" + _code(A + "tools/log_decision.py", "run") + "). Nothing is sent.\n"
    )
    return "\n".join(parts)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event", help="item key, e.g. announced-22: print to stdout only")
    parser.add_argument("--data-dir", help="package folder for --event (default: DATA_DIR)")
    parser.add_argument("--check", action="store_true", help="exit 1 when the page is stale")
    args = parser.parse_args(argv)
    if args.event:
        data_dir = Path(args.data_dir or get_settings().data_dir).expanduser()
        sys.stdout.write(render(_trace(data_dir, None, args.event)))
        return 0  # never writes a file: the event may be real data
    text = render(build_synthetic())
    if args.check:
        if not DOC.exists() or DOC.read_text("utf-8") != text:
            print(f"{DOC.name} is stale; run `make trace`", file=sys.stderr)
            return 1
        return 0
    DOC.write_text(text, "utf-8")
    print(f"wrote {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
