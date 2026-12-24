"""The status bar says that search is being prepared for a new embedding model, and stops saying it."""

from __future__ import annotations

import pytest

from tests.utils.js_harness import NODE_MISSING, run_js

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(NODE_MISSING, reason="node is not installed"),
]


@pytest.mark.parametrize(
    ("answer", "shown"),
    [({"reembedding": 0}, "Updating search: 0%"), ({"reembedding": 63}, "Updating search: 63%"),
     ({"reembedding": None}, ""), ({}, "")],
)
def test_the_badge_shows_the_progress_only_while_there_is_some(answer, shown):
    result = run_js("statusbar.js", routes=[("/api/status", answer)])

    assert result["html"].get("reembedding", "") == shown
