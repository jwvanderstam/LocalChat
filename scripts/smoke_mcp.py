"""Prove the MCP endpoint of a running LocalChat with a real MCP client.

    python scripts/smoke_mcp.py https://127.0.0.1 --host YOUR_DOMAIN --search

Signs in as the administrator (ADMIN_PASSWORD), creates a workspace and a key for it, and
connects as an assistant would. Without ``--search`` it expects the search to report that it
could not run, which is what an installation without a model server must say. With it, it
uploads a document and expects the passage back. It leaves the workspace behind, so point it
at a throwaway stack.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

FACT = "The lighthouse keeper repaints the lantern room every seventh spring."
QUESTION = "When does the lighthouse keeper repaint the lantern room?"


async def _key_for_a_new_workspace(http: httpx2.AsyncClient, *, upload: bool) -> str:
    async def post(path: str, **kwargs) -> httpx2.Response:
        response = await http.post(path, **kwargs)
        response.raise_for_status()
        return response

    await post("/api/auth/login", json={"username": "admin", "password": os.environ["ADMIN_PASSWORD"]})
    created = await post("/api/workspaces", json={"name": f"mcp-smoke-{uuid.uuid4().hex[:8]}"})
    workspace_id = created.json()["workspace"]["id"]
    if upload:
        await post(
            "/api/documents/upload",
            headers={"X-Workspace-ID": workspace_id},
            files={"files": ("lighthouse.txt", FACT.encode(), "text/plain")},
        )
    key = await post(f"/api/workspaces/{workspace_id}/keys", json={"name": "smoke", "role": "viewer"})
    return str(key.json()["key"])


async def _problem(base_url: str, host: str | None, *, search: bool) -> str | None:
    """What is wrong with the endpoint, or None."""
    options = {
        "base_url": base_url,
        "headers": {"Host": host} if host else {},
        "verify": False,  # a throwaway stack signs its own certificate
        "timeout": 120,
    }
    async with httpx2.AsyncClient(**options) as admin:
        key = await _key_for_a_new_workspace(admin, upload=search)
        session = await admin.post("/mcp", json={})
        if session.status_code != 403:
            return f"an administrator's session got {session.status_code}, not 403"

    async with httpx2.AsyncClient(**options) as http:
        if (status := (await http.post("/mcp", json={})).status_code) != 401:
            return f"a request without a key got {status}, not 401"
        http.headers["Authorization"] = f"Bearer {key}"
        async with Client(streamable_http_client(f"{base_url}/mcp", http_client=http)) as client:
            tools = [tool.name for tool in (await client.list_tools()).tools]
            result = await client.call_tool("search_documents", {"query": QUESTION})

    text = result.content[0].text
    print(f"tools: {tools}\nerror: {result.is_error}\n{text}")
    if tools != ["search_documents"]:
        return f"unexpected tools: {tools}"
    if search and (result.is_error or FACT not in text or "lighthouse.txt" not in text):
        return "the search did not return the uploaded passage"
    if not search and not (result.is_error and "unavailable" in text):
        return "a search that could not run was not reported as one"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("--host", help="Host header, when the address is not the site's name")
    parser.add_argument("--search", action="store_true", help="expect a working search")
    args = parser.parse_args()
    problem = asyncio.run(_problem(args.base_url, args.host, search=args.search))
    print(f"FAILED: {problem}" if problem else "OK")
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
