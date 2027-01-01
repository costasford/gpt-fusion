"""LLMClient against a local server that speaks the chat completions API."""

from __future__ import annotations

import json
import time

import pytest

from gpt_fusion import (
    APIError,
    ChatResult,
    ConfigurationError,
    LLMClient,
    Usage,
    ValidationError,
)

from .conftest import chat_reply

PATH = "/v1/chat/completions"


@pytest.fixture
def client(server, no_llm_env):
    with LLMClient(
        base_url=server.url("/v1"), model="test-model", max_retries=0
    ) as llm:
        yield llm


def sse(handler, events):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.end_headers()
    for event in events:
        line = event if isinstance(event, str) else "data: " + json.dumps(event)
        handler.wfile.write((line + "\n\n").encode("utf-8"))
        handler.wfile.flush()


def delta(text):
    return {"choices": [{"index": 0, "delta": {"content": text}}]}


def test_chat_returns_the_reply_with_usage(server, client):
    server.json_route(PATH, chat_reply("Hello there", usage=(12, 5)))

    result = client.chat("Say hello")

    assert isinstance(result, ChatResult)
    assert result.text == "Hello there"
    assert str(result) == "Hello there"
    assert result.model == "test-model"
    assert result.finish_reason == "stop"
    assert result.usage == Usage(prompt_tokens=12, completion_tokens=5, total_tokens=17)
    assert result.raw["id"] == "chatcmpl-test"


def test_a_string_is_sent_as_one_user_message(server, client):
    server.json_route(PATH, chat_reply("ok"))

    client.chat("What is 2+2?")

    sent = server.requests[0].json
    assert sent == {
        "model": "test-model",
        "messages": [{"role": "user", "content": "What is 2+2?"}],
    }


def test_optional_parameters_are_sent_only_when_given(server, client):
    server.json_route(PATH, chat_reply("ok"))
    messages = [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Hi"},
    ]

    client.chat(
        messages,
        model="other-model",
        temperature=0.2,
        max_tokens=50,
        extra={"top_p": 0.9},
    )

    assert server.requests[0].json == {
        "model": "other-model",
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 50,
        "top_p": 0.9,
    }


def test_the_api_key_is_sent_as_a_bearer_token(server, no_llm_env):
    server.json_route(PATH, chat_reply("ok"))

    with LLMClient(api_key="sk-test-123", base_url=server.url("/v1")) as llm:
        llm.chat("hi")

    assert server.requests[0].headers["Authorization"] == "Bearer sk-test-123"


def test_a_local_server_needs_no_api_key(server, no_llm_env):
    server.json_route(PATH, chat_reply("local reply"))

    with LLMClient(base_url=server.url("/v1")) as llm:
        assert llm.chat("hi").text == "local reply"

    assert "Authorization" not in server.requests[0].headers


def test_openai_without_a_key_fails_before_any_request(no_llm_env):
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        LLMClient()


def test_settings_come_from_the_environment(server, no_llm_env, monkeypatch):
    server.json_route(PATH, chat_reply("ok"))
    monkeypatch.setenv("OPENAI_BASE_URL", server.url("/v1/"))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")
    monkeypatch.setenv("GPT_FUSION_MODEL", "env-model")

    with LLMClient() as llm:
        llm.chat("hi")

    request = server.requests[0]
    assert request.path == PATH
    assert request.headers["Authorization"] == "Bearer sk-from-env"
    assert request.json["model"] == "env-model"


def test_arguments_win_over_the_environment(server, no_llm_env, monkeypatch):
    server.json_route(PATH, chat_reply("ok"))
    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-env")

    with LLMClient(
        api_key="sk-argument", base_url=server.url("/v1"), model="arg-model"
    ) as llm:
        llm.chat("hi")

    assert server.requests[0].headers["Authorization"] == "Bearer sk-argument"
    assert server.requests[0].json["model"] == "arg-model"


def test_the_key_never_appears_in_the_repr(no_llm_env):
    llm = LLMClient(api_key="sk-very-secret", base_url="http://localhost:11434/v1")

    assert "sk-very-secret" not in repr(llm)
    assert "localhost:11434" in repr(llm)


@pytest.mark.parametrize(
    "base_url", ["localhost:11434/v1", "ftp://example.com/v1", "not a url"]
)
def test_rejects_a_base_url_that_is_not_http(base_url, no_llm_env):
    with pytest.raises(ConfigurationError):
        LLMClient(base_url=base_url)


def test_the_providers_error_message_is_reported(server, client):
    server.json_route(
        PATH,
        {
            "error": {
                "message": "The model `gpt-9` does not exist",
                "type": "invalid_request_error",
            }
        },
        status=404,
    )

    with pytest.raises(APIError) as raised:
        client.chat("hi")

    assert raised.value.status_code == 404
    assert "The model `gpt-9` does not exist" in str(raised.value)


@pytest.mark.parametrize(
    "body, expected",
    [
        (
            {"error": "model 'llama9' not found"},
            "model 'llama9' not found",
        ),  # Ollama's shape
        ({"message": "Invalid API key"}, "Invalid API key"),
        ({"detail": "Not authenticated"}, "Not authenticated"),
    ],
)
def test_other_error_shapes_are_reported_too(server, client, body, expected):
    server.json_route(PATH, body, status=401)

    with pytest.raises(APIError, match=expected) as raised:
        client.chat("hi")

    assert raised.value.status_code == 401


def test_a_non_json_error_page_is_reported(server, client):
    server.html(PATH, "<html><body>502 Bad Gateway</body></html>", status=502)

    with pytest.raises(APIError, match="502 Bad Gateway") as raised:
        client.chat("hi")

    assert raised.value.status_code == 502


def test_the_api_key_is_not_in_error_messages(server, no_llm_env):
    server.json_route(
        PATH, {"error": {"message": "Incorrect API key provided"}}, status=401
    )

    with LLMClient(
        api_key="sk-very-secret", base_url=server.url("/v1"), max_retries=0
    ) as llm:
        with pytest.raises(APIError) as raised:
            llm.chat("hi")

    assert "sk-very-secret" not in str(raised.value)


def test_a_success_that_is_not_json_is_an_error(server, client):
    server.html(PATH, "<html>a web page, not an API</html>")

    with pytest.raises(APIError, match="did not return JSON"):
        client.chat("hi")


def test_a_json_body_without_choices_is_an_error(server, client):
    server.json_route(PATH, {"object": "list", "data": []})

    with pytest.raises(APIError, match="Unexpected response"):
        client.chat("hi")


def test_missing_usage_is_none_and_null_content_is_empty(server, client):
    server.json_route(
        PATH, {"choices": [{"message": {"role": "assistant", "content": None}}]}
    )

    result = client.chat("hi")

    assert result.text == ""
    assert result.usage is None and result.model is None


def test_a_server_that_is_down_is_an_api_error(server, no_llm_env):
    url = server.url("/v1")
    server.close()

    with LLMClient(base_url=url, max_retries=0, timeout=0.5) as llm:
        with pytest.raises(APIError, match="Could not connect|timed out"):
            llm.chat("hi")


def test_a_slow_answer_times_out_and_is_not_retried(server, no_llm_env):
    def slow(handler):
        time.sleep(1.0)

    server.routes[PATH] = slow

    with LLMClient(base_url=server.url("/v1"), max_retries=2, timeout=0.3) as llm:
        with pytest.raises(APIError, match="timed out"):
            llm.chat("hi")

    # A second attempt could mean paying for the same answer twice.
    assert len(server.requests) == 1


def test_retries_when_the_server_is_overloaded(server, no_llm_env):
    calls = []

    def flaky(handler):
        calls.append(1)
        status, payload = (
            (503, {"error": {"message": "overloaded"}})
            if len(calls) == 1
            else (200, chat_reply("recovered"))
        )
        data = json.dumps(payload).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    server.routes[PATH] = flaky

    with LLMClient(base_url=server.url("/v1"), max_retries=1) as llm:
        assert llm.chat("hi").text == "recovered"

    assert len(calls) == 2


def test_when_retries_run_out_the_last_error_is_reported(server, no_llm_env):
    server.json_route(
        PATH, {"error": {"message": "Rate limit reached for requests"}}, status=429
    )

    with LLMClient(base_url=server.url("/v1"), max_retries=1) as llm:
        with pytest.raises(APIError, match="Rate limit reached") as raised:
            llm.chat("hi")

    assert raised.value.status_code == 429
    assert len(server.requests) == 2


@pytest.mark.parametrize(
    "messages", ["", "   ", [], [{"role": "user"}], ["just a string"], 42, None]
)
def test_rejects_malformed_messages_without_calling_the_api(server, client, messages):
    with pytest.raises(ValidationError):
        client.chat(messages)

    assert server.requests == []


def test_stream_yields_the_reply_in_pieces(server, client):
    events = [
        ": keep-alive comment",
        {"choices": [{"index": 0, "delta": {"role": "assistant"}}]},
        delta("Hel"),
        delta("lo, "),
        delta("wörld"),
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {
            "choices": [],
            "usage": {"prompt_tokens": 3, "completion_tokens": 3, "total_tokens": 6},
        },
        "data: [DONE]",
        delta("never read"),
    ]
    server.routes[PATH] = lambda handler: sse(handler, events)

    pieces = list(client.stream("hi"))

    assert pieces == ["Hel", "lo, ", "wörld"]
    assert server.requests[0].json["stream"] is True


def test_stream_reports_an_error_sent_in_the_stream(server, client):
    server.routes[PATH] = lambda handler: sse(
        handler, [delta("partial"), {"error": {"message": "context length exceeded"}}]
    )

    received = []
    with pytest.raises(APIError, match="context length exceeded"):
        for piece in client.stream("hi"):
            received.append(piece)

    assert received == ["partial"]


def test_stream_reports_an_http_error_before_the_first_piece(server, client):
    server.json_route(PATH, {"error": {"message": "Invalid model"}}, status=400)

    with pytest.raises(APIError, match="Invalid model"):
        next(client.stream("hi"))


def test_stream_reports_a_malformed_event(server, client):
    server.routes[PATH] = lambda handler: sse(handler, ["data: {not json"])

    with pytest.raises(APIError, match="Malformed event"):
        list(client.stream("hi"))


def test_close_can_be_called_twice_and_the_client_reused(server, client):
    server.json_route(PATH, chat_reply("ok"))

    client.chat("hi")
    client.close()
    client.close()

    assert client.chat("again").text == "ok"
