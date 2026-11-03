"""Thread context of a sent follow-up: the last 5 emails up to and including it."""

from datetime import datetime

from fastapi.testclient import TestClient

from tests import test_ui_api as base
from tests.test_ui_api import get

data_dir = base.data_dir  # same synthetic DATA_DIR fixture as the UI API tests
client = base.client


def test_sent_followups_show_the_emails_before_them(client: TestClient) -> None:
    sent = get(client, "/followups", status="sent")["items"]
    assert sent
    for followup in sent:
        timeline = get(client, f"/lines/{followup['line']['key']}")["timeline"]
        emails = sorted(
            (datetime.fromisoformat(t["at"]), t["email_id"])
            for t in timeline
            if t["kind"] in ("email_in", "email_out")
        )
        own_id = int(followup["id"].removeprefix("sent:"))
        own_at = next(at for at, email_id in emails if email_id == own_id)
        expected = [email_id for at, email_id in emails if at <= own_at][-5:]
        assert [t["email_id"] for t in followup["thread"]] == expected
