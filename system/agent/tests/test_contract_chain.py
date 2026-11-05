"""Synthetic contract package: schema = silver contract, named chain cases, as_of sanity."""

import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest

from innova_agent.fixtures.catalog import INTERMEDIARY_ACCOUNT
from innova_agent.fixtures.chain_tables import (
    RISK_HONEST_SET,
    RISK_IN_SAMPLE_SET,
    RISK_MODEL_VERSION,
    RISK_REASONS,
    RISK_SLIP_DAYS,
    build_contract_tables,
    honest_from,
)
from innova_agent.fixtures.chain_world import ChainConfig, World, build_world
from steps.shared.contract import schema as cs

CFG = ChainConfig()
Rows = list[dict[str, object]]
CONTRACT_DOC = Path(__file__).resolve().parents[3] / "docs" / "reference" / "data-contract.md"
PART_A_TABLES = [t.name for t in cs.TABLES if not t.optional]


@pytest.fixture(scope="module")
def world() -> World:
    return build_world(CFG)


@pytest.fixture(scope="module")
def tables(world: World) -> dict[str, Rows]:
    return build_contract_tables(world)


def _key(row: dict[str, object], cols: tuple[str, ...] = cs.PO_KEY) -> tuple[str, ...]:
    return tuple(str(row[c]) for c in cols)


def _doc_columns() -> dict[str, list[tuple[str, str]]]:
    """Column name and type per table from Part A of docs/reference/data-contract.md."""
    out: dict[str, list[tuple[str, str]]] = {}
    current = None
    for line in CONTRACT_DOC.read_text("utf-8").split("# Part B")[0].splitlines():
        if line.startswith("## "):
            current = line[3:].split(" ")[0]
            out[current] = []
        elif current and line.startswith("| ") and not line.startswith(("| column", "|---")):
            cells = [c.strip() for c in line.strip("|").split("|")]
            out[current].append((cells[0], cells[1]))
    return out


@pytest.mark.skipif(not CONTRACT_DOC.is_file(), reason="data-contract.md not present")
@pytest.mark.parametrize("table", PART_A_TABLES)
def test_schema_matches_the_silver_contract(table: str) -> None:
    doc = _doc_columns()[table]
    spec = cs.BY_NAME[table]
    # app-side optional columns (Part B, e.g. item_master.ar_famprod) are not in silver's Part A
    columns = tuple((c, k) for c, k in spec.columns if c not in spec.optional_columns)
    assert [c for c, _ in columns] == [c for c, _ in doc]
    for (col, kind), (_c, doc_type) in zip(columns, doc, strict=True):
        allowed = cs.DUCKDB_TYPES[kind] | ({"HUGEINT"} if kind == cs.I64 else set())
        assert doc_type in allowed, (table, col, doc_type)


def test_every_table_is_produced_with_its_schema(tables: dict[str, Rows]) -> None:
    assert set(tables) == {t.name for t in cs.TABLES}
    for name, rows in tables.items():
        assert rows, name
        assert set(rows[0]) == {c for c, _ in cs.BY_NAME[name].columns}, name


def test_generation_is_deterministic(tables: dict[str, Rows]) -> None:
    assert build_contract_tables(build_world(CFG)) == tables


def test_suppliers_components_and_shared_demand(world: World, tables: dict[str, Rows]) -> None:
    assert len(world.suppliers) == 20
    comps_by_supplier: dict[str, set[str]] = defaultdict(set)
    for row in tables["po_lines"]:
        comps_by_supplier[str(row["supplier"])].add(str(row["item"]))
    assert len(comps_by_supplier) >= 15
    assert INTERMEDIARY_ACCOUNT not in comps_by_supplier  # the forwarder never supplies
    assert max(len(v) for v in comps_by_supplier.values()) >= 3
    orders_by_comp: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for row in tables["production_components"]:
        orders_by_comp[str(row["component"])].add(_key(row, ("a", "s", "n")))
    assert max(len(v) for v in orders_by_comp.values()) >= 10
    assert len(tables["prod_to_customer"]) >= 300


def test_fan_out_case(world: World, tables: dict[str, Rows]) -> None:
    case = world.cases["fan_out"]
    events = [e for e in tables["delay_events"] if e["email_id"] == case["email_id"]]
    assert len(events) == 3
    assert {e["po_supplier"] for e in events} == {case["supplier"]}
    components = {e["item"] for e in events}
    assert components == set(case["components"])  # type: ignore[arg-type]
    orders = {
        _key(r, ("a", "s", "n"))
        for r in tables["production_components"]
        if r["component"] in components
    }
    assert len(orders) == 4
    links = [r for r in tables["prod_to_customer"] if _key(r, ("a", "s", "n")) in orders]
    customer_keys = {(r["ic_a"], "", r["ic_n"], r["ic_r"]) for r in links}
    customers = {
        r["customer"]
        for r in tables["customer_lines"]
        if _key(r) in {tuple(map(str, k)) for k in customer_keys}
    }
    assert len(customer_keys) == 4 and len(customers) == 4
    fed = defaultdict(set)
    for r in tables["production_components"]:
        if r["component"] in components:
            fed[r["component"]].add(_key(r, ("a", "s", "n")))
    assert max(len(v) for v in fed.values()) == 2  # one component feeds two orders
    for e in events:
        assert e["new_date"] > max(  # type: ignore[operator]
            r["d_needed"] for r in tables["production_components"] if r["component"] == e["item"]
        )


def _stock_at(tables: dict[str, Rows], item: str) -> list[float]:
    return [float(str(r["on_hand"])) for r in tables["stock_projection"] if r["item"] == item]


def test_stock_cases(world: World, tables: dict[str, Rows]) -> None:
    covered = str(world.cases["stock_covered"]["item"])
    demand = sum(
        float(str(r["qty_required"]))
        for r in tables["production_components"]
        if r["component"] == covered
    )
    assert min(_stock_at(tables, covered)) >= demand
    assert set(_stock_at(tables, str(world.cases["stock_short"]["item"]))) == {0.0}
    assert _stock_at(tables, str(world.cases["stock_unknown"]["item"])) == []
    for comp in world.cases["fan_out"]["components"]:  # type: ignore[attr-defined]
        assert set(_stock_at(tables, comp)) == {0.0}
    kinds = {None if v is None else ("zero" if v == 0 else "some") for v in world.stock.values()}
    assert kinds == {None, "zero", "some"}


def _event(world: World, tables: dict[str, Rows], case: str) -> dict[str, object]:
    email = world.cases[case]["email_id"]
    rows = [e for e in tables["delay_events"] if e["email_id"] == email]
    assert len(rows) == 1, case
    return rows[0]


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("partial_split", {"event_type": "partial_delivery", "split_status": "split"}),
        ("forwarder_eta", {"sender_role": "forwarder", "date_kind": "arrival"}),
        ("ship_date", {"date_kind": "ship"}),
        ("medium_confidence", {"match_confidence": "medium", "match_level": "supplier_item_multi"}),
        ("on_time_confirmation", {"event_type": "order_confirmation", "affects_delivery": False}),
        ("anticipation", {"event_type": "anticipation"}),
        ("stock_short", {"event_scope": "line", "match_confidence": "high"}),
    ],
)
def test_event_cases(
    world: World, tables: dict[str, Rows], case: str, expected: dict[str, object]
) -> None:
    row = _event(world, tables, case)
    assert {k: row[k] for k in expected} == expected


def test_partial_split_and_forwarder_details(world: World, tables: dict[str, Rows]) -> None:
    split = _event(world, tables, "partial_split")
    assert float(str(split["qty_now"])) + float(str(split["qty_later"])) == split["qty_used"]
    assert split["date_now"] < split["date_later"]  # type: ignore[operator]
    fwd = _event(world, tables, "forwarder_eta")
    assert fwd["supplier_tag"] == INTERMEDIARY_ACCOUNT[-4:] != str(fwd["po_supplier"])[-4:]
    early = _event(world, tables, "anticipation")
    assert early["new_date"] < early["d_original"]  # type: ignore[operator]


def test_order_level_event(world: World, tables: dict[str, Rows]) -> None:
    case = world.cases["order_level"]
    rows = [e for e in tables["delay_events"] if e["email_id"] == case["email_id"]]
    assert 2 <= len(rows) <= 3
    assert {e["event_scope"] for e in rows} == {"order"}
    assert len({_key(e, ("a", "s", "n")) for e in rows}) == 1
    assert {e["item"] for e in rows} == {None}


def test_two_pos_for_one_item(world: World, tables: dict[str, Rows]) -> None:
    case = world.cases["two_pos_one_item"]
    delayed = _event(world, tables, "two_pos_one_item")
    other = next(r for r in tables["po_lines"] if _key(r) == tuple(case["other_po_line"]))  # type: ignore[arg-type]
    assert other["item"] == delayed["item"]
    assert other["d_original"] < delayed["new_date"]  # type: ignore[operator]


def test_bom_cases(world: World, tables: dict[str, Rows]) -> None:
    masters = {r["ar_codart"]: r for r in tables["item_master"]}
    headers = {r["db_coddb"]: r["db_fantasma"] for r in tables["bom_header"]}
    shared = world.cases["shared_bom"]
    assert {masters[i]["ar_coddb"] for i in shared["items"]} == {shared["bom"]}  # type: ignore[attr-defined]
    kit = str(world.cases["phantom_bom"]["kit"])
    sub = str(world.cases["non_phantom_bom"]["sub"])
    assert headers[kit] == "S" and headers[sub] == "N"
    issued = {r["component"] for r in tables["production_components"]}
    assert kit not in issued and sub in issued
    version = world.cases["bom_version"]
    lines = [r for r in tables["bom_line"] if r["md_coddb"] == version["bom"]]
    assert {r["md_dtfival"] for r in lines if r["md_codfigli"] == version["until"]} == {
        "2025-05-01 00:00:00.000"
    }
    unit = world.cases["unit_mismatch"]
    assert masters[unit["item"]]["ar_unmis"] == "KG"
    assert {r["md_unmis"] for r in tables["bom_line"] if r["md_codfigli"] == unit["item"]} == {"NR"}


def test_bom_only_customer_line(world: World, tables: dict[str, Rows]) -> None:
    case = world.cases["bom_only"]
    cl = next(r for r in tables["customer_lines"] if _key(r) == tuple(case["customer_line"]))  # type: ignore[arg-type]
    po = next(r for r in tables["production_orders"] if _key(r) == tuple(case["production_order"]))  # type: ignore[arg-type]
    assert cl["d_order"] <= CFG.anchor < po["d_order"]  # type: ignore[operator]


def test_facts_are_known_in_order(tables: dict[str, Rows]) -> None:
    """Nothing refers to something that did not exist yet (as_of safety of the synthetic data)."""
    for e in tables["delay_events"]:
        assert e["d_order"] <= e["sent_date"], e["email_id"]  # type: ignore[operator]
    orders = {_key(r, ("a", "s", "n")): r for r in tables["production_orders"]}
    for c in tables["production_components"]:
        assert orders[_key(c, ("a", "s", "n"))]["d_order"] <= c["d_needed"]  # type: ignore[operator]
    lines = {_key(r): r for r in tables["customer_lines"]}
    for link in tables["prod_to_customer"]:
        cl = lines[(str(link["ic_a"]), "", str(link["ic_n"]), str(link["ic_r"]))]
        assert cl["d_order"] < orders[_key(link, ("a", "s", "n"))]["d_order"]  # type: ignore[operator]
    for r in tables["po_lines"]:
        if r["d_received"] is not None:
            assert r["d_received"] <= CFG.export_date  # type: ignore[operator]


def test_code_formats(tables: dict[str, Rows]) -> None:
    patterns = {
        ("po_lines", "order_code"): r"^O\d{12} /\d+$",
        ("po_lines", "supplier"): r"^\d{8}$",
        ("production_orders", "order_code"): r"^H\d{12} /\d+$",
        ("customer_lines", "order_code"): r"^R\d{12} /\d+$",
        ("customer_lines", "customer"): r"^\d{7}$",
        ("production_components", "production_order"): r"^H\d{12}$",
        ("mrp_pegging", "DUEDATE"): r"^\d{4}-\d\d-\d\d 00:00:00\.000$",
        ("mrp_pegging", "QTY"): r"^\d+\.\d{4}$",
        ("bom_line", "md_quant"): r"^\d+\.\d{9}$",
    }
    for (table, col), pattern in patterns.items():
        assert all(re.match(pattern, str(r[col])) for r in tables[table]), (table, col)


def test_pegging_mostly_agrees_with_as_built(world: World, tables: dict[str, Rows]) -> None:
    built = {
        f"H{r['a']}{int(str(r['n'])):08d}": f"R{r['ic_a']}{int(str(r['ic_n'])):08d} /{r['ic_r']}"
        for r in tables["prod_to_customer"]
    }
    pegged = [r for r in tables["mrp_pegging"] if r["ERPDOC"] in built]
    agree = sum(1 for r in pegged if built[str(r["ERPDOC"])] == r["CORDER"])
    assert agree == len(pegged) - 1
    assert sum(1 for r in tables["mrp_pegging"] if r["CORDER"] == "NULL") == 3


def test_snapshot_and_anchor_dates(world: World, tables: dict[str, Rows]) -> None:
    snaps = {r["snapshot_on"] for r in tables["stock_projection"]}
    assert date(2025, 6, 13) in snaps and len(snaps) == 13
    named = {str(c["email_id"]) for c in world.cases.values() if "email_id" in c}
    sent = {e["sent_date"] for e in tables["delay_events"] if e["email_id"] in named}
    assert min(sent) >= CFG.anchor  # type: ignore[type-var]


@pytest.mark.parametrize("seed", [1, 2, 3, 42])
def test_other_seeds_build_every_case_within_the_export(seed: int) -> None:
    cfg = ChainConfig(seed=seed)
    w = build_world(cfg)
    t = build_contract_tables(w)
    for case in (
        "fan_out",
        "stock_short",
        "partial_split",
        "forwarder_eta",
        "order_level",
        "risk_predicted",
    ):
        assert case in w.cases
    for table in ("po_lines", "production_orders", "customer_lines"):
        assert all(r["d_order"] <= cfg.export_date for r in t[table]), table  # type: ignore[operator]
    assert all(e["sent_date"] <= cfg.export_date for e in t["delay_events"])  # type: ignore[operator]


def test_background_events_include_on_time_and_imperfect_dates(tables: dict[str, Rows]) -> None:
    events = tables["delay_events"]
    assert any(
        e["event_type"] == "order_confirmation" and not e["affects_delivery"] for e in events
    )
    gaps = [
        abs(int(str(e["actual_minus_new_date"])))
        for e in events
        if e["actual_minus_new_date"] is not None
    ]
    assert any(g > 7 for g in gaps) and any(g <= 7 for g in gaps)


def test_risk_scores_rows(world: World, tables: dict[str, Rows]) -> None:
    """Weekly Monday scores on open PO lines only, in two sets; the `risk_predicted` case has
    no email and is forced in both sets."""
    rows = tables["risk_scores"]
    lines = {_key(r): r for r in tables["po_lines"]}
    assert 200 < len(rows) < 40000
    assert len(rows) < 2 * 52 * len(lines)
    assert len({(r["as_of"], *_key(r), r["scored_by"]) for r in rows}) == len(rows)
    assert {r["scored_by"] for r in rows} == {RISK_HONEST_SET, RISK_IN_SAMPLE_SET}
    assert {r["model_version"] for r in rows} == {RISK_MODEL_VERSION}
    for r in rows:
        as_of = r["as_of"]
        assert isinstance(as_of, date) and as_of.weekday() == 0
        assert CFG.start <= as_of <= CFG.export_date
        line = lines[_key(r)]
        assert line["d_order"] <= as_of  # type: ignore[operator]
        assert line["d_received"] is None or line["d_received"] > as_of  # type: ignore[operator]
        p = float(str(r["p_late"]))
        assert 0.01 <= p <= 0.99
        assert r["expected_slip_days"] == round(p * RISK_SLIP_DAYS, 1)
        reasons = str(r["top_reasons"]).split(";")
        assert 1 <= len(reasons) <= 3 and set(reasons) <= set(RISK_REASONS)
    # the honest set only from April; the in-sample set on every Monday
    honest = [r for r in rows if r["scored_by"] == RISK_HONEST_SET]
    in_sample = [r for r in rows if r["scored_by"] == RISK_IN_SAMPLE_SET]
    assert honest and in_sample and len(honest) < len(in_sample)
    assert min(r["as_of"] for r in honest) >= honest_from(world)  # type: ignore[type-var]
    assert min(r["as_of"] for r in in_sample) < honest_from(world)  # type: ignore[operator]
    weeks_honest = {r["as_of"] for r in honest}
    weeks_in_sample = {r["as_of"] for r in in_sample}
    assert weeks_honest == {d for d in weeks_in_sample if d >= honest_from(world)}  # type: ignore[operator]
    # the same (Monday, line) is in both sets from April on, with a slightly different score
    honest_by = {(r["as_of"], *_key(r)): r for r in honest}
    in_sample_by = {(r["as_of"], *_key(r)): r for r in in_sample}
    assert set(honest_by) == {k for k in in_sample_by if k[0] >= honest_from(world)}  # type: ignore[operator]
    assert any(honest_by[k]["p_late"] != in_sample_by[k]["p_late"] for k in honest_by)
    assert all(honest_by[k]["top_reasons"] == in_sample_by[k]["top_reasons"] for k in honest_by)
    case = world.cases["risk_predicted"]
    key = tuple(str(case[c]) for c in cs.PO_KEY)
    hit = [r for r in rows if r["as_of"] == case["as_of"] and _key(r) == key]
    assert {r["scored_by"] for r in hit} == {RISK_HONEST_SET, RISK_IN_SAMPLE_SET}
    assert all(r["p_late"] == 0.85 for r in hit)
    assert case["as_of"] == CFG.anchor
    assert key not in {_key(e) for e in tables["delay_events"]}
    assert key in set(world.supplied_by.values())  # it feeds at least one demand


def test_duplicate_bom_child_has_two_rows_with_distinct_line_numbers(
    world: World, tables: dict[str, Rows]
) -> None:
    case = world.cases["duplicate_bom_child"]
    rows = [
        r
        for r in tables["bom_line"]
        if r["md_coddb"] == case["bom"] and r["md_codfigli"] == case["child"]
    ]
    assert len(rows) == case["rows"]
    assert len({r["md_dtinval"] for r in rows}) == 1  # same validity: only md_riga tells them apart
    assert len({r["md_riga"] for r in rows}) == len(rows)
    assert {r["md_quant"] for r in rows} == {"1.000000000", "3.000000000"}
    keys = Counter(
        (r["md_coddb"], r["md_codfigli"], r["md_dtinval"], r["md_riga"]) for r in tables["bom_line"]
    )
    assert max(keys.values()) == 1
