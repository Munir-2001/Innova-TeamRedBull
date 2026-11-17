"""The nightly wired to our own stores (docs/reference/nightly.md, "Stores"): the settings, the
originals check, the run catalog, extract with `readings: v2` and a `source: store` night.
Everything is off by default. Temp folders, the synthetic package and `example.test` senders
only."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from steps.shared.nightly.config import NightlyConfigError, load_config
from tests.nightly_helpers import OWN_DOMAIN, write_mbox

KEY = {"provider": "fake", "model": "fake-model", "prompt_version": "v3"}


def _write(tmp_path: Path, raw: dict[str, Any]) -> Path:
    path = tmp_path / "nightly.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def _raw(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "output_root": "out",
        "extract": {
            "mailbox": {"kind": "mbox", "path": write_mbox(tmp_path / "in.mbox", []).name},
            "own_domains": [OWN_DOMAIN],
        },
    }
    for name, value in extra.items():
        if name == "readings":
            raw["extract"]["readings"] = value
        else:
            raw[name] = value
    return raw


# ---- W1 settings ---------------------------------------------------------------------------------
STORE = {"source": "store", "reading_key": KEY}
CASES: list[tuple[str, dict[str, Any], str | None]] = [
    ("default: all off", {}, None),
    ("v2 with a root", {"readings": "v2", "stores": {"root": "s"}}, None),
    ("a root alone (catalog only)", {"stores": {"root": "s"}}, None),
    ("v2 without a root", {"readings": "v2"}, "extract.readings v2 needs stores.root"),
    ("store with legacy readings", {"stores": {"root": "s"}, "delay_events": STORE}, "readings v2"),
    (
        "store without a key",
        {"readings": "v2", "stores": {"root": "s"}, "delay_events": {"source": "store"}},
        "reading_key",
    ),
    ("store complete", {"readings": "v2", "stores": {"root": "s"}, "delay_events": STORE}, None),
    (
        "an empty key part",
        {
            "readings": "v2",
            "stores": {"root": "s"},
            "delay_events": {"source": "store", "reading_key": {**KEY, "model": ""}},
        },
        "model",
    ),
    ("unknown readings value", {"readings": "v3"}, "readings"),
    ("unknown stores key", {"stores": {"root": "s", "mail": "m.duckdb"}}, "stores.mail"),
]


@pytest.mark.parametrize(("extra", "error"), [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_store_settings_are_validated(
    tmp_path: Path, extra: dict[str, Any], error: str | None
) -> None:
    path = _write(tmp_path, _raw(tmp_path, **extra))
    if error is None:
        load_config(path)
        return
    with pytest.raises(NightlyConfigError, match=error):
        load_config(path)


def test_defaults_leave_every_store_off(tmp_path: Path) -> None:
    cfg = load_config(_write(tmp_path, _raw(tmp_path)))
    assert cfg.extract is not None and cfg.extract.readings == "legacy"
    assert cfg.stores.root is None and cfg.stores.catalog is None and cfg.stores.mail is None
    assert cfg.originals_registry is None and cfg.delay_events.reading_key is None


def test_store_paths_resolve_against_the_config_folder(tmp_path: Path) -> None:
    raw = _raw(tmp_path, stores={"root": "stores"}, originals_registry="orig/REGISTRY.json")
    cfg = load_config(_write(tmp_path, raw))
    root = tmp_path.resolve() / "stores"
    assert (cfg.stores.mail, cfg.stores.readings, cfg.stores.catalog) == (
        root / "mail.duckdb",
        root / "readings.duckdb",
        root / "catalog.duckdb",
    )
    assert cfg.originals_registry == tmp_path.resolve() / "orig" / "REGISTRY.json"
