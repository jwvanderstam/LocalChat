"""
FastAPI Security — JWT auth, rate limiting, CORS, admin guards.

Uses:
  - PyJWT for JWT encode/decode
  - slowapi for rate limiting
  - FastAPI dependency injection for auth guards
  - Starlette CORSMiddleware for CORS

Public API
----------
require_auth        — FastAPI dependency; returns user_id str
require_admin_dep   — FastAPI dependency; raises 403 if not admin
get_current_user_id — util returning user_id or None (no exception)
create_access_token — create a JWT for a user
verify_credentials  — check username/password; returns (sub, role) or None
limiter             — slowapi Limiter instance (attach to FastAPI app)
setup_cors          — adds CORSMiddleware to a FastAPI app
"""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import config
from .services.passwords import verify_user_password
from .utils.logging_config import get_logger, sanitize_log_value
from .utils.scope import ALL_WORKSPACES
from .utils.workspace import get_workspace_id

logger = get_logger(__name__)

# ── JWT ────────────────────────────────────────────────────────────────────────

_ALGORITHM = "HS256"

_ADMIN_PASSWORD_RAW: str = config.ADMIN_PASSWORD
_ADMIN_PASSWORD_SALT: bytes = os.urandom(32)
_ADMIN_PASSWORD_HASH: bytes = hashlib.pbkdf2_hmac(
    "sha256", _ADMIN_PASSWORD_RAW.encode(), _ADMIN_PASSWORD_SALT, 100_000
)

_ROLE_LEVELS: dict[str, int] = {"viewer": 0, "editor": 1, "owner": 2}
_ERR_AUTH_REQUIRED = "Authentication required"
_ERR_DB_UNAVAILABLE = "Database unavailable"

_bearer = HTTPBearer(auto_error=False)


def create_access_token(identity: str, additional_claims: dict[str, Any] | None = None) -> str:
    """Return a signed JWT for *identity*."""
    payload: dict[str, Any] = {
        "sub": identity,
        "jti": str(uuid.uuid4()),
        "exp": datetime.now(UTC) + timedelta(seconds=config.JWT_ACCESS_TOKEN_EXPIRES),
        "iat": datetime.now(UTC),
    }
    payload.update(additional_claims or {})
    return jwt.encode(payload, config.JWT_SECRET_KEY, algorithm=_ALGORITHM)


def _decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, config.JWT_SECRET_KEY, algorithms=[_ALGORITHM])


def verify_credentials(username: str, password: str) -> tuple[str, str] | None:
    """Return *(user_sub, user_role)* on success, ``None`` on failure."""
    # Try DB-backed users first (injected via app state at call site).
    # Fall back to the legacy env-var admin account.
    if username != "admin" or not _ADMIN_PASSWORD_RAW:
        return None
    provided_hash = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), _ADMIN_PASSWORD_SALT, 100_000
    )
    if not hmac.compare_digest(provided_hash, _ADMIN_PASSWORD_HASH):
        return None
    return "admin", "admin"


def env_admin_is_available(db: Any) -> bool:
    """True while the env-var admin is still the bootstrap credential.

    It exists to create the first real administrator and stops being a credential
    once one exists (decision D6). Before that it was a permanent second password
    that nobody could see, demote or disable, and it kept working beside a changed
    database password (audit M1). A normal boot seeds a database admin from the same
    password, so in practice this returns False from the first start.

    **Unknown counts as available**, deliberately. When the database cannot answer,
    whether a real administrator exists is not a question this can decide, and the
    documented behaviour has always been that this account is the way back in when
    the database is empty or unreachable. D6 asked for a credential that a real
    administrator supersedes — not for the recovery path to be removed — so the
    outage case is left exactly as it was. Tightening it is a separate decision,
    recorded in SECURITY.md.
    """
    if db is None or not getattr(db, "is_connected", False):
        return True
    try:
        return db.users.count_live_admins() == 0
    except Exception as exc:  # noqa: BLE001 — cannot count administrators so the env admin stays available — the documented fail-open argued in the docstring
        logger.warning(
            "[Auth] Could not count administrators; env admin left available: %s", exc
        )
        return True


def verify_credentials_db(username: str, password: str, db: Any) -> tuple[str, str] | None:
    """Try DB-backed auth, then the env-var admin while it is still a bootstrap path."""
    if db is not None and getattr(db, "is_connected", False):
        db_user = verify_user_password(db.users, username, password)
        if db_user:
            return str(db_user["id"]), db_user.get("role", "user")
    if not env_admin_is_available(db):
        return None
    result = verify_credentials(username, password)
    if result:
        logger.warning(
            "[Auth] Signed in with the env-var admin because no administrator exists "
            "in the database. Create one; this credential stops working once you do."
        )
    return result


# ── Auth dependencies ──────────────────────────────────────────────────────────

#: Name of the httpOnly cookie the browser session uses. Not configurable —
#: a renamed cookie would silently log everyone out with no other symptom.
SESSION_COOKIE = "localchat_session"


def _extract_bearer_token(request: Request) -> str | None:
    """Return the caller's JWT from the Authorization header, else the session cookie.

    Header first so API clients, tests and any curl/n8n integration keep working
    exactly as before; the cookie exists for the browser, which must not be able to
    read its own token (AUTH-1: httpOnly, so an XSS in rendered LLM output cannot
    exfiltrate it).
    """
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return request.cookies.get(SESSION_COOKIE) or None


def extract_bearer_token(request: Request) -> str | None:
    """Public: extract Bearer token from Authorization header."""
    return _extract_bearer_token(request)


def decode_token_for_revocation(token: str) -> dict[str, Any] | None:
    """Decode a JWT for revocation — returns claims dict or None on any failure."""
    try:
        return _decode_token(token)
    except Exception:  # noqa: BLE001 — a token that will not decode for any reason is not a token; the caller gets None
        return None


def get_current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
) -> str | None:
    """Return the JWT sub claim or None when no valid token is present.

    Safe to call both as a FastAPI Depends and directly with just request.
    """
    # getattr, not truthiness: called directly rather than via Depends, *credentials*
    # is the unresolved Depends sentinel — truthy, but with no .credentials attribute.
    token = getattr(credentials, "credentials", None) or _extract_bearer_token(request)
    if not token:
        return None
    try:
        payload = _decode_token(token)
        return payload.get("sub")
    except Exception:  # noqa: BLE001 — same — no identity rather than an error
        return None


#: How long a successful "not revoked" answer stays usable when the database cannot be
#: reached. Long enough to ride out a restart or a brief blip, short enough that a
#: revocation takes effect within a minute even during one.
_REVOCATION_CACHE_TTL = 60.0
#: Bounded so a stream of distinct tokens cannot grow this without limit.
_REVOCATION_CACHE_MAX = 4096

_revocation_cache: dict[str, float] = {}
_revocation_cache_lock = threading.Lock()


def _remember_not_revoked(jti: str) -> None:
    with _revocation_cache_lock:
        if len(_revocation_cache) >= _REVOCATION_CACHE_MAX:
            cutoff = time.monotonic() - _REVOCATION_CACHE_TTL
            for key in [k for k, seen in _revocation_cache.items() if seen < cutoff]:
                del _revocation_cache[key]
            if len(_revocation_cache) >= _REVOCATION_CACHE_MAX:
                _revocation_cache.clear()  # nothing stale to drop; start over
        _revocation_cache[jti] = time.monotonic()


def _recently_verified(jti: str) -> bool:
    with _revocation_cache_lock:
        seen = _revocation_cache.get(jti)
    return seen is not None and (time.monotonic() - seen) < _REVOCATION_CACHE_TTL


def _verify_jti_not_revoked(jti: str, db: Any) -> None:
    """Raise 401 unless this token is known not to be revoked.

    Fail-closed (SEC-2). Revocation that stops applying the moment the database
    hiccups is advisory, not revocation — and it bought nothing: every
    workspace-scoped route already answers 503 without a database, so the
    application is unusable in that state either way. The old behaviour left a
    window in which a token revoked minutes ago was accepted again.

    The cache keeps that from being brittle: a token verified within the last
    minute stays usable through a blip, so an outage degrades to
    slightly-stale-but-enforced instead of to open. Anything not recently verified
    is refused. In-process is the right place for it under ADR-1 — one node, one
    process.
    """
    if db is not None and getattr(db, "is_connected", False):
        try:
            if db.tokens.is_revoked(jti):
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED, detail={"message": "Token has been revoked"}
                )
            _remember_not_revoked(jti)
            return
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 — falls back to the cached answer; the cache TTL bounds this and not the exception type
            logger.warning("[Auth] Revocation check failed; falling back to cache")

    if _recently_verified(jti):
        return

    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail={"message": "Could not verify token status"},
    )


def require_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
) -> str:
    """FastAPI dependency — return user_id or raise 401.

    Safe to call directly with just a request, like ``get_current_user_id``.
    """
    # getattr, not truthiness: called directly rather than via Depends, *credentials*
    # is the unresolved Depends sentinel — truthy, but with no .credentials attribute.
    # Left as `if not credentials` this rejected every caller, valid token included.
    try:
        return resolve_principal(request, credentials).user_id
    except AuthError as exc:
        raise HTTPException(exc.status_code, detail={"message": exc.message}) from None


def _issued_at(claims: dict[str, Any]) -> datetime:
    """The token's ``iat``. A token without one reads as issued at the epoch, so any
    password change ends it."""
    iat = claims.get("iat")
    return datetime.fromtimestamp(iat if isinstance(iat, int | float) else 0, tz=UTC)


def _read_global_role(request: Request, claims: dict[str, Any]) -> tuple[bool, str | None]:
    """``(answered, role)``: whether the database answered, and the role it gave.

    ``(True, None)`` means the database says there is no live, active user by that id,
    or that this token was issued before the user's last password change;
    ``(False, None)`` that it could not say. The two must not be folded together: the
    first ends the session, the second must not, or a database blip signs everyone out.
    """
    sub = claims.get("sub")
    if not sub:
        return False, None
    db = getattr(request.app.state, "db", None)
    if sub == "admin":
        # No row to look up. Administrative only while it is still the bootstrap
        # credential — once a real administrator exists, an env-admin session that
        # is already open stops being one too, rather than lingering until its token
        # expires (decision D6).
        return False, "admin" if env_admin_is_available(db) else None

    if db is None or not getattr(db, "is_connected", False):
        return False, None
    try:
        # get_role, not get_by_id: the guard needs one column, and the wider
        # read would pull the password hash in on every admin request. It filters
        # deleted_at and is_active, so a retired or deactivated user resolves to None
        # and loses access on the next request rather than at token expiry. It also
        # resolves a token issued before the last password change to None.
        return True, db.users.get_role(sub, issued_at=_issued_at(claims))
    except Exception as exc:  # noqa: BLE001 — the role is unreadable so no role is granted — fail closed
        logger.warning("[Auth] Could not read role for %s: %s", sanitize_log_value(str(sub)), exc)
        return False, None


def require_admin_dep(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),  # noqa: B008
) -> str:
    """FastAPI dependency — require admin role or raise 403."""
    # Falls back to the request so a browser session (httpOnly cookie, no
    # Authorization header) reaches admin routes too. Without the fallback every
    # admin route 401s for a correctly authenticated cookie session.
    # Fail closed, as token revocation does (SEC-2): an unverifiable role is not an
    # administrative one. Said plainly rather than as a 403, so an operator reading
    # the response knows the difference between "not allowed" and "could not check".
    try:
        principal = resolve_principal(
            request,
            credentials,
            database_required="Cannot verify administrator role: database unavailable",
        )
    except AuthError as exc:
        raise HTTPException(exc.status_code, detail={"message": exc.message}) from None

    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"message": "Admin access required"})
    return principal.user_id


class AuthError(Exception):
    """A principal could not be established. Carries the response to send."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass(frozen=True)
class Principal:
    """Who is making this request, decided against the database rather than the token."""

    user_id: str
    #: The role the database holds *now*. None when it could not be established,
    #: which every caller treats as "not an administrator".
    global_role: str | None

    @property
    def is_admin(self) -> bool:
        return self.global_role == "admin"


def resolve_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = None,
    *,
    database_required: str | None = None,
) -> Principal:
    """Decode the caller's token, refuse it if revoked, and read their current role.

    The single place all three guards get their answer from. Before this existed,
    ``require_auth`` checked revocation and the other two did not, so a revoked token
    still passed every workspace-scoped route and all 31 admin routes (audit H1); and
    ``check_workspace_access`` read ``role`` from the JWT, so a demoted administrator
    kept the global short-circuit until their token expired (audit H2).

    The token supplies identity only. The role always comes from the database.

    *database_required*, when given, is the message for a 503 raised if the database
    cannot answer — checked before the revocation step, because a caller that needs
    the database to decide must say "could not check" rather than "invalid token".
    ``require_auth`` passes nothing and keeps the fail-closed 401 that SEC-2 gave it.
    """
    token = getattr(credentials, "credentials", None) or _extract_bearer_token(request)
    if not token:
        raise AuthError(status.HTTP_401_UNAUTHORIZED, _ERR_AUTH_REQUIRED)
    try:
        claims = _decode_token(token)
    except Exception:  # noqa: BLE001 — every decode failure is one 401 with one message; distinguishing them would be an oracle
        raise AuthError(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token") from None

    sub = claims.get("sub")
    if not sub:
        raise AuthError(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")

    db = getattr(request.app.state, "db", None)
    if (
        database_required is not None
        and sub != "admin"
        and (db is None or not getattr(db, "is_connected", False))
    ):
        raise AuthError(status.HTTP_503_SERVICE_UNAVAILABLE, database_required)

    jti = claims.get("jti")
    if jti:
        try:
            _verify_jti_not_revoked(jti, db)
        except HTTPException as exc:
            detail = exc.detail
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
            raise AuthError(exc.status_code, str(message)) from None

    answered, role = _read_global_role(request, claims)
    if answered and role is None:
        # The token is valid, but since it was issued its user has been deactivated or
        # retired (R-4), or their password has changed (SECURITY.md item 13). This also
        # closes the routes that ask only for a session, such as creating a workspace.
        # One message for both: which of them it was is not the caller's business.
        logger.info("[Auth] Refused a session its account no longer admits")
        raise AuthError(status.HTTP_401_UNAUTHORIZED, "Session is no longer valid")
    return Principal(user_id=str(sub), global_role=role)


def _extract_api_key(request: Request) -> str | None:
    """Return a workspace API key from ``X-API-Key`` or a ``Bearer lcw_...`` header.

    Accepting it as a Bearer token as well means an HTTP client that only offers an
    Authorization field — n8n, most webhook tools — needs no special handling. The
    ``lcw_`` prefix is what distinguishes it from a JWT, so the two never collide.
    """
    from .db.workspace_keys import KEY_PREFIX

    header = request.headers.get("X-API-Key", "").strip()
    if header.startswith(KEY_PREFIX):
        return header
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        candidate = auth[7:].strip()
        if candidate.startswith(KEY_PREFIX):
            return candidate
    return None


def _check_api_key_access(
    request: Request,
    api_key: str,
    workspace_id: str | None,
    min_role: str,
) -> tuple[int, str] | None:
    """Authorise a workspace API key.

    The key's own workspace is authoritative. A caller-supplied workspace — path
    parameter, ``X-Workspace-ID`` header, query string — is only ever compared
    against it, never substituted for it. Without that rule a key issued for one
    workspace could read any other simply by changing a header, which would make
    the key a credential for the whole installation rather than for one workspace.

    A key also never receives the global-admin short-circuit: it is scoped to a
    workspace by construction, and nothing about it should be able to escape that.
    """
    db = getattr(request.app.state, "db", None)
    if db is None or not db.is_connected:
        return (status.HTTP_503_SERVICE_UNAVAILABLE, _ERR_DB_UNAVAILABLE)

    resolved = db.api_keys.resolve(api_key)
    if resolved is None:
        return (status.HTTP_401_UNAUTHORIZED, "Invalid or revoked API key")
    key_workspace, key_role = resolved

    requested = workspace_id or get_workspace_id(request)
    if requested and requested != key_workspace:
        return (status.HTTP_403_FORBIDDEN, "API key is not valid for this workspace")

    if _ROLE_LEVELS.get(key_role, -1) < _ROLE_LEVELS.get(min_role, 0):
        return (status.HTTP_403_FORBIDDEN, f"API key requires {min_role} role or higher")

    # Pin the scope for everything downstream. get_workspace_id() prefers this over
    # the header, so a request that omits X-Workspace-ID cannot fall through to the
    # default workspace after authorising against the key's.
    request.state.resolved_workspace_id = key_workspace
    request.state.resolved_scope = key_workspace
    # The role and identity a tool the model calls is checked against (PC-1).
    request.state.resolved_role = key_role
    request.state.resolved_user_id = None
    request.state.resolved_via_api_key = True
    return None


def _is_uuid(value: str | None) -> bool:
    """True for a UUID in its canonical form, and for no value at all: naming no workspace is allowed.

    Canonical only: ``uuid.UUID`` also accepts ``urn:uuid:`` forms, which Postgres refuses,
    and the value reaches Postgres as written.
    """
    if value is None:
        return True
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _first_workspace_for(db: Any, user_id: str | None) -> str | None:
    """The caller's own workspace to use when the request names none.

    Best-effort: a failure here falls through to the global default rather than
    denying a request, because this is a convenience for an omitted header and not
    an authorisation decision — the membership check still runs on whatever it returns.
    """
    if not user_id:
        return None
    try:
        owned = db.members.for_user(user_id)
    except Exception:  # noqa: BLE001 — a convenience lookup; None means the caller resolves the workspace some other way
        return None
    return str(owned[0]["id"]) if owned else None


def check_workspace_access(
    request: Request,
    workspace_id: str | None,
    min_role: str,
) -> tuple[int, str] | None:
    """Return ``(status, message)`` when the caller may not act at *min_role* here, else ``None``.

    Safe to call directly with just a request — it reads the bearer token from the
    Authorization header rather than requiring a Depends-injected credential, so a
    route with ``workspace_id`` as a *path* parameter can pass that value explicitly.
    That matters: a dependency declaring its own ``workspace_id`` would have it bound
    as a query parameter, silently authorising against the wrong workspace.

    Pass ``workspace_id=None`` for a header-scoped route; scope then resolves via
    ``get_workspace_id`` and falls back to the default workspace.
    """
    # Whatever names the workspace: a path, the header, a query or a body. Unchecked, Postgres
    # refused a malformed one inside the route and the caller got a 500.
    if not _is_uuid(workspace_id if workspace_id is not None else get_workspace_id(request)):
        return (status.HTTP_400_BAD_REQUEST, "Not a workspace id")

    # A workspace API key is a principal in its own right, checked before user
    # claims because it is not a user and must not fall through to user handling.
    api_key = _extract_api_key(request)
    if api_key:
        return _check_api_key_access(request, api_key, workspace_id, min_role)

    try:
        principal = resolve_principal(request, database_required=_ERR_DB_UNAVAILABLE)
    except AuthError as exc:
        return (exc.status_code, exc.message)
    if principal.is_admin:
        # `principal.is_admin` reads the database, not the token's `role` claim. That
        # claim is minted at login and lives as long as the token, so a demoted
        # administrator kept this short-circuit — and with it owner-equivalent access
        # to every workspace — until it expired (audit H2).
        #
        # An admin acts on the workspace they named, and only installation-wide when
        # they named none. That is what this path already did by omission — it pinned
        # nothing, so get_workspace_id() returned the header or None — but
        # ALL_WORKSPACES says it, and a route can no longer reach an unscoped query by
        # forgetting to pass anything (C1/C2).
        named = workspace_id or get_workspace_id(request)
        request.state.resolved_scope = named or ALL_WORKSPACES
        request.state.resolved_role = "admin"
        request.state.resolved_user_id = principal.user_id
        return None
    ws_id = workspace_id or get_workspace_id(request)
    db = getattr(request.app.state, "db", None)
    if db is None or not db.is_connected:
        return (status.HTTP_503_SERVICE_UNAVAILABLE, _ERR_DB_UNAVAILABLE)
    if not ws_id:
        # X-Workspace-ID is optional and the frontend omits it until localStorage
        # holds an active workspace, so a fresh session sends none. Fall back to a
        # workspace this caller can actually use — one of their own first, and only
        # then the global default.
        #
        # Falling straight to the default was wrong for anyone not a member of it:
        # a user granted access to a second workspace saw 403 everywhere until they
        # switched manually, which on a fresh login they had no way to discover.
        ws_id = _first_workspace_for(db, principal.user_id) or db.workspaces.default_id()
    if not ws_id:
        return (status.HTTP_400_BAD_REQUEST, "No workspace context")
    role = db.members.role(ws_id, principal.user_id)
    # A non-member gets None here. Denying is the whole point: treating None as
    # "no role to object to" is what let non-members through (BUG-3).
    if role is None:
        return (status.HTTP_403_FORBIDDEN, "Access denied: not a workspace member")
    if _ROLE_LEVELS.get(role, -1) < _ROLE_LEVELS.get(min_role, 0):
        return (status.HTTP_403_FORBIDDEN, f"Requires {min_role} role or higher")

    # Pin the workspace this request was authorised for, exactly as an API key pins
    # its own. Without it, a request that omitted X-Workspace-ID authorises against
    # one workspace while get_workspace_id() downstream still returns None — and a
    # query scoped by None is scoped to nothing, so a viewer saw documents from
    # workspaces they are not a member of.
    #
    # Set only after the checks pass: a refusal has no authorised workspace to name.
    request.state.resolved_workspace_id = ws_id
    request.state.resolved_scope = ws_id
    request.state.resolved_role = role
    request.state.resolved_user_id = principal.user_id
    return None


def check_knowledge_scope_access(request: Request, knowledge_scope: str) -> tuple[int, str] | None:
    """Refuse the global tier to a workspace API key (decided 2026-10-09, GKB-3).

    A key's scope "cannot be overridden" (WORKSPACE_API_KEYS.md): it reaches exactly one
    workspace, and the global tier is every project's contributions. A 403 rather than a
    silent downgrade to ``local``, so the caller cannot mistake a workspace-only answer
    for one drawn from the tier it asked for.
    """
    if knowledge_scope != "local" and _extract_api_key(request):
        return (status.HTTP_403_FORBIDDEN, "API key is not valid for the global knowledge tier")
    return None


def check_additional_workspace_access(
    request: Request,
    workspace_ids: list[str],
    min_role: str,
) -> tuple[int, str] | None:
    """Authorise every workspace in *workspace_ids* beyond the one the request is scoped to.

    Chat accepts ``additional_workspace_ids`` for cross-workspace retrieval, and nothing
    checked them: any caller who knew a workspace's id could retrieve from it, a workspace
    API key included. Call after ``check_workspace_access`` has passed. Unlike it, this pins
    nothing — the request's scope stays the primary workspace — and one unauthorised id
    refuses the whole request rather than being dropped, so the caller cannot mistake a
    partial answer for a complete one.
    """
    if not workspace_ids:
        return None
    if _extract_api_key(request):
        # A key's scope is its one workspace by construction (WORKSPACE_API_KEYS.md).
        return (status.HTTP_403_FORBIDDEN, "API key is not valid for other workspaces")
    try:
        principal = resolve_principal(request, database_required=_ERR_DB_UNAVAILABLE)
    except AuthError as exc:
        return (exc.status_code, exc.message)
    if principal.is_admin:
        return None
    db = getattr(request.app.state, "db", None)
    if db is None or not db.is_connected:
        return (status.HTTP_503_SERVICE_UNAVAILABLE, _ERR_DB_UNAVAILABLE)
    for ws_id in dict.fromkeys(workspace_ids):
        role = db.members.role(ws_id, principal.user_id)
        if role is None or _ROLE_LEVELS.get(role, -1) < _ROLE_LEVELS.get(min_role, 0):
            return (status.HTTP_403_FORBIDDEN, "Access denied: not a member of every requested workspace")
    return None


# ── Rate limiting ──────────────────────────────────────────────────────────────

from slowapi import Limiter
from slowapi.middleware import _should_exempt
from slowapi.util import get_remote_address

# storage_uri is what makes RATELIMIT_STORAGE_URI real: without it slowapi keeps
# its own in-process counters and the configured Redis is never touched.
# get_remote_address reads request.client.host, so it is only as correct as the
# ProxyHeadersMiddleware mounted in _init_security() — see TRUSTED_PROXY_IPS.
limiter = Limiter(
    key_func=get_remote_address,
    enabled=config.RATELIMIT_ENABLED,
    storage_uri=config.RATELIMIT_STORAGE_URI,
    default_limits=[config.RATELIMIT_GENERAL],
    # Every route is counted, so a Redis that is down must not take every route with it.
    in_memory_fallback_enabled=True,
)


def enforce_general_limit(request: Request) -> None:
    """Apply RATELIMIT_GENERAL to a route that sets no limit of its own.

    An application-wide dependency, not slowapi's middleware: that one looks the route up
    in `app.routes`, where FastAPI no longer lists the routes of an included router. It
    found none and let every request through. Not `async`: counting is a blocking Redis call,
    and on the event loop a Redis that hangs would stop the whole application.
    """
    endpoint = request.scope["endpoint"]
    if not _should_exempt(limiter, endpoint):
        limiter._check_request_limit(request, endpoint, in_middleware=True)


# ── CORS ──────────────────────────────────────────────────────────────────────

#: The one inline script left in the templates: the theme applier in the <head> of
#: base.html and login.html, identical in both. It stays inline because it must run
#: before first paint — served from a file it would flash the wrong theme on every
#: navigation — and a hash is how CSP permits exactly that script and nothing else.
#: `tests/unit/test_security_headers.py` recomputes it from the templates, so the
#: two cannot drift apart silently.
_THEME_SCRIPT_HASH = "sha256-mURDYDohEuNmzxIzLK1oZAP9ifehdqnPbZJGkv077ZA="

_CSP = "; ".join([
    "default-src 'self'",
    # No CDN (audit S6): chart.js and mermaid are vendored under static/vendor/, so a
    # compromised or hijacked CDN cannot run code in this origin.
    f"script-src 'self' '{_THEME_SCRIPT_HASH}'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
])


def setup_security_headers(app: Any) -> None:
    """Attach the response headers a browser needs to be told, on every response.

    The application sent none of these (audit M6). Each answers a different
    question the browser would otherwise resolve permissively:

    * ``Content-Security-Policy`` — where scripts, styles and connections may come
      from, and (``frame-ancestors 'none'``) that nothing may frame this app.
    * ``X-Content-Type-Options: nosniff`` — an uploaded file served back is treated
      as its declared type rather than one the browser infers.
    * ``Referrer-Policy`` — a workspace or document id in a path does not leak to
      whatever a user clicks through to.
    * ``Strict-Transport-Security`` — only over TLS, and never on a plain-HTTP
      request: sending it over HTTP is meaningless, and sending it from a
      development server pins localhost to HTTPS in the developer's browser.
    """
    from starlette.middleware.base import BaseHTTPMiddleware

    async def _add_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", _CSP)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        # The proxy terminates TLS, so the request arrives as http with the real
        # scheme in a header ProxyHeadersMiddleware has already applied to the URL.
        if request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    app.add_middleware(BaseHTTPMiddleware, dispatch=_add_headers)


def setup_cors(app: Any) -> None:
    """Add CORSMiddleware to a FastAPI app when CORS is enabled.

    No wildcard fallback. ``allow_origins=["*"]`` with ``allow_credentials=True``
    lets any site make authenticated cross-origin calls against this API, and an
    empty ``CORS_ORIGINS`` used to arrive there by accident rather than by anyone
    choosing it (audit M8). Nothing configured now means CORS stays off, which is
    the same-origin behaviour the application already works under.
    """
    if not config.CORS_ENABLED:
        return
    origins = [o for o in config.CORS_ORIGINS if o and o != "*"]
    if not origins:
        logger.error(
            "CORS_ENABLED=true but CORS_ORIGINS names no usable origin — leaving CORS "
            "off rather than falling back to a wildcard. Set scheme-qualified origins, "
            "e.g. https://app.example.com"
        )
        return

    schemeless = [o for o in origins if "://" not in o]
    if schemeless:
        logger.error(
            "CORS_ORIGINS entries must include a scheme; %d entr(y/ies) do not and "
            "would match no browser Origin header. Use https://host, not host.",
            len(schemeless),
        )
        raise SystemExit(1)

    from starlette.middleware.cors import CORSMiddleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    logger.info("CORS enabled for %d configured origin(s)", len(origins))
