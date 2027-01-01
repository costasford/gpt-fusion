"""gpt-fusion: fetch web pages safely and ask an LLM about them.

import gpt_fusion

page = gpt_fusion.read_page("https://example.com")
print(page.text)

answer = gpt_fusion.ask("https://example.com", "Who maintains this domain?")
print(answer)
"""

from __future__ import annotations

from ._version import __version__
from .exceptions import (
    APIError,
    BlockedURLError,
    ConfigurationError,
    FetchError,
    GPTFusionError,
    ValidationError,
)
from .extract import extract_text, extract_title, select_text
from .fetcher import FetchResult, fetch
from .llm import ChatResult, LLMClient, Usage
from .pages import Page, PageAnswer, ask, read_page, summarize

__all__ = [
    "__version__",
    # fetching
    "fetch",
    "FetchResult",
    # HTML to text
    "extract_text",
    "extract_title",
    "select_text",
    # the model client
    "LLMClient",
    "ChatResult",
    "Usage",
    # pages + a model
    "read_page",
    "summarize",
    "ask",
    "Page",
    "PageAnswer",
    # errors
    "GPTFusionError",
    "ValidationError",
    "BlockedURLError",
    "FetchError",
    "ConfigurationError",
    "APIError",
]
