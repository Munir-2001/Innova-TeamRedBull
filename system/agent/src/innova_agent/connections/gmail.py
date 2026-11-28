"""Google OAuth for the Gmail connection (authorization code + PKCE, plain httpx).

Scope: `gmail.readonly` only (read all mail, never send: no send / modify / compose scope, no
SMTP). `access_type=offline` + `prompt=consent` so Google returns a refresh token, which is stored
encrypted (crypto.py); the access token lives in memory only.

The `state` value is random, single use, short-lived and bound to the admin who started the
consent (table `connection_oauth_state`, keyed by its SHA-256); the web also binds it to the
browser with an http-only cookie. The PKCE verifier is stored encrypted next to it.

Errors carry a short code (`OAuthError.code`: Google's `error` field such as `invalid_grant`, or
our own: network, bad_answer, scope_mismatch, no_refresh_token), never a response body.
"""

import base64
import hashlib
import re
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from steps.s01_email_in.sources import GMAIL_READONLY_SCOPE

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_HOSTS = ("accounts.google.com", "oauth2.googleapis.com", "gmail.googleapis.com")
SCOPE = GMAIL_READONLY_SCOPE
STATE_TTL = timedelta(minutes=10)
TIMEOUT_S = 15.0
CALLBACK_PATH = "/api/connections/gmail/callback"  # the web route handler (system/web)
_CODE = re.compile(r"[^a-z0-9_]")


class OAuthError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(f"google oauth: {code}")
        self.code = code


def http_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_S)


def new_state() -> str:
    return secrets.token_urlsafe(32)


def state_hash(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def new_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]  # RFC 7636: 43-128 unreserved characters


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def consent_url(client_id: str, redirect_uri: str, state: str, verifier: str) -> str:
    return (
        AUTH_URL
        + "?"
        + urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
                "code_challenge": challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
    )


def _code_of(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        body = None
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, str) and error:
        return _CODE.sub("_", error.lower())[:40]
    return f"http_{response.status_code}"


def _post(http: httpx.Client, url: str, data: dict[str, str]) -> dict[str, Any]:
    try:
        response = http.post(url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise OAuthError("network") from None
    if response.status_code != 200:
        raise OAuthError(_code_of(response))
    try:
        body = response.json()
    except ValueError:
        raise OAuthError("bad_answer") from None
    if not isinstance(body, dict):
        raise OAuthError("bad_answer")
    return body


@dataclass(frozen=True)
class Tokens:
    access_token: str
    expires_in: int
    refresh_token: str | None
    scopes: tuple[str, ...]


def _tokens(body: dict[str, Any]) -> Tokens:
    access = body.get("access_token")
    if not isinstance(access, str) or not access:
        raise OAuthError("bad_answer")
    scopes = tuple(str(body.get("scope", SCOPE)).split())
    refresh = body.get("refresh_token")
    return Tokens(
        access_token=access,
        expires_in=int(body.get("expires_in", 3600)),
        refresh_token=refresh if isinstance(refresh, str) and refresh else None,
        scopes=scopes,
    )


def exchange_code(
    http: httpx.Client,
    *,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
    verifier: str,
) -> Tokens:
    """Trade the consent's code for tokens. Refused (and the token revoked) when Google granted
    anything but gmail.readonly, or gave no refresh token."""
    tokens = _tokens(
        _post(
            http,
            TOKEN_URL,
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
    )
    if set(tokens.scopes) != {SCOPE}:
        revoke(http, tokens.refresh_token or tokens.access_token)
        raise OAuthError("scope_mismatch")
    if tokens.refresh_token is None:
        revoke(http, tokens.access_token)
        raise OAuthError("no_refresh_token")
    return tokens


def refresh(
    http: httpx.Client, *, client_id: str, client_secret: str, refresh_token: str
) -> Tokens:
    return _tokens(
        _post(
            http,
            TOKEN_URL,
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
            },
        )
    )


def revoke(http: httpx.Client, token: str) -> None:
    """Revoke at Google (a refresh token revokes the whole grant). OAuthError on failure."""
    _post(http, REVOKE_URL, {"token": token})


class AccessTokens:
    """A fresh access token on demand, from the stored refresh token (memory only)."""

    def __init__(
        self,
        http: httpx.Client,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        clock: Any = time.monotonic,
    ) -> None:
        self._http = http
        self._client_id, self._client_secret = client_id, client_secret
        self._refresh_token = refresh_token
        self._clock = clock
        self._token: str | None = None
        self._expires = 0.0

    def __call__(self, force: bool = False) -> str:
        if force or self._token is None or self._clock() >= self._expires:
            tokens = refresh(
                self._http,
                client_id=self._client_id,
                client_secret=self._client_secret,
                refresh_token=self._refresh_token,
            )
            self._token = tokens.access_token
            self._expires = self._clock() + max(tokens.expires_in - 60, 0)
        return self._token
