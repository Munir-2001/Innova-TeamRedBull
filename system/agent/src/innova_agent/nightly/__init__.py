"""Nightly jobs (`docs/reference/nightly.md`): contract export, LLM extraction of new emails, risk
scoring.

Ports of silver's three nightly steps (`docs/silver/2026-10-30/pipeline/`), run by
`innova-agent nightly --config nightly.yaml`. The jobs only READ the source views and the
mailbox; they write a new contract package and swap the `current` symlink when every step passed.
"""
