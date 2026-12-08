import argparse
import logging
import os

from .bus import MessageBus
from .config import AppConfigStore, build_settings
from .telegram.manager import TelegramManager
from .telegram.relay import TelegramRelay
from .twitch.manager import TwitchClientManager
from .ui.flet_app import run_flet_app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Flet UI Twitch chat relay (nickname only).")
    parser.add_argument("--nick", "--nickname", dest="nick", help="Отображаемый ник (обязателен)")
    parser.add_argument("--channel", dest="channel", help="Канал Twitch (по умолчанию как ник)")
    parser.add_argument(
        "--token",
        dest="token",
        help="Опциональный OAuth токен, если нужен доступ от имени аккаунта",
    )
    parser.add_argument("--irc-host", dest="irc_host", help="Кастомный IRC хост")
    parser.add_argument("--irc-port", dest="irc_port", type=int, help="Кастомный IRC порт")
    parser.add_argument("--no-ssl", dest="no_ssl", action="store_true", help="Отключить SSL для IRC")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config_store = AppConfigStore()
    cfg = config_store.config

    log_level = os.environ.get("CHAT_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="[%(asctime)s] %(levelname)s %(message)s",
    )

    try:
        settings = build_settings(
            nickname=args.nick,
            oauth_token=args.token,
            channel=args.channel,
            irc_host=args.irc_host,
            irc_port=args.irc_port,
            use_ssl=False if args.no_ssl else None,
            defaults=cfg["twitch"],
        )
    except ValueError as exc:
        logging.error(exc)
        raise SystemExit(1) from exc

    bus = MessageBus()
    manager = TwitchClientManager(bus)
    tg_manager = TelegramManager(bus)
    relay = TelegramRelay(bus, tg_manager)
    relay.start()
    # Не подключаемся автоматически — ждём нажатия кнопки в UI.
    manager.current_settings = settings

    run_flet_app(manager, tg_manager, relay, config_store)

    manager.shutdown()
    relay.stop()
    tg_manager.stop()


if __name__ == "__main__":
    main()
