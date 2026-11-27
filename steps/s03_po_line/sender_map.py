# Step 3 · PO line: which supplier accounts a sender writes for, and whether it is a forwarder,
#   learned from earlier linked emails.
# Input -> output: (sender key, sent date, linked supplier accounts) evidence + SenderConfig ->
#   the sender's accounts and forwarder flag as of a date.
# Called by: the linker and the delay-event builder (plan-app-email-pipeline.md S5–S6).
"""Sender → supplier map and forwarder detection, learned from history (plan S4).

Silver's scripts map a sender tag to an account from all `po_lines` and type the forwarders into
the SQL; both use hindsight or break on new data. Here the evidence is only emails linked
WITHOUT using the supplier (the caller guarantees that), and every answer uses only evidence sent
strictly before the asked date (replay rule: nothing known after the email date). The map ranks
PO candidates; it never filters them.

Evidence is kept per sender key and per account as sorted date lists, so an answer is a few
bisects: the answers are pure, deterministic and independent of the order of `add` calls, and
stay fast with tens of thousands of emails.
"""

import re
from bisect import bisect_left, insort
from collections.abc import Iterable, Mapping
from datetime import date

from steps.s02_delay_event.llm_v3 import ADDRESS_DOMAIN, FROM_LINE, HEADER_LOOKAHEAD, quoted_blocks
from steps.shared.nightly.config import SenderConfig


def quoted_sender_keys(
    body: str | None, own_domains: frozenset[str], cfg: SenderConfig
) -> tuple[str, ...]:
    """The sender keys on the From lines of an email's quoted / forwarded messages, most
    recent first, without Innova's own blocks or repeats (`quoted_sender`). The key is made as
    the mailbox makes it for a From header: the pattern's code when `key: pattern` (zero-padded
    to `account_suffix_len`), else the address's domain. Only the key is returned."""
    own = frozenset(d.lower() for d in own_domains)
    keys: list[str] = []
    for text, side in quoted_blocks(body, own):
        if side == "own":
            continue
        header = text.splitlines()[: 1 + HEADER_LOOKAHEAD]
        for k, line in enumerate(header):
            if k and not FROM_LINE.match(line.strip()):
                continue
            key = _key(line, cfg)
            if key and key not in own and key not in keys:
                keys.append(key)
                break
    return tuple(keys)


def _key(line: str, cfg: SenderConfig) -> str:
    if cfg.key == "pattern" and cfg.pattern is not None:
        found = re.search(cfg.pattern, line)
        if found and found.group(1):
            code = found.group(1)
            return code.zfill(cfg.account_suffix_len) if cfg.account_suffix_len else code
    found = ADDRESS_DOMAIN.search(line)
    return found.group(1).lower() if found else ""


class SenderHistory:
    """Dated evidence "an email from this sender was linked to POs of these accounts".

    `all_accounts` is the supplier account master, used only for the cold-start suffix prior.
    """

    def __init__(self, cfg: SenderConfig, all_accounts: Iterable[str] = ()) -> None:
        self._cfg = cfg
        self._overrides: Mapping[str, frozenset[str]] = {
            key: frozenset(accounts) for key, accounts in cfg.supplier_overrides.items()
        }
        self._forwarders = frozenset(cfg.forwarder_overrides)
        self._shared = frozenset(cfg.shared_domains)
        # sender key -> sorted send dates of its linked emails (one entry per email)
        self._emails: dict[str, list[date]] = {}
        # sender key -> account -> sorted send dates of the emails linked to that account
        self._by_account: dict[str, dict[str, list[date]]] = {}
        self._by_suffix: dict[str, frozenset[str]] = {}
        n = cfg.account_suffix_len
        if n:
            grouped: dict[str, set[str]] = {}
            for account in all_accounts:
                if len(account) >= n:
                    grouped.setdefault(account[-n:], set()).add(account)
            self._by_suffix = {suffix: frozenset(accs) for suffix, accs in grouped.items()}

    def ignores(self, sender_key: str) -> bool:
        """A shared domain (`sender.shared_domains`) names no one supplier: pooling its emails
        would map every supplier writing from it to the first one learned. An empty key (no From
        address) is still pooled as today: changing that is the owner's call (decisions, 17 Nov).
        """
        return bool(sender_key) and sender_key.lower() in self._shared

    def add(self, sender_key: str, sent: date, accounts: frozenset[str]) -> None:
        """Record one email from `sender_key`, sent on `sent`, linked to POs of `accounts`.

        An email linked to no account carries no evidence and is not recorded, so it never
        dilutes a sender's shares. A shared domain is never recorded."""
        if not accounts or self.ignores(sender_key):
            return
        insort(self._emails.setdefault(sender_key, []), sent)
        per_account = self._by_account.setdefault(sender_key, {})
        for account in accounts:
            insort(per_account.setdefault(account, []), sent)

    def _counts(self, sender_key: str, before: date) -> tuple[int, dict[str, int]]:
        """Linked emails strictly before `before`, in total and per account (accounts with 0
        are left out). An email linked to two accounts counts once in the total and once for
        each account, so shares can add up to more than 1."""
        emails = self._emails.get(sender_key)
        if not emails:
            return 0, {}
        total = bisect_left(emails, before)
        if total == 0:
            return 0, {}
        counts: dict[str, int] = {}
        for account, dates in self._by_account[sender_key].items():
            k = bisect_left(dates, before)
            if k:
                counts[account] = k
        return total, counts

    def accounts_for(self, sender_key: str, before: date) -> frozenset[str]:
        """The supplier accounts this sender writes for, from what is known before `before`.

        1. A config supplier override wins.
        2. The learned map: with at least `min_links` linked emails before `before`, every
           account whose share of them is ≥ `min_share`. Usually one account; several only on
           an exact tie or when emails link to more than one account. Returning all of them
           (not an arbitrary pick) keeps the answer deterministic and lets the caller rank
           them equally.
        3. The cold-start prior, only while history is thin (fewer than `min_links` linked
           emails): when `account_suffix_len` is set and the key is a code of that length, the
           accounts of the master whose last digits equal the code. With enough history and no
           dominant account the answer is empty, not the prior: the data has spoken.
        4. Else empty. Always empty for a shared domain.
        """
        if self.ignores(sender_key):
            return frozenset()
        override = self._overrides.get(sender_key)
        if override is not None:
            return override
        total, counts = self._counts(sender_key, before)
        cfg = self._cfg
        if total >= cfg.min_links:
            return frozenset(a for a, k in counts.items() if k / total >= cfg.min_share)
        n = cfg.account_suffix_len
        if n and len(sender_key) == n:
            return self._by_suffix.get(sender_key, frozenset())
        return frozenset()

    def is_forwarder(self, sender_key: str, before: date) -> bool:
        """A forwarder or intermediary writes about other suppliers' POs (do-not-chase): a
        config override, or linked emails before `before` that spread over at least
        `forwarder_min_accounts` accounts with no account above `forwarder_max_top_share`. Never
        for a shared domain."""
        if self.ignores(sender_key):
            return False
        if sender_key in self._forwarders:
            return True
        total, counts = self._counts(sender_key, before)
        cfg = self._cfg
        if len(counts) < cfg.forwarder_min_accounts:
            return False
        return max(counts.values()) / total <= cfg.forwarder_max_top_share
