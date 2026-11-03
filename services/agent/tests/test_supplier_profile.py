"""`supplier_profile` (contract Part B7): the optional supplier-language table, end to end.

Schema and contract check, the synthetic generator (mostly 'it', some 'en', one 'de', a few
missing), the as-of-agnostic read through ChainData, and the draft endpoint's
`supplier_language`. Synthetic data only.
"""

import shutil
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.contract import schema as cs
from innova_agent.contract.reader import ContractError, check_package
from innova_agent.data.contract_data import ContractData
from innova_agent.fixtures.chain_tables import PROFILE_MISSING_EVERY, supplier_profile_rows
from innova_agent.fixtures.chain_world import ChainConfig, build_world
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.pipeline.pseudo_data import WithPseudoEvents
from innova_agent.pipeline.run import run_daily_triage

HEADERS = {"X-Internal-Token": "test-internal-token"}
ANCHOR = "2025-06-16"


@pytest.fixture(scope="module")
def package_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("profile")
    write_contract(ChainConfig(), out)
    return out


def _profile(data: Path) -> Path:
    return data / cs.CONTRACT_DIR / cs.SUPPLIER_PROFILE.file


def test_schema_is_optional_reference_data_keyed_by_supplier() -> None:
    spec = cs.BY_NAME["supplier_profile"]
    assert spec.optional and spec.key == ("supplier",)
    assert spec.enums["language"] == frozenset({"it", "en", "de", "fr", "es"})
    assert "language" in spec.required


def test_generator_mostly_it_some_en_a_few_missing() -> None:
    world = build_world(ChainConfig())
    rows = supplier_profile_rows(world)
    accounts = {s.account for s in world.suppliers}
    counts = Counter(str(r["language"]) for r in rows)
    assert counts["it"] > counts["en"] > 0 and counts["de"] == 1
    missing = accounts - {str(r["supplier"]) for r in rows}
    assert len(missing) == len(accounts) // PROFILE_MISSING_EVERY > 0
    assert all(len(str(r["supplier"])) == 8 for r in rows)


def test_contract_check_accepts_absent_and_rejects_bad_rows(
    package_dir: Path, tmp_path: Path
) -> None:
    assert "supplier_profile" in check_package(package_dir).tables
    absent = tmp_path / "absent"
    shutil.copytree(package_dir, absent)
    _profile(absent).unlink()
    assert "supplier_profile" not in check_package(absent).tables

    bad = tmp_path / "bad"
    shutil.copytree(package_dir, bad)
    table = pq.read_table(_profile(bad))
    rows = table.to_pylist()
    rows.append({"supplier": rows[0]["supplier"], "language": "xx"})  # duplicate key + bad value
    pq.write_table(pa.Table.from_pylist(rows, schema=cs.SUPPLIER_PROFILE.schema), _profile(bad))
    with pytest.raises(ContractError) as err:
        check_package(bad)
    text = str(err.value)
    assert "supplier_profile.language: unknown values ['xx']" in text
    assert "supplier_profile: 1 duplicated keys" in text


def test_chain_data_reads_the_language_as_of_agnostic(package_dir: Path, tmp_path: Path) -> None:
    rows = pq.read_table(_profile(package_dir)).to_pylist()
    known = {str(r["supplier"]): str(r["language"]) for r in rows}
    with ContractData(package_dir) as data:
        accounts = data.supplier_accounts()
        assert accounts == tuple(sorted(accounts)) and set(known) <= set(accounts) | set(known)
        for account, language in known.items():
            assert data.supplier_language(account) == language
            assert data.supplier_language(f" {account.lower()} ") == language  # upper(trim())
        unknown = next(a for a in accounts if a not in known)
        assert data.supplier_language(unknown) is None
        # the pseudo-event wrapper of the predicted items delegates the reference reads
        pseudo = WithPseudoEvents(data, [], {}, {})
        assert pseudo.supplier_language(next(iter(known))) == next(iter(known.values()))
        assert pseudo.supplier_accounts() == accounts
    absent = tmp_path / "absent"
    shutil.copytree(package_dir, absent)
    _profile(absent).unlink()
    with ContractData(absent) as data:
        assert data.supplier_language(next(iter(known))) is None


def test_buyer_code_items(package_dir: Path) -> None:
    item_master = pq.read_table(package_dir / cs.CONTRACT_DIR / "item_master.parquet").to_pylist()
    code = str(item_master[0]["ar_codappr"])
    expected = {str(r["ar_codart"]).upper() for r in item_master if r["ar_codappr"] == code}
    with ContractData(package_dir) as data:
        assert data.items_of_buyer_codes(frozenset({code})) == expected
        assert data.items_of_buyer_codes(frozenset({f" {code} "})) == expected
        assert data.items_of_buyer_codes(frozenset()) == frozenset()
        assert data.items_of_buyer_codes(frozenset({"no-such-code"})) == frozenset()
        pseudo = WithPseudoEvents(data, [], {}, {})
        assert pseudo.items_of_buyer_codes(frozenset({code})) == expected


@pytest.fixture
def client(package_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("DATA_DIR", str(package_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    from tests.conftest import _clear_caches

    _clear_caches()
    events_api.clear_caches()
    yield TestClient(create_app())
    events_api.clear_caches()


def test_draft_carries_the_supplier_language(client: TestClient, package_dir: Path) -> None:
    with ContractData(package_dir) as data:
        run = run_daily_triage(data, date.fromisoformat(ANCHOR))
        drafted = [i for i in run.items if i.source == "announced" and not i.link_by_hand]
        assert drafted
        for item in drafted:
            body = client.get(
                f"/ui/events/{item.key}/draft",
                headers=HEADERS,
                params={"as_of": ANCHOR, "lang": "it"},
            ).json()
            assert body["supplier_language"] == data.supplier_language(item.event.po_supplier)
