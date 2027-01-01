from __future__ import annotations

import subprocess
import sys

import pytest

import gpt_fusion
from gpt_fusion.cli import main

from .conftest import chat_reply

API = "/v1/chat/completions"
PAGE = "<html><head><title>Bolts</title></head><body><main><h1>Bolts</h1><p class='price'>40 cents</p></main></body></html>"


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_fetch_prints_the_readable_text(server, capsys):
    code, out, err = run(
        capsys, "fetch", server.html("/bolts", PAGE), "--allow-private"
    )

    assert (code, out, err) == (0, "Bolts\n40 cents\n", "")


def test_fetch_raw_prints_the_body(server, capsys):
    code, out, _ = run(
        capsys, "fetch", server.html("/bolts", PAGE), "--allow-private", "--raw"
    )

    assert code == 0
    assert out.strip() == PAGE


def test_fetch_select_prints_matching_elements(server, capsys):
    code, out, _ = run(
        capsys,
        "fetch",
        server.html("/bolts", PAGE),
        "--allow-private",
        "--select",
        "p.price",
    )

    assert (code, out) == (0, "40 cents\n")


def test_an_internal_url_is_refused_with_a_one_line_error(server, capsys):
    code, out, err = run(capsys, "fetch", server.html("/bolts", PAGE))

    assert code == 1
    assert out == ""
    assert err.startswith("gpt-fusion: error: Refusing to fetch")
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1
    assert server.requests == []


def test_a_missing_page_is_an_error(server, capsys):
    code, _, err = run(capsys, "fetch", server.url("/nope"), "--allow-private")

    assert code == 1
    assert "HTTP 404" in err


def test_ask_prints_the_answer(server, capsys, no_llm_env):
    server.json_route(API, chat_reply("Forty cents."))
    url = server.html("/bolts", PAGE)

    code, out, err = run(
        capsys,
        "ask",
        url,
        "How much?",
        "--allow-private",
        "--base-url",
        server.url("/v1"),
        "--model",
        "cli-model",
    )

    assert (code, out, err) == (0, "Forty cents.\n", "")
    request = [r for r in server.requests if r.method == "POST"][0].json
    assert request["model"] == "cli-model"
    assert request["messages"][1]["content"].endswith("How much?")


def test_summarize_streams_when_asked(server, capsys, no_llm_env):
    def stream(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        for piece in ("A page ", "about bolts."):
            handler.wfile.write(
                ('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % piece).encode()
            )
        handler.wfile.write(b"data: [DONE]\n\n")

    server.routes[API] = stream
    url = server.html("/bolts", PAGE)

    code, out, _ = run(
        capsys,
        "summarize",
        url,
        "--allow-private",
        "--base-url",
        server.url("/v1"),
        "--stream",
    )

    assert (code, out) == (0, "A page about bolts.\n")


def test_summarize_notes_when_the_page_was_cut(server, capsys, no_llm_env):
    server.json_route(API, chat_reply("Summary."))
    url = server.html("/long", "<p>" + "word " * 500 + "</p>")

    code, out, err = run(
        capsys,
        "summarize",
        url,
        "--allow-private",
        "--base-url",
        server.url("/v1"),
        "--max-chars",
        "100",
    )

    assert (code, out) == (0, "Summary.\n")
    assert "longer than 100 characters" in err


def test_a_missing_api_key_is_explained(server, capsys, no_llm_env):
    code, _, err = run(
        capsys, "summarize", server.html("/bolts", PAGE), "--allow-private"
    )

    assert code == 1
    assert "OPENAI_API_KEY" in err
    assert server.requests == []


def test_an_api_error_is_reported(server, capsys, no_llm_env):
    server.json_route(API, {"error": {"message": "model not found"}}, status=404)

    code, _, err = run(
        capsys,
        "ask",
        server.html("/bolts", PAGE),
        "Q?",
        "--allow-private",
        "--base-url",
        server.url("/v1"),
    )

    assert code == 1
    assert "model not found" in err


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["fetch"],
        ["ask", "http://example.com"],
        ["nonsense"],
        ["fetch", "u", "--raw", "--select", "p"],
    ],
)
def test_usage_errors_exit_with_2(argv, capsys):
    with pytest.raises(SystemExit) as raised:
        main(argv)

    assert raised.value.code == 2
    assert "usage: gpt-fusion" in capsys.readouterr().err


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as raised:
        main(["--version"])

    assert raised.value.code == 0
    assert capsys.readouterr().out.strip() == f"gpt-fusion {gpt_fusion.__version__}"


def test_runs_as_a_module():
    completed = subprocess.run(
        [sys.executable, "-m", "gpt_fusion", "--version"],
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0
    assert completed.stdout.strip() == f"gpt-fusion {gpt_fusion.__version__}"


def test_the_public_names_all_exist():
    for name in gpt_fusion.__all__:
        assert hasattr(gpt_fusion, name), name
