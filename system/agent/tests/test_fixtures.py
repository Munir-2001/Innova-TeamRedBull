"""Synthetic generator: dictionary schema, counts, determinism, realism and as_of safety."""

import json
from collections import Counter
from datetime import date
from pathlib import Path

import duckdb
import pytest

from innova_agent.fixtures.catalog import INTERMEDIARY_ACCOUNT
from innova_agent.fixtures.export import ANALYTICS_DB, TRUTH_DB, Table, build_tables
from innova_agent.fixtures.scenario import GeneratorConfig, simulate
from innova_agent.fixtures.writer import MANIFEST, RealDataGuardError, write_dataset
from steps.shared.workdays import add_working_days, is_working_day

CFG = GeneratorConfig()
Rows = list[dict[str, object]]

# Column lists copied from docs/reference/data-dictionary.md §3–§5.
DICTIONARY_COLUMNS = {
    "po_lines": "order_code a s n r supplier supplier_group item warehouse qty price line_value "
    "closed_flag d_order d_original d_due d_first_receipt d_received n_receipts qty_received "
    "lt_planned_days lt_actual_days days_late_vs_original days_late_vs_due received "
    "late_vs_original late_vs_due date_changed date_pushed_out days_moved partial_delivery "
    "short_quantity",
    "production_components": "a s n r production_order component qty_required d_needed "
    "d_first_issue d_issued qty_issued days_issue_vs_needed",
    "prod_customer_chain": "prod_order a s n r product subcontracted prod_due d_completed "
    "prod_days_late prod_late7 n_components n_components_late_supply max_days_component_late "
    "late_suppliers customer_line customer d_requested d_confirmed d_shipped "
    "cust_days_late_vs_requested cust_days_late_vs_confirmed cust_late7_requested "
    "cust_late7_confirmed",
    "emails": "email_id message_id thread_id labels sent_at sender recipients cc subject "
    "in_reply_to n_attachments attachments body size error",
    "email_annotations": "email_id thread_id sent_at direction supplier_tag supplier subject "
    "po_refs n_po_refs item_refs dates_mentioned weeks_mentioned event_type event_quote "
    "reason_category reason_quote n_attachments attachments linked_po note",
    "email_order_links": "email_id thread_id a s n items method confidence",
    "email_llm_notes": "email_id model event_type reason_category reason_summary "
    "new_delivery_date order_numbers item_codes affects_delivery confidence raw_json "
    "processed_at prompt_version n_context top_chars",
    "predictions": "order_code a s n r supplier item d_order d_original d_received target_late7 "
    "target_days_late p_late_order_time p_late_with_emails pred_days_late",
}
LLM_EVENTS = set(
    [
        "order_confirmation",
        "new_delivery_date",
        "delay_notice",
        "shipping_notice",
        "arrival_notice",
        "partial_delivery",
        "anticipation",
        "solicitation",
        "cancellation",
        "quality_issue",
        "question_or_info",
        "other",
    ]
)
LLM_REASONS = set(
    [
        "material_shortage",
        "production_capacity",
        "logistics_transport",
        "customs",
        "weather_force_majeure",
        "strike",
        "quality_rework",
        "holidays_closure",
        "customer_request",
        "admin_payment",
        "documentation_missing",
        "minimum_quantity",
        "none_stated",
        "other",
    ]
)


@pytest.fixture(scope="module")
def tables() -> dict[str, Table]:
    return {t.name: t for t in build_tables(simulate(CFG))}


def rows(tables: dict[str, Table], name: str) -> Rows:
    return tables[name].rows


def _key(row: dict[str, object]) -> tuple[object, ...]:
    return (row["a"], row["s"], row["n"], row["r"])


def test_columns_match_the_data_dictionary(tables: dict[str, Table]) -> None:
    for name, columns in DICTIONARY_COLUMNS.items():
        assert tables[name].schema.names == columns.split(), name


def test_counts_match_the_brief(tables: dict[str, Table]) -> None:
    assert len(rows(tables, "po_lines")) == 500
    assert len(rows(tables, "emails")) == 2000
    assert len({r["supplier"] for r in rows(tables, "suppliers")}) == 20


def test_same_seed_same_data_other_seed_differs() -> None:
    small = GeneratorConfig(seed=7, n_suppliers=5, n_lines=40, n_emails=300)
    first = {t.name: t.rows for t in build_tables(simulate(small))}
    assert first == {t.name: t.rows for t in build_tables(simulate(small))}
    other = GeneratorConfig(seed=8, n_suppliers=5, n_lines=40, n_emails=300)
    assert first["po_lines"] != build_tables(simulate(other))[0].rows


def test_rejects_invalid_config() -> None:
    with pytest.raises(ValueError, match="n_suppliers"):
        simulate(GeneratorConfig(n_suppliers=25))
    with pytest.raises(ValueError, match="n_emails"):
        simulate(GeneratorConfig(n_lines=200, n_emails=10))


def test_keys_accounts_and_flags_follow_the_dictionary(tables: dict[str, Table]) -> None:
    lines = rows(tables, "po_lines")
    assert len({_key(x) for x in lines}) == len(lines)
    for line in lines:
        assert all(isinstance(line[k], str) for k in ("a", "s", "n", "r"))
        account = str(line["supplier"])
        assert len(account) == 8 and account.isdigit()
        assert line["supplier_group"] == account[:4] in {"1901", "1902", "1906"}
        assert line["closed_flag"] in {"S", "C"}
        assert line["d_original"] > line["d_order"]
        if line["closed_flag"] == "C":
            assert line["d_received"] is None
        if line["received"]:
            assert line["closed_flag"] == "S" and line["d_received"] <= CFG.export_date
            assert line["late_vs_original"] == (line["days_late_vs_original"] > 7)
    accounts = {str(r["supplier"])[-4:] for r in rows(tables, "suppliers")}
    assert len(accounts) < 20  # two accounts share the last 4 digits, like the real data


def test_both_languages_and_all_email_kinds(tables: dict[str, Table]) -> None:
    kinds = Counter(str(e["kind"]) for e in rows(tables, "truth_emails"))
    for kind in (
        "po_sent",
        "confirmation",
        "reminder",
        "delay",
        "expedite",
        "question",
        "proposal",
        "reply",
        "shipping",
        "status_check",
        "cancellation",
        "closure",
    ):
        assert kinds[kind] > 0, kind  # fmt: skip
    filler = kinds["closure"] + kinds["price_update"] + kinds["certificate"]
    assert filler < 0.3 * 2000
    bodies = " ".join(str(e["body"]) for e in rows(tables, "emails"))
    assert "Buongiorno" in bodies and "Hello" in bodies


def test_emails_are_anonymised_and_enumerated(tables: dict[str, Table]) -> None:
    for email in rows(tables, "emails"):
        assert str(email["sender"]).endswith("@redacted.invalid")
        assert str(email["recipients"]).endswith("@redacted.invalid")
    for note in rows(tables, "email_llm_notes"):
        assert note["event_type"] in LLM_EVENTS
        assert note["reason_category"] in LLM_REASONS
        assert note["affects_delivery"] in {"yes", "no", "unclear"}
    for link in rows(tables, "email_order_links"):
        assert link["method"] in {
            "order_word_number", "po_yy_format", "thread_inheritance", "supplier_item_open"
        }  # fmt: skip
        assert link["confidence"] in {"high", "medium", "low"}
    directions = {a["direction"] for a in rows(tables, "email_annotations")}
    assert directions == {"supplier_to_innova", "innova_to_supplier"}


def test_intermediary_mails_about_other_suppliers_pos(tables: dict[str, Table]) -> None:
    lines = {(x["a"], x["s"], x["n"]): x["supplier"] for x in rows(tables, "po_lines")}
    sent_by_agent = {
        a["email_id"] for a in rows(tables, "email_annotations")
        if a["supplier"] == INTERMEDIARY_ACCOUNT and a["direction"] == "supplier_to_innova"
    }  # fmt: skip
    about = {
        lines[(k["a"], k["s"], k["n"])]
        for k in rows(tables, "email_order_links")
        if k["email_id"] in sent_by_agent
    }
    assert len(sent_by_agent) > 50 and about and INTERMEDIARY_ACCOUNT not in about


def test_links_reference_existing_rows_and_items_narrow_to_lines(tables: dict[str, Table]) -> None:
    lines = rows(tables, "po_lines")
    pos = {(x["a"], x["s"], x["n"]) for x in lines}
    items_by_po: dict[tuple[object, ...], set[object]] = {}
    for x in lines:
        items_by_po.setdefault((x["a"], x["s"], x["n"]), set()).add(x["item"])
    email_ids = {e["email_id"] for e in rows(tables, "emails")}
    for link in rows(tables, "email_order_links"):
        po = (link["a"], link["s"], link["n"])
        assert po in pos and link["email_id"] in email_ids
        if link["items"]:
            assert set(str(link["items"]).split("|")) <= items_by_po[po]
    prod_orders = {c["prod_order"] for c in rows(tables, "prod_customer_chain")}
    assert {c["production_order"] for c in rows(tables, "production_components")} <= prod_orders


def test_thread_replies_point_to_earlier_messages(tables: dict[str, Table]) -> None:
    by_msg = {e["message_id"]: e for e in rows(tables, "emails")}
    for email in rows(tables, "emails"):
        if email["in_reply_to"]:
            parent = by_msg[email["in_reply_to"]]
            assert parent["thread_id"] == email["thread_id"]
            assert parent["sent_at"] < email["sent_at"]  # type: ignore[operator]


def test_late_rate_is_plausible(tables: dict[str, Table]) -> None:
    truth = rows(tables, "truth_po_lines")
    share = sum(bool(t["is_late7"]) for t in truth) / len(truth)
    assert 0.1 < share < 0.35


def test_predictions_cover_the_test_period_only(tables: dict[str, Table]) -> None:
    preds = rows(tables, "predictions")
    assert preds
    for p in preds:
        assert p["d_order"].date() >= date(2025, 4, 1)  # type: ignore[union-attr]
        assert 0 < float(p["p_late_order_time"]) < 1  # type: ignore[arg-type]
    keys = [(p["a"], p["s"], p["n"], p["r"]) for p in preds]
    assert len(keys) == len(set(keys)), "one score per PO line"
    lines = {(x["a"], x["s"], x["n"], x["r"]) for x in rows(tables, "po_lines")}
    assert set(keys) <= lines


def test_enough_open_lines_at_acceptance_dates(tables: dict[str, Table]) -> None:
    for as_of, minimum in (
        (date(2025, 3, 31), 25),
        (date(2025, 6, 30), 30),
        (date(2025, 9, 30), 30),
    ):
        open_lines = [
            x for x in rows(tables, "po_lines")
            if x["d_order"] <= as_of  # type: ignore[operator]
            and (x["d_received"] is not None and x["d_received"] > as_of  # type: ignore[operator]
                 or (x["d_received"] is None and x["closed_flag"] == "C"))
        ]  # fmt: skip
        assert len(open_lines) >= minimum, as_of


# -- as_of safety: importable data never reveals a fact before it was known ---------------
def test_d_due_was_typed_after_the_email_that_announced_it(tables: dict[str, Table]) -> None:
    history: dict[tuple[object, ...], list[dict[str, object]]] = {}
    for p in rows(tables, "truth_promises"):
        history.setdefault(_key(p), []).append(p)
    for line in rows(tables, "po_lines"):
        if line["d_due"] == line["d_original"]:
            continue
        typed = [
            p for p in history[_key(line)] if add_working_days(p["known_on"], 1) <= CFG.export_date
        ]  # type: ignore[arg-type]
        assert typed and typed[-1]["promised_date"] == line["d_due"]


def test_status_emails_quote_only_the_promise_known_that_day(tables: dict[str, Table]) -> None:
    kinds = {e["email_id"]: e["kind"] for e in rows(tables, "truth_emails")}
    history: dict[tuple[object, ...], list[dict[str, object]]] = {}
    for p in rows(tables, "truth_promises"):
        history.setdefault(_key(p), []).append(p)
    lines_by_po: dict[tuple[object, ...], dict[object, dict[str, object]]] = {}
    for x in rows(tables, "po_lines"):
        lines_by_po.setdefault((x["a"], x["s"], x["n"]), {})[x["item"]] = x
    links = {k["email_id"]: k for k in rows(tables, "email_order_links")}
    checked = 0
    for ann in rows(tables, "email_annotations"):
        if kinds[ann["email_id"]] not in ("status_check", "status_reply"):
            continue
        link = links.get(ann["email_id"])
        if link is None:
            continue
        line = lines_by_po[(link["a"], link["s"], link["n"])][link["items"]]
        sent_on = ann["sent_at"].date()  # type: ignore[union-attr]
        known = [p["promised_date"] for p in history[_key(line)] if p["known_on"] <= sent_on]  # type: ignore[operator]
        assert ann["dates_mentioned"] == known[-1].isoformat()  # type: ignore[attr-defined]
        checked += 1
    assert checked > 50


def test_orders_and_po_emails_fall_on_working_days(tables: dict[str, Table]) -> None:
    assert all(is_working_day(x["d_order"]) for x in rows(tables, "po_lines"))  # type: ignore[arg-type]


# -- writer -------------------------------------------------------------------------------
def test_writer_produces_the_data_dir_layout(tmp_path: Path) -> None:
    cfg = GeneratorConfig(seed=3, n_suppliers=4, n_lines=30, n_emails=200)
    counts = write_dataset(cfg, tmp_path)
    with duckdb.connect(str(tmp_path / ANALYTICS_DB), read_only=True) as con:
        assert con.execute("SELECT count(*) FROM po_lines").fetchone() == (30,)
        types = dict(
            con.execute("SELECT column_name, column_type FROM (DESCRIBE po_lines)").fetchall()
        )
        assert types["a"] == "VARCHAR" and types["d_original"] == "DATE"
    with duckdb.connect() as con:
        sent_type = con.execute(
            f"SELECT typeof(sent_at) FROM '{tmp_path}/emails/emails.parquet' LIMIT 1"
        ).fetchone()
        assert sent_type == ("TIMESTAMP WITH TIME ZONE",)
    for rel in (
        "emails/email_annotations.parquet",
        "emails/email_order_links.parquet",
        "emails/email_llm_notes.parquet",
        "model/predictions_test.parquet",
        "reference/suppliers.parquet",
        "reference/items.parquet",
        TRUTH_DB,
    ):
        assert (tmp_path / rel).exists(), rel  # fmt: skip
    manifest = json.loads((tmp_path / MANIFEST).read_text("utf-8"))
    assert manifest["synthetic"] is True and manifest["counts"]["emails"] == counts["emails"] == 200
    write_dataset(cfg, tmp_path)  # overwriting synthetic output is allowed


def test_writer_refuses_to_overwrite_real_data(tmp_path: Path) -> None:
    (tmp_path / ANALYTICS_DB).write_bytes(b"real data stand-in")
    with pytest.raises(RealDataGuardError):
        write_dataset(GeneratorConfig(seed=3, n_suppliers=2, n_lines=5, n_emails=60), tmp_path)
    assert (tmp_path / ANALYTICS_DB).read_bytes() == b"real data stand-in"


@pytest.mark.parametrize("marker", ['{"synthetic": false}', "{}", "not json"])
def test_writer_refuses_a_folder_holding_only_a_real_package(tmp_path: Path, marker: str) -> None:
    """The nightly's `current` holds a contract package and no analytics store: nothing is
    written next to a package not marked synthetic (`make dev` used to seed into it)."""
    (tmp_path / "contract").mkdir()
    (tmp_path / "contract" / MANIFEST).write_text(marker, encoding="utf-8")
    with pytest.raises(RealDataGuardError):
        write_dataset(GeneratorConfig(seed=3, n_suppliers=2, n_lines=5, n_emails=60), tmp_path)
    assert sorted(p.name for p in tmp_path.rglob("*")) == ["MANIFEST.json", "contract"]
