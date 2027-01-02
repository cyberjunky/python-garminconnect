"""Optional storage for a single serialized Garmin session."""

import sys
from typing import Any, Protocol


class TokenStore(Protocol):
    """Store the same opaque JSON as Client.dumps(), without a filesystem path."""

    def load(self) -> str | None:
        """Return the saved session, or None only when the entry is absent."""
        ...

    def save(self, tokens: str) -> None:
        """Replace the entire session, including any rotated refresh token."""
        ...

    def delete(self) -> None:
        """Remove the session if present."""
        ...


def _native_keyring() -> Any:
    """Select an OS backend explicitly; never use a plaintext fallback."""
    if sys.platform == "win32":
        raise RuntimeError(
            "KeyringTokenStore is unsupported on Windows because Garmin sessions "
            "can exceed the Credential Manager size limit. Use a custom TokenStore."
        )
    try:
        import keyring  # noqa: F401
    except ImportError:
        raise ImportError(
            "Install garminconnect[keyring] to use KeyringTokenStore"
        ) from None

    if sys.platform == "darwin":
        from keyring.backends.macOS import Keyring as MacKeyring

        return MacKeyring()
    if sys.platform.startswith("linux"):
        from keyring.backends.SecretService import Keyring as SecretService

        return SecretService()
    raise RuntimeError("No supported native keyring for this platform")


class KeyringTokenStore:
    """Keep one account's Garmin tokens in the OS credential store."""

    def __init__(self, account: str, *, service: str = "garminconnect") -> None:
        """Use a distinct account label for each independent login."""
        if not account.strip() or not service.strip():
            raise ValueError("Both account and service are required")
        self._backend = _native_keyring()
        self._service = service
        self._account = account

    def load(self) -> str | None:
        """Read a session without treating a locked keyring as a cache miss."""
        return self._backend.get_password(self._service, self._account)

    def save(self, tokens: str) -> None:
        """Save the complete serialized session as one credential."""
        self._backend.set_password(self._service, self._account, tokens)

    def delete(self) -> None:
        """Remove only this entry; propagate credential store failures."""
        if self.load() is not None:
            self._backend.delete_password(self._service, self._account)
