# Changelog

## 1.0.0

gpt-fusion now does one thing: fetch a web page safely and ask an LLM about it. Earlier versions collected unrelated helpers under an AI-sounding name; 1.0 keeps the two parts that fit it, finishes them, and removes the rest. This is a breaking release. If you depend on something removed, pin `gpt-fusion<1`.

### Added

- `fetch(url)`: the safe fetcher as a first-class function. Returns a `FetchResult` with the body, headers, final URL and decoded text.
- `read_page(url)`: fetch a page and return its title and readable text.
- `summarize(url)` and `ask(url, question)`: fetch a page and ask a model about it.
- `extract_text(html)`, `extract_title(html)`, `select_text(html, css)`.
- A command line: `gpt-fusion fetch`, `gpt-fusion summarize`, `gpt-fusion ask`.
- `LLMClient.stream()`: receive the reply as it is generated.
- `LLMClient.chat()` returns a `ChatResult` with token `usage`, `finish_reason`, the model name and the raw response.
- `max_bytes` (size limit after decompression) and `total_timeout` (time limit for the whole fetch).
- Type information is shipped (`py.typed`).

### Fixed

- **Security:** the address filter let carrier-grade NAT addresses (`100.64.0.0/10`) through. It now also requires an address to be globally routable, and unwraps IPv4 addresses embedded in IPv6 (IPv4-mapped and 6to4).
- **Security:** proxy environment variables and `.netrc` are ignored, since a proxy resolves hostnames itself and would bypass the address check.
- **Security:** request headers passed by the caller are no longer forwarded to a redirect target on a different host.
- Lookups of other hostnames made while a connection is pinned are checked too, instead of passing through unchecked.
- `LLMClient` no longer demands an API key for local or third-party endpoints. Only api.openai.com requires one.
- API errors now include the provider's own message and the HTTP status. Previously the message was discarded, and after retries ran out the status was lost as well.
- A request that timed out while the model was answering is no longer retried, which could bill the same request twice.
- `temperature` is sent only when given. It was always sent as 0.7, which some models reject.
- Extracting a page's text no longer repeats text once per enclosing element.
- Errors from `requests` no longer escape; network failures raise `FetchError` or `APIError`.
- `pip install gpt-fusion` installs what the package needs. The fetcher and the client used to require extras.

### Changed

- `scrape(url, selector)` is replaced by `fetch()` with `select_text()`, or `read_page()`.
- `ask(prompt)` (a one-shot chat helper) is replaced by `LLMClient().chat(prompt)`. `ask` is now `ask(url, question)`.
- Refused addresses raise `BlockedURLError` instead of `ValidationError`.
- The `gpt-fusion` command is the new command line. It used to run the project generator.
- Requires `requests>=2.31`, `urllib3>=2.0` and `beautifulsoup4>=4.11`.

### Removed

- Text helpers (`word_count`, `is_palindrome`, ...), arithmetic helpers, CSV statistics, `greet`.
- `TwitterBot`, `TwitchClient`, the FastAPI backend, `minify_dir`, the project list.
- The project generators (`create_csv_app`, `create_tailwind_ui`, `create_fullstack_app`).
- The configuration module, and the `SecurityError` and `DataError` exceptions, none of which the remaining code used.
- The extras `web`, `llm`, `backend`, `twitter`, `build` and `all`.
- The Auth UI Kit, which now lives at [costasford/auth-ui-kit](https://github.com/costasford/auth-ui-kit).
- The Unity scripts and the Twitch script, which now live at [costasford/prototype-archive](https://github.com/costasford/prototype-archive).

## 0.4.4 and earlier

See the [GitHub releases](https://github.com/costasford/gpt-fusion/releases).
