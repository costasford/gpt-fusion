"""Errors raised by gpt-fusion.

Every error this package raises on purpose derives from
:class:`GPTFusionError`, so ``except GPTFusionError`` catches them all.
Errors from the libraries underneath (requests, urllib3) are wrapped, never
passed through.
"""

from __future__ import annotations


class GPTFusionError(Exception):
    """Base class for every error raised by gpt-fusion."""


class ValidationError(GPTFusionError, ValueError):
    """An argument was malformed (for example, a URL with no host)."""


class BlockedURLError(GPTFusionError):
    """A URL was refused because it points at a non-public address.

    Raised for loopback, private, link-local and other internal ranges, for
    the URL itself and for every redirect on the way.
    """


class FetchError(GPTFusionError):
    """A page could not be fetched.

    Covers network failures, HTTP error statuses, responses over the size
    limit, and fetches that run past their time limit.

    Attributes:
        status_code: The HTTP status, when the server answered with one.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ConfigurationError(GPTFusionError):
    """The client is missing something it needs, such as an API key."""


class APIError(GPTFusionError):
    """The LLM API request failed or returned something unexpected.

    Attributes:
        status_code: The HTTP status, when the server answered with one.
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
