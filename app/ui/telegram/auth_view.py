"""Telegram auth tab: API credentials, phone login, 2FA and session import."""

from __future__ import annotations

import flet as ft

from ...utils import normalize_phone
from ..page_ops import post_ui, safe_update, show_snackbar
from ..theme import PALETTE, Palette, action_button, section_block, subtle_button, text_field
from .controller import TelegramUiController

ERROR_COLOR = "#FF7A7A"
WARN_COLOR = "#FFD36A"


class TelegramAuthView:
    """Owns the login form and renders operation results in its own tab."""

    def __init__(self, page: ft.Page, controller: TelegramUiController, palette: Palette = PALETTE) -> None:
        self.page = page
        self.controller = controller
        self.palette = palette

        self.api_id_field = text_field("API ID", palette=palette)
        self.api_hash_field = text_field("API Hash", password=True, reveal=True, palette=palette)
        self.phone_field = text_field("Телефон", palette=palette)
        self.chat_id_field = text_field("ID чата / канала", palette=palette)
        self.code_field = text_field("Код из Telegram", palette=palette)
        self.password_field = text_field("Пароль 2FA", password=True, reveal=True, palette=palette)
        self.session_field = text_field("Строка сессии", password=True, reveal=True, palette=palette)

        self.status_text = ft.Text(
            "",
            color=palette.muted,
            size=11,
            expand=1,
            text_align=ft.TextAlign.RIGHT,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.state_label = ft.Text("Готово", color=palette.muted, size=11)

    # ------------------------------------------------------------- feedback

    def set_state(self, text: str, color: str | None = None) -> None:
        """Update status label in the Telegram tab."""

        def _do() -> None:
            self.state_label.value = text
            self.state_label.color = color or self.palette.muted
            safe_update(self.page)

        post_ui(self.page, _do)

    def show_snack(self, text: str, color: str | None = None) -> None:
        def _do() -> None:
            self.status_text.value = text
            show_snackbar(self.page, text, color=color)
            safe_update(self.page)

        post_ui(self.page, _do)

    def _reset_status(self, text: str = "") -> None:
        self.status_text.value = text
        post_ui(self.page, lambda: safe_update(self.page))

    # ------------------------------------------------------------ operations

    def request_code(self, _=None) -> None:
        self._reset_status()
        try:
            api_id = int(self.api_id_field.value.strip())
            api_hash = self.api_hash_field.value.strip()
            phone = normalize_phone(self.phone_field.value)
        except Exception:
            self.show_snack("Введите API ID, API Hash и телефон", color=ERROR_COLOR)
            return
        self.phone_field.value = phone
        self.set_state("Отправка кода…", self.palette.muted)

        def on_success() -> None:
            self.show_snack("Код отправлен")
            self.set_state("Код отправлен", self.palette.text)

        def on_error(exc: Exception) -> None:
            self.show_snack(str(exc), color=ERROR_COLOR)
            self.set_state(f"Ошибка: {exc}", ERROR_COLOR)

        self.controller.request_code(
            api_id,
            api_hash,
            phone,
            on_success=on_success,
            on_error=on_error,
            on_done=self.controller.refresh_all,
        )

    def confirm_code(self, _=None) -> None:
        self._reset_status()
        phone = normalize_phone(self.phone_field.value)
        code = self.code_field.value.strip()
        pwd = self.password_field.value.strip() or None
        if not phone or (not code and not pwd):
            self.show_snack("Введите телефон и код или пароль 2FA", color=ERROR_COLOR)
            return
        self.phone_field.value = phone
        self.set_state("Подтверждение…", self.palette.muted)

        def on_success() -> None:
            self.show_snack("Авторизация выполнена")
            self.set_state("Авторизован", self.palette.text)

        def on_error(exc: Exception) -> None:
            self.show_snack(str(exc), color=ERROR_COLOR)
            if "2fa" in str(exc).lower() or "password" in str(exc).lower():
                self.set_state("Нужен пароль 2FA", WARN_COLOR)
            else:
                self.set_state(f"Ошибка: {exc}", ERROR_COLOR)

        self.controller.confirm_code(
            phone,
            code,
            pwd,
            on_success=on_success,
            on_error=on_error,
            on_done=self.controller.refresh_all,
        )

    def import_session(self, _=None) -> None:
        self._reset_status()
        try:
            api_id = int(self.api_id_field.value.strip())
            api_hash = self.api_hash_field.value.strip()
            phone = normalize_phone(self.phone_field.value)
            session_str = (self.session_field.value or "").strip()
        except Exception:
            self.show_snack("Введите API ID, API Hash и телефон", color=ERROR_COLOR)
            return
        if not session_str:
            self.show_snack("Вставьте строку сессии", color=ERROR_COLOR)
            return
        self.phone_field.value = phone
        self.set_state("Проверка сессии…", self.palette.muted)

        def on_success() -> None:
            self.show_snack("Сессия импортирована")
            self.set_state("Авторизован", self.palette.text)

        def on_error(exc: Exception) -> None:
            self.show_snack(str(exc), color=ERROR_COLOR)
            self.set_state(f"Ошибка: {exc}", ERROR_COLOR)

        self.controller.import_session(
            api_id,
            api_hash,
            phone,
            session_str,
            on_success=on_success,
            on_error=on_error,
            on_done=self.controller.refresh_all,
        )

    def save_chat(self, _=None) -> None:
        phone = normalize_phone(self.phone_field.value)
        chat_id = self.chat_id_field.value.strip()
        if not phone:
            self.show_snack("Телефон обязателен", color=ERROR_COLOR)
            return
        self.phone_field.value = phone

        def on_error(exc: Exception) -> None:
            self.show_snack(str(exc), color=ERROR_COLOR)
            self.set_state(f"Ошибка: {exc}", ERROR_COLOR)

        self.controller.save_chat(
            phone,
            chat_id,
            on_success=lambda: self.show_snack("Чат сохранен"),
            on_error=on_error,
            on_done=self.controller.refresh_all,
        )

    # ----------------------------------------------------------------- layout

    def build(self) -> ft.Container:
        palette = self.palette
        centered = ft.MainAxisAlignment.CENTER
        api_section = section_block(
            "API", [self.api_id_field, self.api_hash_field], expand=True, alignment=centered, palette=palette
        )
        account_section = section_block(
            "Аккаунт", [self.phone_field, self.chat_id_field], expand=True, alignment=centered, palette=palette
        )
        confirm_section = section_block(
            "Подтверждение", [self.code_field, self.password_field], expand=True, alignment=centered, palette=palette
        )
        session_section = section_block(
            "Сессия",
            [
                self.session_field,
                ft.Row(
                    controls=[
                        action_button("Импорт сессии", self.import_session, palette=palette),
                        subtle_button("Сохранить чат", self.save_chat, palette=palette),
                    ],
                    spacing=8,
                    wrap=True,
                ),
            ],
            expand=True,
            alignment=centered,
            palette=palette,
        )
        actions_section = section_block(
            "Действия",
            [
                ft.Row(
                    controls=[
                        action_button("Отправить код", self.request_code, primary=True, palette=palette),
                        action_button("Подтвердить", self.confirm_code, palette=palette),
                    ],
                    spacing=8,
                    wrap=True,
                ),
                ft.Row(
                    controls=[self.state_label, self.status_text],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            palette=palette,
        )
        return ft.Container(
            expand=True,
            padding=16,
            content=ft.Column(
                controls=[
                    ft.Row(
                        expand=1,
                        spacing=16,
                        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                        controls=[api_section, account_section],
                    ),
                    ft.Row(
                        expand=1,
                        spacing=16,
                        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                        controls=[confirm_section, session_section],
                    ),
                    actions_section,
                ],
                spacing=16,
                expand=True,
            ),
        )
