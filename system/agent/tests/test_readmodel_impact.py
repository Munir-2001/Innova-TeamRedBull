"""Impact v1 links respect as_of: only production orders that exist and still need the item."""

from datetime import date
from pathlib import Path

import duckdb
import pytest

from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.readmodel.config import RulesConfig
from innova_agent.readmodel.service import ReadService
from innova_agent.readmodel.store import DataStore

AS_OF = date(2025, 6, 30)


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("impact")
    write_dataset(GeneratorConfig(), out)
    return out


def test_links_only_use_facts_known_at_as_of(data_dir: Path) -> None:
    store = DataStore(data_dir)
    service = ReadService(store, RulesConfig())
    linked = [v for v in service.open_views(AS_OF) if v.facts.prod_orders]
    assert linked, "synthetic data must contain impacted lines"
    con = duckdb.connect(str(data_dir / "innova_analytics.duckdb"), read_only=True)
    for view in linked[:40]:
        prods, customers = store.downstream_detail(view.facts, AS_OF)
        assert len(prods) == view.facts.prod_orders
        assert len(customers) == view.facts.customer_lines
        for p in prods:
            created = con.execute(
                "SELECT min(o.d_order) FROM production_components c "
                "JOIN production_orders o ON o.a = c.a AND o.s = c.s AND o.n = c.n "
                "WHERE c.production_order = ? AND c.component = ?",
                [p["prod_order"], view.facts.item],
            ).fetchone()[0]  # type: ignore[index]
            assert created <= AS_OF
        if customers:
            assert view.facts.earliest_customer_due is not None
