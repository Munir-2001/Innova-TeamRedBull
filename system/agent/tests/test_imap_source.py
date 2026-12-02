"""The IMAP mail source (steps/s01_email_in/sources.py `ImapSource`): read-only by construction
(EXAMINE, BODY.PEEK[], never a write command), new messages by UID with the state kept on disk,
the UIDVALIDITY fallback, the per-poll cap, reason codes that never carry the password or the
account, the CLI, and one run of the listener on it. A fake server stands in for imaplib; every
address is example.test; no network."""

import imaplib
import json
import logging
import ssl
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from innova_agent import cli
from innova_agent.fixtures.chain_world import ChainConfig
from innova_agent.fixtures.chain_writer import write_contract
from innova_agent.listener.config import ListenerConfig
from innova_agent.listener.service import Listener
from innova_agent.llm.scripted import ScriptedExtractor
from steps.s01_email_in.sources import ImapConfig, ImapSource, SourceError, imap_date
from tests.conftest import _clear_caches
from tests.nightly_helpers import (
    OWN_DOMAIN,
    FakeMail,
    at,
    line,
    mail_bytes,
    open_po_line,
    reading,
)

DAY = date(2025, 6, 18)
USER = "acquisti@example.test"
PASSWORD = "abcd efgh ijkl mnop"  # noqa: S105 - an invented app password
WRITE_COMMANDS = {"SELECT", "STORE", "COPY", "MOVE", "EXPUNGE", "CLOSE", "APPEND", "DELETE"}


class FakeServer:
    """One mailbox: uid -> (internal day, raw). Every command the client sends is recorded."""

    def __init__(self, uidvalidity: str = "100") -> None:
        self.mails: dict[int, tuple[date, bytes]] = {}
        self.uidvalidity = uidvalidity
        self.commands: list[tuple[str, ...]] = []
        self.password = PASSWORD
        self.folders = {"INBOX", '"[Gmail]/All Mail"'}
        self.drop_next = 0  # connections to drop on their next command
        self.logins = 0

    def add(self, uid: int, day: date, n: int) -> None:
        mail = FakeMail(f"<m{n}@supplier.example.test>", "x@supplier.example.test", f"s{n}", "b",
                        at(day))  # fmt: skip
        self.mails[uid] = (day, mail_bytes(mail))

    def connect(
        self, host: str, port: int, ssl_context: Any = None, timeout: float | None = None
    ) -> "FakeConn":
        self.ssl_context = ssl_context
        self.commands.append(("CONNECT", host, str(port)))
        return FakeConn(self)


class FakeConn:
    def __init__(self, server: FakeServer) -> None:
        self.s = server
        self._uidvalidity: str | None = None

    def _check(self) -> None:
        if self.s.drop_next > 0:
            self.s.drop_next -= 1
            raise imaplib.IMAP4.abort("socket error: EOF")

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        self.s.commands.append(("LOGIN", user))
        if password != self.s.password:
            # a real server's text can echo the account: the source must not pass it on
            raise imaplib.IMAP4.error(f"[AUTHENTICATIONFAILED] Invalid credentials {user}")
        self.s.logins += 1
        return "OK", [b"logged in"]

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        self._check()
        self.s.commands.append(("EXAMINE" if readonly else "SELECT", mailbox))
        if mailbox not in self.s.folders:
            return "NO", [b"no such folder"]
        self._uidvalidity = self.s.uidvalidity
        return "OK", [str(len(self.s.mails)).encode()]

    def response(self, code: str) -> tuple[str, list[bytes | None]]:
        return code, [self._uidvalidity.encode() if self._uidvalidity else None]

    def uid(self, command: str, *args: str) -> tuple[str, list[Any]]:
        self._check()
        self.s.commands.append(("UID", command, *args))
        if command == "SEARCH":
            if args[0] == "SINCE":
                day = _parse_imap_date(args[1])
                uids = [u for u, (d, _) in self.s.mails.items() if d >= day]
            else:  # UID n:*
                low = int(args[1].split(":")[0])
                uids = [u for u in self.s.mails if u >= low]
                if not uids and self.s.mails:
                    uids = [max(self.s.mails)]  # RFC 3501: n:* always matches the highest UID
            return "OK", [" ".join(str(u) for u in sorted(uids)).encode()]
        if command == "FETCH":
            out: list[Any] = []
            for k, u in enumerate(args[0].split(","), start=1):
                raw = self.s.mails[int(u)][1]
                out += [(f"{k} (UID {u} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
            return "OK", out
        raise AssertionError(f"unexpected UID {command}")

    def logout(self) -> tuple[str, list[bytes]]:
        self.s.commands.append(("LOGOUT",))
        return "BYE", [b""]

    # write commands exist on imaplib's client: the source must never call them
    def store(self, *a: Any) -> None:
        self.s.commands.append(("STORE",))

    def copy(self, *a: Any) -> None:
        self.s.commands.append(("COPY",))

    def expunge(self) -> None:
        self.s.commands.append(("EXPUNGE",))

    def close(self) -> None:
        self.s.commands.append(("CLOSE",))


def _parse_imap_date(text: str) -> date:
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    d, m, y = text.split("-")
    return date(int(y), months.index(m) + 1, int(d))


def _source(server: FakeServer, tmp_path: Path, **kw: Any) -> ImapSource:
    cfg = ImapConfig(user=USER, host="imap.example.test", **kw.pop("cfg", {}))
    return ImapSource(
        cfg,
        kw.pop("password", PASSWORD),
        since=kw.pop("since", DAY),
        state_path=tmp_path / "imap_state.json",
        connect=server.connect,
        today=kw.pop("today", lambda: DAY),
        **kw,
    )


def _uids(mails: list[Any]) -> list[int]:
    return sorted(int(m.ref.split(":")[1]) for m in mails)


# ---- read-only ----------------------------------------------------------------------------------
def test_the_source_only_examines_searches_and_peeks(tmp_path: Path) -> None:
    server = FakeServer()
    for uid, d in ((1, DAY - timedelta(days=3)), (2, DAY), (3, DAY)):
        server.add(uid, d, uid)
    source = _source(server, tmp_path)
    assert _uids(source.poll()) == [2, 3]
    server.add(4, DAY, 4)
    assert _uids(source.poll()) == [4]
    source.close()
    sent = {c[0] if c[0] != "UID" else f"UID {c[1]}" for c in server.commands}
    assert sent == {"CONNECT", "LOGIN", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT"}
    assert not WRITE_COMMANDS & {c[0] for c in server.commands}
    fetches = [c for c in server.commands if c[:2] == ("UID", "FETCH")]
    assert fetches and all(c[3] == "(BODY.PEEK[])" for c in fetches)  # never sets \Seen
    assert server.logins == 1  # one connection kept between polls


def test_a_write_command_never_leaves_the_source(tmp_path: Path) -> None:
    server = FakeServer()
    source = _source(server, tmp_path)
    conn = server.connect("imap.example.test", 993)
    for command in ("STORE", "COPY", "MOVE", "EXPUNGE"):
        with pytest.raises(SourceError, match="imap_command_refused"):
            source._uid(conn, command, "1", "+FLAGS", "(\\Seen)")
    assert not any(c[0] == "UID" for c in server.commands)


# ---- what is new --------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("first", "then", "expected_search"),
    [
        # first poll by day, then by UID; `n:*` answering an old UID offers nothing again
        ([1, 2], [], ("UID", "SEARCH", "UID", "3:*")),
        ([1, 2], [3], ("UID", "SEARCH", "UID", "3:*")),
    ],
)
def test_first_poll_by_day_then_by_uid(
    tmp_path: Path, first: list[int], then: list[int], expected_search: tuple[str, ...]
) -> None:
    server = FakeServer()
    for uid in first:
        server.add(uid, DAY, uid)
    source = _source(server, tmp_path)
    assert _uids(source.poll()) == first
    assert ("UID", "SEARCH", "SINCE", imap_date(DAY)) in server.commands
    for uid in then:
        server.add(uid, DAY, uid)
    assert _uids(source.poll()) == then
    assert server.commands[-2 if then else -1] == expected_search


def test_a_restart_goes_on_by_uid_and_since_forces_a_backfill(tmp_path: Path) -> None:
    server = FakeServer()
    for uid in (1, 2):
        server.add(uid, DAY, uid)
    first = _source(server, tmp_path)
    assert _uids(first.poll()) == [1, 2]
    first.close()
    state = json.loads((tmp_path / "imap_state.json").read_text())
    assert state["last_uid"] == 2 and state["uidvalidity"] == "100"
    assert USER not in json.dumps(state)  # the mailbox is kept as a hash only

    server.add(3, DAY, 3)
    again = _source(server, tmp_path)  # a new process: the state file says where it stopped
    assert _uids(again.poll()) == [3]
    backfill = _source(server, tmp_path, force_since=True)  # the CLI's --since
    assert _uids(backfill.poll()) == [1, 2, 3]


def test_another_mailbox_in_the_settings_starts_again_from_since(tmp_path: Path) -> None:
    server = FakeServer()
    server.add(1, DAY, 1)
    assert _uids(_source(server, tmp_path).poll()) == [1]
    other = _source(server, tmp_path, cfg={"folder": '"[Gmail]/All Mail"'})
    assert _uids(other.poll()) == [1]


def test_a_new_uidvalidity_searches_by_day_again(tmp_path: Path) -> None:
    server = FakeServer()
    server.add(7, DAY, 1)
    source = _source(server, tmp_path)
    assert _uids(source.poll()) == [7]
    server.uidvalidity = "200"  # the server renumbered the folder
    server.mails = {1: server.mails[7], 2: (DAY + timedelta(days=1), server.mails[7][1])}
    source._today = lambda: DAY + timedelta(days=1)
    assert _uids(source.poll()) == [1, 2]  # offered again: the listener's store skips the known
    assert server.commands[-2][:3] == ("UID", "SEARCH", "SINCE")
    assert source.uidvalidity == "200" and source.last_uid == 2


def test_an_empty_folder_never_falls_back_to_uid_one(tmp_path: Path) -> None:
    server = FakeServer()
    server.add(1, DAY - timedelta(days=30), 1)  # old mail, before `since`
    source = _source(server, tmp_path)
    assert source.poll() == []
    assert source.poll() == []  # still by day: `1:*` would offer the whole folder
    assert not any(c[:3] == ("UID", "SEARCH", "UID") for c in server.commands)


@pytest.mark.parametrize(
    ("cap", "batches"), [(2, [[1, 2], [3, 4], [5], []]), (10, [[1, 2, 3, 4, 5], []])]
)
def test_at_most_max_per_poll_messages_per_poll(
    tmp_path: Path, cap: int, batches: list[list[int]]
) -> None:
    server = FakeServer()
    for uid in range(1, 6):
        server.add(uid, DAY, uid)
    source = _source(server, tmp_path, cfg={"max_per_poll": cap})
    assert [_uids(source.poll()) for _ in batches] == batches


def test_a_folder_name_with_a_space_is_quoted(tmp_path: Path) -> None:
    server = FakeServer()
    server.add(1, DAY, 1)
    source = _source(server, tmp_path, cfg={"folder": "[Gmail]/All Mail"})
    assert _uids(source.poll()) == [1]
    assert ("EXAMINE", '"[Gmail]/All Mail"') in server.commands


# ---- errors -------------------------------------------------------------------------------------
def test_a_wrong_password_is_a_reason_code_without_the_password_or_the_account(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    server = FakeServer()
    source = _source(server, tmp_path, password="wrong-app-password")
    with pytest.raises(SourceError) as err:
        source.poll()
    assert str(err.value) == "imap: imap_auth_failed"
    assert err.value.__cause__ is None and err.value.__suppress_context__
    for text in (str(err.value), repr(source), caplog.text):
        assert "wrong-app-password" not in text and USER not in text
    assert ("LOGOUT",) in server.commands


@pytest.mark.parametrize(
    ("folders", "drops", "code"),
    [
        ({"Archive"}, 0, "imap_folder_not_found"),
        ({"INBOX"}, 2, "imap_connection_lost"),  # dropped, opened again, dropped again
    ],
)
def test_reason_codes(tmp_path: Path, folders: set[str], drops: int, code: str) -> None:
    server = FakeServer()
    server.folders = folders
    server.drop_next = drops
    with pytest.raises(SourceError, match=code):
        _source(server, tmp_path).poll()


def test_a_dropped_connection_is_opened_again_once(tmp_path: Path) -> None:
    server = FakeServer()
    server.add(1, DAY, 1)
    source = _source(server, tmp_path)
    assert _uids(source.poll()) == [1]
    server.add(2, DAY, 2)
    server.drop_next = 1  # the server closed the idle connection
    assert _uids(source.poll()) == [2]
    assert server.logins == 2


def test_a_server_that_cannot_be_reached(tmp_path: Path) -> None:
    def refuse(host: str, port: int, timeout: float | None = None) -> Any:
        raise OSError("connection refused")

    source = ImapSource(ImapConfig(user=USER), PASSWORD, since=DAY, connect=refuse)
    with pytest.raises(SourceError, match="imap_connect_failed"):
        source.poll()


@pytest.mark.parametrize(
    ("day", "text"), [(date(2026, 12, 2), "02-Dec-2026"), (date(2025, 1, 31), "31-Jan-2025")]
)
def test_imap_dates_use_english_months(day: date, text: str) -> None:
    assert imap_date(day) == text


# ---- the CLI ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "argv",
    [
        ["listen", "--source", "imap"],
        ["listen"],  # LISTENER_SOURCE=imap: what the Windows service runs
    ],
)
def test_the_cli_refuses_imap_without_a_login(
    argv: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    silver: None,
) -> None:
    monkeypatch.setenv("LISTENER_SOURCE", "imap")
    monkeypatch.setenv("IMAP_USER", "")
    monkeypatch.setenv("IMAP_PASSWORD", "")
    _clear_caches()
    code = cli.main([*argv, "--root", str(tmp_path / "root"), "--once", "--triage-only"])
    assert code == 2
    assert "imap_not_configured" in capsys.readouterr().err


def test_the_cli_reads_the_mailbox_and_keeps_the_password_out_of_its_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    silver: None,
) -> None:
    server = FakeServer()
    server.add(1, DAY, 1)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", server.connect)
    monkeypatch.setenv("IMAP_USER", USER)
    monkeypatch.setenv("IMAP_PASSWORD", PASSWORD)
    _clear_caches()
    root = tmp_path / "root"
    code = cli.main(["listen", "--source", "imap", "--root", str(root), "--once", "--triage-only",
                     "--since", DAY.isoformat()])  # fmt: skip
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert json.loads(captured.out)["outcome_done"] == 1
    for text in (captured.out, captured.err):
        assert PASSWORD not in text and USER not in text
    assert (root / "imap_state.json").is_file()
    assert ("LOGOUT",) in server.commands  # the CLI closes the connection
    assert server.ssl_context.verify_mode == ssl.CERT_REQUIRED  # the real CLI path verifies TLS


# ---- the listener on IMAP -----------------------------------------------------------------------
def test_the_listener_reads_a_delay_and_another_mail_from_imap(
    tmp_path_factory: pytest.TempPathFactory, tmp_path: Path
) -> None:
    package = tmp_path_factory.mktemp("imap-package")
    write_contract(ChainConfig(), package)
    po = open_po_line(package, DAY)
    server = FakeServer()
    delay = FakeMail("<delay-1@supplier.example.test>", "ufficio@supplier.example.test",
                     f"Ritardo consegna ordine {po.n}",
                     f"Ordine {po.n}: la consegna slitta, nuova data di consegna 10/07/2025",
                     at(DAY))  # fmt: skip
    other = FakeMail("<news-1@vendor.example.test>", "news@vendor.example.test",
                     "Newsletter di giugno", "Le novita del mese", at(DAY))  # fmt: skip
    server.mails = {1: (DAY, mail_bytes(delay)), 2: (DAY, mail_bytes(other))}
    steps = [reading(lines=[line(order_number=po.n, item_code=po.item, quantity=po.qty,
                                 new_date="2025-07-10")])]  # fmt: skip
    cfg = ListenerConfig(root=tmp_path / "root", own_domains=(OWN_DOMAIN,), settle_s=0.0)
    with Listener(
        cfg,
        package,
        synthetic=True,
        extractor=ScriptedExtractor(steps),
        provider_kind="fake",
        sleep=lambda s: None,
    ) as listener:
        first = dict(listener.run(_source(server, tmp_path), once=True))
        again = dict(listener.run(_source(server, tmp_path, force_since=True), once=True))
    assert first["outcome_done"] == 2
    assert first["kind_delay"] == 1 and first["kind_other"] == 1
    # offered twice (a backfill): still one item each
    assert again["outcome_done"] == 2 and again["outcome_already_done"] == 2
    assert not WRITE_COMMANDS & {c[0] for c in server.commands}


def test_the_default_connection_verifies_the_server_certificate(monkeypatch):
    """imaplib's own default context skips the certificate check; ours must not."""
    import contextlib
    import imaplib
    import ssl

    from steps.s01_email_in import sources

    seen = {}

    def fake_ssl(host, port, ssl_context=None, timeout=None):
        seen["ctx"] = ssl_context
        raise OSError("no network in tests")

    monkeypatch.setattr(imaplib, "IMAP4_SSL", fake_ssl)
    with contextlib.suppress(OSError):
        sources._imap_ssl_verified("imap.example.com", 993, timeout=5)
    ctx = seen["ctx"]
    assert ctx is not None
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True
