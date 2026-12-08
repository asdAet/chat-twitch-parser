from __future__ import annotations

import os
import random
import json
import copy
from dataclasses import dataclass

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
    str1 = "0123456789"
    str2 = "abcdefghijklmnopqrstuvwxyz"
    str3 = str2.upper()
    alphabet = str1 + str2 + str3
    ls = list(alphabet)
    random.shuffle(ls)
    psw = "".join(random.choice(ls) for _ in range(8))
    return f"justinfan{psw}"


def _env(name: str, default: str | None = None) -> str | None:
    """Small helper for environment lookups."""
    return os.environ.get(name, default)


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
) -> Settings:
    """Merge CLI args with environment defaults. OAuth token optional (anonymous by default)."""
    nickname = nickname or _env("TWITCH_NICK") or _env("TWITCH_NICKNAME")
    oauth_token = oauth_token or _env("TWITCH_OAUTH_TOKEN") or "SCHMOOPIIE"
    is_anonymous = not oauth_token or oauth_token == "SCHMOOPIIE"
    # Save the user-provided nickname BEFORE it may be overwritten with justinfan,
    # so it can still be used as the channel fallback.
    channel_fallback = nickname
    if is_anonymous:
        oauth_token = "SCHMOOPIIE"
        nickname = _anonymous_nick()
    else:
        nickname = nickname or DEFAULT_NICKNAME

    channel = channel or _env("TWITCH_CHANNEL") or channel_fallback or DEFAULT_CHANNEL
    if channel in {"", "channel_name"}:
        channel = channel_fallback or nickname
    irc_host = irc_host or _env("TWITCH_IRC_HOST") or "irc.chat.twitch.tv"
    irc_port = int(irc_port or _env("TWITCH_IRC_PORT") or 6697)
    use_ssl_env = _env("TWITCH_USE_SSL")
    use_ssl = (
        use_ssl
        if use_ssl is not None
        else False if use_ssl_env and use_ssl_env.lower() in {"0", "false", "no"} else True
    )

    if not nickname:
        raise ValueError("Nickname is required (set TWITCH_NICK or pass --nick).")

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
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


class AppConfigStore:
    """Simple JSON-backed config store with defaults."""

    def __init__(self, path: str = DEFAULT_CONFIG_PATH) -> None:
        self.path = path
        self.config: dict = {}
        self.load()

    def load(self) -> dict:
        data = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        self.config = _deep_merge(DEFAULT_CONFIG, data)
        return self.config

    def save(self, config: dict | None = None) -> None:
        if config is not None:
            self.config = _deep_merge(DEFAULT_CONFIG, config)
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)
