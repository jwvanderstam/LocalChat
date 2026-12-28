"""Every refusal and every failure is answered by ``answer_errors``, not by the routes.

Driven on the real application, because what matters is where the answer is made: inside the
middleware that adds the security headers and the request id.
"""

import pytest
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from src.app_fastapi import create_app
from src.services.errors import ServiceError


@pytest.fixture
def client() -> TestClient:
    app = create_app({"TESTING": True})

    @app.get("/refused")
    def refused() -> None:
        raise ServiceError(409, "Still in use")

    @app.get("/broken")
    def broken() -> None:
        raise RuntimeError("password=hunter2")

    @app.get("/breaks-midway")
    def breaks_midway() -> StreamingResponse:
        def chunks():
            yield "first"
            raise RuntimeError("too late for a status")

        return StreamingResponse(chunks())

    return TestClient(app)


def test_a_refusal_keeps_its_status_and_message(client):
    answer = client.get("/refused")
    assert (answer.status_code, answer.json()) == (409, {"success": False, "message": "Still in use"})


def test_a_failure_is_a_500_that_does_not_repeat_the_error(client):
    answer = client.get("/broken")
    assert (answer.status_code, answer.json()) == (500, {"success": False, "message": "Internal server error"})


@pytest.mark.parametrize("path", ["/refused", "/broken"])
def test_the_answer_carries_the_headers_every_response_has(client, path):
    headers = client.get(path).headers
    assert headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" in headers
    assert headers["x-request-id"]


def test_a_failure_is_logged_with_its_route_and_traceback(client, caplog):
    client.get("/broken")
    record = next(r for r in caplog.records if r.getMessage() == "GET /broken failed")
    assert record.exc_info[0] is RuntimeError


def test_a_failure_after_the_response_began_is_not_answered_twice(client):
    with pytest.raises(RuntimeError, match="too late for a status"):
        client.get("/breaks-midway")


@pytest.mark.parametrize(
    ("method", "path", "status", "error", "message"),
    [
        ("GET", "/missing", 404, "NotFound", "Resource not found"),
        ("GET", "/route/<script>alert(1)</script>", 404, "NotFound", "Resource not found"),
        ("POST", "/api/status", 405, "MethodNotAllowed", "Method not allowed"),
    ],
)
def test_an_unknown_path_or_method_is_answered_in_json(client, method, path, status, error, message):
    response = client.request(method, path)

    assert response.status_code == status
    assert response.json() == {"success": False, "error": error, "message": message}
