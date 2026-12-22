"""Running migrations at startup must leave the application's logging alone.

`migrations/env.py` applies alembic.ini's logging for the command line. In process that
once switched off every `src.*` logger, then only their INFO lines, for the life of the
process: the app kept serving and stopped saying anything, a `MultipleHeads` error on
every boot included.
"""

from __future__ import annotations

import logging
import runpy
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

ENV_PY = Path(__file__).resolve().parents[2] / "migrations" / "env.py"


def _run_env(cmd_opts: Namespace | None) -> tuple[MagicMock, MagicMock]:
    """Execute env.py as Alembic would; the `fileConfig` and `create_engine` it called."""
    context = MagicMock()
    context.config.cmd_opts = cmd_opts
    context.config.config_file_name = "alembic.ini"
    context.is_offline_mode.return_value = False
    with patch("alembic.context", context), patch("sqlalchemy.create_engine") as create_engine, \
         patch("logging.config.fileConfig") as file_config:
        runpy.run_path(str(ENV_PY))
    context.run_migrations.assert_called_once_with()
    return file_config, create_engine


def test_in_process_migrations_do_not_touch_logging():
    root = logging.getLogger()
    before = root.level, root.handlers[:]
    _run_env(cmd_opts=None)[0].assert_not_called()
    assert (root.level, root.handlers[:]) == before


def test_the_command_line_uses_alembic_ini():
    _run_env(cmd_opts=Namespace())[0].assert_called_once_with("alembic.ini")


def test_migrations_connect_with_the_configured_sslmode(monkeypatch):
    """env.py once built its own URL without it, so `require` did not reach the migrations."""
    monkeypatch.setattr("src.config.PG_SSLMODE", "verify-full")
    _, create_engine = _run_env(cmd_opts=None)
    assert create_engine.call_args.kwargs["connect_args"]["sslmode"] == "verify-full"
