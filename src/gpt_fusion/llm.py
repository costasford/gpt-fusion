"""A small client for OpenAI-compatible chat completion APIs.

It speaks the ``/chat/completions`` protocol that OpenAI defined and that
most other providers and local servers (Ollama, LM Studio, vLLM, llama.cpp,
Groq, OpenRouter) also accept. Point *base_url* at the one you use.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping, Optional, Sequence, Union
from urllib.parse import urlsplit

import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ._util import find_in_chain
from .exceptions import APIError, ConfigurationError, ValidationError

__all__ = ["ChatResult", "LLMClient", "Usage"]

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_TIMEOUT = 60.0

Message = Mapping[str, Any]
Messages = Union[str, Sequence[Message]]

_RETRY_STATUSES = (429, 500, 502, 503, 504)


@dataclass(frozen=True)
class Usage:
    """Token counts reported by the API for one request."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class ChatResult:
    """The reply to one chat request.

    ``str(result)`` is the reply text, so a result can be printed or
    formatted directly.

    Attributes:
        text: The assistant's reply.
        model: The model that answered, as reported by the API.
        finish_reason: Why the model stopped (``"stop"``, ``"length"``, ...).
            ``"length"`` means the reply was cut off by *max_tokens*.
        usage: Token counts, when the API reports them.
        raw: The full decoded response, for fields not covered above.
    """

    text: str
    model: Optional[str] = None
    finish_reason: Optional[str] = None
    usage: Optional[Usage] = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __str__(self) -> str:
        return self.text


class LLMClient:
    """A reusable client for one OpenAI-compatible endpoint.

    Args:
        api_key: The API key. Defaults to the ``GPT_FUSION_API_KEY`` or
            ``OPENAI_API_KEY`` environment variable. Local servers usually
            need none, so it is required only for api.openai.com.
        base_url: The API root, up to and including ``/v1``. Defaults to
            ``GPT_FUSION_BASE_URL``, ``OPENAI_BASE_URL``, or OpenAI.
        model: The default model. Defaults to ``GPT_FUSION_MODEL`` or
            ``gpt-4o-mini``.
        timeout: Seconds to wait for a connection and between reads.
        max_retries: How many times to retry a request that could not
            connect or was answered with 429 or a 5xx status. A request
            that timed out while the model was answering is not retried,
            because the first attempt may still be billed.

    The client keeps a connection open between calls. Close it with
    :meth:`close`, or use it as a context manager.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = 2,
    ) -> None:
        self.base_url = (
            base_url
            or os.getenv("GPT_FUSION_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or DEFAULT_BASE_URL
        ).rstrip("/")
        parts = urlsplit(self.base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ConfigurationError(
                f"base_url must be an http(s) URL, got {self.base_url!r}"
            )

        self._api_key = (
            api_key
            or os.getenv("GPT_FUSION_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or None
        )
        if not self._api_key and parts.hostname.lower() == "api.openai.com":
            raise ConfigurationError(
                "No API key: pass api_key=, or set OPENAI_API_KEY. To use a local or "
                "other OpenAI-compatible server instead, pass base_url= or set "
                "OPENAI_BASE_URL."
            )

        self.model = model or os.getenv("GPT_FUSION_MODEL") or DEFAULT_MODEL
        self.timeout = timeout
        self._max_retries = max_retries
        self._session: Optional[requests.Session] = None

    def __repr__(self) -> str:  # never show the key
        return f"LLMClient(base_url={self.base_url!r}, model={self.model!r})"

    def __enter__(self) -> "LLMClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying connection."""
        if self._session is not None:
            self._session.close()
            self._session = None

    def chat(
        self,
        messages: Messages,
        *,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> ChatResult:
        """Send a chat request and return the reply.

        Args:
            messages: A string (sent as one user message), or a list of
                ``{"role": ..., "content": ...}`` messages.
            model: Use this model instead of the client's default.
            temperature: Sampling temperature. Left to the API's default
                when omitted.
            max_tokens: Cap on the length of the reply.
            timeout: Override the client's timeout for this call.
            extra: Additional fields to put in the request body, for
                parameters this method does not name (``top_p``,
                ``response_format``, ``max_completion_tokens``, ...).

        Raises:
            ValidationError: *messages* is empty or malformed.
            APIError: The request failed or the response was not a chat
                completion. ``status_code`` is set when the server answered.
        """
        payload = self._payload(messages, model, temperature, max_tokens, extra)
        response = self._post(payload, timeout, stream=False)
        try:
            data = response.json()
        except ValueError as error:
            raise APIError(
                f"The API at {self.base_url} did not return JSON (is base_url right?)",
                status_code=response.status_code,
            ) from error

        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise APIError(
                f"Unexpected response from {self.base_url}: "
                f"{_preview(json.dumps(data))}",
                status_code=response.status_code,
            ) from error

        return ChatResult(
            text=text or "",
            model=data.get("model"),
            finish_reason=choice.get("finish_reason"),
            usage=_usage(data.get("usage")),
            raw=data,
        )

    def stream(
        self,
        messages: Messages,
        *,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout: Optional[float] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Iterator[str]:
        """Send a chat request and yield the reply as it is generated.

        Takes the same arguments as :meth:`chat`. Yields pieces of text; join
        them to get the full reply. The request is sent when iteration starts.
        """
        payload = self._payload(messages, model, temperature, max_tokens, extra)
        payload["stream"] = True
        response = self._post(payload, timeout, stream=True)
        try:
            response.encoding = "utf-8"
            for line in response.iter_lines(decode_unicode=True):
                if not line or not line.startswith("data:"):
                    continue  # blank separators, comments, other SSE fields
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                except ValueError as error:
                    raise APIError(
                        f"Malformed event in the stream: {_preview(data)}"
                    ) from error
                if isinstance(event, dict) and event.get("error"):
                    raise APIError(
                        f"The API reported an error mid-stream: {_error_message(event)}"
                    )
                for choice in (
                    (event.get("choices") or []) if isinstance(event, dict) else []
                ):
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        yield piece
        except requests.exceptions.RequestException as error:
            raise APIError(
                f"The connection to {self.base_url} dropped mid-stream"
            ) from error
        finally:
            response.close()

    # --- internals ----------------------------------------------------------

    def _payload(
        self,
        messages: Messages,
        model: Optional[str],
        temperature: Optional[float],
        max_tokens: Optional[int],
        extra: Optional[Mapping[str, Any]],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": _normalize_messages(messages),
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if extra:
            payload.update(extra)
        return payload

    def _get_session(self) -> requests.Session:
        if self._session is None:
            session = requests.Session()
            retry = Retry(
                total=self._max_retries,
                connect=self._max_retries,
                read=0,
                status=self._max_retries,
                status_forcelist=_RETRY_STATUSES,
                # POST is not retried by default; these requests are safe to
                # repeat when the server never started answering.
                allowed_methods=frozenset({"POST"}),
                backoff_factor=0.5,
                # Hand back the last response instead of raising, so the
                # provider's own error message can be reported.
                raise_on_status=False,
            )
            adapter = HTTPAdapter(max_retries=retry)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            self._session = session
        return self._session

    def _post(
        self, payload: Mapping[str, Any], timeout: Optional[float], stream: bool
    ) -> requests.Response:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        if stream:
            headers["Accept"] = "text/event-stream"

        url = f"{self.base_url}/chat/completions"
        try:
            response = self._get_session().post(
                url,
                headers=headers,
                data=json.dumps(payload),
                timeout=timeout if timeout is not None else self.timeout,
                stream=stream,
            )
        except requests.exceptions.Timeout as error:
            raise APIError(f"The request to {url} timed out") from error
        except requests.exceptions.ConnectionError as error:
            # requests reports a read timeout that exhausted the retries as a
            # ConnectionError; the urllib3 error inside says what happened.
            if find_in_chain(error, urllib3.exceptions.ReadTimeoutError):
                raise APIError(f"The request to {url} timed out") from error
            raise APIError(f"Could not connect to {url}") from error
        except requests.exceptions.RequestException as error:
            raise APIError(
                f"The request to {url} failed: {type(error).__name__}"
            ) from error

        if response.status_code >= 400:
            try:
                message = _error_message(response.json())
            except ValueError:
                message = _preview(response.text)
            finally:
                response.close()
            raise APIError(
                f"The API answered HTTP {response.status_code}: {message}",
                status_code=response.status_code,
            )
        return response


def _normalize_messages(messages: Messages) -> list[Message]:
    """Validate *messages*; a plain string becomes a single user message."""
    if isinstance(messages, str):
        if not messages.strip():
            raise ValidationError("messages must not be empty")
        return [{"role": "user", "content": messages}]

    if isinstance(messages, Sequence) and not isinstance(messages, (bytes, bytearray)):
        if not messages:
            raise ValidationError("messages must not be empty")
        for message in messages:
            if (
                not isinstance(message, Mapping)
                or "role" not in message
                or "content" not in message
            ):
                raise ValidationError(
                    "each message must be a dict with 'role' and 'content' keys"
                )
        return list(messages)

    raise ValidationError("messages must be a string or a list of role/content dicts")


def _usage(data: Any) -> Optional[Usage]:
    if not isinstance(data, Mapping):
        return None
    try:
        prompt = int(data.get("prompt_tokens") or 0)
        completion = int(data.get("completion_tokens") or 0)
        total = int(data.get("total_tokens") or prompt + completion)
    except (TypeError, ValueError):
        return None
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


def _error_message(body: Any) -> str:
    """Pull the human-readable message out of an API error body."""
    if isinstance(body, Mapping):
        error = body.get("error", body)
        if isinstance(error, Mapping):
            message = error.get("message") or error.get("detail")
            if message:
                return _preview(str(message))
        elif isinstance(error, str) and error:
            return _preview(error)
        if isinstance(body.get("message"), str):
            return _preview(body["message"])
    return _preview(json.dumps(body))


def _preview(text: str, limit: int = 500) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."
