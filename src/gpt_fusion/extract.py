"""Turn HTML into readable text.

This is deliberately simple: it drops what is never content (scripts,
styles, navigation, hidden elements), prefers the page's ``<main>`` or
``<article>`` when there is one, and keeps block structure as line breaks.
It is not a readability algorithm and does not try to guess which ``<div>``
is the article.
"""

from __future__ import annotations

import re
from typing import Optional, Union

from bs4 import BeautifulSoup, NavigableString, Tag

from .exceptions import ValidationError

__all__ = ["extract_text", "extract_title", "select_text"]

HTML = Union[str, bytes]

# Never content.
_DROPPED_TAGS = (
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "canvas",
    "iframe",
    "object",
    "embed",
    "head",
)
# Page furniture: dropped when looking for the main content.
_FURNITURE_TAGS = ("nav", "aside")

# Elements that start on their own line.
_BLOCK_TAGS = frozenset(
    "address article aside blockquote dd details div dl dt fieldset figcaption "
    "figure footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre "
    "section summary table tr ul".split()
)

_WHITESPACE = re.compile(r"\s+")
_SPACES = re.compile(r"[ \t\r\f\v]+")
# Marks a line that came from <pre>, whose leading spaces must survive.
_PRE = "\x00"


def extract_text(html: HTML, *, main_content: bool = True) -> str:
    """Return the readable text of an HTML document.

    Each block element (paragraph, heading, list item, table row) becomes
    one line; list items start with ``- ``. Text inside ``<pre>`` keeps its
    line breaks.

    Args:
        html: The document, as a string or as bytes. Bytes are decoded using
            the document's own ``<meta charset>`` when it has one.
        main_content: Read only ``<main>`` (or ``<article>``) when the page
            has one, and skip ``<nav>`` and ``<aside>``. Set to False to get
            the text of the whole body.
    """
    soup = _parse(html)
    for tag in soup.find_all(_DROPPED_TAGS):
        tag.decompose()
    for tag in soup.find_all(_is_hidden):
        tag.decompose()

    root: Tag = soup.body or soup
    if main_content:
        for tag in soup.find_all(_FURNITURE_TAGS):
            tag.decompose()
        root = (
            soup.find("main")
            or soup.find(attrs={"role": "main"})
            or soup.find("article")
            or root
        )

    return _render(root)


def extract_title(html: HTML) -> Optional[str]:
    """Return the document's ``<title>``, or its first ``<h1>``, or None."""
    soup = _parse(html)
    for tag in (soup.title, soup.find("h1")):
        if tag is not None:
            title = _WHITESPACE.sub(" ", tag.get_text()).strip()
            if title:
                return title
    return None


def select_text(html: HTML, css_selector: str) -> list[str]:
    """Return the text of each element matching *css_selector*.

    When one match contains another (``div`` matches a ``div`` inside a
    ``div``), only the outer element is returned, so no text appears twice.
    """
    if not isinstance(css_selector, str) or not css_selector.strip():
        raise ValidationError("css_selector must be a non-empty string")
    soup = _parse(html)
    try:
        matches = soup.select(css_selector)
    except Exception as error:  # soupsieve raises its own SelectorSyntaxError
        raise ValidationError(f"Not a valid CSS selector: {css_selector!r}") from error

    matched = {id(tag) for tag in matches}
    outermost = [
        tag
        for tag in matches
        if not any(id(parent) in matched for parent in tag.parents)
    ]
    texts = (_render(tag) for tag in outermost)
    return [text for text in texts if text]


def _parse(html: HTML) -> BeautifulSoup:
    if not isinstance(html, (str, bytes)):
        raise ValidationError("html must be a str or bytes")
    return BeautifulSoup(html, "html.parser")


def _is_hidden(tag: Tag) -> bool:
    return tag.has_attr("hidden") or tag.get("aria-hidden") == "true"


def _render(root: Tag) -> str:
    parts: list[str] = []
    _walk(root, parts, preformatted=False)
    lines = []
    for line in "".join(parts).split("\n"):
        if line.startswith(_PRE):
            line = line.replace(_PRE, "").rstrip()  # keep the indentation
        else:
            line = _SPACES.sub(" ", line.replace(_PRE, "")).strip()
        if line.strip() and line.strip() != "-":  # "-" alone is an empty list item
            lines.append(line)
    return "\n".join(lines)


def _walk(node: Tag, parts: list[str], preformatted: bool) -> None:
    for child in node.children:
        if isinstance(child, NavigableString):
            if type(child) is not NavigableString:
                continue  # comments, doctype, CDATA
            text = str(child)
            if preformatted:
                parts.append(text.replace("\n", "\n" + _PRE))
            else:
                parts.append(_WHITESPACE.sub(" ", text))
        elif isinstance(child, Tag):
            name = child.name
            if name == "br":
                parts.append("\n" + _PRE if preformatted else "\n")
                continue
            block = name in _BLOCK_TAGS
            if block:
                parts.append("\n")
            if name == "li":
                parts.append("- ")
            if name == "pre":
                parts.append(_PRE)
            _walk(child, parts, preformatted or name == "pre")
            if name in ("td", "th"):
                parts.append(" ")
            if block:
                parts.append("\n")
