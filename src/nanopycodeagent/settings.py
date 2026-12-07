"""User-level configuration for nanoPyCodeAgent.

The config file at ``~/.nanoPyCodeAgent/settings.json`` may carry an ``env``
mapping that supplies ``ANTHROPIC_*`` values for keys that are not already set
in the environment (environment variables win). Its top-level
``permission_mode`` and ``permission_review`` settings are read once when an
invocation starts.
"""

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
from urllib.parse import urlsplit

SETTINGS_PATH = Path.home() / ".nanoPyCodeAgent" / "settings.json"
DEFAULT_MAX_TOKENS = 32768
DEFAULT_REVIEW_MODE = "llm"
DEFAULT_SYSTEM_ONE_MODEL = "typesafe/jev-1.14"
DEFAULT_SYSTEM_ONE_BASE_URL = "https://openrouter.ai/api/alpha/decisions"
DEFAULT_REVIEW_PASS_THRESHOLD = 0.5
DEFAULT_SYSTEM_ONE_STRATEGY = "two_question"

REVIEW_MODES = ("llm", "system_one")
SYSTEM_ONE_STRATEGIES = ("two_question", "multiclass", "binary")

_ALLOWED_REVIEW_KEYS = frozenset({
    "mode",
    "model",
    "base_url",
    "api_key",
    "auth_token",
    "pass_threshold",
    "strategy",
})


def is_openrouter_https_url(value: str | None) -> bool:
    """Return True only for HTTPS URLs hosted on openrouter.ai."""
    if not isinstance(value, str) or not value:
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() == "openrouter.ai"


def validate_pass_threshold(value: object, field: str = "pass_threshold") -> float:
    """Validate that a System One pass probability threshold lies in (0, 1]."""
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number in (0, 1]")
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number in (0, 1]") from None
    if not math.isfinite(threshold) or threshold <= 0.0 or threshold > 1.0:
        raise ValueError(f"{field} must be a number in (0, 1]")
    return threshold


def validate_review_strategy(value: object, field: str = "strategy") -> str:
    """Validate a System One question layout name."""
    if not isinstance(value, str) or value not in SYSTEM_ONE_STRATEGIES:
        raise ValueError(
            f"{field} must be one of: " + ", ".join(SYSTEM_ONE_STRATEGIES)
        )
    return value


@dataclass(frozen=True)
class ReviewConfig:
    """Resolved startup configuration for automatic permission review."""

    mode: str = DEFAULT_REVIEW_MODE
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    auth_token: str | None = None
    pass_threshold: float = DEFAULT_REVIEW_PASS_THRESHOLD
    strategy: str = DEFAULT_SYSTEM_ONE_STRATEGY

    def __post_init__(self) -> None:
        if self.mode not in REVIEW_MODES:
            raise ValueError('review mode must be "llm" or "system_one"')
        if self.base_url is not None:
            _validate_url(self.base_url, "review base_url")
        validated_threshold = validate_pass_threshold(self.pass_threshold, "pass_threshold")
        object.__setattr__(self, "pass_threshold", validated_threshold)
        validate_review_strategy(self.strategy, "strategy")


def _read_settings_object(path: Path | None = None) -> dict | None:
    try:
        raw = (path or SETTINGS_PATH).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("settings.json must contain a JSON object")
    return value


def _non_empty_str(value: object, field: str, *, allow_empty_placeholder: bool = False) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    stripped = value.strip()
    if not stripped:
        if allow_empty_placeholder:
            return None
        raise ValueError(f"{field} must be a non-empty string")
    return stripped


def _validate_url(value: str, field: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{field} must be an http(s) URL")
    return value


def _parse_pass_threshold(value: object, field: str) -> float:
    return validate_pass_threshold(value, field)


def load_permission_mode(path: Path | None = None) -> str:
    """Read the startup-only permission mode; missing settings default to auto."""
    value = _read_settings_object(path)
    if value is None:
        return "auto"
    mode = value.get("permission_mode", "auto")
    if mode not in ("auto", "full"):
        raise ValueError('permission_mode must be "auto" or "full"')
    return mode


def resolve_review_config(
    *,
    mode: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    pass_threshold: float | None = None,
    strategy: str | None = None,
    path: Path | None = None,
) -> ReviewConfig:
    """Resolve permission-review settings: CLI > environment > settings file > defaults."""
    settings_obj = _read_settings_object(path)
    file_review: dict = {}
    if settings_obj is not None and "permission_review" in settings_obj:
        raw_review = settings_obj["permission_review"]
        if not isinstance(raw_review, dict):
            raise ValueError("permission_review must be a JSON object")
        unknown = sorted(set(raw_review) - _ALLOWED_REVIEW_KEYS)
        if unknown:
            raise ValueError(f"permission_review contains unknown keys: {', '.join(unknown)}")
        file_review = raw_review

    def pick_str(
        cli_value: str | None,
        env_key: str,
        file_key: str,
        *,
        cli_name: str,
        default: str | None = None,
    ) -> str | None:
        if cli_value is not None:
            return _non_empty_str(cli_value, cli_name)
        if env_key in os.environ:
            return _non_empty_str(os.environ[env_key], env_key)
        if file_key in file_review:
            return _non_empty_str(
                file_review[file_key],
                f"permission_review.{file_key}",
                allow_empty_placeholder=True,
            ) or default
        return default

    resolved_mode = pick_str(
        mode, "NANOPY_REVIEW_MODE", "mode", cli_name="--review-mode", default=DEFAULT_REVIEW_MODE
    )
    if resolved_mode not in REVIEW_MODES:
        raise ValueError('review mode must be "llm" or "system_one"')

    default_model = DEFAULT_SYSTEM_ONE_MODEL if resolved_mode == "system_one" else None
    resolved_model = pick_str(
        model, "NANOPY_REVIEW_MODEL", "model", cli_name="--review-model", default=default_model
    )

    default_base_url = DEFAULT_SYSTEM_ONE_BASE_URL if resolved_mode == "system_one" else None
    resolved_base_url = pick_str(
        base_url, "NANOPY_REVIEW_BASE_URL", "base_url", cli_name="--review-base-url", default=default_base_url
    )
    if resolved_base_url is not None:
        resolved_base_url = _validate_url(resolved_base_url, "review base_url")

    # Credentials: dedicated env > explicit settings-file key > ambient
    # OPENROUTER_API_KEY (strictly restricted to OpenRouter HTTPS endpoints).
    resolved_api_key: str | None = None
    if os.environ.get("NANOPY_REVIEW_API_KEY", "").strip():
        resolved_api_key = os.environ["NANOPY_REVIEW_API_KEY"].strip()
    elif "api_key" in file_review:
        resolved_api_key = _non_empty_str(
            file_review["api_key"],
            "permission_review.api_key",
            allow_empty_placeholder=True,
        )
    if (
        resolved_api_key is None
        and resolved_mode == "system_one"
        and is_openrouter_https_url(resolved_base_url)
        and os.environ.get("OPENROUTER_API_KEY", "").strip()
    ):
        resolved_api_key = os.environ["OPENROUTER_API_KEY"].strip()

    resolved_auth_token: str | None = None
    if os.environ.get("NANOPY_REVIEW_AUTH_TOKEN", "").strip():
        resolved_auth_token = os.environ["NANOPY_REVIEW_AUTH_TOKEN"].strip()
    elif "auth_token" in file_review:
        resolved_auth_token = _non_empty_str(
            file_review["auth_token"],
            "permission_review.auth_token",
            allow_empty_placeholder=True,
        )

    if pass_threshold is not None:
        resolved_threshold = _parse_pass_threshold(pass_threshold, "--review-pass-threshold")
    elif "NANOPY_REVIEW_PASS_THRESHOLD" in os.environ:
        resolved_threshold = _parse_pass_threshold(
            os.environ["NANOPY_REVIEW_PASS_THRESHOLD"].strip(),
            "NANOPY_REVIEW_PASS_THRESHOLD",
        )
    elif "pass_threshold" in file_review and file_review["pass_threshold"] is not None:
        resolved_threshold = _parse_pass_threshold(
            file_review["pass_threshold"], "permission_review.pass_threshold"
        )
    else:
        resolved_threshold = DEFAULT_REVIEW_PASS_THRESHOLD

    resolved_strategy = pick_str(
        strategy,
        "NANOPY_REVIEW_STRATEGY",
        "strategy",
        cli_name="--review-strategy",
        default=DEFAULT_SYSTEM_ONE_STRATEGY,
    )
    if resolved_strategy not in SYSTEM_ONE_STRATEGIES:
        raise ValueError(
            "review strategy must be one of: " + ", ".join(SYSTEM_ONE_STRATEGIES)
        )

    return ReviewConfig(
        mode=resolved_mode,
        model=resolved_model,
        base_url=resolved_base_url,
        api_key=resolved_api_key,
        auth_token=resolved_auth_token,
        pass_threshold=resolved_threshold,
        strategy=resolved_strategy,
    )


def resolve_max_tokens(override: int | None = None) -> int:
    """Resolve the per-reply limit: explicit value, environment, file, default."""
    if override is not None:
        if isinstance(override, bool) or not isinstance(override, int) or override < 1:
            raise ValueError("--max-tokens must be a positive integer")
        return override
    load_settings_env()
    value = os.environ.get("ANTHROPIC_MAX_TOKENS")
    if value is None:
        return DEFAULT_MAX_TOKENS
    try:
        limit = int(value)
    except ValueError:
        raise ValueError("ANTHROPIC_MAX_TOKENS must be a positive integer") from None
    if limit < 1:
        raise ValueError("ANTHROPIC_MAX_TOKENS must be a positive integer")
    return limit


def load_settings_env(path: Path | None = None) -> None:
    """Apply the ``env`` mapping from the config file into ``os.environ``.

    Only ``ANTHROPIC_*`` keys that are not already present are set, so
    environment variables take precedence over the config file and unrelated
    variables are never injected. Empty, whitespace-only, and non-string
    values are skipped (the documented example ships the keys as empty-string
    placeholders). A missing file is normal; a malformed one raises — fix or
    delete it.
    """
    if path is None:
        path = SETTINGS_PATH
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return
    for key, value in json.loads(raw).get("env", {}).items():
        if not key.startswith("ANTHROPIC_"):
            continue
        if isinstance(value, str) and value.strip():
            os.environ.setdefault(key, value.strip())
