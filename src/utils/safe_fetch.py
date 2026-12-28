"""Fetch a URL the application was asked to fetch, without reaching inward.

Two places take a URL from outside and retrieve it: the web-search result fetcher
and the webhook connector. This process sits on the same network as the database and
the model server, and the hostname alone says nothing: `http://internal.example.com`
may point at `10.0.0.5`, and `http://db:5432` is a compose service.

What this does, in the order it matters:

* **Resolution before decision.** Every address a name resolves to is checked, not
  the name. One private address anywhere in the record set refuses the fetch, so a
  round-robin record that mixes public and private answers cannot be retried until
  it wins.
* **Redirects are re-validated.** A public URL that 302s to `http://169.254.169.254`
  would otherwise make the first check decorative.
* **Caps on bytes and time**, so a slow or endless response cannot hold a worker or
  exhaust memory.

**Residual, stated rather than hidden:** the connection is made by name after the
name resolves, so a DNS entry that answers differently between the check and the
connection (rebinding) is not defeated. Closing that means pinning the connection
to the validated address, which for HTTPS means taking over certificate
verification. Recorded in SECURITY.md with the trigger that would justify it.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from dataclasses import dataclass

import requests
from urllib3.util import parse_url

from .logging_config import get_logger

logger = get_logger(__name__)

#: Hostnames that name something internal without resolving to an obvious range.
_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "metadata.google.internal",
    "metadata.goog",
})

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_TIMEOUT = 10
DEFAULT_MAX_REDIRECTS = 3
# Seconds for a whole body. ``timeout`` alone bounds only the silence between two reads.
_DEADLINE = 60.0


class UnsafeUrlError(ValueError):
    """The URL names something this application must not reach."""


@dataclass(frozen=True)
class FetchResult:
    url: str
    status_code: int
    content_type: str
    content: bytes
    encoding: str | None = None

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding or "utf-8", errors="replace")


def _address_is_reachable_externally(addr: str) -> bool:
    """False for anything that is not a public unicast address.

    Deliberately a whole-category refusal rather than a block-list of ranges: a
    list needs extending every time a new one matters, and the AWS metadata
    endpoint at 169.254.169.254 is only the famous member of link-local.

    ``is_global`` is what the categories missed: carrier-grade NAT (100.64.0.0/10)
    is none of them, and reaches a provider's internal network. It is
    required *in addition*, not instead: on its own it accepts the NAT64 form of
    loopback (64:ff9b::7f00:1), which ``is_reserved`` refuses.
    """
    try:
        parsed = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return parsed.is_global and not (
        parsed.is_private
        or parsed.is_loopback
        or parsed.is_link_local
        or parsed.is_reserved
        or parsed.is_multicast
        or parsed.is_unspecified
    )


def resolve_and_validate(url: str, *, require_https: bool = False) -> list[str]:
    """Return the addresses *url* resolves to, or raise :class:`UnsafeUrlError`.

    Raises when the scheme is wrong, the host names something internal, the name
    does not resolve, or **any** address it resolves to is not publicly routable.
    """
    # Read the URL as the request will: another parser can name another host for the
    # same text, and then what is checked is not what is connected to.
    try:
        parsed = parse_url(requests.Request("GET", url).prepare().url or "")
    except (requests.RequestException, ValueError) as exc:
        raise UnsafeUrlError("not a usable URL") from exc
    allowed_schemes = ("https",) if require_https else ("http", "https")
    if parsed.scheme not in allowed_schemes:
        raise UnsafeUrlError(f"scheme must be one of {allowed_schemes}, got {parsed.scheme!r}")

    hostname = (parsed.host or "").lower().strip("[]")
    if not hostname:
        raise UnsafeUrlError("URL has no hostname")
    if hostname in _BLOCKED_HOSTNAMES:
        raise UnsafeUrlError(f"refusing to fetch {hostname}")

    try:
        infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"could not resolve {hostname}") from exc

    addresses = sorted({str(info[4][0]) for info in infos})
    if not addresses:
        raise UnsafeUrlError(f"could not resolve {hostname}")

    for address in addresses:
        if not _address_is_reachable_externally(address):
            # The address is not echoed back: it is a fact about the caller's
            # network that the caller supplied a name to discover.
            raise UnsafeUrlError(f"{hostname} resolves to a non-public address")
    return addresses


def _read_capped(response: requests.Response, max_bytes: int) -> bytearray:
    """The body, refused as soon as it passes *max_bytes* rather than after it has all arrived."""
    body = bytearray()
    for chunk in response.iter_content(8192):
        body.extend(chunk)
        if len(body) > max_bytes:
            raise UnsafeUrlError(f"response exceeded {max_bytes} bytes")
    return body


def _read_in_time(response: requests.Response, max_bytes: int) -> bytearray:
    """``_read_capped``, given up after ``_DEADLINE`` however steadily the bytes arrive."""
    # A read returns only once it has a full piece, so the clock cannot be checked
    # between reads: the connection is shut down from outside instead.
    timer = threading.Timer(_DEADLINE, response.raw.shutdown)
    timer.daemon = True
    ends = time.monotonic() + _DEADLINE
    timer.start()
    try:
        body = _read_capped(response, max_bytes)
    finally:
        timer.cancel()
    # A body without a declared length ends quietly when cut, and must not pass as whole.
    if time.monotonic() >= ends:
        raise UnsafeUrlError("response took too long")
    return body


def safe_fetch(
    url: str,
    *,
    require_https: bool = False,
    max_bytes: int = DEFAULT_MAX_BYTES,
    timeout: int = DEFAULT_TIMEOUT,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    allowed_content_types: tuple[str, ...] | None = None,
    session: requests.Session | None = None,
) -> FetchResult:
    """Fetch *url*, refusing anything that points inward at any hop."""
    http = session or requests
    current = url

    for _ in range(max_redirects + 1):
        resolve_and_validate(current, require_https=require_https)
        response = http.get(
            current,
            timeout=timeout,
            # Followed here instead, so each hop is validated before it is taken.
            allow_redirects=False,
            stream=True,
        )
        try:
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("Location")
                if not location:
                    raise UnsafeUrlError("redirect without a Location header")
                current = requests.compat.urljoin(current, location)  # type: ignore[attr-defined]
                continue

            content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if allowed_content_types and content_type not in allowed_content_types:
                raise UnsafeUrlError(f"unexpected content type {content_type!r}")

            body = _read_in_time(response, max_bytes)
            return FetchResult(
                url=current,
                status_code=response.status_code,
                content_type=content_type,
                content=bytes(body),
                encoding=response.encoding,
            )
        finally:
            response.close()

    raise UnsafeUrlError(f"more than {max_redirects} redirects")
