"""Invented suppliers, items and email snippets (Italian / English).

Supplier accounts follow the ERP format from the data dictionary (8 digits, group = first 4).
Names live only in the optional reference file; emails use anonymised FORNITORE_xxxx senders,
like the real mailbox export. No real companies or people.
"""

from dataclasses import dataclass

INNOVA_ADDRESS = "acquisti@redacted.invalid"
INTERMEDIARY_ACCOUNT = "19013047"  # agent/forwarder: mails about other suppliers' POs


@dataclass(frozen=True)
class SupplierProfile:
    account: str
    name: str
    language: str  # "it" | "en"  (1901 domestic -> it, 1902/1906 -> en)
    late_rate: float  # probability a line ends up late
    confirm_rate: float  # probability the supplier confirms without a reminder
    confirm_lag_days: int  # typical working days to confirm
    reply_rate: float  # probability the supplier answers a reminder
    is_intermediary: bool = False
    via_agent: bool = False  # inbound mail usually arrives through the intermediary

    @property
    def group(self) -> str:
        return self.account[:4]

    @property
    def tag(self) -> str:
        return f"FORNITORE_{self.account[-4:]}"


# (name, account). 19010412 and 19020412 share the last 4 digits on purpose (dictionary §2).
_SUPPLIER_SEEDS: tuple[tuple[str, str], ...] = (
    ("Alfa Componenti Termici S.r.l.", "19011374"),
    ("Brenta Valvole S.p.A.", "19010218"),
    ("Cervino Scambiatori S.r.l.", "19010412"),
    ("Dolomia Cablaggi S.n.c.", "19011120"),
    ("Etna Lamiere S.r.l.", "19010877"),
    ("Furlo Guarnizioni S.r.l.", "19011563"),
    ("Garda Elettronica S.p.A.", "19010095"),
    ("Isarco Ventilazione S.r.l.", "19011901"),
    ("Lario Tubi Rame S.p.A.", "19010640"),
    ("Monviso Plastiche S.r.l.", "19011288"),
    ("Nera Imballaggi S.r.l.", "19010733"),
    ("Orta Sensori S.r.l.", "19011452"),
    ("Piave Trasmissioni S.r.l.", "19010956"),
    ("Northbridge Compressors Ltd", "19020412"),
    ("Kestrel Fan Systems GmbH", "19020157"),
    ("Halvorsen Controls AS", "19020389"),
    ("Tamsin Refrigerants B.V.", "19020744"),
    ("Vireo Electronics Co., Ltd.", "19020623"),
    ("Quarry Lane Fasteners Ltd", "19060031"),
    ("Agenzia Trevi Rappresentanze S.r.l.", INTERMEDIARY_ACCOUNT),
)

ITEM_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("CMP", "Compressore scroll", "PZ"),
    ("VLV", "Valvola di espansione elettronica", "PZ"),
    ("SCB", "Scambiatore a piastre", "PZ"),
    ("CBL", "Cablaggio quadro elettrico", "PZ"),
    ("LAM", "Pannello lamiera verniciata", "PZ"),
    ("GSK", "Guarnizione EPDM", "PZ"),
    ("PCB", "Scheda elettronica controllo", "PZ"),
    ("FAN", "Ventilatore assiale EC", "PZ"),
    ("TUB", "Tubo rame ricotto", "M"),
    ("PLS", "Copertura in ABS", "PZ"),
    ("IMB", "Imballo in cartone", "PZ"),
    ("SNS", "Sonda di temperatura NTC", "PZ"),
    ("GAS", "Refrigerante R290", "KG"),
    ("VIT", "Viteria inox kit", "KIT"),
)

# Keys are the dictionary's reason_category values.
DELAY_REASONS: dict[str, tuple[str, str]] = {
    "material_shortage": ("mancanza materia prima", "raw material shortage"),
    "production_capacity": (
        "saturazione della capacità produttiva",
        "production capacity constraints",
    ),
    "logistics_transport": ("ritardo del trasportatore", "carrier delay"),
    "quality_rework": ("non conformità in collaudo finale", "a non-conformity at final inspection"),
    "customs": ("blocco della merce in dogana", "goods held at customs"),
}

# Each template: (subject, body). Placeholders are filled by the scenario builder.
SNIPPETS: dict[str, dict[str, tuple[str, str]]] = {
    "po_sent": {
        "it": (
            "Ordine di acquisto {po}",
            "Buongiorno,\nin allegato il nostro ordine {po}. Vi chiediamo conferma d'ordine "
            "con data di consegna entro 3 giorni lavorativi.\n{lines}\nCordiali saluti,\n"
            "Ufficio Acquisti Innova",
        ),
        "en": (
            "Purchase order {po}",
            "Good morning,\nplease find attached our purchase order {po}. Kindly send your "
            "order confirmation with delivery date within 3 working days.\n{lines}\n"
            "Best regards,\nInnova Purchasing",
        ),
    },
    "confirmation": {
        "it": (
            "Conferma d'ordine {po}",
            "Buongiorno,\nconfermiamo l'ordine {po}. Consegne previste:\n{lines}\nCordiali saluti",
        ),
        "en": (
            "Order confirmation {po}",
            "Hello,\nwe confirm order {po}. Expected delivery dates:\n{lines}\nKind regards",
        ),
    },
    "reminder": {
        "it": (
            "Sollecito conferma ordine {po}",
            "Buongiorno,\nnon abbiamo ancora ricevuto la conferma dell'ordine {po}. "
            "Potete inviarcela con la data di consegna?\nGrazie,\nUfficio Acquisti Innova",
        ),
        "en": (
            "Reminder: confirmation for order {po}",
            "Hello,\nwe have not yet received your confirmation for order {po}. Could you "
            "send it with the delivery date?\nThank you,\nInnova Purchasing",
        ),
    },
    "delay": {
        "it": (
            "R: Ordine {po} - aggiornamento consegna",
            "Buongiorno,\na causa di {reason} la consegna dell'articolo {item} "
            "slitta al {date}. Ci scusiamo per il disagio.",
        ),
        "en": (
            "RE: Order {po} - delivery update",
            "Hello,\ndue to {reason} delivery of item {item} moves to {date}. "
            "We apologise for the inconvenience.",
        ),
    },
    "expedite": {
        "it": (
            "Ordine {po} - richiesta anticipo",
            "Buongiorno,\nper l'articolo {item} abbiamo necessità entro il {need}. "
            "È possibile anticipare o fare una consegna parziale?\nUfficio Acquisti Innova",
        ),
        "en": (
            "Order {po} - request to expedite",
            "Hello,\nwe need item {item} by {need}. Can you bring delivery forward or "
            "ship a partial quantity?\nInnova Purchasing",
        ),
    },
    "question": {
        "it": (
            "Ordine {po} - domanda",
            "Buongiorno,\nper l'articolo {item} possiamo proporre una consegna parziale "
            "di {qty} pezzi il {date} e il saldo la settimana successiva. Ci confermate?",
        ),
        "en": (
            "Order {po} - question",
            "Hello,\nfor item {item} we can offer a partial delivery of {qty} pieces on "
            "{date} and the balance the following week. Can you confirm?",
        ),
    },
    "shipping": {
        "it": (
            "Avviso di spedizione {po}",
            "Buongiorno,\nvi informiamo che la merce dell'ordine {po} è stata spedita "
            "in data {date}. DDT {ddt}.",
        ),
        "en": (
            "Shipping notice {po}",
            "Hello,\nthe goods for order {po} were shipped on {date}. Delivery note {ddt}.",
        ),
    },
    "ack": {
        "it": (
            "R: Ordine di acquisto {po}",
            "Buongiorno,\nricevuto, grazie. Vi invieremo la conferma d'ordine a breve.",
        ),
        "en": (
            "RE: Purchase order {po}",
            "Hello,\nreceived, thank you. We will send the order confirmation shortly.",
        ),
    },
    "status_check": {
        "it": (
            "Ordine {po} - stato consegna",
            "Buongiorno,\nci confermate la consegna dell'articolo {item} per il {date}?\n"
            "Ufficio Acquisti Innova",
        ),
        "en": (
            "Order {po} - delivery status",
            "Hello,\ncan you confirm delivery of item {item} for {date}?\nInnova Purchasing",
        ),
    },
    "status_reply": {
        "it": (
            "R: Ordine {po} - stato consegna",
            "Buongiorno,\nconfermiamo la consegna come da conferma d'ordine, il {date}.",
        ),
        "en": (
            "RE: Order {po} - delivery status",
            "Hello,\nwe confirm delivery as per order confirmation, on {date}.",
        ),
    },
    "price_update": {
        "it": (
            "Aggiornamento listino {year}",
            "Gentili clienti,\nin allegato il listino prezzi aggiornato valido dal {date}.",
        ),
        "en": (
            "Price list update {year}",
            "Dear customers,\nplease find attached our updated price list, valid from {date}.",
        ),
    },
    "certificate": {
        "it": (
            "Certificato di conformità",
            "Buongiorno,\nin allegato il certificato ISO 9001 rinnovato, valido fino al {date}.",
        ),
        "en": (
            "Certificate of conformity",
            "Hello,\nattached is our renewed ISO 9001 certificate, valid until {date}.",
        ),
    },
    "proposal": {
        "it": (
            "Ordine {po} - proposta anticipo",
            "Buongiorno,\nper l'articolo {item} potremmo anticipare la consegna al {date} "
            "spedendo in due tranche. Vi va bene?",
        ),
        "en": (
            "Order {po} - earlier delivery proposal",
            "Hello,\nfor item {item} we could deliver earlier, on {date}, in two shipments. "
            "Is that acceptable?",
        ),
    },
    "reply": {
        "it": (
            "R: Ordine {po}",
            "Buongiorno,\nva bene, procedete come proposto. Grazie.\nUfficio Acquisti Innova",
        ),
        "en": (
            "RE: Order {po}",
            "Hello,\nthat works for us, please go ahead as proposed. Thank you.\nInnova Purchasing",
        ),
    },
    "cancellation": {
        "it": (
            "Annullamento riga ordine {po}",
            "Buongiorno,\nvi chiediamo di annullare la riga {line} (articolo {item}) "
            "dell'ordine {po}.\nUfficio Acquisti Innova",
        ),
        "en": (
            "Cancellation of order line {po}",
            "Hello,\nplease cancel line {line} (item {item}) of order {po}.\nInnova Purchasing",
        ),
    },
    "closure": {
        "it": (
            "Chiusura aziendale",
            "Gentili clienti,\nvi comunichiamo che l'azienda resterà chiusa dal {date} "
            "al {date_end}.",
        ),
        "en": (
            "Company closure",
            "Dear customers,\nplease note our offices will be closed from {date} to {date_end}.",
        ),
    },
}


def build_suppliers(rng_values: list[float]) -> list[SupplierProfile]:
    """Deterministic supplier profiles; `rng_values` supplies 4 floats per supplier."""
    profiles = []
    for idx, (name, account) in enumerate(_SUPPLIER_SEEDS):
        r1, r2, r3, r4 = rng_values[idx * 4 : idx * 4 + 4]
        group = account[:4]
        profiles.append(
            SupplierProfile(
                account=account,
                name=name,
                language="it" if group == "1901" else "en",
                late_rate=round(0.05 + 0.3 * r1, 2),
                confirm_rate=round(0.45 + 0.5 * r2, 2),
                confirm_lag_days=1 + int(r3 * 5),
                reply_rate=round(0.6 + 0.38 * r4, 2),
                is_intermediary=account == INTERMEDIARY_ACCOUNT,
                via_agent=group == "1902",
            )
        )
    return profiles
