"""Planner scoping and the v2 role model across the endpoints (#12), on the synthetic package.

With ROLE_MODEL=v2 and PLANNER_SCOPING=on a buyer sees only the items of their assigned suppliers
(or buyer codes): Today, the detail, links, decisions, draft, assistant, exports and demo cases;
an item out of scope is 404. mrp_controller and admin see all; sales reads and cannot act. The
pipeline's output is the same with scoping on or off: scoping only filters the day's run.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from innova_agent import planners, users
from innova_agent.api import demo as demo_api
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.db import session_scope
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import Role
from innova_agent.pipeline.calls import dump
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.scoping import Scope, scoped_run, summary_of
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN

ANCHOR = "2025-06-16"
TOKEN = {"X-Internal-Token": TEST_TOKEN}
PASSWORD = "long enough password"


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("scoping")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


@pytest.fixture
def mine(anchor_run: DailyRun) -> str:
    """The supplier of the day's first announced item: the buyer's one assigned supplier."""
    return next(i for i in anchor_run.items if i.source == "announced").event.po_supplier


def _client(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, *, scoping: str, model: str = "v2"
) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("ROLE_MODEL", model)
    monkeypatch.setenv("PLANNER_SCOPING", scoping)
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    demo_api.clear_cache()
    return TestClient(create_app())


@pytest.fixture
def on(package_dir: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch, scoping="on")
    events_api.clear_caches()
    demo_api.clear_cache()


def _user(
    role: Role,
    name: str,
    suppliers: frozenset[str] = frozenset(),
    codes: frozenset[str] = frozenset(),
) -> int:
    with session_scope() as s:
        uid = users.create_user(
            s, email=f"{name}@t.example", display_name=name, role=role, password=PASSWORD, actor="t"
        ).id
        planners.set_assignment(s, uid, suppliers=suppliers, buyer_codes=codes)
    return uid


def _as(uid: int) -> dict[str, str]:
    return {**TOKEN, "X-User-Id": str(uid)}


def _get(client: TestClient, path: str, uid: int | None, **params: Any) -> Any:
    headers = TOKEN if uid is None else _as(uid)
    return client.get(path, headers=headers, params={"as_of": ANCHOR, **params})


def test_scoped_run_filters_only_and_keeps_the_pipeline_output(
    anchor_run: DailyRun, mine: str
) -> None:
    assert scoped_run(anchor_run, None) is anchor_run
    scope = Scope(suppliers=frozenset({mine}), buyer_codes=frozenset(), items=frozenset())
    kept = scoped_run(anchor_run, scope)
    full = [dump(i) for i in anchor_run.items]
    sub = [dump(i) for i in kept.items]
    assert sub and len(sub) < len(full)
    assert sub == [
        d for d, i in zip(full, anchor_run.items, strict=True) if i.event.po_supplier == mine
    ]
    assert kept.summary.announced + kept.summary.predicted == len(sub)
    assert kept.summary.risk_scoring_date == anchor_run.summary.risk_scoring_date
    assert summary_of(anchor_run.summary, list(anchor_run.items)) == anchor_run.summary


def test_the_pipeline_is_identical_with_scoping_on(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str, anchor_run: DailyRun
) -> None:
    """The run the API caches is the pipeline's, unchanged; an admin with scoping on sees it."""
    admin = _user(Role.ADMIN, "admin")
    client = _client(package_dir, monkeypatch, scoping="on")
    body = _get(client, "/ui/events", admin, limit=1000).json()
    assert [c["key"] for c in body["items"]] == [i.key for i in anchor_run.items]
    assert body["summary"] == anchor_run.summary.model_dump(mode="json") and body["scope"] is None
    with ContractData(package_dir) as data:
        again = run_daily_triage(data, date.fromisoformat(ANCHOR))
    assert [dump(i) for i in again.items] == [dump(i) for i in anchor_run.items]


def test_buyer_sees_only_their_suppliers_everywhere(
    on: TestClient, anchor_run: DailyRun, mine: str
) -> None:
    buyer = _user(Role.BUYER, "buyer", suppliers=frozenset({mine}))
    body = _get(on, "/ui/events", buyer, limit=1000).json()
    keys = [c["key"] for c in body["items"]]
    expected = [i.key for i in anchor_run.items if i.event.po_supplier == mine]
    assert keys == expected and body["scope"] == {"suppliers": 1, "buyer_codes": 0}
    assert body["summary"]["announced"] + body["summary"]["predicted"] == len(keys)

    inside = next(
        i for i in anchor_run.items if i.event.po_supplier == mine and i.source == "announced"
    )
    other = next(i for i in anchor_run.items if i.event.po_supplier != mine)
    for path in ("", "/links", "/decisions", "/draft"):
        assert _get(on, f"/ui/events/{inside.key}{path}", buyer).status_code == 200, path
        assert _get(on, f"/ui/events/{other.key}{path}", buyer).status_code == 404, path
    post = {"planner_action": "accept", "reason": "ok", "actor": "buyer"}
    params = {"as_of": ANCHOR}
    assert (
        on.post(
            f"/ui/events/{other.key}/decision",
            headers=_as(buyer),
            params=params,
            json=post | {"event_key": other.event_key},
        ).status_code
        == 404
    )
    assert (
        on.post(
            f"/ui/events/{inside.key}/decision",
            headers=_as(buyer),
            params=params,
            json=post | {"event_key": inside.event_key},
        ).status_code
        == 200
    )
    ask = {"question": "why?"}
    assert (
        on.post(
            f"/ui/events/{other.key}/assistant", headers=_as(buyer), params=params, json=ask
        ).status_code
        == 404
    )
    assert (
        on.post(
            f"/ui/events/{inside.key}/assistant", headers=_as(buyer), params=params, json=ask
        ).status_code
        == 200
    )
    use = {"kind": "draft_copied", "language": "it", "actor": "buyer", "event_key": other.event_key}
    assert (
        on.post(
            f"/ui/events/{other.key}/draft-use", headers=_as(buyer), params=params, json=use
        ).status_code
        == 404
    )

    csv = _get(on, "/ui/exports/today.csv", buyer, lang="en").content.decode("utf-8")
    assert len(csv.strip().splitlines()) == 1 + len(keys)
    assert other.event.po_supplier not in csv or other.event.po_supplier == mine
    today = date.today().isoformat()
    log = on.get(
        "/ui/exports/decisions.csv",
        headers=_as(buyer),
        params={"start": today, "end": today, "lang": "en"},
    )
    # the audit log is shared and append-only: other tests' decisions are there too; the
    # buyer's export keeps only the items visible to them (their own decision among them)
    assert log.status_code == 200
    rows = log.content.decode().lstrip("\ufeff").strip().splitlines()[1:]
    visible = {i.key for i in anchor_run.items if i.event.po_supplier == mine}
    assert rows and all(r.split(",")[0].split(" ")[0] in visible for r in rows)
    assert any(r.split(",")[0] == inside.key and ",buyer," in r for r in rows)

    cases = _get(on, "/ui/demo-cases", buyer).json()["cases"]
    assert all(
        c["key"] in {i.key for i in anchor_run.items if i.event.po_supplier == mine}
        or c["as_of"] != ANCHOR
        for c in cases
    )


def test_buyer_code_scope_and_empty_assignment(
    on: TestClient, package_dir: Path, anchor_run: DailyRun
) -> None:
    item = next(i for i in anchor_run.items if i.event.item)
    with ContractData(package_dir) as data:
        code = next(
            c
            for c in data.buyer_codes()
            if item.event.item.upper() in data.items_of_buyer_codes(frozenset({c}))
        )
        items = data.items_of_buyer_codes(frozenset({code}))
    by_code = _user(Role.BUYER, "bycode", codes=frozenset({code}))
    keys = [c["key"] for c in _get(on, "/ui/events", by_code, limit=1000).json()["items"]]
    assert item.key in keys
    assert keys == [i.key for i in anchor_run.items if (i.event.item or "").upper() in items]
    nobody = _user(Role.BUYER, "nobody")
    empty = _get(on, "/ui/events", nobody).json()
    assert empty["items"] == [] and empty["scope"] == {"suppliers": 0, "buyer_codes": 0}


def test_controller_and_sales_see_all_and_sales_cannot_act(
    on: TestClient, anchor_run: DailyRun
) -> None:
    controller = _user(Role.MRP_CONTROLLER, "ctl")
    sales = _user(Role.SALES, "sales")
    for uid in (controller, sales):
        body = _get(on, "/ui/events", uid, limit=1000).json()
        assert len(body["items"]) == len(anchor_run.items) and body["scope"] is None
    key = anchor_run.items[0].key
    post = {
        "planner_action": "accept",
        "event_key": anchor_run.items[0].event_key,
        "reason": "ok",
        "actor": "x",
    }
    params = {"as_of": ANCHOR}
    assert (
        on.post(
            f"/ui/events/{key}/decision", headers=_as(sales), params=params, json=post
        ).status_code
        == 403
    )
    assert on.post("/ui/demo/reset", headers=_as(sales), json={"actor": "x"}).status_code == 403
    assert (
        on.post(
            f"/ui/events/{key}/decision", headers=_as(controller), params=params, json=post
        ).status_code
        == 200
    )
    who = on.get(f"/auth/users/{sales}", headers=TOKEN).json()
    assert (
        who["role"] == "sales" and "act_on_events" not in who["capabilities"] and not who["scoped"]
    )


def test_scoping_on_needs_the_user(on: TestClient) -> None:
    assert _get(on, "/ui/events", None).status_code == 401
    assert (
        on.get(
            "/ui/events", headers={**TOKEN, "X-User-Id": "abc"}, params={"as_of": ANCHOR}
        ).status_code
        == 401
    )
    assert (
        on.get(
            "/ui/events", headers={**TOKEN, "X-User-Id": "999999"}, params={"as_of": ANCHOR}
        ).status_code
        == 401
    )


def test_legacy_names_and_no_scope_by_default(
    package_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    clean_db: str,
    anchor_run: DailyRun,
    mine: str,
) -> None:
    buyer = _user(Role.PLANNER, "planner", suppliers=frozenset({mine}))
    client = _client(package_dir, monkeypatch, scoping="off", model="legacy")
    assert len(_get(client, "/ui/events", buyer, limit=1000).json()["items"]) == len(
        anchor_run.items
    )
    assert len(_get(client, "/ui/events", None, limit=1000).json()["items"]) == len(
        anchor_run.items
    )
    who = client.get(f"/auth/users/{buyer}", headers=TOKEN).json()
    assert who["role"] == "planner" and not who["scoped"]
    v2 = _client(package_dir, monkeypatch, scoping="on", model="v2")
    assert v2.get(f"/auth/users/{buyer}", headers=TOKEN).json() | {"capabilities": []} == {
        **who,
        "role": "buyer",
        "scoped": True,
        "capabilities": [],
    }


def test_admin_assignments(on: TestClient, package_dir: Path, mine: str) -> None:
    admin = _user(Role.ADMIN, "admin")
    buyer = _user(Role.BUYER, "buyer")
    sales = _user(Role.SALES, "sales")
    assert on.get("/ui/admin/assignments", headers=TOKEN).status_code == 401
    assert on.get("/ui/admin/assignments", headers=_as(sales)).status_code == 403
    body = on.get("/ui/admin/assignments", headers=_as(admin)).json()
    assert body["role_model"] == "v2" and body["scoping"] is True
    with ContractData(package_dir) as data:
        assert body["supplier_accounts"] == list(data.supplier_accounts())
        assert body["buyer_codes"] == list(data.buyer_codes())
    row = next(u for u in body["users"] if u["id"] == buyer)
    assert row["scoped"] and row["suppliers"] == [] and row["role"] == "buyer"
    put = on.put(
        f"/ui/admin/assignments/{buyer}",
        headers=_as(admin),
        json={"suppliers": [mine], "buyer_codes": ["128"]},
    )
    assert (
        put.status_code == 200
        and put.json()["suppliers"] == [mine]
        and put.json()["buyer_codes"] == ["128"]
    )
    with session_scope() as s:
        assert planners.assignment(s, buyer) == (frozenset({mine}), frozenset({"128"}))
    bad = on.put(
        f"/ui/admin/assignments/{buyer}", headers=_as(admin), json={"suppliers": ["12345678"]}
    )
    assert bad.status_code == 422
    assert (
        on.put(
            f"/ui/admin/assignments/{buyer}", headers=_as(admin), json={"suppliers": ["x"]}
        ).status_code
        == 422
    )
    assert on.put("/ui/admin/assignments/999999", headers=_as(admin), json={}).status_code == 404
    assert on.put(f"/ui/admin/assignments/{buyer}", headers=_as(sales), json={}).status_code == 403
    cleared = on.put(f"/ui/admin/assignments/{buyer}", headers=_as(admin), json={})
    assert cleared.json()["suppliers"] == [] and cleared.json()["buyer_codes"] == []


def test_admin_assignments_without_a_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str
) -> None:
    """A fresh install has no package yet: the users still list (empty choices), so the admin
    can reach Settings > Connections and run the first export; saving suppliers waits for data."""
    empty = tmp_path / "no-package"
    empty.mkdir()
    client = _client(empty, monkeypatch, scoping="on")
    try:
        admin = _user(Role.ADMIN, "admin")
        buyer = _user(Role.BUYER, "buyer")
        response = client.get("/ui/admin/assignments", headers=_as(admin))
        assert response.status_code == 200
        body = response.json()
        assert body["supplier_accounts"] == [] and body["buyer_codes"] == []
        assert {u["id"] for u in body["users"]} >= {admin, buyer}
        put = client.put(
            f"/ui/admin/assignments/{buyer}", headers=_as(admin), json={"suppliers": []}
        )
        assert put.status_code == 503
    finally:
        events_api.clear_caches()
        demo_api.clear_cache()
