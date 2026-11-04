"""Keyword router (docs/reference/agent-plan.md §4 flow 3 fallback): question -> kind, and the
language.

Rules are tried tier by tier, so a specific phrase wins over a generic word: "what if" beats
"which customers", and "why ... if ..." stays a "why" (bare "if"/"se" only counts after "why").
Matching is case- and accent-insensitive on whole words.
"""

import re
from typing import Literal

from innova_agent.assistant.text import normalise

Kind = Literal["why", "what_if", "customers", "unknown"]
Language = Literal["it", "en"]

_TIERS: tuple[tuple[Kind, tuple[str, ...]], ...] = (
    (
        "what_if",
        (
            "what if",
            "what happens if",
            "what would happen",
            "suppose",
            "if it arrives",
            "if half",
            "if the supplier",
            "e se",
            "cosa succede",
            "cosa succederebbe",
            "se arriva",
            "se arrivano",
            "se il fornitore",
        ),
    ),
    (
        "customers",
        (
            "which customers",
            "which customer",
            "who",
            "quali clienti",
            "quale cliente",
            "chi",
            "late customers",
            "customer lines",
        ),
    ),
    ("why", ("why", "perche", "motivo", "reason", "how come", "come mai", "explain", "spiega")),
    ("what_if", ("if", "se")),
    ("customers", ("customers", "customer", "clienti", "cliente")),
)

_ITALIAN = frozenset(
    {
        "perche",
        "motivo",
        "cosa",
        "succede",
        "succederebbe",
        "quali",
        "quale",
        "clienti",
        "cliente",
        "chi",
        "se",
        "arriva",
        "arrivano",
        "meta",
        "pezzi",
        "pezzo",
        "ritardo",
        "urgenza",
        "questo",
        "questa",
        "il",
        "lo",
        "la",
        "gli",
        "le",
        "di",
        "del",
        "della",
        "che",
        "sono",
        "oggi",
        "domani",
        "come",
        "mai",
        "spiega",
        "fornitore",
        "e",
        "consegna",
    }
    | {
        "gennaio",
        "febbraio",
        "marzo",
        "aprile",
        "maggio",
        "giugno",
        "luglio",
        "agosto",
        "settembre",
        "ottobre",
        "novembre",
        "dicembre",
    }
    | {"lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica"}
)
_ENGLISH = frozenset(
    {
        "why",
        "what",
        "which",
        "who",
        "the",
        "if",
        "is",
        "are",
        "it",
        "customers",
        "customer",
        "arrives",
        "half",
        "late",
        "this",
        "happens",
        "urgency",
        "pcs",
        "pieces",
        "on",
        "by",
    }
)
_WORD = re.compile(r"[a-z]+")


def _pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(r"\b" + r"\s+".join(map(re.escape, phrase.split())) + r"\b")


_COMPILED = tuple((kind, tuple(_pattern(p) for p in phrases)) for kind, phrases in _TIERS)


def classify(question: str) -> Kind:
    """The question's kind; `unknown` when no keyword matches."""
    text = normalise(question)
    for kind, patterns in _COMPILED:
        if any(p.search(text) for p in patterns):
            return kind
    return "unknown"


def language(question: str, default: Language = "en") -> Language:
    """`it` when the question has more Italian marker words than English ones, `en` when it has
    more English ones; a tie (ambiguous, e.g. no marker word) gives `default` (the UI language)."""
    words = _WORD.findall(normalise(question))
    italian = sum(w in _ITALIAN for w in words)
    english = sum(w in _ENGLISH for w in words)
    if italian == english:
        return default
    return "it" if italian > english else "en"
