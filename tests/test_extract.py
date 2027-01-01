from __future__ import annotations

import pytest

from gpt_fusion import ValidationError, extract_text, extract_title, select_text

ARTICLE = """
<!doctype html>
<html>
  <head>
    <title>  Quarterly   report </title>
    <style>body { color: red }</style>
    <script>var tracking = "do not show";</script>
  </head>
  <body>
    <nav><a href="/">Home</a> <a href="/about">About</a></nav>
    <main>
      <h1>Quarterly report</h1>
      <p>Revenue rose <b>12%</b> over the
         previous quarter.</p>
      <ul><li>North: up</li><li>South: <em>flat</em></li></ul>
      <!-- draft note: remove before publishing -->
      <div hidden>internal only</div>
      <span aria-hidden="true">decorative</span>
    </main>
    <aside>Related links</aside>
    <footer>Copyright</footer>
  </body>
</html>
"""


def test_keeps_the_content_and_drops_the_rest():
    assert extract_text(ARTICLE) == (
        "Quarterly report\n"
        "Revenue rose 12% over the previous quarter.\n"
        "- North: up\n"
        "- South: flat"
    )


def test_whole_body_when_main_content_is_off():
    text = extract_text(ARTICLE, main_content=False)

    assert text.splitlines()[0] == "Home About"
    assert "Related links" in text and "Copyright" in text
    assert "do not show" not in text and "color: red" not in text
    assert "internal only" not in text and "draft note" not in text


def test_nested_elements_do_not_repeat_their_text():
    # 0.4's scrape() returned the text of every element, so a paragraph
    # inside three divs came back four times.
    html = "<div><div><div><p>only once</p></div></div></div>"

    assert extract_text(html) == "only once"
    assert extract_text(html).count("only once") == 1


def test_inline_markup_stays_on_one_line():
    html = "<p>An <a href='#'>inline link</a>, <code>code</code> and <strong>bold</strong> text.</p>"

    assert extract_text(html) == "An inline link, code and bold text."


def test_blocks_and_line_breaks_become_lines():
    html = "<h2>Title</h2><p>First<br>Second</p><div>Third</div>"

    assert extract_text(html) == "Title\nFirst\nSecond\nThird"


def test_preformatted_text_keeps_its_layout():
    html = "<p>Example:</p><pre>def f():\n    return 1\n</pre>"

    assert extract_text(html) == "Example:\ndef f():\n    return 1"


def test_table_rows_become_lines():
    html = "<table><tr><th>Name</th><th>Qty</th></tr><tr><td>Bolt</td><td>40</td></tr></table>"

    assert extract_text(html) == "Name Qty\nBolt 40"


def test_falls_back_to_article_then_body():
    assert (
        extract_text(
            "<body><header>Site</header><article><p>Story</p></article></body>"
        )
        == "Story"
    )
    assert extract_text("<body><p>Just a body</p></body>") == "Just a body"
    assert extract_text("<p>A fragment</p>") == "A fragment"


def test_empty_and_contentless_documents_give_an_empty_string():
    assert extract_text("") == ""
    assert (
        extract_text(
            "<html><head><title>t</title></head><body><script>x()</script></body></html>"
        )
        == ""
    )


def test_bytes_are_decoded_with_the_documents_own_charset():
    html = '<html><head><meta charset="windows-1252"></head><body><p>café</p></body></html>'

    assert extract_text(html.encode("windows-1252")) == "café"


def test_title_prefers_the_title_tag_then_the_first_heading():
    assert extract_title(ARTICLE) == "Quarterly report"
    assert extract_title("<body><h1>Only a  heading</h1></body>") == "Only a heading"
    assert extract_title("<p>nothing</p>") is None
    assert extract_title("<title>   </title><h1>Fallback</h1>") == "Fallback"


def test_select_text_returns_each_match():
    html = "<ul><li class='item'>one</li><li class='item'>two</li><li>three</li></ul>"

    assert select_text(html, "li.item") == ["one", "two"]


def test_select_text_returns_only_the_outermost_of_nested_matches():
    html = "<div id='a'>outer <div id='b'>inner</div></div><div id='c'>separate</div>"

    assert select_text(html, "div") == ["outer\ninner", "separate"]


def test_select_text_skips_empty_matches_and_no_matches():
    assert select_text("<p></p><p>x</p>", "p") == ["x"]
    assert select_text("<p>x</p>", "h1") == []


@pytest.mark.parametrize("selector", ["", "   ", "p[", "::::"])
def test_select_text_rejects_bad_selectors(selector):
    with pytest.raises(ValidationError):
        select_text("<p>x</p>", selector)


def test_rejects_input_that_is_not_text():
    with pytest.raises(ValidationError):
        extract_text(None)  # type: ignore[arg-type]
