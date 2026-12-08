"""Twitch settings tab: connection form, restart and config persistence."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import flet as ft

from ..config import AppConfigStore, Settings, build_settings
from ..twitch.manager import TwitchClientManager
from .page_ops import safe_update, show_snackbar
from .theme import PALETTE, Palette, action_button, divider, section_block


class TwitchSettingsView:
    """Owns the Twitch form fields and the connect/disconnect actions."""

    def __init__(
        self,
        page: ft.Page,
        manager: TwitchClientManager,
        config_store: AppConfigStore,
        *,
        on_status: Callable[[str], None] | None = None,
        palette: Palette = PALETTE,
    ) -> None:
        self.page = page
        self.manager = manager
        self.config_store = config_store
        self.on_status = on_status
        self.palette = palette

        initial = manager.current_settings or Settings(
            nickname="",
            channel="",
            oauth_token="SCHMOOPIIE",
            irc_host="irc.chat.twitch.tv",
            irc_port=6697,
            use_ssl=True,
        )

        self.nick_field = ft.TextField(
            label="Ник (нужен с токеном)",
            value=initial.nickname,
            autofocus=False,
            dense=True,
            expand=1,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
        )
        self.channel_field = ft.TextField(
            label="Канал",
            value=initial.channel,
            dense=True,
            expand=1,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
        )
        self.token_field = ft.TextField(
            label="OAuth токен (необязательно)",
            value="" if initial.oauth_token == "SCHMOOPIIE" else initial.oauth_token,
            password=True,
            can_reveal_password=True,
            dense=True,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
        )
        self.host_field = ft.TextField(
            label="IRC хост",
            value=initial.irc_host,
            dense=True,
            expand=2,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
        )
        self.port_field = ft.TextField(
            label="IRC порт",
            value=str(initial.irc_port),
            dense=True,
            expand=1,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
        )
        self.ssl_switch = ft.Switch(
            label="SSL",
            value=initial.use_ssl,
            active_color=palette.accent,
            label_text_style=ft.TextStyle(size=13, color=palette.text),
        )

    def build(self) -> ft.Container:
        palette = self.palette
        settings_section = section_block(
            "Подключение к Twitch",
            [
                ft.Row(
                    controls=[self.nick_field, self.channel_field],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                self.token_field,
                ft.Row(
                    controls=[self.host_field, self.port_field, self.ssl_switch],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                divider(palette),
                ft.Row(
                    controls=[
                        action_button("Подключить", self.apply, primary=True, palette=palette),
                        action_button("Отключить", self.disconnect, primary=False, palette=palette),
                    ],
                    spacing=8,
                    wrap=True,
                ),
            ],
            expand=True,
            spacing=12,
            hint=(
                "Для просмотра чата токен не нужен — без него вход анонимный. "
                "Токен нужен только для чтения от имени аккаунта (scope chat:read)."
            ),
            palette=palette,
        )
        return ft.Container(
            expand=True,
            padding=16,
            content=settings_section,
        )

    def apply(self, _=None) -> None:
        """Read form, restart client in background, and log result."""
        try:
            irc_port = int(self.port_field.value.strip()) if self.port_field.value.strip() else 6697
        except ValueError:
            show_snackbar(self.page, "Порт должен быть числом", color="#FF7A7A")
            return

        raw_nick = self.nick_field.value.strip()
        try:
            new_settings = build_settings(
                nickname=self.nick_field.value.strip() or None,
                oauth_token=self.token_field.value.strip() or None,
                channel=self.channel_field.value.strip().lstrip("#") or None,
                irc_host=self.host_field.value.strip() or None,
                irc_port=irc_port,
                use_ssl=self.ssl_switch.value,
            )
        except ValueError as exc:
            show_snackbar(self.page, str(exc), color="#FF7A7A")
            return
        # Never persist the generated justinfan nickname: it would break a later
        # authenticated login when the field is sent as NICK together with the token.
        stored_nick = "" if raw_nick.startswith("justinfan") else raw_nick

        # Reflect normalized values (e.g., resolved SSL mode and channel).
        self.nick_field.value = stored_nick
        self.channel_field.value = new_settings.channel
        self.token_field.value = "" if new_settings.oauth_token == "SCHMOOPIIE" else new_settings.oauth_token
        self.host_field.value = new_settings.irc_host
        self.port_field.value = str(new_settings.irc_port)
        self.ssl_switch.value = new_settings.use_ssl

        def do_restart() -> None:
            self.manager.restart(new_settings)

        threading.Thread(target=do_restart, daemon=True).start()
        show_snackbar(self.page, "Параметры применены, идёт подключение")
        safe_update(self.page)
        # Persist Twitch settings to config
        try:
            self.config_store.patch(
                {
                    "twitch": {
                        "nickname": stored_nick or "your_nickname",
                        "channel": new_settings.channel,
                        "token": new_settings.oauth_token if new_settings.oauth_token != "SCHMOOPIIE" else "",
                        "irc_host": new_settings.irc_host,
                        "irc_port": new_settings.irc_port,
                        "use_ssl": new_settings.use_ssl,
                    }
                }
            )
        except Exception:
            logging.exception("Не удалось сохранить настройки Twitch")

    def disconnect(self, _=None) -> None:
        def update_ui() -> None:
            if self.on_status is not None:
                self.on_status("Отключено от Twitch")
            else:
                safe_update(self.page)

        def task() -> None:
            self.manager.shutdown()
            try:
                self.page.loop.call_soon_threadsafe(update_ui)
            except Exception:
                pass
            show_snackbar(self.page, "Отключено")

        threading.Thread(target=task, daemon=True).start()
