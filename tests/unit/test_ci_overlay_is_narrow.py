"""The CI overlay replaces what a runner cannot provide, and nothing else.

`docker-compose.ci.yml` exists so the `security-smoke` job can boot the shipped stack
on a GitHub-hosted runner: there is no disk for a 9.7 GB Ollama image on top of a ~10 GB app image, and on some
runners no port 443 free on every address.

That is a standing hazard. The job's whole value is that it attacks the configuration
*as shipped*, so every key this overlay grows is a key the job stops testing — and it
would stay green while doing less, which is the failure mode worth a test. The ticket
(ROADMAP P2-2) states the rule as: a job that rewrites the thing it is verifying proves
something else.

So this pins the overlay's surface exactly. It is deliberately an equality check rather
than a "does not contain" check: a new key nobody thought of fails it too.
"""

from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="PyYAML parses the compose files")

_ROOT = Path(__file__).resolve().parents[2]
_OVERLAY = _ROOT / "docker-compose.ci.yml"
_SHIPPED = _ROOT / "docker-compose.yml"
_NGINX = _ROOT / "docker-compose.nginx.yml"


class _TagTolerantLoader(yaml.SafeLoader):
    """Compose's merge tags (`!reset`, `!override`) are not YAML that SafeLoader knows."""


for _tag in ("!reset", "!override"):
    _TagTolerantLoader.add_constructor(
        _tag, lambda loader, node: loader.construct_sequence(node)
    )


def _load(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_TagTolerantLoader)


def _overlay() -> dict:
    return _load(_OVERLAY)


def _shipped() -> dict:
    return yaml.safe_load(_SHIPPED.read_text(encoding="utf-8"))


def _devices(service: dict) -> list:
    return service["deploy"]["resources"]["reservations"]["devices"]


def test_overlay_declares_only_services() -> None:
    assert set(_overlay()) == {"services"}


def test_overlay_touches_only_ollama_and_nginx() -> None:
    assert set(_overlay()["services"]) == {"ollama", "nginx"}


def test_overlay_changes_only_ollamas_image_command_and_healthcheck() -> None:
    assert set(_overlay()["services"]["ollama"]) == {"image", "command", "healthcheck"}


def test_overlay_publishes_nginxs_shipped_ports_on_loopback_and_changes_nothing_else() -> None:
    shipped = _load(_NGINX)["services"]["nginx"]["ports"]
    assert _overlay()["services"]["nginx"] == {
        "ports": [f"127.0.0.1:{port}" for port in shipped]
    }


def test_overlay_names_nothing_the_security_smoke_job_probes() -> None:
    """Proxy trust and the nginx config are the assertions; they stay shipped."""
    text = _OVERLAY.read_text(encoding="utf-8")
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    named = [k for k in ("TRUSTED_PROXY_IPS", "networks", "volumes", "environment") if k in body]
    assert named == []


def test_the_shipped_stack_starts_without_a_gpu() -> None:
    """Compose refuses to start a service that reserves a device the host does not have."""
    reserving = [
        name
        for name, service in _shipped()["services"].items()
        if "reservations" in service.get("deploy", {}).get("resources", {})
    ]
    assert reserving == []


def test_the_gpu_file_gives_the_card_to_app_and_ollama() -> None:
    services = _load(_ROOT / "docker-compose.gpu.yml")["services"]
    drivers = {name: [d["driver"] for d in _devices(service)] for name, service in services.items()}
    assert drivers == {"app": ["nvidia"], "ollama": ["nvidia"]}
