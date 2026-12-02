"""Connections API (admin): write-only secrets, the audit trail, the ERP test and export, and the
Gmail consent end to end against a mocked Google (no network). Synthetic values only."""

import base64
import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from innova_agent import cli, users
from innova_agent.api import connections as connections_api
from innova_agent.api.main import create_app
from innova_agent.connections import export_job
from innova_agent.connections import gmail as oauth
from innova_agent.db import session_scope
from innova_agent.models import AuditLog, Connection, ConnectionOAuthState, Role
from tests.conftest import TEST_TOKEN, _clear_caches

pytestmark = pytest.mark.db

TOKEN = {"X-Internal-Token": TEST_TOKEN}
PASSWORD = "long enough password"
REDIRECT = "http://localhost:3100/api/connections/gmail/callback"
BASE = "/ui/admin/connections"


class Google:
    """Google's token, revoke and profile endpoints, recording what they were sent."""

    def __init__(self) -> None:
        self.token_forms: list[dict[str, str]] = []
        self.revoked: list[str] = []
        self.scope = oauth.SCOPE

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if request.url.path == "/token":
            self.token_forms.append(form)
            return httpx.Response(
                200,
                json={
                    "access_token": "access-1",
                    "refresh_token": "refresh-secret-1",
                    "expires_in": 3600,
                    "scope": self.scope,
                },
            )
        if request.url.path == "/revoke":
            self.revoked.append(form["token"])
            return httpx.Response(200, json={})
        if request.url.path.endswith("/profile"):
            assert request.headers["Authorization"] == "Bearer access-1"
            return httpx.Response(
                200, json={"emailAddress": "acquisti@innova.example", "historyId": "42"}
            )
        return httpx.Response(404)


@pytest.fixture
def google() -> Google:
    return Google()


@pytest.fixture
def key() -> str:
    return Fernet.generate_key().decode()


@pytest.fixture
def client(
    clean_db: str, monkeypatch: pytest.MonkeyPatch, google: Google, key: str, tmp_path: Path
) -> Iterator[TestClient]:
    monkeypatch.setenv("CONNECTIONS_KEY", key)
    monkeypatch.setenv("ERP_EXPORT_ROOT", str(tmp_path))
    _clear_caches()
    with session_scope() as s:
        _START["audit"] = int(s.scalar(text("SELECT coalesce(max(id), 0) FROM audit_log")) or 0)
    app = create_app()

    def mocked() -> Iterator[httpx.Client]:
        with httpx.Client(transport=httpx.MockTransport(google.handler)) as http:
            yield http

    app.dependency_overrides[connections_api.google_http] = mocked
    yield TestClient(app)


def _user(role: Role, name: str) -> int:
    with session_scope() as s:
        return users.create_user(
            s, email=f"{name}@t.example", display_name=name, role=role, password=PASSWORD, actor="t"
        ).id


def _as(uid: int) -> dict[str, str]:
    return {**TOKEN, "X-User-Id": str(uid)}


_START: dict[str, int] = {}


def _audit() -> list[dict[str, Any]]:
    """This test's connection rows (the audit log is append-only: older tests' rows stay)."""
    with session_scope() as s:
        rows = s.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "connection", AuditLog.id > _START["audit"])
            .order_by(AuditLog.id)
        )
        return [{"action": r.action, "details": r.details, "actor": r.actor} for r in rows]


def _erp_body(**kw: Any) -> dict[str, Any]:
    url = make_url(os.environ["TEST_DATABASE_URL"])
    return {
        "engine": "postgresql",
        "host": url.host,
        "port": url.port,
        "database": url.database,
        "username": url.username,
        "output_dir": "erp",
        **kw,
    }


def test_only_an_admin_reaches_the_connections(client: TestClient) -> None:
    planner = _user(Role.PLANNER, "planner")
    assert client.get(BASE, headers=TOKEN).status_code == 401
    assert client.get(BASE, headers=_as(planner)).status_code == 403
    assert client.put(f"{BASE}/erp", headers=_as(planner), json={}).status_code == 403
    assert client.get(BASE).status_code == 401  # no internal token


def test_without_a_key_nothing_is_saved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CONNECTIONS_KEY", "")
    _clear_caches()
    admin = _user(Role.ADMIN, "admin")
    view = client.get(BASE, headers=_as(admin)).json()
    assert view["configured"] is False and view["erp"]["status"] == "not_configured"
    answer = client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(password="pw"))
    assert answer.status_code == 409 and answer.json()["detail"] == "not_configured"
    with session_scope() as s:
        assert s.scalar(select(Connection)) is None


def test_the_erp_password_is_write_only_encrypted_and_never_audited(
    client: TestClient, key: str
) -> None:
    admin = _user(Role.ADMIN, "admin")
    password = make_url(os.environ["TEST_DATABASE_URL"]).password
    saved = client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(password=password))
    assert saved.status_code == 200
    body = saved.json()
    assert body["password_saved"] is True and body["status"] == "saved"
    assert password not in saved.text and "password" not in {
        k for k in body if k != "password_saved"
    }

    with session_scope() as s:
        row = s.get(Connection, "erp_db")
        assert row is not None and row.secret is not None
        assert password.encode() not in row.secret
        assert "password" not in row.config
    # the settings again without a password keep the saved one
    # port 9: nothing listens, so the probe fails on any machine (port=None would fall back to
    # 5432, where a local test database may well answer)
    again = client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(tls=False, port=9))
    assert again.json()["password_saved"] is True

    probe = client.post(f"{BASE}/erp/test", headers=_as(admin)).json()
    assert probe == {
        "ok": False,
        "error_class": probe["error_class"],
        "tested_at": probe["tested_at"],
    }
    assert probe["error_class"]
    client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body())
    ok = client.post(f"{BASE}/erp/test", headers=_as(admin)).json()
    assert ok["ok"] is True and ok["error_class"] is None

    audit = _audit()
    assert [a["action"] for a in audit].count("connection.save") == 3
    assert [a["action"] for a in audit].count("connection.test") == 2
    dumped = json.dumps(audit)
    assert (
        password not in dumped and str(make_url(os.environ["TEST_DATABASE_URL"]).host) not in dumped
    )
    assert audit[0]["details"]["secret_changed"] == ["password"]
    assert audit[0]["actor"] == f"user:{admin}"


def test_bad_erp_settings_are_refused(client: TestClient) -> None:
    admin = _user(Role.ADMIN, "admin")
    bad = client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(host="a b; drop"))
    assert bad.status_code == 422
    extra = client.put(f"{BASE}/erp", headers=_as(admin), json={**_erp_body(), "url": "x"})
    assert extra.status_code == 422


def test_export_now_runs_in_the_background_and_reports_unmapped_tables(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the repo map is complete: a map whose movement table is not known yet stops the job
    repo = export_job.DEFAULT_MAP
    unmapped = tmp_path / "map.yaml"
    unmapped.write_text(
        repo.read_text("utf-8").replace("table: innova.movmag", "todo: not known yet"), "utf-8"
    )
    monkeypatch.setenv("ERP_EXPORT_MAP", str(unmapped))
    _clear_caches()
    admin = _user(Role.ADMIN, "admin")
    assert client.post(f"{BASE}/erp/export", headers=_as(admin)).status_code == 404
    client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(password="pw"))
    queued = client.post(f"{BASE}/erp/export", headers=_as(admin))
    assert queued.status_code == 200 and queued.json()["status"] == "queued"
    last = client.get(BASE, headers=_as(admin)).json()["erp"]["last_export"]
    assert last["status"] == "failed" and last["outcome"] == "unmapped"
    assert "po_lines" in last["unmapped"] and last["counts"] == {}
    erp = client.get(BASE, headers=_as(admin)).json()["erp"]
    assert erp["export_enabled"] is True and "po_lines" in erp["unmapped"]
    actions = [a["action"] for a in _audit()]
    assert "connection.export_queued" in actions and "connection.export" in actions


def test_a_second_export_waits_for_the_running_one(client: TestClient) -> None:
    admin = _user(Role.ADMIN, "admin")
    client.put(f"{BASE}/erp", headers=_as(admin), json=_erp_body(password="pw"))
    with session_scope() as s:
        s.execute(
            text("INSERT INTO jobs (kind, params, status) VALUES ('erp_export', '{}', 'running')")
        )
    busy = client.post(f"{BASE}/erp/export", headers=_as(admin))
    assert busy.status_code == 409 and busy.json()["detail"] == "busy"


def _gmail_settings(client: TestClient, admin: int) -> None:
    saved = client.put(
        f"{BASE}/gmail",
        headers=_as(admin),
        json={"client_id": "1234-abc.apps.googleusercontent.com", "redirect_uri": REDIRECT,
              "client_secret": "client-secret-1"},
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert saved.json()["client_secret_saved"] is True and "client-secret-1" not in saved.text


def test_gmail_consent_connects_with_pkce_and_stores_the_refresh_token_encrypted(
    client: TestClient, google: Google
) -> None:
    admin = _user(Role.ADMIN, "admin")
    _gmail_settings(client, admin)
    start = client.post(f"{BASE}/gmail/start", headers=_as(admin)).json()
    query = {k: v[0] for k, v in parse_qs(urlparse(start["auth_url"]).query).items()}
    assert query["scope"] == oauth.SCOPE and query["state"] == start["state"]
    assert query["redirect_uri"] == REDIRECT
    with session_scope() as s:
        pending = s.scalar(select(ConnectionOAuthState))
        assert pending is not None and pending.state_hash != start["state"]

    done = client.post(
        f"{BASE}/gmail/callback", headers=_as(admin), json={"state": start["state"], "code": "c-1"}
    )
    assert done.status_code == 200, done.text
    view = done.json()
    assert view["connected"] is True and view["account"] == "acquisti@innova.example"
    assert view["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    # PKCE: the verifier sent to Google matches the challenge of the consent URL
    verifier = google.token_forms[0]["code_verifier"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert digest.decode() == query["code_challenge"]
    assert google.token_forms[0]["redirect_uri"] == REDIRECT
    with session_scope() as s:
        row = s.get(Connection, "gmail")
        assert row is not None and row.secret is not None
        assert b"refresh-secret-1" not in row.secret and b"client-secret-1" not in row.secret
        assert s.scalar(select(ConnectionOAuthState)) is None  # single use
        assert row.config["history_id"] == "42"
    dumped = json.dumps(_audit())
    assert (
        "acquisti" not in dumped
        and "refresh-secret" not in dumped
        and "client-secret" not in dumped
    )

    # the same state again: refused
    again = client.post(
        f"{BASE}/gmail/callback", headers=_as(admin), json={"state": start["state"], "code": "c-2"}
    )
    assert again.status_code == 422 and again.json()["detail"] == "state_unknown"

    gone = client.post(f"{BASE}/gmail/disconnect", headers=_as(admin)).json()
    assert gone["connected"] is False and gone["account"] is None
    assert google.revoked == ["refresh-secret-1"]
    assert gone["client_secret_saved"] is True  # the OAuth client stays, only the grant goes


def test_a_state_started_by_another_admin_is_refused(client: TestClient) -> None:
    first, second = _user(Role.ADMIN, "first"), _user(Role.ADMIN, "second")
    _gmail_settings(client, first)
    state = client.post(f"{BASE}/gmail/start", headers=_as(first)).json()["state"]
    stolen = client.post(
        f"{BASE}/gmail/callback", headers=_as(second), json={"state": state, "code": "c"}
    )
    assert stolen.status_code == 422 and stolen.json()["detail"] == "state_other_user"
    # and it is used up
    retry = client.post(
        f"{BASE}/gmail/callback", headers=_as(first), json={"state": state, "code": "c"}
    )
    assert retry.json()["detail"] == "state_unknown"
    errors = [a for a in _audit() if a["action"] == "connection.connect"]
    assert errors and errors[0]["details"]["outcome"] == "error"


def test_an_expired_state_is_refused(client: TestClient) -> None:
    admin = _user(Role.ADMIN, "admin")
    _gmail_settings(client, admin)
    state = client.post(f"{BASE}/gmail/start", headers=_as(admin)).json()["state"]
    with session_scope() as s:
        s.execute(
            text("UPDATE connection_oauth_state SET expires_at = now() - interval '1 minute'")
        )
    late = client.post(
        f"{BASE}/gmail/callback", headers=_as(admin), json={"state": state, "code": "c"}
    )
    assert late.json()["detail"] == "state_expired"


def test_a_broader_grant_is_refused_and_revoked(client: TestClient, google: Google) -> None:
    admin = _user(Role.ADMIN, "admin")
    _gmail_settings(client, admin)
    google.scope = f"{oauth.SCOPE} https://www.googleapis.com/auth/gmail.send"
    state = client.post(f"{BASE}/gmail/start", headers=_as(admin)).json()["state"]
    refused = client.post(
        f"{BASE}/gmail/callback", headers=_as(admin), json={"state": state, "code": "c"}
    )
    assert refused.status_code == 422 and refused.json()["detail"] == "scope_mismatch"
    assert google.revoked == ["refresh-secret-1"]
    assert client.get(BASE, headers=_as(admin)).json()["gmail"]["connected"] is False


def test_consent_needs_the_client_settings(client: TestClient) -> None:
    admin = _user(Role.ADMIN, "admin")
    missing = client.post(f"{BASE}/gmail/start", headers=_as(admin))
    assert missing.status_code == 409 and missing.json()["detail"] == "settings_missing"
    bad = client.put(
        f"{BASE}/gmail",
        headers=_as(admin),
        json={"client_id": "x", "redirect_uri": "http://evil.example/other"},
    )
    assert bad.status_code == 422


def test_listen_from_gmail_is_refused_until_connected(
    client: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str], silver: None
) -> None:
    code = cli.main(["listen", "--source", "gmail", "--root", str(tmp_path / "root"), "--once",
                     "--triage-only"])  # fmt: skip
    assert code == 2
    assert "not_connected" in capsys.readouterr().err


def test_the_connections_cli_reports_states_and_refuses_without_a_connection(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["connections", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["erp_db"]["status"] == "not_configured" and status["last_export"] is None
    assert cli.main(["connections", "export"]) == 2
    assert "no_connection" in capsys.readouterr().err
    assert cli.main(["connections", "export", "--if-due"]) == 0
    assert json.loads(capsys.readouterr().out) == {"due": False}
