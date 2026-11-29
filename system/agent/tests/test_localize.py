"""Display text in Italian and English for the agent's English strings (#12, presentation only).

Table-driven: every reason and trace template of the engine, singular and plural, plus the
pass-through of an unknown string. The machine values are never touched (the API tests check
that the detail minus `text` is byte-identical to the run's item)."""

import pytest

from innova_agent.api.localize import (
    Localized,
    demo_label_text,
    plural,
    reason_text,
    risk_reason_text,
    trace_text,
)
from steps.s09_proposal.proposal import (
    ACCEPT_REASON,
    ACCEPT_STOCK_REASON,
    CHASE_REASON,
    NO_DEMAND_REASON,
)

L = Localized


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        (
            NO_DEMAND_REASON,
            L(
                it="Nessun fabbisogno aperto per questo articolo nei prossimi 120 giorni.",
                en="No open demand for this item in the next 120 days.",
            ),
        ),
        (
            ACCEPT_REASON,
            L(
                it="Verifica indipendente dalla giacenza: altre forniture coprono ogni fabbisogno "
                "prima della nuova data.",
                en=ACCEPT_REASON,
            ),
        ),
        (
            ACCEPT_STOCK_REASON,
            L(
                it="La giacenza (nostra stima) e le altre forniture coprono ogni fabbisogno "
                "prima della nuova data.",
                en=ACCEPT_STOCK_REASON,
            ),
        ),
        (
            CHASE_REASON,
            L(
                it="La produzione slitterebbe, ma le date cliente reggono.",
                en="Production would be delayed, but customer dates still hold.",
            ),
        ),
        (
            "1 customer lines would ship late.",
            L(it="1 riga cliente andrebbe in ritardo.", en="1 customer line would ship late."),
        ),
        (
            "3 customer lines would ship late.",
            L(it="3 righe cliente andrebbero in ritardo.", en="3 customer lines would ship late."),
        ),
        (
            "1 needs before the new date; a partial delivery of 4 by 2025-07-02 "
            "would protect them.",
            L(
                it="1 fabbisogno prima della nuova data: una consegna parziale di 4 entro il "
                "02/07/2025 lo proteggerebbe.",
                en="1 need before the new date; a partial delivery of 4 by 02/07/2025 would "
                "protect it.",
            ),
        ),
        (
            "2 needs before the new date; a partial delivery of 1234.5 by 2025-07-02 would "
            "protect them.",
            L(
                it="2 fabbisogni prima della nuova data: una consegna parziale di 1.234,5 entro il "
                "02/07/2025 li proteggerebbe.",
                en="2 needs before the new date; a partial delivery of 1,234.5 by 02/07/2025 "
                "would protect them.",
            ),
        ),
        (
            "Something the engine never says.",
            L(it="Something the engine never says.", en="Something the engine never says."),
        ),
    ],
)
def test_reason_text(reason: str, expected: Localized) -> None:
    assert reason_text(reason) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "customer lines late: 1 -> High",
            L(it="1 riga cliente in ritardo → Alta", en="1 customer line late → High"),
        ),
        (
            "customer lines late: 7 -> High",
            L(it="7 righe cliente in ritardo → Alta", en="7 customer lines late → High"),
        ),
        (
            "production hit, customers hold: 1 demands -> Medium",
            L(
                it="produzione colpita, clienti nei tempi: 1 fabbisogno → Media",
                en="production hit, customers hold: 1 demand → Medium",
            ),
        ),
        (
            "supplier late share 0.62 >= 0.50 with 4 demands -> Medium",
            L(
                it="quota di ritardi del fornitore 62% ≥ 50% con 4 fabbisogni → Media",
                en="supplier late share 62% ≥ 50% with 4 demands → Medium",
            ),
        ),
        (
            "no demand hit -> Low",
            L(it="nessun fabbisogno colpito → Bassa", en="no demand hit → Low"),
        ),
        ("no demand -> Low", L(it="nessun fabbisogno → Bassa", en="no demand → Low")),
        (
            "stock unknown: worst case",
            L(it="giacenza sconosciuta: caso peggiore", en="stock unknown: worst case"),
        ),
        (
            "action from reference proposal: chase_and_reconfirm_customers",
            L(
                it="azione dalla proposta di riferimento: sollecita + riconferma",
                en="action from the reference proposal: chase + reconfirm",
            ),
        ),
        ("a new rule", L(it="a new rule", en="a new rule")),
    ],
)
def test_trace_text(line: str, expected: Localized) -> None:
    assert trace_text(line) == expected


def test_risk_reasons_are_words_and_unknown_names_pass_through() -> None:
    assert risk_reason_text("supplier_late_rate_180") == L(
        it="ritardi del fornitore (180 g)", en="supplier late rate (180 d)"
    )
    assert risk_reason_text("sup_open_overdue").it == "righe scadute del fornitore"
    assert risk_reason_text("brand_new_feature") == L(
        it="brand_new_feature", en="brand_new_feature"
    )


@pytest.mark.parametrize(
    ("role", "lines", "expected"),
    [
        (
            "announced",
            0,
            L(
                it="Annunciato dal fornitore: la nuova data, il suo impatto "
                "e una bozza da controllare",
                en="Announced by the supplier: the new date, its impact and a draft to check",
            ),
        ),
        (
            "predicted",
            0,
            L(
                it="Previsto in ritardo prima di ogni email (nostra stima)",
                en="Predicted late before any email (our estimate)",
            ),
        ),
        (
            "high_customer_impact",
            1,
            L(it="Alta: 1 riga cliente in ritardo", en="High: 1 customer line late"),
        ),
        (
            "high_customer_impact",
            7,
            L(it="Alta: 7 righe cliente in ritardo", en="High: 7 customer lines late"),
        ),
        (
            "accept",
            0,
            L(
                it="Nessun impatto rilevato: il ritardo non colpisce alcun fabbisogno "
                "(da monitorare)",
                en="No impact found: the delay hits no demand (keep monitoring)",
            ),
        ),
    ],
)
def test_demo_label_text(role: str, lines: int, expected: Localized) -> None:
    assert demo_label_text(role, lines) == expected


def test_plural_uses_the_one_form_only_for_exactly_one() -> None:
    forms = {"it": ("riga", "righe"), "en": ("line", "lines")}
    assert [plural(n, "it", forms) for n in (0, 1, 2)] == ["0 righe", "1 riga", "2 righe"]
    assert [plural(n, "en", forms) for n in (0, 1, 2)] == ["0 lines", "1 line", "2 lines"]
