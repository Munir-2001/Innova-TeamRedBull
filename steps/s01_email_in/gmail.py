# Step 1 · Email in: the Gmail mailbox (REST API, read-only) as a mail source for the listener.
# Input -> output: the connected Gmail account -> raw RFC 822 messages, one batch per poll.
# Called by: s01_email_in/sources.py (GmailSource), innova_agent/listener/cli.py (--source gmail).
"""Gmail REST calls of the mail source (plain httpx, no Google client library).

Scope `gmail.readonly` only: list message ids, read the history since a history id, fetch one
message as raw RFC 822 (attachments, PDFs included, are inside the raw message, so the listener's
parser and attachment reader work unchanged). Nothing is ever sent, modified, labelled or
deleted: there is no call here that could.

The access token comes from `token()` (innova_agent.connections.gmail refreshes it with the stored
refresh token); a 401 asks for a fresh token once. Errors carry a short code (`GmailApiError.code`),
never a response body (it can quote a subject or an address).
"""

import base64
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import httpx

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TIMEOUT_S = 20.0
PAGE_SIZE = 100


class GmailApiError(RuntimeError):
    """A Gmail call failed. `code`: http_<status>, network, bad_answer, history_expired."""

    def __init__(self, code: str) -> None:
        super().__init__(f"gmail api: {code}")
        self.code = code


class GmailClient:
    def __init__(
        self,
        token: Callable[[bool], str],
        http: httpx.Client | None = None,
    ) -> None:
        """`token(force_refresh)` returns a valid access token."""
        self._token = token
        self._http = http or httpx.Client(timeout=TIMEOUT_S)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in (0, 1):
            headers = {"Authorization": f"Bearer {self._token(attempt == 1)}"}
            try:
                response = self._http.get(f"{API}{path}", params=params, headers=headers)
            except httpx.HTTPError:
                raise GmailApiError("network") from None
            if response.status_code == 401 and attempt == 0:
                continue
            if response.status_code == 404 and path == "/history":
                raise GmailApiError("history_expired")
            if response.status_code != 200:
                raise GmailApiError(f"http_{response.status_code}")
            try:
                body = response.json()
            except ValueError:
                raise GmailApiError("bad_answer") from None
            if not isinstance(body, dict):
                raise GmailApiError("bad_answer")
            return body
        raise GmailApiError("http_401")

    def profile(self) -> dict[str, Any]:
        """`emailAddress` and the current `historyId` of the connected mailbox."""
        return self._get("/profile")

    def message_ids_since(self, since: date, limit: int) -> list[str]:
        """Ids of the messages received on or after `since` (drafts, spam and trash left out),
        newest first, at most `limit`."""
        start = int(datetime.combine(since, datetime.min.time(), UTC).timestamp())
        params: dict[str, Any] = {"q": f"after:{start} -in:drafts", "maxResults": PAGE_SIZE}
        ids: list[str] = []
        while len(ids) < limit:
            page = self._get("/messages", params)
            ids.extend(str(m["id"]) for m in page.get("messages", []) if "id" in m)
            token = page.get("nextPageToken")
            if not token:
                break
            params = {**params, "pageToken": token}
        return ids[:limit]

    def added_since(self, history_id: str) -> tuple[list[str], str]:
        """Ids of the messages added since `history_id` (drafts left out), and the new history
        id. GmailApiError('history_expired') when Google no longer keeps that history."""
        params: dict[str, Any] = {
            "startHistoryId": history_id,
            "historyTypes": "messageAdded",
            "maxResults": PAGE_SIZE,
        }
        ids: list[str] = []
        latest = history_id
        while True:
            page = self._get("/history", params)
            latest = str(page.get("historyId", latest))
            for record in page.get("history", []):
                for added in record.get("messagesAdded", []):
                    message = added.get("message", {})
                    if "DRAFT" in message.get("labelIds", []) or "id" not in message:
                        continue
                    if message["id"] not in ids:
                        ids.append(str(message["id"]))
            token = page.get("nextPageToken")
            if not token:
                return ids, latest
            params = {**params, "pageToken": token}

    def raw(self, message_id: str) -> bytes:
        """The message as RFC 822 bytes (format=raw: base64url of the whole message)."""
        body = self._get(f"/messages/{message_id}", {"format": "raw"})
        data = body.get("raw")
        if not isinstance(data, str):
            raise GmailApiError("bad_answer")
        try:
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
        except ValueError:
            raise GmailApiError("bad_answer") from None
