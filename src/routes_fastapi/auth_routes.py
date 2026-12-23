"""Auth routes — login/logout, user management (admin), self-service password change."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import ValidationError

from .. import config
from ..models import (
    ChangePasswordRequest,
    CreateUserRequest,
    GrantWorkspaceRequest,
    LoginRequest,
    UpdateUserRequest,
    UuidId,
)
from ..security_fastapi import (
    SESSION_COOKIE,
    AuthError,
    check_workspace_access,
    create_access_token,
    decode_token_for_revocation,
    extract_bearer_token,
    limiter,
    require_admin_dep,
    resolve_principal,
)
from ..services.errors import ServiceError
from ..services.users import UsersService
from ..utils.logging_config import get_logger
from ..utils.workspace import get_workspace_id
from ._services import users_service

logger = get_logger(__name__)
router = APIRouter()
Users = Annotated[UsersService, Depends(users_service)]

_NOT_FOUND = "User not found"
_ERR_INTERNAL = "Internal server error"
_PASSWORD_RULES = (
    f"Give your current password and a new one of at least "
    f"{config.USER_PASSWORD_MIN_LENGTH} characters"
)
_PASSWORD_TOO_SHORT = f"password must be at least {config.USER_PASSWORD_MIN_LENGTH} characters"


_USER_FIELDS = {
    "username": "username is required",
    "password": _PASSWORD_TOO_SHORT,
    "email": "email must be a string",
    "role": "role must be 'admin' or 'user'",
    "is_active": "is_active must be true or false",
    "workspace_id": "workspace_id must be a workspace id",
    "workspace_role": "workspace_role must be viewer, editor or owner",
}
_GRANT_FIELDS = {
    "workspace_id": "workspace_id must be a workspace id",
    "role": "role must be viewer, editor or owner",
}


def _invalid(exc: ValidationError | TypeError, messages: dict[str, str]) -> JSONResponse:
    """A 400 naming the first field refused, in the route's own words (R-10)."""
    message = "Invalid request"
    if isinstance(exc, ValidationError):
        error = exc.errors()[0]
        field = str(error["loc"][0]) if error["loc"] else ""
        message = messages.get(field, str(error["msg"]).removeprefix("Value error, "))
    return JSONResponse({"success": False, "message": message}, status_code=400)


def _refused(exc: ServiceError) -> JSONResponse:
    return JSONResponse({"success": False, "message": exc.message}, status_code=exc.status_code)


#: One message for "no such user" and "wrong password" alike — distinguishing them
#: turns the login form into a username oracle.
_ERR_BAD_CREDENTIALS = "Invalid username or password"


def _set_session_cookie(response: JSONResponse, token: str, request: Request) -> None:
    """Attach the session JWT as an httpOnly cookie.

    httpOnly so JavaScript cannot read it: this app renders LLM output into the DOM,
    which is the one place an XSS is most likely to appear, and a readable token there
    would be exfiltrable. SameSite=strict is sufficient CSRF protection because the UI
    and API share an origin and nothing posts into this app cross-site.
    """
    # Secure would make the cookie undeliverable over plain http, which is how the
    # app is reached on a developer machine. Loopback is already a trusted transport.
    is_loopback = (request.url.hostname or "") in ("localhost", "127.0.0.1", "::1")
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=config.JWT_ACCESS_TOKEN_EXPIRES,
        httponly=True,
        samesite="strict",
        secure=not is_loopback,
        path="/",
    )


@router.post("/auth/login")
@limiter.limit(config.RATELIMIT_LOGIN)
async def login(request: Request, users: Users) -> Any:
    """Verify credentials and issue a session JWT as an httpOnly cookie.

    Rate-limited because this is the one endpoint where guessing is the attack.
    """
    data = await request.json() if await request.body() else {}
    try:
        creds = LoginRequest(**data)
    except (ValidationError, TypeError):
        return JSONResponse({"success": False, "message": _ERR_BAD_CREDENTIALS}, status_code=401)

    result = users.authenticate(creds.username, creds.password)
    if result is None:
        # Deliberately no username in the log: failed logins are the one place a
        # log becomes a list of attempted accounts.
        logger.warning("[Auth] Failed login attempt")
        return JSONResponse({"success": False, "message": _ERR_BAD_CREDENTIALS}, status_code=401)

    user_id, role = result
    token = create_access_token(user_id, {"role": role})
    response = JSONResponse({
        "success": True,
        "user_id": user_id,
        "role": role,
        "username": creds.username,
    })
    _set_session_cookie(response, token, request)
    logger.info("[Auth] Login succeeded for user %s", user_id)
    return response


@router.post("/users", status_code=201)
async def create_user(
    request: Request, users: Users, _admin: Annotated[str, Depends(require_admin_dep)]
) -> Any:
    data = await request.json() if await request.body() else {}
    try:
        body = CreateUserRequest(**data)
    except (ValidationError, TypeError) as exc:
        return _invalid(exc, _USER_FIELDS)

    try:
        user = users.create_user(
            body.username, body.password, body.email, body.role, body.workspace_id, body.workspace_role
        )
        return JSONResponse({"success": True, "user": user}, status_code=201)
    except ServiceError as exc:
        return _refused(exc)
    except Exception:
        logger.exception("[Users] create error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/users")
def list_users(
    users: Users,
    _admin: Annotated[str, Depends(require_admin_dep)],
    include_retired: bool = False,
) -> Any:
    try:
        return {"success": True, "users": users.list_users(include_retired)}
    except Exception:
        logger.exception("[Users] list error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/users/me")
def get_own_identity(request: Request, users: Users) -> Any:
    """Return the caller's identity and whether they may write in the active workspace.

    ``can_write`` is decided by the same ``check_workspace_access`` the routes
    themselves call, so the UI never reimplements the role hierarchy — a second
    copy of that rule is exactly what let the member routes drift (BUG-3).
    """
    # Through resolve_principal, not get_current_user_id: a revoked token decodes
    # fine, and answering it with an id and roles is what the public allowlist
    # promises this route never does. A refused token reads as anonymous.
    try:
        user_id: str | None = resolve_principal(request).user_id
    except AuthError:
        user_id = None
    workspace_id = get_workspace_id(request)
    global_role, workspace_role = users.identity(user_id, workspace_id)

    return {
        "success": True,
        "user_id": user_id,
        "role": global_role,
        "workspace_id": workspace_id,
        "workspace_role": workspace_role,
        "can_write": check_workspace_access(request, None, "editor") is None,
        # GKB-2's two guards, answered here for the same reason as can_write:
        # contributing is require_admin_dep, withdrawing is ws:owner.
        "can_contribute": global_role == "admin",
        "can_withdraw": check_workspace_access(request, None, "owner") is None,
    }


@router.get("/users/{user_id}/workspaces")
def list_user_workspaces(
    user_id: UuidId,
    users: Users,
    _admin: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    """Which workspaces this user belongs to, and at what role."""
    try:
        return {"success": True, "workspaces": users.user_workspaces(user_id)}
    except Exception:
        logger.exception("[Users] list user workspaces error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/users/{user_id}/workspaces")
async def grant_user_workspace(
    user_id: UuidId,
    request: Request,
    users: Users,
    _admin: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    """Grant or change this user's role in a workspace."""
    data = await request.json() if await request.body() else {}
    try:
        body = GrantWorkspaceRequest(**data)
    except (ValidationError, TypeError) as exc:
        return _invalid(exc, _GRANT_FIELDS)
    try:
        users.grant_workspace(user_id, body.workspace_id, body.role)
        return {"success": True}
    except Exception:
        logger.exception("[Users] grant workspace error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/users/{user_id}/workspaces/{workspace_id}")
def revoke_user_workspace(
    user_id: UuidId,
    workspace_id: UuidId,
    users: Users,
    _admin: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    """Remove this user from a workspace. Refuses to remove its last owner."""
    try:
        if not users.revoke_workspace(user_id, workspace_id):
            return JSONResponse({"success": False, "message": "Membership not found"}, status_code=404)
        return {"success": True}
    except ServiceError as exc:
        return _refused(exc)
    except Exception:
        logger.exception("[Users] revoke workspace error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/users/{user_id}")
def get_user(user_id: UuidId, users: Users, _admin: Annotated[str, Depends(require_admin_dep)]) -> Any:
    try:
        user = users.get_user(user_id)
        if user is None:
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        return {"success": True, "user": user}
    except Exception:
        logger.exception("[Users] get error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.put("/users/{user_id}")
async def update_user(
    user_id: UuidId, request: Request, users: Users, _admin: Annotated[str, Depends(require_admin_dep)]
) -> Any:
    data = await request.json() if await request.body() else {}
    try:
        body = UpdateUserRequest(**data)
    except (ValidationError, TypeError) as exc:
        return _invalid(exc, _USER_FIELDS)
    fields = body.model_dump(include=body.model_fields_set - {"password"})
    if not fields and body.password is None:
        return JSONResponse({"success": False, "message": "No valid fields provided"}, status_code=400)
    try:
        user = users.update_user(user_id, fields, body.password)
        if user is None:
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        return {"success": True, "user": user}
    except ServiceError as exc:
        return _refused(exc)
    except Exception:
        logger.exception("[Users] update error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/users/{user_id}/purge")
def purge_user(user_id: UuidId, users: Users, admin_user_id: Annotated[str, Depends(require_admin_dep)]) -> Any:
    try:
        if not users.purge_user(user_id):
            return JSONResponse(
                {
                    "success": False,
                    "message": (
                        "User cannot be purged: active workspace memberships exist. "
                        "Remove the user from all workspaces first."
                    ),
                },
                status_code=409,
            )
        return {"success": True}
    except ServiceError as exc:
        return _refused(exc)
    except Exception:
        logger.exception("[Users] purge error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/users/{user_id}")
def delete_user(user_id: UuidId, users: Users, admin_user_id: Annotated[str, Depends(require_admin_dep)]) -> Any:
    try:
        if not users.retire_user(user_id, actor=admin_user_id):
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        return {"success": True}
    except ServiceError as exc:
        return _refused(exc)
    except Exception:
        logger.exception("[Users] delete error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/users/me/password")
@limiter.limit(config.RATELIMIT_LOGIN)
async def change_own_password(request: Request, users: Users) -> Any:
    """Change the caller's own password, given the current one.

    Rate-limited like login: knowing the current password is the whole proof, so this
    is a second place to guess it.
    """
    try:
        principal = resolve_principal(request, database_required="Database unavailable")
    except AuthError as exc:
        return JSONResponse({"success": False, "message": exc.message}, status_code=exc.status_code)

    data = await request.json() if await request.body() else {}
    try:
        body = ChangePasswordRequest(**data)
    except (ValidationError, TypeError):
        return JSONResponse({"success": False, "message": _PASSWORD_RULES}, status_code=400)

    try:
        keys = users.change_own_password(principal.user_id, body.current_password, body.new_password)
    except ServiceError as exc:
        return _refused(exc)
    # The change ended every session issued before it, this one included. The caller
    # just proved the password, so they keep going on a new session; the others end.
    response = JSONResponse({"success": True, "keys": keys})
    _set_session_cookie(response, create_access_token(principal.user_id, {"role": principal.global_role}), request)
    return response


def _revoke_session(request: Request, users: UsersService) -> tuple[int, str]:
    """Revoke the caller's token: the status and the message an API client gets."""
    token = extract_bearer_token(request)
    if not token:
        return 200, ""
    payload = decode_token_for_revocation(token)
    if payload is None:
        return 400, "Invalid token"
    jti = payload.get("jti")
    if not jti:
        return 200, ""  # predates jti support: nothing to revoke
    if not users.available:
        logger.warning("[Auth] Sign-out without a database: the token stays valid until it expires")
        return 503, "Database unavailable"
    exp = payload.get("exp")
    try:
        users.revoke_session(jti, datetime.fromtimestamp(exp, tz=UTC) if exp else datetime.now(UTC))
    except Exception:
        logger.exception("[Auth] logout revoke error")
        return 500, "Failed to revoke token"
    return 200, ""


@router.post("/logout")
async def logout(request: Request, users: Users) -> Any:
    """Revoke the caller's session and clear its cookie.

    The Sign out button is a plain form, so it works before any script has loaded. A browser
    always ends up on the login page without its cookie; an API client gets the outcome, and
    keeps its session when the revocation failed.
    """
    status, message = _revoke_session(request, users)
    from_browser = "text/html" in request.headers.get("accept", "")
    response: Response
    if from_browser:
        response = RedirectResponse("/login", status_code=303)
    else:
        response = JSONResponse(
            {"success": status == 200} | ({"message": message} if message else {}), status_code=status
        )
    if from_browser or status < 500:
        response.delete_cookie(SESSION_COOKIE, path="/")
    return response
