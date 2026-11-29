"""Exports (#12 step 5): the Today list and the decision log as CSV (UTF-8 BOM, `;` in Italian,
round-trip through the csv module) and PDF (magic bytes, pages), labels and number formats per
language, "our estimate" marks, the planner decision column, range rules and access control."""

import csv
import io
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.exports import labels
from innova_agent.exports.render import BOM, to_csv, to_pdf
from innova_agent.exports.tables import Decision, decisions_table, event_key
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from steps.s08_supplier_score.predicted import PREDICTED_EVENT_ID_BASE
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN
from tests.tools_helpers import make_package

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}
PDF_PAGE = re.compile(rb"/Type\s*/Page\b(?!s)")


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_package(tmp_path_factory)


@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def _csv(content: bytes, lang: str) -> list[list[str]]:
    assert content.startswith(BOM.encode("utf-8"))
    text = content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text), delimiter=";" if lang == "it" else ","))


def _pages(content: bytes) -> int:
    assert content.startswith(b"%PDF-")
    return len(PDF_PAGE.findall(content))


# ---------------------------------------------------------------- labels and formats
@pytest.mark.parametrize(
    ("value", "lang", "kwargs", "expected"),
    [
        (1234.5, "it", {}, "1.234,5"),
        (1234.5, "en", {}, "1,234.5"),
        (1234567.891, "it", {}, "1.234.567,89"),
        (1.5, "it", {"fixed": True}, "1,50"),
        (1.5, "en", {"fixed": True}, "1.50"),
        (12.0, "en", {}, "12"),
        (-0.001, "it", {}, "0"),
    ],
)
def test_number_formats(value: float, lang: labels.Lang, kwargs: Any, expected: str) -> None:
    assert labels.number(value, lang, **kwargs) == expected


def test_days_dates_and_labels() -> None:
    assert labels.signed_days(15, "it") == "+15 g"
    assert labels.signed_days(-2.5, "it") == "−2,5 g"
    assert labels.signed_days(0, "en") == "0 d"
    assert labels.day(date(2025, 6, 16)) == "16/06/2025" and labels.day(None) == ""
    assert labels.moment(datetime(2025, 6, 30, 12, 5, tzinfo=UTC)) == "30/06/2025 14:05"
    assert labels.moment(datetime(2025, 6, 30, 12, 5)) == "30/06/2025 12:05"
    assert labels.value("chase_and_reconfirm_customers", "it") == "sollecita + riconferma"
    assert labels.value("something_new", "it") == "something_new"
    assert labels.planner_action("reject", "it") == "Rifiuta"
    assert labels.planner_action("other", "en") == "other"
    assert event_key(22, "it") == "announced-22"
    assert (
        event_key(PREDICTED_EVENT_ID_BASE + 3, "it")
        == f"predicted-{PREDICTED_EVENT_ID_BASE + 3} · nostra stima"
    )


def test_empty_tables_still_render() -> None:
    table = decisions_table([], "en", date(2025, 6, 1), date(2025, 6, 30))
    assert _csv(to_csv(table, "en"), "en") == [list(table.headers)]
    assert _pages(to_pdf(table, "en")) == 1


def test_a_long_table_spans_pages() -> None:
    at = datetime(2025, 6, 30, 12, 0, tzinfo=UTC)
    many = [
        Decision(i, "2025-06-30", "chase", "accept", "ok " * 20, "planner", at) for i in range(120)
    ]
    pdf = to_pdf(decisions_table(many, "it", date(2025, 6, 1), date(2025, 6, 30)), "it")
    assert _pages(pdf) > 1


# ---------------------------------------------------------------- Today export
def _get(client: TestClient, path: str, **params: Any) -> Any:
    return client.get(path, headers=HEADERS, params=params)


@pytest.mark.db
@pytest.mark.parametrize("lang", ["it", "en"])
def test_today_csv_round_trip(
    clean_db: str, client: TestClient, anchor_run: DailyRun, lang: str
) -> None:
    response = _get(client, "/ui/exports/today.csv", as_of=ANCHOR, lang=lang)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    name = "oggi" if lang == "it" else "today"
    assert response.headers["content-disposition"] == f'attachment; filename="{name}-{ANCHOR}.csv"'
    rows = _csv(response.content, lang)
    header, body = rows[0], rows[1:]
    assert header[0] == ("Pos." if lang == "it" else "Rank") and len(header) == 12
    assert len(body) == len(anchor_run.items)
    assert [r[0] for r in body] == [str(i) for i in range(1, len(body) + 1)]
    assert [r[3] for r in body] == [
        f"O{i.event.po_line.a}{int(i.event.po_line.n):08d} /{i.event.po_line.r}"
        for i in anchor_run.items
    ]
    estimate = "nostra stima" if lang == "it" else "our estimate"
    predicted = [r for r, i in zip(body, anchor_run.items, strict=True) if i.source == "predicted"]
    assert predicted and all(estimate in r[1] and estimate in r[6] for r in predicted)
    decimal = "," if lang == "it" else "."
    assert all(re.fullmatch(rf"\d+(\D\d{{3}})*\{decimal}\d{{2}}", r[10]) for r in body)


@pytest.mark.db
def test_today_filters_and_the_decision_column(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    announced = [i for i in anchor_run.items if i.source == "announced"]
    rows = _csv(
        _get(client, "/ui/exports/today.csv", as_of=ANCHOR, source="announced").content, "it"
    )[1:]
    assert len(rows) == len(announced) and all(r[1] == "Annunciato" for r in rows)
    high = [i for i in anchor_run.items if i.proposal.urgency == "High"]
    only_high = _get(client, "/ui/exports/today.csv", as_of=ANCHOR, urgency=["High"]).content
    assert len(_csv(only_high, "it")) - 1 == len(high)

    first = announced[0]
    # the audit log is append-only (earlier runs may have decided too): the latest decision wins
    for action, label in (("edit", "Modifica"), ("reject", "Rifiuta")):
        decided = client.post(
            f"/ui/events/{first.key}/decision",
            headers=HEADERS,
            params={"as_of": ANCHOR},
            json={
                "planner_action": action,
                "event_key": first.event_key,
                "reason": "export test",
                "actor": "planner-test",
            },
        )
        assert decided.status_code == 200, decided.text
        path = "/ui/exports/today.csv"
        rows = _csv(_get(client, path, as_of=ANCHOR, source="announced").content, "it")[1:]
        assert rows[0][11] == label
    english = _get(client, "/ui/exports/today.csv", as_of=ANCHOR, source="announced", lang="en")
    assert _csv(english.content, "en")[1][11] == "Reject"


@pytest.mark.db
def test_today_pdf(clean_db: str, client: TestClient) -> None:
    for lang in ("it", "en"):
        response = _get(client, "/ui/exports/today.pdf", as_of=ANCHOR, lang=lang)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-disposition"].endswith(f'-{ANCHOR}.pdf"')
        assert _pages(response.content) >= 1


# ---------------------------------------------------------------- decision log export
@pytest.mark.db
def test_decisions_export_round_trip(
    clean_db: str, client: TestClient, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.source == "announced")
    for action, reason in (("accept", "ok; agreed"), ("edit", 'qty "7" instead')):
        response = client.post(
            f"/ui/events/{item.key}/decision",
            headers=HEADERS,
            params={"as_of": ANCHOR},
            json={
                "planner_action": action,
                "event_key": item.event_key,
                "reason": reason,
                "actor": "export-test",
            },
        )
        assert response.status_code == 200, response.text
    today = datetime.now(labels.ROME).date().isoformat()
    for lang in ("it", "en"):
        out = _get(client, "/ui/exports/decisions.csv", start=today, end=today, lang=lang)
        assert out.status_code == 200, out.text
        all_rows = _csv(out.content, lang)
        # the audit log is append-only: keep this test's rows (the last two, by its actor)
        rows = [all_rows[0], *[r for r in all_rows[1:] if r[5] == "export-test"][-2:]]
        assert len(rows[0]) == 7 and len(rows) == 3
        assert [r[0] for r in rows[1:]] == [item.key, item.key]
        assert [r[1] for r in rows[1:]] == ["16/06/2025", "16/06/2025"]
        assert [r[4] for r in rows[1:]] == ["ok; agreed", 'qty "7" instead']
        # the planner's decision reads "Approve": the app never presents a delay as accepted
        assert rows[1][3] == ("Approva" if lang == "it" else "Approve")
        assert all(r[5] == "export-test" for r in rows[1:])
        assert all(re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", r[6]) for r in rows[1:])
    pdf = _get(client, "/ui/exports/decisions.pdf", start=today, end=today)
    assert pdf.status_code == 200 and _pages(pdf.content) >= 1
    assert 'filename="registro-decisioni-' in pdf.headers["content-disposition"]
    earlier = _get(client, "/ui/exports/decisions.csv", start="2025-01-01", end="2025-01-31")
    assert len(_csv(earlier.content, "it")) == 1  # decisions are dated when logged (today)


@pytest.mark.db
def test_decisions_export_range_rules(clean_db: str, client: TestClient) -> None:
    assert (
        _get(client, "/ui/exports/decisions.csv", start="2025-06-30", end="2025-06-01").status_code
        == 422
    )
    assert (
        _get(client, "/ui/exports/decisions.csv", start="2024-01-01", end="2025-06-01").status_code
        == 422
    )
    assert _get(client, "/ui/exports/decisions.csv", start="2025-06-01").status_code == 422
    assert _get(client, "/ui/exports/decisions.csv", start="x", end="2025-06-01").status_code == 422


# ---------------------------------------------------------------- access control
@pytest.mark.parametrize(
    ("path", "params"),
    [
        ("/ui/exports/today.csv", {"as_of": ANCHOR}),
        ("/ui/exports/today.pdf", {"as_of": ANCHOR}),
        ("/ui/exports/decisions.csv", {"start": "2025-06-01", "end": "2025-06-30"}),
        ("/ui/exports/decisions.pdf", {"start": "2025-06-01", "end": "2025-06-30"}),
    ],
)
def test_exports_need_the_internal_token(
    client: TestClient, path: str, params: dict[str, str]
) -> None:
    assert client.get(path, params=params).status_code == 401
    wrong = {"X-Internal-Token": "not-the-token"}
    assert client.get(path, params=params, headers=wrong).status_code == 401


def test_exports_refuse_other_formats_and_languages(client: TestClient) -> None:
    assert _get(client, "/ui/exports/today.xlsx", as_of=ANCHOR).status_code == 422
    assert _get(client, "/ui/exports/today.csv", as_of=ANCHOR, lang="fr").status_code == 422
    assert _get(client, "/ui/exports/today.csv", as_of="2999-01-01").status_code == 422
