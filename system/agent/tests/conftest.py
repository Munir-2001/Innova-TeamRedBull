"""Test setup. DB tests use TEST_DATABASE_URL (a separate `innova_test` database)."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.config import Config
from sqlalchemy import text

from alembic import command
from innova_agent import db
from innova_agent.config import get_settings

AGENT_ROOT = Path(__file__).resolve().parents[1]
TEST_TOKEN = "test-internal-token"


def _clear_caches() -> None:
    get_settings.cache_clear()
    db.get_engine.cache_clear()
    db._session_factory.cache_clear()


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("INTERNAL_API_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")  # nothing listens: LLM "down"
    # Tests are synthetic only: whatever .env or a profile exports (MACHINE=local or silver,
    # a real DATA_DIR), every test starts on MACHINE=laptop, so real data stays locked.
    monkeypatch.setenv("MACHINE", "laptop")
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    # No cloud LLM in tests: an empty value beats whatever .env holds (key, consent, agents).
    for name in (
        "ANTHROPIC_API_KEY",
        "CLOUD_LLM_CONSENT",
        "CLOUD_LLM_AGENTS",
        "AGENT_INTAKE_PROVIDER",
        "AGENT_ANALYSIS_PROVIDER",
        "AGENT_EMAIL_PROVIDER",
    ):
        monkeypatch.setenv(name, "")
    # App behaviour settings from a demo or live .env (exported by `make test`) would change what
    # tests see, and CONFIRMATIONS_STORE would point them at a real file: tests run on the code
    # defaults.
    for name in (
        "DEMO_REAL_DATA",
        "DEMO_ANCHOR_DAY",
        "SHOW_EMAIL_TEXT",
        "STOCK_MODE",
        "STOCK_MAX_AGE_DAYS",
        "STOCK_MAX_AGE_BASIS",
        "STOCK_OVERDUE_MAX_DAYS",
        "OVERDUE_SUPPLY_MAX_DAYS",
        "CONFIRMATIONS_STORE",
        "CONFIRMATIONS_AUTO_RECORD",
        "APP_MODE",
        "LIVE_STALE_WORKDAYS",
        "ROLE_MODEL",
        "PLANNER_SCOPING",
        # connections: no test reads the real key, export folder or table map of a .env
        "CONNECTIONS_KEY",
        "ERP_EXPORT_ROOT",
        "ERP_EXPORT_MAP",
        "CURRENT_LINK",  # the form of `current` follows the platform unless a test sets it
    ):
        monkeypatch.delenv(name, raising=False)
    test_url = os.environ.get("TEST_DATABASE_URL")
    if test_url:
        monkeypatch.setenv("DATABASE_URL", test_url)
    _clear_caches()
    yield
    _clear_caches()


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """A test that runs `cli.main` calls `configure_logging`, which binds a root handler to the
    sys.stdout of that moment (pytest's capture of that test). Left in place, a later test's
    log record goes to the closed stream and logging prints its "Logging error" traceback,
    with the calling test's source lines (fixture values), to stderr. Each test gets the root
    logger back as it found it."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


ANTHROPIC_HOST = "api.anthropic.com"


class RealAnthropicCallError(RuntimeError):
    """A test tried to reach the real Anthropic API."""


@pytest.fixture(autouse=True)
def _no_anthropic_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test sees a real ANTHROPIC_API_KEY (`make test` exports .env into the environment)."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def _http_modules() -> list[Any]:
    """httpx, plus httpx2 when installed: the anthropic SDK (2.x) sends through httpx2, so a
    guard on httpx alone lets the SDK's requests leave the machine."""
    modules: list[Any] = [httpx]
    try:
        import httpx2
    except ImportError:
        return modules
    return [*modules, httpx2]


@pytest.fixture(autouse=True)
def _no_anthropic_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any httpx / httpx2 request to api.anthropic.com fails before it leaves; other requests
    pass."""
    for module in _http_modules():
        real_send, real_asend = module.Client.send, module.AsyncClient.send

        def send(self: Any, request: Any, *args: Any, _real: Any = real_send, **kwargs: Any) -> Any:
            if request.url.host == ANTHROPIC_HOST:
                raise RealAnthropicCallError("real Anthropic call in tests")
            return _real(self, request, *args, **kwargs)

        async def asend(
            self: Any, request: Any, *args: Any, _real: Any = real_asend, **kwargs: Any
        ) -> Any:
            if request.url.host == ANTHROPIC_HOST:
                raise RealAnthropicCallError("real Anthropic call in tests")
            return await _real(self, request, *args, **kwargs)

        monkeypatch.setattr(module.Client, "send", send)
        monkeypatch.setattr(module.AsyncClient, "send", asend)


GOOGLE_HOSTS = ("accounts.google.com", "oauth2.googleapis.com", "gmail.googleapis.com")


class RealGoogleCallError(RuntimeError):
    """A test tried to reach Google (OAuth or the Gmail API) for real."""


@pytest.fixture(autouse=True)
def _no_google_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any httpx / httpx2 request to a Google OAuth or Gmail host fails before it leaves, unless
    the client sends through an `httpx.MockTransport` (the tests' mocked Google)."""
    for module in _http_modules():
        real_send, real_asend = module.Client.send, module.AsyncClient.send
        mock = getattr(module, "MockTransport", httpx.MockTransport)

        def _real_google(client: Any, request: Any, _mock: Any = mock) -> bool:
            transport = getattr(client, "_transport", None)
            return request.url.host in GOOGLE_HOSTS and not isinstance(transport, _mock)

        # each loop's check is bound as a default: a closure lookup would see only the last
        # module's MockTransport, and an httpx mock would then count as a real call
        def send(
            self: Any,
            request: Any,
            *args: Any,
            _real: Any = real_send,
            _check: Any = _real_google,
            **kwargs: Any,
        ) -> Any:
            if _check(self, request):
                raise RealGoogleCallError("real Google call in tests")
            return _real(self, request, *args, **kwargs)

        async def asend(
            self: Any,
            request: Any,
            *args: Any,
            _real: Any = real_asend,
            _check: Any = _real_google,
            **kwargs: Any,
        ) -> Any:
            if _check(self, request):
                raise RealGoogleCallError("real Google call in tests")
            return await _real(self, request, *args, **kwargs)

        monkeypatch.setattr(module.Client, "send", send)
        monkeypatch.setattr(module.AsyncClient, "send", asend)


@pytest.fixture
def silver(monkeypatch: pytest.MonkeyPatch) -> None:
    """Play the silver Mac (MACHINE=silver): packages marked real open (innova_agent.machine).
    Only ever with a synthetic copy whose manifest flag is flipped, never real data."""
    monkeypatch.setenv("MACHINE", "silver")
    _clear_caches()


@pytest.fixture
def laptop(monkeypatch: pytest.MonkeyPatch) -> None:
    """MACHINE=laptop explicitly (the default when unset)."""
    monkeypatch.setenv("MACHINE", "laptop")
    _clear_caches()


@pytest.fixture(scope="session")
def migrated_db() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("TEST_DATABASE_URL is not set; run tests via `make test`")
    os.environ["DATABASE_URL"] = url
    _clear_caches()
    cfg = Config(str(AGENT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(AGENT_ROOT / "alembic"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def clean_db(migrated_db: str) -> str:
    """Empty mutable tables. audit_log is append-only, so tests filter it by entity id."""
    with db.get_engine().begin() as conn:
        conn.execute(text("DELETE FROM jobs"))
        conn.execute(text("DELETE FROM follow_up"))
        conn.execute(text("DELETE FROM planner_assignment"))
        conn.execute(text("DELETE FROM connection_oauth_state"))
        conn.execute(text("DELETE FROM connections"))
        conn.execute(text("DELETE FROM users"))
        # append-only for every role (a trigger on UPDATE/DELETE); the owner may still truncate
        conn.execute(text("TRUNCATE confirmed_promise"))
    return migrated_db
