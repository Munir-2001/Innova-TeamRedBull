"""The Gmail mail source and Google OAuth helpers, against a mocked Google (httpx.MockTransport).

No request leaves the machine: every Google endpoint is answered by `FakeGoogle`, and the
conftest guard fails any real call to a Google host. Messages are synthetic (`example.test`)."""

import base64
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from innova_agent.connections import gmail as oauth
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.listener.config import ListenerConfig
from innova_agent.listener.service import Listener
from innova_agent.llm.scripted import ScriptedExtractor
from steps.s01_email_in.gmail import GmailApiError, GmailClient
from steps.s01_email_in.sources import GmailSource, SourceError
from tests.conftest import RealGoogleCallError
from tests.nightly_helpers import OWN_DOMAIN, FakeMail, at, mail_bytes

DAY = date(2025, 6, 18)


def _mail(n: int, sent: date = DAY) -> bytes:
    return mail_bytes(
        FakeMail(
            message_id=f"<gmail-{n}@supplier.example.test>",
            sender="ufficio@supplier.example.test",
            subject=f"Conferma {n}",
            body="Testo di prova",
            sent=at(sent),
        )
    )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class FakeGoogle:
    """Google's OAuth and Gmail endpoints as the source and the OAuth helpers call them."""

    def __init__(self) -> None:
        self.messages: dict[str, bytes] = {}
        self.listed: list[str] = []  # ids messages.list returns (newest first)
        self.history: list[dict[str, Any]] = []
        self.history_id = "100"
        self.expired_history = False
        self.calls: list[httpx.Request] = []
        self.unauthorized_once = False
        self.access_tokens = 0
        self.token_answer: dict[str, Any] | None = None
        self.revoked: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = request.url
        if url.host == "oauth2.googleapis.com" and url.path == "/token":
            self.access_tokens += 1
            body = self.token_answer or {
                "access_token": f"access-{self.access_tokens}",
                "expires_in": 3600,
                "scope": oauth.SCOPE,
                "token_type": "Bearer",
            }
            return httpx.Response(200, json=body)
        if url.host == "oauth2.googleapis.com" and url.path == "/revoke":
            self.revoked.append(parse_qs(request.content.decode())["token"][0])
            return httpx.Response(200, json={})
        assert url.host == "gmail.googleapis.com"
        if self.unauthorized_once:
            self.unauthorized_once = False
            return httpx.Response(401, json={"error": {"code": 401}})
        path = url.path.removeprefix("/gmail/v1/users/me")
        if path == "/profile":
            return httpx.Response(
                200, json={"emailAddress": "acquisti@innova.example", "historyId": self.history_id}
            )
        if path == "/messages":
            return httpx.Response(200, json={"messages": [{"id": i} for i in self.listed]})
        if path == "/history":
            if self.expired_history:
                return httpx.Response(404, json={"error": {"code": 404}})
            return httpx.Response(200, json={"history": self.history, "historyId": self.history_id})
        if path.startswith("/messages/"):
            message_id = path.rsplit("/", 1)[1]
            assert url.params["format"] == "raw"
            return httpx.Response(
                200, json={"id": message_id, "raw": _b64(self.messages[message_id])}
            )
        return httpx.Response(404)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _source(google: FakeGoogle, **kw: Any) -> tuple[GmailSource, list[str]]:
    synced: list[str] = []
    tokens = oauth.AccessTokens(
        google.client(), client_id="cid", client_secret="secret", refresh_token="refresh"
    )
    source = GmailSource(
        GmailClient(tokens, google.client()), since=DAY, on_sync=synced.append, **kw
    )
    return source, synced


def test_first_poll_lists_since_the_day_then_follows_the_history() -> None:
    google = FakeGoogle()
    google.messages = {"m1": _mail(1, DAY), "m2": _mail(2, DAY + timedelta(days=1)), "m3": _mail(3)}
    google.listed = ["m2", "m1"]
    source, synced = _source(google)

    first = source.poll()
    assert [m.ref for m in first] == ["gmail:m1", "gmail:m2"]  # send order
    assert first[0].raw == google.messages["m1"]
    listing = next(c for c in google.calls if c.url.path.endswith("/messages"))
    assert "-in:drafts" in listing.url.params["q"] and "after:" in listing.url.params["q"]
    assert synced == ["100"]

    google.history_id = "105"
    google.history = [
        {"messagesAdded": [{"message": {"id": "m3", "labelIds": ["INBOX"]}}]},
        {"messagesAdded": [{"message": {"id": "d1", "labelIds": ["DRAFT"]}}]},
    ]
    second = source.poll()
    assert [m.ref for m in second] == ["gmail:m3"]  # the draft is left out
    history = [c for c in google.calls if c.url.path.endswith("/history")][-1]
    assert history.url.params["startHistoryId"] == "100"
    assert synced == ["100", "105"]
    assert not source.exhausted


def test_an_expired_history_lists_again_from_the_day() -> None:
    google = FakeGoogle()
    google.messages = {"m1": _mail(1)}
    google.listed = ["m1"]
    google.expired_history = True
    source, _ = _source(google, history_id="7")
    assert [m.ref for m in source.poll()] == ["gmail:m1"]
    assert source.history_id == "100"


def test_a_poll_is_capped_and_the_rest_waits() -> None:
    google = FakeGoogle()
    google.messages = {f"m{i}": _mail(i) for i in range(5)}
    google.listed = [f"m{i}" for i in range(5)]
    source, _ = _source(google, max_per_poll=2)
    assert len(source.poll()) == 2
    google.history = []
    assert len(source.poll()) == 2
    assert len(source.poll()) == 1


def test_a_401_refreshes_the_access_token_once() -> None:
    google = FakeGoogle()
    google.unauthorized_once = True
    source, _ = _source(google)
    source.poll()
    assert google.access_tokens == 2  # the first token, then a forced refresh after the 401


def test_errors_become_source_errors_with_a_code_only() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        return httpx.Response(500, text="Subject: something private")

    http = httpx.Client(transport=httpx.MockTransport(broken))
    tokens = oauth.AccessTokens(http, client_id="c", client_secret="s", refresh_token="r")
    source = GmailSource(GmailClient(tokens, http), since=DAY)
    with pytest.raises(SourceError) as err:
        source.poll()
    assert str(err.value) == "gmail: http_500"
    assert "private" not in str(err.value)

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(GmailApiError, match="network"):
        GmailClient(lambda _f: "t", httpx.Client(transport=httpx.MockTransport(offline))).profile()


def test_access_tokens_are_cached_until_they_expire() -> None:
    google = FakeGoogle()
    now = [0.0]
    tokens = oauth.AccessTokens(
        google.client(), client_id="c", client_secret="s", refresh_token="r", clock=lambda: now[0]
    )
    assert tokens() == "access-1"
    assert tokens() == "access-1"
    now[0] = 3600.0
    assert tokens() == "access-2"
    refresh = google.calls[0]
    form = parse_qs(refresh.content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["r"]


# ---- the consent ---------------------------------------------------------------------------
def test_the_consent_url_asks_for_gmail_readonly_only_with_pkce_and_offline_access() -> None:
    verifier = oauth.new_verifier()
    url = urlparse(oauth.consent_url("cid", "https://app.example/cb", "state-1", verifier))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.google.com"
    assert q["scope"] == "https://www.googleapis.com/auth/gmail.readonly"
    assert q["access_type"] == "offline" and q["prompt"] == "consent"
    assert q["code_challenge_method"] == "S256"
    assert q["code_challenge"] == oauth.challenge(verifier) != verifier
    assert q["state"] == "state-1" and q["response_type"] == "code"
    assert 43 <= len(verifier) <= 128
    assert oauth.state_hash("x") != oauth.state_hash("y")


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (
            {"access_token": "a", "refresh_token": "r", "scope": f"{oauth.SCOPE} openid"},
            "scope_mismatch",
        ),
        ({"access_token": "a", "scope": oauth.SCOPE}, "no_refresh_token"),
        ({"scope": oauth.SCOPE}, "bad_answer"),
    ],
)
def test_a_wrong_grant_is_refused_and_revoked(answer: dict[str, Any], code: str) -> None:
    google = FakeGoogle()
    google.token_answer = answer
    with pytest.raises(oauth.OAuthError) as err:
        oauth.exchange_code(
            google.client(),
            client_id="c",
            client_secret="s",
            redirect_uri="https://app.example/cb",
            code="code",
            verifier="v" * 50,
        )
    assert err.value.code == code
    if code != "bad_answer":
        assert google.revoked  # nothing broader than readonly is ever kept


def test_google_errors_keep_the_error_code_only() -> None:
    def deny(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "x@y"})

    http = httpx.Client(transport=httpx.MockTransport(deny))
    with pytest.raises(oauth.OAuthError) as err:
        oauth.refresh(http, client_id="c", client_secret="s", refresh_token="r")
    assert err.value.code == "invalid_grant"


def test_the_guard_stops_a_real_google_call() -> None:
    with httpx.Client() as client, pytest.raises(RealGoogleCallError):
        client.get("https://gmail.googleapis.com/gmail/v1/users/me/profile")
    with httpx.Client() as client, pytest.raises(RealGoogleCallError):
        client.post(oauth.TOKEN_URL, data={})


# ---- the listener on the Gmail source ---------------------------------------------------------
def test_the_listener_stores_gmail_messages_once(tmp_path: Path) -> None:
    package = tmp_path / "package"
    write_contract(ChainConfig(), package)
    google = FakeGoogle()
    google.messages = {"m1": _mail(1), "m2": _mail(2)}
    google.listed = ["m2", "m1"]
    source, _ = _source(google)
    cfg = ListenerConfig(root=tmp_path / "root", own_domains=(OWN_DOMAIN,), settle_s=0.0)
    with Listener(
        cfg,
        package,
        synthetic=True,
        extractor=ScriptedExtractor([]),
        provider_kind="fake",
        triage_only=True,
        sleep=lambda _s: None,
    ) as listener:
        counts = dict(listener.run(source, once=True))  # the listener's counts accumulate
        google.history = [{"messagesAdded": [{"message": {"id": "m1", "labelIds": ["INBOX"]}}]}]
        again = dict(listener.run(source, once=True))  # Gmail offers m1 again: a no-op
        stored = listener.store.counts()
    assert sum(v for k, v in counts.items() if k.startswith("outcome_")) == 2
    assert again.get("outcome_already_done", 0) - counts.get("outcome_already_done", 0) == 1
    assert json.dumps(stored)  # counts only
