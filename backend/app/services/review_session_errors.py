"""The review-session domain error.

It lives on its own so the smaller owners of review-session rules - state
selection (#395), and any future one - can raise the same error type without
importing the whole application service (and without an import cycle back into
it). ``app.services.review_session_service`` re-exports it, so callers keep
importing it from there.
"""
from __future__ import annotations


class ReviewSessionError(ValueError):
    """Domain error carrying a frozen contract code and an HTTP status."""

    def __init__(self, code: str, message: str, status: int = 422) -> None:
        self.code = code
        self.status = status
        super().__init__(message)
