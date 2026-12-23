"""Reading a request body: the one place a route turns bytes into a validated model."""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError


async def read_body[M: BaseModel](
    request: Request, model: type[M], messages: Mapping[str, str] | None = None
) -> M | JSONResponse:
    """The body as *model*, or the 400 to return, naming the first field refused.

    Called inside the handler, after its guard, rather than declared as a FastAPI body
    parameter: that is validated first, and would answer a caller who may not be here.
    An absent body reads as ``{}``. *messages* replaces the wording per field.
    """
    try:
        return model.model_validate_json(await request.body() or b"{}")
    except ValidationError as exc:
        return JSONResponse({"success": False, "message": _reason(exc, messages or {})}, status_code=400)


def _reason(exc: ValidationError, messages: Mapping[str, str]) -> str:
    # Only the type, place and wording of the error, never its input, which may be a password.
    error = exc.errors(include_input=False, include_url=False)[0]
    wording = error["msg"].removeprefix("Value error, ")
    if not error["loc"]:
        return wording if error["type"] == "value_error" else "The request body must be a JSON object"
    field = str(error["loc"][0])
    if field in messages:
        return messages[field]
    if error["type"] in ("missing", "string_too_short"):
        return f"{field} is required"
    return f"{field}: {wording}"
