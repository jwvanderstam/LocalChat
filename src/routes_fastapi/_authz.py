"""Authorisation helpers the route modules share.

``deny`` wraps ``check_workspace_access`` in the ``{"success": False, "message": ...}`` envelope
the route layer already uses, so the security module stays free of response shaping.
"""

from __future__ import annotations

import hmac

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .. import config
from ..security_fastapi import (
    check_additional_workspace_access,
    check_workspace_access,
    get_current_user_id,
    resolve_principal,
)
from ..utils.logging_config import get_logger

logger = get_logger(__name__)


def deny_additional(
    request: Request, workspace_ids: list[str], min_role: str
) -> JSONResponse | None:
    """``deny`` for the workspaces a request names beyond its own scope."""
    denial = check_additional_workspace_access(request, workspace_ids, min_role)
    if denial is None:
        return None
    code, message = denial
    return JSONResponse({"success": False, "message": message}, status_code=code)


def deny(request: Request, workspace_id: str | None, min_role: str) -> JSONResponse | None:
    """Return an error response when the caller lacks *min_role*, else ``None``.

    Pass ``workspace_id=None`` for header-scoped routes; scope then resolves from
    ``X-Workspace-ID`` (or the ``workspace_id`` query param) and falls back to the
    default workspace. Pass the path value explicitly when the route has one.
    """
    denial = check_workspace_access(request, workspace_id, min_role)
    if denial is None:
        return None
    code, message = denial
    return JSONResponse({"success": False, "message": message}, status_code=code)


def require_caller(request: Request) -> str:
    """Return the authenticated caller's id, or raise 401.

    There is no safe default for "who is this", so refuse.
    """
    user_id = get_current_user_id(request)
    if not user_id:
        raise HTTPException(401, detail={"message": "Authentication required"})
    return user_id


def may_read_metrics(request: Request) -> bool:
    """Whether the caller may read the metrics endpoints.

    Two legitimate callers, and they authenticate differently. A scraper presents
    METRICS_TOKEN as a bearer token. The admin dashboard is a browser holding an
    httpOnly session cookie, and cannot present that token: shipping it to the
    page would publish the very secret it is. So the token cannot be required of both.
    """
    if not config.METRICS_TOKEN:
        return True

    auth = request.headers.get("authorization", "")
    # Compared as bytes: compare_digest raises on a str that is not ASCII.
    if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].encode(), config.METRICS_TOKEN.encode()):
        return True

    # An authenticated administrator already sees everything on this page. Asked of
    # resolve_principal, not the token: the JWT's role claim outlives a demotion and
    # does not see revocation.
    try:
        return resolve_principal(request).is_admin
    except Exception as e:  # noqa: BLE001 — fail closed — an unverifiable session is not an authorised one whatever went wrong
        logger.debug("[Metrics] Could not establish an administrator: %s", e)
        return False
