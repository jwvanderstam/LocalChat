"""Temporary: the README's browser steps, timed. Removed before any pull request."""

import os
import re
import sys
import time

from playwright.sync_api import expect, sync_playwright

MODEL, PASSWORD, DOCUMENT = sys.argv[1], os.environ["ADMIN_PASSWORD"], sys.argv[2]
QUESTION = "How do I back up the database, and how do I restore it?"


def note(name: str, start: float, extra: str = "") -> None:
    print(f"::notice title={MODEL} {name}::{time.monotonic() - start:.0f}s {extra}", flush=True)


with sync_playwright() as p:
    page = p.chromium.launch().new_page(base_url="http://localhost:5000")

    start = time.monotonic()
    page.goto("/login")
    page.locator("#username").fill("admin")
    page.locator("#password").fill(PASSWORD)
    page.locator("#login-submit").click()
    expect(page).to_have_url(re.compile(r"/$"), timeout=60_000)
    note("sign-in", start)

    start = time.monotonic()
    page.goto("/models")
    card = page.locator(".model-card").filter(has_text=MODEL)
    try:
        expect(card).to_be_visible(timeout=15_000)
    except AssertionError:
        note("model missing", start, page.locator("#models-list").inner_text()[:200])
        raise
    active = card.locator(".active-badge").is_visible()
    warning = card.locator(".model-warning").is_visible()
    if card.locator(".activate-btn").is_enabled():
        card.locator(".activate-btn").click()
        expect(card.locator(".active-badge")).to_be_visible(timeout=60_000)
    note("select model", start, f"already_active={active} fit_warning={warning} {card.inner_text()!r}")

    start = time.monotonic()
    page.goto("/documents")
    page.locator("#file-input").set_input_files(DOCUMENT)
    page.locator("#upload-btn").click()
    expect(page.locator("#upload-results .alert")).to_be_visible(timeout=900_000)
    note("upload", start, page.locator("#upload-results").inner_text().replace("\n", " ")[:300])

    start = time.monotonic()
    page.goto("/")
    page.locator("#chat-input").fill(QUESTION)
    page.locator("#send-btn").click()
    answer = page.locator(".assistant-message").first
    try:
        expect(answer.locator(".message-time")).not_to_be_empty(timeout=1_500_000)
    finally:
        cited = answer.locator(".sources-panel").count()
        text = answer.inner_text().replace("\n", " ") if answer.count() else ""
        note("answer", start, f"cited={bool(cited)} chars={len(text)} {text[:700]}")
