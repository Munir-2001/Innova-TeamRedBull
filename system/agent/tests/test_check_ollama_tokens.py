"""The Ollama token-count check (review of #46, follow-up 6), against fake Ollama behaviours."""

import json
from typing import Any

import pytest

from tests.test_step_docs import _load

check = _load("check_ollama_tokens")
NUM_CTX = 6144


class FakeOllama:
    """Counts 1 token per 4 chars. `cut_report`: a prompt over num_ctx is counted at its cut
    length; `cache`: an identical second call counts only the user message; `silent`: no
    counts at all."""

    def __init__(self, *, cut_report: bool = False, cache: bool = False, silent: bool = False):
        self.cut_report, self.cache, self.silent = cut_report, cache, silent
        self.last_tokens: tuple[int, int] | None = None
        self.previous: tuple[str, str] | None = None

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        tokens = (len(system) + len(user)) // 4
        if self.cache and self.previous == (system, user):
            tokens = len(user) // 4  # the system prefix came from the cache
        if self.cut_report:
            tokens = min(tokens, NUM_CTX - 500)
        self.previous = (system, user)
        self.last_tokens = None if self.silent else (tokens, 30)
        lines = user.count("\n") + 1
        return json.dumps({"first_line": 1, "last_line": lines})


@pytest.mark.parametrize(
    ("ollama", "cache_stable", "cut", "fires", "trusted"),
    [
        (FakeOllama(), True, False, True, True),
        (FakeOllama(cache=True), False, False, True, False),
        (FakeOllama(cut_report=True), True, True, False, False),
        (FakeOllama(silent=True), None, None, None, False),
    ],
)
def test_the_check_tells_when_ctx_full_can_be_trusted(
    ollama: FakeOllama,
    cache_stable: bool | None,
    cut: bool | None,
    fires: bool | None,
    trusted: bool,
) -> None:
    report = check.run_check(ollama, NUM_CTX)
    assert report.cache_stable is cache_stable
    assert report.reports_cut_length is cut
    assert report.ctx_full_fires is fires
    assert report.trusted is trusted
    lines = check.render(report)
    assert lines[-1].startswith("verdict: ctx_full can" + ("" if trusted else " NOT"))


def test_the_long_prompt_is_about_one_and_a_half_windows() -> None:
    report = check.run_check(FakeOllama(), NUM_CTX)
    assert 1.4 * NUM_CTX <= (report.long.prompt_tokens or 0) <= 1.6 * NUM_CTX
    assert report.long.last_line == report.long_lines


def test_the_filler_is_invented_text_only() -> None:
    text = check.filler(3)
    assert text.splitlines()[0].startswith("Riga 0001: articolo di prova")
    assert not any(ch == "@" for ch in text) and "N0" not in text
