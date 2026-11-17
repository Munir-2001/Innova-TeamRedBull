"""Check once that Ollama's token counts can be trusted for `ctx_full` (`make check-ollama-tokens`).

The nightly stores, per email, `prompt_tokens` = Ollama's `prompt_eval_count` and `ctx_full` =
prompt + answer tokens reached `num_ctx` (steps/s02_delay_event/extract.py). Two things can make
those numbers lie (review of #46, follow-up 6):

1. **Prompt cache.** With `keep_alive`, Ollama may reuse the evaluated prefix of the previous
   call and report only the tokens it evaluated again: the same prompt twice would then give a
   smaller count the second time.
2. **Cut prompt.** When a prompt is longer than `num_ctx`, Ollama cuts it without an error. If
   it then reports the cut length, prompt + answer can stay under `num_ctx` and `ctx_full` never
   fires: exactly the case it is there for.

The check sends **invented text only** (numbered filler lines, no codes, no data) through the
same `OllamaProvider.extract_json` call the nightly uses: a short prompt twice (cache), then a
prompt of ~1.5 x `num_ctx` (cut). It prints counts and a verdict, and exits 1 when `ctx_full`
cannot be trusted. The model is asked for the first and last line numbers it saw, to show which
end Ollama cut.

Run it on the machine that runs the extraction, **only when the GPU is free**, with the
extraction's model and window (6,144 body only, 16,384 with PDFs):

    uv run python scripts/check_ollama_tokens.py --model qwen2.5:14b --num-ctx 6144
    uv run python scripts/check_ollama_tokens.py --model qwen2.5:14b --num-ctx 16384
"""

import argparse
import json
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from steps.shared.llm.provider import NUM_CTX_BODY, OllamaProvider

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"first_line": {"type": "integer"}, "last_line": {"type": "integer"}},
    "required": ["first_line", "last_line"],
}
SYSTEM = (
    "Check run {nonce}. The user message is numbered filler lines 'Riga NNNN: ...'. "
    "Answer with the number of the first and of the last line you can see."
)
SHORT_LINES = 40
LONG_FACTOR = 1.5  # the long prompt is this many times num_ctx, by the short prompt's chars/token
CUT_TOLERANCE = 0.9  # a count under 90% of the expected length means Ollama reports the cut prompt


class TokenCounter(Protocol):
    last_tokens: tuple[int, int] | None

    def extract_json(
        self, system: str, user: str, schema: dict[str, Any], timeout_s: float
    ) -> str: ...


def filler(n_lines: int) -> str:
    """Invented, numbered lines in the extraction's language mix: no codes, no names."""
    return "\n".join(
        f"Riga {i:04d}: articolo di prova, quantità {i % 90 + 10} pezzi, "
        f"consegna prevista settimana {i % 52 + 1}, nessuna variazione."
        for i in range(1, n_lines + 1)
    )


@dataclass(frozen=True)
class Call:
    chars: int
    prompt_tokens: int | None
    answer_tokens: int | None
    first_line: int | None
    last_line: int | None


@dataclass(frozen=True)
class Report:
    num_ctx: int
    cold: Call
    warm: Call
    long: Call
    long_lines: int
    expected_long_tokens: int | None

    @property
    def cache_stable(self) -> bool | None:
        """The same prompt twice gives the same prompt count (no cache under-count)."""
        if self.cold.prompt_tokens is None or self.warm.prompt_tokens is None:
            return None
        return self.cold.prompt_tokens == self.warm.prompt_tokens

    @property
    def reports_cut_length(self) -> bool | None:
        """On the long prompt, Ollama's count is the cut length, not the full prompt."""
        if self.long.prompt_tokens is None or self.expected_long_tokens is None:
            return None
        return self.long.prompt_tokens < CUT_TOLERANCE * self.expected_long_tokens

    @property
    def ctx_full_fires(self) -> bool | None:
        """The nightly's own rule on the long prompt: prompt + answer >= num_ctx."""
        if self.long.prompt_tokens is None:
            return None
        return self.long.prompt_tokens + (self.long.answer_tokens or 0) >= self.num_ctx

    @property
    def trusted(self) -> bool:
        return self.cache_stable is True and self.ctx_full_fires is True


def _call(provider: TokenCounter, system: str, user: str, timeout_s: float) -> Call:
    raw = provider.extract_json(system, user, SCHEMA, timeout_s)
    tokens = provider.last_tokens
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = {}
    first, last = answer.get("first_line"), answer.get("last_line")
    return Call(
        chars=len(system) + len(user),
        prompt_tokens=tokens[0] if tokens else None,
        answer_tokens=tokens[1] if tokens else None,
        first_line=first if isinstance(first, int) else None,
        last_line=last if isinstance(last, int) else None,
    )


def run_check(provider: TokenCounter, num_ctx: int, timeout_s: float = 600.0) -> Report:
    """Short prompt twice (same text: the cache case), then ~1.5 x num_ctx (the cut case)."""
    short_system = SYSTEM.format(nonce=uuid.uuid4().hex)  # a new prefix: the first call is cold
    short = filler(SHORT_LINES)
    cold = _call(provider, short_system, short, timeout_s)
    warm = _call(provider, short_system, short, timeout_s)
    per_line = (cold.prompt_tokens or 0) / SHORT_LINES
    long_lines = int(LONG_FACTOR * num_ctx / per_line) + 1 if per_line else SHORT_LINES * 20
    long_system = SYSTEM.format(nonce=uuid.uuid4().hex)
    long = _call(provider, long_system, filler(long_lines), timeout_s)
    expected = None
    if cold.prompt_tokens:
        expected = round(cold.prompt_tokens * long.chars / cold.chars)
    return Report(num_ctx, cold, warm, long, long_lines, expected)


def render(report: Report) -> list[str]:
    """Counts and verdicts only (the prompt is invented, but the habit is the same)."""

    def yes_no(value: bool | None) -> str:
        return "unknown (Ollama sent no prompt_eval_count)" if value is None else str(value)

    c, w, lg = report.cold, report.warm, report.long
    return [
        f"num_ctx: {report.num_ctx}",
        f"short prompt: {c.chars} chars, prompt_tokens cold {c.prompt_tokens}, "
        f"warm {w.prompt_tokens}",
        f"cache: same count both times: {yes_no(report.cache_stable)}",
        f"long prompt: {lg.chars} chars, {report.long_lines} lines, expected ~"
        f"{report.expected_long_tokens} tokens, Ollama counted {lg.prompt_tokens} "
        f"+ {lg.answer_tokens} answer",
        f"long prompt: model saw lines {lg.first_line}..{lg.last_line} of {report.long_lines}",
        f"cut: Ollama reports the cut length: {yes_no(report.reports_cut_length)}",
        f"ctx_full fires on the long prompt: {yes_no(report.ctx_full_fires)}",
        "verdict: "
        + (
            "ctx_full can be trusted"
            if report.trusted
            else "ctx_full can NOT be trusted: record it in decisions.md, flag by prompt_chars"
        ),
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--url", default="http://localhost:11434")
    parser.add_argument("--model", default="qwen2.5:14b")
    parser.add_argument("--num-ctx", type=int, default=NUM_CTX_BODY)
    parser.add_argument("--timeout", type=float, default=600.0)
    args = parser.parse_args(argv)
    provider = OllamaProvider(args.url, args.model, args.timeout, num_ctx=args.num_ctx)
    report = run_check(provider, args.num_ctx, args.timeout)
    print("\n".join(render(report)))
    return 0 if report.trusted else 1


if __name__ == "__main__":
    sys.exit(main())
