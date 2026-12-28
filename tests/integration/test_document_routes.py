"""What the document routes answer without a database, and what they refuse.

The shared `client` has no database behind it. What the routes do with one is covered in
tests/unit/test_document_routes_full.py and by the suites that run against Postgres.
"""

import pytest


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "upload"), ("GET", "test"), ("GET", "search-text"), ("GET", "clear"), ("POST", "list")],
)
def test_another_method_is_refused(client, method, path):
    assert client.request(method, f"/api/documents/{path}").status_code == 405


@pytest.mark.parametrize(
    ("path", "body", "field"),
    [
        ("test", {}, "query"),
        ("test", {"query": ""}, "query"),
        ("test", {"query": "x" * 2000}, "query"),
        ("search-text", {}, "search_text"),
        ("search-text", {"search_text": ""}, "search_text"),
    ],
)
def test_a_bad_field_is_named(client, path, body, field):
    response = client.post(f"/api/documents/{path}", json=body)

    assert response.status_code == 400
    assert response.json()["message"].startswith(field)


def test_an_upload_without_files_is_refused(client):
    response = client.post("/api/documents/upload")

    assert response.status_code == 400
    assert response.json()["success"] is False


def test_an_unsupported_file_is_refused(client):
    response = client.post(
        "/api/documents/upload", files={"files": ("malware.exe", b"MZ", "application/octet-stream")}
    )

    assert (response.status_code, response.json()["message"]) == (400, "No supported files found")


@pytest.mark.parametrize(("method", "path"), [("GET", "list"), ("GET", "stats"), ("DELETE", "clear")])
def test_a_database_that_is_down_is_a_503(client, method, path):
    response = client.request(method, f"/api/documents/{path}")

    assert response.status_code == 503
    assert response.json()["success"] is False
