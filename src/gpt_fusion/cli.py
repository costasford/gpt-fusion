"""The ``gpt-fusion`` command.

gpt-fusion fetch URL            print a page's readable text
gpt-fusion summarize URL        summarize a page with a model
gpt-fusion ask URL "question"   ask a model a question about a page
"""

from __future__ import annotations

import argparse
import sys
from typing import Optional, Sequence

from ._version import __version__
from .exceptions import GPTFusionError
from .extract import select_text
from .fetcher import DEFAULT_MAX_BYTES, DEFAULT_TIMEOUT, fetch
from .llm import LLMClient
from .pages import DEFAULT_MAX_CHARS, SUMMARY_TASK, build_messages, read_page, to_page

KEY_HELP = "The API key is read from $OPENAI_API_KEY."
SUMMARY_HELP = "what to ask for instead of the default summary"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gpt-fusion",
        description=(
            "Fetch web pages safely and ask an OpenAI-compatible model about them."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"gpt-fusion {__version__}"
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", required=True)

    fetching = argparse.ArgumentParser(add_help=False)
    fetching.add_argument(
        "url", metavar="URL", help="the page to fetch (http or https)"
    )
    fetching.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help="connect/read timeout (default: %(default)g)",
    )
    fetching.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        metavar="N",
        help="largest page accepted, in bytes (default: %(default)d)",
    )
    fetching.add_argument(
        "--allow-private",
        action="store_true",
        help="allow localhost and private network addresses (off by default)",
    )

    asking = argparse.ArgumentParser(add_help=False)
    asking.add_argument(
        "--model", help="model name (default: $GPT_FUSION_MODEL or gpt-4o-mini)"
    )
    asking.add_argument(
        "--base-url",
        metavar="URL",
        help="API root (default: $OPENAI_BASE_URL or OpenAI)",
    )
    asking.add_argument(
        "--max-chars",
        type=int,
        default=DEFAULT_MAX_CHARS,
        metavar="N",
        help="how much page text to give the model (default: %(default)d)",
    )
    asking.add_argument(
        "--stream", action="store_true", help="print the answer as it is generated"
    )

    fetch_command = commands.add_parser(
        "fetch",
        parents=[fetching],
        help="print a page's readable text",
        description="Print a page's readable text.",
    )
    output = fetch_command.add_mutually_exclusive_group()
    output.add_argument(
        "--raw", action="store_true", help="print the response body as received"
    )
    output.add_argument(
        "--select",
        metavar="CSS",
        help="print only the text of elements matching this CSS selector",
    )
    fetch_command.set_defaults(run=_run_fetch)

    summarize_command = commands.add_parser(
        "summarize",
        parents=[fetching, asking],
        help="summarize a page with a model",
        description="Summarize a page with a model. " + KEY_HELP,
    )
    summarize_command.add_argument("--instructions", metavar="TEXT", help=SUMMARY_HELP)
    summarize_command.set_defaults(run=_run_summarize)

    ask_command = commands.add_parser(
        "ask",
        parents=[fetching, asking],
        help="ask a model a question about a page",
        description="Ask a model a question about a page. " + KEY_HELP,
    )
    ask_command.add_argument(
        "question", metavar="QUESTION", help="what to ask about the page"
    )
    ask_command.set_defaults(run=_run_ask)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line. Returns the process exit code."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        if stream.isatty():
            # A console that cannot show a character prints "?" for it
            # instead of crashing halfway through a page.
            reconfigure(errors="replace")
        else:
            # Piped or redirected output is UTF-8 on every platform, so web
            # text survives intact (Windows would otherwise use a legacy
            # code page).
            reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    try:
        args.run(args)
    except GPTFusionError as error:
        print(f"gpt-fusion: error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


def _fetch_options(args: argparse.Namespace) -> dict:
    return {
        "timeout": args.timeout,
        "max_bytes": args.max_bytes,
        "allow_private": args.allow_private,
    }


def _run_fetch(args: argparse.Namespace) -> None:
    result = fetch(args.url, **_fetch_options(args))
    if args.raw:
        print(result.text)
    elif args.select:
        for text in select_text(
            result.content if result.encoding is None else result.text, args.select
        ):
            print(text)
    else:
        print(to_page(result, max_chars=sys.maxsize).text)


def _run_summarize(args: argparse.Namespace) -> None:
    _run_task(args, args.instructions or SUMMARY_TASK)


def _run_ask(args: argparse.Namespace) -> None:
    _run_task(args, args.question)


def _run_task(args: argparse.Namespace, task: str) -> None:
    with LLMClient(base_url=args.base_url, model=args.model) as client:
        page = read_page(args.url, max_chars=args.max_chars, **_fetch_options(args))
        messages = build_messages(page, task)
        if args.stream:
            for piece in client.stream(messages):
                print(piece, end="", flush=True)
            print()
        else:
            print(client.chat(messages).text)
        if page.truncated:
            print(
                "gpt-fusion: note: the page was longer than "
                f"{args.max_chars} characters; "
                "only its beginning was read (raise --max-chars to read more)",
                file=sys.stderr,
            )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
