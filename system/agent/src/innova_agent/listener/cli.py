"""`innova-agent listen`: run the mail listener (docs/reference/mail-listener.md §4).

    innova-agent listen --source folder --path INBOX_DIR --root LISTENER_ROOT [--once]
    innova-agent listen --source mbox --path FILE.mbox --since 2025-03-03 [--until D] [--batch N]
                        --root LISTENER_ROOT [--triage-only]
    innova-agent listen --source gmail --root LISTENER_ROOT [--since D] [--triage-only]
    innova-agent listen --source imap --root LISTENER_ROOT [--since D] [--triage-only]
    innova-agent listen --dead-letters --root LISTENER_ROOT

Without --source the source is LISTENER_SOURCE (the Windows service passes none). `imap` reads
IMAP_HOST / IMAP_PORT / IMAP_USER / IMAP_PASSWORD / IMAP_FOLDER, read-only (EXAMINE, BODY.PEEK);
its last UID is kept in `<root>/imap_state.json`.

DATA_DIR, the providers and the cloud guard come from the settings (`.env`), as for the API.
Refused (exit 2, nothing read): a package, folder, mbox or root the machine lock does not allow;
a cloud provider the guard refuses; the fake provider on real data (its empty readings would mark
real mail as read for good; use --triage-only); `imap` without IMAP_USER / IMAP_PASSWORD; `gmail`
before an admin connected the account in Settings. Mail from Gmail or IMAP always counts as real.
Prints counts only.
"""

import argparse
import json
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Any

from innova_agent import machine
from innova_agent.agents import factory
from innova_agent.config import get_settings
from innova_agent.listener.config import load_listener_config
from innova_agent.listener.service import Listener
from steps.s01_email_in.listener_store import ListenerStore
from steps.s01_email_in.sources import (
    FolderSource,
    ImapConfig,
    ImapSource,
    MailSource,
    MboxReplaySource,
    SourceError,
)
from steps.shared.contract import schema as cs
from steps.shared.llm.provider import FakeProvider
from steps.shared.stores.current import follow_pointer

log = logging.getLogger(__name__)


def add_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("listen", help="process each new email as it arrives (mail listener)")
    p.add_argument(
        "--source",
        choices=("folder", "mbox", "gmail", "imap"),
        default=None,
        help="where mail comes from (default: LISTENER_SOURCE, else folder)",
    )
    p.add_argument("--path", type=Path, help="the inbox folder (.eml files) or the .mbox file")
    p.add_argument("--root", type=Path, help="the listener's folder (else root: of --config)")
    p.add_argument("--config", type=Path, default=None, help="listener YAML (own_domains, ...)")
    p.add_argument("--once", action="store_true", help="one poll, then exit (mbox: to the end)")
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        default=None,
        help="mbox: first day; gmail / imap: read again from this day",
    )
    p.add_argument("--until", type=date.fromisoformat, default=None, help="mbox: day after last")
    p.add_argument("--batch", type=int, default=1, help="mbox: messages per poll")
    p.add_argument(
        "--triage-only", action="store_true", help="rules only: no LLM, no linking, no engine"
    )
    p.add_argument("--retry-dead", action="store_true", help="try dead letters again")
    p.add_argument("--dead-letters", action="store_true", help="list the dead letters and exit")
    p.set_defaults(func=run)


def _synthetic(data_dir: Path | None) -> bool:
    if data_dir is None:
        return False
    flag = machine.read_synthetic_flag(data_dir / cs.CONTRACT_DIR / "MANIFEST.json")
    return flag is True


def _source(args: argparse.Namespace, settle_s: float) -> MailSource:
    if args.source in ("folder", "mbox") and args.path is None:
        raise SourceError(f"--source {args.source} needs --path")
    if args.source == "folder":
        # --once processes what is in the folder now: nothing is being written by then
        return FolderSource(args.path, 0.0 if args.once else settle_s)
    if args.source == "mbox":
        if args.since is None:
            raise SourceError("--source mbox needs --since")
        return MboxReplaySource(args.path, args.since, args.until, args.batch)
    if args.source == "gmail":
        return _gmail_source(args.since)
    return _imap_source(args.since, args.root_resolved)


def _imap_source(since: date | None, root: Path) -> MailSource:
    """The mailbox of IMAP_USER, read with IMAP_PASSWORD (an app password for Gmail)."""
    settings = get_settings()
    password = settings.imap_password.get_secret_value()
    if not settings.imap_user or not password:
        raise SourceError("imap: imap_not_configured (set IMAP_USER and IMAP_PASSWORD in .env)")
    cfg = ImapConfig(
        user=settings.imap_user,
        host=settings.imap_host,
        port=settings.imap_port,
        folder=settings.imap_folder,
    )
    return ImapSource(
        cfg,
        password,
        since=since or date.today(),
        state_path=root / "imap_state.json",
        force_since=since is not None,
    )


def _gmail_source(since: date | None) -> MailSource:
    """The Gmail account an admin connected in Settings (OAuth, gmail.readonly). Each poll stores
    the new history id and the sync time on the connection (Settings shows 'last sync')."""
    from innova_agent.connections import crypto, gmail_link
    from innova_agent.connections import gmail as oauth
    from innova_agent.db import session_scope

    def on_sync(history_id: str) -> None:
        with session_scope() as session:
            gmail_link.record_sync(session, history_id)

    try:
        box = crypto.box_for(get_settings())
        with session_scope() as session:
            return gmail_link.source_for(
                session,
                box,
                oauth.http_client(),
                since=since,
                today=date.today(),
                on_sync=on_sync,
            )
    except (crypto.NotConfigured, crypto.SecretUnreadable) as exc:
        raise SourceError(f"gmail: {type(exc).__name__}") from None
    except gmail_link.ConsentRefused as exc:
        raise SourceError(
            f"gmail: {exc} (an admin connects it in Settings > Connections)"
        ) from None


def _print(counts: dict[str, Any]) -> None:
    print(json.dumps(dict(sorted(counts.items())), default=str))


def run(args: argparse.Namespace) -> int:
    try:
        cfg = load_listener_config(args.config, args.root)
    except (OSError, ValueError) as exc:  # names the setting, never a value
        print(f"listen refused: {type(exc).__name__}: config not usable", file=sys.stderr)
        return 2
    if args.dead_letters:
        with ListenerStore(cfg.root) as store:
            dead = store.dead_letters()
        _print({"dead_letters": len(dead), "keys": [d["arrival_key"] for d in dead]})
        return 0
    settings = get_settings()
    if args.source is None:
        args.source = settings.listener_source
    args.root_resolved = cfg.root
    # the listener keeps DATA_DIR itself (it may be the nightly's `current`) and follows it on
    # every poll; the checks here look at the package it points at today
    data_dir = None if args.triage_only else Path(settings.data_dir)
    if data_dir is not None:
        machine.ensure_package_allowed(follow_pointer(data_dir))  # MachineLockError -> exit 2
    # mail from a live mailbox (Gmail, IMAP) is real whatever the package says
    synthetic = args.source not in ("gmail", "imap") and _synthetic(
        follow_pointer(data_dir if data_dir is not None else Path(settings.data_dir))
    )
    for path, what in ((cfg.root, "listener root"), (args.path, "mailbox")):
        if path is not None:
            machine.ensure_allowed(synthetic, path.resolve(), what)
    repo = machine.repo_root()
    if not synthetic and repo is not None and cfg.root.resolve().is_relative_to(repo):
        print(
            "listen refused: the listener root of real mail lies inside the repo", file=sys.stderr
        )
        return 2
    try:
        source = _source(args, cfg.settle_s)
    except SourceError as exc:
        print(f"listen refused: {exc}", file=sys.stderr)
        return 2
    extractor = pdf = None
    kind = "none"
    if not args.triage_only:
        try:
            provider = factory.provider_for("intake", settings)
        except machine.CloudLockError as exc:  # names the agent and the setting only
            print(f"listen refused: {exc}", file=sys.stderr)
            return 2
        if isinstance(provider, FakeProvider) and not synthetic:
            print(
                "listen refused: the fake provider on real mail would store empty readings as "
                "read; set AGENT_INTAKE_PROVIDER (cloud guard) or use --triage-only",
                file=sys.stderr,
            )
            return 2
        extractor = provider
        pdf = provider if hasattr(provider, "extract_json_pdfs") else None
        kind = factory.provider_choice("intake", settings)
    with Listener(
        cfg,
        data_dir,
        synthetic=synthetic,
        extractor=extractor,
        pdf_extractor=pdf,
        provider_kind=kind,
        triage_only=args.triage_only,
    ) as listener:
        try:
            counts = listener.run(source, once=args.once, retry_dead=args.retry_dead)
        except SourceError as exc:
            print(f"listen refused: {exc}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            counts = listener.counts
        finally:
            if isinstance(source, ImapSource):
                source.close()
        _print({**counts, **{f"store_{k}": v for k, v in listener.store.counts().items()}})
    return 0
