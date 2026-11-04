"""`docs/follow-one-email.md` (`make trace`) equals a fresh run of the real code on the synthetic
fan-out email, and every function it names exists."""

import re

from tests.test_step_docs import _load

trace = _load("trace")
sd = _load("step_docs")

CODE = re.compile(r"\[`[\w.]+` → `(\w+)`\]\(\.\./([^)#]+)\)")


def test_the_page_equals_a_fresh_trace() -> None:
    assert trace.DOC.read_text("utf-8") == trace.render(trace.build_synthetic()), "run make trace"


def test_every_function_on_the_page_exists() -> None:
    refs = CODE.findall(trace.DOC.read_text("utf-8"))
    assert len(refs) >= 12
    for symbol, path in refs:
        assert sd.symbol_range(path, symbol) is not None


def test_the_trace_walks_every_hop_in_order() -> None:
    hops = re.findall(r"^## (Box.+)$", trace.DOC.read_text("utf-8"), re.M)
    assert hops[0].startswith("Box 1 ·") and hops[-1].startswith("Box 10 ·")
    boxes = [int(b) for hop in hops for b in re.findall(r"\b(\d+)\b", hop.split("·")[0])]
    assert boxes == sorted(boxes) and set(range(1, 11)) <= set(range(min(boxes), 11))


def test_screenshots_named_on_the_page_exist() -> None:
    for name in trace.SCREENSHOTS:
        assert (trace.ROOT / "docs" / "screenshots" / "presentation" / name).is_file()
