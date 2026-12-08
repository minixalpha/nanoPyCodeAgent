"""Shared fixtures for the test suite."""

import os

import pytest

from nanopycodeagent import settings

_MANAGED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_MAX_TOKENS",
    "NANOPY_REVIEW_MODE",
    "NANOPY_REVIEW_MODEL",
    "NANOPY_REVIEW_BASE_URL",
    "NANOPY_REVIEW_API_KEY",
    "NANOPY_REVIEW_AUTH_TOKEN",
    "NANOPY_REVIEW_PASS_THRESHOLD",
    "NANOPY_REVIEW_STRATEGY",
    "OPENROUTER_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_config(monkeypatch, tmp_path):
    """Keep every test off the real config file and ambient ANTHROPIC_* vars.

    ``settings.SETTINGS_PATH`` is redirected into an empty temp dir (so tests
    never read the developer's ~/.nanoPyCodeAgent/settings.json), and the
    managed env vars are cleared up front and restored afterwards —
    ``load_settings_env`` writes to ``os.environ`` directly, which monkeypatch
    would not roll back on its own.
    """
    monkeypatch.setattr(settings, "SETTINGS_PATH", tmp_path / "settings.json")
    saved = {key: os.environ.pop(key, None) for key in _MANAGED_ENV}
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
