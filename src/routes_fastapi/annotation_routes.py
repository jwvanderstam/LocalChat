"""Annotation routes — CRUD for chunk annotations."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..models import CreateAnnotationRequest, UuidId
from ..security_fastapi import get_current_user_id
from ..services.annotations import AnnotationsService
from ..services.errors import ServiceError
from ..utils.logging_config import get_logger
from ..utils.workspace import get_scope
from ._authz import authorise
from ._body import read_body
from ._services import annotations_service

logger = get_logger(__name__)
router = APIRouter()

_NOT_FOUND = "Chunk not found"

Annotations = Annotated[AnnotationsService, Depends(annotations_service)]


@router.post("/annotations", status_code=201)
async def create_annotation(request: Request, annotations: Annotations) -> Any:
    authorise(request, None, "editor")
    body = await read_body(request, CreateAnnotationRequest)

    user_id = get_current_user_id(request)
    try:
        annotation_id = annotations.add(
            body.chunk_id, body.text, user_id, body.conversation_id, get_scope(request)
        )
        if annotation_id is None:
            raise ServiceError(404, "Chunk or conversation not found")
        return JSONResponse({"success": True, "id": annotation_id}, status_code=201)
    except ValueError as ve:
        logger.warning("[Annotations] validation error: %s", ve)
        raise ServiceError(400, "Annotation text must not be empty") from ve


@router.get("/chunks/{chunk_id}/annotations")
def list_chunk_annotations(chunk_id: int, request: Request, annotations: Annotations) -> Any:
    authorise(request, None, "viewer")
    found = annotations.for_chunk(chunk_id, get_scope(request))
    if found is None:
        raise ServiceError(404, _NOT_FOUND)
    return {"success": True, "annotations": found}


@router.delete("/annotations/{annotation_id}")
def delete_annotation(annotation_id: UuidId, request: Request, annotations: Annotations) -> Any:
    authorise(request, None, "editor")
    deleted = annotations.retire(annotation_id, get_current_user_id(request), get_scope(request))
    if not deleted:
        raise ServiceError(404, "Annotation not found")
    return {"success": True}
