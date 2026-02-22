import asyncio
import queue
import threading
from datetime import datetime

import flet as ft

from config import Settings, AppConfigStore, build_settings
from twitch_manager import TwitchClientManager
from telegram_manager import TelegramManager
from telegram_relay import TelegramRelay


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

        page.title = f"Twitch чат #{initial.channel}"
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

        chat_list = ft.ListView(expand=1, spacing=8, auto_scroll=True)
        console_list = ft.ListView(expand=1, spacing=6, auto_scroll=True)
        console_texts: list[str] = []
        messages: list[dict] = []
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

        header_channel_text = ft.Text(f"# {initial.channel}", weight=ft.FontWeight.W_700, size=22, color=gray_text)
        header_nick_text = ft.Text(initial.nickname or "?", size=14, weight=ft.FontWeight.W_600, color=gray_text)

        def clear_chat(_=None) -> None:
            messages.clear()
            chat_list.controls.clear()
            page.update()

        clear_button = ft.IconButton(
            icon=ft.Icons.DELETE_SWEEP,
            tooltip="Очистить чат",
            icon_size=22,
            on_click=clear_chat,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        )

        header = ft.Row(
            [
                ft.Icon(ft.Icons.CHAT_BUBBLE_OUTLINE, color=accent, size=28),
                header_channel_text,
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=4),
                    bgcolor=gray_soft,
                    border_radius=12,
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.PERSON, size=18, color=accent),
                            header_nick_text,
                        ],
                        spacing=6,
                    ),
                ),
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=4),
                    bgcolor=gray_soft,
                    border_radius=12,
                    content=ft.Row(
                        [
                            ft.Icon(ft.Icons.ROCKET_LAUNCH_OUTLINED, size=18, color=accent),
                            ft.Text("Низкая задержка", size=14, weight=ft.FontWeight.W_500, color=gray_text),
                        ],
                        spacing=6,
                    ),
                ),
                ft.Container(expand=1),
                ft.Row([auto_scroll_switch, clear_button], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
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
                    [
                        ft.Row(
                            [ft.Text("Поток сообщений", size=18, weight=ft.FontWeight.W_700, color=gray_text)],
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
        nick_input = ft.TextField(label="Ник для списка", dense=True)
        nick_list_view = ft.ListView(spacing=4, auto_scroll=True, expand=True)

        def passes_filters(msg: dict) -> bool:
            name_query = filter_name.value.strip().lower()
            if name_query:
                display = (msg.get("display") or msg.get("user", "")).lower()
                if name_query not in display:
                    return False

            names_lower = [n.lower() for n in nick_list]
            if names_lower:
                display = (msg.get("display") or msg.get("user", "")).lower()
                if display not in names_lower:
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

        def render_messages() -> None:
            if not alive:
                return
            filtered = [_chat_row(m, page) for m in messages if passes_filters(m)]
            chat_list.controls = filtered
            page.update()

        def refresh_nick_list() -> None:
            rows: list[ft.Control] = []
            for name in nick_list:
                rows.append(
                    ft.Container(
                        bgcolor="#111827",
                        border_radius=8,
                        padding=6,
                        content=ft.Row(
                            [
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
            page.update()

        def add_nick(_=None) -> None:
            name = (nick_input.value or "").strip()
            if not name:
                return
            lower = [n.lower() for n in nick_list]
            if name.lower() in lower:
                nick_input.value = ""
                page.update()
                return
            nick_list.append(name)
            nick_input.value = ""
            refresh_nick_list()
            push_filters()

        def remove_nick(name: str) -> None:
            try:
                nick_list.remove(name)
            except ValueError:
                return
            refresh_nick_list()
            push_filters()

        def _toggle_all_send(value: bool) -> None:
            try:
                for acc in tg_manager.list_accounts():
                    tg_manager.update_account(acc.phone, send_enabled=value)
                show_snack(f"Отправка {'вкл' if value else 'выкл'} для всех")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
            refresh_accounts()

        def _toggle_all_plain(value: bool) -> None:
            try:
                for acc in tg_manager.list_accounts():
                    tg_manager.update_account(acc.phone, send_plain=value)
                show_snack(f"Чистый текст {'вкл' if value else 'выкл'} для всех")
            except Exception as exc:  # pragma: no cover
                show_snack(str(exc), color="#ef4444")
            refresh_accounts()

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
            config_store.config.setdefault("ui", {}).setdefault("filters", {}).update(filters_payload)
            config_store.save()
            render_messages()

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
                    [
                        ft.Text("Фильтрация сообщений", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        filter_name,
                        ft.Row(
                            [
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
                        ft.Row([only_mod, only_owner, only_vip, only_sub, hide_bots], spacing=12),
                        ft.Row(
                            [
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
                    [
                        ft.Text("Подключение", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        ft.Row([nick_field, channel_field], spacing=12),
                        ft.Row([token_field], spacing=12),
                        ft.Row(
                            [host_field, port_field, ssl_switch],
                            spacing=12,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        ft.Row(
                            [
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
                    [
                        ft.Row(
                            [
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

        telegram_tab = _telegram_tab(page, tg_manager, gray_panel, gray_border, gray_text, gray_muted)

        tabs = ft.Tabs(
            selected_index=0,
            length=5,
            expand=1,
            content=ft.Column(
                controls=[
                    ft.TabBar(
                        tabs=[
                            ft.Tab(label="Чат", icon=ft.Icons.FORUM),
                            ft.Tab(label="Фильтры", icon=ft.Icons.TUNE),
                            ft.Tab(label="Telegram", icon=ft.Icons.SEND),
                            ft.Tab(label="Настройки", icon=ft.Icons.SETTINGS),
                            ft.Tab(label="Консоль", icon=ft.Icons.TERMINAL),
                        ],
                        indicator_color=accent,
                    ),
                    ft.TabBarView(
                        controls=[chat_tab, filters_tab, telegram_tab, settings_tab, console_tab],
                        expand=True,
                    ),
                ],
                spacing=0,
                expand=True,
            ),
        )

        layout = ft.Column(controls=[header, tabs], spacing=14, expand=True)

        page.add(layout)
        page.update()

        msg_queue = manager.bus.subscribe()
        pump_task = None
        max_messages = 400
        max_console = 500

        def handle_message(msg: dict) -> None:
            if msg.get("type") == "chat":
                messages.append(msg)
                if len(messages) > max_messages:
                    del messages[0]
                render_messages()
            else:
                text = msg.get("message", "Событие")
                console_texts.append(text)
                console_list.controls.append(_status_row(text))
                if len(console_list.controls) > max_console:
                    del console_list.controls[0]
                if len(console_texts) > max_console:
                    del console_texts[0]
            console_list.auto_scroll = True
            # Update UI once after modifications.
            page.update()

        async def pump_queue_async() -> None:
            while alive:
                try:
                    msg = msg_queue.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(0.05)
                    continue
                handle_message(msg)
                await asyncio.sleep(0)

        pump_task = page.run_task(pump_queue_async)

        def cleanup(_=None) -> None:
            nonlocal alive
            alive = False
            if pump_task:
                pump_task.cancel()
            manager.bus.unsubscribe(msg_queue)
            manager.shutdown()
            tg_manager.stop()

        page.on_disconnect = cleanup

    ft.app(target=app, view=ft.AppView.FLET_APP)


def _set_autoscroll(list_view: ft.ListView, value: bool, page: ft.Page) -> None:
    list_view.auto_scroll = value
    page.update()


def _telegram_tab(
    page: ft.Page,
    tg_manager: TelegramManager,
    panel_color: str,
    border_color: str,
    text_color: str,
    muted_color: str,
) -> ft.Control:
    def post_ui(fn) -> None:
        try:
            page.invoke_later(fn)
        except Exception:
            # Fallback if invoke_later is unavailable.
            fn()

    api_id_field = ft.TextField(label="API ID", dense=True)
    api_hash_field = ft.TextField(label="API Hash", dense=True, password=True)
    phone_field = ft.TextField(label="Телефон (+7999...)", dense=True)
    chat_id_field = ft.TextField(label="ID чата/канала/пользователя", dense=True)
    code_field = ft.TextField(label="Код из Telegram", dense=True)
    password_field = ft.TextField(label="Пароль 2FA (если есть)", dense=True, password=True)
    session_field = ft.TextField(
        label="StringSession (вставьте вручную)",
        dense=True,
        multiline=True,
        min_lines=2,
        max_lines=3,
    )

    info_text = ft.Text(
        "Нажмите 'Отправить код', дождитесь SMS/Telegram, затем 'Подтвердить код'.",
        color=muted_color,
        size=12,
    )
    status_text = ft.Text("", color=muted_color, size=12)
    state_label = ft.Text("Статус: готово", color=text_color, size=13, weight=ft.FontWeight.W_600)

    accounts_column = ft.Column(spacing=12, expand=True)

    def set_state(text: str, color: str | None = None) -> None:
        """Update status label in Telegram tab."""
        def _do() -> None:
            state_label.value = f"Статус: {text}"
            if color:
                state_label.color = color
            page.update()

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
            page.snack_bar = ft.SnackBar(ft.Text(text), open=True, bgcolor=color)
            page.update()

        post_ui(_do)

    def _account_card(acc) -> ft.Container:
        status = "Авторизован" if acc.is_authorized else "Нужен вход"
        api_id_field_local = ft.TextField(label="API ID", value=str(acc.api_id or ""), dense=True)
        api_hash_field_local = ft.TextField(
            label="API Hash", value=str(acc.api_hash or ""), dense=True, password=True
        )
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
            api_id_field_local,
            api_hash_field_local,
            chat_field_local,
            chat_type_local,
            send_plain_switch,
            send_switch_local,
        ]:
            ctrl.on_change = lambda e, a=acc: _auto_save_account(
                a,
                api_id_field_local,
                api_hash_field_local,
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
                [
                    ft.Row(
                        [
                            ft.Text(acc.phone, weight=ft.FontWeight.W_600, color=text_color),
                            ft.Text(status, color=muted_color, size=12),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    ft.Row([api_id_field_local, api_hash_field_local], spacing=10),
                    ft.Row(
                        [chat_field_local, chat_type_local, send_switch_local, send_plain_switch],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row([delete_btn], spacing=8, alignment=ft.MainAxisAlignment.END),
                ],
                spacing=8,
            ),
        )

    def refresh_accounts() -> None:
        def _render() -> None:
            accounts_column.controls.clear()
            try:
                accounts = tg_manager.list_accounts()
            except Exception as exc:  # pragma: no cover
                accounts_column.controls.append(ft.Text(f"Ошибка: {exc}", color="red"))
                page.update()
                return
            if not accounts:
                accounts_column.controls.append(ft.Text("Нет аккаунтов", color=muted_color))
            for acc in accounts:
                accounts_column.controls.append(_account_card(acc))
            set_state("готово" if accounts else "нет аккаунтов")
            page.update()

        post_ui(_render)

    def _reset_status(text: str = "") -> None:
        status_text.value = text
        post_ui(page.update)

    def _auto_save_account(
        acc,
        api_id_field_local,
        api_hash_field_local,
        chat_field_local,
        chat_type_local,
        send_plain_switch,
        send_switch_local,
    ) -> None:
        try:
            new_api_id = int(api_id_field_local.value.strip())
        except Exception:
            return
        new_hash = api_hash_field_local.value.strip()
        new_chat = chat_field_local.value.strip()
        new_chat_type = chat_type_local.value or "auto"
        new_send_plain = send_plain_switch.value
        new_send = send_switch_local.value

        def task() -> None:
            try:
                tg_manager.update_account(
                    phone=acc.phone,
                    api_id=new_api_id,
                    api_hash=new_hash,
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

    refresh_accounts()

    return ft.Container(
            expand=True,
            padding=16,
            border_radius=16,
            bgcolor=panel_color,
            border=ft.border.all(1, border_color),
            content=ft.Column(
                [
                    ft.Text("Вход в Telegram аккаунты", size=18, weight=ft.FontWeight.W_700, color=text_color),
                    ft.Text(
                        "Вводите телефон, API ID/Hash и ID чата. Можно запросить код или импортировать готовую StringSession.",
                        color=muted_color,
                    ),
                    info_text,
                    ft.Row([api_id_field, api_hash_field], spacing=12),
                    ft.Row([phone_field, chat_id_field], spacing=12),
                    ft.Row([code_field, password_field], spacing=12),
                    session_field,
                    ft.Row(
                        [
                            ft.ElevatedButton(content="Отправить код", icon=ft.Icons.SMS, on_click=request_code),
                            ft.ElevatedButton(content="Подтвердить код", icon=ft.Icons.CHECK, on_click=confirm_code),
                            ft.ElevatedButton(
                                content="Импорт StringSession",
                                icon=ft.Icons.DOWNLOAD,
                                on_click=import_session,
                            ),
                            ft.TextButton(content="Сохранить чат", on_click=save_chat),
                        ],
                        spacing=10,
                    ),
                    status_text,
                    state_label,
                    ft.Text("Аккаунты", size=16, weight=ft.FontWeight.W_600, color=text_color),
                    ft.Container(
                        height=260,
                        bgcolor="#0f131b",
                        border_radius=12,
                        border=ft.border.all(1, border_color),
                        padding=10,
                        content=ft.Column(
                            [ft.Container(content=accounts_column, expand=True)],
                            expand=True,
                            spacing=0,
                            scroll=ft.ScrollMode.ALWAYS,
                        ),
                    ),
                ],
                spacing=12,
            ),
    )


def _chat_row(msg: dict, page: ft.Page) -> ft.Container:
    user = msg.get("display") or msg.get("user", "anon")
    text = msg.get("message", "")
    ts = msg.get("timestamp", "")
    channel = msg.get("channel", "")
    color = msg.get("color") or "#e5e7eb"
    is_owner = msg.get("is_owner")
    is_mod = msg.get("is_mod")
    is_vip = msg.get("is_vip")
    is_sub = msg.get("is_sub")

    badge_row = []
    if is_owner:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Owner", size=10)))
    if is_mod and not is_owner:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Mod", size=10)))
    if is_vip:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("VIP", size=10)))
    if is_sub:
        badge_row.append(ft.Container(padding=3, bgcolor="#111827", border_radius=4, content=ft.Text("Sub", size=10)))

    def copy_word(word: str) -> None:
        try:
            page.set_clipboard(word)
            _show_copy_animation(page, word)
        except Exception:
            pass

    word_controls = []
    for w in text.split(" "):
        if not w:
            continue
        word_controls.append(
            ft.GestureDetector(
                on_tap=lambda e, ww=w: copy_word(ww),
                content=ft.Text(
                    w,
                    size=13,
                    color="#f1f5f9",
                    weight=ft.FontWeight.W_400,
                ),
            )
        )

    rows: list[ft.Row] = []
    current: list[ft.Control] = []
    char_limit = 60
    char_count = 0
    for ctrl, w in zip(word_controls, [w for w in text.split(" ") if w]):
        wlen = len(w) + 1
        if char_count + wlen > char_limit and current:
            rows.append(ft.Row(current, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))
            current = []
            char_count = 0
        current.append(ctrl)
        char_count += wlen
    if current:
        rows.append(ft.Row(current, spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER))

    return ft.Container(
        bgcolor="#171a21",
        border_radius=10,
        padding=8,
        border=ft.border.all(1, "#12FFFFFF"),
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Text(user, weight=ft.FontWeight.W_700, color=color, size=13),
                        ft.Row(badge_row, spacing=4),
                        ft.Text(f"#{channel}", color="#9ca3af", size=11),
                        ft.Container(expand=1),
                        ft.Text(_fmt_time(ts), size=11, color="#9ca3af"),
                    ],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Column(rows, spacing=4, tight=True),
            ],
            spacing=4,
        ),
    )


def _status_row(message: str) -> ft.Container:
    return ft.Container(
        bgcolor="#171a21",
        border_radius=10,
        padding=10,
        content=ft.Row(
            [
                ft.Icon(ft.Icons.BOLT, color="#d1d5db", size=18),
                ft.Text(message, color="#f1f5f9", size=13, expand=True),
                ft.Text(_fmt_time(datetime.utcnow().isoformat()), size=11, color="#9ca3af"),
            ],
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def _fmt_time(ts: str) -> str:
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        dt = datetime.utcnow()
    return dt.strftime("%H:%M:%S")


def _copy_console(console_texts: list[str], page: ft.Page) -> None:
    text = "\n".join(console_texts).strip()
    if not text:
        page.snack_bar = ft.SnackBar(ft.Text("Нет логов для копирования"), open=True)
        page.update()
        return
    try:
        page.set_clipboard(text)
        _show_copy_animation(page, "Логи скопированы")
    except Exception:
        page.snack_bar = ft.SnackBar(ft.Text("Не удалось скопировать"), open=True, bgcolor="#ef4444")
        page.update()


def _show_copy_animation(page: ft.Page, text: str) -> None:
    """Small floating toast with fade in/out animation showing copied text."""
    preview = text if len(text) <= 60 else text[:57] + "..."
    toast = ft.Container(
        content=ft.Row(
            [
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
    page.update()
    toast.opacity = 1
    page.update()

    async def fade_out() -> None:
        await asyncio.sleep(1.4)
        toast.opacity = 0
        page.update()
        await asyncio.sleep(0.35)
        try:
            page.overlay.remove(toast)
        except ValueError:
            pass
        page.update()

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
        page.snack_bar = ft.SnackBar(ft.Text("Порт должен быть числом"), open=True, bgcolor="#ef4444")
        page.update()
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
    header_channel_text.value = f"# {new_settings.channel}"

    def do_restart() -> None:
        manager.restart(new_settings)

    threading.Thread(target=do_restart, daemon=True).start()
    console_list.controls.append(_status_row(f"Переподключение к #{new_settings.channel}..."))
    console_list.auto_scroll = True
    page.snack_bar = ft.SnackBar(ft.Text("Параметры применены, идёт подключение"), open=True)
    page.update()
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
        page.snack_bar = ft.SnackBar(ft.Text("Отключено"), open=True)
        page.update()

    threading.Thread(target=task, daemon=True).start()
