"""Runtime settings, read from the environment (and `.env` in development)."""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from steps.shared.stores.current import CurrentLink, resolve_data_dir

AgentProviderChoice = Literal["", "fake", "ollama", "haiku"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    machine: Literal["laptop", "silver", "local"] = Field(
        default="laptop",
        description="'laptop' (synthetic data only: anything not marked synthetic is refused), "
        "'local' (this laptop on real data: real data only under REAL_DATA_ROOT, never inside "
        "the repo) or 'silver' (the data machine: real and synthetic data). 'server' (Innova's "
        "Windows server) is read as 'silver'. Unset = laptop.",
    )
    real_data_root: Path = Field(
        default=Path("~/InnovaData"),
        description="MACHINE=local: the only folder real data may be opened from (outside the "
        "repo). The Docker stack sets it to its read-only mount, /data.",
    )
    database_url: str = Field(
        default="postgresql+psycopg://innova:innova@localhost:5432/innova",
        description="Operational Postgres database (SQLAlchemy URL).",
    )
    data_dir: Path = Field(
        default=Path("./var/synthetic"),
        description="Read-only analytics store (DuckDB/Parquet). Real data lives outside the repo. "
        "Open it through `data_path()`, which follows the nightly's `current` in either form.",
    )
    current_link: CurrentLink = Field(
        default="auto",
        description="How the nightly and the ERP export switch `<output_root>/current`: "
        "'symlink', 'file' (the pointer file current.txt, no admin rights needed on Windows) or "
        "'auto' (default: file on Windows, symlink elsewhere). Readers accept both forms.",
    )
    listener_root: str = Field(
        default="",
        description="The mail listener's folder (`innova-agent listen --root`): Today adds its "
        "delay events and the UI marks its new arrivals; empty (default) = off. Read-only here.",
    )
    listener_source: Literal["folder", "mbox", "gmail", "imap"] = Field(
        default="folder",
        description="The listener's source when `innova-agent listen` gets no --source (the "
        "Windows service passes none): 'imap' (IMAP_* below), 'gmail' (Settings > Connections), "
        "'folder' (default) or 'mbox'.",
    )
    imap_host: str = Field(default="imap.gmail.com", description="IMAP server (SSL).")
    imap_port: int = Field(default=993, ge=1, le=65535, description="IMAP port (SSL).")
    imap_user: str = Field(
        default="", description="IMAP login (the mailbox address); empty = IMAP not set up."
    )
    imap_password: SecretStr = Field(
        default=SecretStr(""),
        description="IMAP password (Gmail / Workspace: an app password); .env only, never logged.",
    )
    imap_folder: str = Field(
        default="INBOX", description="The folder read (read-only), e.g. INBOX or [Gmail]/All Mail."
    )
    ollama_url: str = "http://localhost:11434"
    llm_model: str = "qwen2.5:14b"
    llm_timeout_s: float = 60.0
    llm_provider: Literal["fake", "ollama"] = Field(
        default="fake",
        description="'fake' (no LLM calls) or 'ollama' (only when the GPU is free). Any other "
        "value fails at start-up, so a typo never silently means 'fake'.",
    )
    anthropic_api_key: SecretStr = Field(
        default=SecretStr(""),
        description="Anthropic API key for the cloud provider (Haiku); env / .env only, never "
        "logged. Empty = no cloud calls.",
    )
    haiku_model: str = Field(
        default="claude-haiku-5-5", description="Model id of the cloud provider (Haiku)."
    )
    agent_intake_provider: AgentProviderChoice = Field(
        default="",
        description="Provider of the Intake agent: 'fake', 'ollama' or 'haiku'; empty = "
        "LLM_PROVIDER (today's behaviour).",
    )
    agent_analysis_provider: AgentProviderChoice = Field(
        default="",
        description="Provider of the Analysis agent (assistant model loop): 'fake', 'ollama' or "
        "'haiku'; empty = today's behaviour (Ollama only with LLM_PROVIDER=ollama).",
    )
    agent_email_provider: AgentProviderChoice = Field(
        default="",
        description="Provider of the Email agent (draft rewording): 'fake', 'ollama' or "
        "'haiku'; empty = LLM_PROVIDER (today's behaviour).",
    )
    cloud_llm_consent: str = Field(
        default="",
        description="Reference of the written permission for cloud LLMs (e.g. the NDA id and "
        "date). Empty = every cloud call is refused, also on the test fixtures. It is a "
        "reference, not a switch: boolean-like words (false, true, 0, yes, off, none ...) and "
        "anything under 6 characters are refused too.",
    )
    cloud_llm_agents: str = Field(
        default="",
        description="Comma-separated agents the consent covers: intake, analysis, email. "
        "An agent not listed never reaches the cloud.",
    )
    health_probe_timeout_s: float = 2.0
    assistant_mode: Literal["rules", "llm"] = Field(
        default="rules",
        description="'rules' (default) or 'llm' (the model loop; only with LLM_PROVIDER=ollama).",
    )
    assistant_llm_timeout_s: float = Field(
        default=30.0, gt=0, description="Wall-clock budget of one LLM assistant answer."
    )
    assistant_llm_max_tools: int = Field(
        default=6, ge=1, description="Tool calls allowed per LLM assistant answer."
    )
    internal_api_token: SecretStr = Field(
        default=SecretStr(""),
        description="Shared secret between web and agent for internal endpoints (auth verify).",
    )
    do_not_chase: str = Field(
        default="19013047",
        description="Comma-separated supplier accounts never chased (agents/forwarders).",
    )
    rules_file: Path | None = Field(
        default=None, description="Rule thresholds JSON (default: system/agent/config/rules.json)"
    )
    log_level: str = "INFO"
    risk_scored_by: str = Field(
        default="tuned_train_only",
        description="risk_scores set the app reads: the honest replay set by default",
    )
    risk_top_k: int = Field(default=50, description="Predicted-late PO lines taken per week.")
    risk_p_min: float = Field(
        default=0.6, description="Alternative threshold on p_late for predicted-late lines."
    )
    risk_selection: str = Field(
        default="top_k", description="How predicted-late lines are chosen: top_k or p_min."
    )
    role_model: Literal["legacy", "v2"] = Field(
        default="legacy",
        description="Role names and permissions: 'legacy' (planner/controller/admin) or 'v2' "
        "(buyer/mrp_controller/sales/admin); see innova_agent.roles.",
    )
    demo_real_data: bool = Field(
        default=False,
        description="Demo mode also on a non-synthetic package (the silver Mac); env only.",
    )
    demo_anchor_day: date | None = Field(
        default=None, description="The demo's first replay day; unset = the busiest 2025 day."
    )
    planner_scoping: Literal["off", "on"] = Field(
        default="off",
        description="'on': a buyer sees only the events and items of the suppliers assigned to "
        "them (planner_assignment); everyone else sees all.",
    )

    margin_t2: Literal["median", "p80", "off"] = Field(
        default="median",
        description="Customer margin minus T2 (production end -> shipment) of the produced "
        "item's family (time_terms): 'median', 'p80', or 'off' (= the reference slack, parity).",
    )
    workdays: Literal["off", "on"] = Field(
        default="off",
        description="'on': the ship days of a ship date are Italian working days; 'off' (default) "
        "= calendar days, as the reference (parity).",
    )
    stock_mode: Literal["off", "on"] = Field(
        default="on",
        description="'on' (default): the impact engine adds the stock on hand at the end of the "
        "as_of day (stock_projection, our estimate) as one arrival, with and without the delay; "
        "'off' = stock never read, unknown = worst case (parity runs only).",
    )
    past_due_demand: Literal["include", "separate", "exclude"] = Field(
        default="separate",
        description="Demands needed before as_of: 'separate' (default) leaves them out of the "
        "allocation and the hit and shows them as already short; 'exclude' drops them; 'include' "
        "= the reference (parity).",
    )
    overdue_supply: Literal["as_planned", "at_as_of"] = Field(
        default="at_as_of",
        description="Open PO lines past their date: 'at_as_of' (default) arrive on as_of at the "
        "earliest; 'as_planned' = on their past date, as the reference (parity).",
    )
    need_date_basis: Literal["completion_minus_1", "production_start"] = Field(
        default="completion_minus_1",
        description="Component need date: planned completion - 1 (default, parity), or "
        "'production_start' = the planned start at creation (needs "
        "production_orders.d_plan_start_original, not exported yet).",
    )
    need_date_moves: Literal["off", "on"] = Field(
        default="off",
        description="'on' = a production order's planned completion follows the latest Cyberplan "
        "move message (mrp_moves) exported on or before as_of; 'off' (default) = d_original only, "
        "the moves feed only the mrp_moved uncertainty flag (measured 29 Nov 2026).",
    )
    sibling_supply: Literal["as_planned", "with_delay"] = Field(
        default="with_delay",
        description="Other open PO lines of the item from the delayed line's supplier, due before "
        "its new arrival: 'with_delay' (default since 29 Nov 2026, measured) = they arrive with "
        "the late line; 'as_planned' = on their own date, as the reference.",
    )
    need_date_lines: Literal["latest", "earliest"] = Field(
        default="earliest",
        description="Component need date of a several-line production order: its 'earliest' line "
        "(default since 29 Nov 2026, measured: the line is unknown) or its 'latest' (the "
        "reference). The planned completion stays the latest line.",
    )
    ship_days: int = Field(
        default=3,
        ge=0,
        description="Days added to a supplier's ship date to get its arrival in the impact "
        "engine (transit: a ship date is when goods leave). 3 (default, the reference; back "
        "since 2 Dec 2026: at 0 the 2025 backtest missed 16 real late-customer delays and "
        "avoided no false alarm); 0 = the ship date as the arrival. The supplier's date is "
        "always shown as written; the arrival is labelled our estimate.",
    )
    confirmation_ship_days: int = Field(
        default=0,
        ge=0,
        description="Days added to a confirmed ship date before the confirmation check compares "
        "it with the PO date. 0 (default, the owner's instruction of 30 Nov 2026) = the date "
        "as the supplier wrote it.",
    )
    ship_days_by_supplier: str = Field(
        default="",
        description="Ship days per supplier account, 'account:days,account:days' (ship date -> "
        "arrival); a supplier not listed takes SHIP_DAYS. Empty (default) = none. .env only.",
    )
    stock_overlap: Literal["unknown", "net"] = Field(
        default="net",
        description="STOCK_MODE=on, a PO line of the item partly received at as_of: 'net' "
        "(default) keeps the stock known, takes the delayed line's quantity out of it and drops "
        "the other partly received lines from the supply; 'unknown' = stock unknown.",
    )
    stock_item: Literal["event", "po_line"] = Field(
        default="po_line",
        description="STOCK_MODE=on: whose stock is read: 'po_line' (default) = the delayed PO "
        "line's item; 'event' = the email's item, unknown when it is not the PO line's.",
    )
    stock_backfill: Literal["off", "on"] = Field(
        default="on",
        description="STOCK_MODE=on: read the stock_projection rows marked backfilled (before the "
        "reconstructed anchor; our estimate (backfilled)); 'off' skips them.",
    )
    stock_warehouses: str = Field(
        default="",
        description="STOCK_MODE=on: the warehouses whose stock production can use, "
        "comma-separated codes; empty (default) = every warehouse of stock_projection. A delayed "
        "line delivered elsewhere reads no stock (unknown_other_warehouse). The evidence-based "
        "list (warehouses with issues to production) is in docs/reference/decisions.md.",
    )
    stock_max_age_basis: Literal["working", "calendar"] = Field(
        default="working",
        description="STOCK_MODE=on: STOCK_MAX_AGE_DAYS counts Italian working days (default) or "
        "calendar days.",
    )
    stock_overdue_max_days: int = Field(
        default=180,
        ge=0,
        description="STOCK_MODE=on: open component demand overdue by more than this many days "
        "no longer takes the stock first (likely dead lines); 0 = no limit.",
    )
    overdue_supply_max_days: int = Field(
        default=60,
        ge=0,
        description="Other open PO lines more than this many days past their original date are "
        "not counted as supply (likely dead lines); 0 = all counted (parity).",
    )
    stock_max_age_days: int = Field(
        default=3,
        ge=0,
        description="STOCK_MODE=on: stock is unknown when as_of is more than this many days after "
        "the last day of stock_projection.",
    )
    sim_root: str = Field(
        default="",
        description="Simulation mode (#51): the `innova-agent simulate --root` folder. With "
        "SIM_ID set, the app shows that simulation's days and clock (read-only); empty = off.",
    )
    sim_id: str = Field(
        default="",
        description="Simulation mode: the simulation folder under SIM_ROOT (its sim_id); "
        "empty = off.",
    )
    sim_workers: int = Field(
        default=0,
        ge=0,
        description="`innova-agent simulate`: processes that run days in parallel (`--workers` "
        "wins); 0 (default) = min(4, CPUs - 1), at least 1; 1 = serial. Never changes a result.",
    )
    confirmations_store: str = Field(
        default="",
        description="The confirmations store (`<stores.root>/confirmations.duckdb` of the nightly) "
        "the Confirmations list reads, read-only and under the machine lock; empty = no list.",
    )
    confirmations_auto_record: bool = Field(
        default=True,
        description="A confirmation whose check is `matched` (quantity, price and date compared "
        "and equal) is recorded as the PO line's confirmed promise without a planner, shown "
        "'Confirmed (automatic)' with an Undo. false = the planner records every one.",
    )
    app_mode: Literal["replay", "live"] = Field(
        default="replay",
        description="What the UI says the data is: 'replay' (default, demos: a replay on an "
        "export) or 'live' (the nightly's package: 'Live data, updated ...' and a warning when "
        "it is stale).",
    )
    live_stale_workdays: int = Field(
        default=1,
        ge=0,
        description="APP_MODE=live: the data is stale when its export day is more than this many "
        "Italian working days before today (a night that failed keeps yesterday's package).",
    )
    show_email_text: bool = Field(
        default=False,
        description="Show the email text (optional email_bodies table) in the event detail; "
        "on-prem / demo only. Never logged, never exported.",
    )

    connections_key: SecretStr = Field(
        default=SecretStr(""),
        description="Fernet key that encrypts the connection secrets (ERP password, Google "
        "client secret and refresh token) in the `connections` table; env / .env only, never in "
        "the database or the UI. Empty = the Connections settings say 'not configured' and no "
        "secret is saved. Generate: docs/reference/connections.md.",
    )
    erp_export_root: str = Field(
        default="",
        description="The only folder the ERP export job may write under: the output folder an "
        "admin types in Settings must lie inside it. Empty (default) = the export is off.",
    )
    erp_export_map: Path | None = Field(
        default=None,
        description="ERP table -> contract table map (default: system/config/erp_export_map.yaml).",
    )
    erp_production_account: str = Field(
        default="",
        description="ERP export, raw build: the header account of internal production orders "
        "(the other accounts are subcontractors). Empty (default) = the account of most production "
        "order lines, as on the data machine. .env only: a real code never goes in git.",
    )
    erp_company: str = Field(
        default="",
        description="ERP export, raw build: the company code (codditt) to keep. Empty (default) = "
        "the raw tables must hold one company only. .env only.",
    )
    erp_stock_anchor: date | None = Field(
        default=None,
        description="ERP export, raw build: the day the stock view's balance refers to (e.g. "
        "2024-12-31 for the giacenze_20251231 view). Empty (default) = tried in order: the date "
        "in the view's name, the year end before it, the year end before the export day, the "
        "export day; the first that reconciles with the movements is used, none = stock left out.",
    )

    def data_path(self) -> Path:
        """DATA_DIR as the app opens it: the package behind the nightly's `current` (symlink or
        Windows pointer file), every symlink followed."""
        return resolve_data_dir(self.data_dir)

    @field_validator("machine", mode="before")
    @classmethod
    def _empty_machine_is_laptop(cls, value: object) -> object:
        """`MACHINE=` (empty, as compose passes an unset variable) means the default, laptop.
        `MACHINE=server` (Innova's Windows server, the data machine) means silver."""
        if isinstance(value, str):
            name = value.strip().lower() or "laptop"
            return "silver" if name == "server" else name
        return value

    @field_validator(
        "llm_provider",
        "agent_intake_provider",
        "agent_analysis_provider",
        "agent_email_provider",
        mode="before",
    )
    @classmethod
    def _provider_name(cls, value: object, info: ValidationInfo) -> object:
        """Case and spaces do not matter; an unknown name fails. `LLM_PROVIDER=` (empty, as
        compose passes an unset variable) means the default, fake."""
        if not isinstance(value, str):
            return value
        name = value.strip().lower()
        return name or "fake" if info.field_name == "llm_provider" else name

    @field_validator("demo_anchor_day", "erp_stock_anchor", mode="before")
    @classmethod
    def _empty_anchor_is_none(cls, value: object) -> object:
        """`DEMO_ANCHOR_DAY=` (empty, as compose passes an unset variable) means unset."""
        return None if isinstance(value, str) and not value.strip() else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
