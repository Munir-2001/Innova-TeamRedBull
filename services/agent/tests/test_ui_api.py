"""UI read API over a generated synthetic DATA_DIR: contract shapes, sanity at the screenshot
date, filters, errors, and — most important — that no response leaks facts after as_of."""

import time
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient

from innova_agent.api import ui
from innova_agent.api.main import create_app
from innova_agent.fixtures.export import TRUTH_DB
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.workdays import today_in_rome
from tests.conftest import TEST_TOKEN

AS_OF = "2025-06-30"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_dataset(GeneratorConfig(), out)
    return out


@pytest.fixture
def client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    from tests.conftest import _clear_caches

    _clear_caches()
    ui._services.clear()
    yield TestClient(create_app())
    ui._services.clear()


def get(client: TestClient, path: str, as_of: str | None = AS_OF, **params: Any) -> Any:
    query = {**params, **({"as_of": as_of} if as_of else {})}
    response = client.get(path, headers=HEADERS, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def test_every_endpoint_requires_the_internal_token(client: TestClient) -> None:
    for path in (
        "/ui/meta",
        "/today",
        "/counts",
        "/lines",
        "/lines/x-y-z-w",
        "/emails/1",
        "/followups",
        "/inbox",
        "/suppliers",
        "/suppliers/1",
        "/search",
        "/settings/overview",
    ):
        assert client.get(path).status_code == 401, path  # fmt: skip


def test_meta(client: TestClient) -> None:
    meta = get(client, "/ui/meta", as_of=None)
    assert meta["synthetic"] is True and meta["need_date_source"] == "d_original"
    assert meta["data_end"] == "2025-12-31" and meta["data_start"] < "2024-11-01"
    assert meta["today"] == date.today().isoformat()


def test_sanity_at_the_screenshot_date(client: TestClient) -> None:
    today = get(client, "/today")
    assert today["approve_now"] and today["at_risk_week"] and today["waiting_on_supplier"]
    assert today["greeting"] == {"weekday": "Monday", "date": "30 June"}
    for kpi in today["kpis"].values():
        assert len(kpi["series"]) == 8 and kpi["value"] == kpi["series"][-1]
        assert kpi["delta"] == kpi["series"][-1] - kpi["series"][-2]
    waiting = [w["waiting_wd"] for w in today["waiting_on_supplier"]]
    assert waiting == sorted(waiting, reverse=True)  # oldest first
    assert get(client, "/lines")["total"] >= 10
    assert len(get(client, "/followups")["items"]) >= 5
    assert len(get(client, "/inbox")["items"]) >= 2
    assert len(get(client, "/suppliers")["items"]) == 20


def test_line_rows_follow_the_contract(client: TestClient) -> None:
    rows = get(client, "/lines")["items"]
    row = rows[0]
    assert set(row) == {
        "key", "display", "a", "s", "n", "r", "order_code", "supplier", "item", "qty",
        "d_order", "need_date", "need_wd", "promise", "gap_wd", "state", "risk", "downstream",
        "last_email", "thread",
    }  # fmt: skip
    assert set(row["supplier"]) == {"account", "name", "group"}
    assert row["key"] == f"{row['a']}-{row['s']}-{row['n']}-{row['r']}"
    assert {r["state"] for r in rows} <= {
        "confirmed_late",
        "at_risk",
        "overdue",
        "ordered",
        "awaiting_confirmation",
        "confirmed_on_time",
    }
    needs = [r["need_date"] for r in rows]
    assert needs == sorted(needs)


def test_multi_promise_detail_with_timeline_and_downstream(client: TestClient) -> None:
    keys = [r["key"] for r in get(client, "/lines", scope="open")["items"]]
    details = [get(client, f"/lines/{k}") for k in keys]
    best = max(details, key=lambda d: len(d["promises"]))
    assert len(best["promises"]) >= 2
    assert best["timeline"][0]["event"] == "order_placed"
    kinds = {t["kind"] for t in best["timeline"]}
    assert {"erp", "email_in", "email_out"} <= kinds
    assert any(d["downstream_detail"]["prod_orders"] for d in details)
    assert any(d["followups"] for d in details)


def test_filters_and_scopes(client: TestClient) -> None:
    open_rows = get(client, "/lines", scope="open")["items"]
    all_total = get(client, "/lines", scope="all", limit=1)["total"]
    assert all_total > len(open_rows) >= get(client, "/lines")["total"]
    supplier = open_rows[0]["supplier"]["account"]
    by_supplier = get(client, "/lines", scope="open", supplier=supplier)["items"]
    assert by_supplier and {r["supplier"]["account"] for r in by_supplier} == {supplier}
    late = get(client, "/lines", scope="open", state=["confirmed_late", "overdue"])["items"]
    assert {r["state"] for r in late} <= {"confirmed_late", "overdue"}
    risky = get(client, "/lines", scope="open", risk_min=50)["items"]
    assert all((r["risk"]["score"] or 0) >= 50 for r in risky)
    group = get(client, "/lines", scope="open", group="1902")["items"]
    assert all(r["supplier"]["group"] == "1902" for r in group)
    found = get(client, "/lines", scope="open", q=open_rows[0]["item"]["code"])["items"]
    assert open_rows[0]["key"] in {r["key"] for r in found}
    page = get(client, "/lines", scope="open", limit=2, offset=1)
    assert len(page["items"]) == 2 and page["total"] == len(open_rows)
    assert (
        get(client, "/lines", horizon_wd=0)["total"]
        <= get(client, "/lines", horizon_wd=20)["total"]
    )


def test_followups_inbox_suppliers_search_settings(client: TestClient) -> None:
    to_approve = get(client, "/followups")["items"]
    assert all(f["status"] == "to_approve" and f["line"]["key"] in f["id"] for f in to_approve)
    assert {f["language"] for f in to_approve} <= {"it", "en"}
    sent = get(client, "/followups", status="sent")["items"]
    assert sent and all(f["status"] == "sent" and f["created_on"] <= AS_OF for f in sent)
    inbox = get(client, "/inbox")["items"]
    assert all(i["emails"] and i["suggested_reply"]["body"] for i in inbox)
    detail = get(client, "/suppliers/19020412")
    assert len(detail["trend"]) == 12 and detail["open_lines"] == len(detail["open_line_items"])
    search = get(client, "/search", q="trevi")
    assert search["suppliers"][0]["account"] == "19013047"
    assert get(client, "/search", q="")["lines"] == []
    assert get(client, "/search", q="CMP")["items"]


@pytest.mark.db
def test_settings_overview(client: TestClient, clean_db: str) -> None:
    overview = get(client, "/settings/overview")
    assert overview["thresholds"]["no_confirmation_wd"] == 3
    assert set(overview["preview_last_week"]) == {
        "no_confirmation", "promise_after_need", "no_reply", "need_date_near",
        "high_risk_confirmed", "overdue_no_news",
    }  # fmt: skip
    assert [s["account"] for s in overview["do_not_chase"]] == ["19013047"]
    assert "2025-08-15" in overview["holidays"] and overview["users"] == []


@pytest.mark.parametrize(
    ("path", "code"),
    [("/lines/nope", 404), ("/lines/2099-1-1-1", 404), ("/emails/999999", 404),
     ("/suppliers/00000000", 404)],
)  # fmt: skip
def test_not_found(client: TestClient, path: str, code: int) -> None:
    assert client.get(path, headers=HEADERS, params={"as_of": AS_OF}).status_code == code


def test_future_as_of_is_rejected(client: TestClient) -> None:
    tomorrow = (today_in_rome() + timedelta(days=1)).isoformat()
    assert client.get("/lines", headers=HEADERS, params={"as_of": tomorrow}).status_code == 422


def test_missing_data_dir_is_503(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from tests.conftest import _clear_caches

    _clear_caches()
    response = client.get("/lines", headers=HEADERS)
    assert response.status_code == 503 and "missing" in response.json()["detail"]


def test_lines_is_fast(client: TestClient) -> None:
    get(client, "/lines")  # warm the store
    started = time.perf_counter()
    get(client, "/lines", as_of="2025-06-27")
    assert time.perf_counter() - started < 0.3


# -- as_of safety -------------------------------------------------------------------------
def _delay_notice(data_dir: Path) -> tuple[str, date, date]:
    """(line key, notice day, new promised date) for a delay notice in the data."""
    with duckdb.connect(str(data_dir / TRUTH_DB), read_only=True) as con:
        row = con.execute(
            "SELECT a || '-' || s || '-' || n || '-' || r, known_on, promised_date "
            "FROM truth_promises WHERE source = 'delay_notice' "
            "AND known_on BETWEEN DATE '2025-05-01' AND DATE '2025-09-30' ORDER BY known_on"
        ).fetchone()
    assert row is not None
    return row[0], row[1], row[2]


def test_a_delay_is_invisible_before_its_notice(client: TestClient, data_dir: Path) -> None:
    key, notice, new_date = _delay_notice(data_dir)
    before = get(client, f"/lines/{key}", as_of=(notice - timedelta(days=1)).isoformat())
    after = get(client, f"/lines/{key}", as_of=notice.isoformat())
    assert new_date.isoformat() not in {p["date"] for p in before["promises"]}
    assert before["promise"]["date"] != new_date.isoformat()
    assert all(t["at"][:10] < notice.isoformat() for t in before["timeline"])
    assert after["promise"]["date"] == new_date.isoformat()
    assert after["promise"]["previous"] == before["promise"]["date"]


def test_no_response_contains_facts_after_as_of(client: TestClient) -> None:
    for as_of in ("2025-03-31", AS_OF, "2025-09-30"):
        rows = get(client, "/lines", as_of=as_of, scope="open")["items"]
        assert rows
        for row in rows:
            detail = get(client, f"/lines/{row['key']}", as_of=as_of)
            assert detail["received_on"] is None or detail["received_on"] <= as_of
            assert all(p["known_on"] <= as_of for p in detail["promises"])
            assert all(t["at"][:10] <= as_of for t in detail["timeline"])
            assert all(p["source"] == "email" for p in detail["promises"])  # ERP only at export
            if detail["last_email"]:
                assert detail["last_email"]["sent_at"][:10] <= as_of
        for item in get(client, "/inbox", as_of=as_of)["items"]:
            assert all(e["sent_at"][:10] <= as_of for e in item["emails"])
        for item in get(client, "/followups", as_of=as_of)["items"]:
            assert item["created_on"] <= as_of
            assert all(t["sent_at"][:10] <= as_of for t in item["thread"])


def test_email_body_only_once_sent(client: TestClient, data_dir: Path) -> None:
    with duckdb.connect() as con:
        email_id, sent_on = con.execute(
            f"SELECT email_id, CAST(sent_at AS DATE) FROM '{data_dir}/emails/emails.parquet' "
            "WHERE CAST(sent_at AS DATE) BETWEEN DATE '2025-06-01' AND DATE '2025-06-30' LIMIT 1"
        ).fetchone()  # type: ignore[misc]
    day_before = (sent_on - timedelta(days=1)).isoformat()
    assert client.get(f"/emails/{email_id}", headers=HEADERS,
                      params={"as_of": day_before}).status_code == 404  # fmt: skip
    body = get(client, f"/emails/{email_id}", as_of=sent_on.isoformat())
    assert body["body"] and body["sender_tag"]


def test_erp_due_appears_at_the_export_date(client: TestClient) -> None:
    rows = get(client, "/lines", as_of="2025-12-31", scope="all", limit=5000)["items"]
    assert any(r["promise"]["source"] == "erp" for r in rows)


def test_customer_deliveries_at_risk_trace_back_to_at_risk_lines(client: TestClient) -> None:
    body = get(client, "/customer-deliveries", as_of=AS_OF)
    assert body["as_of"] == AS_OF and body["items"]
    at_risk = {r["key"] for r in get(client, "/lines", as_of=AS_OF, limit=5000)["items"]}
    dues = [i["due"] for i in body["items"] if i["due"]]
    assert dues == sorted(dues), "earliest customer due first"
    for item in body["items"]:
        assert item["customer_line"] and item["customer"]["account"]
        assert item["lines"] and {line["key"] for line in item["lines"]} <= at_risk
        assert item["lines_at_risk"] >= len(item["lines"])
        assert item["worst_state"] in {"confirmed_late", "at_risk", "overdue", "ordered",
                                       "awaiting_confirmation", "confirmed_on_time"}  # fmt: skip


def test_planners_empty_by_default_and_filter_is_harmless(
    client: TestClient, clean_db: str
) -> None:
    assert get(client, "/planners") == {"items": []}
    body = get(client, "/lines", as_of=AS_OF, planner="1")
    assert body["total"] == 0  # a planner with no assignments owns no lines


def test_suppliers_csv_has_ids_and_kpis_but_no_names(client: TestClient) -> None:
    response = client.get("/suppliers.csv", headers=HEADERS, params={"as_of": AS_OF, "lang": "en"})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/csv")
    assert "supplier-kpis-" in response.headers["content-disposition"]
    text = response.content.decode("utf-8")
    assert text.startswith("\ufeff")
    lines = text.lstrip("\ufeff").strip().splitlines()
    header = lines[0].split(",")
    assert header[:2] == ["Supplier account", "Supplier group"] and "Name" not in header
    assert "Customer deliveries affected" in header and "Late rate" in header
    json_rows = get(client, "/suppliers", as_of=AS_OF)["items"]
    assert len(lines) - 1 == len(json_rows)
    assert all(r["customer_deliveries_affected"] >= 0 for r in json_rows)
    assert any(r["customer_deliveries_affected"] > 0 for r in json_rows)
    names = {r["name"] for r in json_rows if r["name"]}
    assert not any(n in text for n in names)


def test_suppliers_csv_follows_the_ui_language(client: TestClient) -> None:
    """Italian by default, as the Today/decision exports: `;` separator, Italian headers and
    decimal comma; English with `,` and a decimal point."""
    it = client.get("/suppliers.csv", headers=HEADERS, params={"as_of": AS_OF})
    assert "kpi-fornitori-" in it.headers["content-disposition"]
    it_lines = it.content.decode("utf-8").lstrip("\ufeff").strip().splitlines()
    it_header = it_lines[0].split(";")
    assert it_header[:2] == ["Conto fornitore", "Gruppo fornitore"]
    assert "Tasso di ritardo" in it_header and "Consegne clienti coinvolte" in it_header
    late = it_header.index("Tasso di ritardo")
    rates = [r.split(";")[late] for r in it_lines[1:] if r.split(";")[late]]
    assert rates and all("." not in v for v in rates) and any("," in v for v in rates)
    en = client.get("/suppliers.csv", headers=HEADERS, params={"as_of": AS_OF, "lang": "en"})
    en_lines = en.content.decode("utf-8").lstrip("\ufeff").strip().splitlines()
    assert len(en_lines) == len(it_lines)
    assert (
        client.get(
            "/suppliers.csv", headers=HEADERS, params={"as_of": AS_OF, "lang": "de"}
        ).status_code
        == 422
    )
