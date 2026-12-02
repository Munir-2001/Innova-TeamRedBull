"""HTTP API: /health and /auth/verify."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from innova_agent import users
from innova_agent.api import auth as auth_api
from innova_agent.api.deps import get_llm
from innova_agent.api.main import create_app
from innova_agent.db import session_scope
from innova_agent.models import AuditLog, Job, JobStatus, Role
from steps.shared.llm.provider import ProviderStatus
from tests.conftest import TEST_TOKEN

PASSWORD = "correct horse battery"
HEADERS = {"X-Internal-Token": TEST_TOKEN}


class _FakeLLM:
    model = "fake:1"

    def __init__(self, available: bool) -> None:
        self.available = available

    def status(self) -> ProviderStatus:
        return ProviderStatus(True, self.model, self.available)


@pytest.fixture
def client() -> TestClient:
    auth_api.limiter.reset_all()
    return TestClient(create_app())


def _with_llm(client: TestClient, available: bool) -> TestClient:
    client.app.dependency_overrides[get_llm] = lambda: _FakeLLM(available)  # type: ignore[attr-defined]
    return client


def test_health_degraded_when_database_unreachable(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:y@127.0.0.1:9/none")
    from tests.conftest import _clear_caches

    _clear_caches()
    body = _with_llm(client, True).get("/health").json()
    assert body["status"] == "degraded"
    assert body["db"] == {"ok": False, "detail": "OperationalError"}
    assert body["last_import"] is None


@pytest.mark.db
def test_health_reports_llm_down_with_real_provider(client: TestClient, clean_db: str) -> None:
    body = client.get("/health").json()
    assert body["db"]["ok"] is True
    assert body["llm"]["reachable"] is False
    assert body["status"] == "degraded"


@pytest.mark.db
def test_health_ok_and_reports_last_import(client: TestClient, clean_db: str) -> None:
    with session_scope() as s:
        job = Job(
            kind="import", params={}, status=JobStatus.SUCCEEDED, finished_at=datetime.now(UTC)
        )
        s.add(job)
        s.flush()
        job_id = job.id
    body = _with_llm(client, True).get("/health").json()
    assert body["status"] == "ok"
    assert body["last_import"]["job_id"] == job_id


def test_openapi_is_published(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/health", "/auth/verify"} <= set(paths)


def test_auth_verify_requires_internal_token(client: TestClient) -> None:
    body = {"email": "a@b.example", "password": "x"}
    assert client.post("/auth/verify", json=body).status_code == 401
    assert (
        client.post("/auth/verify", json=body, headers={"X-Internal-Token": "wrong"}).status_code
        == 401
    )


def test_auth_verify_disabled_when_token_unset(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "")
    from tests.conftest import _clear_caches

    _clear_caches()
    resp = client.post(
        "/auth/verify",
        json={"email": "a@b.example", "password": "x"},
        headers={"X-Internal-Token": ""},
    )
    assert resp.status_code == 401


@pytest.mark.db
def test_auth_verify_success_and_failure(client: TestClient, clean_db: str) -> None:
    with session_scope() as s:
        uid = users.create_user(
            s,
            email="planner@innova.example",
            display_name="P",
            role=Role.PLANNER,
            password=PASSWORD,
            actor="test",
        ).id
    ok = client.post(
        "/auth/verify",
        headers=HEADERS,
        json={"email": "planner@innova.example", "password": PASSWORD},
    )
    assert ok.status_code == 200
    assert ok.json() == {
        "id": uid,
        "email": "planner@innova.example",
        "display_name": "P",
        "role": "planner",  # ROLE_MODEL=legacy (default): stored buyer, named planner
        "capabilities": [
            "act_on_events",
            "approve_drafts",
            "export",
            "reset_demo",
            "view_customers",
        ],
        "scoped": False,
    }
    bad = client.post(
        "/auth/verify",
        headers=HEADERS,
        json={"email": "planner@innova.example", "password": "nope"},
    )
    assert bad.status_code == 401
    with session_scope() as s:
        logins = s.scalars(
            select(AuditLog).where(AuditLog.action == "user.login", AuditLog.entity_id == str(uid))
        ).all()
        assert len(logins) >= 1


@pytest.mark.db
def test_auth_verify_throttles_and_audits_failures(client: TestClient, clean_db: str) -> None:
    with session_scope() as s:
        uid = users.create_user(
            s,
            email="planner@innova.example",
            display_name="P",
            role=Role.PLANNER,
            password=PASSWORD,
            actor="test",
        ).id
    body = {"email": "planner@innova.example", "password": "wrong"}
    codes = [
        client.post("/auth/verify", headers=HEADERS, json=body).status_code
        for _ in range(auth_api.MAX_ATTEMPTS_PER_EMAIL + 1)
    ]
    assert codes[: auth_api.MAX_ATTEMPTS_PER_EMAIL] == [401] * auth_api.MAX_ATTEMPTS_PER_EMAIL
    assert codes[-1] == 429
    with session_scope() as s:
        actions = s.scalars(select(AuditLog.action).where(AuditLog.entity_id == str(uid))).all()
    assert actions.count("user.login_failed") == auth_api.MAX_ATTEMPTS_PER_EMAIL
    assert "user.login_throttled" in actions


@pytest.mark.db
def test_unknown_email_failures_are_audited_without_the_email(
    client: TestClient, clean_db: str
) -> None:
    client.post(
        "/auth/verify", headers=HEADERS, json={"email": "ghost@innova.example", "password": "x"}
    )
    with session_scope() as s:
        rows = s.scalars(
            select(AuditLog).where(
                AuditLog.action == "user.login_failed", AuditLog.entity_id == "unknown"
            )
        ).all()
    assert rows and all("ghost" not in str(r.details) for r in rows)


@pytest.mark.db
def test_active_user_endpoint(client: TestClient, clean_db: str) -> None:
    with session_scope() as s:
        uid = users.create_user(
            s,
            email="planner@innova.example",
            display_name="P",
            role=Role.PLANNER,
            password=PASSWORD,
            actor="test",
        ).id
    assert client.get(f"/auth/users/{uid}").status_code == 401
    ok = client.get(f"/auth/users/{uid}", headers=HEADERS)
    assert ok.status_code == 200 and ok.json()["role"] == "planner"
    with session_scope() as s:
        s.execute(text("UPDATE users SET is_active=false WHERE id=:i"), {"i": uid})
    assert client.get(f"/auth/users/{uid}", headers=HEADERS).status_code == 404
    assert client.get("/auth/users/999999", headers=HEADERS).status_code == 404


def test_non_ascii_token_is_rejected_not_500(client: TestClient) -> None:
    resp = client.post(
        "/auth/verify",
        json={"email": "a@b.example", "password": "x"},
        headers={"X-Internal-Token": "tök".encode("latin-1")},
    )  # type: ignore[dict-item]
    assert resp.status_code == 401


class TestAttemptLimiter:
    def test_per_key_limit_and_release(self) -> None:
        lim = auth_api.AttemptLimiter(per_key=2, global_max=100, window_s=60)
        assert lim.try_acquire("a") and lim.try_acquire("a")
        assert not lim.try_acquire("a")
        assert lim.try_acquire("b")
        lim.release("a")
        assert lim.try_acquire("a")

    def test_global_limit_stops_spraying(self) -> None:
        lim = auth_api.AttemptLimiter(per_key=5, global_max=3, window_s=60)
        assert [lim.try_acquire(f"user{i}") for i in range(4)] == [True, True, True, False]

    def test_window_expires(self) -> None:
        now = [100.0]
        lim = auth_api.AttemptLimiter(per_key=1, global_max=1, window_s=60, clock=lambda: now[0])
        assert lim.try_acquire("k")
        now[0] += 60  # still inside the window (strictly older entries expire)
        assert not lim.try_acquire("k")
        now[0] += 0.5
        assert lim.try_acquire("k")

    def test_tracked_keys_are_bounded(self) -> None:
        lim = auth_api.AttemptLimiter(per_key=1, global_max=1000, window_s=60, max_keys=3)
        for i in range(10):
            assert lim.try_acquire(f"k{i}")
        assert len(lim._by_key) <= 3


@pytest.mark.db
def test_google_user_needs_the_internal_token(client: TestClient, clean_db: str) -> None:
    body = {"email": "planner@innova.example"}
    assert client.post("/auth/verify-google-user", json=body).status_code == 401
    wrong = {"X-Internal-Token": "wrong"}
    assert client.post("/auth/verify-google-user", json=body, headers=wrong).status_code == 401


@pytest.mark.db
@pytest.mark.parametrize(
    ("sent", "active", "expected"),
    [
        ("planner@innova.example", True, 200),  # the admin created this account
        ("Planner@Innova.Example ", True, 200),  # any case, surrounding spaces
        ("planner@innova.example", False, 401),  # deactivated
        ("ghost@innova.example", True, 401),  # no account: never created on the fly
    ],
)
def test_google_user_maps_only_active_accounts(
    client: TestClient, clean_db: str, sent: str, active: bool, expected: int
) -> None:
    with session_scope() as s:
        uid = users.create_user(
            s,
            email="planner@innova.example",
            display_name="P",
            role=Role.PLANNER,
            password=PASSWORD,
            actor="test",
        ).id
        if not active:
            s.execute(text("UPDATE users SET is_active=false WHERE id=:i"), {"i": uid})

    def rows(action: str) -> list[AuditLog]:
        with session_scope() as s:
            return list(s.scalars(select(AuditLog).where(AuditLog.action == action)).all())

    seen = {x.id for x in rows("user.login") + rows("user.login_failed")}
    r = client.post("/auth/verify-google-user", headers=HEADERS, json={"email": sent})
    assert r.status_code == expected
    logins = [x for x in rows("user.login") if x.id not in seen]
    failures = [x for x in rows("user.login_failed") if x.id not in seen]
    with session_scope() as s:
        emails = s.scalars(text("SELECT email FROM users")).all()
    assert emails == ["planner@innova.example"]  # nothing was ever created
    if expected == 200:
        assert r.json()["id"] == uid and r.json()["role"] == "planner"
        assert [(x.entity_id, x.details) for x in logins] == [(str(uid), {"method": "google"})]
    else:
        assert r.json() == {"detail": "invalid credentials"}  # same answer as a wrong password
        assert logins == [] and len(failures) == 1
        assert all("ghost" not in str(x.details) for x in failures)
