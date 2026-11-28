"""The ERP database connection: its settings, the SQLAlchemy URL, and "Test connection".

Innova's ERP is most likely NTS Business on SQL Server, so `mssql` (driver pymssql: self-contained
wheels, no ODBC driver to install) is the default; `postgresql` is there for the tests and for a
read-only replica. The connection is only ever used by the export job and by the test: the engine,
the API and the UI keep reading the local package.

Read-only, three ways: the login Innova IT gives must be SELECT-only (the admin confirms it in
Settings: `readonly_login`); Postgres sessions are set `READ ONLY`; every statement passes
`sqlguard.check_select` (one SELECT/WITH, no write keyword). The transaction is always rolled back.

Errors leave as an error class (`error_class`): the driver's exception class or a fixed code,
never the message, which can carry a host, a user or a value.
"""

import re
from datetime import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import URL, create_engine
from sqlalchemy.exc import NoSuchModuleError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from steps.s01_email_in.export import RAW_SQL, read_only_statements
from steps.s01_email_in.sqlguard import UnsafeSqlError, check_select

ErpEngine = Literal["mssql", "postgresql"]
DRIVERS: dict[str, str] = {"mssql": "mssql+pymssql", "postgresql": "postgresql+psycopg"}
DEFAULT_PORTS: dict[str, int] = {"mssql": 1433, "postgresql": 5432}
HOST = re.compile(r"^[A-Za-z0-9._\-\[\]:]{1,253}$")  # a name, an IPv4 or a bracketed IPv6
NAME = re.compile(r"^[A-Za-z0-9_.\-$\\ ]{1,128}$")  # database / login (DOMAIN\user allowed)
TEST_TIMEOUT_S = 5


class Schedule(BaseModel):
    """When the export runs by itself (`innova-agent connections export --if-due`, from cron):
    every hour on the hour inside [hourly_from, hourly_to], and once a day at `daily_at`.
    Europe/Rome time. Both runs are the same full export until incremental queries exist."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = False
    hourly_from: time | None = time(7, 0)
    hourly_to: time | None = time(19, 0)
    daily_at: time | None = time(2, 0)

    @model_validator(mode="after")
    def _window(self) -> "Schedule":
        if (self.hourly_from is None) != (self.hourly_to is None):
            raise ValueError("give both ends of the hourly window, or neither")
        if self.hourly_from and self.hourly_to and self.hourly_from > self.hourly_to:
            raise ValueError("the hourly window must end after it starts")
        return self


class ErpConfig(BaseModel):
    """The non-secret settings (the password is a secret, stored apart)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    engine: ErpEngine = "mssql"
    host: str = Field(default="", max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = Field(default="", max_length=128)
    username: str = Field(default="", max_length=128)
    tls: bool = False
    readonly_login: bool = Field(
        default=False,
        description="the admin confirms the login is SELECT-only (needed to export from mssql, "
        "which has no read-only session switch)",
    )
    output_dir: str = Field(default="", max_length=1024)
    schedule: Schedule = Field(default_factory=Schedule)

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip()
        if value and not HOST.match(value):
            raise ValueError("not a host name or address")
        return value

    @field_validator("database", "username")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if value and not NAME.match(value):
            raise ValueError("unexpected characters")
        return value

    @property
    def complete(self) -> bool:
        return bool(self.host and self.database and self.username)


class ProbeResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    error_class: str | None = None


def build_url(cfg: ErpConfig, password: str | None) -> URL:
    """The SQLAlchemy URL (never rendered into a log: it carries the password)."""
    query: dict[str, str] = {}
    if cfg.tls and cfg.engine == "postgresql":
        query["sslmode"] = "require"
    if cfg.tls and cfg.engine == "mssql":
        query["encryption"] = "require"  # pymssql >= 2.2.8 (FreeTDS)
    return URL.create(
        DRIVERS[cfg.engine],
        username=cfg.username or None,
        password=password or None,
        host=cfg.host or None,
        port=cfg.port or DEFAULT_PORTS[cfg.engine],
        database=cfg.database or None,
        query=query,
    )


def _connect_args(cfg: ErpConfig, timeout_s: int) -> dict[str, object]:
    if cfg.engine == "mssql":
        return {"login_timeout": timeout_s, "timeout": timeout_s}
    return {"connect_timeout": timeout_s}


def error_class(exc: BaseException) -> str:
    """A short class name for the UI and the audit log; never the exception's message."""
    if isinstance(exc, NoSuchModuleError | ModuleNotFoundError | ImportError):
        return "driver_missing"
    if isinstance(exc, UnsafeSqlError):
        return "unsafe_sql"
    if isinstance(exc, TimeoutError):
        return "timeout"
    orig = getattr(exc, "orig", None)
    target = orig if isinstance(orig, BaseException) else exc
    module = type(target).__module__.split(".")[0]
    return f"{module}.{type(target).__name__}"[:80]


def probe_connection(
    cfg: ErpConfig, password: str | None, timeout_s: int = TEST_TIMEOUT_S
) -> ProbeResult:
    """Connect with a short timeout, make the session read-only where the engine allows it, run
    the guarded `SELECT 1`, roll back."""
    if not cfg.complete:
        return ProbeResult(ok=False, error_class="incomplete_config")
    try:
        engine = create_engine(
            build_url(cfg, password),
            connect_args=_connect_args(cfg, timeout_s),
            poolclass=NullPool,
        )
    except (SQLAlchemyError, ImportError) as exc:
        return ProbeResult(ok=False, error_class=error_class(exc))
    try:
        with engine.connect() as conn:
            for stmt in read_only_statements(engine.dialect.name, trust_login=True):
                conn.exec_driver_sql(stmt, execution_options=RAW_SQL)
            value = conn.exec_driver_sql(
                check_select("SELECT 1"), execution_options=RAW_SQL
            ).scalar()
            conn.rollback()
    except (SQLAlchemyError, OSError, ImportError, UnsafeSqlError) as exc:
        return ProbeResult(ok=False, error_class=error_class(exc))
    finally:
        engine.dispose()
    if value != 1:
        return ProbeResult(ok=False, error_class="unexpected_answer")
    return ProbeResult(ok=True)
