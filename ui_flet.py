import asyncio
import queue
import threading
from datetime import datetime

import flet as ft

from config import Settings
from twitch_manager import TwitchClientManager


def run_flet_app(manager: TwitchClientManager) -> None:
    """Start Flet UI. Blocks until window/tab is closed."""

    def app(page: ft.Page) -> None:
        # Neutral gray palette for a strict, calm look.
        gray_bg = "#0f1115"
        gray_panel = "#151922"
        gray_soft = "#1d212c"
        gray_border = "rgba(255,255,255,0.06)"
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
        page.window_width = 1180
        page.window_height = 800
        page.horizontal_alignment = "stretch"
        page.vertical_alignment = "stretch"
        page.padding = 16
        page.theme = ft.Theme(
            color_scheme_seed="#d1d5db",
            visual_density=ft.VisualDensity.COMPACT,
            use_material3=True,
        )
        page.bgcolor = gray_bg

        chat_list = ft.ListView(expand=1, spacing=8, auto_scroll=True)
        console_list = ft.ListView(expand=1, spacing=6, auto_scroll=True)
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
            icon="delete_sweep",
            tooltip="Очистить чат",
            icon_size=22,
            on_click=clear_chat,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        )

        header = ft.Row(
            [
                ft.Icon(name="chat_bubble_outline", color=accent, size=28),
                header_channel_text,
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=4),
                    bgcolor=gray_soft,
                    border_radius=12,
                    content=ft.Row(
                        [
                            ft.Icon(name="person", size=18, color=accent),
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
                            ft.Icon(name="rocket_launch_outlined", size=18, color=accent),
                            ft.Text("Низкая задержка", size=14, weight=ft.FontWeight.W_500, color=gray_text),
                        ],
                        spacing=6,
                    ),
                ),
                ft.Container(expand=1),
                ft.Row([auto_scroll_switch, clear_button], spacing=8, vertical_alignment="center"),
            ],
            alignment=ft.MainAxisAlignment.START,
            spacing=12,
        )

        chat_tab = ft.Tab(
            text="Чат",
            icon="forum",
            content=ft.Container(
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
            ),
        )

        # Filters tab
        filter_name = ft.TextField(label="Фильтр по нику", dense=True, on_change=lambda e: render_messages())
        only_mod = ft.Checkbox(label="Моды", value=False, on_change=lambda e: render_messages())
        only_owner = ft.Checkbox(label="Владелец", value=False, on_change=lambda e: render_messages())
        only_vip = ft.Checkbox(label="VIP", value=False, on_change=lambda e: render_messages())
        only_sub = ft.Checkbox(label="Сабы", value=False, on_change=lambda e: render_messages())
        hide_bots = ft.Checkbox(label="Скрыть ботов", value=False, on_change=lambda e: render_messages())

        def reset_filters(_=None) -> None:
            filter_name.value = ""
            only_mod.value = False
            only_owner.value = False
            only_vip.value = False
            only_sub.value = False
            hide_bots.value = False
            render_messages()

        filters_tab = ft.Tab(
            text="Фильтры",
            icon="tune",
            content=ft.Container(
                padding=16,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    [
                        ft.Text("Фильтрация сообщений", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        filter_name,
                        ft.Row([only_mod, only_owner, only_vip, only_sub, hide_bots], spacing=12),
                        ft.Row(
                            [
                                ft.ElevatedButton(
                                    text="Сбросить фильтры",
                                    icon="restart_alt",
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
            ),
        )

        settings_tab = ft.Tab(
            text="Настройки",
            icon="settings",
            content=ft.Container(
                padding=18,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    [
                        ft.Text("Подключение", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        ft.Row([nick_field, channel_field], spacing=12),
                        ft.Row([token_field], spacing=12),
                        ft.Row([host_field, port_field, ssl_switch], spacing=12, vertical_alignment="center"),
                        ft.Row(
                            [
                                ft.ElevatedButton(
                                    text="Переподключить",
                                    icon="sync",
                                    on_click=lambda _: _apply_settings(
                                        manager,
                                        nick_field,
                                        channel_field,
                                        token_field,
                                        host_field,
                                        port_field,
                                        ssl_switch,
                                        console_list,
                                        page,
                                    ),
                                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
                                ),
                                ft.Text("Задайте параметры и нажмите «Переподключить».", color=gray_muted),
                            ],
                            spacing=12,
                        ),
                    ],
                    spacing=14,
                ),
            ),
        )

        console_tab = ft.Tab(
            text="Консоль",
            icon="terminal",
            content=ft.Container(
                padding=16,
                border_radius=16,
                bgcolor=gray_panel,
                border=ft.border.all(1, gray_border),
                content=ft.Column(
                    [
                        ft.Text("Логи / статус", size=18, weight=ft.FontWeight.W_700, color=gray_text),
                        console_list,
                    ],
                    spacing=12,
                    expand=True,
                ),
            ),
        )

        tabs = ft.Tabs(
            selected_index=0,
            tabs=[chat_tab, filters_tab, settings_tab, console_tab],
            expand=1,
            indicator_color=accent,
        )

        layout = ft.Column([header, tabs], spacing=14, expand=True)

        page.add(layout)
        page.update()

        msg_queue = manager.bus.subscribe()
        pump_task = None
        alive = True
        max_messages = 400
        max_console = 500

        def passes_filters(msg: dict) -> bool:
            name_query = filter_name.value.strip().lower()
            if name_query:
                display = (msg.get("display") or msg.get("user", "")).lower()
                if name_query not in display:
                    return False
            if only_owner.value and not msg.get("is_owner"):
                return False
            if only_mod.value and not (msg.get("is_mod") or msg.get("is_owner")):
                return False
            if only_vip.value and not msg.get("is_vip"):
                return False
            if only_sub.value and not msg.get("is_sub"):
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

        def handle_message(msg: dict) -> None:
            if msg.get("type") == "chat":
                messages.append(msg)
                if len(messages) > max_messages:
                    del messages[0]
                render_messages()
            else:
                console_list.controls.append(_status_row(msg.get("message", "Событие")))
                if len(console_list.controls) > max_console:
                    del console_list.controls[0]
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

        page.on_disconnect = cleanup

    ft.app(target=app, view=ft.AppView.FLET_APP)


def _set_autoscroll(list_view: ft.ListView, value: bool, page: ft.Page) -> None:
    list_view.auto_scroll = value
    page.update()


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
            page.snack_bar = ft.SnackBar(ft.Text(f'Скопировано: "{word}"'), open=True)
            page.update()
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
        border=ft.border.all(1, "rgba(255,255,255,0.07)"),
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
                ft.Icon(name="bolt", color="#d1d5db", size=18),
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


def _apply_settings(
    manager: TwitchClientManager,
    nick_field: ft.TextField,
    channel_field: ft.TextField,
    token_field: ft.TextField,
    host_field: ft.TextField,
    port_field: ft.TextField,
    ssl_switch: ft.Switch,
    console_list: ft.ListView,
    page: ft.Page,
) -> None:
    """Read form, restart client in background, and log result."""
    try:
        irc_port = int(port_field.value.strip()) if port_field.value.strip() else 6697
    except ValueError:
        page.snack_bar = ft.SnackBar(ft.Text("Порт должен быть числом"), open=True, bgcolor="#ef4444")
        page.update()
        return

    new_settings = Settings(
        nickname=nick_field.value.strip(),
        channel=channel_field.value.strip().lstrip("#"),
        oauth_token=token_field.value.strip() or "SCHMOOPIIE",
        irc_host=host_field.value.strip() or "irc.chat.twitch.tv",
        irc_port=irc_port,
        use_ssl=ssl_switch.value,
    )

    def do_restart() -> None:
        manager.restart(new_settings)

    threading.Thread(target=do_restart, daemon=True).start()
    console_list.controls.append(_status_row(f"Переподключение к #{new_settings.channel}..."))
    console_list.auto_scroll = True
    page.snack_bar = ft.SnackBar(ft.Text("Параметры применены, идёт подключение"), open=True)
    page.update()
