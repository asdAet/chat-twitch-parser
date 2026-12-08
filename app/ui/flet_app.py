"""Flet composition root: wire views, mount tabs and own the window lifecycle."""

from __future__ import annotations

import threading

import flet as ft

from ..config import AppConfigStore
from ..telegram.manager import TelegramManager
from ..telegram.relay import TelegramRelay
from ..twitch.manager import TwitchClientManager
from .chat_view import ChatView
from .filters_view import FiltersView
from .page_ops import ensure_clipboard_service, safe_update
from .pump import MessagePump
from .telegram.accounts_view import TelegramAccountsView
from .telegram.auth_view import TelegramAuthView
from .telegram.controller import TelegramUiController
from .theme import PALETTE, apply_page_shell
from .twitch_settings_view import TwitchSettingsView


def _build_tabs(tabs: list[ft.Control]) -> ft.Tabs:
    return ft.Tabs(
        selected_index=0,
        length=len(tabs),
        expand=1,
        content=ft.Column(
            controls=[
                ft.TabBar(
                    tabs=[
                        ft.Tab(label="Чат"),
                        ft.Tab(label="Фильтры"),
                        ft.Tab(label="Телеграм"),
                        ft.Tab(label="Аккаунты"),
                        ft.Tab(label="Настройки"),
                        ft.Tab(label="Консоль"),
                    ],
                    indicator_color=PALETTE.accent,
                    label_color=PALETTE.text,
                    unselected_label_color=PALETTE.muted,
                    divider_color=PALETTE.border,
                ),
                ft.TabBarView(controls=tabs, expand=True),
            ],
            spacing=0,
            expand=True,
        ),
    )


def run_flet_app(
    manager: TwitchClientManager,
    tg_manager: TelegramManager,
    relay: TelegramRelay,
    config_store: AppConfigStore,
) -> None:
    """Start Flet UI. Blocks until window/tab is closed."""

    def app(page: ft.Page) -> None:
        apply_page_shell(page)
        try:
            ensure_clipboard_service(page)
        except Exception:
            pass

        chat = ChatView(page)
        filters = FiltersView(page, config_store, relay)
        filters.start()
        twitch = TwitchSettingsView(page, manager, config_store, on_status=chat.append_status)
        controller = TelegramUiController(page, tg_manager)
        auth_view = TelegramAuthView(page, controller)
        accounts_view = TelegramAccountsView(page, controller)

        tabs = _build_tabs(
            [
                chat.build_chat_tab(),
                filters.build(),
                auth_view.build(),
                accounts_view.build(),
                twitch.build(),
                chat.build_console_tab(),
            ]
        )
        layout = ft.Column(
            controls=[
                ft.Container(height=1, bgcolor=PALETTE.border),
                ft.Container(expand=True, content=tabs),
            ],
            spacing=0,
            expand=True,
        )

        page.add(layout)
        safe_update(page)

        pump = MessagePump(page, manager.bus, chat, filters)
        pump.start()

        def cleanup(_=None) -> None:
            filters.stop()
            pump.stop()
            relay.stop()

            # Never block the Flet event loop while shutting down Telethon/Twitch.
            def shutdown() -> None:
                manager.shutdown()
                tg_manager.stop()

            threading.Thread(target=shutdown, daemon=True).start()

        page.on_disconnect = cleanup

    ft.run(app, view=ft.AppView.FLET_APP)
