from typing import Any


class GarminConnectConnectionError(Exception):
    """Raised when communication ended in error.

    ``response`` carries the original HTTP response when the error wraps an
    HTTP failure, so callers can inspect status codes and bodies.
    """

    response: Any = None


class GarminConnectNotFoundError(GarminConnectConnectionError):
    """Raised when a requested resource does not exist (HTTP 404).

    Subclasses GarminConnectConnectionError for backwards compatibility, so
    existing ``except GarminConnectConnectionError`` handlers keep working while
    callers can now catch a missing resource specifically (e.g. deleting an
    already-deleted workout).
    """


class GarminConnectConsentRequiredError(GarminConnectConnectionError):
    """Raised when Garmin refuses a request because upload consent is missing.

    Garmin answers HTTP 412 Precondition Failed with a reason code when the
    account has not granted upload consent, on every account tested.
    ``reason_code`` is that code (``reasonCode``, or the failure message's
    ``code`` for file uploads): 1 when the account owner declined, 2 when they
    never answered. For file uploads only code 1 has been seen; code 2 there is
    assumed to match. A 412 without a reason code is some other precondition
    and raises a plain ``GarminConnectConnectionError``.
    Grant consent with ``grant_upload_consent()`` (or by agreeing in Garmin
    Connect) and check it with ``has_upload_consent()``.

    Subclasses GarminConnectConnectionError for backwards compatibility, so
    existing ``except GarminConnectConnectionError`` handlers keep working while
    callers can now catch a missing consent specifically.
    """

    reason_code: int | None = None


def _int_code(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _consent_reason_code(response: Any) -> int | None:
    """Return the integer reason code of a 412 reply, or None.

    JSON endpoints reply ``{"reasonCode": 1, ...}``. The file upload endpoint
    replies ``{"detailedImportResult": {"failures": [{"messages":
    [{"code": 1, ...}]}]}}`` instead, so the first message code is used there.
    """
    try:
        body = response.json()
    except Exception:
        return None
    if not isinstance(body, dict):
        return None
    code = _int_code(body.get("reasonCode"))
    if code is not None:
        return code
    result = body.get("detailedImportResult")
    failures = result.get("failures") if isinstance(result, dict) else None
    for failure in failures if isinstance(failures, list) else []:
        messages = failure.get("messages") if isinstance(failure, dict) else None
        for message in messages if isinstance(messages, list) else []:
            if isinstance(message, dict):
                code = _int_code(message.get("code"))
                if code is not None:
                    return code
    return None


class _LoginInterruptedError(GarminConnectConnectionError):
    """Garmin accepted the credentials, but an outage stopped the login.

    Internal: it stops the login strategy chain like an authentication error
    does. The other strategies need the same Garmin services, so trying them
    would only submit the password again.
    """


class GarminConnectTooManyRequestsError(Exception):
    """Raised when rate limit is exceeded."""


class GarminConnectAuthenticationError(Exception):
    """Raised when authentication is failed."""


class GarminConnectInvalidFileFormatError(Exception):
    """Raised when an invalid file format is provided."""
