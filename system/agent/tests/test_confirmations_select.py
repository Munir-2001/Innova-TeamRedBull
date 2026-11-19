"""select_pdfs: which PDFs of an email go to the model (synthetic file names and text)."""

import pytest

from steps.confirmations.read import select_pdfs
from steps.s01_email_in.attachments import PdfText

NEUTRAL = "Ordine 8901 riga 1 N999001A 60 pz"


def _pdf(name: str, status: str = "ok", text: str = NEUTRAL, origin: str = "own") -> PdfText:
    return PdfText(name, 2, status, text if status == "ok" else "", origin)  # type: ignore[arg-type]


def _data(*pdfs: PdfText) -> dict[str, bytes]:
    return {p.filename: f"%PDF {p.filename}".encode() for p in pdfs}


@pytest.mark.parametrize(
    ("pdfs", "expected"),
    [
        ([_pdf("a.pdf"), _pdf("b.pdf", origin="forwarded")], ["a.pdf"]),
        ([_pdf("a.pdf"), _pdf("big.pdf", status="too_many_pages")], ["a.pdf"]),
        ([_pdf("a.pdf"), _pdf("broken.pdf", status="error")], ["a.pdf"]),
        ([_pdf("scan.pdf", status="unreadable")], ["scan.pdf"]),
        ([_pdf("disegno_1.pdf"), _pdf("a.pdf")], ["a.pdf"]),
        ([_pdf("listino.pdf")], []),
        # relevance 3 (confirmation) before 2 (other) before 0 (scan), then message order
        (
            [
                _pdf("scan.pdf", status="unreadable"),
                _pdf("b.pdf"),
                _pdf("conferma_ordine.pdf"),
                _pdf("c.pdf"),
            ],
            ["conferma_ordine.pdf", "b.pdf", "c.pdf"],
        ),
        ([], []),
    ],
)
def test_select_pdfs(pdfs: list[PdfText], expected: list[str]) -> None:
    chosen = select_pdfs(pdfs, _data(*pdfs))
    assert [name for name, _ in chosen] == expected
    assert all(data == f"%PDF {name}".encode() for name, data in chosen)


def test_max_pdfs() -> None:
    pdfs = [_pdf(f"{i}.pdf") for i in range(5)]
    assert [n for n, _ in select_pdfs(pdfs, _data(*pdfs), max_pdfs=2)] == ["0.pdf", "1.pdf"]
    assert len(select_pdfs(pdfs, _data(*pdfs))) == 3


def test_pdf_without_bytes_is_skipped() -> None:
    pdfs = [_pdf("a.pdf"), _pdf("b.pdf")]
    assert [n for n, _ in select_pdfs(pdfs, {"b.pdf": b"%PDF"})] == ["b.pdf"]
