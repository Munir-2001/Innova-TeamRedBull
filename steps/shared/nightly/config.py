# Shared (steps 1, 2, 8): reads and validates the nightly YAML.
# Input -> output: YAML -> NightlyConfig.
# Called by: innova_agent/nightly (runner, cli), s01 export and mailbox, s02 extract, s08 score.
"""The nightly YAML config (`system/config/nightly.example.yaml`), validated with pydantic.

Relative paths are resolved against the config file's folder. Unknown keys are refused so a
typo never silently disables a setting. Secrets never live in the file: the source password is
read from the environment variable named by `password_env`.
"""

from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from steps.shared.contract import schema as cs

STEPS = ("export", "extract", "score")


class NightlyConfigError(ValueError):
    """The config file is missing, unreadable or invalid. Messages name fields, never values."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceConfig(_Strict):
    url: str = Field(description="SQLAlchemy URL of the read-only source (duckdb:///… allowed)")
    password_env: str | None = Field(
        default=None, description="Environment variable holding the password (never in the file)"
    )
    trust_readonly_login: bool = Field(
        default=False,
        description="Dialects without a read-only switch (e.g. mssql) need this: the login "
        "Innova IT gives is SELECT-only.",
    )


class TableQuery(_Strict):
    view: str | None = None
    sql: str | None = None

    @model_validator(mode="after")
    def _one_of(self) -> "TableQuery":
        if (self.view is None) == (self.sql is None):
            raise ValueError("give exactly one of view or sql")
        return self


class ExportConfig(_Strict):
    source: SourceConfig
    tables: dict[str, TableQuery]
    synthetic: bool = Field(default=False, description="manifest flag; false for the real export")

    @field_validator("tables")
    @classmethod
    def _known_tables(cls, tables: dict[str, TableQuery]) -> dict[str, TableQuery]:
        unknown = sorted(set(tables) - set(cs.BY_NAME))
        if unknown:
            raise ValueError(f"unknown contract tables: {unknown}")
        return tables


class MailboxConfig(_Strict):
    kind: Literal["mbox", "maildir", "imap", "graph"]
    path: Path | None = None

    @model_validator(mode="after")
    def _path_for_files(self) -> "MailboxConfig":
        if self.kind in ("mbox", "maildir") and self.path is None:
            raise ValueError(f"mailbox kind {self.kind} needs a path")
        return self


class ExtractConfig(_Strict):
    mailbox: MailboxConfig
    store: Path | None = Field(default=None, description="default: <output_root>/extraction/…")
    provider: Literal["fake", "ollama"] = "fake"
    model: str = "qwen2.5:14b"
    ollama_url: str = "http://localhost:11434"
    timeout_s: float = Field(default=600.0, gt=0)
    own_domains: tuple[str, ...] = Field(
        default=(), description="Innova's mail domains: their mails are context, never read"
    )
    max_attempts: int = Field(default=3, ge=1, description="failed readings retried up to this")
    limit: int | None = Field(default=None, ge=1, description="max emails per run")
    since: date | None = Field(default=None, description="ignore emails sent before this date")
    run_id: str = "nightly_v3"
    system_prompt_file: Path | None = Field(
        default=None, description="replace the built-in v3 system prompt (silver's exact text)"
    )
    pdf_max_pages: int = Field(
        default=60, ge=1, description="PDF attachments with more pages are not read (catalogues)"
    )
    read_pdfs: bool = Field(
        default=False,
        description="prompt v3pdf: read the emails' PDF attachments (on after the pilot is scored)",
    )
    num_ctx: int = Field(
        default=16384, ge=2048, description="Ollama context window (tokens) of the extraction call"
    )


class ScoreConfig(_Strict):
    model_card: Path
    scored_by: str = "tuned_train_only"
    model_version: str | None = Field(default=None, description="overrides the card's")
    include_overdue: bool = Field(
        default=False, description="silver's model A scores only lines not yet past d_original"
    )

    @field_validator("scored_by")
    @classmethod
    def _known_set(cls, value: str) -> str:
        if value not in cs.RISK_SCORED_BY:
            raise ValueError(f"scored_by must be one of {sorted(cs.RISK_SCORED_BY)}")
        return value


class NightlyConfig(_Strict):
    output_root: Path
    log_file: Path | None = None
    keep_packages: int = Field(default=7, ge=1)
    export: ExportConfig | None = None
    extract: ExtractConfig | None = None
    score: ScoreConfig | None = None

    @property
    def packages_dir(self) -> Path:
        return self.output_root / "packages"

    @property
    def current(self) -> Path:
        return self.output_root / "current"

    @property
    def log_path(self) -> Path:
        return self.log_file or self.output_root / "logs" / "nightly.jsonl"

    @property
    def store_path(self) -> Path:
        configured = self.extract.store if self.extract else None
        return configured or self.output_root / "extraction" / "extract.duckdb"


def _resolve(raw: Any, base: Path, keys: tuple[str, ...]) -> None:
    """Make the relative path values under `keys` absolute against `base` (in place on `raw`)."""
    if not isinstance(raw, dict):
        return
    for key in keys:
        value = raw.get(key)
        if isinstance(value, str) and value and not Path(value).expanduser().is_absolute():
            raw[key] = str(base / value)
        elif isinstance(value, str):
            raw[key] = str(Path(value).expanduser())


def load_config(path: Path) -> NightlyConfig:
    try:
        raw = yaml.safe_load(Path(path).read_text("utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise NightlyConfigError(f"cannot read config: {type(exc).__name__}") from None
    if not isinstance(raw, dict):
        raise NightlyConfigError("config must be a YAML mapping")
    base = Path(path).resolve().parent
    _resolve(raw, base, ("output_root", "log_file"))
    extract = raw.get("extract")
    _resolve(extract, base, ("store", "system_prompt_file"))
    if isinstance(extract, dict):
        _resolve(extract.get("mailbox"), base, ("path",))
    _resolve(raw.get("score"), base, ("model_card",))
    try:
        return NightlyConfig.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        raise NightlyConfigError(f"invalid config: {problems}") from None


def parse_steps(text: str | None) -> tuple[str, ...]:
    """`export,extract,score` → the steps in run order; unknown names are refused."""
    if not text:
        return STEPS
    asked = [s.strip() for s in text.split(",") if s.strip()]
    unknown = sorted(set(asked) - set(STEPS))
    if unknown or not asked:
        raise NightlyConfigError(f"unknown steps {unknown}; choose from {list(STEPS)}")
    return tuple(s for s in STEPS if s in asked)
