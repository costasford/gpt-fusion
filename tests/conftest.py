"""Shared fixtures: a real HTTP server on localhost.

The tests talk to this server over real sockets instead of mocking the HTTP
library, so redirects, size limits, streaming and error bodies are exercised
the way they happen in production.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class Recorded:
    """One request the server received."""

    def __init__(self, method, path, headers, body):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    @property
    def json(self):
        return json.loads(self.body)


class LocalServer:
    """Routes are ``path -> (status, headers, body)`` or ``path -> callable``.

    A callable receives the request handler and writes the whole response
    itself, for tests that need to trickle or stream.
    """

    def __init__(self):
        self.routes = {}
        self.requests = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                server.requests.append(
                    Recorded(self.command, self.path, dict(self.headers), body)
                )
                route = server.routes.get(self.path.split("?")[0])
                if route is None:
                    route = (404, {"Content-Type": "text/plain"}, b"not found")
                if callable(route):
                    route(self)
                    return
                status, headers, payload = route
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                if (
                    "Content-Length" not in headers
                    and "Transfer-Encoding" not in headers
                ):
                    self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = do_POST = _handle

            def log_message(self, *args):
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )
        self._thread.start()

    def url(self, path="/", host="127.0.0.1"):
        return f"http://{host}:{self.port}{path}"

    def html(self, path, markup, status=200, content_type="text/html; charset=utf-8"):
        body = markup.encode("utf-8") if isinstance(markup, str) else markup
        self.routes[path] = (status, {"Content-Type": content_type}, body)
        return self.url(path)

    def redirect(self, path, location, status=302):
        self.routes[path] = (status, {"Location": location}, b"")
        return self.url(path)

    def json_route(self, path, payload, status=200):
        self.routes[path] = (
            status,
            {"Content-Type": "application/json"},
            json.dumps(payload).encode(),
        )
        return self.url(path)

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def server():
    local = LocalServer()
    yield local
    local.close()


@pytest.fixture
def no_llm_env(monkeypatch):
    """Clear every environment variable the LLM client reads."""
    for name in (
        "GPT_FUSION_API_KEY",
        "OPENAI_API_KEY",
        "GPT_FUSION_BASE_URL",
        "OPENAI_BASE_URL",
        "GPT_FUSION_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


def chat_reply(text, model="test-model", finish_reason="stop", usage=(12, 5)):
    """A minimal chat completion body."""
    return {
        "id": "chatcmpl-test",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": usage[0],
            "completion_tokens": usage[1],
            "total_tokens": sum(usage),
        },
    }
