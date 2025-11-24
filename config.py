from __future__ import annotations

import os
import random
from dataclasses import dataclass

# Задайте здесь свои значения, если не хотите передавать через CLI или .env
DEFAULT_NICKNAME = "your_nickname"
DEFAULT_CHANNEL = "channel_name"


def _anonymous_nick() -> str:
    return f"justinfan{random.randint(10000, 99999)}"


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
    nickname = nickname or _env("TWITCH_NICK") or _env("TWITCH_NICKNAME") or DEFAULT_NICKNAME
    oauth_token = oauth_token or _env("TWITCH_OAUTH_TOKEN") or "SCHMOOPIIE"
    is_anonymous = not oauth_token or oauth_token == "SCHMOOPIIE"
    if is_anonymous:
        oauth_token = "SCHMOOPIIE"
        if not nickname or not nickname.lower().startswith("justinfan"):
            nickname = _anonymous_nick()

    channel = channel or _env("TWITCH_CHANNEL") or DEFAULT_CHANNEL or nickname or ""
    if channel in {"", "channel_name"}:
        channel = nickname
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
