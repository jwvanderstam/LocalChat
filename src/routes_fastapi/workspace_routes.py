"""Workspace routes — CRUD, members, suggestions, API keys."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..models import (
    AddMemberRequest,
    CreateWorkspaceKeyRequest,
    CreateWorkspaceRequest,
    SwitchWorkspaceRequest,
    UpdateMemberRequest,
    UpdateWorkspaceRequest,
    UuidId,
)
from ..security_fastapi import (
    get_current_user_id,
    require_admin_dep,
    require_auth,
)
from ..services.errors import ServiceError
from ..services.workspaces import WorkspacesService
from ..utils.logging_config import get_logger
from ..utils.workspace import get_scope, get_workspace_id
from ._authz import deny as _deny
from ._body import read_body
from ._services import workspaces_service

logger = get_logger(__name__)
router = APIRouter()

_NOT_FOUND = "Workspace not found"
_ERR_INTERNAL = "Internal server error"

Workspaces = Annotated[WorkspacesService, Depends(workspaces_service)]


@router.get("/workspaces")
def list_workspaces(request: Request, workspaces_svc: Workspaces) -> Any:
    """List the workspaces this caller may actually use; a global admin sees all of them."""
    user_id = require_auth(request)
    try:
        workspaces = workspaces_svc.visible_to(user_id)
        active_id = get_workspace_id(request)
        for ws in workspaces:
            ws["active"] = ws["id"] == active_id
        return {"success": True, "workspaces": workspaces}
    except Exception:
        logger.exception("[Workspaces] list error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/workspaces", status_code=201)
async def create_workspace(request: Request, workspaces_svc: Workspaces) -> Any:
    require_auth(request)
    body = await read_body(request, CreateWorkspaceRequest)
    if isinstance(body, JSONResponse):
        return body
    try:
        workspace = workspaces_svc.create(
            name=body.name,
            description=body.description or "",
            system_prompt=body.system_prompt or "",
            model_class=body.model_class,
            creator=get_current_user_id(request),
        )
        return JSONResponse({"success": True, "workspace": workspace}, status_code=201)
    except Exception:
        logger.exception("[Workspaces] create error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/workspaces/active")
def get_active_workspace(request: Request, workspaces_svc: Workspaces) -> Any:
    require_auth(request)
    active_id = get_workspace_id(request)
    if not active_id:
        return {"success": True, "workspace": None}
    # The header is the caller's to set, so it names any workspace; without this the
    # route returned a foreign workspace's name and system prompt to anyone signed in.
    denied = _deny(request, active_id, "viewer")
    if denied:
        return denied
    try:
        workspace = workspaces_svc.get(active_id)
        return {"success": True, "workspace": workspace}
    except Exception:
        logger.exception("[Workspaces] get active error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/workspaces/switch")
async def switch_workspace(request: Request, workspaces_svc: Workspaces) -> Any:
    require_auth(request)
    body = await read_body(request, SwitchWorkspaceRequest)
    if isinstance(body, JSONResponse):
        return body
    workspace_id = body.workspace_id
    denied = _deny(request, workspace_id, "viewer")
    if denied:
        return denied
    try:
        workspace = workspaces_svc.get(workspace_id)
        if workspace is None:
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        from ..utils.logging_config import sanitize_log_value as _slv
        logger.info("[Workspaces] Switched to workspace: %s (%s)", _slv(workspace["name"]), _slv(workspace_id))
        return {"success": True, "workspace": workspace}
    except Exception:
        logger.exception("[Workspaces] switch error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/workspaces/{workspace_id}")
def get_workspace(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "viewer")
    if denied:
        return denied
    try:
        workspace = workspaces_svc.get(workspace_id)
        if workspace is None:
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        workspace["active"] = workspace_id == get_workspace_id(request)
        return {"success": True, "workspace": workspace}
    except Exception:
        logger.exception("[Workspaces] get error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.put("/workspaces/{workspace_id}")
async def update_workspace(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    body = await read_body(request, UpdateWorkspaceRequest)
    if isinstance(body, JSONResponse):
        return body
    fields = body.model_dump(exclude_none=True)
    if not fields:
        return JSONResponse({"success": False, "message": "No valid fields provided"}, status_code=400)
    try:
        workspace = workspaces_svc.update(workspace_id, fields)
        if workspace is None:
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        return {"success": True, "workspace": workspace}
    except Exception:
        logger.exception("[Workspaces] update error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/workspaces/{workspace_id}/purge")
def purge_workspace(
    workspace_id: UuidId,
    workspaces_svc: Workspaces,
    _admin: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    try:
        purged = workspaces_svc.purge(workspace_id)
        if not purged:
            return JSONResponse(
                {
                    "success": False,
                    "message": (
                        "Workspace cannot be purged: it still contains active documents "
                        "or conversations. Soft-delete or purge those first."
                    ),
                },
                status_code=409,
            )
        return {"success": True}
    except ServiceError as exc:
        return JSONResponse({"success": False, "message": exc.message}, status_code=exc.status_code)
    except Exception:
        logger.exception("[Workspaces] purge error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/workspaces/{workspace_id}")
def delete_workspace(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    try:
        if not workspaces_svc.retire(workspace_id, actor=get_current_user_id(request)):
            return JSONResponse({"success": False, "message": _NOT_FOUND}, status_code=404)
        return {"success": True, "fallback_workspace_id": workspaces_svc.default_id()}
    except Exception:
        logger.exception("[Workspaces] delete error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/workspaces/{workspace_id}/members")
def list_workspace_members(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "viewer")
    if denied:
        return denied
    try:
        members = workspaces_svc.members(workspace_id)
        return {"success": True, "members": members}
    except Exception:
        logger.exception("[Workspaces] list members error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/workspaces/{workspace_id}/members")
async def add_workspace_member(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    body = await read_body(request, AddMemberRequest)
    if isinstance(body, JSONResponse):
        return body
    try:
        workspaces_svc.set_member(workspace_id, body.user_id, body.role)
        return {"success": True}
    except Exception:
        logger.exception("[Workspaces] add member error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.put("/workspaces/{workspace_id}/members/{user_id}")
async def update_workspace_member(
    workspace_id: UuidId, user_id: UuidId, request: Request, workspaces_svc: Workspaces
) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    body = await read_body(request, UpdateMemberRequest)
    if isinstance(body, JSONResponse):
        return body
    try:
        workspaces_svc.set_member(workspace_id, user_id, body.role)
        return {"success": True}
    except Exception:
        logger.exception("[Workspaces] update member error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/workspaces/{workspace_id}/members/{user_id}")
def remove_workspace_member(
    workspace_id: UuidId, user_id: UuidId, request: Request, workspaces_svc: Workspaces
) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    try:
        removed = workspaces_svc.remove_member(workspace_id, user_id)
        if not removed:
            return JSONResponse({"success": False, "message": "Member not found"}, status_code=404)
        return {"success": True}
    except ServiceError as exc:
        return JSONResponse({"success": False, "message": exc.message}, status_code=exc.status_code)
    except Exception:
        logger.exception("[Workspaces] remove member error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/workspaces/{workspace_id}/suggestions")
def workspace_suggestions(
    workspace_id: UuidId, request: Request, workspaces_svc: Workspaces, top_k: int = 10
) -> Any:
    denied = _deny(request, workspace_id, "viewer")
    if denied:
        return denied
    top_k = min(top_k, 50)
    try:
        suggestions = workspaces_svc.suggestions(get_scope(request), top_k)
        return {"success": True, "workspace_id": workspace_id, "suggestions": suggestions}
    except Exception:
        logger.exception("[Workspaces] suggestions error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


# ── Workspace API keys ─────────────────────────────────────────────────────────
# A key addresses one workspace programmatically: a chatbot bridge, a scheduled
# job, an n8n flow. It is not a user — no password, no session — so it is created,
# used and revoked, and the audit trail names the key rather than borrowing a
# person's account.


@router.get("/workspaces/{workspace_id}/keys")
def list_workspace_keys(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    try:
        keys = workspaces_svc.keys(workspace_id)
        return {"success": True, "keys": keys}
    except Exception:
        logger.exception("[WorkspaceKeys] list error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.post("/workspaces/{workspace_id}/keys", status_code=201)
async def create_workspace_key(workspace_id: UuidId, request: Request, workspaces_svc: Workspaces) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    body = await read_body(request, CreateWorkspaceKeyRequest)
    if isinstance(body, JSONResponse):
        return body
    try:
        full_key, row = workspaces_svc.create_key(
            workspace_id, body.name, body.role, creator=get_current_user_id(request)
        )
        # The only time the plaintext key exists outside the caller's hands.
        return JSONResponse({"success": True, "key": full_key, "info": row}, status_code=201)
    except Exception:
        logger.exception("[WorkspaceKeys] create error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/workspaces/{workspace_id}/keys/{key_id}")
def revoke_workspace_key(
    workspace_id: UuidId, key_id: UuidId, request: Request, workspaces_svc: Workspaces
) -> Any:
    denied = _deny(request, workspace_id, "owner")
    if denied:
        return denied
    try:
        revoked = workspaces_svc.revoke_key(
            workspace_id, key_id, actor=get_current_user_id(request)
        )
        if not revoked:
            return JSONResponse({"success": False, "message": "Key not found"}, status_code=404)
        return {"success": True}
    except Exception:
        logger.exception("[WorkspaceKeys] revoke error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)
