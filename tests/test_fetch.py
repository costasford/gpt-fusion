"""fetch(): what it returns, and the limits it enforces.

These run against the local server with allow_private=True. The address
checks themselves are covered in test_fetch_safety.py.
"""

from __future__ import annotations

import gzip
import time

import pytest

from gpt_fusion import FetchError, ValidationError, fetch


def get(url, **options):
    return fetch(url, allow_private=True, **options)


def test_returns_body_status_and_type(server):
    url = server.html("/page", "<p>hello</p>")

    result = get(url)

    assert result.status_code == 200
    assert result.url == url
    assert result.content == b"<p>hello</p>"
    assert result.text == "<p>hello</p>"
    assert result.content_type == "text/html"
    assert result.is_html and result.is_text
    assert result.encoding == "utf-8"


def test_sends_a_user_agent_that_names_the_library(server):
    get(server.html("/page", "ok"))

    assert server.requests[0].headers["User-Agent"].startswith("gpt-fusion/")


def test_follows_redirects_and_reports_the_final_url(server):
    final = server.html("/final", "made it")
    server.redirect("/middle", "/final")  # relative Location
    start = server.redirect("/start", server.url("/middle"), status=301)

    result = get(start)

    assert result.url == final
    assert result.text == "made it"
    assert [request.path for request in server.requests] == [
        "/start",
        "/middle",
        "/final",
    ]


def test_gives_up_after_too_many_redirects(server):
    loop = server.redirect("/loop", "/loop")

    with pytest.raises(FetchError, match="redirected more than 3 times"):
        get(loop, max_redirects=3)

    assert len(server.requests) == 4  # the first request plus three redirects


def test_redirect_without_location_is_an_error(server):
    server.routes["/nowhere"] = (302, {}, b"")

    with pytest.raises(FetchError, match="without a Location"):
        get(server.url("/nowhere"))


def test_http_error_status_raises_with_the_status_code(server):
    with pytest.raises(FetchError) as raised:
        get(server.url("/missing"))

    assert raised.value.status_code == 404
    assert "404" in str(raised.value)


def test_connection_refused_is_a_fetch_error(server):
    url = server.url("/page")
    server.close()

    # Linux refuses the connection at once; Windows lets it time out.
    with pytest.raises(
        FetchError, match="could not connect|timed out while connecting"
    ):
        get(url, timeout=0.5)


def test_rejects_a_body_whose_declared_length_is_over_the_limit(server):
    url = server.html("/big", "x" * 5000)

    with pytest.raises(FetchError, match="over the 1,000 byte limit"):
        get(url, max_bytes=1000)


def test_rejects_a_body_that_grows_past_the_limit_without_declaring_a_length(server):
    def endless(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/plain")
        handler.end_headers()  # HTTP/1.0 style: no length, body ends at close
        try:
            for _ in range(200):
                handler.wfile.write(b"x" * 1000)
        except OSError:
            pass  # the client hung up, which is the point

    server.routes["/endless"] = endless

    with pytest.raises(FetchError, match="larger than the 10,000 byte limit"):
        get(server.url("/endless"), max_bytes=10_000)


def test_the_size_limit_counts_decompressed_bytes(server):
    compressed = gzip.compress(b"\0" * 2_000_000)
    assert len(compressed) < 10_000  # small on the wire, 2 MB in memory
    server.routes["/bomb"] = (
        200,
        {"Content-Type": "text/plain", "Content-Encoding": "gzip"},
        compressed,
    )

    with pytest.raises(FetchError, match="larger than"):
        get(server.url("/bomb"), max_bytes=100_000)


def test_gzip_bodies_are_decompressed(server):
    server.routes["/gz"] = (
        200,
        {"Content-Type": "text/plain", "Content-Encoding": "gzip"},
        gzip.compress(b"compressed hello"),
    )

    assert get(server.url("/gz")).text == "compressed hello"


def test_total_timeout_stops_a_server_that_trickles(server):
    def trickle(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/plain")
        handler.send_header("Content-Length", "1000")
        handler.end_headers()
        try:
            for _ in range(100):
                handler.wfile.write(b"x" * 10)
                handler.wfile.flush()
                time.sleep(0.1)
        except OSError:
            pass

    server.routes["/slow"] = trickle
    started = time.monotonic()

    with pytest.raises(FetchError, match="time limit"):
        get(server.url("/slow"), total_timeout=0.5)

    # Each read is well inside the 10 s read timeout; only the total stops it.
    assert time.monotonic() - started < 5


def test_read_timeout_is_a_fetch_error(server):
    def stall(handler):
        time.sleep(1.5)

    server.routes["/stall"] = stall

    with pytest.raises(FetchError, match="timed out"):
        get(server.url("/stall"), timeout=0.3)


def test_decodes_using_the_charset_in_the_header(server):
    server.routes["/latin"] = (
        200,
        {"Content-Type": "text/plain; charset=ISO-8859-1"},
        "café".encode("latin-1"),
    )

    result = get(server.url("/latin"))

    assert result.encoding == "ISO-8859-1"
    assert result.text == "café"


def test_decodes_using_the_meta_charset_when_the_header_has_none(server):
    markup = (
        '<html><head><meta charset="windows-1251"></head><body>Привет</body></html>'
    )
    server.routes["/cyrillic"] = (
        200,
        {"Content-Type": "text/html"},
        markup.encode("windows-1251"),
    )

    result = get(server.url("/cyrillic"))

    assert result.encoding is None
    assert "Привет" in result.text


def test_an_unknown_charset_name_falls_back_to_detection(server):
    server.routes["/odd"] = (
        200,
        {"Content-Type": "text/plain; charset=not-a-charset"},
        "plain ascii".encode(),
    )

    assert get(server.url("/odd")).text == "plain ascii"


def test_custom_headers_go_to_the_first_host_only(server):
    # 127.0.0.1 and localhost are the same server but different hosts.
    server.html("/landing", "landed")
    start = server.redirect("/start", server.url("/landing", host="localhost"))

    get(start, headers={"Authorization": "Bearer secret-token"})

    first, second = server.requests
    assert first.headers.get("Authorization") == "Bearer secret-token"
    assert "Authorization" not in second.headers


def test_custom_headers_follow_a_redirect_on_the_same_host(server):
    server.html("/landing", "landed")
    start = server.redirect("/start", "/landing")

    get(start, headers={"X-Token": "abc"})

    assert [request.headers.get("X-Token") for request in server.requests] == [
        "abc",
        "abc",
    ]


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com/page",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://",
        "http:///path-only",
        "http://example.com:notaport/",
    ],
)
def test_rejects_urls_that_are_not_http(url):
    with pytest.raises(ValidationError):
        fetch(url)


def test_rejects_a_non_string_url():
    with pytest.raises(ValidationError):
        fetch(None)  # type: ignore[arg-type]


def test_content_type_helpers(server):
    server.json_route("/data", {"a": 1})
    server.routes["/image"] = (200, {"Content-Type": "image/png"}, b"\x89PNG")
    server.routes["/feed"] = (200, {"Content-Type": "application/atom+xml"}, b"<feed/>")

    data, image, feed = (get(server.url(path)) for path in ("/data", "/image", "/feed"))

    assert data.is_text and not data.is_html
    assert not image.is_text
    assert feed.is_text
