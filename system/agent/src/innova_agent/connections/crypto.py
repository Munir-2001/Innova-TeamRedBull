"""Encryption of the connection secrets: Fernet (AES-128-CBC + HMAC-SHA256, from `cryptography`)
with the key in CONNECTIONS_KEY (env only).

The secrets of one connection are one JSON object encrypted as a whole. Without a key nothing can
be saved: there is no plaintext fallback. A wrong or rotated key makes the stored secrets
unreadable (`SecretUnreadable`); the admin then types them again.
"""

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from innova_agent.config import Settings


class NotConfigured(RuntimeError):
    """CONNECTIONS_KEY is unset or not a Fernet key: secrets are neither saved nor read."""


class SecretUnreadable(RuntimeError):
    """The stored secret does not decrypt with the current key (key changed or data damaged)."""


class SecretBox:
    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            raise NotConfigured("CONNECTIONS_KEY is not a valid Fernet key") from None

    def seal(self, secrets: dict[str, str]) -> bytes:
        return self._fernet.encrypt(json.dumps(secrets, sort_keys=True).encode("utf-8"))

    def open(self, token: bytes | None) -> dict[str, str]:
        if token is None:
            return {}
        try:
            loaded: Any = json.loads(self._fernet.decrypt(bytes(token)))
        except (InvalidToken, ValueError):
            raise SecretUnreadable("stored secret does not decrypt with CONNECTIONS_KEY") from None
        if not isinstance(loaded, dict):
            raise SecretUnreadable("stored secret is not an object")
        return {str(k): str(v) for k, v in loaded.items()}


def box_for(settings: Settings) -> SecretBox:
    key = settings.connections_key.get_secret_value().strip()
    if not key:
        raise NotConfigured("CONNECTIONS_KEY is not set")
    return SecretBox(key)


def configured(settings: Settings) -> bool:
    try:
        box_for(settings)
    except NotConfigured:
        return False
    return True
