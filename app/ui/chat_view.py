"""Chat and console tabs: message buffers, rows and scroll state."""

from __future__ import annotations

import flet as ft

from .page_ops import (
    copy_console,
    copy_to_clipboard,
    safe_update,
    scroll_list_to_end,
    set_autoscroll,
    show_snackbar,
)
from .textfmt import fmt_time
from .theme import PALETTE, Palette, section_label, subtle_button


# Role badges shown before the nick: (message field, icon, color, label).
_ROLE_BADGES = (
    ("is_owner", ft.Icons.WORKSPACE_PREMIUM, "#FF7A7A", "Владелец канала"),
    ("is_mod", ft.Icons.GAVEL, "#4ADE80", "Модератор"),
    ("is_vip", ft.Icons.DIAMOND, "#E879F9", "VIP"),
    ("is_sub", ft.Icons.STAR, "#FBBF24", "Подписчик"),
)


class ChatView:
    """Owns chat/console controls and the message history buffers."""

    MAX_MESSAGES = 400
    MAX_CONSOLE = 500

    def __init__(self, page: ft.Page, palette: Palette = PALETTE) -> None:
        self.page = page
        self.palette = palette
        self.chat_list = ft.ListView(expand=1, spacing=8, auto_scroll=False, build_controls_on_demand=False)
        self.console_list = ft.ListView(expand=1, spacing=0, auto_scroll=True)
        self.console_texts: list[str] = []
        self.messages: list[dict] = []
        self.shown_history: list[bool] = []
        self.max_messages = self.MAX_MESSAGES
        self.max_console = self.MAX_CONSOLE
        self._needs_chat_jump = False
        self.auto_scroll_switch = ft.Switch(
            value=True,
            label="Автопрокрутка",
            active_color=palette.accent,
            label_text_style=ft.TextStyle(size=13, color=palette.muted),
            on_change=self._on_autoscroll_change,
        )

    def _on_autoscroll_change(self, e: ft.Event[ft.Switch]) -> None:
        set_autoscroll(self.page, self.chat_list, e.control.value)

    def build_chat_tab(self) -> ft.Container:
        toolbar = ft.Row(
            controls=[
                self.auto_scroll_switch,
                ft.Container(expand=1),
                subtle_button("Очистить", self.clear, palette=self.palette),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=8,
        )
        return ft.Container(
            expand=True,
            padding=ft.Padding(left=16, right=16, top=8, bottom=16),
            content=ft.Column(
                controls=[toolbar, self.chat_list],
                spacing=8,
                expand=True,
            ),
        )

    def build_console_tab(self) -> ft.Container:
        header = ft.Row(
            controls=[
                section_label("Журнал", self.palette),
                ft.Container(expand=1),
                subtle_button("Копировать", self.copy_console_text, palette=self.palette),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        return ft.Container(
            expand=True,
            padding=16,
            content=ft.Column(
                controls=[
                    header,
                    ft.Container(
                        expand=True,
                        bgcolor=self.palette.surface,
                        border=ft.Border.all(1, self.palette.border),
                        border_radius=8,
                        padding=8,
                        content=self.console_list,
                    ),
                ],
                spacing=8,
                expand=True,
            ),
        )

    def clear(self, _=None) -> None:
        self.messages.clear()
        self.shown_history.clear()
        self.chat_list.controls.clear()
        safe_update(self.page)

    def handle_message(self, msg: dict, show_in_chat: bool) -> bool:
        """Apply a bus message. Must run on the Flet event loop."""
        if msg.get("type") == "chat":
            return self._handle_chat(msg, show_in_chat)
        self._handle_status(msg)
        return True

    def _handle_chat(self, msg: dict, show_in_chat: bool) -> bool:
        ui_changed = False
        self.messages.append(msg)
        self.shown_history.append(show_in_chat)
        dropped_was_shown = None
        if len(self.messages) > self.max_messages:
            self.messages.pop(0)
            dropped_was_shown = self.shown_history.pop(0)
        if dropped_was_shown and self.chat_list.controls:
            del self.chat_list.controls[0]
            ui_changed = True
        if show_in_chat:
            self.chat_list.controls.append(self._chat_row(msg))
            if self.auto_scroll_switch.value:
                self._needs_chat_jump = True
            ui_changed = True
        return ui_changed

    def _handle_status(self, msg: dict) -> None:
        status_text = msg.get("message", "Событие")
        self.console_texts.append(status_text)
        self.console_list.controls.append(self._status_row(status_text, msg.get("timestamp")))
        if len(self.console_list.controls) > self.max_console:
            del self.console_list.controls[0]
        if len(self.console_texts) > self.max_console:
            del self.console_texts[0]
        self.console_list.auto_scroll = True

    def append_status(self, text: str) -> None:
        """Append a local status line (used by Twitch disconnect).

        Mirrors the pre-refactor disconnect path: the line is visible in the
        journal but is not added to the copyable ``console_texts`` buffer.
        """
        self.console_list.controls.append(self._status_row(text, None))
        self.console_list.auto_scroll = True
        safe_update(self.page)

    def copy_console_text(self, _=None) -> None:
        copy_console(self.page, self.console_texts)

    def consume_chat_jump(self) -> bool:
        if self._needs_chat_jump:
            self._needs_chat_jump = False
            return True
        return False

    async def scroll_to_end(self) -> None:
        await scroll_list_to_end(self.chat_list)

    def _chat_row(self, msg: dict) -> ft.Container:
        palette = self.palette
        user = msg.get("display") or msg.get("user", "анон")
        body = msg.get("message", "")
        ts = msg.get("timestamp", "")
        nick_color = msg.get("color") or palette.text
        is_owner = bool(msg.get("is_owner"))

        def copy_word(word: str) -> None:
            if not copy_to_clipboard(self.page, word, word):
                show_snackbar(self.page, "Не удалось скопировать", color="#FF7A7A")

        parts: list[ft.Control] = []
        words = [w for w in body.split() if w]
        for index, word in enumerate(words):
            if index > 0:
                parts.append(ft.Text(" ", size=13, color=palette.text))
            parts.append(
                ft.GestureDetector(
                    content=ft.Text(word, size=13, color=palette.text),
                    on_tap=lambda e, w=word: copy_word(w),
                    mouse_cursor=ft.MouseCursor.CLICK,
                )
            )

        badges: list[ft.Control] = []
        for field, icon, color, label in _ROLE_BADGES:
            if not msg.get(field) or (field == "is_mod" and is_owner):
                continue
            badges.append(
                ft.Icon(
                    icon,
                    size=13,
                    color=color,
                    tooltip=label,
                    semantics_label=label,
                )
            )

        return ft.Container(
            bgcolor=palette.surface,
            border=ft.Border.all(1, palette.border),
            border_radius=8,
            padding=8,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            *badges,
                            ft.Text(
                                user,
                                weight=ft.FontWeight.W_600,
                                color=nick_color,
                                size=13,
                                expand=True,
                                no_wrap=True,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.Text(fmt_time(ts), size=11, color=palette.muted),
                        ],
                        spacing=6,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(controls=parts, wrap=True, spacing=0, run_spacing=0),
                ],
                spacing=4,
                tight=True,
            ),
        )

    def _status_row(self, message: str, ts: str | None = None) -> ft.Container:
        palette = self.palette
        return ft.Container(
            padding=8,
            border=ft.Border.only(bottom=ft.BorderSide(1, palette.border)),
            content=ft.Row(
                controls=[
                    ft.Text(message, color=palette.text, size=13, expand=True),
                    ft.Text(fmt_time(ts), size=11, color=palette.muted),
                ],
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
