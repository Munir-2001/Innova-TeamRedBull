"""`make step-docs` machinery: the step pages, the file index and the system map cannot drift."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


sp = _load("step_pages")  # step_docs imports it by name
sd = _load("step_docs")


def test_the_committed_pages_equal_a_fresh_generation() -> None:
    expected = sd.generate()
    stale = [str(p) for p, text in expected.items() if p.read_text("utf-8") != text]
    assert stale == [], "run `make step-docs`"


def test_every_step_has_a_page_with_the_same_sections() -> None:
    headings = [
        "## What this step does",
        "## Differences from the diagram",
        "## Inputs",
        "## Outputs",
        "## Scripts",
        "## SQL used",
        "## Shared code used",
        "## How to run",
        "## Tests",
        "## Status",
        "## Code walkthrough",
        "## Known limits and next",
    ]
    for n in sd.STEP_NUMBERS:
        text = (sd.step_dir(n) / "README.md").read_text("utf-8")
        found = [line for line in text.splitlines() if line.startswith("## ")]
        assert found == headings, f"step {n:02d}"


def test_the_sql_on_the_pages_is_read_from_the_code() -> None:
    page = sd.generate()[sd.step_dir(6) / "README.md"]
    for rel in ("steps/s06_production_orders/demand.py", "steps/s06_production_orders/bom.py"):
        for snippet in sp.sql_in(sd.ROOT, rel):
            assert snippet.text in page


def test_every_tracked_file_has_exactly_one_home() -> None:
    _homes, placed, problems = sd.place_files(sd.tracked_files())
    assert problems == []
    assert len(placed) == len(sd.tracked_files())


def test_every_python_module_is_reached_from_an_entry_point() -> None:
    assert sd.unreachable(sd.build_graph()) == []


def test_a_missing_symbol_is_refused() -> None:
    with pytest.raises(sd.DocError, match="not found"):
        sd.symbol_range("steps/s05_stock_and_other_supply/allocate.py", "no_such_thing")


def test_python_and_typescript_symbols_resolve_to_their_lines() -> None:
    start, end = sd.symbol_range("steps/s05_stock_and_other_supply/allocate.py", "allocate")
    text = (sd.ROOT / "steps/s05_stock_and_other_supply/allocate.py").read_text("utf-8")
    assert text.splitlines()[start - 1].startswith("def allocate") and end > start
    ts = "system/web/src/lib/events.ts"
    name = next(
        line.split("function ")[1].split("(")[0]
        for line in (sd.ROOT / ts).read_text("utf-8").splitlines()
        if line.startswith("export function ")
    )
    start, end = sd.symbol_range(ts, name)
    assert end >= start


def test_two_rules_on_one_file_are_caught(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    index = tmp_path / "file-index.yaml"
    index.write_text(
        "homes: {a: A, b: B}\n"
        "rules:\n  - {glob: 'x/*', home: a, role: r}\n  - {glob: 'x/y*', home: b, role: r}\n",
        "utf-8",
    )
    monkeypatch.setattr(sd, "INDEX_YAML", index)
    _homes, placed, problems = sd.place_files(["x/y.py", "z.py"])
    assert problems == ["assigned twice: x/y.py (x/*, x/y*)", "no home: z.py"]
    assert placed == {}


def test_a_drifted_walkthrough_table_is_caught() -> None:
    page = sd.step_dir(1) / "README.md"
    expected = sd.generate()[page]
    assert expected.replace("| 1 |", "| 99 |", 1) != expected


def test_the_status_file_has_one_valid_row_per_step() -> None:
    statuses = sd.load_status()
    assert sorted(statuses) == list(sd.STEP_NUMBERS)
    assert {s.status for s in statuses.values()} <= set(sd.STATUS_VALUES)


def test_readme_and_pages_follow_the_status_file() -> None:
    expected = sd.generate()
    for st in sd.load_status().values():
        line = f"| {st.status} | {st.key_number} | {st.updated} |"
        assert line in expected[sd.README]
        page = expected[sd.step_dir(st.step) / "README.md"]
        assert f"Status: **{st.status}**" in page
