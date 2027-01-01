---
layout: default
title: gpt-fusion - fetch web pages safely and ask an LLM about them
description: A small Python library and command-line tool. An SSRF-guarded, size- and time-limited web fetcher, plus a client for any OpenAI-compatible model.
---

<section class="py-16 sm:py-24 bg-gradient-to-b from-blue-50 to-white dark:from-gray-800 dark:to-gray-900 text-center">
  <div class="max-w-3xl mx-auto px-4 sm:px-6 lg:px-8">
    <h1 class="text-4xl sm:text-5xl font-extrabold tracking-tight mb-4">
      <span class="bg-gradient-to-r from-blue-600 to-purple-600 bg-clip-text text-transparent">gpt-fusion</span>
    </h1>
    <p class="text-lg text-gray-600 dark:text-gray-400 max-w-xl mx-auto mb-6">
      Fetch a web page safely, then ask an LLM about it. A small Python library and command-line tool.
    </p>

    <div class="flex flex-wrap items-center justify-center gap-2 mb-8">
      <a href="https://github.com/costasford/gpt-fusion/actions/workflows/ci.yml"><img class="h-5" src="https://github.com/costasford/gpt-fusion/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
      <a href="https://pypi.org/project/gpt-fusion/"><img class="h-5" src="https://img.shields.io/pypi/v/gpt-fusion.svg" alt="Version on PyPI"></a>
      <a href="https://www.python.org/downloads/"><img class="h-5" src="https://img.shields.io/badge/python-3.10%2B-blue.svg" alt="Python 3.10 or later"></a>
      <a href="https://github.com/costasford/gpt-fusion/blob/main/LICENSE"><img class="h-5" src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
    </div>

    <div class="flex flex-wrap items-center justify-center gap-3">
      <code class="bg-gray-900 text-green-400 px-5 py-2.5 rounded-lg font-mono text-sm">pip install git+https://github.com/costasford/gpt-fusion</code>
      <a href="https://github.com/costasford/gpt-fusion" class="border border-gray-300 dark:border-gray-600 px-5 py-2.5 rounded-lg font-medium hover:bg-gray-50 dark:hover:bg-gray-800 transition">View on GitHub</a>
    </div>
    <p class="text-sm text-gray-500 dark:text-gray-400 mt-4">
      Version 1.0 is not on PyPI yet, so <code>pip install gpt-fusion</code> still gives 0.4. Install from GitHub for now.
    </p>
  </div>
</section>

<section id="usage" class="py-16">
  <div class="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8">

<div class="prose dark:prose-invert max-w-none" markdown="1">

## From the command line

```console
$ gpt-fusion ask https://example.com "What is this domain for?"
This domain is for use in documentation examples without needing permission.

$ gpt-fusion fetch https://www.python.org --select h1
Functions Defined
Compound Data Types
...

$ gpt-fusion fetch http://localhost:8080/admin
gpt-fusion: error: Refusing to fetch from 'localhost': it resolves to ::1, a loopback address
```

The API key is read from `OPENAI_API_KEY`. For a local model, point it at the server instead and no key is needed:

```bash
export OPENAI_BASE_URL=http://localhost:11434/v1   # Ollama
export GPT_FUSION_MODEL=llama3.2
gpt-fusion summarize https://www.python.org/about/ --stream
```

## From Python

```python
import gpt_fusion

page = gpt_fusion.read_page("https://example.com")
print(page.title, page.text)

answer = gpt_fusion.ask("https://example.com", "What is this domain for?")
print(answer, answer.usage.total_tokens)

with gpt_fusion.LLMClient() as llm:
    for piece in llm.stream("Explain SSRF in two sentences."):
        print(piece, end="", flush=True)
```

</div>

  </div>
</section>

<section id="safety" class="py-16 bg-gray-50 dark:bg-gray-800/50">
  <div class="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
    <h2 class="text-3xl font-bold text-center mb-3">What the fetcher protects against</h2>
    <p class="text-center text-gray-600 dark:text-gray-400 max-w-2xl mx-auto mb-10">
      Code that fetches a URL chosen by a user, a model or another web page can be pointed at things it should never reach.
    </p>

    <div class="grid md:grid-cols-2 lg:grid-cols-3 gap-6">
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">Internal addresses</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">Loopback, private ranges, link-local and cloud metadata addresses are refused before anything is sent, including when written as IPv6.</p>
      </div>
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">Redirects</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">A public page that redirects somewhere internal is caught: every hop is checked, not only the first URL.</p>
      </div>
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">DNS rebinding</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">The connection goes to the address that was checked, so a name that changes its answer between the check and the connection gains nothing.</p>
      </div>
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">Oversized responses</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">Bodies are capped at 5 MB by default, measured after decompression, so a small compressed file cannot unpack into gigabytes.</p>
      </div>
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">Slow servers</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">A time limit covers the whole fetch and is checked after every network read, so a server sending one byte at a time cannot hold the caller.</p>
      </div>
      <div class="demo-card bg-white dark:bg-gray-800 rounded-xl shadow-lg p-6">
        <h3 class="font-bold mb-2">Leaked credentials</h3>
        <p class="text-sm text-gray-600 dark:text-gray-400">Headers you pass go only to the host you named. Proxy settings and stored <code>.netrc</code> credentials are ignored.</p>
      </div>
    </div>

    <p class="text-center text-sm text-gray-600 dark:text-gray-400 max-w-2xl mx-auto mt-10">
      It does not run JavaScript, does not support proxies, and its text extraction is deliberately simple.
      The <a class="text-blue-600 dark:text-blue-400 underline" href="https://github.com/costasford/gpt-fusion#limits-you-should-know-about">README lists the limits</a>.
    </p>
  </div>
</section>

<section class="py-16">
  <div class="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8">

<div class="prose dark:prose-invert max-w-none" markdown="1">

## Works with any OpenAI-compatible model

The client speaks the chat completions protocol, so the same code talks to OpenAI, Ollama, LM Studio, vLLM, llama.cpp, Groq or OpenRouter. Set `base_url` (or `OPENAI_BASE_URL`) and a model name.

It returns token usage with every reply, streams when asked, retries overloaded servers, and reports the provider's own error message when a request fails.

## Moved out of this project

Versions before 1.0 also carried unrelated examples. They have their own homes now:

- [Auth UI Kit](https://github.com/costasford/auth-ui-kit): sign-in pages in HTML, Tailwind CSS and Firebase Authentication.
- [Prototype archive](https://github.com/costasford/prototype-archive): Unity C# game scripts and a Twitch script.

The [changelog](https://github.com/costasford/gpt-fusion/blob/main/CHANGELOG.md) lists everything that changed in 1.0 and how to upgrade from 0.4.

</div>

  </div>
</section>
