"""The nightly runner: steps in order, JSON-lines log, stop on failure, atomic `current` swap."""

import json
import os
import shutil
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pyarrow.parquet as pq
import pytest
import yaml

from innova_agent.cli import main
from innova_agent.config import get_settings
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.llm.scripted import ScriptedExtractor
from innova_agent.machine import CloudLockError, Machine, MachineLockError, lock_message
from innova_agent.nightly.runner import (
    NightlyError,
    describe_error,
    prune_packages,
    require_machine,
    require_real_provider,
    run_nightly,
    swap_current,
)
from steps.s01_email_in.sqlguard import UnsafeSqlError
from steps.s02_delay_event.llm_v3 import SCHEMA, SYSTEM
from steps.shared.contract import schema as cs
from steps.shared.contract.reader import check_package
from steps.shared.llm import haiku
from steps.shared.llm.haiku import strict_schema
from steps.shared.nightly.config import (
    NightlyConfig,
    NightlyConfigError,
    load_config,
    parse_steps,
)
from steps.shared.stores.current import pointer_file, resolve_data_dir
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    at,
    build_erp_source,
    export_section,
    reading,
    train_card,
    view_name,
    write_mbox,
)

AS_OF = date(2025, 6, 16)
REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def original(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("synthetic")
    write_contract(ChainConfig(), out)
    return out


@pytest.fixture(scope="module")
def source(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_erp_source(original, tmp_path_factory.mktemp("erp") / "erp.duckdb")


@pytest.fixture(scope="module")
def card(original: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return train_card(original, tmp_path_factory.mktemp("model"))


def _config(tmp_path: Path, source: Path, card: Path, **overrides: Any) -> Path:
    mbox = write_mbox(
        tmp_path / "in.mbox",
        [
            FakeMail(
                "<r1@supplier.example.test>",
                "s@supplier.example.test",
                "Ritardo",
                "Nuova data 30/06/2025",
                at(AS_OF),
            )
        ],
    )
    raw: dict[str, Any] = {
        "output_root": "out",  # relative: resolved against the config folder
        "export": export_section(source, skip=("risk_scores",)),
        "extract": {"mailbox": {"kind": "mbox", "path": mbox.name}, "own_domains": [OWN_DOMAIN]},
        "score": {"model_card": str(card)},
        **overrides,
    }
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _log(cfg: NightlyConfig) -> list[dict[str, Any]]:
    return [json.loads(line) for line in cfg.log_path.read_text("utf-8").splitlines()]


def test_full_run_through_the_cli(
    source: Path, card: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _config(tmp_path, source, card)

    code = main(["nightly", "--config", str(path), "--as-of", AS_OF.isoformat()])

    out = capsys.readouterr().out
    assert code == 0, out
    cfg = load_config(path)
    current = cfg.current
    assert current.is_symlink() and not os.path.isabs(os.readlink(current))
    package = check_package(current)
    assert package.row_counts["risk_scores"] > 0
    assert "nightly ok" in out and "score:" in out
    steps = [(r["step"], r["status"]) for r in _log(cfg)]
    assert steps == [
        ("package", "ok"),
        ("extract", "ok"),
        ("score", "ok"),
        ("analytics", "ok"),
        ("swap", "ok"),
        ("run", "ok"),
    ]
    extract = next(r for r in _log(cfg) if r["step"] == "extract")
    assert extract["counts"]["read_ok"] == 1 and isinstance(extract["seconds"], float)
    assert (cfg.output_root / "extraction" / "extract.duckdb").is_file()
    assert "Ritardo" not in cfg.log_path.read_text("utf-8")


def test_a_failed_step_keeps_the_previous_package(source: Path, card: Path, tmp_path: Path) -> None:
    path = _config(tmp_path, source, card)
    cfg = load_config(path)
    assert run_nightly(cfg, ("export",), AS_OF).ok
    before = os.readlink(cfg.current)
    broken = export_section(source, skip=("risk_scores",))
    broken["tables"]["bom_header"] = {"sql": f"SELECT db_coddb FROM {view_name('bom_header')}"}
    bad = cfg.model_copy(
        update={
            "export": NightlyConfig.model_validate({"output_root": "x", "export": broken}).export
        }
    )

    outcome = run_nightly(bad, ("export", "extract", "score"), AS_OF)

    assert not outcome.ok and outcome.failed_step == "package"
    assert outcome.error is not None and "bom_header: the query lacks columns" in outcome.error
    assert os.readlink(cfg.current) == before
    assert sorted(p.name for p in cfg.packages_dir.iterdir()) == [Path(before).name]
    last = _log(cfg)[-2:]
    assert [(r["step"], r["status"]) for r in last] == [("package", "failed"), ("run", "failed")]
    assert "extract" not in outcome.steps  # stopped at the first failure


def test_score_only_builds_a_new_package_from_current(
    source: Path, card: Path, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, card))
    first = run_nightly(cfg, ("export",), AS_OF)
    assert first.ok and first.steps["package"]["risk_carried"] == 0
    old = cfg.current.resolve()

    second = run_nightly(cfg, ("score",), AS_OF)

    assert (
        second.ok
        and second.package is not None
        and cfg.current.resolve() == second.package.resolve()
    )
    assert not (old / "contract" / cs.RISK_SCORES.file).exists()  # yesterday's package untouched
    assert check_package(second.package).row_counts["risk_scores"] > 0
    third = run_nightly(cfg, ("export",), AS_OF)  # the weekly scores survive the next export
    assert third.steps["package"]["risk_carried"] == second.steps["score"]["risk_rows"]


def test_score_without_any_package_fails(card: Path, source: Path, tmp_path: Path) -> None:
    cfg = load_config(_config(tmp_path, source, card))

    outcome = run_nightly(cfg, ("score",), AS_OF)

    assert (
        not outcome.ok
        and outcome.error is not None
        and "run the export step first" in outcome.error
    )
    assert not cfg.current.exists()


def test_extract_only_links_against_current(source: Path, card: Path, tmp_path: Path) -> None:
    cfg = load_config(_config(tmp_path, source, card))
    run_nightly(cfg, ("export",), AS_OF)
    packages = sorted(cfg.packages_dir.iterdir())

    outcome = run_nightly(cfg, ("extract",), AS_OF, extractor=ScriptedExtractor([]))

    assert (
        outcome.ok and outcome.package is None and outcome.steps["extract"]["package_linked"] == 1
    )
    assert sorted(cfg.packages_dir.iterdir()) == packages


def test_a_real_folder_named_current_is_never_replaced(
    source: Path, card: Path, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, card))
    (cfg.current / "contract").mkdir(parents=True)

    with pytest.raises(NightlyError, match="not a symlink"):
        run_nightly(cfg, ("export",), AS_OF)
    with pytest.raises(NightlyError):
        swap_current(cfg, tmp_path)


def test_old_packages_are_pruned_but_never_current(
    source: Path, card: Path, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, card, keep_packages=2))
    for name in ("2025-01-01_a", "2025-01-02_b", "2025-01-03_c"):
        (cfg.packages_dir / name).mkdir(parents=True)
    swap_current(cfg, cfg.packages_dir / "2025-01-01_a")

    assert prune_packages(cfg) == 0  # the oldest is current
    assert run_nightly(cfg, ("export",), AS_OF).ok
    left = sorted(p.name for p in cfg.packages_dir.iterdir())
    assert len(left) == 2 and cfg.current.resolve().name == left[-1]


def test_a_night_on_windows_switches_the_pointer_file(
    source: Path, card: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CURRENT_LINK=file (the Windows default): no symlink; DATA_DIR=<root>/current still opens."""
    monkeypatch.setenv("CURRENT_LINK", "file")
    get_settings.cache_clear()
    cfg = load_config(_config(tmp_path, source, card))
    first = run_nightly(cfg, ("export",), AS_OF)
    second = run_nightly(cfg, ("score",), AS_OF)

    assert first.ok and second.ok and not cfg.current.is_symlink() and not cfg.current.exists()
    assert pointer_file(cfg.current).read_text("utf-8").startswith("packages/")
    assert resolve_data_dir(cfg.current) == second.package.resolve()  # type: ignore[union-attr]
    check_package(resolve_data_dir(cfg.current))


def test_steps_need_their_config_section(tmp_path: Path) -> None:
    cfg = NightlyConfig(output_root=tmp_path)
    with pytest.raises(NightlyConfigError, match="no section"):
        run_nightly(cfg, ("export",), AS_OF)


@pytest.mark.parametrize(
    ("text", "steps"),
    [
        (None, ("export", "extract", "score")),
        ("score,export", ("export", "score")),
        (" extract ", ("extract",)),
    ],
)
def test_parse_steps(text: str | None, steps: tuple[str, ...]) -> None:
    assert parse_steps(text) == steps


@pytest.mark.parametrize("text", ["publish", "export,send", ","])
def test_unknown_steps_are_refused(text: str) -> None:
    with pytest.raises(NightlyConfigError, match="unknown steps"):
        parse_steps(text)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("- a list", "YAML mapping"),
        ("output_root: [unclosed", "cannot read config"),
        ("output_root: /x\nexport_typo: {}", "invalid config: export_typo"),
        (
            "output_root: /x\nextract: {mailbox: {kind: pop3}}",
            "invalid config: extract.mailbox.kind",
        ),
        (
            "output_root: /x\nexport: {source: {url: u}, tables: {po_lines: {}}}",
            "exactly one of view or sql",
        ),
    ],
)
def test_bad_configs_are_refused(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "n.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(NightlyConfigError, match=message):
        load_config(path)


def test_missing_config_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(NightlyConfigError, match="cannot read config"):
        load_config(tmp_path / "missing.yaml")


def test_paths_resolve_against_the_config_folder(tmp_path: Path) -> None:
    path = tmp_path / "n.yaml"
    path.write_text(
        "output_root: data\nlog_file: ~/nightly.jsonl\n"
        "extract: {mailbox: {kind: mbox, path: in.mbox}, store: s.duckdb}\n"
        "score: {model_card: model/card.json}\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.output_root == tmp_path / "data"
    assert cfg.log_path == Path("~/nightly.jsonl").expanduser()
    assert cfg.extract is not None and cfg.extract.mailbox.path == tmp_path / "in.mbox"
    assert cfg.store_path == tmp_path / "s.duckdb"
    assert cfg.score is not None and cfg.score.model_card == tmp_path / "model" / "card.json"


def test_the_example_config_is_valid() -> None:
    cfg = load_config(REPO_ROOT / "system" / "config" / "nightly.example.yaml")
    assert cfg.export is not None and set(cfg.export.tables) >= {
        t.name for t in cs.TABLES if not t.optional
    }
    assert cfg.extract is not None and cfg.extract.provider == "fake"
    assert cfg.score is not None and cfg.score.scored_by == "tuned_train_only"


def test_error_details_are_withheld_unless_safe() -> None:
    assert describe_error(UnsafeSqlError("more than one statement")).endswith(
        "more than one statement"
    )
    assert describe_error(RuntimeError("value C100107A")) == "RuntimeError (details withheld)"


def test_cli_refuses_a_bad_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["nightly", "--config", str(tmp_path / "missing.yaml")]) == 2
    assert "nightly refused" in capsys.readouterr().err


def test_cli_reports_a_failed_run(
    source: Path, card: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _config(tmp_path, source, card)

    code = main(
        ["nightly", "--config", str(path), "--steps", "score", "--as-of", AS_OF.isoformat()]
    )

    assert code == 1 and "previous package kept" in capsys.readouterr().err


def test_cli_extract_only_reports_no_package(
    source: Path, card: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _config(tmp_path, source, card)

    code = main(
        ["nightly", "--config", str(path), "--steps", "extract", "--as-of", AS_OF.isoformat()]
    )

    assert code == 0 and "no package" in capsys.readouterr().out


def test_risk_table_is_carried_as_is(
    source: Path, card: Path, original: Path, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, card))
    assert run_nightly(cfg, ("export", "score"), AS_OF).ok
    scored = pq.read_table(cfg.current / "contract" / cs.RISK_SCORES.file)

    assert run_nightly(cfg, ("export",), date(2025, 6, 17)).ok

    assert pq.read_table(cfg.current / "contract" / cs.RISK_SCORES.file).equals(scored)


def _night(
    tmp_path: Path,
    source: Path,
    *,
    provider: str,
    synthetic: bool | None,
    mailbox: Path | None = None,
) -> NightlyConfig:
    """A config whose data is marked synthetic or real by the export (None: no export section)."""
    raw: dict[str, Any] = {
        "output_root": str(tmp_path / "out"),
        "extract": {
            "mailbox": {"kind": "mbox", "path": str(mailbox or tmp_path / "in.mbox")},
            "provider": provider,
        },
    }
    if synthetic is not None:
        raw["export"] = export_section(source) | {"synthetic": synthetic}
    return NightlyConfig.model_validate(raw)


def _current(tmp_path: Path, original: Path, synthetic: bool) -> Path:
    """A `current` package (a copy of the synthetic one, its flag set as asked)."""
    package = tmp_path / "pkg"
    shutil.copytree(original / cs.CONTRACT_DIR, package / cs.CONTRACT_DIR)
    manifest = package / cs.CONTRACT_DIR / cs.MANIFEST
    data = json.loads(manifest.read_text("utf-8"))
    manifest.write_text(json.dumps(data | {"synthetic": synthetic}), "utf-8")
    return package


@pytest.mark.parametrize(
    ("machine", "provider", "synthetic", "injected", "steps", "refused"),
    [
        ("silver", "fake", False, False, ("export", "extract"), True),
        ("silver", "fake", False, False, ("extract",), True),  # the export flag still says real
        ("local", "fake", False, False, ("extract",), True),
        ("silver", "fake", True, False, ("export", "extract"), False),
        ("silver", "ollama", False, False, ("export", "extract"), False),
        ("silver", "fake", False, True, ("export", "extract"), False),  # tests, evals
        ("silver", "fake", False, False, ("export", "score"), False),  # no extract tonight
        ("laptop", "fake", False, False, ("export", "extract"), True),  # no machine exemption
        ("laptop", "fake", None, False, ("extract",), True),  # no export section, no current
        ("laptop", "fake", True, False, ("extract",), False),
    ],
)
def test_the_fake_provider_is_refused_on_real_data(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: str,
    provider: str,
    synthetic: bool | None,
    injected: bool,
    steps: tuple[str, ...],
    refused: bool,
) -> None:
    monkeypatch.setenv("MACHINE", machine)
    get_settings.cache_clear()
    cfg = _night(tmp_path, source, provider=provider, synthetic=synthetic)
    extractor = ScriptedExtractor([]) if injected else None
    if refused:
        with pytest.raises(NightlyConfigError, match="extract.provider is fake"):
            require_real_provider(cfg, steps, None, extractor)
    else:
        require_real_provider(cfg, steps, None, extractor)


@pytest.mark.parametrize(("flag", "refused"), [(True, False), (False, True), (None, True)])
def test_without_an_export_the_current_package_decides(
    silver: None, original: Path, source: Path, tmp_path: Path, flag: bool | None, refused: bool
) -> None:
    cfg = _night(tmp_path, source, provider="fake", synthetic=None)
    previous = _current(tmp_path, original, flag) if flag is not None else None
    if refused:
        with pytest.raises(NightlyConfigError):
            require_real_provider(cfg, ("extract",), previous, None)
    else:
        require_real_provider(cfg, ("extract",), previous, None)


@pytest.mark.parametrize(
    ("machine", "synthetic", "current", "mailbox", "refused"),
    [
        ("laptop", None, None, "elsewhere", True),  # no export section, no current
        ("laptop", False, None, "elsewhere", True),  # an export section that says real
        ("laptop", True, None, "elsewhere", False),
        ("silver", None, None, "elsewhere", False),
        ("local", None, None, "root", False),
        ("local", None, None, "elsewhere", True),
        # an `elif` would stop at the allowed `current` and never ask about the mailbox
        ("local", None, "root", "elsewhere", True),
        ("local", None, "root", "root", False),
    ],
)
def test_extract_only_night_asks_the_machine_lock(
    original: Path,
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    machine: Machine,
    synthetic: bool | None,
    current: str | None,
    mailbox: str,
    refused: bool,
) -> None:
    """The mailbox is an opening point of its own: checked with or without a `current`."""
    places = {"root": tmp_path / "real", "elsewhere": tmp_path / "elsewhere"}
    for place in places.values():
        place.mkdir()
    monkeypatch.setenv("REAL_DATA_ROOT", str(places["root"]))
    monkeypatch.setenv("MACHINE", machine)
    get_settings.cache_clear()
    mbox = places[mailbox] / "in.mbox"
    cfg = _night(tmp_path, source, provider="ollama", synthetic=synthetic, mailbox=mbox)
    previous = _current(places[current], original, False) if current else None

    if refused:
        with pytest.raises(MachineLockError) as caught:
            require_machine(cfg, ("extract",), previous)
        # the lock's own text and the mailbox path, nothing else
        assert str(caught.value) == lock_message(mbox, "mailbox", machine)
    else:
        require_machine(cfg, ("extract",), previous)


def test_a_mailbox_without_a_path_is_checked_by_the_output_root(
    source: Path, tmp_path: Path
) -> None:
    raw = {"output_root": str(tmp_path / "out"), "extract": {"mailbox": {"kind": "imap"}}}
    cfg = NightlyConfig.model_validate(raw)

    with pytest.raises(MachineLockError) as caught:
        require_machine(cfg, ("extract",), None)

    assert str(caught.value) == lock_message(tmp_path / "out", "mailbox", "laptop")


def test_an_extract_only_night_on_an_unset_machine_writes_nothing(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("MACHINE", raising=False)
    get_settings.cache_clear()
    cfg = _night(tmp_path, source, provider="fake", synthetic=None)
    assert cfg.extract is not None and cfg.extract.mailbox.path is not None
    write_mbox(
        cfg.extract.mailbox.path,
        [
            FakeMail(
                "<r1@supplier.example.test>", "s@supplier.example.test", "Ritardo", "x", at(AS_OF)
            )
        ],
    )
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(cfg.model_dump(mode="json")), encoding="utf-8")

    code = main(
        ["nightly", "--config", str(path), "--steps", "extract", "--as-of", AS_OF.isoformat()]
    )

    err = capsys.readouterr().err
    assert code == 2 and "MACHINE=laptop" in err and "mailbox" in err
    assert "Ritardo" not in err
    out = tmp_path / "out"
    assert not (out / "extraction").exists() and not (out / "packages").exists()
    assert not (out / "current").exists()


def test_a_refused_night_writes_nothing(
    silver: None, source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = _night(tmp_path, source, provider="fake", synthetic=False).model_dump(mode="json")
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")

    code = main(
        [
            "nightly",
            "--config",
            str(path),
            "--steps",
            "export,extract",
            "--as-of",
            AS_OF.isoformat(),
        ]
    )

    assert code == 2 and "extract.provider is fake" in capsys.readouterr().err
    out = tmp_path / "out"
    assert not (out / "packages").exists() and not (out / "extraction").exists()
    assert not (out / "current").exists()


def test_a_provider_down_fails_the_night_and_keeps_current(
    source: Path, card: Path, tmp_path: Path
) -> None:
    cfg = load_config(_config(tmp_path, source, card))
    assert run_nightly(cfg, ("export",), AS_OF).ok
    before = cfg.current.resolve()

    down = ScriptedExtractor([ConnectionError("refused")] * 3)
    outcome = run_nightly(cfg, ("export", "extract"), AS_OF, extractor=down)

    assert not outcome.ok and outcome.failed_step == "extract"
    assert outcome.error is not None and outcome.error.startswith("ExtractError:")
    assert cfg.current.resolve() == before and len(list(cfg.packages_dir.iterdir())) == 1
    failed = [r for r in _log(cfg) if r["status"] == "failed"]
    assert [r["step"] for r in failed] == ["extract", "run"]
    # the email was not stored: the next night reads it again
    assert (
        run_nightly(cfg, ("extract",), AS_OF, extractor=ScriptedExtractor([])).steps["extract"][
            "read_ok"
        ]
        == 1
    )


# ---- extract.provider haiku: the cloud guard before any step, the cloud use in the record -----
CLOUD_KEY = "sk-test-not-a-real-key-321"
CONSENT = "NDA-test"
CLOUD_MODEL = "claude-test-1"
CLEARED = {
    "CLOUD_LLM_CONSENT": CONSENT,
    "CLOUD_LLM_AGENTS": "intake",
    "ANTHROPIC_API_KEY": CLOUD_KEY,
}
BOUNDED = {"model": CLOUD_MODEL, "readings": "v2", "limit": 10}


@pytest.mark.parametrize(
    ("extract", "error"),
    [
        (BOUNDED, None),
        ({"model": CLOUD_MODEL, "readings": "v2", "since": "2025-06-01"}, None),
        ({"readings": "v2", "limit": 10}, "extract.provider haiku needs extract.model"),
        ({"model": CLOUD_MODEL, "limit": 10}, "haiku readings need extract.readings v2"),
        (
            {"model": CLOUD_MODEL, "readings": "v2"},
            "a cloud night must be bounded: set extract.limit or extract.since",
        ),
        ({**BOUNDED, "provider": "claude"}, "Input should be 'fake', 'ollama' or 'haiku'"),
    ],
)
def test_extract_provider(tmp_path: Path, extract: dict[str, Any], error: str | None) -> None:
    """`haiku` needs its own model, the v2 stores and a bound. The refusals hold setting names
    only (the whole message is checked: no value of the file is in it)."""
    raw = {
        "output_root": "out",
        "extract": {"mailbox": {"kind": "mbox", "path": "in.mbox"}, "provider": "haiku", **extract},
        "stores": {"root": "stores"},
    }
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    if error is None:
        cfg = load_config(path)
        assert cfg.extract is not None and cfg.extract.provider == "haiku"
        return
    with pytest.raises(NightlyConfigError) as caught:
        load_config(path)
    where = "extract.provider" if error.startswith("Input") else "extract"
    prefix = "" if error.startswith("Input") else "Value error, "
    assert str(caught.value) == f"invalid config: {where}: {prefix}{error}"


class _ApiError(Exception):
    """Shaped as the SDK's status errors."""

    status_code = 500


class _StubMessages:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = steps
        self.calls: list[dict[str, Any]] = []

    def create(self, **params: Any) -> Any:
        self.calls.append(params)
        step = self.steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


class _StubClient:
    def __init__(self, steps: list[Any]) -> None:
        self.messages = _StubMessages(steps)


def _answer() -> SimpleNamespace:
    text = {"type": "text", "text": json.dumps(reading("acknowledgement"))}
    usage = SimpleNamespace(input_tokens=120, output_tokens=30)
    return SimpleNamespace(content=[text], stop_reason="end_turn", usage=usage)


def _cloud_night(tmp_path: Path, source: Path, n_mails: int = 1) -> Path:
    """The YAML of a bounded Haiku night on the synthetic export, with `n_mails` supplier mails."""
    mails = [
        FakeMail(
            f"<c{i}@supplier.example.test>",
            "s@supplier.example.test",
            "Ritardo",
            "Nuova data 30/06/2025",
            at(AS_OF, 9 + i),
        )
        for i in range(n_mails)
    ]
    raw = {
        "output_root": str(tmp_path / "out"),
        "export": export_section(source, skip=("risk_scores",)),
        "extract": {
            "mailbox": {"kind": "mbox", "path": str(write_mbox(tmp_path / "in.mbox", mails))},
            "provider": "haiku",
            "own_domains": [OWN_DOMAIN],
            **BOUNDED,
        },
        "stores": {"root": str(tmp_path / "stores")},
    }
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _cloud_env(monkeypatch: pytest.MonkeyPatch, **changed: str) -> None:
    for name, value in {**CLEARED, **changed}.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()


def _sql(path: Path, sql: str) -> list[tuple[Any, ...]]:
    with duckdb.connect(str(path), read_only=True) as con:
        return con.execute(sql).fetchall()


def _sdk_missing(_key: object, _retries: int) -> Any:
    try:
        raise ImportError("No module named 'anthropic'")
    except ImportError as exc:
        raise RuntimeError("the cloud provider needs the optional 'cloud' extra") from exc


@pytest.mark.parametrize(
    ("env", "sdk", "error", "message"),
    [
        ({"CLOUD_LLM_CONSENT": ""}, True, CloudLockError, "CLOUD_LLM_CONSENT is empty"),
        ({"CLOUD_LLM_CONSENT": "false"}, True, CloudLockError, "not a switch"),
        ({"CLOUD_LLM_AGENTS": "analysis,email"}, True, CloudLockError, "not in CLOUD_LLM_AGENTS"),
        ({"ANTHROPIC_API_KEY": ""}, True, CloudLockError, "ANTHROPIC_API_KEY is empty"),
        (
            {},
            False,
            NightlyConfigError,
            "extract.provider haiku needs the optional 'cloud' extra: uv sync --extra cloud",
        ),
    ],
)
def test_cloud_night_guard(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    sdk: bool,
    error: type[Exception],
    message: str,
) -> None:
    """A Haiku night the guard refuses, or without the SDK, stops before the export: no
    package, no store, no client built; the catalog records the night as failed."""
    built: list[int] = []
    monkeypatch.setattr(
        haiku, "_sdk_client", (lambda _key, _retries: built.append(1)) if sdk else _sdk_missing
    )
    _cloud_env(monkeypatch, **env)
    cfg = load_config(_cloud_night(tmp_path, source))

    with pytest.raises(error) as caught:
        run_nightly(cfg, ("export", "extract"), AS_OF)

    text = str(caught.value)
    assert message in text and CLOUD_KEY not in text and CONSENT not in text
    assert built == []
    stores = tmp_path / "stores"
    assert not cfg.packages_dir.exists() and not cfg.current.exists()
    assert not cfg.store_path.exists()
    assert sorted(p.name for p in stores.glob("*.duckdb")) == ["catalog.duckdb"]
    assert _sql(stores / "catalog.duckdb", "SELECT status FROM runs") == [("failed",)]
    assert _sql(stores / "catalog.duckdb", "SELECT count(*) FROM run_steps") == [(0,)]


def test_cli_refuses_a_cloud_night_without_consent(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _cloud_env(monkeypatch, CLOUD_LLM_CONSENT="")
    path = _cloud_night(tmp_path, source)

    code = main(
        [
            "nightly",
            "--config",
            str(path),
            "--steps",
            "export,extract",
            "--as-of",
            AS_OF.isoformat(),
        ]
    )

    err = capsys.readouterr().err
    assert code == 2 and err.startswith("nightly refused: cloud LLM refused for agent intake")
    assert "Traceback" not in err and CLOUD_KEY not in err
    assert not (tmp_path / "out" / "packages").exists()


@pytest.mark.parametrize(
    ("script", "ok", "read_ok", "tokens"),
    [
        # a failed call, then an answer: the failed call is counted too
        (["error", "answer"], True, 1, (120, 30)),
        # the API rejects every call: the step fails, and the record still shows the calls
        (["error", "error", "error"], False, 0, (0, 0)),
    ],
)
def test_a_cleared_cloud_night_records_its_cloud_use(
    source: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: list[str],
    ok: bool,
    read_ok: int,
    tokens: tuple[int, int],
) -> None:
    """The night reads through the guard's provider (a stub client here, no network): the v3
    prompt and schema unchanged, the cloud use in the step's counts, journal and readings."""
    client = _StubClient([_answer() if s == "answer" else _ApiError("x") for s in script])
    monkeypatch.setattr(haiku, "_sdk_client", lambda _key, _retries: client)
    _cloud_env(monkeypatch)
    cfg = load_config(_cloud_night(tmp_path, source, n_mails=len(script)))

    outcome = run_nightly(cfg, ("export", "extract"), AS_OF)

    assert outcome.ok is ok and outcome.failed_step == (None if ok else "extract")
    calls = client.messages.calls
    assert len(calls) == len(script) and {c["model"] for c in calls} == {CLOUD_MODEL}
    assert all(c["system"] == SYSTEM for c in calls)
    assert calls[0]["output_config"]["format"]["schema"] == strict_schema(SCHEMA)
    use = {"calls": len(script), "input_tokens": tokens[0], "output_tokens": tokens[1]}
    line = next(r for r in _log(cfg) if r["step"] == "extract")
    assert line["status"] == ("ok" if ok else "failed")
    assert line["cloud"] == {"agent": "intake", "model": CLOUD_MODEL, "consent": CONSENT, **use}
    assert CLOUD_KEY not in cfg.log_path.read_text("utf-8")
    readings = tmp_path / "stores" / "readings.duckdb"
    stored = _sql(
        readings,
        "SELECT provider, model, status, error, tokens_in, tokens_out, ctx_full "
        "FROM reading_runs ORDER BY status",
    )
    if not ok:
        assert stored == []
        return
    counts = outcome.steps["extract"]
    assert (counts["read_ok"], counts["failed_provider_error"]) == (read_ok, 1)
    assert {k: counts[f"cloud_{k}"] for k in use} == use
    assert stored == [
        ("haiku", CLOUD_MODEL, "failed", "provider_error:HaikuError", None, None, None),
        ("haiku", CLOUD_MODEL, "ok", None, 120, 30, None),
    ]
