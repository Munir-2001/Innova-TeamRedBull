# Step 1 · Email in: turns a message's From header into a sender key (domain or anonymised code).
# Input -> output: From header + sender config -> sender key ('' when there is no address).
# Called by: s01_email_in/mailbox.py (parse_message).
"""The sender key that step 3 maps to supplier accounts (plan-app-email-pipeline.md, S2).

With `key: domain` the key is the lower-case email domain. With `key: pattern` it is the code
captured by the configured pattern (the anonymised export hides the domain but keeps a supplier
code in the header), zero-padded to `account_suffix_len` so it compares with the last digits of
a supplier account; a header the pattern misses falls back to the domain. The address itself
is never returned, so it can never reach the store.
"""

import re
from email.utils import getaddresses

from steps.shared.nightly.config import SenderConfig


def sender_domain(from_header: str | None) -> str:
    """Lower-case domain of the first address, '' if there is none (as `mailbox._domain`)."""
    addresses = getaddresses([from_header or ""])
    address = addresses[0][1] if addresses else ""
    return address.rsplit("@", 1)[-1].lower() if "@" in address else ""


def sender_key(from_header: str | None, cfg: SenderConfig) -> str:
    if cfg.key == "pattern" and cfg.pattern is not None:
        found = re.search(cfg.pattern, from_header or "")
        code = found.group(1) if found else None
        if code:
            return code.zfill(cfg.account_suffix_len) if cfg.account_suffix_len else code
    return sender_domain(from_header)
