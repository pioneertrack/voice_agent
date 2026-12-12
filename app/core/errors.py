"""Application errors mapped to HTTP responses by the API layer."""

from __future__ import annotations


class AppError(Exception):
    """Base error with a stable code and an operator-facing message."""

    code = "error"
    status_code = 400

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(AppError):
    code = "not_found"
    status_code = 404


class ConflictError(AppError):
    code = "conflict"
    status_code = 409


class UnauthorizedError(AppError):
    code = "unauthorized"
    status_code = 401


class ForbiddenError(AppError):
    code = "forbidden"
    status_code = 403


class ValidationFailure(AppError):
    code = "validation_error"
    status_code = 422


class ProviderError(AppError):
    code = "provider_error"
    status_code = 502


class ProviderTimeoutError(ProviderError):
    code = "provider_timeout"


class SheetsError(AppError):
    code = "sheets_error"
    status_code = 503


class SheetsConfigError(SheetsError):
    code = "sheets_not_configured"


class SheetsSchemaError(SheetsError):
    code = "sheets_schema"
    status_code = 422


class SheetsRowNotFound(SheetsError):
    code = "sheets_row_not_found"


class DuplicateSheetRow(SheetsError):
    code = "sheets_duplicate_row"
