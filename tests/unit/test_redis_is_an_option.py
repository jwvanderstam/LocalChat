"""Redis is on in the shipped stack, and one overlay takes it out completely.

Half of it is the failure to prevent: a container nobody uses, or an app that waits for a
container that is not there.
"""

import importlib
from pathlib import Path

import redis
import yaml

from src import config

_ROOT = Path(__file__).resolve().parents[2]


class _Loader(yaml.SafeLoader):
    """Compose's `!reset` removes a key; plain YAML does not know it."""


_Loader.add_constructor("!reset", lambda loader, node: "removed")


def _services(name: str) -> dict:
    return yaml.load((_ROOT / name).read_text(encoding="utf-8"), Loader=_Loader)["services"]


def test_the_shipped_stack_starts_redis_and_uses_it():
    services = _services("docker-compose.yml")

    assert services["app"]["environment"]["REDIS_ENABLED"] == "${REDIS_ENABLED:-true}"
    assert services["app"]["depends_on"]["redis"] == {"condition": "service_healthy"}
    assert "profiles" not in services["redis"]


def test_the_overlay_switches_off_the_app_and_the_container_together():
    assert _services("docker-compose.no-redis.yml") == {
        "app": {"environment": {"REDIS_ENABLED": "false"}, "depends_on": {"redis": "removed"}},
        "redis": {"deploy": {"replicas": 0}},
    }


def test_a_password_with_any_character_reaches_redis_as_it_was_set(monkeypatch):
    password = "pa/ss?w#rd%41@:"
    try:
        with monkeypatch.context() as env:
            env.setenv("REDIS_ENABLED", "true")
            env.setenv("REDIS_HOST", "redis")
            env.setenv("REDIS_PORT", "6379")
            env.setenv("REDIS_PASSWORD", password)
            importlib.reload(config)
            uri = config.RATELIMIT_STORAGE_URI
    finally:
        importlib.reload(config)

    used = redis.Redis.from_url(uri).connection_pool.connection_kwargs
    assert (used["host"], used["port"], used["db"], used["password"]) == ("redis", 6379, 1, password)
