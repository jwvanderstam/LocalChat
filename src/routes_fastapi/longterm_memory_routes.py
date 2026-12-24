"""Long-term memory routes — GET/DELETE /api/memory/, POST /api/memory/extract."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .. import config
from ..models import ExtractMemoriesRequest, UuidId
from ..security_fastapi import get_current_user_id
from ..services.memories import MemoriesService
from ..utils.logging_config import get_logger
from ..utils.workspace import get_scope
from ._authz import authorise
from ._body import read_body
from ._services import memories_service

logger = get_logger(__name__)
router = APIRouter()

Memories = Annotated[MemoriesService, Depends(memories_service)]


@router.get("/")
def list_memories(
    request: Request, memories_svc: Memories, limit: int = 100, offset: int = 0
) -> Any:
    authorise(request, None, "viewer")
    limit = min(limit, 500)
    offset = max(offset, 0)
    memories = memories_svc.list_page(limit, offset, get_scope(request))
    return {"success": True, "memories": memories, "count": len(memories)}


@router.post("/extract")
async def extract_memories(request: Request, memories_svc: Memories) -> Any:
    authorise(request, None, "editor")
    body = await read_body(request, ExtractMemoriesRequest)
    limit = min(body.limit, 50)
    app = request.app

    if not app.state.startup_status.get("database", False):
        return JSONResponse({"success": False, "message": "Database not available"}, status_code=503)

    active_model = config.app_state.get_active_model()
    if not active_model:
        return JSONResponse({"success": False, "message": "No active model"}, status_code=400)

    counts = await memories_svc.extract(
        limit, get_scope(request), active_model, app.state.ollama_client
    )
    return {"success": True, **counts}


@router.delete("/{memory_id}")
def delete_memory(memory_id: UuidId, request: Request, memories_svc: Memories) -> Any:
    authorise(request, None, "editor")
    deleted = memories_svc.retire(memory_id, get_current_user_id(request), get_scope(request))
    if not deleted:
        return JSONResponse({"success": False, "message": "Memory not found"}, status_code=404)
    return {"success": True}


@router.delete("/")
def delete_all_memories(request: Request, memories_svc: Memories) -> Any:
    """Retire every memory in the caller's own workspace. Reversible.

    ``owner``, not ``editor``: clearing a whole workspace's memory is a different
    decision from retiring one memory.
    """
    authorise(request, None, "owner")
    count = memories_svc.retire_all(get_current_user_id(request), get_scope(request))
    return {"success": True, "deleted": count}
