"""Fetch a web page without letting the URL reach anything internal.

Code that fetches URLs chosen by someone else (a user, a model, a web page)
is exposed to server-side request forgery: the URL can point at
``http://localhost:8080/admin``, a cloud metadata endpoint such as
``169.254.169.254``, or a host on the private network. :func:`fetch` refuses
those, and closes the usual ways around such a check:

* every redirect hop is validated again, not just the first URL;
* the connection is pinned to the address that was validated, so a DNS
  answer that changes between the check and the connection (DNS rebinding)
  cannot slip through;
* the response body is capped in size after decompression, and the whole
  fetch has a time limit, so a hostile server cannot exhaust memory or hold
  the caller forever.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator, Mapping, Optional, Union
from urllib.parse import urljoin, urlsplit

import requests
import urllib3
from bs4.dammit import UnicodeDammit
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ._util import find_in_chain
from ._version import __version__
from .exceptions import BlockedURLError, FetchError, ValidationError

__all__ = ["FetchResult", "fetch"]

DEFAULT_TIMEOUT = 10.0
DEFAULT_TOTAL_TIMEOUT = 60.0
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_USER_AGENT = (
    f"gpt-fusion/{__version__} (+https://github.com/costasford/gpt-fusion)"
)

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CHUNK_SIZE = 64 * 1024

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


@dataclass(frozen=True)
class FetchResult:
    """What came back from :func:`fetch`.

    Attributes:
        url: The final URL, after any redirects.
        status_code: The HTTP status of the final response.
        headers: The final response's headers (names are case-insensitive).
        content: The body as bytes, already decompressed.
        encoding: The charset named in the Content-Type header, if any.
    """

    url: str
    status_code: int
    headers: Mapping[str, str]
    content: bytes = field(repr=False)
    encoding: Optional[str] = None

    @property
    def content_type(self) -> str:
        """The media type, lower-cased and without parameters (``text/html``)."""
        return self.headers.get("Content-Type", "").split(";")[0].strip().lower()

    @property
    def is_html(self) -> bool:
        return self.content_type in ("text/html", "application/xhtml+xml")

    @property
    def is_text(self) -> bool:
        """True for HTML and for other text-like types (plain text, JSON, XML)."""
        media_type = self.content_type
        return (
            self.is_html
            or media_type.startswith("text/")
            or media_type in ("application/json", "application/xml")
            or media_type.endswith(("+json", "+xml"))
        )

    @property
    def text(self) -> str:
        """The body decoded to a string.

        Uses the charset from the Content-Type header when there is one.
        Otherwise the encoding is detected from the bytes (a byte-order
        mark, an HTML ``<meta charset>``), falling back to UTF-8.
        """
        if self.encoding:
            try:
                return self.content.decode(self.encoding, errors="replace")
            except LookupError:
                pass  # the server named a charset Python does not know
        detected = UnicodeDammit(self.content, is_html=self.is_html).unicode_markup
        if detected is not None:
            return detected
        return self.content.decode("utf-8", errors="replace")


def fetch(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    total_timeout: float = DEFAULT_TOTAL_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    headers: Optional[Mapping[str, str]] = None,
    user_agent: str = DEFAULT_USER_AGENT,
    allow_private: bool = False,
    session: Optional[requests.Session] = None,
) -> FetchResult:
    """GET *url* and return its body, refusing non-public destinations.

    Args:
        url: An ``http://`` or ``https://`` URL.
        timeout: Seconds to wait for a connection and between reads.
        total_timeout: Seconds allowed for the whole fetch, redirects and
            body included.
        max_bytes: Largest body accepted, measured after decompression.
        max_redirects: How many redirects to follow before giving up.
        headers: Extra request headers. They are sent only to the host in
            *url*: a redirect to another host gets the default headers, so a
            token meant for one site is not handed to another.
        user_agent: The User-Agent header to send.
        allow_private: Set to True to allow loopback and private addresses.
            This turns the protection off; use it for servers you control.
        session: A ``requests.Session`` to reuse. By default each call uses
            its own session, which ignores proxy settings and ``.netrc``.

    Returns:
        A :class:`FetchResult`.

    Raises:
        ValidationError: *url* is not a usable http(s) URL.
        BlockedURLError: *url*, or a redirect, points at a non-public address.
        FetchError: The request failed, the server answered with an error
            status, or a size or time limit was hit.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValidationError("url must be a non-empty string")
    if max_bytes <= 0:
        raise ValidationError("max_bytes must be positive")

    current = url.strip()
    first_host = _parse(current).hostname
    deadline = time.monotonic() + total_timeout
    owns_session = session is None
    if session is None:
        session = _new_session()

    try:
        for _ in range(max_redirects + 1):
            if time.monotonic() > deadline:
                raise FetchError(
                    f"Fetching {url} took longer than {total_timeout:g} seconds"
                )
            parts = _parse(current)
            request_headers = {"User-Agent": user_agent, "Accept": "*/*"}
            if headers and parts.hostname == first_host:
                request_headers.update(headers)

            response = _send(
                session,
                current,
                parts.hostname,
                request_headers,
                timeout,
                allow_private,
            )
            try:
                if response.status_code in _REDIRECT_STATUSES:
                    location = response.headers.get("Location")
                    if not location:
                        raise FetchError(
                            f"{current} answered {response.status_code} "
                            "without a Location header",
                            status_code=response.status_code,
                        )
                    current = urljoin(current, location)
                    continue

                if response.status_code >= 400:
                    raise FetchError(
                        _status_line(current, response),
                        status_code=response.status_code,
                    )

                body = _read_body(response, current, max_bytes, deadline)
                return FetchResult(
                    url=current,
                    status_code=response.status_code,
                    headers=response.headers,
                    content=body,
                    encoding=_charset(response.headers.get("Content-Type", "")),
                )
            finally:
                response.close()

        raise FetchError(f"{url} redirected more than {max_redirects} times")
    finally:
        if owns_session:
            session.close()


def _new_session() -> requests.Session:
    session = requests.Session()
    # Ignore HTTP(S)_PROXY and ~/.netrc. Through a proxy, the proxy resolves
    # the hostname, so the address validated here would not be the address
    # contacted; .netrc would attach stored credentials to requests.
    session.trust_env = False
    retry = Retry(total=2, connect=2, read=0, status=0, backoff_factor=0.3, redirect=0)
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def _parse(url: str):
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        parts.port  # raises ValueError for a non-numeric port
    except ValueError as error:
        raise ValidationError(f"Not a valid URL: {url!r} ({error})") from error
    if parts.scheme not in ("http", "https"):
        raise ValidationError(f"Only http and https URLs can be fetched, got {url!r}")
    if not hostname:
        raise ValidationError(f"URL has no host: {url!r}")
    return parts


def _send(
    session: requests.Session,
    url: str,
    hostname: str,
    headers: Mapping[str, str],
    timeout: float,
    allow_private: bool,
) -> requests.Response:
    """Send one GET, without following redirects, and return once the
    response headers have arrived. The body is read later, in chunks."""
    try:
        if allow_private:
            return session.get(
                url,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
        addresses = _public_addresses(hostname)
        with _pinned_dns(hostname, addresses):
            return session.get(
                url,
                headers=headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
    except requests.exceptions.RequestException as error:
        blocked = _blocked_cause(error)
        if blocked is not None:
            raise blocked from error
        raise FetchError(f"Could not fetch {url}: {_describe(error)}") from error


def _read_body(
    response: requests.Response, url: str, max_bytes: int, deadline: float
) -> bytes:
    declared = response.headers.get("Content-Length", "")
    if (
        declared.isdigit()
        and int(declared) > max_bytes
        and "Content-Encoding" not in response.headers
    ):
        raise FetchError(
            f"{url} is {int(declared):,} bytes, over the {max_bytes:,} byte limit"
        )

    chunks: list[bytes] = []
    size = 0
    try:
        # The body is decompressed (gzip, deflate) as it is read, so the limit
        # applies to the size the caller would actually hold in memory.
        for chunk in _chunks(response):
            size += len(chunk)
            if size > max_bytes:
                raise FetchError(f"{url} is larger than the {max_bytes:,} byte limit")
            if time.monotonic() > deadline:
                raise FetchError(f"Reading {url} ran past the time limit")
            chunks.append(chunk)
    except (
        requests.exceptions.RequestException,
        urllib3.exceptions.HTTPError,
        OSError,
    ) as error:
        raise FetchError(
            f"Connection to {url} failed while reading: {_describe(error)}"
        ) from error
    return b"".join(chunks)


def _chunks(response: requests.Response) -> Iterator[bytes]:
    """Yield the body piece by piece, one network read at a time.

    ``read1`` returns as soon as any data arrives. Reading a fixed-size
    chunk instead would wait until the chunk is full, letting a server that
    trickles bytes hold one call far past the time limit.
    """
    while True:
        chunk = response.raw.read1(_CHUNK_SIZE, decode_content=True)
        if not chunk:
            return
        yield chunk


def _status_line(url: str, response: requests.Response) -> str:
    return (
        f"{url} answered HTTP {response.status_code} {response.reason or ''}".rstrip()
    )


def _charset(content_type: str) -> Optional[str]:
    for parameter in content_type.split(";")[1:]:
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "charset" and value.strip():
            return value.strip().strip("\"'")
    return None


def _describe(error: Exception) -> str:
    """A one-line reason for a requests error, without its nested repr noise."""
    if isinstance(error, requests.exceptions.SSLError):
        return "TLS certificate verification failed"
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return "timed out while connecting"
    # requests reports a read timeout during the headers as a plain
    # ConnectionError; the urllib3 error inside it says what really happened.
    if isinstance(error, requests.exceptions.ReadTimeout) or find_in_chain(
        error, urllib3.exceptions.ReadTimeoutError
    ):
        return "timed out waiting for the server"
    if isinstance(error, requests.exceptions.ConnectionError):
        return "could not connect"
    if isinstance(error, urllib3.exceptions.ReadTimeoutError):
        return "timed out waiting for the server"
    if isinstance(error, (urllib3.exceptions.HTTPError, OSError)):
        return "the connection was interrupted"
    return type(error).__name__


# --- address checks ---------------------------------------------------------


def _blocked_reason(ip: IPAddress) -> Optional[str]:
    """Why *ip* must not be contacted, or None if it is a public address."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:  # ::ffff:10.0.0.1 is 10.0.0.1 in IPv6 clothing
        return _blocked_reason(mapped)
    embedded = getattr(ip, "sixtofour", None)
    if embedded is not None:  # 2002:0a00:0001:: carries 10.0.0.1 the same way
        return _blocked_reason(embedded)
    if ip.is_loopback:
        return "a loopback address"
    if ip.is_link_local:
        return "a link-local address"
    if ip.is_multicast:
        return "a multicast address"
    if ip.is_unspecified:
        return "the unspecified address"
    if ip.is_private or ip.is_reserved:
        return "a private or reserved address"
    # is_global is the allow-list view of the same registry: it is False for
    # ranges the checks above do not name, such as carrier-grade NAT
    # (100.64.0.0/10), which is routable inside an ISP or a cloud network
    # but not on the public internet.
    if not ip.is_global:
        return "not a public address"
    return None


def _resolve(hostname: str) -> list[str]:
    """Resolve *hostname* to IP address strings. A seam for tests."""
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as error:
        raise FetchError(f"Could not resolve host {hostname!r}") from error
    return list(dict.fromkeys(info[4][0] for info in infos))


def _public_addresses(hostname: str) -> list[str]:
    """Resolve *hostname* and return its addresses, or raise if any of them
    is not public. One bad address is enough: the connection could use it."""
    addresses = _resolve(hostname)
    if not addresses:
        raise FetchError(f"Host {hostname!r} has no addresses")
    for address in addresses:
        reason = _blocked_reason(ipaddress.ip_address(address.split("%")[0]))
        if reason:
            raise BlockedURLError(
                f"Refusing to fetch from {hostname!r}: "
                f"it resolves to {address}, {reason}"
            )
    return addresses


class _BlockedLookup(socket.gaierror):
    """Raised inside a pinned lookup; carries the BlockedURLError to re-raise."""

    def __init__(self, blocked: BlockedURLError) -> None:
        super().__init__(str(blocked))
        self.blocked = blocked


def _blocked_cause(error: BaseException) -> Optional[BlockedURLError]:
    """The BlockedURLError behind an error raised by requests, if any."""
    lookup = find_in_chain(error, _BlockedLookup)
    return lookup.blocked if lookup is not None else None


# socket.getaddrinfo is shared by the whole process, so only one pin can be
# active at a time: two overlapping pins would restore each other's patch in
# the wrong order and leave a request unpinned without any error. The lock
# covers connecting and reading the response headers, not the body.
_pin_lock = threading.Lock()


@contextmanager
def _pinned_dns(hostname: str, addresses: list[str]) -> Iterator[None]:
    """While active, make lookups of *hostname* return exactly *addresses*.

    Validating a hostname and then connecting to it are two separate DNS
    lookups. Whoever controls the domain's DNS can answer the first with a
    public address and the second with an internal one. Pinning makes the
    connection use the addresses that were validated.

    Any other hostname looked up while the pin is active is still resolved,
    but refused if it resolves to a non-public address.
    """
    pinned_names = {hostname.lower()}
    try:
        pinned_names.add(hostname.encode("idna").decode("ascii").lower())
    except UnicodeError:
        pass

    with _pin_lock:
        real_getaddrinfo = socket.getaddrinfo

        def pinned_getaddrinfo(host, port, *args, **kwargs):
            name = host.decode("ascii", "ignore") if isinstance(host, bytes) else host
            if isinstance(name, str) and name.lower() in pinned_names:
                results = []
                for address in addresses:
                    if ":" in address:
                        results.append(
                            (
                                socket.AF_INET6,
                                socket.SOCK_STREAM,
                                socket.IPPROTO_TCP,
                                "",
                                (address, port, 0, 0),
                            )
                        )
                    else:
                        results.append(
                            (
                                socket.AF_INET,
                                socket.SOCK_STREAM,
                                socket.IPPROTO_TCP,
                                "",
                                (address, port),
                            )
                        )
                return results

            results = real_getaddrinfo(host, port, *args, **kwargs)
            for result in results:
                address = result[4][0]
                reason = _blocked_reason(ipaddress.ip_address(address.split("%")[0]))
                if reason:
                    raise _BlockedLookup(
                        BlockedURLError(
                            f"Refusing to connect to {name!r}: "
                            f"it resolves to {address}, {reason}"
                        )
                    )
            return results

        socket.getaddrinfo = pinned_getaddrinfo
        try:
            yield
        finally:
            socket.getaddrinfo = real_getaddrinfo
