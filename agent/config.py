"""
agent/config.py — environment variable loading and fail-fast validation.

validate_env() is called once, at startup, from main.py. If a required key
is missing we want the process to refuse to start with a clear message —
not crash confusingly on the first chat request.
"""

import os

REQUIRED_ENV_VARS = [
    "GEMINI_API_KEY",
    "BRAVE_API_KEY",
]


class ConfigError(RuntimeError):
    """Raised when required configuration is missing at startup."""


def validate_env() -> None:
    missing = [name for name in REQUIRED_ENV_VARS if not os.getenv(name)]
    if missing:
        raise ConfigError(
            "Missing required environment variable(s): "
            f"{', '.join(missing)}. "
            "Copy .env.example to .env and fill these in before starting the server."
        )


def get_gemini_api_key() -> str:
    return os.environ["GEMINI_API_KEY"]


def get_brave_api_key() -> str:
    return os.environ["BRAVE_API_KEY"]