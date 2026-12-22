"""The activity domain's one error type.

It lives beside ``activity_service`` rather than inside it so the external-record
provenance rules can raise it without importing the whole service back, and so
every activity entry point keeps answering with the same type.
"""
from __future__ import annotations


class ActivityError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        self.code = code
        self.status = status
        super().__init__(message)
