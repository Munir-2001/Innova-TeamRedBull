"""scripts/try_confirmation_reader.py: --repeat with a fake extractor that changes its answer,
and the lock, the audit database and the cloud guard when no extractor is passed in.

No network and no real key: a fake extractor or a stub Messages client. All values are invented;
stdout and the stability report must hold counts, field names and line numbers only, never a
value, and the reading goes only to --out.
"""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import make_url

from innova_agent import db
from innova_agent.agents.base import MemoryAgentAudit
from innova_agent.config import get_settings
from innova_agent.models import AuditLog
from steps.shared.llm import haiku
from steps.shared.llm.haiku import TOOL_NAME

FAKE_KEY = "sk-test-not-a-real-key-654"
CONSENT = "NDA-test"
# every value of the invented readings: none may appear on stdout or stderr
VALUES = ("7342", "6015", "ZT-44", "CF-6620", "120", "2025-12-09", "09/12", "Vs. ordine")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "try_confirmation_reader.py"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("try_confirmation_reader", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _answer(ref: str, qty: str, second_line: bool = True) -> str:
    line = {"supplier_item": "ZT-4410", "quantity_text": qty, "date_text": "09/12/2025"}
    lines = [line, {"supplier_item": "ZT-4411", "quantity_text": "5"}] if second_line else [line]
    doc = {
        "doc_type": "order_confirmation",
        "supplier_doc_number": "CF-6620",
        "innova_order_refs": [{"text": ref, "label": "Vs. ordine"}],
        "lines": lines,
    }
    return json.dumps({"documents": [doc]})


class _Changing:
    """A different answer at each call (cycling)."""

    model = "changing"

    def __init__(self, answers: Sequence[str]) -> None:
        self.answers, self.calls = list(answers), 0
        self.last_tokens = (100, 20)

    def extract_json_pdfs(self, *args: Any) -> str:
        answer = self.answers[self.calls % len(self.answers)]
        self.calls += 1
        return answer


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    path = tmp_path / "conf.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic")
    return path


@pytest.fixture
def module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = _script()
    monkeypatch.setattr(module, "select_pdfs", lambda texts, data, n: list(data.items()))
    return module


@pytest.fixture
def run(module: ModuleType, pdf: Path) -> Any:
    def _run(extractor: _Changing, *flags: str) -> int:
        code: int = module.main(["--email-date", "2025-11-20", *flags, str(pdf)], extractor)
        return code

    return _run


def test_repeat_reports_which_fields_change(
    run: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extractor = _Changing(
        [_answer("7342", "12"), _answer("7342", "120"), _answer("6015", "12", second_line=False)]
    )
    out_file = tmp_path / "reading.json"
    assert run(extractor, "--repeat", "3", "--out", str(out_file)) == 0
    assert extractor.calls == 3
    out, err = capsys.readouterr()
    first = json.loads(out_file.read_text("utf-8"))  # --out: the first reading only
    assert first["documents"][0]["order_ref"]["number"] == "7342"
    assert first["documents"][0]["lines"][0]["quantity"]["value"] == "12"
    for row in (
        "status: ok",
        "documents: 1",
        "lines: 2",
        "doc order_ref: present=1 missing=0",
        "doc doc_date: present=0 missing=1",
        "line supplier_item: present=2 missing=0",
        "line innova_item: present=0 missing=2",
        "line date: present=1 missing=1",
        "tokens (reading 3): input=100 output=20",
    ):
        assert row in out.splitlines()
    rows = err.splitlines()
    for row in (
        "stability over 3 readings:",
        "status: same",
        "documents count: same",
        "doc 1 order_ref: DIFFERENT",
        "doc 1 order_ref_source: same",
        "doc 1 supplier_doc_number: same",
        "doc 1 lines count: DIFFERENT",
        "doc 1 line 1 quantity: DIFFERENT",
        "doc 1 line 1 supplier_item: same",
        "doc 1 line 1 date: same",
        "doc 1 line 2: not in every reading",
    ):
        assert row in rows
    for value in VALUES:
        assert value not in err and value not in out  # never a value on stdout or stderr


def test_without_out_no_reading_is_written(
    run: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(_Changing([_answer("7342", "12")])) == 0
    out, err = capsys.readouterr()
    assert "status: ok" in out.splitlines() and "{" not in out
    assert [p.name for p in tmp_path.iterdir()] == ["conf.pdf"]
    for value in VALUES:
        assert value not in out + err


def test_out_inside_the_repo_is_refused(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    extractor = _Changing([_answer("7342", "12")])
    inside = SCRIPT.parent / "reading-never-written.json"
    assert run(extractor, "--out", str(inside)) == 2
    assert extractor.calls == 0 and not inside.exists()
    out, err = capsys.readouterr()
    assert out == "" and "--out" in err and str(inside) not in err


def test_the_injected_extractor_is_audited_in_memory(module: ModuleType, pdf: Path) -> None:
    audit = MemoryAgentAudit()
    extractor = _Changing([_answer("7342", "12")])
    assert module.main(["--repeat", "2", str(pdf)], extractor, audit) == 0
    assert [details["mode"] for _, details in audit.rows] == ["confirmation"] * 2
    assert audit.rows[0][1]["source"] == "fake"


def test_same_answers_are_all_same(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(_Changing([_answer("7342", "12")]), "--repeat", "2") == 0
    err = capsys.readouterr().err
    assert "DIFFERENT" not in err and "not in every reading" not in err
    assert "doc 1 line 2 date_kind: same" in err


def test_default_reads_once_without_report(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    extractor = _Changing([_answer("7342", "12")])
    assert run(extractor) == 0
    assert extractor.calls == 1 and "stability" not in capsys.readouterr().err


def test_a_failed_reading_fails_the_run(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(_Changing([_answer("7342", "12"), "not json"]), "--repeat", "2") == 1
    assert "status: DIFFERENT" in capsys.readouterr().err


def test_documents_missing_in_a_reading(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    empty = json.dumps({"documents": []})
    assert run(_Changing([_answer("7342", "12"), empty]), "--repeat", "2") == 0
    err = capsys.readouterr().err
    assert "documents count: DIFFERENT" in err and "doc 1: not in every reading" in err


@pytest.mark.parametrize("value", ["0", "6", "-1"])
def test_repeat_is_bounded(value: str) -> None:
    with pytest.raises(SystemExit):
        _script().parse_args(["--repeat", value, "x.pdf"])


class _StubSdk:
    """Stands in for the SDK client the provider would build; counts what reaches it."""

    def __init__(self) -> None:
        self.built = 0
        self.calls: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **params: Any) -> Any:
        self.calls.append(params)
        block = {"type": "tool_use", "id": "t1", "name": TOOL_NAME}
        return SimpleNamespace(
            content=[block | {"input": json.loads(_answer("7342", "12"))}],
            stop_reason="tool_use",
            usage=SimpleNamespace(input_tokens=800, output_tokens=60),
        )


@pytest.fixture
def cloud(module: ModuleType, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Sets the machine and the cloud settings, puts a stub where the SDK client would be and
    counts how often the provider is asked for."""
    stub = _StubSdk()
    asked: list[str] = []
    real = module.factory.cloud_provider

    def sdk_client(_key: Any, _retries: int) -> _StubSdk:
        stub.built += 1
        return stub

    def cloud_provider(agent: str, *args: Any, **kwargs: Any) -> Any:
        asked.append(agent)
        return real(agent, *args, **kwargs)

    monkeypatch.setattr(haiku, "_sdk_client", sdk_client)
    monkeypatch.setattr(module.factory, "cloud_provider", cloud_provider)

    def _set(machine: str, consent: str, agents: str, key: str) -> tuple[_StubSdk, list[str]]:
        monkeypatch.setenv("MACHINE", machine)
        monkeypatch.setenv("CLOUD_LLM_CONSENT", consent)
        monkeypatch.setenv("CLOUD_LLM_AGENTS", agents)
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
        get_settings.cache_clear()
        return stub, asked

    return _set


@pytest.mark.parametrize(
    ("machine", "consent", "agents", "key", "asked", "named"),
    [
        ("silver", "", "intake", FAKE_KEY, 1, "CLOUD_LLM_CONSENT"),
        ("silver", "false", "intake", FAKE_KEY, 1, "CLOUD_LLM_CONSENT"),  # a switch, no reference
        ("silver", "yes", "intake", FAKE_KEY, 1, "CLOUD_LLM_CONSENT"),
        ("silver", CONSENT, "analysis,email", FAKE_KEY, 1, "CLOUD_LLM_AGENTS"),
        ("silver", CONSENT, "intake", "", 1, "ANTHROPIC_API_KEY"),
        # the machine lock comes first: the guard is not even asked
        ("laptop", CONSENT, "intake", FAKE_KEY, 0, "machine lock"),
    ],
)
def test_script_guard(
    module: ModuleType,
    pdf: Path,
    cloud: Any,
    migrated_db: str,
    capsys: pytest.CaptureFixture[str],
    machine: str,
    consent: str,
    agents: str,
    key: str,
    asked: int,
    named: str,
) -> None:
    stub, calls = cloud(machine, consent, agents, key)
    assert module.main([str(pdf)]) == 2
    assert (len(calls), stub.built, stub.calls) == (asked, 0, [])
    out, err = capsys.readouterr()
    assert out == "" and named in err
    for value in (FAKE_KEY, CONSENT, str(pdf), pdf.name):  # setting names and counts only
        assert value not in err


def test_database_down_means_no_cloud_call(
    module: ModuleType,
    pdf: Path,
    cloud: Any,
    migrated_db: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub, calls = cloud("silver", CONSENT, "intake", FAKE_KEY)
    down = make_url(migrated_db).set(host="127.0.0.1", port=9)  # nothing listens there
    monkeypatch.setenv("DATABASE_URL", down.render_as_string(hide_password=False))
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    db._session_factory.cache_clear()
    assert module.main([str(pdf)]) == 2
    assert (calls, stub.built, stub.calls) == ([], 0, [])  # no provider was built
    out, err = capsys.readouterr()
    assert out == "" and "DATABASE_URL" in err and "No cloud call" in err
    assert "127.0.0.1" not in err and (down.password or "no-password") not in err


@pytest.mark.parametrize(
    ("flags", "model"), [((), "claude-haiku-5-5"), (("--model", "m-x"), "m-x")]
)
def test_cleared_run_reads_and_writes_one_audit_row_per_reading(
    module: ModuleType,
    pdf: Path,
    cloud: Any,
    migrated_db: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flags: tuple[str, ...],
    model: str,
) -> None:
    stub, calls = cloud("silver", CONSENT, "intake", FAKE_KEY)
    with db.session_scope() as session:
        after = session.scalar(select(func.max(AuditLog.id))) or 0
    out_file = tmp_path / "reading.json"
    assert module.main(["--repeat", "2", "--out", str(out_file), *flags, str(pdf)]) == 0
    assert calls == ["intake"] and stub.built == 1
    assert [call["model"] for call in stub.calls] == [model, model]
    with db.session_scope() as session:
        rows = session.scalars(
            select(AuditLog).where(AuditLog.action == "agent_run", AuditLog.id > after)
        ).all()
    assert [(r.actor, r.entity_type) for r in rows] == [("agent", "confirmation")] * 2
    assert len({r.entity_id for r in rows}) == 1 and len(rows[0].entity_id) == 32
    details = rows[0].details
    assert (details["agent"], details["source"], details["cloud"]) == ("intake", "llm", True)
    assert (details["consent"], details["n_pdfs"], details["n_lines"]) == (CONSENT, 1, 2)
    out, err = capsys.readouterr()
    assert "status: ok" in out.splitlines()
    assert "tokens (reading 2): input=800 output=60" in out.splitlines()
    assert json.loads(out_file.read_text("utf-8"))["documents"][0]["order_ref"]["number"] == "7342"
    for value in (*VALUES, FAKE_KEY, pdf.name):
        assert value not in out + err + json.dumps([r.details for r in rows])


def test_summary_counts_missing_codes_and_never_prints_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.nightly_helpers import make_pdf  # noqa: PLC0415

    module = _script()
    codes = [f"N9001{k:02d}A" for k in range(5)]
    pdf = tmp_path / "conf.pdf"
    pdf.write_bytes(make_pdf(["\n".join(f"{c}  PZ 10  24/11/2025" for c in codes)]))
    monkeypatch.setattr(module, "select_pdfs", lambda texts, data, n: list(data.items()))
    line = {"innova_item": codes[0], "quantity_text": "10", "evidence": f"{codes[0]} PZ 10"}
    doc = {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": [line]}
    extractor = _Changing([json.dumps({"documents": [doc]})])
    assert module.main(["--email-date", "2025-11-20", str(pdf)], extractor) == 0
    assert extractor.calls == 2  # the one retry
    err = capsys.readouterr().err
    assert (
        "reading 1: status=ok error=- lines_check=codes_missing missing_codes=4 "
        "retried_too_long=False retried=True"
    ) in err
    assert (
        "reading 1 doc 1: doc_type=order_confirmation usable=False reason=codes_missing "
        "lines=1 lines_check=codes_missing missing_codes=4 not_in_pdf=0"
    ) in err
    assert not [c for c in codes if c in err]  # counts only, never the codes


def test_summary_counts_values_not_in_the_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.nightly_helpers import make_pdf  # noqa: PLC0415

    module = _script()
    filler = "Conferma d'ordine " + "materiale conforme " * 10
    pdf = tmp_path / "conf.pdf"
    pdf.write_bytes(make_pdf([f"{filler}\nN900100A  ZT-4410  PZ 10  24/11/2025"]))
    monkeypatch.setattr(module, "select_pdfs", lambda texts, data, n: list(data.items()))
    line = {
        "innova_item": "N900100A",
        "supplier_item": "ZT-4410",
        "quantity_text": "7777",  # invented
        "date_text": "26/11/2025",  # invented
    }
    doc = {"doc_type": "order_confirmation", "innova_order_refs": [], "lines": [line]}
    extractor = _Changing([json.dumps({"documents": [doc]})])
    assert module.main(["--email-date", "2025-11-20", str(pdf)], extractor) == 0
    err = capsys.readouterr().err
    # the two invented values are flagged and not used; the document is still compared
    assert "usable=True reason=-" in err and "not_in_pdf=2" in err
    assert "7777" not in err and "26/11/2025" not in err  # counts only


def test_summary_shows_the_error_reason_and_tokens(
    run: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from steps.shared.llm.provider import PdfExtractionError  # noqa: PLC0415

    class _Cut:
        model = "cut"
        last_tokens: tuple[int, int] | None = None
        calls = 0

        def extract_json_pdfs(self, *args: Any) -> str:
            self.calls += 1
            self.last_tokens = (5000, 16000)
            raise PdfExtractionError("secret text", "max_tokens")

    extractor = _Cut()
    assert run(extractor) == 1
    assert extractor.calls == 2  # the one retry for the cut answer
    out, err = capsys.readouterr()
    assert "error=PdfExtractionError:max_tokens lines_check=not_checked" in err
    assert "retried_too_long=True" in err
    assert "tokens (reading 1): input=10000 output=32000" in out  # counts go to stdout
    assert "secret" not in out + err


def test_check_compares_with_the_erp_order_and_prints_no_value(
    module: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.nightly_helpers import make_pdf  # noqa: PLC0415
    from tests.test_confirmation_bridge import ERP_ROWS, _erp  # noqa: PLC0415

    erp = tmp_path / "erp"
    erp.mkdir()
    _erp(erp, ERP_ROWS)  # order 8036/B: N900100A × 100 and N900200B × 5
    filler = "Conferma d'ordine " + "materiale conforme " * 10
    pdf = tmp_path / "conf.pdf"
    pdf.write_bytes(make_pdf([f"{filler}\nVs. ordine 8036/B\nN900100A  PZ 100  10/12/2025"]))
    line = {
        "innova_item": "N900100A",
        "quantity_text": "100",
        "date_text": "10/12/2025",
        "date_kind": "delivery",
        "evidence": "N900100A PZ 100 10/12/2025",
    }
    doc = {
        "doc_type": "order_confirmation",
        "innova_order_refs": [{"text": "8036/B", "label": "Vs. ordine"}],
        "lines": [line],
    }
    out_file = tmp_path / "reading.json"
    argv = ["--email-date", "2025-11-20", "--out", str(out_file), "--check"]
    argv += ["--erp-parquet", str(erp), str(pdf)]
    assert module.main(argv, _Changing([json.dumps({"documents": [doc]})])) == 0
    out, err = capsys.readouterr()
    assert (
        "check doc 1: status=checked reason=- po_found=yes verdict=mismatch severity=high "
        "differences=missing_linex1"
    ) in out
    assert "check: checked=1 to_check=0 not_confirmation=0" in err
    assert "check verdicts: matched=0 mismatch=1 to_check=0 not_checked=0" in err
    assert "erp discount reading: percent=1" in err
    for value in ("8036", "N900100A", "N900200B", "10/12/2025"):
        assert value not in out and value not in err  # values only in the file
    (result,) = json.loads(module.check_path(out_file).read_text("utf-8"))
    assert result["po_found"] == ["2025", "B", "8036"] and result["verdict"] == "mismatch"
    assert [d["kind"] for d in result["differences"]] == ["missing_line"]
    assert result["bridge_notes"] == [] and isinstance(result["notes"], list)


@pytest.mark.parametrize("flags", [["--check"], ["--check", "--erp-parquet", "x"]])
def test_check_needs_out_and_the_erp_folder(
    run: Any, flags: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(_Changing([_answer("7342", "12")]), *flags) == 2
    assert "--check needs --out and --erp-parquet" in capsys.readouterr().err
