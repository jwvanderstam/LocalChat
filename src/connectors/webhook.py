"""
Webhook Connector
=================

Receives document push events over HTTP.  Any external system can POST
to ``/api/connectors/<connector_id>/webhook`` to notify LocalChat of a
new, modified, or deleted document.

The connector maintains an in-memory queue of pending events that the
``SyncWorker`` drains on each poll cycle.

Expected POST body:
    {
        "event_type": "added" | "modified" | "deleted",
        "source_id":  "<opaque identifier>",
        "filename":   "<basename used for storage>",
        "content_type": "<mime type>",          // optional
        "fetch_url":  "<URL to download doc>"   // required for added/modified
    }

Config keys:
    secret  (required) Shared secret of at least 16 characters; the POST must
                       include it as the ``X-LocalChat-Secret`` header.
"""

from __future__ import annotations

import queue
import time
from collections.abc import Iterator
from typing import Any

from ..utils.logging_config import get_logger
from ..utils.safe_fetch import safe_fetch
from .base import BaseConnector, DocumentEvent, DocumentSource, EventType

logger = get_logger(__name__)

#: A webhook delivers documents, not archives. Bounded so one push cannot exhaust
#: memory; safe_fetch enforces it while the body streams.
_MAX_FETCH_BYTES = 25 * 1024 * 1024

#: Events waiting for the next sync, per connector. A sender past this is told to retry.
_MAX_QUEUED = 1000

#: One sync takes no more events once this many seconds have passed, so that one sender
#: cannot keep the other connectors from their turn.
_TURN_SECONDS = 60


class WebhookConnector(BaseConnector):
    """Receives push events from external systems."""

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self._queue: queue.Queue[DocumentEvent] = queue.Queue(maxsize=_MAX_QUEUED)

    @property
    def connector_type(self) -> str:
        return "webhook"

    @property
    def display_name(self) -> str:
        return f"Webhook ({self.connector_id or 'unconfigured'})"

    def push_event(self, payload: dict[str, Any]) -> list[str]:
        """Called by the route handler when a POST arrives.

        Returns a list of validation errors (empty = accepted). Raises ``queue.Full``.
        """
        errors = self._validate_payload(payload)
        if errors:
            return errors

        event_type_str = payload.get("event_type", "").lower()
        try:
            event_type = EventType(event_type_str)
        except ValueError:
            return [f"Unknown event_type: {event_type_str!r}"]

        source = DocumentSource(
            source_id=payload["source_id"],
            filename=payload.get("filename") or payload["source_id"],
            content_type=payload.get("content_type", "application/octet-stream"),
            metadata={"fetch_url": payload.get("fetch_url", "")},
        )
        self._queue.put_nowait(DocumentEvent(event_type, source))
        logger.info(f"[Webhook] Queued {event_type.value} event for {source.filename}")
        return []

    def validate_config(self) -> list[str]:
        """A webhook connector without a secret accepts anything that knows its id.

        The receiving endpoint is public by necessity — the caller is an external
        system with no session — so the secret is the only credential there is.
        Refused at creation as well as at delivery, so a connector cannot exist in the
        state the receiver would have to reject.
        """
        secret = (self.config.get("secret") or "").strip()
        if not secret:
            return ["'secret' is required: it is the only credential a webhook delivery carries"]
        if len(secret) < 16:
            return ["'secret' is too short (minimum 16 characters)"]
        return []

    def poll(self) -> Iterator[DocumentEvent]:
        """The waiting events, for one turn; the rest stay queued."""
        ends = time.monotonic() + _TURN_SECONDS
        for _ in range(self._queue.qsize()):
            yield self._queue.get_nowait()  # the caller handles it before the clock is read
            if time.monotonic() >= ends:
                return

    def has_pending(self) -> bool:
        return not self._queue.empty()

    def fetch(self, source: DocumentSource) -> bytes:
        """Download document bytes from the URL provided in the event payload."""
        fetch_url = source.metadata.get("fetch_url", "")
        if not fetch_url:
            raise ValueError(f"No fetch_url in webhook event for {source.filename}")
        # safe_fetch resolves the name and checks every address it answers with,
        # re-validates each redirect, and caps the body.
        result = safe_fetch(fetch_url, require_https=True, max_bytes=_MAX_FETCH_BYTES)
        if result.status_code >= 400:
            # An error page must not replace the document.
            raise ValueError(f"fetch_url answered {result.status_code}")
        return result.content

    # ------------------------------------------------------------------

    @staticmethod
    def _validate_payload(payload: dict[str, Any]) -> list[str]:  # noqa: C901
        errors: list[str] = []
        if not payload.get("source_id", "").strip():
            errors.append("'source_id' is required")
        event_type = payload.get("event_type", "")
        if event_type not in ("added", "modified", "deleted"):
            errors.append(f"'event_type' must be added/modified/deleted, got {event_type!r}")
        if event_type in ("added", "modified") and not payload.get("fetch_url", "").strip():
            errors.append("'fetch_url' is required for added/modified events")
        return errors
