"""Exceptions that map onto HTTP status codes in the API layer."""


class LedgerlyError(Exception):
    status = 400

    def __init__(self, message):
        super().__init__(message)
        self.message = message


class ValidationError(LedgerlyError):
    status = 400


class AuthError(LedgerlyError):
    status = 401


class Forbidden(LedgerlyError):
    status = 403


class NotFound(LedgerlyError):
    status = 404


class Conflict(LedgerlyError):
    status = 409
