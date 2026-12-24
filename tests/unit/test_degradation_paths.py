"""P2-4b — the exception paths that change behaviour, driven rather than assumed.

The handlers that were failing **silently** and gained a log. The assertion is
  on what the caller gets when the optional part fails — never on the log call,
  which would restate the code. One of these (the settings page) is the case
  that would have caught a real bug in this PR: the `stats = {}` assignment was
  destroyed by the script that added the logging, and no test noticed.
"""

from unittest.mock import MagicMock, Mock

import pytest

pytestmark = pytest.mark.unit


class TestAPageStillRendersWhenItsStatsDoNot:
    """The regression guard for the bug this PR introduced and then fixed."""

    def test_settings_falls_back_to_empty_stats(self, monkeypatch):
        from src.routes_fastapi import web_routes
        from src.services import admin_stats

        def _boom(_state):
            raise RuntimeError("stats backend down")

        monkeypatch.setattr(admin_stats, "gather_admin_stats", _boom)

        captured = {}

        class _Templates:
            def TemplateResponse(self, *args, **kwargs):
                captured.update(kwargs.get("context") or (args[2] if len(args) > 2 else {}))
                return "rendered"

        monkeypatch.setattr(web_routes, "_templates", lambda _request: _Templates())
        # Only an administrator's page gathers stats (R-6); without this the fallback
        # under test is never reached and the assertion below holds vacuously.
        monkeypatch.setattr(web_routes, "_caller_is_admin", lambda _request: True)

        request = MagicMock()
        request.app.state.docs_service.get_fragment.return_value = None

        assert web_routes.settings(request) == "rendered"
        assert captured.get("stats") == {}


class TestVisionSuggestionFallsBackWhenVramCannotBeRead:
    def test_a_failing_probe_yields_the_cpu_safe_model(self):
        from src.ollama_client import OllamaClient

        client = OllamaClient.__new__(OllamaClient)
        client.get_gpu_info = Mock(side_effect=RuntimeError("nvidia-smi exploded"))

        model, rationale = client.suggest_vision_model()

        assert model == "moondream:1.8b"
        assert "CPU" in rationale
