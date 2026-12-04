"""Domain errors, rendered as RFC 9457 problem details by the API layer."""

from __future__ import annotations

from typing import Any


class AssetraError(Exception):
    status = 400
    title = "Bad request"
    type_slug = "bad-request"

    def __init__(self, detail: str, *, errors: list[dict[str, Any]] | None = None, **extra: Any) -> None:
        super().__init__(detail)
        self.detail = detail
        self.errors = errors
        self.extra = extra

    def to_problem(self, instance: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "type": f"https://assetra.dev/problems/{self.type_slug}",
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
        }
        if instance:
            body["instance"] = instance
        if self.errors:
            body["errors"] = self.errors
        body.update(self.extra)
        return body


class ValidationFailed(AssetraError):
    status = 422
    title = "Validation failed"
    type_slug = "validation-failed"


class NotFound(AssetraError):
    status = 404
    title = "Not found"
    type_slug = "not-found"


class Conflict(AssetraError):
    """Version mismatch (optimistic locking) or uniqueness violation."""

    status = 409
    title = "Conflict"
    type_slug = "conflict"


class PreconditionRequired(AssetraError):
    status = 428
    title = "Precondition required"
    type_slug = "precondition-required"


class Unauthorized(AssetraError):
    status = 401
    title = "Unauthorized"
    type_slug = "unauthorized"


class Forbidden(AssetraError):
    status = 403
    title = "Forbidden"
    type_slug = "forbidden"


class ReauthRequired(AssetraError):
    """Sensitive action needs a fresh authentication (see AuthContext.reauth_at)."""

    status = 403
    title = "Re-authentication required"
    type_slug = "reauth-required"


class Gone(AssetraError):
    status = 410
    title = "Gone"
    type_slug = "gone"


class TooManyRequests(AssetraError):
    status = 429
    title = "Too many requests"
    type_slug = "rate-limited"

    def __init__(self, detail: str, *, retry_after: int, **extra: Any) -> None:
        super().__init__(detail, **extra)
        self.retry_after = retry_after


class PayloadTooLarge(AssetraError):
    status = 413
    title = "Payload too large"
    type_slug = "payload-too-large"
