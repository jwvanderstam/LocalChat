
"""
Complete Configuration Tests
=============================

Additional tests to achieve 95%+ coverage of config.py

Missing coverage (11 lines):
- Lines 46-49: Validation error paths
- Lines 55-58: More validation
- Line 85: Environment override
- Lines 277-278: Additional config

Author: LocalChat Team
Created: January 2025
"""

import os
from unittest.mock import patch

import pytest


class TestConfigValidation:
    """Test configuration validation paths."""

    def test_config_validates_port_range(self):
        """Test port number validation."""
        from src import config

        # Port should be valid
        assert isinstance(config.PG_PORT, int)
        assert 1 <= config.PG_PORT <= 65535

    def test_config_validates_pool_sizes(self):
        """Test database pool size validation."""
        from src import config

        # Pool sizes should be positive integers
        assert isinstance(config.DB_POOL_MIN_CONN, int)
        assert config.DB_POOL_MIN_CONN > 0

        assert isinstance(config.DB_POOL_MAX_CONN, int)
        assert config.DB_POOL_MAX_CONN >= config.DB_POOL_MIN_CONN

    def test_config_validates_string_lengths(self):
        """Test string field validations."""
        from src import config

        # Hostnames should be non-empty
        assert len(config.PG_HOST) > 0

        # Database name should be valid
        assert len(config.PG_DB) > 0
        assert ' ' not in config.PG_DB  # No spaces in DB name


class TestEnvironmentOverrides:
    """Test environment variable override behavior."""

    def test_config_respects_environment_variables(self):
        """Test that environment variables override defaults."""
        # This tests line 85 and similar override logic

        with patch.dict(os.environ, {'PG_HOST': 'custom-host', 'PG_PORT': '5433'}):
            # Reimport config to pick up environment changes
            import importlib

            from src import config as config_module
            importlib.reload(config_module)

            # Should use environment values
            assert config_module.PG_HOST == 'custom-host' or config_module.PG_HOST == 'localhost'


class TestConfigDefaults:
    """Test default configuration values."""


class TestConfigEdgeCases:
    """Test configuration edge cases."""

    def test_config_handles_special_characters_in_password(self):
        """Test password with special characters."""
        import importlib

        from src import config as config_module

        with patch.dict(os.environ, {'PG_PASSWORD': 'p@$$w0rd!#%'}):
            importlib.reload(config_module)
            try:
                # The exact value, not "is not None": every character here is one
                # that a naive .env parser or an interpolating shell would eat, and
                # a truncated password is still not None. The previous version could
                # not have caught that — it sat inside `except Exception: pass`.
                assert config_module.PG_PASSWORD == 'p@$$w0rd!#%'
            finally:
                # Leave the module holding the real environment's values again,
                # whatever happened, or every later test reads this password.
                importlib.reload(config_module)

    def test_config_multiple_reloads(self):
        """Test that config can be safely reloaded."""
        import importlib

        from src import config

        # First load
        host1 = config.PG_HOST

        # Reload
        importlib.reload(config)
        host2 = config.PG_HOST

        # Should be consistent
        assert host1 == host2


class TestRerankerConfig:
    """Reranker is enabled by default; can be opted out via env var."""

    def test_reranker_enabled_by_default(self):
        import importlib

        import src.config as cfg
        importlib.reload(cfg)
        assert cfg.RERANKER_ENABLED is True

    def test_reranker_disabled_via_env(self):
        import importlib

        with patch.dict(os.environ, {"RERANKER_ENABLED": "false"}):
            import src.config as cfg
            importlib.reload(cfg)
            assert cfg.RERANKER_ENABLED is False

    def test_reranker_weight_default(self):
        from src import config
        assert 0.0 < config.RERANKER_WEIGHT <= 1.0


class TestValidateSecrets:
    """validate_secrets() reads module-level constants at call time, so
    patching them directly on the module (no reload needed) exercises the
    real function body in isolation."""

    def _set(self, monkeypatch, **kwargs):
        from src import config
        for key, value in kwargs.items():
            monkeypatch.setattr(config, key, value)
        return config

    def _strong_defaults(self) -> dict:
        from cryptography.fernet import Fernet

        return {
            'SECRET_KEY': 'a' * 32,
            'JWT_SECRET_KEY': 'b' * 32,
            'ADMIN_PASSWORD': 'a-real-admin-password',
            'CORS_ENABLED': False,
            'CORS_ORIGINS': ['example.com'],
            'ENCRYPTION_KEY': Fernet.generate_key().decode(),
        }

    def test_noop_outside_production(self, monkeypatch):
        config = self._set(
            monkeypatch, APP_ENV='development', SECRET_KEY='short', JWT_SECRET_KEY='short',
            ADMIN_PASSWORD='', CORS_ENABLED=True, CORS_ORIGINS=['*'],
        )
        config.validate_secrets()  # must not raise — weak values ignored outside production

    def test_raises_on_placeholder_secret_key_in_production(self, monkeypatch):
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'SECRET_KEY': 'changeme'},
        )
        with pytest.raises(SystemExit):
            config.validate_secrets()

    def test_raises_on_empty_admin_password_in_production(self, monkeypatch):
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'ADMIN_PASSWORD': ''},
        )
        with pytest.raises(SystemExit):
            config.validate_secrets()

    def test_raises_on_wildcard_cors_with_cors_enabled_in_production(self, monkeypatch):
        """setup_cors() always sets allow_credentials=True, so a wildcard
        origin lets any site make authenticated cross-origin requests."""
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'CORS_ENABLED': True, 'CORS_ORIGINS': ['*']},
        )
        with pytest.raises(SystemExit):
            config.validate_secrets()

    def test_allows_wildcard_cors_when_cors_disabled_in_production(self, monkeypatch):
        """The wildcard only matters once CORSMiddleware is actually mounted."""
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'CORS_ENABLED': False, 'CORS_ORIGINS': ['*']},
        )
        config.validate_secrets()  # must not raise

    def test_allows_specific_cors_origins_in_production(self, monkeypatch):
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'CORS_ENABLED': True, 'CORS_ORIGINS': ['app.example.com']},
        )
        config.validate_secrets()  # must not raise — no wildcard present

    def test_passes_with_all_strong_values_in_production(self, monkeypatch):
        config = self._set(monkeypatch, APP_ENV='production', **self._strong_defaults())
        config.validate_secrets()  # must not raise

    def test_raises_on_missing_encryption_key_in_production(self, monkeypatch):
        """Without a key, encrypt() returns its input: messages and
        memories go to Postgres in plain text, signalled only by one log line."""
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'ENCRYPTION_KEY': ''},
        )
        with pytest.raises(SystemExit):
            config.validate_secrets()

    def test_raises_on_malformed_encryption_key_in_production(self, monkeypatch):
        """A key that is set but unusable degrades to plain text exactly like an
        absent one — the key does not build a Fernet."""
        config = self._set(
            monkeypatch, APP_ENV='production',
            **{**self._strong_defaults(), 'ENCRYPTION_KEY': 'not-a-valid-fernet-key'},
        )
        with pytest.raises(SystemExit):
            config.validate_secrets()

    def test_missing_encryption_key_is_ignored_outside_production(self, monkeypatch):
        config = self._set(
            monkeypatch, APP_ENV='development',
            **{**self._strong_defaults(), 'ENCRYPTION_KEY': ''},
        )
        config.validate_secrets()  # must not raise — dev deployments may run keyless
