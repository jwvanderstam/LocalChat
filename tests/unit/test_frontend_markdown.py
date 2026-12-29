"""The chat renders the Markdown a model writes, and nothing a model writes as HTML."""

from __future__ import annotations

import json

import pytest

from tests.utils.js_harness import NODE_MISSING, run_js_snippet

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(NODE_MISSING, reason="node is not installed"),
]


def _render(markdown: str) -> str:
    return run_js_snippet(
        "import { formatMessageText } from './ui.js';\n"
        f"globalThis.result = formatMessageText({json.dumps(markdown)});"
    )


@pytest.mark.parametrize(("markdown", "html"), [
    ("# One\n## Two\n### Three\n#### Four",
     "<h3>One</h3><h4>Two</h4><h5>Three</h5><h5>Four</h5>"),
    ("#hashtag", "<p>#hashtag</p>"),
    ("first\nsecond\n\nthird", "<p>first<br>second</p><p>third</p>"),
    ("- a\n  - b\n  - c\n- d",
     "<ul><li>a<ul><li>b</li><li>c</li></ul></li><li>d</li></ul>"),
    ("- a\n  continued\n\n- b", "<ul><li>a<br>continued</li><li>b</li></ul>"),
    ("intro:\n1. a\n2. b\n- c",
     '<p>intro:</p><ol start="1"><li>a</li><li>b</li></ol><ul><li>c</li></ul>'),
    ("2. a\n\n```\nx\n```\n\n3. b",
     '<ol start="2"><li>a</li></ol><pre><code>x</code></pre><ol start="3"><li>b</li></ol>'),
    ("  ```py\n  # not a heading\n  - **not** a list\n  ```",
     "<pre><code># not a heading\n- **not** a list</code></pre>"),
    ("```\nstill streaming", "<pre><code>still streaming</code></pre>"),
    ("a\n\n---\n\nb", "<p>a</p><hr><p>b</p>"),
    ("**bold** *soft* `a ** b ** c`",
     "<p><strong>bold</strong> <em>soft</em> <code>a ** b ** c</code></p>"),
])
def test_markdown_renders_as_html(markdown: str, html: str) -> None:
    assert _render(markdown) == html


def test_a_table_renders_its_cells_with_inline_formatting() -> None:
    assert _render("| A | B |\n|---|---|\n| **x** | `y` |") == (
        '<div class="message-table"><table><thead><tr><th>A</th><th>B</th></tr></thead>'
        "<tbody><tr><td><strong>x</strong></td><td><code>y</code></td></tr></tbody></table></div>"
    )


@pytest.mark.parametrize("markdown", [
    "{}", "# {}", "- {}", "1. {}", "`{}`", "```\n{}\n```", "|{}|\n|---|\n|{}|",
    "- a\n  {}",
])
def test_html_in_an_answer_is_shown_and_never_run(markdown: str) -> None:
    payload = '<img src=x onerror="alert(1)">'
    html = _render(markdown.replace("{}", payload))
    assert "<img" not in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
