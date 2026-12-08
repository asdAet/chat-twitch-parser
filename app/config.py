from __future__ import annotations

import copy
import logging
import os
import random
import threading
from dataclasses import dataclass

from .storage import load_json, save_json_atomic

# Задайте здесь свои значения, если не хотите передавать через CLI или .env
DEFAULT_NICKNAME = "your_nickname"
DEFAULT_CHANNEL = "channel_name"
DEFAULT_CONFIG_PATH = "app_config.json"
DEFAULT_CONFIG = {
    "twitch": {
        "nickname": DEFAULT_NICKNAME,
        "channel": DEFAULT_CHANNEL,
        "token": "",
        "irc_host": "irc.chat.twitch.tv",
        "irc_port": 6697,
        "use_ssl": True,
        "static_nick": False,
    },
    "ui": {
        "filters": {
            "name_query": "",
            "name_list": [],
            "only_owner": False,
            "only_mod": False,
            "only_vip": False,
            "only_sub": False,
            "hide_bots": False,
        }
    },
}


def _anonymous_nick() -> str:
    """Return an anonymous nick Twitch accepts.

    Twitch only allows digits after the ``justinfan`` prefix; any letter makes
    the IRC server answer ``Improperly formatted auth`` and drop the session.
    """
    digits = "".join(random.choice("0123456789") for _ in range(8))
    return f"justinfan{digits}"


def _env(name: str, default: str | None = None) -> str | None:
    """Small helper for environment lookups."""
    return os.environ.get(name, default)


def _env_bool(name: str) -> bool | None:
    value = _env(name)
    if value is None:
        return None
    return value.lower() not in {"0", "false", "no", "off", ""}


@dataclass
class Settings:
    nickname: str
    channel: str
    oauth_token: str = "SCHMOOPIIE"
    irc_host: str = "irc.chat.twitch.tv"
    irc_port: int = 6697
    use_ssl: bool = True


def build_settings(
    nickname: str | None = None,
    oauth_token: str | None = None,
    channel: str | None = None,
    irc_host: str | None = None,
    irc_port: int | None = None,
    use_ssl: bool | None = None,
    defaults: dict | None = None,
) -> Settings:
    """Merge CLI/UI values, environment and config defaults.

    Precedence: explicit value > environment > app_config.json > built-in default.
    OAuth token is optional; without it the client uses anonymous Twitch mode.
    """
    defaults = dict(defaults or {})

    nickname = nickname or _env("TWITCH_NICK") or _env("TWITCH_NICKNAME") or defaults.get("nickname")
    nickname = str(nickname).strip() if nickname else ""
    # Placeholders and previously generated anonymous nicks are not real logins.
    if nickname in {DEFAULT_NICKNAME, ""} or nickname.lower().startswith("justinfan"):
        nickname = ""

    oauth_token = (
        oauth_token
        or _env("TWITCH_OAUTH_TOKEN")
        or defaults.get("token")
        or ""
    )
    oauth_token = str(oauth_token).strip()
    is_anonymous = not oauth_token or oauth_token == "SCHMOOPIIE"
    # Keep the user-provided nickname before it may be replaced with justinfan.
    channel_fallback = nickname
    if is_anonymous:
        oauth_token = "SCHMOOPIIE"
        nickname = _anonymous_nick()
    elif not nickname:
        raise ValueError(
            "Для входа с OAuth токеном укажите ник Twitch (--nick, TWITCH_NICK или поле «Ник»)."
        )

    channel = (
        channel
        or _env("TWITCH_CHANNEL")
        or defaults.get("channel")
        or channel_fallback
        or DEFAULT_CHANNEL
    )
    if channel in {"", DEFAULT_CHANNEL}:
        channel = channel_fallback or DEFAULT_CHANNEL
    irc_host = (
        irc_host
        or _env("TWITCH_IRC_HOST")
        or defaults.get("irc_host")
        or "irc.chat.twitch.tv"
    )
    irc_port = int(irc_port or _env("TWITCH_IRC_PORT") or defaults.get("irc_port") or 6697)

    if use_ssl is None:
        env_ssl = _env_bool("TWITCH_USE_SSL")
        use_ssl = env_ssl if env_ssl is not None else bool(defaults.get("use_ssl", True))

    return Settings(
        nickname=nickname,
        oauth_token=oauth_token,
        channel=channel.lstrip("#"),
        irc_host=irc_host,
        irc_port=irc_port,
        use_ssl=use_ssl,
    )


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class AppConfigStore:
    """Thread-safe JSON-backed config store with atomic writes."""

    def __init__(self, path: str = DEFAULT_CONFIG_PATH) -> None:
        self.path = path
        self.config: dict = {}
        self._lock = threading.RLock()
        self.load()

    def load(self) -> dict:
        with self._lock:
            data = load_json(self.path, {})
            if not isinstance(data, dict):
                logging.warning("Конфиг %s имеет неверный формат, используются значения по умолчанию", self.path)
                data = {}
            self.config = _deep_merge(DEFAULT_CONFIG, data)
            return self.config

    def save(self, config: dict | None = None) -> None:
        with self._lock:
            if config is not None:
                self.config = _deep_merge(DEFAULT_CONFIG, config)
            save_json_atomic(self.path, self.config)

    def patch(self, values: dict) -> dict:
        """Merge a partial config update and persist it under one lock."""
        with self._lock:
            self.config = _deep_merge(self.config, values or {})
            save_json_atomic(self.path, self.config)
            return self.config
