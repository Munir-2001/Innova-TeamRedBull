"""Helpers of the nightly tests: an ERP-like source, a synthetic mbox and a tiny risk model.

Everything is synthetic: suppliers live on `example.test` domains, Innova on
`innova.example`, the PO lines and items come from the synthetic contract package.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import duckdb
import joblib
import numpy as np
import xgboost as xgb
from sklearn.isotonic import IsotonicRegression

from steps.s08_supplier_score.features import FEATURES, build_features
from steps.s08_supplier_score.score import ModelCard, encode
from steps.shared.contract import schema as cs
from steps.shared.llm.provider import FAKE_READING

OWN_DOMAIN = "innova.example"


def view_name(table: str) -> str:
    return f"V_ERP_{table.upper()}"


def build_erp_source(data_dir: Path, path: Path) -> Path:
    """A DuckDB file holding the package's tables behind ERP-looking views."""
    with duckdb.connect(str(path)) as con:
        for spec in cs.TABLES:
            parquet = data_dir / cs.CONTRACT_DIR / spec.file
            con.execute(
                f"CREATE TABLE src_{spec.name} AS SELECT * FROM read_parquet(?)", [str(parquet)]
            )
            con.execute(f"CREATE VIEW {view_name(spec.name)} AS SELECT * FROM src_{spec.name}")
    return path


def export_section(source: Path, *, skip: tuple[str, ...] = ()) -> dict[str, Any]:
    tables: dict[str, Any] = {
        spec.name: {"view": view_name(spec.name)} for spec in cs.TABLES if spec.name not in skip
    }
    if "po_lines" in tables:  # one table through a WITH statement, the rest through views
        tables["po_lines"] = {
            "sql": f"-- open and closed lines\nWITH p AS (SELECT * FROM {view_name('po_lines')}) "
            "SELECT * FROM p;"
        }
    return {"source": {"url": f"duckdb:///{source}"}, "synthetic": True, "tables": tables}


@dataclass(frozen=True)
class FakeMail:
    message_id: str
    sender: str
    subject: str
    body: str
    sent: datetime
    in_reply_to: str | None = None
    html: bool = False
    pdfs: tuple[tuple[str, bytes], ...] = ()  # (file name, PDF bytes) attachments
    forwarded_pdfs: tuple[tuple[str, bytes], ...] = ()  # PDFs inside an attached (forwarded) email


def mail_bytes(mail: FakeMail) -> bytes:
    msg = EmailMessage()
    if mail.message_id:
        msg["Message-ID"] = mail.message_id
    msg["From"] = mail.sender
    msg["To"] = f"acquisti@{OWN_DOMAIN}"
    msg["Subject"] = mail.subject
    if mail.sent:
        msg["Date"] = format_datetime(mail.sent)
    if mail.in_reply_to:
        msg["In-Reply-To"] = mail.in_reply_to
        msg["References"] = mail.in_reply_to
    if mail.html:
        msg.set_content(
            f"<html><body><p>{mail.body}</p><script>x()</script></body></html>", subtype="html"
        )
    else:
        msg.set_content(mail.body)
    for name, data in mail.pdfs:
        msg.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    if mail.forwarded_pdfs:
        inner = EmailMessage()
        inner["Subject"] = "forwarded"
        inner.set_content("the original email")
        for name, data in mail.forwarded_pdfs:
            inner.add_attachment(data, maintype="application", subtype="pdf", filename=name)
        msg.add_attachment(inner)  # message/rfc822
    return msg.as_bytes()


def make_pdf(pages: list[str]) -> bytes:
    """A minimal synthetic PDF with a text layer, one string per page (lines split on newlines),
    in Helvetica. Written by hand, so the tests need no PDF-writing library."""

    def esc(line: str) -> str:
        return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    n = len(pages)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [%s] /Count %d >>"
        % (b" ".join(b"%d 0 R" % (4 + 2 * k) for k in range(n)), n),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for k, text in enumerate(pages):
        shown = "".join(f"({esc(line)}) Tj T* " for line in text.splitlines())
        stream = f"BT /F1 7 Tf 9 TL 20 800 Td {shown}ET".encode("cp1252")
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 842] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2 * k)
        )
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def write_mbox(path: Path, mails: list[FakeMail]) -> Path:
    chunks = [
        b"From sender@example.test Mon Jun 16 09:00:00 2025\n" + mail_bytes(m) + b"\n"
        for m in mails
    ]
    path.write_bytes(b"".join(chunks))
    return path


def at(day: date, hour: int = 9) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


@dataclass(frozen=True)
class OpenLine:
    a: str
    s: str
    n: str
    r: str
    item: str
    qty: float
    d_original: date
    supplier: str


def open_po_line(data_dir: Path, sent: date) -> OpenLine:
    """One PO line open at `sent` (ordered at least a week before, not received yet).
    Own connection: a half-read result left on duckdb's default connection blocks later tests."""
    with duckdb.connect() as con:
        rows = con.execute(
            "SELECT a, s, n, r, item, qty, d_original, supplier FROM read_parquet(?) "
            "WHERE d_order <= ? AND (d_received IS NULL OR d_received >= ?) "
            "ORDER BY d_order, a, n, r LIMIT 1",
            [str(data_dir / cs.CONTRACT_DIR / cs.PO_LINES.file), sent - timedelta(days=7), sent],
        ).fetchall()
    assert rows
    return OpenLine(*rows[0])


def line(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "order_number": None,
        "item_code": None,
        "supplier_item_code": None,
        "quantity": None,
        "unit": None,
        "old_date": None,
        "new_date": None,
        "date_kind": "arrival",
        "qty_now": None,
        "date_now": None,
        "qty_later": None,
        "date_later": None,
    }
    return {**base, **fields}


def reading(
    event_type: str = "delay_notice", lines: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {
        **FAKE_READING,
        "event_type": event_type,
        "sender_role": "supplier",
        "affects_delivery": bool(lines),
        "reason_category": "production_capacity",
        "reason_summary": "Supplier moves the delivery.",
        "lines": lines or [],
        "confidence": "high",
    }


def by_subject(readings: dict[str, dict[str, Any]]) -> Callable[[str], str]:
    """A scripted step answering each prompt with the reading of its subject."""

    def answer(prompt: str) -> str:
        found = re.search(r"^Subject: (.*)$", prompt, re.M)
        subject = found.group(1) if found else ""
        return json.dumps(readings.get(subject, FAKE_READING))

    return answer


def train_card(
    data_dir: Path, folder: Path, *, regressor: bool = True, version: str | None = "risk_test_v1"
) -> Path:
    """Train a tiny classifier (+ isotonic, + optional regressor) on synthetic features."""
    folder.mkdir(parents=True, exist_ok=True)
    mondays = [date(2025, 2, 3) + timedelta(weeks=k) for k in range(16)]
    labels = dict(
        ((a, s, n, r), (late, days))
        for a, s, n, r, late, days in duckdb.execute(
            "SELECT a, s, n, r, date_diff('day', d_original, d_received) > 7, "
            "date_diff('day', d_original, d_received) FROM read_parquet(?) WHERE received",
            [str(data_dir / cs.CONTRACT_DIR / cs.PO_LINES.file)],
        ).fetchall()
    )
    rows = [build_features(data_dir, t, include_overdue=False, live=False) for t in mondays]
    groups = sorted({g for r in rows for g in r.table.column("supplier_group").to_pylist() if g})
    probe = ModelCard(
        booster=Path("b.json"),
        calibrator=Path("c.joblib"),
        features=list(FEATURES),
        categories={"supplier_group": groups},
    )
    x_parts, y_late, y_days = [], [], []
    for r in rows:
        keep = [i for i, k in enumerate(r.keys) if k in labels]
        x_parts.append(encode(r, probe)[keep])
        y_late += [float(labels[r.keys[i]][0]) for i in keep]
        y_days += [float(labels[r.keys[i]][1]) for i in keep]
    x = np.vstack(x_parts)
    types = ["c" if f == "supplier_group" else "q" for f in FEATURES]
    params = {"max_depth": 2, "eta": 0.3, "tree_method": "hist", "seed": 1, "nthread": 1}
    dm = xgb.DMatrix(
        x,
        label=np.array(y_late),
        feature_names=list(FEATURES),
        feature_types=types,
        enable_categorical=True,
    )
    booster = xgb.train({**params, "objective": "binary:logistic"}, dm, num_boost_round=8)
    booster.save_model(folder / "risk_booster.json")
    iso = IsotonicRegression(out_of_bounds="clip").fit(booster.predict(dm), np.array(y_late))
    joblib.dump(iso, folder / "risk_isotonic.joblib")
    card: dict[str, Any] = {
        "booster": "risk_booster.json",
        "calibrator": "risk_isotonic.joblib",
        "features": list(FEATURES),
        "categories": {"supplier_group": groups},
    }
    if version:
        card["model_version"] = version
    if regressor:
        dm.set_label(np.array(y_days))
        reg = xgb.train({**params, "objective": "reg:squarederror"}, dm, num_boost_round=8)
        reg.save_model(folder / "risk_slip.json")
        card["regressor"] = "risk_slip.json"
    for f in folder.iterdir():
        f.chmod(0o644)
    path = folder / "card.json"
    path.write_text(json.dumps(card), encoding="utf-8")
    path.chmod(0o644)
    return path
