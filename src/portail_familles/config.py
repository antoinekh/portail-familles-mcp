"""Settings: environment variables first, then the user's config file."""
from __future__ import annotations

import os
from pathlib import Path

URL_ENV = "PORTAIL_FAMILLES_URL"
EMAIL_ENV = "PORTAIL_FAMILLES_EMAIL"
PASSWORD_ENV = "PORTAIL_FAMILLES_PASSWORD"
READ_ONLY_ENV = "PORTAIL_FAMILLES_READ_ONLY"
LOG_DIR_ENV = "PORTAIL_FAMILLES_LOG_DIR"
CONFIG_FILE_ENV = "PORTAIL_FAMILLES_CONFIG"


def _xdg_dir(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback) / "portail-familles"


CONFIG_FILE = Path(os.environ.get(CONFIG_FILE_ENV) or _xdg_dir("XDG_CONFIG_HOME", ".config") / "config.env")
CACHE_DIR = _xdg_dir("XDG_CACHE_HOME", ".cache")
LOG_DIR = Path(os.environ.get(LOG_DIR_ENV) or _xdg_dir("XDG_STATE_HOME", ".local/state"))


class ConfigError(RuntimeError):
    """A required setting is missing."""


def _file_values() -> dict[str, str]:
    values: dict[str, str] = {}
    if not CONFIG_FILE.exists():
        return values
    for line in CONFIG_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def setting(name: str) -> str:
    return os.environ.get(name) or _file_values().get(name, "")


def base_url() -> str:
    url = setting(URL_ENV).rstrip("/")
    if not url:
        raise ConfigError(f"set {URL_ENV} (for example https://<town>.portail-familles.net) in the environment or in {CONFIG_FILE}")
    return url


def credentials() -> tuple[str, str]:
    email, password = setting(EMAIL_ENV), setting(PASSWORD_ENV)
    if not email or not password:
        raise ConfigError(f"set {EMAIL_ENV} and {PASSWORD_ENV} in the environment or in {CONFIG_FILE}")
    return email, password


def read_only() -> bool:
    return setting(READ_ONLY_ENV) == "1"
