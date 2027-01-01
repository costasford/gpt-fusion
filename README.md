# gpt-fusion

[![CI](https://github.com/costasford/gpt-fusion/actions/workflows/ci.yml/badge.svg)](https://github.com/costasford/gpt-fusion/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/gpt-fusion.svg)](https://pypi.org/project/gpt-fusion/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Fetch a web page safely, then ask an LLM about it. A small Python library and command-line tool with two dependencies.

```console
$ gpt-fusion ask https://example.com "What is this domain for?"
This domain is for use in documentation examples without needing permission.
```

It does two things:

1. **A safe fetcher.** Code that fetches a URL chosen by a user, a model or a web page can be pointed at `localhost`, a cloud metadata endpoint or the private network (server-side request forgery). `fetch()` refuses those, including through redirects and DNS tricks, and caps how large and how slow a response may be.
2. **A small LLM client.** It speaks the OpenAI chat completions protocol, so it works with OpenAI and with anything compatible: Ollama, LM Studio, vLLM, llama.cpp, Groq, OpenRouter.

`summarize()` and `ask()` join the two.

## Install

```bash
pip install git+https://github.com/costasford/gpt-fusion
```

Version 1.0 is not on PyPI yet: `pip install gpt-fusion` still installs 0.4, which is a different package in all but name. Install from GitHub until 1.0 is released.

Requires Python 3.10 or later. Installs `requests`, `urllib3` 2 and `beautifulsoup4`.

## Quick start

### Command line

```bash
# The readable text of a page (no model involved)
gpt-fusion fetch https://example.com

# Only the elements matching a CSS selector
gpt-fusion fetch https://www.python.org --select h1

# Ask a model. The key is read from the environment.
export OPENAI_API_KEY=sk-...
gpt-fusion summarize https://www.python.org/about/
gpt-fusion ask https://www.python.org/about/ "Who manages the Python license?"
```

With a local model instead (no key needed):

```bash
export OPENAI_BASE_URL=http://localhost:11434/v1   # Ollama
export GPT_FUSION_MODEL=llama3.2
gpt-fusion summarize https://www.python.org/about/ --stream
```

### Python

```python
import gpt_fusion

# Fetch and read a page
page = gpt_fusion.read_page("https://example.com")
print(page.title)   # "Example Domain"
print(page.text)

# Ask a model about it
answer = gpt_fusion.ask("https://example.com", "What is this domain for?")
print(answer)                      # the answer text
print(answer.usage.total_tokens)   # what it cost

# Or use the pieces separately
result = gpt_fusion.fetch("https://example.com")       # bytes, headers, final URL
text = gpt_fusion.extract_text(result.text)            # HTML -> readable text
headings = gpt_fusion.select_text(result.text, "h1")   # text of matching elements

with gpt_fusion.LLMClient() as llm:
    reply = llm.chat("Explain SSRF in one sentence.")
    print(reply.text, reply.usage)

    for piece in llm.stream("Write a haiku about redirects."):
        print(piece, end="", flush=True)
```

## What the fetcher protects against

| Risk | What `fetch()` does |
|---|---|
| A URL pointing at an internal address (`127.0.0.1`, `10.x`, `192.168.x`, `169.254.169.254`, `100.64.x`, `::1`, `fd00::/8`, and the same addresses wrapped in IPv6) | Resolves the host and raises `BlockedURLError` if any address is not public. Nothing is sent. |
| A public URL that redirects to an internal one | Follows redirects itself and checks every hop. |
| DNS rebinding (the name resolves to a public address when checked and an internal one when connecting) | Connects to the address that was checked. |
| A huge or compressed-bomb response | Stops at `max_bytes` (5 MB by default), counted after decompression. |
| A server that answers one byte at a time | `total_timeout` (60 s by default) covers the whole fetch, checked after every network read. |
| Credentials leaking to another site | Headers you pass are sent only to the host you named, not to a redirect target on another host. Proxy settings and `.netrc` are ignored. |
| Non-web schemes (`file:`, `ftp:`, `javascript:`) | Rejected with `ValidationError`, also as redirect targets. |

To fetch from a server you control on a private address, pass `allow_private=True` (or `--allow-private`). That switches the address check off for that call.

### Limits you should know about

- **No JavaScript.** Pages that render their content in the browser come back empty, and `read_page` says so.
- **No proxy support.** A proxy resolves hostnames itself, which would bypass the address check, so proxy environment variables are ignored.
- **Fetches take turns connecting.** Pinning the connection to the checked address is done process-wide, so concurrent `fetch()` calls connect one at a time. Reading the bodies is concurrent.
- **Text extraction is simple.** It drops scripts, styles, navigation and hidden elements and prefers `<main>` or `<article>`. It does not guess which `<div>` is the article.
- **The model reads untrusted text.** `summarize()` and `ask()` tell the model to treat the page as material, not instructions, which reduces but does not eliminate the chance that text on a page steers the answer. They only return text; a page cannot make them do anything else.

## The LLM client

```python
from gpt_fusion import LLMClient

llm = LLMClient()                                    # OpenAI, key from OPENAI_API_KEY
llm = LLMClient(base_url="http://localhost:11434/v1", model="llama3.2")   # Ollama
llm = LLMClient(api_key="...", base_url="https://api.groq.com/openai/v1", model="...")
```

| Setting | Argument | Environment variable | Default |
|---|---|---|---|
| API key | `api_key` | `GPT_FUSION_API_KEY`, then `OPENAI_API_KEY` | none (required only for api.openai.com) |
| API root | `base_url` | `GPT_FUSION_BASE_URL`, then `OPENAI_BASE_URL` | `https://api.openai.com/v1` |
| Model | `model` | `GPT_FUSION_MODEL` | `gpt-4o-mini` |

`chat()` returns a `ChatResult` with `text`, `model`, `finish_reason`, `usage` and the `raw` response. `stream()` yields the reply as it is generated. Both take `temperature`, `max_tokens`, and `extra={...}` for any other request field.

Requests that could not connect, or were answered with 429 or a 5xx status, are retried twice. A request that timed out while the model was answering is not retried, because the first attempt may still be billed.

## Errors

Everything raised on purpose derives from `GPTFusionError`:

| Error | Meaning |
|---|---|
| `ValidationError` | A bad argument: not an http(s) URL, an empty question, an invalid CSS selector. |
| `BlockedURLError` | The URL, or a redirect, points at a non-public address. |
| `FetchError` | The fetch failed: network error, HTTP error status (`.status_code`), too large, too slow, or not a text page. |
| `ConfigurationError` | The LLM client is missing an API key or has a bad `base_url`. |
| `APIError` | The model API failed (`.status_code`). The message includes the provider's own error text. |

The command line prints one line to stderr and exits with 1 for these, and with 2 for usage errors.

## Upgrading from 0.4

1.0 keeps the two parts of 0.4 that matched the project's name and removes the rest. See [CHANGELOG.md](CHANGELOG.md) for the full list.

| 0.4 | 1.0 |
|---|---|
| `scrape(url, selector)` | `select_text(fetch(url).text, selector)`, or `read_page(url).text` for the whole page |
| `ask(prompt)` | `LLMClient().chat(prompt).text` |
| `LLMClient.chat()` returned a `str` | returns a `ChatResult`; use `.text` or `str(result)` |
| `pip install "gpt-fusion[web,llm]"` | `pip install gpt-fusion` |
| text, math and CSV helpers, `TwitterBot`, `TwitchClient`, the FastAPI backend, the project generators | removed; pin `gpt-fusion<1` if you use them |
| Auth UI Kit | moved to [costasford/auth-ui-kit](https://github.com/costasford/auth-ui-kit) |
| Unity scripts, Twitch script | moved to [costasford/prototype-archive](https://github.com/costasford/prototype-archive) |

## Development

```bash
git clone https://github.com/costasford/gpt-fusion.git
cd gpt-fusion
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

pytest            # the tests start their own local HTTP server; no network needed
black src tests
flake8 src tests
```

## License

[MIT](LICENSE)
