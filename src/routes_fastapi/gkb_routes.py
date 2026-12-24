"""Global knowledge routes — contribute a workspace's documents, withdraw them, list them."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ..models import ContributionRequest, UuidId
from ..security_fastapi import require_admin_dep
from ..services.contributions import ContributionsService
from ..utils.logging_config import get_logger
from ._authz import authorise, require_caller
from ._body import read_body
from ._services import contributions_service

logger = get_logger(__name__)
router = APIRouter()

Contributions = Annotated[ContributionsService, Depends(contributions_service)]


@router.post("/workspaces/{workspace_id}/contribute")
async def contribute(
    workspace_id: UuidId,
    request: Request,
    contributions: Contributions,
    admin_id: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    # Admin, not ws:owner: any user can create a workspace and own it, so an owner-only
    # guard would let anyone publish into the tier every workspace reads.
    # An admin passes the owner check anyway.
    body = await read_body(
        request,
        ContributionRequest,
        {"document_ids": "document_ids must be a list of 1 to 100 document ids"},
    )
    contributed = contributions.contribute(workspace_id, body.document_ids, admin_id)
    return {"success": True, "contributed": contributed}


@router.delete("/workspaces/{workspace_id}/contributions")
def archive_contributions(workspace_id: UuidId, request: Request, contributions: Contributions) -> Any:
    # Withdrawing only narrows what every workspace reads, so the owner may do it alone.
    authorise(request, workspace_id, "owner")
    caller = require_caller(request)
    archived = contributions.archive(workspace_id, caller)
    return {"success": True, "archived": archived}


@router.get("/gkb/documents")
def list_contributions(
    contributions: Contributions,
    _admin: Annotated[str, Depends(require_admin_dep)],
) -> Any:
    return {"success": True, "documents": contributions.list_all()}
