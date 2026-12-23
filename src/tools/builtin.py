from __future__ import annotations

import ast as _ast
import operator as _operator
import re
from collections.abc import Callable
from datetime import datetime

from ..utils.logging_config import get_logger
from .registry import tool_registry

logger = get_logger(__name__)

_BINARY_OPS: dict[type[_ast.operator], Callable[[float, float], float]] = {
    _ast.Add: _operator.add,
    _ast.Sub: _operator.sub,
    _ast.Mult: _operator.mul,
    _ast.Div: _operator.truediv,
    _ast.FloorDiv: _operator.floordiv,
    _ast.Pow: _operator.pow,
    _ast.Mod: _operator.mod,
}
_UNARY_OPS: dict[type[_ast.unaryop], Callable[[float], float]] = {
    _ast.USub: _operator.neg,
    _ast.UAdd: _operator.pos,
}


def _ast_eval(node: _ast.expr) -> float:
    """Recursively evaluate a parsed arithmetic AST node — no eval() needed."""
    if isinstance(node, _ast.Constant):
        if isinstance(node.value, (int, float)):
            return float(node.value)
        raise ValueError(f"Unsupported literal: {node.value!r}")
    if isinstance(node, _ast.BinOp):
        binary = _BINARY_OPS.get(type(node.op))
        if binary is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return binary(_ast_eval(node.left), _ast_eval(node.right))
    if isinstance(node, _ast.UnaryOp):
        unary = _UNARY_OPS.get(type(node.op))
        if unary is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return unary(_ast_eval(node.operand))
    raise ValueError(f"Unsupported expression: {type(node).__name__}")


# ---------------------------------------------------------------------------
# search_documents
# ---------------------------------------------------------------------------

@tool_registry.register(
    name="search_documents",
    description=(
        "Search the uploaded document database for passages relevant to a "
        "query. Returns the most relevant text excerpts with source information."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The search query to find relevant document passages.",
            },
        },
        "required": ["query"],
    },
)
def search_documents(query: str) -> str:
    """Execute a RAG retrieval and return formatted context."""
    from ..rag import doc_processor
    from ..utils.scope import current_request_scope

    logger.info(f"[TOOL] search_documents: query={query!r}")
    # The model calls this, so the workspace comes from the request rather than the
    # arguments, and its absence raises.
    scope = current_request_scope()
    results = doc_processor.retrieve_context(query, top_k=5, scope=scope)
    if not results:
        return "No relevant documents found for this query."
    return doc_processor.format_context_for_llm(results, max_length=4000)


# ---------------------------------------------------------------------------
# list_documents
# ---------------------------------------------------------------------------

@tool_registry.register(
    name="list_documents",
    description="List the documents that have been uploaded and ingested into this workspace.",
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def list_documents() -> str:
    """Return a human-readable list of the request workspace's ingested documents."""
    from ..db import db
    from ..utils.scope import current_request_scope

    logger.info("[TOOL] list_documents")
    # As search_documents: the model calls this, so the workspace comes from the request.
    scope = current_request_scope()
    try:
        documents = db.documents.list_all(scope=scope)
    except Exception as exc:
        logger.exception("[TOOL] list_documents failed")
        return f"Could not retrieve documents: {exc}"

    if not documents:
        return "No documents have been uploaded yet."

    lines = [f"{len(documents)} document(s) in the system:\n"]
    for doc in documents:
        name = doc.get("filename", "unknown")
        chunks = doc.get("chunk_count", "?")
        created = doc.get("created_at", "")
        lines.append(f"  - {name}  ({chunks} chunks, uploaded {created})")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# get_current_datetime
# ---------------------------------------------------------------------------

@tool_registry.register(
    name="get_current_datetime",
    description="Get the current date and time.",
    parameters={
        "type": "object",
        "properties": {},
        "required": [],
    },
)
def get_current_datetime() -> str:
    """Return the current local date and time as a readable string."""
    logger.info("[TOOL] get_current_datetime")
    now = datetime.now()
    return now.strftime("%A, %B %d, %Y at %H:%M:%S")


# ---------------------------------------------------------------------------
# calculate
# ---------------------------------------------------------------------------

_SAFE_MATH_RE = re.compile(r"^[\d\s\+\-\*\/\.\(\)\%\,]+$")

@tool_registry.register(
    name="calculate",
    description=(
        "Evaluate a mathematical expression and return the result. "
        "Supports basic arithmetic: +, -, *, /, ** (power), % (modulo), "
        "and parentheses."
    ),
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "The math expression to evaluate, e.g. '(12 + 8) * 3'.",
            },
        },
        "required": ["expression"],
    },
)
def calculate(expression: str) -> str:
    """Safely evaluate a math expression."""
    logger.info(f"[TOOL] calculate: {expression!r}")

    if not _SAFE_MATH_RE.match(expression):
        return "Invalid expression - only numbers and basic arithmetic operators (+, -, *, /, **, %, parentheses) are allowed."

    try:
        tree = _ast.parse(expression, mode='eval')
        result = _ast_eval(tree.body)
        return str(int(result) if result == int(result) else result)
    except Exception as exc:  # noqa: BLE001 — evaluates a user-supplied expression — the failure modes are the user's and are returned as text
        return f"Calculation error: {exc}"
