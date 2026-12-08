import asyncio
import queue
import threading
from collections.abc import Callable
from datetime import datetime, timezone

import flet as ft

from config import Settings, AppConfigStore, build_settings
from twitch_manager import TwitchClientManager
from telegram_manager import TelegramManager
from telegram_relay import TelegramRelay


def _safe_update(page: ft.Page) -> bool:
    """Update page unless the Flet session has already been destroyed."""
    try:
        page.update()
        return True
    except RuntimeError as exc:
        if "destroyed session" in str(exc).lower():
            return False
        raise


def _ensure_clipboard_service(page: ft.Page) -> tuple[ft.Clipboard, bool]:
    for service in page.services:
        if isinstance(service, ft.Clipboard):
            return service, False

    clipboard = ft.Clipboard()
    page.services.append(clipboard)
    return clipboard, True


def _copy_to_clipboard(page: ft.Page, text: str, preview: str | None = None) -> bool:
    """Copy text via Flet Clipboard service (compatible with Flet 0.80+)."""
    set_clipboard = getattr(page, "set_clipboard", None)
    if callable(set_clipboard):
        try:
            set_clipboard(text)
            _show_copy_animation(page, preview or text)
            return True
        except Exception:
            pass

    try:
        clipboard_service, service_created = _ensure_clipboard_service(page)
        if service_created:
            _safe_update(page)
    except Exception:
        return False

    async def _copy_async() -> None:
        try:
            if service_created:
                await asyncio.sleep(0.05)
            await clipboard_service.set(text)
            _show_copy_animation(page, preview or text)
        except Exception:
            _show_snackbar(page, "Не удалось скопировать", color="#ef4444")

    try:
        page.run_task(_copy_async)
        return True
    except Exception:
        return False


def _show_snackbar(page: ft.Page, text: str, color: str | None = None) -> None:
    def _show() -> None:
        try:
            page.show_dialog(ft.SnackBar(content=text, bgcolor=color))
        except RuntimeError as exc:
            if "destroyed session" in str(exc).lower():
                return
            raise

    try:
        page.loop.call_soon_threadsafe(_show)
    except Exception:
        _show()


def run_flet_app(
    manager: TwitchClientManager,
    tg_manager: TelegramManager,
    relay: TelegramRelay,
    config_store: AppConfigStore,
) -> None:
    """Start Flet UI. Blocks until window/tab is closed."""

    def app(page: ft.Page) -> None:
        # Neutral gray palette for a strict, calm look.
        gray_bg = "#0f1115"
        gray_panel = "#151922"
        gray_soft = "#1d212c"
        gray_border = "#0FFFFFFF"
        gray_text = "#e5e7eb"
        gray_muted = "#9ca3af"
        accent = "#d1d5db"

        initial = manager.current_settings or Settings(
            nickname="",
            channel="",
            oauth_token="SCHMOOPIIE",
            irc_host="irc.chat.twitch.tv",
            irc_port=6697,
            use_ssl=True,
        )

        # page.title = f"Twitch чат #{initial.channel}"
        page.title = f"Twitch чат парсер"
        page.window.width = 1180
        page.window.height = 920
        page.horizontal_alignment = ft.CrossAxisAlignment.STRETCH
        page.vertical_alignment = ft.MainAxisAlignment.START
        page.padding = 16
        page.theme = ft.Theme(
            color_scheme_seed="#d1d5db",
            visual_density=ft.VisualDensity.COMPACT,
            use_material3=True,
        )
        page.bgcolor = gray_bg
        try:
            _ensure_clipboard_service(page)
        except Exception:
            pass

        chat_list = ft.ListView(expand=1, spacing=8, auto_scroll=False, build_controls_on_demand=False)
        console_list = ft.ListView(expand=1, spacing=6, auto_scroll=True)
        console_texts: list[str] = []
        messages: list[dict] = []
        shown_history: list[bool] = []
        max_messages = 400
        max_console = 500
        msg_queue: queue.Queue | None = None
        pump_task = None
        auto_scroll_switch = ft.Switch(
            value=True,
            label="Автопрокрутка",
            on_change=lambda e: _set_autoscroll(chat_list, e.control.value, page),
        )

        # Settings fields
        nick_field = ft.TextField(label="Ник", value=initial.nickname, autofocus=False, dense=True)
        channel_field = ft.TextField(label="Канал", value=initial.channel, dense=True)
        token_field = ft.TextField(
            label="OAuth токен (опционально)",
            value="" if initial.oauth_token == "SCHMOOPIIE" else initial.oauth_token,
            password=True,
            dense=True,
        )
        host_field = ft.TextField(label="IRC хост", value=initial.irc_host, dense=True)
        port_field = ft.TextField(label="IRC порт", value=str(initial.irc_port), dense=True)
        ssl_switch = ft.Switch(label="SSL", value=initial.use_ssl)

        header_channel_text = ft.Text(f"{initial.channel}", weight=ft.FontWeight.W_700, size=22, color=gray_text)
        header_nick_text = ft.Text(initial.nickname or "?", size=14, weight=ft.FontWeight.W_600, color=gray_text)

        def clear_chat(_=None) -> None:
            messages.clear()
            chat_list.controls.clear()
            _safe_update(page)

        clear_button = ft.IconButton(
            icon=ft.Icons.DELETE_SWEEP,
            tooltip="Очистить чат",
            icon_size=22,
            on_click=clear_chat,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        )

        header = ft.Row(
            controls=[
                ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, color=accent, size=28),
                header_channel_text,
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=4),
                    bgcolor=gray_soft,
                    border_radius=12,
                    content=ft.Row(
                        controls=[
                            ft.Icon(ft.Icons.PERSON, size=18, color=accent),
                            header_nick_text,
                        ],
                        spacing=6,
                    ),
                ),
                # ft.Container(
                #     padding=ft.padding.symmetric(horizontal=10, vertical=4),
                #     bgcolor=gray_soft,
                #     border_radius=12,
                #     content=ft.Row(
                #         [
                #             ft.Icon(ft.Icons.ROCKET_LAUNCH_OUTLINED, size=18, color=accent),
                #             ft.Text("Низкая задержка", size=14, weight=ft.FontWeight.W_500, color=gray_text),
                #         ],
                #         spacing=6,
                #     ),
                # ),
                ft.Container(expand=1),
                ft.Row(
                    controls=[auto_scroll_switch, clear_button],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            alignment=ft.MainAxisAlignment.START,
            spacing=12,
        )

        chat_tab = ft.Container(
                expand=True,
                padding=16,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    controls=[
                        ft.Row(
                            controls=[ft.Text("Поток сообщений", size=18, weight=ft.FontWeight.W_700, color=gray_text)],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                        chat_list,
                    ],
                    spacing=12,
                    expand=True,
                ),
        )

        # Filters tab
        alive = True
        cfg_filters = (config_store.config.get("ui", {}) or {}).get("filters", {})

        nick_list: list[str] = cfg_filters.get("name_list", [])
        nick_list_lower: set[str] = {n.lower() for n in nick_list}
        filters_save_timer = None
        nick_input = ft.TextField(label="Ник для списка", dense=True)
        nick_list_view = ft.ListView(spacing=4, auto_scroll=True, expand=True)

        def passes_filters(msg: dict) -> bool:
            name_query = filter_name.value.strip().lower()
            if name_query:
                display = (msg.get("display") or msg.get("user", "")).lower()
                if name_query not in display:
                    return False

            if nick_list_lower:
                display = (msg.get("display") or msg.get("user", "")).lower()
                if display not in nick_list_lower:
                    return False

            role_flags = []
            if only_owner.value:
                role_flags.append(bool(msg.get("is_owner")))
            if only_mod.value:
                role_flags.append(bool(msg.get("is_mod") or msg.get("is_owner")))
            if only_vip.value:
                role_flags.append(bool(msg.get("is_vip")))
            if only_sub.value:
                role_flags.append(bool(msg.get("is_sub")))

            if role_flags and not any(role_flags):
                return False

            if hide_bots.value:
                uname = (msg.get("user") or "").lower()
                if "bot" in uname or uname.endswith("bot"):
                    return False
            return True

        def refresh_nick_list() -> None:
            rows: list[ft.Control] = []
            for name in nick_list:
                rows.append(
                    ft.Container(
                        bgcolor="#111827",
                        border_radius=8,
                        padding=6,
                        content=ft.Row(
                            controls=[
                                ft.Text(name, color=gray_text),
                                ft.IconButton(
                                    icon=ft.Icons.CLOSE,
                                    icon_size=16,
                                    tooltip="Удалить",
                                    on_click=lambda e, n=name: remove_nick(n),
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                    )
                )
            nick_list_view.controls = rows
            _safe_update(page)

        def add_nick(_=None) -> None:
            name = (nick_input.value or "").strip()
            if not name:
                return
            if name.lower() in nick_list_lower:
                nick_input.value = ""
                _safe_update(page)
                return
            nick_list.append(name)
            nick_list_lower.add(name.lower())
            nick_input.value = ""
            refresh_nick_list()
            push_filters()

        def remove_nick(name: str) -> None:
            try:
                nick_list.remove(name)
            except ValueError:
                return
            nick_list_lower.discard(name.lower())
            refresh_nick_list()
            push_filters()

        def _save_filters(payload: dict) -> None:
            config_store.config.setdefault("ui", {}).setdefault("filters", {}).update(payload)
            config_store.save()

        def _schedule_filters_save(payload: dict) -> None:
            nonlocal filters_save_timer
            if filters_save_timer and filters_save_timer.is_alive():
                filters_save_timer.cancel()
            # Debounce disk writes while user types in filter fields.
            filters_save_timer = threading.Timer(0.35, _save_filters, args=(payload.copy(),))
            filters_save_timer.daemon = True
            filters_save_timer.start()

        def push_filters() -> None:
            filters_payload = {
                "name_query": filter_name.value.strip(),
                "name_list": [n.lower() for n in nick_list],
                "only_owner": only_owner.value,
                "only_mod": only_mod.value,
                "only_vip": only_vip.value,
                "only_sub": only_sub.value,
                "hide_bots": hide_bots.value,
            }
            relay.update_filters(filters_payload)
            _schedule_filters_save(filters_payload)

        filter_name = ft.TextField(
            label="Фильтр по нику (строка)",
            dense=True,
            value=cfg_filters.get("name_query", ""),
            on_change=lambda e: push_filters(),
        )
        only_mod = ft.Checkbox(
            label="Моды", value=cfg_filters.get("only_mod", False), on_change=lambda e: push_filters()
        )
        only_owner = ft.Checkbox(
            label="Владелец", value=cfg_filters.get("only_owner", False), on_change=lambda e: push_filters()
        )
        only_vip = ft.Checkbox(
            label="VIP", value=cfg_filters.get("only_vip", False), on_change=lambda e: push_filters()
        )
        only_sub = ft.Checkbox(
            label="Сабы", value=cfg_filters.get("only_sub", False), on_change=lambda e: push_filters()
        )
        hide_bots = ft.Checkbox(
            label="Скрыть ботов", value=cfg_filters.get("hide_bots", False), on_change=lambda e: push_filters()
        )

        def reset_filters(_=None) -> None:
            filter_name.value = ""
            only_mod.value = False
            only_owner.value = False
            only_vip.value = False
            only_sub.value = False
            hide_bots.value = False
            push_filters()

        refresh_nick_list()
        # Push initial filters to relay
        push_filters()

        filters_tab = ft.Container(
                expand=True,
                padding=16,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    controls=[
                        ft.Text("Фильтрация сообщений", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        filter_name,
                        ft.Row(
                            controls=[
                                nick_input,
                                ft.ElevatedButton(
                                    content="Добавить ник",
                                    icon=ft.Icons.ADD,
                                    on_click=add_nick,
                                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
                                ),
                            ],
                            spacing=10,
                        ),
                        ft.Container(
                            height=160,
                            bgcolor="#0f131b",
                            border_radius=12,
                            border=ft.border.all(1, gray_border),
                            padding=8,
                            content=nick_list_view,
                        ),
                        ft.Row(controls=[only_mod, only_owner, only_vip, only_sub, hide_bots], spacing=12),
                        ft.Row(
                            controls=[
                                ft.ElevatedButton(
                                    content="Сбросить фильтры",
                                    icon=ft.Icons.RESTART_ALT,
                                    on_click=reset_filters,
                                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
                                ),
                                ft.Text("Фильтры применяются мгновенно.", color=gray_muted),
                            ],
                            spacing=12,
                        ),
                    ],
                    spacing=12,
                ),
        )

        settings_tab = ft.Container(
                expand=True,
                padding=18,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    controls=[
                        ft.Text("Подключение", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        ft.Row(controls=[nick_field, channel_field], spacing=12),
                        ft.Row(controls=[token_field], spacing=12),
                        ft.Row(
                            controls=[host_field, port_field, ssl_switch],
                            spacing=12,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            controls=[
                                ft.ElevatedButton(
                                    content="Подключить / Переподключить",
                                    icon=ft.Icons.SYNC,
                                    on_click=lambda _: _apply_settings(
                                        manager,
                                        config_store,
                                        nick_field,
                                        channel_field,
                                        token_field,
                                        host_field,
                                        port_field,
                                        ssl_switch,
                                        console_list,
                                        header_nick_text,
                                        header_channel_text,
                                        page,
                                    ),
                                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
                                ),
                                ft.ElevatedButton(
                                    content="Отключиться",
                                    icon=ft.Icons.POWER_SETTINGS_NEW,
                                    on_click=lambda _: _disconnect(manager, console_list, page),
                                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
                                ),
                                ft.Text("Задайте параметры и нажмите «Подключить».", color=gray_muted),
                            ],
                            spacing=12,
                        ),
                    ],
                    spacing=14,
                ),
        )

        console_tab = ft.Container(
                expand=True,
                padding=16,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    controls=[
                        ft.Row(
                            controls=[
                                ft.Text("Логи / статус", size=18, weight=ft.FontWeight.W_700, color=gray_text, expand=1),
                                ft.TextButton(
                                    content="Копировать все",
                                    on_click=lambda _: _copy_console(console_texts, page),
                                    icon=ft.Icons.CONTENT_COPY,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                        console_list,
                    ],
                    spacing=12,
                    expand=True,
                ),
        )

        telegram_tab = _telegram_tab(
            page,
            tg_manager,
            gray_panel,
            gray_border,
            gray_text,
            gray_muted,
            show_auth=True,
            show_accounts=False,
        )
        accounts_tab = _telegram_tab(
            page,
            tg_manager,
            gray_panel,
            gray_border,
            gray_text,
            gray_muted,
            show_auth=False,
            show_accounts=True,
        )

        tabs = ft.Tabs(
            selected_index=0,
            length=6,
            expand=1,
            content=ft.Column(
                controls=[
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label="Чат", icon=ft.Icons.FORUM),
                            ft.Tab(label="Фильтры", icon=ft.Icons.TUNE),
                            ft.Tab(label="Телеграм", icon=ft.Icons.SEND),
                            ft.Tab(label="Аккаунты", icon=ft.Icons.MANAGE_ACCOUNTS),
                            ft.Tab(label="Настройки", icon=ft.Icons.SETTINGS),
                            ft.Tab(label="Консоль", icon=ft.Icons.TERMINAL),
                        ],
                        indicator_color=accent,
                    ),
                    ft.TabBarView(
                        controls=[chat_tab, filters_tab, telegram_tab, accounts_tab, settings_tab, console_tab],
                        expand=True,
                    ),
                ],
                spacing=0,
                expand=True,
            ),
        )

        layout = ft.Column(controls=[header, tabs], spacing=14, expand=True)

        page.add(layout)
        _safe_update(page)

        msg_queue = manager.bus.subscribe()
        max_batch_size = 250
        queue_wait_timeout = 0.1
        needs_chat_jump = False

        def handle_message(msg: dict) -> bool:
            nonlocal needs_chat_jump
            ui_changed = False
            if msg.get("type") == "chat":
                show_in_chat = passes_filters(msg)
                messages.append(msg)
                shown_history.append(show_in_chat)
                dropped_was_shown = None
                if len(messages) > max_messages:
                    messages.pop(0)
                    dropped_was_shown = shown_history.pop(0)
                if dropped_was_shown and chat_list.controls:
                    del chat_list.controls[0]
                    ui_changed = True
                if show_in_chat:
                    chat_list.controls.append(_chat_row(msg, page))
                    if auto_scroll_switch.value:
                        needs_chat_jump = True
                    ui_changed = True
            else:
                text = msg.get("message", "Событие")
                console_texts.append(text)
                console_list.controls.append(_status_row(text, msg.get("timestamp")))
                if len(console_list.controls) > max_console:
                    del console_list.controls[0]
                if len(console_texts) > max_console:
                    del console_texts[0]
                console_list.auto_scroll = True
                ui_changed = True
            return ui_changed

        async def pump_queue_async() -> None:
            nonlocal needs_chat_jump
            while alive:
                try:
                    first_msg = await asyncio.to_thread(msg_queue.get, True, queue_wait_timeout)
                except queue.Empty:
                    continue

                batch: list[dict] = [first_msg]
                for _ in range(max_batch_size - 1):
                    try:
                        batch.append(msg_queue.get_nowait())
                    except queue.Empty:
                        break

                needs_update = False
                for msg in batch:
                    if handle_message(msg):
                        needs_update = True
                if needs_update:
                    _safe_update(page)
                    if needs_chat_jump:
                        needs_chat_jump = False
                        await _scroll_list_to_end(chat_list)
                await asyncio.sleep(0)

        pump_task = page.run_task(pump_queue_async)

        def cleanup(_=None) -> None:
            nonlocal alive
            alive = False
            if filters_save_timer and filters_save_timer.is_alive():
                filters_save_timer.cancel()
            if pump_task:
                pump_task.cancel()
            manager.bus.unsubscribe(msg_queue)
            manager.shutdown()
            tg_manager.stop()

        page.on_disconnect = cleanup

    ft.app(target=app, view=ft.AppView.FLET_APP)


async def _scroll_list_to_end(list_view: ft.ListView) -> None:
    try:
        await asyncio.sleep(0)
        await list_view.scroll_to(offset=-1, duration=0)
    except RuntimeError as exc:
        if "destroyed session" in str(exc).lower():
            return
        raise
    except Exception:
        return


def _set_autoscroll(list_view: ft.ListView, value: bool, page: ft.Page) -> None:
    _safe_update(page)
    if value:
        page.run_task(_scroll_list_to_end, list_view)


def _telegram_tab(
    page: ft.Page,
    tg_manager: TelegramManager,
    panel_color: str,
    border_color: str,
    text_color: str,
    muted_color: str,
    show_auth: bool = True,
    show_accounts: bool = True,
) -> ft.Control:
    def post_ui(fn: Callable[[], None]) -> None:
        try:
            page.loop.call_soon_threadsafe(fn)
        except Exception:
            fn()

    api_id_field = ft.TextField(label="API ID", dense=True)
    api_hash_field = ft.TextField(label="API Hash", dense=True, password=True)
    phone_field = ft.TextField(label="Телефон (+7999...)", dense=True)
    chat_id_field = ft.TextField(label="ID чата/канала/пользователя", dense=True)
    code_field = ft.TextField(label="Код из Телеграм", dense=True)
    password_field = ft.TextField(label="Пароль 2FA (если есть)", dense=True, password=True)
    session_field = ft.TextField(
        label="Строка сессии (вставьте вручную)",
        dense=True,
        multiline=True,
        min_lines=2,
        max_lines=3,
    )

    info_text = ft.Text(
        "Нажмите 'Отправить код', дождитесь SMS/Телеграм, затем 'Подтвердить код'.",
        color=muted_color,
        size=12,
    )
    status_text = ft.Text("", color=muted_color, size=12)
    state_label = ft.Text("Статус: готово", color=text_color, size=13, weight=ft.FontWeight.W_600)

    accounts_column = ft.Column(spacing=12, expand=True)
    bulk_send_guard = {"syncing": False}
    bulk_send_switch = ft.Switch(
        label="Отправлять для всех аккаунтов",
        value=True,
        tooltip="Включает или отключает отправку сразу у всех аккаунтов",
    )
    title_sync_state = {"running": False}

    def set_state(text: str, color: str | None = None) -> None:
        """Update status label in Telegram tab."""
        def _do() -> None:
            state_label.value = f"Статус: {text}"
            if color:
                state_label.color = color
            _safe_update(page)

        post_ui(_do)

    def normalize_phone_ui(raw: str) -> str:
        """Best-effort phone normalization for UI inputs."""
        val = (raw or "").strip().replace(" ", "")
        if not val:
            return ""
        if val.startswith("+"):
            return val
        if val.isdigit():
            if len(val) == 11 and val.startswith("8"):
                return "+7" + val[1:]
            return "+" + val
        return val

    def show_snack(text: str, color: str | None = None) -> None:
        def _do() -> None:
            status_text.value = text
            _show_snackbar(page, text, color=color)
            _safe_update(page)

        post_ui(_do)

    def _sync_missing_titles_async() -> None:
        if title_sync_state["running"]:
            return
        title_sync_state["running"] = True

        def task() -> None:
            changed = False
            try:
                changed = tg_manager.refresh_missing_titles()
            except Exception:
                changed = False
            finally:
                title_sync_state["running"] = False
            if changed:
                refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def _account_card(acc) -> ft.Container:
        status = "Авторизован" if acc.is_authorized else "Нужен вход"
        account_title = (acc.title or "").strip() or (acc.phone or "Аккаунт")
        chat_field_local = ft.TextField(
            label="ID чата/канала/пользователя", value=acc.chat_id or "", dense=True
        )
        chat_type_local = ft.Dropdown(
            label="Тип",
            options=[
                ft.dropdown.Option("auto", "Авто"),
                ft.dropdown.Option("channel", "Канал / группа (-100...)"),
                ft.dropdown.Option("user", "Пользователь / бот (@username)"),
            ],
            value=acc.chat_type or "auto",
            dense=True,
        )
        send_plain_switch = ft.Switch(label="Отправлять чистый текст", value=acc.send_plain)
        send_switch_local = ft.Switch(label="Отправлять", value=acc.send_enabled)

        for ctrl in [
            chat_field_local,
            chat_type_local,
            send_plain_switch,
            send_switch_local,
        ]:
            ctrl.on_change = lambda e, a=acc: _auto_save_account(
                a,
                chat_field_local,
                chat_type_local,
                send_plain_switch,
                send_switch_local,
            )

        delete_btn = ft.TextButton(
            content="Удалить",
            icon=ft.Icons.DELETE,
            on_click=lambda _=None, a=acc: _delete_account(a),
        )

        return ft.Container(
            padding=12,
            bgcolor="#181c27",
            border_radius=12,
            border=ft.border.all(1, border_color),
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Text(account_title, weight=ft.FontWeight.W_600, color=text_color),
                            ft.Text(status, color=muted_color, size=12),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        controls=[chat_field_local, chat_type_local],
                        spacing=10,
                    ),
                    ft.Row(
                        controls=[send_switch_local, send_plain_switch],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(controls=[delete_btn], spacing=8, alignment=ft.MainAxisAlignment.END),
                ],
                spacing=8,
            ),
        )

    def _sync_bulk_send_switch(accounts: list) -> None:
        bulk_send_guard["syncing"] = True
        try:
            has_accounts = bool(accounts)
            bulk_send_switch.disabled = not has_accounts
            bulk_send_switch.value = all(acc.send_enabled for acc in accounts) if has_accounts else False
        finally:
            bulk_send_guard["syncing"] = False

    def _toggle_bulk_send(value: bool) -> None:
        def task() -> None:
            try:
                for acc in tg_manager.list_accounts():
                    tg_manager.update_account(acc.phone, send_enabled=value)
                show_snack(f"Отправка {'вкл' if value else 'выкл'} для всех аккаунтов")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def _on_bulk_send_change(e: ft.Event[ft.Switch]) -> None:
        if bulk_send_guard["syncing"]:
            return
        _toggle_bulk_send(bool(e.control.value))

    bulk_send_switch.on_change = _on_bulk_send_change

    def refresh_accounts() -> None:
        def _render() -> None:
            accounts_column.controls.clear()
            try:
                accounts = tg_manager.list_accounts()
            except Exception as exc:  # pragma: no cover
                _sync_bulk_send_switch([])
                accounts_column.controls.append(ft.Text(f"Ошибка: {exc}", color="red"))
                _safe_update(page)
                return
            _sync_bulk_send_switch(accounts)
            if not accounts:
                accounts_column.controls.append(ft.Text("Нет аккаунтов", color=muted_color))
            needs_title_sync = False
            for acc in accounts:
                accounts_column.controls.append(_account_card(acc))
                if acc.is_authorized and not (acc.title or "").strip():
                    needs_title_sync = True
            _safe_update(page)
            if needs_title_sync:
                _sync_missing_titles_async()

        post_ui(_render)

    def _reset_status(text: str = "") -> None:
        status_text.value = text
        post_ui(page.update)

    def _auto_save_account(
        acc,
        chat_field_local,
        chat_type_local,
        send_plain_switch,
        send_switch_local,
    ) -> None:
        new_chat = chat_field_local.value.strip()
        new_chat_type = chat_type_local.value or "auto"
        new_send_plain = send_plain_switch.value
        new_send = send_switch_local.value

        def task() -> None:
            try:
                tg_manager.update_account(
                    phone=acc.phone,
                    chat_id=new_chat,
                    chat_type=new_chat_type,
                    send_plain=new_send_plain,
                    send_enabled=new_send,
                )
            except Exception:
                pass

        threading.Thread(target=task, daemon=True).start()

    def _delete_account(acc) -> None:
        def task() -> None:
            try:
                tg_manager.delete_account(acc.phone, remove_session_file=True)
                show_snack("Аккаунт удален")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def request_code(_=None) -> None:
        _reset_status()
        try:
            api_id = int(api_id_field.value.strip())
            api_hash = api_hash_field.value.strip()
            phone = normalize_phone_ui(phone_field.value)
        except Exception:
            show_snack("Введите API ID, API Hash и телефон", color="#ef4444")
            return
        phone_field.value = phone
        set_state("отправка кода...", "#f59e0b")

        def task() -> None:
            try:
                tg_manager.request_code(api_id, api_hash, phone)
                show_snack("Код отправлен")
                set_state("код отправлен, введите его", "#22c55e")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
                set_state(f"ошибка: {exc}", "#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def confirm_code(_=None) -> None:
        _reset_status()
        phone = normalize_phone_ui(phone_field.value)
        code = code_field.value.strip()
        pwd = password_field.value.strip() or None
        if not phone or not code:
            show_snack("Введите телефон и код", color="#ef4444")
            return
        phone_field.value = phone
        set_state("подтверждение кода...", "#f59e0b")

        def task() -> None:
            try:
                tg_manager.confirm_code(phone, code, pwd)
                show_snack("Успешно")
                set_state("авторизовано", "#22c55e")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
                if "2fa" in str(exc).lower() or "password" in str(exc).lower():
                    set_state("нужен 2FA пароль", "#f59e0b")
                else:
                    set_state(f"ошибка: {exc}", "#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def import_session(_=None) -> None:
        _reset_status()
        try:
            api_id = int(api_id_field.value.strip())
            api_hash = api_hash_field.value.strip()
            phone = normalize_phone_ui(phone_field.value)
            session_str = (session_field.value or "").strip()
        except Exception:
            show_snack("Введите API ID, API Hash и телефон", color="#ef4444")
            return
        if not session_str:
            show_snack("Вставьте строку сессии", color="#ef4444")
            return
        phone_field.value = phone
        set_state("проверка сессии...", "#f59e0b")

        def task() -> None:
            try:
                tg_manager.import_session_string(api_id, api_hash, phone, session_str)
                show_snack("Сессия импортирована")
                set_state("авторизовано", "#22c55e")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
                set_state(f"ошибка: {exc}", "#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    def save_chat(_=None) -> None:
        phone = normalize_phone_ui(phone_field.value)
        chat_id = chat_id_field.value.strip()
        if not phone:
            show_snack("Телефон обязателен", color="#ef4444")
            return
        phone_field.value = phone

        def task() -> None:
            try:
                tg_manager.update_chat(phone, chat_id)
                show_snack("Чат сохранен")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
                set_state(f"ошибка: {exc}", "#ef4444")
            refresh_accounts()

        threading.Thread(target=task, daemon=True).start()

    if show_accounts:
        refresh_accounts()

    content_controls: list[ft.Control] = []
    if show_auth:
        content_controls.extend(
            [
                ft.Text("Вход в аккаунты Телеграм", size=18, weight=ft.FontWeight.W_700, color=text_color),
                ft.Text(
                    "Вводите телефон, API ID/Hash и ID чата. Можно запросить код или импортировать готовую строку сессии.",
                    color=muted_color,
                ),
                info_text,
                ft.Row(controls=[api_id_field, api_hash_field], spacing=12),
                ft.Row(controls=[phone_field, chat_id_field], spacing=12),
                ft.Row(controls=[code_field, password_field], spacing=12),
                session_field,
                ft.Row(
                    controls=[
                        ft.ElevatedButton(content="Отправить код", icon=ft.Icons.SMS, on_click=request_code),
                        ft.ElevatedButton(content="Подтвердить код", icon=ft.Icons.CHECK, on_click=confirm_code),
                        ft.ElevatedButton(
                            content="Импорт сессии",
                            icon=ft.Icons.DOWNLOAD,
                            on_click=import_session,
                        ),
                        ft.TextButton(content="Сохранить чат", on_click=save_chat),
                    ],
                    spacing=10,
                ),
                status_text,
                state_label,
            ]
        )

    if show_accounts:
        content_controls.extend(
            [
                ft.Row(
                    controls=[
                        ft.Text("Аккаунты", size=16, weight=ft.FontWeight.W_600, color=text_color, expand=1),
                        bulk_send_switch,
                        ft.TextButton(
                            content="Обновить",
                            icon=ft.Icons.REFRESH,
                            on_click=lambda _=None: refresh_accounts(),
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Container(
                    expand=True,
                    bgcolor="#0f131b",
                    border_radius=12,
                    border=ft.border.all(1, border_color),
                    padding=10,
                    content=ft.Column(
                        controls=[ft.Container(content=accounts_column, expand=True)],
                        expand=True,
                        spacing=0,
                        scroll=ft.ScrollMode.ALWAYS,
                    ),
                ),
            ]
        )

    return ft.Container(
        expand=True,
        padding=16,
        border_radius=16,
        bgcolor=panel_color,
        border=ft.border.all(1, border_color),
        content=ft.Column(controls=content_controls, spacing=12, expand=True),
    )


def _chat_row(msg: dict, page: ft.Page) -> ft.Container:
    user = msg.get("display") or msg.get("user", "анон")
    text = msg.get("message", "")
    ts = msg.get("timestamp", "")
    channel = msg.get("channel", "")
    color = msg.get("color") or "#e5e7eb"
    is_owner = msg.get("is_owner")
    is_mod = msg.get("is_mod")
    is_vip = msg.get("is_vip")
    is_sub = msg.get("is_sub")

    badge_row: list[ft.Control] = []
    if is_owner:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Владелец", size=10)))
    if is_mod and not is_owner:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Мод", size=10)))
    if is_vip:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("VIP", size=10)))
    if is_sub:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Саб", size=10)))

    async def _flash_word(chip: ft.Container) -> None:
        chip.bgcolor = "#1f2b3f"
        chip.scale = 1.05
        _safe_update(page)
        await asyncio.sleep(0.18)
        chip.bgcolor = "#00000000"
        chip.scale = 1.0
        _safe_update(page)

    def copy_word(word: str, chip: ft.Container) -> None:
        page.run_task(_flash_word, chip)
        if not _copy_to_clipboard(page, word, word):
            _show_snackbar(page, "Не удалось скопировать", color="#ef4444")

    words = [w for w in text.split() if w]
    word_controls: list[ft.Control] = []
    for w in words:
        if not w:
            continue
        chip = ft.Container(
            content=ft.Text(
                w,
                size=13,
                color="#f1f5f9",
                weight=ft.FontWeight.W_400,
            ),
            padding=ft.padding.symmetric(horizontal=2, vertical=1),
            border_radius=6,
            bgcolor="#00000000",
            ink=True,
            ink_color="#1FFFFFFF",
            animate=140,
            animate_scale=140,
            scale=1.0,
            tooltip="Копировать слово",
        )
        chip.on_click = lambda e, ww=w, cc=chip: copy_word(ww, cc)
        word_controls.append(chip)

    return ft.Container(
        bgcolor="#171a21",
        border_radius=10,
        padding=8,
        border=ft.border.all(1, "#12FFFFFF"),
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        ft.Text(user, weight=ft.FontWeight.W_700, color=color, size=13),
                        ft.Row(controls=badge_row, spacing=4),
                        ft.Text(f"#{channel}", color="#9ca3af", size=11),
                        ft.Container(expand=1),
                        ft.Text(_fmt_time(ts), size=11, color="#9ca3af"),
                    ],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    controls=word_controls,
                    spacing=4,
                    run_spacing=4,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=4,
        ),
    )


def _status_row(message: str, ts: str | None = None) -> ft.Container:
    return ft.Container(
        bgcolor="#171a21",
        border_radius=10,
        padding=10,
        content=ft.Row(
            controls=[
                ft.Icon(ft.Icons.BOLT, color="#d1d5db", size=18),
                ft.Text(message, color="#f1f5f9", size=13, expand=True),
                ft.Text(_fmt_time(ts), size=11, color="#9ca3af"),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def _fmt_time(ts: str | None) -> str:
    try:
        if not ts:
            raise ValueError("empty timestamp")
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            # Existing events may come without timezone, treat them as UTC.
            dt = dt.replace(tzinfo=timezone.utc)
        dt = dt.astimezone()
    except Exception:
        dt = datetime.now().astimezone()
    return dt.strftime("%H:%M:%S")


def _copy_console(console_texts: list[str], page: ft.Page) -> None:
    text = "\n".join(console_texts).strip()
    if not text:
        _show_snackbar(page, "Нет логов для копирования")
        return
    if not _copy_to_clipboard(page, text, "Логи скопированы"):
        _show_snackbar(page, "Не удалось скопировать", color="#ef4444")


def _show_copy_animation(page: ft.Page, text: str) -> None:
    """Small floating toast with fade in/out animation showing copied text."""
    preview = text if len(text) <= 60 else text[:57] + "..."
    toast = ft.Container(
        content=ft.Row(
            controls=[
                ft.Icon(ft.Icons.CONTENT_COPY, color="#e5e7eb", size=18),
                ft.Text(f"Скопировано: {preview}", color="#e5e7eb", size=13, weight=ft.FontWeight.W_600),
            ],
            spacing=8,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
        padding=12,
        bgcolor="#EA111827",
        border_radius=16,
        shadow=ft.BoxShadow(blur_radius=10, color="#59000000", offset=ft.Offset(0, 4)),
        animate_opacity=300,
        opacity=0,
        margin=ft.margin.symmetric(horizontal=16, vertical=8),
    )
    page.overlay.append(toast)
    _safe_update(page)
    toast.opacity = 1
    _safe_update(page)

    async def fade_out() -> None:
        await asyncio.sleep(1.4)
        toast.opacity = 0
        _safe_update(page)
        await asyncio.sleep(0.35)
        try:
            page.overlay.remove(toast)
        except ValueError:
            pass
        _safe_update(page)

    page.run_task(fade_out)


def _apply_settings(
    manager: TwitchClientManager,
    config_store: AppConfigStore,
    nick_field: ft.TextField,
    channel_field: ft.TextField,
    token_field: ft.TextField,
    host_field: ft.TextField,
    port_field: ft.TextField,
    ssl_switch: ft.Switch,
    console_list: ft.ListView,
    header_nick_text: ft.Text,
    header_channel_text: ft.Text,
    page: ft.Page,
) -> None:
    """Read form, restart client in background, and log result."""
    try:
        irc_port = int(port_field.value.strip()) if port_field.value.strip() else 6697
    except ValueError:
        _show_snackbar(page, "Порт должен быть числом", color="#ef4444")
        return

    new_settings = build_settings(
        nickname=nick_field.value.strip() or None,
        oauth_token=token_field.value.strip() or None,
        channel=channel_field.value.strip().lstrip("#") or None,
        irc_host=host_field.value.strip() or None,
        irc_port=irc_port,
        use_ssl=ssl_switch.value,
    )

    # Reflect normalized values (e.g., generated justinfan nick for anonymous mode).
    nick_field.value = new_settings.nickname
    channel_field.value = new_settings.channel
    token_field.value = "" if new_settings.oauth_token == "SCHMOOPIIE" else new_settings.oauth_token
    host_field.value = new_settings.irc_host
    port_field.value = str(new_settings.irc_port)
    ssl_switch.value = new_settings.use_ssl
    header_nick_text.value = new_settings.nickname
    header_channel_text.value = f"{new_settings.channel}"

    def do_restart() -> None:
        manager.restart(new_settings)

    threading.Thread(target=do_restart, daemon=True).start()
    console_list.controls.append(_status_row(f"Переподключение к #{new_settings.channel}..."))
    console_list.auto_scroll = True
    _show_snackbar(page, "Параметры применены, идёт подключение")
    _safe_update(page)
    # Persist Twitch settings to config
    config_store.config.setdefault("twitch", {}).update(
        {
            "nickname": new_settings.nickname,
            "channel": new_settings.channel,
            "token": new_settings.oauth_token if new_settings.oauth_token != "SCHMOOPIIE" else "",
            "irc_host": new_settings.irc_host,
            "irc_port": new_settings.irc_port,
            "use_ssl": new_settings.use_ssl,
        }
    )
    config_store.save()


def _disconnect(manager: TwitchClientManager, console_list: ft.ListView, page: ft.Page) -> None:
    def task() -> None:
        manager.shutdown()
        console_list.controls.append(_status_row("Отключено от Twitch"))
        console_list.auto_scroll = True
        _show_snackbar(page, "Отключено")
        _safe_update(page)

    threading.Thread(target=task, daemon=True).start()
