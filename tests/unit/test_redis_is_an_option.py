"""Redis is on in the shipped stack, and one overlay takes it out completely.

Half of it is the failure to prevent: a container nobody uses, or an app that waits for a
container that is not there.
"""

from pathlib import Path

import yaml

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
        "redis": {"profiles": ["off"]},
    }
