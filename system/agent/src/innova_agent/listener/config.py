"""`ListenerConfig`: what `innova-agent listen` needs besides the app settings (DATA_DIR, the
providers and the cloud guard come from `.env` as for the API). A YAML file (`--config`) or the
defaults; relative paths resolve against the file. Unknown keys are refused."""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from steps.shared.nightly.config import LinkingConfig, SenderConfig


class ListenerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root: Path = Field(
        description="the listener's stores and read model (mail, readings, listener, "
        "confirmations, published/); never DATA_DIR, never inside the repo for real mail"
    )
    own_domains: tuple[str, ...] = Field(
        default=(), description="Innova's mail domains: stored, never highlighted or read"
    )
    supplier_domains: tuple[str, ...] = Field(
        default=(), description="sender domains known as suppliers from day one (triage rule 7)"
    )
    sender: SenderConfig = Field(default_factory=SenderConfig)
    linking: LinkingConfig = Field(default_factory=LinkingConfig)
    system_prompt_file: Path | None = Field(
        default=None, description="silver's exact v3 system prompt (as the nightly's)"
    )
    max_attempts: int = Field(default=3, ge=1, description="tries per message, then dead letter")
    backoff_s: float = Field(default=5.0, ge=0, description="first retry wait; doubles each try")
    poll_s: float = Field(default=10.0, gt=0, description="seconds between polls of the source")
    settle_s: float = Field(default=2.0, ge=0, description="a file younger than this waits")
    timeout_s: float = Field(default=600.0, gt=0, description="LLM call timeout")
    pdf_max_pages: int = Field(default=60, ge=1)


def load_listener_config(path: Path | None, root: Path | None) -> ListenerConfig:
    """The file's config (with `root` overriding its root), else the defaults under `root`."""
    raw: dict[str, Any] = {}
    base = Path.cwd()
    if path is not None:
        raw = yaml.safe_load(path.read_text("utf-8")) or {}
        base = path.resolve().parent
    if root is not None:
        raw["root"] = str(root)
    if "root" not in raw:
        raise ValueError("the listener needs a root folder (--root or root: in the config)")
    for key in ("root", "system_prompt_file"):
        if raw.get(key):
            value = Path(str(raw[key])).expanduser()
            raw[key] = value if value.is_absolute() else base / value
    return ListenerConfig.model_validate(raw)
