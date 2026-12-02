# Shared (steps 1, 2, 8): reads and validates the nightly YAML.
# Input -> output: YAML -> NightlyConfig.
# Called by: innova_agent/nightly (runner, cli), s01 export and mailbox, s02 extract, s08 score.
"""The nightly YAML config (`system/config/nightly.example.yaml`), validated with pydantic.

Relative paths are resolved against the config file's folder. Unknown keys are refused so a
typo never silently disables a setting. Secrets never live in the file: the source password is
read from the environment variable named by `password_env`.
"""

import re
from datetime import date
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

# the LLM's v3 event types (a reading can carry types Part A does not list, e.g. invoice_admin)
from steps.s02_delay_event.llm_v3 import EVENTS
from steps.shared.contract import schema as cs
from steps.shared.llm.provider import NUM_CTX_BODY, NUM_CTX_PDF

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
    fresh_within_days: int = Field(
        default=7,
        ge=0,
        description="the data ends at most this many days before as_of: export_date = as_of; "
        "further behind: export_date = the data's last day (data_through)",
    )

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


class LinkingConfig(_Strict):
    """Email line → PO line linking (plan-app-email-pipeline.md). Defaults are silver's measured
    values, so the app's linking is comparable with `link_emails.py` / `relink_emails.py`."""

    candidate_window_days: int = Field(
        default=30,
        ge=0,
        description="item-level candidates: PO lines ordered at most this many days after the "
        "email's send date (d_order <= sent + N)",
    )
    rule_window_before_days: int = Field(
        default=7,
        ge=0,
        description="rule links (YY/N, order word + number): the order's earliest d_order is at "
        "most this many days after the email's send date (d_order <= sent + N)",
    )
    rule_window_after_days: int = Field(
        default=120,
        ge=0,
        description="rule links (YY/N, order word + number): the order's window end is at most "
        "this many days before the email's send date (end >= sent - N). End = the latest line "
        "end; strict: d_received when <= sent, else max(d_original, sent) (still open); "
        "silver: coalesce(d_received, "
        "d_due, d_original)",
    )
    rule_text_chars: int = Field(
        default=8000, ge=1, description="rule links read the first N characters of subject + body"
    )
    order_date_tolerance_days: int = Field(
        default=3,
        ge=0,
        description="rule order number + date: the quoted order date is within this many days "
        "of the order's earliest d_order",
    )
    max_orders_per_email_for_order_event: int = Field(
        default=3, ge=1, description="an email quoting more orders gives no order-level event"
    )
    max_open_lines_order_event: int = Field(
        default=3, ge=1, description="an order with more open lines gives no order-level event"
    )
    already_received_lookback_days: int = Field(
        default=60,
        ge=0,
        description="d_received within this many days before the email's send date "
        "→ none:already_received",
    )
    qty_over_tolerance: float = Field(
        default=0.05, ge=0, description="quantity may exceed the PO line by this share"
    )
    exclude_event_types: tuple[str, ...] = Field(
        default=("solicitation",),
        description="v3 event types never turned into delay events (a question is not a promise)",
    )
    date_fallback: bool = Field(
        default=True,
        description="a line without a new date takes the first date of its split's later date, "
        "its earlier date, the reading's proposed_date, the one new date the email's other "
        "lines agree on, that the email or its PDF confirms (decisions 25 Nov)",
    )
    stale_line_days: int = Field(
        default=180,
        ge=0,
        description="item-level candidates: an open PO line whose original date is more than N "
        "days before the email (a forgotten residual) ranks after the other lines of its level; "
        "0 = off",
    )
    keep_supplier_dated_solicitation: bool = Field(
        default=True,
        description="a line the reading calls a solicitation, sent by a supplier (not own "
        "domain, not a forwarder) with a date written in the email or its PDF, is a promise: "
        "kept as new_delivery_date instead of excluded",
    )
    text_items: bool = Field(
        default=False,
        description="a supplier's reading whose lines name no catalogue item takes the catalogue "
        "items the email names that are open at the sender's supplier (reading_fixes.py); off: "
        "no gain in correct events on the dev set (25 Nov)",
    )
    quoted_reader: bool = Field(
        default=False,
        description="an own-domain reply without a reading whose parent is not in the mailbox "
        "is read by rule on its quoted supplier block (reading_fixes.py); off: +2 correct "
        "events on the dev set but +732 live events of unchecked precision (25 Nov)",
    )
    multi_items: bool = Field(
        default=False,
        description="one reading line per catalogue item the full email (forwarded / quoted "
        "copies and own PDFs included) names that is open at the sender's supplier, with the "
        "date / quantity written next to its code (reading_fixes.py); off until a person checks "
        "a sample: planner cases 3 -> 5 of 19, live +73 events (26 Nov)",
    )
    multi_items_max_items: int = Field(
        default=4,
        ge=1,
        description="multi_items applies only when the email names at most this many such items",
    )
    multi_items_require_value: bool = Field(
        default=True,
        description="multi_items adds an item only when a date after the email date or a "
        "quantity is written next to its code",
    )
    quoted_dates: bool = Field(
        default=True,
        description="a new date the email's new part and own PDFs do not confirm is confirmed by "
        "an explicit date in its quoted / forwarded blocks: explicit_quoted (block written by "
        "the supplier side), confirmed_quoted (writer unknown); never by a block Innova wrote "
        "(clean.py). On: dev set correct events 25 -> 29 of 41, planner cases 7 -> 9 of 19, "
        "live events +3 % (27 Nov)",
    )
    sister_lines: bool = Field(
        default=True,
        description="lines of one item at one supplier: the email's old date is also compared "
        "with the last promise an earlier email gave for each line, and when the best two "
        "still tie on what the email can tell, a high pick becomes medium",
    )
    sister_pushed: bool = Field(
        default=True,
        description="lines of one item at one supplier: a line whose current promise (the last "
        "promise an earlier email gave, else its original date) is before the email's new date "
        "ranks first after the quantity match (the line the announcement pushes out). On: dev "
        "set correct events 29 -> 30 of 41 (v4item readings), 25 -> 25 (best_nollm), planner "
        "cases 9 -> 10 of 19, live event count unchanged (27 Nov)",
    )

    misfiled_dates: bool = Field(
        default=True,
        description="a supplier's line the reading calls a solicitation, with an old date "
        "after the email date and no new / split date, takes that date as its new date when "
        "the email confirms it and it is after the linked PO line's current promise (the last "
        "earlier promise, else its original date): the model filed the supplier's new date as "
        "the old one (reading_fixes.py)",
    )

    load_lines: bool = Field(
        default=False,
        description="a line event whose quantity is more than its PO line holds and equals the "
        "item's open total on that order delays every such line (one event each, its own "
        "quantity); a partial split is spread over the lines and never gives a line more than "
        "its quantity (delay_events.py). Off: dev set 31 -> 31 of 41, planner cases 10 -> 10 "
        "of 19 (case 13.0 gets both lines, the engine still says accept), live +27 events of "
        "unchecked precision (27 Nov)",
    )

    quoted_sender: bool = Field(
        default=False,
        description="an email whose sender gives no supplier account (own domain, forwarder, "
        "no dominant account) ranks its PO candidates with the accounts of the first quoted / "
        "forwarded message's sender the sender map knows at the email date, picks at most "
        "medium; role, do-not-chase and learning stay the sender's (sender_map.py). Off: dev "
        "set 31 -> 31 of 41, planner cases 10 -> 10 of 19 (case 11 now at the right supplier, "
        "wrong line), live +3 events (27 Nov)",
    )

    @field_validator("exclude_event_types")
    @classmethod
    def _known_event_types(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        unknown = sorted(set(value) - set(EVENTS))
        if unknown:
            raise ValueError(f"unknown event types {unknown}; choose from {list(EVENTS)}")
        return value


class SenderConfig(_Strict):
    """How a sender is keyed and mapped to supplier accounts. The address itself is never stored."""

    key: Literal["domain", "pattern"] = Field(
        default="domain", description="email domain, or the code captured by `pattern`"
    )
    pattern: str | None = Field(
        default=None, description="regex with exactly one capture group (anonymised exports)"
    )
    account_suffix_len: int | None = Field(
        default=None,
        ge=1,
        description="match a captured code as the last N digits of a supplier account; "
        "cold-start prior only, the learned map wins",
    )
    min_links: int = Field(default=2, ge=1, description="linked emails before a sender is mapped")
    min_share: float = Field(
        default=0.6, gt=0, le=1, description="top account's share of a sender's linked emails"
    )
    forwarder_min_accounts: int = Field(
        default=3, ge=2, description="a forwarder's linked emails spread over this many accounts"
    )
    forwarder_max_top_share: float = Field(
        default=0.5, gt=0, le=1, description="…with no account above this share"
    )
    forwarder_overrides: tuple[str, ...] = Field(
        default=(), description="sender keys always treated as forwarders"
    )
    supplier_overrides: dict[str, tuple[str, ...]] = Field(
        default_factory=dict,
        description="sender key → supplier accounts; wins over the learned map",
    )
    shared_domains: tuple[str, ...] = Field(
        default=(),
        description="sender keys several suppliers write from (a public mail provider, a "
        "group's common domain): never learned, never answered, like an empty key",
    )

    @field_validator("shared_domains")
    @classmethod
    def _clean_domains(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(d.strip().lower() for d in value)
        if any(not d for d in cleaned):
            raise ValueError("shared_domains holds an empty entry")
        return cleaned

    @field_validator("pattern")
    @classmethod
    def _one_group(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            groups = re.compile(value).groups
        except re.error:
            raise ValueError("pattern is not a valid regex") from None
        if groups != 1:
            raise ValueError(f"pattern needs exactly one capture group, has {groups}")
        return value

    @model_validator(mode="after")
    def _pattern_for_key(self) -> "SenderConfig":
        # A pattern or suffix that the domain key ignores would be a silently dead setting.
        if self.key == "pattern" and self.pattern is None:
            raise ValueError("sender key pattern needs a pattern")
        if self.key == "domain" and (self.pattern is not None or self.account_suffix_len):
            raise ValueError("pattern and account_suffix_len need sender key pattern")
        # an override on a shared domain would be silently dead: say so
        overridden = {
            k.strip().lower() for k in (*self.forwarder_overrides, *self.supplier_overrides)
        }
        if overridden & set(self.shared_domains):
            raise ValueError("a shared domain cannot also be a forwarder or supplier override")
        return self


class ThreadContextConfig(_Strict):
    """The second reading with the thread's context (issue #57). Off by default; Haiku only,
    built by the nightly runner through the cloud guard (agent `intake`)."""

    enabled: bool = Field(
        default=False,
        description="read again, with the thread's stored readings and first message, the emails "
        "whose first reading lacks an order number / item or does not link",
    )
    model: str | None = Field(default=None, description="the Haiku model; default HAIKU_MODEL")


class ExtractConfig(_Strict):
    mailbox: MailboxConfig
    store: Path | None = Field(default=None, description="default: <output_root>/extraction/…")
    provider: Literal["fake", "ollama", "haiku"] = "fake"
    model: str = "qwen2.5:14b"
    ollama_url: str = "http://localhost:11434"
    timeout_s: float = Field(default=600.0, gt=0)
    own_domains: tuple[str, ...] = Field(
        default=(), description="Innova's mail domains: their mails are context, never read"
    )
    max_attempts: int = Field(default=3, ge=1, description="failed readings retried up to this")
    provider_down_after: int = Field(
        default=3,
        ge=1,
        description="this many emails in a row failing at the provider fail the step (the "
        "provider is down); they are not stored and are read again on the next run. Timeouts "
        "with a provider proven alive are stored as the emails' failures instead (one group, "
        "again after an answer): at most twice this many timeouts with no answer between them",
    )
    limit: int | None = Field(default=None, ge=1, description="max emails per run")
    since: date | None = Field(default=None, description="ignore emails sent before this date")
    run_id: str = "nightly_v3"
    system_prompt_file: Path | None = Field(
        default=None, description="replace the built-in v3 system prompt (silver's exact text)"
    )
    linking: LinkingConfig = Field(default_factory=LinkingConfig)
    sender: SenderConfig = Field(default_factory=SenderConfig)
    pdf_max_pages: int = Field(
        default=60, ge=1, description="PDF attachments with more pages are not read (catalogues)"
    )
    read_pdfs: bool = Field(
        default=False,
        description="prompt v3pdf: read the emails' PDF attachments (on after the pilot is scored)",
    )
    num_ctx: int | None = Field(
        default=None,
        ge=2048,
        description="Ollama context window (tokens) of the extraction call; default 6,144 body "
        "only (v3, silver's) or 16,384 with read_pdfs (v3pdf)",
    )
    readings: Literal["legacy", "v2"] = Field(
        default="legacy",
        description="legacy = the extraction store (extract.duckdb); v2 = the mail store and "
        "the readings store under stores.root, keyed by provider, model and prompt version",
    )
    thread_context: ThreadContextConfig = Field(default_factory=ThreadContextConfig)

    @model_validator(mode="after")
    def _thread_context_needs_v2(self) -> "ExtractConfig":
        # the second reading is stored under its own key (v3ctx): only the readings store has keys
        if self.thread_context.enabled and self.readings != "v2":
            raise ValueError("extract.thread_context needs extract.readings v2")
        # it calls the cloud: a first night under a new key must not send the whole mailbox
        if self.thread_context.enabled and self.limit is None and self.since is None:
            raise ValueError("extract.thread_context must be bounded: set extract.limit or since")
        return self

    @model_validator(mode="after")
    def _cloud_night(self) -> "ExtractConfig":
        if self.provider != "haiku":
            return self
        # the default model is Ollama's: the readings would be filed under its name
        if "model" not in self.model_fields_set:
            raise ValueError("extract.provider haiku needs extract.model")
        # the legacy store keys by message-id only: a cloud reading would mark the mail as read
        # for every model
        if self.readings == "legacy":
            raise ValueError("haiku readings need extract.readings v2")
        # "already read" is per key: the first night under a new key would send the whole mailbox
        if self.limit is None and self.since is None:
            raise ValueError("a cloud night must be bounded: set extract.limit or extract.since")
        return self

    @property
    def context_window(self) -> int:
        """The `num_ctx` sent to Ollama: the setting, else the prompt version's default."""
        if self.num_ctx is not None:
            return self.num_ctx
        return NUM_CTX_PDF if self.read_pdfs else NUM_CTX_BODY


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


class ReadingKeyConfig(_Strict):
    """Which readings the `events` step uses (`readings_store.ReadingKey`)."""

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)


class StoresConfig(_Strict):
    """Our own DuckDB stores (docs/reference/nightly.md, "Stores"); unset = not used."""

    root: Path | None = Field(
        default=None, description="folder of mail.duckdb, readings.duckdb and catalog.duckdb"
    )

    def _file(self, name: str) -> Path | None:
        return self.root / name if self.root is not None else None

    @property
    def mail(self) -> Path | None:
        return self._file("mail.duckdb")

    @property
    def readings(self) -> Path | None:
        return self._file("readings.duckdb")

    @property
    def catalog(self) -> Path | None:
        return self._file("catalog.duckdb")

    @property
    def confirmations(self) -> Path | None:
        return self._file("confirmations.duckdb")


class DelayEventsConfig(_Strict):
    """Where the package's `delay_events` come from.

    With `store`, the app maps to Part A's values and never extends them: `selection_reason`
    stays null (the nightly reads every email; there is no selection) and `sender_role` is set
    from the sender (own domain / detected forwarder / supplier), not from the LLM's guess.
    The contract check accepts nulls in enum columns."""

    source: Literal["export", "store"] = Field(
        default="export",
        description="export = silver's table via the export step; store = the app's own linking",
    )
    reading_key: ReadingKeyConfig | None = Field(
        default=None, description="the readings the store source links (needed for store)"
    )


class ConfirmationsConfig(_Strict):
    """The `confirmations` step (s03_po_line/confirmations_nightly.py): stored order-confirmation
    readings checked against the PO into `<stores.root>/confirmations.duckdb`. No LLM call;
    the check's rules and thresholds are the check's own defaults."""

    ship_days: int | None = Field(
        default=None,
        ge=0,
        description="ship date -> arrival; default: the CONFIRMATION_SHIP_DAYS setting (0)",
    )
    reading_key: ReadingKeyConfig | None = Field(
        default=None,
        description="the LLM readings that class an email as a confirmation (counts only)",
    )


class NightlyConfig(_Strict):
    output_root: Path
    log_file: Path | None = None
    keep_packages: int = Field(default=7, ge=1)
    export: ExportConfig | None = None
    extract: ExtractConfig | None = None
    score: ScoreConfig | None = None
    delay_events: DelayEventsConfig = Field(default_factory=DelayEventsConfig)
    stores: StoresConfig = Field(default_factory=StoresConfig)
    confirmations: ConfirmationsConfig | None = Field(
        default=None, description="check the stored confirmation readings (needs stores.root)"
    )
    originals_registry: Path | None = Field(
        default=None, description="REGISTRY.json verified before every night (unset: no check)"
    )

    @model_validator(mode="after")
    def _store_settings(self) -> "NightlyConfig":
        # each of these would otherwise fail only at night, after the export has run
        v2 = self.extract is not None and self.extract.readings == "v2"
        if v2 and self.stores.root is None:
            raise ValueError("extract.readings v2 needs stores.root")
        if self.delay_events.source == "store":
            if not v2:
                raise ValueError("delay_events.source store needs extract.readings v2")
            if self.delay_events.reading_key is None:
                raise ValueError("delay_events.source store needs delay_events.reading_key")
        if self.confirmations is not None and self.stores.root is None:
            raise ValueError("confirmations needs stores.root")
        return self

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
    _resolve(raw, base, ("output_root", "log_file", "originals_registry"))
    _resolve(raw.get("stores"), base, ("root",))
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
