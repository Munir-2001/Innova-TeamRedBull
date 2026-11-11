"""The machine profile and the real-data lock (`innova_agent.machine`), table-driven.

"Real" data here is always a temp copy of the synthetic data with its manifest flag flipped (or
its marker removed): no real data is involved. Every opening point is checked on a laptop
(refused), and the same copy is checked to open on the silver Mac.
"""

import json
import shutil
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from innova_agent import cli
from innova_agent.api import events as events_api
from innova_agent.api.main import create_app
from innova_agent.bench import BenchConfig, run_bench
from innova_agent.config import Settings, get_settings
from innova_agent.evidence.truth import load_truth
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.fixtures.scenario import GeneratorConfig
from innova_agent.fixtures.writer import write_dataset
from innova_agent.importer.run import _read as read_import
from innova_agent.machine import (
    MachineLockError,
    allows,
    ensure_package_allowed,
    ensure_store_allowed,
    repo_root,
    under_real_root,
)
from innova_agent.readmodel.store import DataStore
from innova_agent.whereami import describe
from steps.s08_supplier_score.score import run_score
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package, open_contract
from steps.shared.data.contract_data import ContractData, open_data
from steps.shared.nightly.config import NightlyConfig, ScoreConfig
from steps.shared.nightly.export import run_export
from steps.shared.nightly.runner import run_nightly
from tests.conftest import TEST_TOKEN, _clear_caches
from tests.fixtures_labels import build_labelling_set
from tests.nightly_helpers import build_erp_source, export_section

AS_OF = date(2025, 12, 31)
HEADERS = {"X-Internal-Token": TEST_TOKEN}
LOCKED = "MACHINE=laptop and may only open synthetic data"


# ---- data: one synthetic folder and its copies marked real -------------------------------------
@pytest.fixture(scope="module")
def synthetic_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The analytics store + the contract package, as `make seed-synthetic` writes them."""
    out = tmp_path_factory.mktemp("synthetic") / "data"
    write_dataset(GeneratorConfig(), out)
    write_contract(ChainConfig(), out)
    return out


def _flag(manifest: Path, synthetic: bool | None) -> None:
    """Set the manifest's synthetic flag; None removes the marker file."""
    if synthetic is None:
        manifest.unlink()
        return
    loaded = json.loads(manifest.read_text("utf-8"))
    manifest.write_text(json.dumps({**loaded, "synthetic": synthetic}), encoding="utf-8")


@pytest.fixture(scope="module")
def real_dir(synthetic_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy whose two manifests (store and package) say `synthetic: false`."""
    out = tmp_path_factory.mktemp("marked-real") / "data"
    shutil.copytree(synthetic_dir, out)
    _flag(out / "MANIFEST.json", False)
    _flag(out / cs.CONTRACT_DIR / cs.MANIFEST, False)
    return out


@pytest.fixture(scope="module")
def unmarked_dir(synthetic_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy whose analytics store has no marker at all (counts as real on a laptop)."""
    out = tmp_path_factory.mktemp("unmarked") / "data"
    shutil.copytree(synthetic_dir, out)
    _flag(out / "MANIFEST.json", None)
    return out


def _machine(monkeypatch: pytest.MonkeyPatch, machine: str | None) -> None:
    if machine is None:
        monkeypatch.delenv("MACHINE", raising=False)
    else:
        monkeypatch.setenv("MACHINE", machine)
    _clear_caches()


# ---- the setting -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("env", "expected"),
    [(None, "laptop"), ("", "laptop"), ("  ", "laptop"), ("laptop", "laptop"),
     ("silver", "silver"), ("SILVER", "silver"), ("local", "local"), (" Local ", "local")],
)  # fmt: skip
def test_machine_setting(monkeypatch: pytest.MonkeyPatch, env: str | None, expected: str) -> None:
    _machine(monkeypatch, env)
    assert get_settings().machine == expected


def test_unknown_machine_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MACHINE", "black")
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("machine", "synthetic", "allowed"),
    [("laptop", True, True), ("laptop", False, False), ("laptop", None, False),
     ("silver", True, True), ("silver", False, True), ("silver", None, True)],
)  # fmt: skip
def test_allows(machine: Any, synthetic: bool | None, allowed: bool) -> None:
    assert allows(machine, synthetic) is allowed


# ---- every opening point -----------------------------------------------------------------------
def _close(result: Any) -> None:
    if isinstance(result, tuple) and len(result) == 2 and hasattr(result[1], "close"):
        result[1].close()
    elif hasattr(result, "close"):
        result.close()


OPENERS: dict[str, Callable[[Path], Any]] = {
    "check_package": check_package,
    "open_contract": open_contract,
    "ContractData": ContractData,
    "open_data": open_data,
    "evidence load_truth": load_truth,
    "ensure_package_allowed": ensure_package_allowed,
    "DataStore": DataStore,
    "importer": read_import,
    "ensure_store_allowed": ensure_store_allowed,
}


@pytest.mark.parametrize("opener", sorted(OPENERS))
@pytest.mark.parametrize(
    ("machine", "data", "opens"),
    [("laptop", "synthetic", True), (None, "synthetic", True), ("laptop", "real", False),
     (None, "real", False), ("silver", "real", True), ("silver", "synthetic", True)],
)  # fmt: skip
def test_opening_points(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    opener: str,
    machine: str | None,
    data: str,
    opens: bool,
) -> None:
    data_dir: Path = request.getfixturevalue(f"{data}_dir")
    _machine(monkeypatch, machine)
    if opens:
        _close(OPENERS[opener](data_dir))
        return
    with pytest.raises(MachineLockError) as caught:
        OPENERS[opener](data_dir)
    message = str(caught.value)
    assert LOCKED in message and "MACHINE=silver" in message and str(data_dir) in message


@pytest.mark.parametrize("opener", ["DataStore", "importer", "ensure_store_allowed"])
@pytest.mark.parametrize(("machine", "opens"), [("laptop", False), ("silver", True)])
def test_a_store_without_marker_counts_as_real(
    unmarked_dir: Path, monkeypatch: pytest.MonkeyPatch, opener: str, machine: str, opens: bool
) -> None:
    _machine(monkeypatch, machine)
    if opens:
        _close(OPENERS[opener](unmarked_dir))
    else:
        with pytest.raises(MachineLockError):
            OPENERS[opener](unmarked_dir)


def test_laptop_reads_no_table_of_a_real_package(
    real_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock fires on the manifest alone: a broken table behind it is never reached."""
    copy = tmp_path / "data"
    shutil.copytree(real_dir / cs.CONTRACT_DIR, copy / cs.CONTRACT_DIR)
    (copy / cs.CONTRACT_DIR / cs.PO_LINES.file).write_bytes(b"not parquet")
    _machine(monkeypatch, "laptop")
    with pytest.raises(MachineLockError):
        check_package(copy)


# ---- the CLIs ----------------------------------------------------------------------------------
def _cli_cases(data_dir: Path, out: Path, labels: tuple[Path, Path]) -> dict[str, list[str]]:
    sheets, key = labels
    return {
        "contract-check": ["contract-check", "--data-dir", str(data_dir)],
        "impact-run": ["impact-run", "--data-dir", str(data_dir), "--out", str(out / "impact")],
        "eval-cases": ["eval-cases", "--data-dir", str(data_dir), "--out", str(out / "c.jsonl")],
        "evidence": ["evidence", "workload", "--data-dir", str(data_dir), "--out", str(out / "e")],
        "bench": ["bench", "--data-dir", str(data_dir), "--out", str(out / "bench")],
        "label-score": ["label-score", "--dir", str(sheets), "--key", str(key),
                        "--out", str(out / "labels")],
    }  # fmt: skip


@pytest.mark.parametrize(
    "command", ["contract-check", "impact-run", "eval-cases", "evidence", "bench", "label-score"]
)
def test_clis_refuse_real_data_on_a_laptop(
    real_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    sheets, key = build_labelling_set(tmp_path / "labels")
    (sheets / "MANIFEST.json").write_text('{"synthetic": false}', encoding="utf-8")
    _machine(monkeypatch, None)
    argv = _cli_cases(real_dir, tmp_path / "out", (sheets, key))[command]
    assert cli.main(argv) == 2
    assert LOCKED in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(("marker", "code"), [(None, 2), ('{"synthetic": true}', 0)])
def test_label_score_needs_a_synthetic_marker_on_a_laptop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str | None, code: int
) -> None:
    sheets, key = build_labelling_set(tmp_path)
    (sheets / "MANIFEST.json").unlink()
    if marker:
        (sheets / "MANIFEST.json").write_text(marker, encoding="utf-8")
    _machine(monkeypatch, "laptop")
    argv = ["label-score", "--dir", str(sheets), "--key", str(key), "--out", str(tmp_path / "o")]
    assert cli.main(argv) == code


def test_label_score_opens_an_unmarked_folder_on_silver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sheets, key = build_labelling_set(tmp_path)
    (sheets / "MANIFEST.json").unlink()
    _machine(monkeypatch, "silver")
    argv = ["label-score", "--dir", str(sheets), "--key", str(key), "--out", str(tmp_path / "o")]
    assert cli.main(argv) == 0


def test_bench_refuses_before_running_anything(
    real_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def runner(kind: str, _args: dict[str, Any]) -> dict[str, Any]:
        calls.append(kind)
        return {}

    _machine(monkeypatch, "laptop")
    with pytest.raises(MachineLockError):
        run_bench(BenchConfig(real_dir, None, 1), runner)
    assert calls == []


# ---- the nightly runner ------------------------------------------------------------------------
@pytest.fixture(scope="module")
def erp_source(synthetic_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_erp_source(synthetic_dir, tmp_path_factory.mktemp("erp") / "erp.duckdb")


def _nightly(root: Path, source: Path, *, synthetic: bool) -> NightlyConfig:
    export = {**export_section(source), "synthetic": synthetic}
    return NightlyConfig.model_validate({"output_root": str(root), "export": export})


@pytest.mark.parametrize(
    ("machine", "synthetic", "ok"),
    [("laptop", True, True), (None, False, False), ("laptop", False, False),
     ("silver", False, True)],
)  # fmt: skip
def test_nightly_export_follows_its_synthetic_flag(
    erp_source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: str | None,
    synthetic: bool,
    ok: bool,
) -> None:
    _machine(monkeypatch, machine)
    cfg = _nightly(tmp_path / "nightly", erp_source, synthetic=synthetic)
    if ok:
        assert run_nightly(cfg, ("export",), AS_OF).ok
        return
    with pytest.raises(MachineLockError):
        run_nightly(cfg, ("export",), AS_OF)
    assert not cfg.packages_dir.exists() and not cfg.log_path.exists()  # nothing ran


def test_run_export_itself_refuses_a_real_export(
    erp_source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _machine(monkeypatch, "laptop")
    cfg = _nightly(tmp_path, erp_source, synthetic=False)
    assert cfg.export is not None
    with pytest.raises(MachineLockError):
        run_export(cfg.export, tmp_path / "pkg", AS_OF)
    assert not (tmp_path / "pkg").exists()


def test_nightly_score_refuses_a_real_current_package(
    erp_source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exported on silver, then the folder reaches a laptop: scoring it is refused."""
    _machine(monkeypatch, "silver")
    cfg = _nightly(tmp_path / "nightly", erp_source, synthetic=False)
    assert run_nightly(cfg, ("export",), AS_OF).ok
    _machine(monkeypatch, "laptop")
    scoring = cfg.model_copy(update={"score": ScoreConfig(model_card=tmp_path / "card.json")})
    with pytest.raises(MachineLockError):
        run_nightly(scoring, ("score",), AS_OF)
    with pytest.raises(MachineLockError):
        run_score(ScoreConfig(model_card=tmp_path / "card.json"), cfg.current.resolve(), AS_OF)


# ---- the API -----------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/ui/events-meta", "/ui/meta"])
@pytest.mark.parametrize(
    ("machine", "data", "status"),
    [(None, "real", 503), ("laptop", "real", 503), ("silver", "real", 200),
     (None, "synthetic", 200)],
)  # fmt: skip
def test_api_maps_the_lock_to_503(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    machine: str | None,
    data: str,
    status: int,
) -> None:
    data_dir: Path = request.getfixturevalue(f"{data}_dir")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    _machine(monkeypatch, machine)
    events_api.clear_caches()
    try:
        response = TestClient(create_app()).get(path, headers=HEADERS)
    finally:
        events_api.clear_caches()
    assert response.status_code == status, response.text
    if status == 503:
        assert LOCKED in response.json()["detail"]


# ---- whereami ----------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("machine", "data", "allowed", "kind"),
    [(None, "synthetic", True, "contract package synthetic"),
     ("laptop", "real", False, "contract package real"),
     ("silver", "real", True, "contract package real"),
     ("laptop", "unmarked", False, "analytics store  real (no synthetic marker)")],
)  # fmt: skip
def test_whereami(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    machine: str | None,
    data: str,
    allowed: bool,
    kind: str,
) -> None:
    data_dir: Path = request.getfixturevalue(f"{data}_dir")
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    _machine(monkeypatch, machine)
    assert cli.main(["whereami"]) == (0 if allowed else 1)
    out = capsys.readouterr().out
    assert f"MACHINE          {machine or 'laptop'}" in out
    assert kind in out and "export_date 2025-12-31" in out and "tables" in out
    assert out.rstrip().splitlines()[-1].startswith("✓" if allowed else "✗")
    for setting in ("LLM_PROVIDER", "DEMO_REAL_DATA", "ROLE_MODEL", "PLANNER_SCOPING",
                    "MARGIN_T2", "SHOW_EMAIL_TEXT"):  # fmt: skip
        assert setting in out


def test_whereami_on_a_missing_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "nope"))
    _machine(monkeypatch, None)
    report = describe(get_settings())
    assert not report.allowed and "(missing)" in report.lines[1]


# ---- MACHINE=local: real data only under REAL_DATA_ROOT, never inside the repo -------------------
REPO = repo_root()
LOCAL_LOCKED = "MACHINE=local and may open real data only under REAL_DATA_ROOT"


def test_repo_root_is_this_checkout() -> None:
    assert REPO is not None and (REPO / "steps").is_dir() and (REPO / "system" / "agent").is_dir()
    assert repo_root(Path("/")) is None


@pytest.fixture
def real_root(tmp_path: Path) -> Path:
    """A stand-in for ~/InnovaData: a temp folder, with no real data in it."""
    assert REPO is not None
    root = tmp_path / "InnovaData"
    (root / "contract_real").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    (root / "escape").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    (root / "into-repo").symlink_to(REPO, target_is_directory=True)
    (tmp_path / "alias").symlink_to(root, target_is_directory=True)
    return root


@pytest.mark.parametrize(
    ("relative", "inside"),
    [
        (".", True),  # the root itself
        ("contract_real", True),
        ("contract_real/contract", True),  # need not exist yet
        ("../elsewhere", False),  # outside the root
        ("contract_real/../../elsewhere", False),  # `..` leaves the root
        ("escape", False),  # a symlink in the root that points outside it
        ("escape/x", False),
        ("into-repo", False),  # a symlink in the root that points into the repo
        ("../alias/contract_real", True),  # a symlink to the root resolves into it
    ],
)
def test_under_real_root(real_root: Path, relative: str, inside: bool) -> None:
    assert under_real_root(real_root / relative, real_root, REPO) is inside


def test_inside_the_repo_is_refused_even_under_the_root() -> None:
    assert REPO is not None
    assert not under_real_root(REPO / "system" / "agent" / "var", REPO, REPO)
    assert not under_real_root(REPO, REPO.parent, REPO)
    assert under_real_root(REPO.parent / "not-the-repo", REPO.parent, REPO)


def _local(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setenv("REAL_DATA_ROOT", str(root))
    _machine(monkeypatch, "local")


@pytest.mark.parametrize(
    ("machine", "synthetic", "where", "allowed"),
    [("local", True, "outside", True), ("local", False, "inside", True),
     ("local", None, "inside", True), ("local", False, "outside", False),
     ("local", None, "outside", False), ("local", False, None, False),
     ("laptop", False, "inside", False), ("laptop", None, "inside", False),
     ("laptop", True, "outside", True), ("silver", False, "outside", True)],
)  # fmt: skip
def test_allows_with_a_path(
    real_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: Any,
    synthetic: bool | None,
    where: str | None,
    allowed: bool,
) -> None:
    _local(monkeypatch, real_root)
    paths = {"inside": real_root / "contract_real", "outside": real_root.parent / "elsewhere"}
    assert allows(machine, synthetic, paths[where] if where else None) is allowed


@pytest.fixture(scope="module")
def local_root(real_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """REAL_DATA_ROOT stand-in holding a copy of the package marked real (synthetic rows)."""
    root = tmp_path_factory.mktemp("innova-data") / "InnovaData"
    shutil.copytree(real_dir, root / "contract_real")
    return root


@pytest.mark.parametrize("opener", sorted(OPENERS))
@pytest.mark.parametrize(
    ("data", "opens"), [("under-root", True), ("real", False), ("synthetic", True)]
)
def test_opening_points_on_local(
    request: pytest.FixtureRequest,
    local_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    opener: str,
    data: str,
    opens: bool,
) -> None:
    data_dir: Path = (
        local_root / "contract_real"
        if data == "under-root"
        else request.getfixturevalue(f"{data}_dir")
    )
    _local(monkeypatch, local_root)
    if opens:
        _close(OPENERS[opener](data_dir))
        return
    with pytest.raises(MachineLockError) as caught:
        OPENERS[opener](data_dir)
    assert LOCAL_LOCKED in str(caught.value) and str(data_dir) in str(caught.value)


def test_local_refuses_a_real_package_inside_the_repo(
    real_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even with REAL_DATA_ROOT set to the repo itself, nothing inside the repo opens."""
    assert REPO is not None
    inside = REPO / "system" / "agent" / "var" / "test-local-lock"
    shutil.rmtree(inside, ignore_errors=True)
    shutil.copytree(real_dir / cs.CONTRACT_DIR, inside / cs.CONTRACT_DIR)
    try:
        _local(monkeypatch, REPO)
        with pytest.raises(MachineLockError):
            ensure_package_allowed(inside)
    finally:
        shutil.rmtree(inside, ignore_errors=True)


def test_local_refuses_a_symlink_that_escapes_the_root(
    real_dir: Path, real_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.copytree(real_dir / cs.CONTRACT_DIR, real_root.parent / "elsewhere" / cs.CONTRACT_DIR)
    _local(monkeypatch, real_root)
    with pytest.raises(MachineLockError):
        ensure_package_allowed(real_root / "escape")


@pytest.mark.parametrize(("data", "allowed"), [("under-root", True), ("real", False)])
def test_whereami_on_local(
    request: pytest.FixtureRequest,
    local_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    data: str,
    allowed: bool,
) -> None:
    real_dir: Path = request.getfixturevalue("real_dir")
    data_dir = local_root / "contract_real" if data == "under-root" else real_dir
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    _local(monkeypatch, local_root)
    assert cli.main(["whereami"]) == (0 if allowed else 1)
    out = capsys.readouterr().out
    assert "MACHINE          local" in out and f"REAL_DATA_ROOT   {local_root}" in out
    assert "LLM_PROVIDER     fake" in out
    last = out.rstrip().splitlines()[-1]
    assert last.startswith("✓") if allowed else "only under REAL_DATA_ROOT" in last


@pytest.mark.parametrize("scale", ["small", "real"])
def test_seed_synthetic_never_writes_under_the_real_root(
    real_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    scale: str,
) -> None:
    monkeypatch.setenv("REAL_DATA_ROOT", str(real_root))
    _clear_caches()
    out = real_root / "synthetic"
    assert cli.main(["seed-synthetic", "--scale", scale, "--out", str(out)]) == 2
    assert "under REAL_DATA_ROOT" in capsys.readouterr().err and not out.exists()


def test_local_defaults_to_innova_data_and_the_fake_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REAL_DATA_ROOT", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    _machine(monkeypatch, "local")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.machine == "local" and settings.llm_provider == "fake"
    assert Path(settings.real_data_root).expanduser() == Path.home() / "InnovaData"
