"""Live-data wiring of the event screens (20 Nov 2026), on the synthetic package only:

- item descriptions from the optional item reference (`reference/items.parquet`) on the cards,
  the detail and the links; none without the file;
- the customer-line counts of the links response, over every link (paging never cuts them),
  equal to the item's `customer_lines_hit` and to Customer deliveries' rule;
- Cyberplan's proposal (`mrp_moves`) per production order of the links, only the move messages
  exported on or before as_of, next to our estimate and never mixed into it;
- the admin's role change: running-model roles only, own role and the last admin refused, one
  audit row with the old and the new role.
"""

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from innova_agent import users
from innova_agent.api import events as events_api
from innova_agent.api.customers import customer_lines
from innova_agent.api.main import create_app
from innova_agent.db import session_scope
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.models import AuditLog, Role, User
from innova_agent.pipeline.models import DailyRun
from innova_agent.pipeline.run import run_daily_triage
from innova_agent.readmodel.store import REFERENCE_ITEMS
from steps.shared.data.base import norm
from steps.shared.data.contract_data import ContractData
from tests.conftest import TEST_TOKEN, _clear_caches

ANCHOR = "2025-06-16"
HEADERS = {"X-Internal-Token": TEST_TOKEN}
PASSWORD = "long enough password"


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("live-wiring")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def anchor_run(package_dir: Path) -> DailyRun:
    with ContractData(package_dir) as data:
        return run_daily_triage(data, date.fromisoformat(ANCHOR))


def _all_items(package_dir: Path) -> list[str]:
    with duckdb.connect() as con:
        rows = con.execute(
            "SELECT DISTINCT ar_codart FROM read_parquet(?) ORDER BY 1",
            [str(package_dir / "contract" / "item_master.parquet")],
        ).fetchall()
    return [str(r[0]) for r in rows]


@pytest.fixture(scope="module")
def described_dir(package_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The package plus an item reference: every item but the first, 'desc <code>' (invented)."""
    out = tmp_path_factory.mktemp("live-wiring-described") / "pkg"
    shutil.copytree(package_dir, out)
    codes = _all_items(package_dir)[1:]
    target = out / REFERENCE_ITEMS
    target.parent.mkdir(parents=True)
    with duckdb.connect() as con:
        con.execute("CREATE TABLE r (item VARCHAR, description VARCHAR)")
        con.executemany("INSERT INTO r VALUES (?, ?)", [(c, f"desc {c}") for c in codes])
        con.execute(f"COPY r TO '{target}' (FORMAT parquet)")
    return out


def _client(data_dir: Path, monkeypatch: pytest.MonkeyPatch, **env: str) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    _clear_caches()
    events_api.clear_caches()
    return TestClient(create_app())


@pytest.fixture
def plain(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch)
    events_api.clear_caches()


@pytest.fixture
def described(described_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(described_dir, monkeypatch)
    events_api.clear_caches()


def _get(client: TestClient, path: str, **params: Any) -> Any:
    response = client.get(path, headers=HEADERS, params={"as_of": ANCHOR, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _with_links(run: DailyRun) -> str:
    return max(run.items, key=lambda i: len(i.impact.links)).key


# ---------------------------------------------------------------- item descriptions
def test_no_reference_no_descriptions(plain: TestClient, anchor_run: DailyRun) -> None:
    key = _with_links(anchor_run)
    assert _get(plain, "/ui/events")["item_descriptions"] == {}
    assert _get(plain, f"/ui/events/{key}")["item_descriptions"] == {}
    assert _get(plain, f"/ui/events/{key}/links")["item_descriptions"] == {}


def test_descriptions_of_the_codes_shown(
    described: TestClient, anchor_run: DailyRun, package_dir: Path
) -> None:
    missing = _all_items(package_dir)[0]
    cards = _get(described, "/ui/events")
    shown = {c["item"] for c in cards["items"] if c["item"]}
    assert cards["item_descriptions"]
    assert set(cards["item_descriptions"]) <= shown
    for code, text in cards["item_descriptions"].items():
        assert text == f"desc {norm(code)}"
    assert missing not in cards["item_descriptions"]
    item = next(i for i in anchor_run.items if i.event.item and i.event.item != missing)
    detail = _get(described, f"/ui/events/{item.key}")
    assert detail["item_descriptions"] == {item.event.item: f"desc {norm(item.event.item)}"}
    key = _with_links(anchor_run)
    page = _get(described, f"/ui/events/{key}/links", offset=0, limit=2)
    codes = {c for x in page["items"] for c in (x["need_item"], x["prod_item"]) if c}
    assert set(page["item_descriptions"]) <= codes
    assert set(page["item_descriptions"]) == codes - {missing}


# ---------------------------------------------------------------- customer-line counts
def test_customer_line_counts_cover_every_link(plain: TestClient, anchor_run: DailyRun) -> None:
    for item in anchor_run.items:
        lines = {(x.ca, x.cn, x.cr) for x in item.impact.links if x.cn is not None}
        whole = _get(plain, f"/ui/events/{item.key}/links")
        page = _get(plain, f"/ui/events/{item.key}/links", offset=0, limit=1)
        assert whole["customer_lines_total"] == page["customer_lines_total"] == len(lines)
        assert whole["customer_lines_late"] == page["customer_lines_late"]
        assert whole["customer_lines_late"] == item.impact.summary.customer_lines_hit
        one = replace(anchor_run, items=(item,))
        assert whole["customer_lines_late"] == sum(1 for c in customer_lines(one) if c.late)


# ---------------------------------------------------------------- Cyberplan proposal
def _moves(package_dir: Path) -> list[tuple[str, date, date]]:
    """(code, exported on, proposed due) of every synthetic move message."""
    with duckdb.connect() as con:
        rows = con.execute(
            "SELECT upper(trim(CODE)), CAST(EXPDATE AS TIMESTAMP)::DATE, "
            "CAST(DUEDATE AS TIMESTAMP)::DATE FROM read_parquet(?)",
            [str(package_dir / "contract" / "mrp_moves.parquet")],
        ).fetchall()
    return [(str(c), e, d) for c, e, d in rows]


def test_mrp_moves_known_at_as_of_only(package_dir: Path) -> None:
    moves = _moves(package_dir)
    assert moves
    code, exported, due = moves[0]
    with ContractData(package_dir) as data:
        assert data.mrp_moves([code], exported - timedelta(days=1)).get(code) is None
        found = data.mrp_moves([f"  {code.lower()} "], exported)[code]
        assert found["proposed_due"] == due and found["exported_on"] == exported
        assert data.mrp_moves([], exported) == {} and data.mrp_moves([None], exported) == {}


def _prod_code(run: DailyRun) -> str:
    key = _with_links(run)
    item = next(i for i in run.items if i.key == key)
    return next(x.prod_code for x in item.impact.links if x.prod_code)


@pytest.fixture(scope="module")
def moves_dir(
    package_dir: Path, anchor_run: DailyRun, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    """The package plus three move messages on one production order of the day: two exported
    before the anchor (the later one is Cyberplan's proposal) and one after it (not known yet)."""
    out = tmp_path_factory.mktemp("live-wiring-moves") / "pkg"
    shutil.copytree(package_dir, out)
    contract = out / "contract"
    path = contract / "mrp_moves.parquet"
    code = _prod_code(anchor_run)
    as_of = date.fromisoformat(ANCHOR)
    extra = [  # (exported, proposed due)
        (as_of - timedelta(days=10), as_of + timedelta(days=20)),
        (as_of - timedelta(days=2), as_of + timedelta(days=30)),
        (as_of + timedelta(days=3), as_of + timedelta(days=60)),
    ]
    with duckdb.connect() as con:
        con.execute("CREATE TABLE m AS SELECT * FROM read_parquet(?)", [str(path)])
        for n, (exported, due) in enumerate(extra):
            con.execute(
                "INSERT INTO m (ID, CODE, CORDER, ITEM_CODE, QTY, STDATE, DUEDATE, EXPDATE) "
                "VALUES (?, ?, NULL, 'X', '1.0000', ?, ?, ?)",
                [
                    f"9000{n}",
                    code,
                    f"{due} 00:00:00.000",
                    f"{due} 00:00:00.000",
                    f"{exported} 00:00:00.000",
                ],
            )
        con.execute(f"COPY m TO '{path}' (FORMAT parquet)")
        rows = con.execute("SELECT count(*) FROM m").fetchone()
    manifest = json.loads((contract / "MANIFEST.json").read_text("utf-8"))
    manifest["row_counts"]["mrp_moves"] = rows[0] if rows else 0
    (contract / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    return out


@pytest.fixture
def moved(moves_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield _client(moves_dir, monkeypatch)
    events_api.clear_caches()


def test_mrp_takes_the_latest_move_known_at_as_of(moved: TestClient, anchor_run: DailyRun) -> None:
    code = _prod_code(anchor_run)
    body = _get(moved, f"/ui/events/{_with_links(anchor_run)}/mrp")
    proposal = next(p for p in body["items"] if p["prod_code"] == code)
    as_of = date.fromisoformat(ANCHOR)
    assert proposal["mrp_due"] == (as_of + timedelta(days=30)).isoformat()
    assert proposal["mrp_exported_on"] == (as_of - timedelta(days=2)).isoformat()
    # a day before the second message, the first one is the proposal
    earlier = (as_of - timedelta(days=3)).isoformat()
    before = moved.get(
        f"/ui/events/{_with_links(anchor_run)}/mrp", headers=HEADERS, params={"as_of": earlier}
    )
    if before.status_code == 200:  # the item may not be on that day's list
        found = [p for p in before.json()["items"] if p["prod_code"] == code]
        assert all(p["mrp_due"] == (as_of + timedelta(days=20)).isoformat() for p in found)


def test_mrp_endpoint_beside_our_estimate(
    moved: TestClient, anchor_run: DailyRun, moves_dir: Path
) -> None:
    plain = moved
    moves = _moves(moves_dir)
    as_of = date.fromisoformat(ANCHOR)
    known: dict[str, tuple[date, date]] = {}
    for code, exported, due in moves:
        if exported <= as_of and (code not in known or exported > known[code][0]):
            known[code] = (exported, due)
    seen_proposal = False
    for item in anchor_run.items:
        body = _get(plain, f"/ui/events/{item.key}/mrp")
        codes = {x.prod_code for x in item.impact.links if x.prod_code}
        assert body["orders"] == len(codes) and body["event_key"] == item.event_key
        expected = sorted(c for c in codes if norm(c) in known)
        assert [p["prod_code"] for p in body["items"]] == expected
        assert body["with_proposal"] == len(expected)
        for p in body["items"]:
            exported, due = known[norm(p["prod_code"]) or ""]
            assert p["mrp_due"] == due.isoformat()
            assert p["mrp_exported_on"] == exported.isoformat() <= ANCHOR
            ours = max(
                (x.new_completion for x in item.impact.links if x.prod_code == p["prod_code"]),
                key=lambda d: d or date.min,
            )
            assert p["new_completion"] == (ours.isoformat() if ours else None)
            seen_proposal = True
        # the engine's links are untouched by the MRP's proposal
        links = _get(plain, f"/ui/events/{item.key}/links")["items"]
        assert [x["new_completion"] for x in links] == [
            x.new_completion.isoformat() if x.new_completion else None for x in item.impact.links
        ]
    assert seen_proposal, "the fixture day should have at least one Cyberplan move"


def test_mrp_unknown_item_is_404(plain: TestClient) -> None:
    response = plain.get("/ui/events/nope/mrp", headers=HEADERS, params={"as_of": ANCHOR})
    assert response.status_code == 404


# ---------------------------------------------------------------- role change (admin)
def _user(role: Role, name: str) -> int:
    with session_scope() as s:
        return users.create_user(
            s, email=f"{name}@t.example", display_name=name, role=role, password=PASSWORD, actor="t"
        ).id


def _as(uid: int) -> dict[str, str]:
    return {**HEADERS, "X-User-Id": str(uid)}


@pytest.fixture
def v2(package_dir: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str) -> Iterator[TestClient]:
    yield _client(package_dir, monkeypatch, ROLE_MODEL="v2")
    events_api.clear_caches()


def _role_rows(uid: int) -> list[dict[str, Any]]:
    with session_scope() as s:
        rows = s.scalars(
            select(AuditLog).where(
                AuditLog.action == "user.role_change", AuditLog.entity_id == str(uid)
            )
        ).all()
        return [dict(r.details) for r in rows]


def test_role_change_table(v2: TestClient) -> None:
    admin = _user(Role.ADMIN, "admin")
    buyer = _user(Role.BUYER, "buyer")
    sales = _user(Role.SALES, "sales")
    path = f"/ui/admin/users/{buyer}/role"
    assert v2.put(path, headers=HEADERS, json={"role": "sales"}).status_code == 401
    assert v2.put(path, headers=_as(sales), json={"role": "sales"}).status_code == 403
    cases = [  # (target, role, status)
        (buyer, "mrp_controller", 200),
        (buyer, "planner", 422),  # a legacy name under ROLE_MODEL=v2
        (buyer, "nobody", 422),
        (admin, "buyer", 409),  # own role
        (999_999, "buyer", 404),
    ]
    for target, role, code in cases:
        response = v2.put(f"/ui/admin/users/{target}/role", headers=_as(admin), json={"role": role})
        assert response.status_code == code, (target, role, response.text)
    with session_scope() as s:
        assert s.get(User, buyer).role == Role.MRP_CONTROLLER  # type: ignore[union-attr]
    assert _role_rows(buyer) == [{"from": "buyer", "to": "mrp_controller"}]
    same = v2.put(path, headers=_as(admin), json={"role": "mrp_controller"})
    assert same.status_code == 200 and same.json()["role"] == "mrp_controller"
    assert len(_role_rows(buyer)) == 1  # no change, no row
    assert _role_rows(admin) == []


def test_an_admin_always_remains(v2: TestClient) -> None:
    first = _user(Role.ADMIN, "first")
    second = _user(Role.ADMIN, "second")
    ok = v2.put(f"/ui/admin/users/{second}/role", headers=_as(first), json={"role": "sales"})
    assert ok.status_code == 200 and ok.json()["role"] == "sales" and not ok.json()["scoped"]
    # `first` is now the only admin: it cannot demote itself, and only an admin may call
    assert (
        v2.put(f"/ui/admin/users/{first}/role", headers=_as(first), json={"role": "buyer"})
    ).status_code == 409
    assert (
        v2.put(f"/ui/admin/users/{first}/role", headers=_as(second), json={"role": "buyer"})
    ).status_code == 403


def test_legacy_model_names(
    package_dir: Path, monkeypatch: pytest.MonkeyPatch, clean_db: str
) -> None:
    client = _client(package_dir, monkeypatch, ROLE_MODEL="legacy")
    try:
        admin = _user(Role.ADMIN, "admin")
        other = _user(Role.BUYER, "other")
        response = client.put(
            f"/ui/admin/users/{other}/role", headers=_as(admin), json={"role": "controller"}
        )
        assert response.status_code == 200 and response.json()["role"] == "controller"
        with session_scope() as s:
            assert s.get(User, other).role == Role.MRP_CONTROLLER  # type: ignore[union-attr]
        assert (
            client.put(
                f"/ui/admin/users/{other}/role", headers=_as(admin), json={"role": "sales"}
            ).status_code
            == 422
        )
    finally:
        events_api.clear_caches()
