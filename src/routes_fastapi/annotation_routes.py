"""Annotation routes — CRUD for chunk annotations."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..models import CreateAnnotationRequest, UuidId
from ..security_fastapi import get_current_user_id
from ..services.annotations import AnnotationsService
from ..utils.logging_config import get_logger
from ..utils.workspace import get_scope
from ._authz import deny as _deny
from ._body import read_body
from ._services import annotations_service

logger = get_logger(__name__)
router = APIRouter()

_ERR_INTERNAL = "Internal server error"
_NOT_FOUND = "Chunk not found"

Annotations = Annotated[AnnotationsService, Depends(annotations_service)]


@router.post("/annotations", status_code=201)
async def create_annotation(request: Request, annotations: Annotations) -> Any:
    denied = _deny(request, None, "editor")
    if denied:
        return denied
    body = await read_body(request, CreateAnnotationRequest)
    if isinstance(body, JSONResponse):
        return body

    user_id = get_current_user_id(request)
    try:
        annotation_id = annotations.add(
            body.chunk_id, body.text, user_id, body.conversation_id, get_scope(request)
        )
        if annotation_id is None:
            return JSONResponse({"success": False, "message": "Chunk or conversation not found"}, status_code=404)
        return JSONResponse({"success": True, "id": annotation_id}, status_code=201)
    except ValueError as ve:
        logger.warning("[Annotations] validation error: %s", ve)
        return JSONResponse({"success": False, "message": "Annotation text must not be empty"}, status_code=400)
    except Exception:
        logger.exception("[Annotations] create error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.get("/chunks/{chunk_id}/annotations")
def list_chunk_annotations(chunk_id: int, request: Request, annotations: Annotations) -> Any:
    denied = _deny(request, None, "viewer")
    if denied:
        return denied
    try:
        found = annotations.for_chunk(chunk_id, get_scope(request))
        if found is None:
            return JSONResponse(
                {"success": False, "message": _NOT_FOUND}, status_code=404
            )
        return {"success": True, "annotations": found}
    except Exception:
        logger.exception("[Annotations] list error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: UuidId, request: Request, annotations: Annotations) -> Any:
    denied = _deny(request, None, "editor")
    if denied:
        return denied
    try:
        deleted = annotations.retire(annotation_id, get_current_user_id(request), get_scope(request))
        if not deleted:
            return JSONResponse({"success": False, "message": "Annotation not found"}, status_code=404)
        return {"success": True}
    except Exception:
        logger.exception("[Annotations] delete error")
        return JSONResponse({"success": False, "message": _ERR_INTERNAL}, status_code=500)
