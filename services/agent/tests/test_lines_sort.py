"""Order of /lines: need date, then biggest promise gap, lines without a promise last."""

from datetime import date, timedelta
from types import SimpleNamespace

from fastapi.testclient import TestClient

from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.domain import LineView, build_view
from innova_agent.readmodel.service import ReadService
from tests import test_ui_api as base
from tests.readmodel_helpers import DATA_END, NEED, ORDER, email, facts
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client

AS_OF = date(2025, 6, 16)


def _view(n: str, promise: date | None) -> LineView:
    mails = () if promise is None else (email(int(n), ORDER + timedelta(days=1), new_date=promise),)
    return build_view(facts(*mails, n=n), AS_OF, DATA_END, RulesConfig())


def test_a_zero_gap_sorts_before_lines_without_a_promise() -> None:
    late = _view("5000", NEED + timedelta(days=7))
    on_need = _view("9000", NEED)  # gap 0: a promise, exactly on the need date
    early = _view("8000", NEED - timedelta(days=7))
    unconfirmed = _view("1000", None)
    assert (late.gap_wd, on_need.gap_wd, unconfirmed.gap_wd) == (5, 0, None)
    store = SimpleNamespace(supplier_names={}, item_descriptions={}, meta=None)
    service = ReadService(store, RulesConfig())  # type: ignore[arg-type]
    views = [unconfirmed, early, on_need, late]
    service.open_views = lambda as_of: list(views)  # type: ignore[method-assign]
    keys = [r.key for r in service.lines(AS_OF, scope="open").items]
    assert keys == [v.facts.key for v in (late, on_need, early, unconfirmed)]


def test_api_lines_sort_by_need_date_then_biggest_gap(client: TestClient) -> None:
    rows = get(client, "/lines", scope="open", limit=5000)["items"]
    keys = [(r["need_date"], -(r["gap_wd"] if r["gap_wd"] is not None else -10_000)) for r in rows]
    assert keys == sorted(keys)
