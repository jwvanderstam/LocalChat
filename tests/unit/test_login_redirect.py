"""Signing in returns to a page of this installation and nowhere else."""

from __future__ import annotations

from urllib.parse import urlencode

import pytest

from tests.utils.js_harness import NODE_MISSING, run_js

pytestmark = [pytest.mark.unit, pytest.mark.skipif(NODE_MISSING, reason="node is not installed")]

_HOME = "https://localchat.test"


def _after_login(next_page: str) -> str:
    return run_js("auth.js", search="?" + urlencode({"next": next_page}))["href"]


def test_a_local_page_is_returned_to():
    assert _after_login("/settings?tab=users#top") == f"{_HOME}/settings?tab=users#top"


@pytest.mark.parametrize("elsewhere", [
    "//other.example",
    "/\\other.example",
    "/\t/other.example",
    "https://other.example/",
    "javascript:alert(1)",
    "//",
])
def test_another_origin_is_not_followed(elsewhere):
    assert _after_login(elsewhere) == f"{_HOME}/"
