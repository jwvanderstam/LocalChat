"""P0-1 — every route that addresses an object by id is scoped to a workspace.

The audit found a class of defect rather than a list of bugs (C1, C2): the workspace
guard authorised the caller against *their* workspace, and the database call then
acted on an object in *any* workspace. Fixing the routes one by one leaves the next
route free to repeat it, so this module tests the property, not the instances:

* :class:`TestEveryScopedCallNamesItsScope` walks the AST of ``src/`` and fails when
  any call to a workspace-scoped database method omits ``scope=``. That is the
  productised form of the audit's own scan, and it is what catches a *new* route.
* The behavioural tests prove the scope that arrives is the one the guard authorised
  — the caller's own workspace, never a foreign one, never absent.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from src.security_fastapi import create_access_token
from src.utils.scope import ALL_WORKSPACES, scope_predicate
from tests.utils.app import route_app

_ROOT = Path(__file__).resolve().parents[2]
# Both trees, not just src/. The first version of this scan read src/ alone, and a
# fixture in tests/integration/ calling delete_document() without a scope reached CI
# before anything noticed — that suite needs Postgres, so it does not run locally.
_SCANNED = (_ROOT / "src", _ROOT / "tests")

# Every database method that reaches a workspace-owned object. A method listed here
# without a keyword-only `scope` fails TestScopedMethodsRequireTheArgument, so the
# list and the signatures cannot drift apart. A method on a repository QP-4 has moved is
# named with the attribute that holds it ("documents.retire"): its own name is short and
# shared — `workspaces.retire` is not scoped — so the bare name would match the wrong calls.
SCOPED_METHODS = {
    "documents.retire",
    # QP-5: the ingest writes and the annotation insert open their connection with a scope.
    "documents.insert",
    "documents.update",
    "documents.retire_chunks",
    "documents.insert_chunks",
    "annotations.add",
    "documents.chunk_by_id",
    "documents.citable_chunk_ids",
    "documents.adjacent_chunks",
    "documents.search_text",
    "documents.retire_all",
    "memories.retire",
    "memories.retire_all",
    "memories.unextracted_conversations",
    "annotations.for_chunk",
    "annotations.retire",
    "conversations.messages",
    "conversations.save_message",
    "conversations.has_message",
    "conversations.document_filter",
    "conversations.set_document_filter",
    "conversations.set_title",
    "conversations.retire",
    "connectors.claim_document",
    "connectors.find_document",
    "connectors.get",
    "connectors.update",
    "connectors.retire",
    "connectors.rename_document",
    "connectors.retire_document",
    # P2-1b-ii: the filters where `workspace_id=None` used to mean every workspace.
    "documents.search_similar",
    "documents.search_lexical",
    "documents.similarity_for_chunks",
    "documents.count",
    "documents.chunk_count",
    "documents.chunk_statistics",
    "documents.list_all",
    "documents.stale",
    "conversations.count",
    "conversations.list_page",
    "conversations.retire_all",
    "conversations.low_confidence_queries",
    "connectors.list_all",
    "memories.search",
    "memories.is_duplicate",
    "memories.list_page",
    # P2-1b-iii: one scoped transaction per workspace, since RLS sees only one.
    "memories._search_in_scope",
}

WS = "11111111-1111-1111-1111-111111111111"
OTHER_WS = "22222222-2222-2222-2222-222222222222"
USER = "33333333-3333-3333-3333-333333333333"


def _auth(role: str = "user") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(USER, {'role': role})}"}


def _client(router, prefix: str, member_role: str = "owner") -> TestClient:
    """A caller who is *member_role* of WS and a member of nothing else."""
    state = MagicMock()
    state.db.is_connected = True
    # Revocation is fail-closed and now runs on the workspace path too, so a bare
    # MagicMock reads every token as revoked. users.get_role decides admin, and must
    # say "user" for these tests to exercise the member path at all.
    state.db.tokens.is_revoked.return_value = False
    state.db.users.get_role.return_value = "user"
    state.db.api_keys.resolve.return_value = None
    state.db.members.role.return_value = member_role
    state.db.members.for_user.return_value = [{"id": WS}]
    state.db.workspaces.default_id.return_value = WS
    state.db.conversations.list_page.return_value = []
    state.db.conversations.count.return_value = 0
    app = route_app()
    app.include_router(router, prefix=prefix)
    app.state = state
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.unit
class TestEveryScopedCallNamesItsScope:
    """The IVP: a workspace-scoped query cannot be reached without naming a scope."""

    def _offenders(self) -> list[str]:
        offenders = []
        for root in _SCANNED:
            for path in sorted(root.rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    name = _called(node)
                    if name not in SCOPED_METHODS:
                        continue
                    if any(kw.arg == "scope" for kw in node.keywords):
                        continue
                    offenders.append(f"{path.relative_to(_ROOT)}:{node.lineno} {name}()")
        return offenders

    def test_no_call_omits_the_scope(self):
        offenders = self._offenders()
        assert not offenders, (
            "These calls reach a workspace-scoped object without naming a scope, "
            "which is how C1/C2 happened. Pass scope=get_scope(request), or "
            "scope=ALL_WORKSPACES when the path is deliberately installation-wide:\n  "
            + "\n  ".join(offenders)
        )

    def test_the_scan_recognises_an_unscoped_call(self):
        """The scan is only worth having if it matches the shape it hunts for."""
        call = next(
            n
            for n in ast.walk(ast.parse("db.documents.retire(42, 'user')"))
            if isinstance(n, ast.Call)
        )
        assert _called(call) == "documents.retire"
        assert _called(call) in SCOPED_METHODS
        assert not any(kw.arg == "scope" for kw in call.keywords)

    def test_a_shared_short_name_on_another_repository_is_not_matched(self):
        call = next(
            n for n in ast.walk(ast.parse("db.workspaces.retire('ws', deleted_by='u')"))
            if isinstance(n, ast.Call)
        )
        assert _called(call) == "workspaces.retire"
        assert _called(call) not in SCOPED_METHODS


@pytest.mark.unit
class TestScopedMethodsRequireTheArgument:
    """Every scoped method takes `scope` keyword-only, with no default to fall back to."""

    def test_scope_is_keyword_only_and_mandatory(self):
        from src.db import Database

        problems = []
        for name in sorted(SCOPED_METHODS):
            repository, _, method_name = name.rpartition(".")
            owner = _REPOSITORIES.get(repository) if repository else Database
            method = getattr(owner, method_name, None)
            if method is None:
                problems.append(f"{name}: no such method on Database")
                continue
            scope = inspect.signature(method).parameters.get("scope")
            if scope is None:
                problems.append(f"{name}: takes no scope")
            elif scope.kind is not inspect.Parameter.KEYWORD_ONLY:
                problems.append(f"{name}: scope is not keyword-only")
            elif scope.default is not inspect.Parameter.empty:
                problems.append(f"{name}: scope has a default, so it can be omitted")
        assert not problems, problems


def _called(call: ast.Call) -> str | None:
    """``db.documents.retire(...)`` -> "documents.retire" when that is listed, else "retire"."""
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    if isinstance(func.value, ast.Attribute):
        qualified = f"{func.value.attr}.{func.attr}"
        if qualified in SCOPED_METHODS or func.value.attr in _REPOSITORY_ATTRS:
            return qualified
    return func.attr


def _repository_attributes() -> dict[str, str]:
    """``{"DocumentsRepository": "documents", ...}``, read from ``Database.__init__``."""
    tree = ast.parse((_ROOT / "src" / "db" / "__init__.py").read_text(encoding="utf-8"))
    found = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and isinstance(node.targets[0], ast.Attribute)
        ):
            found[node.value.func.id] = node.targets[0].attr
    return found


_CLASS_TO_ATTR = _repository_attributes()
_REPOSITORY_ATTRS = frozenset(_CLASS_TO_ATTR.values())


def _repository_classes() -> dict[str, type]:
    from src import db as db_package

    return {attr: getattr(db_package, cls) for cls, attr in _CLASS_TO_ATTR.items()}


_REPOSITORIES = _repository_classes()


def _scoped_db_methods() -> dict[str, ast.FunctionDef]:
    """Every method in src/db that takes a keyword-only ``scope``, keyed as SCOPED_METHODS is."""
    found = {}
    for path in sorted((_ROOT / "src" / "db").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            attr = _CLASS_TO_ATTR.get(cls.name)
            for node in cls.body:
                if isinstance(node, ast.FunctionDef) and node.name != "get_connection" and any(
                    a.arg == "scope" for a in node.args.kwonlyargs
                ):
                    found[f"{attr}.{node.name}" if attr else node.name] = node
    return found


def _connections_missing_the_scope(method: ast.FunctionDef) -> list[int]:
    """Lines where *method* opens a connection without handing it its own ``scope``."""
    return [
        call.lineno
        for call in ast.walk(method)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "get_connection"
        and not any(
            kw.arg == "scope" and isinstance(kw.value, ast.Name) and kw.value.id == "scope"
            for kw in call.keywords
        )
    ]


@pytest.mark.unit
class TestScopedMethodsHandTheirScopeToTheConnection:
    """P2-1b's seam: row-level security acts on the connection, so the scope must reach it.

    A method that takes a scope and opens its connection without one would, once the role
    switch is on, run as the owner and bypass every policy — while the matrix above still
    reports it as scoped. ADR-5.
    """

    def test_the_scan_finds_exactly_the_scoped_methods(self):
        # Non-vacuity, and drift in both directions: a scan that found nothing would pass
        # the test below, and a new scoped method must join SCOPED_METHODS too.
        assert set(_scoped_db_methods()) == SCOPED_METHODS

    def test_every_scoped_method_passes_its_scope_to_get_connection(self):
        problems = [
            f"{name}: line {line}"
            for name, method in sorted(_scoped_db_methods().items())
            for line in _connections_missing_the_scope(method)
        ]
        assert not problems, (
            "These open a connection without their scope, so row-level security would "
            "never see it. Use self.get_connection(scope=scope):\n  " + "\n  ".join(problems)
        )

    def test_the_check_recognises_a_connection_without_the_scope(self):
        method = ast.parse(
            "def f(self, *, scope):\n"
            "    with self.get_connection() as a: pass\n"
            "    with self.get_connection(scope=ALL_WORKSPACES) as b: pass\n"
            "    with self.get_connection(scope=scope) as c: pass\n"
        ).body[0]
        assert isinstance(method, ast.FunctionDef)
        assert _connections_missing_the_scope(method) == [2, 3]


@pytest.mark.unit
class TestScopePredicateRefusesAnAbsentScope:
    """`None` used to mean "every workspace". It now means "you forgot"."""

    def test_none_raises(self):
        with pytest.raises(ValueError, match="workspace scope is required"):
            scope_predicate(None, "workspace_id")  # type: ignore[arg-type]

    def test_empty_string_raises(self):
        with pytest.raises(ValueError, match="workspace scope is required"):
            scope_predicate("", "workspace_id")

    def test_all_workspaces_adds_no_predicate(self):
        assert scope_predicate(ALL_WORKSPACES, "workspace_id") == ("", [])

    def test_a_workspace_id_is_parameterised_not_interpolated(self):
        sql, params = scope_predicate(WS, "d.workspace_id")
        assert sql == " AND d.workspace_id = %s"
        assert params == [WS]
        assert WS not in sql


@pytest.mark.unit
class TestTheScopeReachingTheQueryIsTheAuthorisedOne:
    """A member's scope is their own workspace — never a foreign one, never absent."""

    def test_document_delete_is_scoped_to_the_callers_workspace(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "editor")
        client.app.state.db.documents.retire.return_value = True
        client.delete("/api/documents/42", headers=_auth())
        assert client.app.state.db.documents.retire.call_args.kwargs["scope"] == WS

    def test_naming_another_workspace_moves_the_scope_it_does_not_widen_it(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "editor")
        client.app.state.db.documents.retire.return_value = True
        client.delete("/api/documents/42", headers={**_auth(), "X-Workspace-ID": OTHER_WS})
        scope = client.app.state.db.documents.retire.call_args.kwargs["scope"]
        assert scope == OTHER_WS
        assert scope is not ALL_WORKSPACES

    def test_chunk_context_is_scoped(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "viewer")
        client.app.state.db.documents.chunk_by_id.return_value = None
        client.get("/api/documents/chunks/7/context", headers=_auth())
        assert client.app.state.db.documents.chunk_by_id.call_args.kwargs["scope"] == WS

    def test_a_chunk_outside_the_scope_reads_as_not_found(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "viewer")
        client.app.state.db.documents.chunk_by_id.return_value = None
        resp = client.get("/api/documents/chunks/7/context", headers=_auth())
        assert resp.status_code == 404

    def test_text_search_is_scoped(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "viewer")
        client.app.state.db.documents.search_text.return_value = []
        client.post("/api/documents/search-text", json={"search_text": "x"}, headers=_auth())
        assert client.app.state.db.documents.search_text.call_args.kwargs["scope"] == WS

    def test_conversation_delete_is_scoped(self):
        from src.routes_fastapi.memory_routes import router

        client = _client(router, "/api", "editor")
        client.app.state.db.conversations.retire.return_value = True
        client.delete(f"/api/conversations/{OTHER_WS}", headers=_auth())
        assert client.app.state.db.conversations.retire.call_args.kwargs["scope"] == WS

    def test_memory_delete_is_scoped(self):
        from src.routes_fastapi.longterm_memory_routes import router

        client = _client(router, "/api/memory", "editor")
        client.app.state.db.memories.retire.return_value = True
        client.delete("/api/memory/00000000-0000-4000-8000-000000000601", headers=_auth())
        assert client.app.state.db.memories.retire.call_args.kwargs["scope"] == WS

    def test_annotation_delete_is_scoped(self):
        from src.routes_fastapi.annotation_routes import router

        client = _client(router, "/api", "editor")
        client.app.state.db.annotations.retire.return_value = True
        client.delete("/api/annotations/00000000-0000-4000-8000-000000000601", headers=_auth())
        assert client.app.state.db.annotations.retire.call_args.kwargs["scope"] == WS

    def test_connector_read_is_scoped(self):
        from src.routes_fastapi.connector_routes import router

        client = _client(router, "/api", "owner")
        client.app.state.db.connectors.get.return_value = None
        client.get("/api/connectors/00000000-0000-4000-8000-000000000601", headers=_auth())
        assert client.app.state.db.connectors.get.call_args.kwargs["scope"] == WS


@pytest.mark.unit
class TestClearRetiresWithinOneWorkspace:
    """D2 — /clear is a workspace-scoped retire; destroy is a separate, admin-only TP."""

    def test_clear_requires_owner_not_editor(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "editor")
        resp = client.delete("/api/documents/clear", headers=_auth())
        assert resp.status_code == 403

    def test_clear_retires_only_the_callers_workspace(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "owner")
        client.app.state.db.documents.retire_all.return_value = 3
        resp = client.delete("/api/documents/clear", headers=_auth())
        assert resp.status_code == 200
        assert client.app.state.db.documents.retire_all.call_args.kwargs["scope"] == WS

    def test_purge_all_is_not_reachable_by_a_workspace_owner(self):
        from src.routes_fastapi.document_routes import router

        client = _client(router, "/api/documents", "owner")
        resp = client.delete("/api/documents/purge-all", headers=_auth())
        assert resp.status_code in (401, 403)
        assert not client.app.state.db.documents.purge_all.called
