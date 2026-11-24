"""The typed linking config: `extract.linking`, `extract.sender` and `delay_events` (plan S1)."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from steps.s02_delay_event.llm_v3 import EVENTS
from steps.shared.nightly.config import (
    DelayEventsConfig,
    LinkingConfig,
    NightlyConfig,
    NightlyConfigError,
    SenderConfig,
    load_config,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = REPO_ROOT / "system" / "config" / "nightly.example.yaml"


def _nightly(extract: dict[str, Any] | None = None, **top: Any) -> NightlyConfig:
    raw: dict[str, Any] = {"output_root": "/x", **top}
    if extract is not None:
        raw["extract"] = {"mailbox": {"kind": "mbox", "path": "/in.mbox"}, **extract}
    return NightlyConfig.model_validate(raw)


def test_defaults_are_silvers_values() -> None:
    cfg = _nightly(extract={})
    assert cfg.extract is not None
    assert cfg.extract.linking == LinkingConfig(
        candidate_window_days=30,
        rule_window_before_days=7,
        rule_window_after_days=120,
        order_date_tolerance_days=3,
        max_orders_per_email_for_order_event=3,
        max_open_lines_order_event=3,
        already_received_lookback_days=60,
        qty_over_tolerance=0.05,
        exclude_event_types=("solicitation",),
    )
    sender = cfg.extract.sender
    assert (sender.key, sender.pattern, sender.account_suffix_len) == ("domain", None, None)
    assert (sender.min_links, sender.min_share) == (2, 0.6)
    assert (sender.forwarder_min_accounts, sender.forwarder_max_top_share) == (3, 0.5)
    assert sender.forwarder_overrides == () and sender.supplier_overrides == {}
    assert sender.shared_domains == ()  # no list: nothing changes until the owner fills it
    assert cfg.delay_events == DelayEventsConfig(source="export")


def test_a_config_without_the_new_sections_still_loads() -> None:
    assert _nightly().delay_events.source == "export"


@pytest.mark.parametrize(
    "sender",
    [
        {"key": "pattern", "pattern": r"SUPPLIER_(\d{3,5})", "account_suffix_len": 4},
        {"key": "pattern", "pattern": r"(?:TAG|SUP)-([A-Z0-9]+)"},
        {"forwarder_overrides": ["fwd.example"], "supplier_overrides": {"a.example": ["90000001"]}},
        {"shared_domains": ["mail-provider.example", "group.example"]},
    ],
)
def test_valid_sender_sections(sender: dict[str, Any]) -> None:
    cfg = _nightly(extract={"sender": sender})
    assert cfg.extract is not None and cfg.extract.sender == SenderConfig.model_validate(sender)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"extract": {"linking": {"window_days": 30}}}, "extract.linking.window_days"),
        ({"extract": {"sender": {"keys": "domain"}}}, "extract.sender.keys"),
        ({"delay_events": {"sources": "store"}}, "delay_events.sources"),
        ({"extract": {"linking": {"exclude_event_types": ["question"]}}}, "unknown event types"),
        ({"extract": {"linking": {"candidate_window_days": -1}}}, "candidate_window_days"),
        ({"extract": {"linking": {"max_open_lines_order_event": 0}}}, "max_open_lines"),
        ({"extract": {"sender": {"key": "pattern"}}}, "needs a pattern"),
        ({"extract": {"sender": {"key": "pattern", "pattern": r"SUP_\d+"}}}, "one capture group"),
        (
            {"extract": {"sender": {"key": "pattern", "pattern": r"(A)_(\d+)"}}},
            "one capture group",
        ),
        ({"extract": {"sender": {"key": "pattern", "pattern": "(unclosed"}}}, "not a valid"),
        ({"extract": {"sender": {"pattern": r"SUP_(\d+)"}}}, "need sender key pattern"),
        ({"extract": {"sender": {"account_suffix_len": 4}}}, "need sender key pattern"),
        ({"extract": {"sender": {"key": "address"}}}, "extract.sender.key"),
        ({"extract": {"sender": {"min_share": 1.5}}}, "min_share"),
        ({"delay_events": {"source": "llm"}}, "delay_events.source"),
    ],
)
def test_bad_sections_are_refused(tmp_path: Path, raw: dict[str, Any], message: str) -> None:
    lines = ["output_root: /x"]
    extract = raw.pop("extract", None)
    if extract is not None:
        lines.append("extract:")
        lines.append("  mailbox: {kind: mbox, path: /in.mbox}")
        for key, value in extract.items():
            lines.append(f"  {key}: {_flow(value)}")
    for key, value in raw.items():
        lines.append(f"{key}: {_flow(value)}")
    path = tmp_path / "n.yaml"
    path.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(NightlyConfigError, match=message):
        load_config(path)


def _flow(value: dict[str, Any]) -> str:
    """A YAML flow mapping; regexes go in single quotes so backslashes stay literal."""
    items = []
    for key, item in value.items():
        text = f"'{item}'" if isinstance(item, str) else str(item).replace("'", "")
        items.append(f"{key}: {text}")
    return "{" + ", ".join(items) + "}"


def test_every_v3_event_type_can_be_excluded() -> None:
    cfg = _nightly(extract={"linking": {"exclude_event_types": list(EVENTS)}})
    assert cfg.extract is not None and cfg.extract.linking.exclude_event_types == EVENTS


def test_the_example_config_carries_the_new_sections() -> None:
    cfg = load_config(EXAMPLE)
    assert cfg.extract is not None
    assert cfg.extract.linking == LinkingConfig()
    assert cfg.extract.sender == SenderConfig()
    assert cfg.delay_events == DelayEventsConfig()


def test_the_documented_anonymised_pattern_is_valid() -> None:
    # The commented block in the example file must stay loadable when it is switched on.
    commented = [
        line.strip().lstrip("# ").split("   #")[0]
        for line in EXAMPLE.read_text("utf-8").splitlines()
        if line.strip().startswith(("# key: pattern", "# pattern:", "# account_suffix_len:"))
    ]
    assert len(commented) == 3
    sender = SenderConfig.model_validate(
        {k.strip(): v.strip().strip("'") for k, v in (c.split(":", 1) for c in commented)}
    )
    assert sender.key == "pattern" and sender.account_suffix_len == 4


@pytest.mark.parametrize(
    ("shared", "extra", "expected"),
    [
        ([" Mail-Provider.EXAMPLE "], {}, ("mail-provider.example",)),
        ([""], {}, "empty entry"),
        (["  "], {}, "empty entry"),
        (["mail.example"], {"forwarder_overrides": ["Mail.example"]}, "cannot also be"),
        (["mail.example"], {"supplier_overrides": {"mail.example": ["90000001"]}}, "cannot also"),
    ],
    ids=["normalised", "empty", "blank", "also_forwarder", "also_supplier"],
)
def test_shared_domains_validation(
    shared: list[str], extra: dict[str, Any], expected: tuple[str, ...] | str
) -> None:
    if isinstance(expected, tuple):
        assert SenderConfig(shared_domains=tuple(shared), **extra).shared_domains == expected
        return
    with pytest.raises(ValidationError, match=expected):
        SenderConfig.model_validate({"shared_domains": shared, **extra})
