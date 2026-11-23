"""scripts/try_confirmation_reader.py --repeat with a fake extractor that changes its answer.

No network and no key: the fake is passed in. All values are invented; the stability report
must name fields and line numbers only, never a value.
"""

import importlib.util
import json
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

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
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    module = _script()
    pdf = tmp_path / "conf.pdf"
    pdf.write_bytes(b"%PDF-1.4 synthetic")
    monkeypatch.setattr(module, "select_pdfs", lambda texts, data, n: list(data.items()))

    def _run(extractor: _Changing, *flags: str) -> int:
        code: int = module.main(["--email-date", "2025-11-20", *flags, str(pdf)], extractor)
        return code

    return _run


def test_repeat_reports_which_fields_change(run: Any, capsys: pytest.CaptureFixture[str]) -> None:
    extractor = _Changing(
        [_answer("7342", "12"), _answer("7342", "120"), _answer("6015", "12", second_line=False)]
    )
    assert run(extractor, "--repeat", "3") == 0
    assert extractor.calls == 3
    out, err = capsys.readouterr()
    first = json.loads(out)  # stdout: the first reading only
    assert first["documents"][0]["order_ref"]["number"] == "7342"
    assert first["documents"][0]["lines"][0]["quantity"]["value"] == "12"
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
        "tokens (reading 3): input=100 output=20",
    ):
        assert row in rows
    for value in ("7342", "6015", "ZT-44", "CF-6620", "120", "2025-12-09"):
        assert value not in err  # never a value on stderr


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


def test_without_a_key_nothing_is_called(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert _script().main(["x.pdf"]) == 2
    assert "not set" in capsys.readouterr().err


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
    assert "usable=False reason=values_not_in_pdf" in err and "not_in_pdf=2" in err
    assert "7777" not in err and "26/11/2025" not in err  # counts only


def test_summary_shows_the_error_reason_and_tokens(
    run: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from steps.shared.llm.anthropic import PdfExtractionError  # noqa: PLC0415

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
    err = capsys.readouterr().err
    assert "error=PdfExtractionError:max_tokens lines_check=not_checked" in err
    assert "retried_too_long=True" in err
    assert "tokens (reading 1): input=10000 output=32000" in err
    assert "secret" not in err
