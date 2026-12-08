"""Telegram accounts tab: account cards, per-account settings and bulk send."""

from __future__ import annotations

import flet as ft

from ..page_ops import post_ui, safe_update, show_snackbar
from ..theme import PALETTE, Palette, section_label, subtle_button, text_field
from .controller import TelegramUiController

ERROR_COLOR = "#FF7A7A"


class TelegramAccountsView:
    """Owns the accounts list and renders copies returned by TelegramManager."""

    def __init__(self, page: ft.Page, controller: TelegramUiController, palette: Palette = PALETTE) -> None:
        self.page = page
        self.controller = controller
        self.palette = palette
        self.accounts_column = ft.ListView(spacing=8, expand=True)
        self._bulk_guard = {"syncing": False}
        self.bulk_send_switch = ft.Switch(
            label="Отправлять всем",
            value=True,
            active_color=palette.accent,
            label_text_style=ft.TextStyle(size=13, color=palette.text),
        )
        self.bulk_send_switch.on_change = self._on_bulk_send_change
        self.controller.register_refresher(self.refresh)

    # ------------------------------------------------------------- feedback

    def show_snack(self, text: str, color: str | None = None) -> None:
        def _do() -> None:
            show_snackbar(self.page, text, color=color)
            safe_update(self.page)

        post_ui(self.page, _do)

    # ---------------------------------------------------------- account cards

    def _account_card(self, acc) -> ft.Container:
        palette = self.palette
        status = "Авторизован" if acc.is_authorized else "Нужен вход"
        account_title = (acc.title or "").strip() or (acc.phone or "Аккаунт")
        chat_field_local = text_field("ID чата / канала", value=acc.chat_id or "", palette=palette)
        chat_type_local = ft.Dropdown(
            label="Тип",
            options=[
                ft.DropdownOption("auto", "Авто"),
                ft.DropdownOption("channel", "Канал / группа"),
                ft.DropdownOption("user", "Пользователь / бот"),
            ],
            value=acc.chat_type or "auto",
            dense=True,
            text_size=13,
            label_style=ft.TextStyle(size=11, color=palette.muted),
            border_color=palette.border,
            focused_border_color=palette.accent,
            color=palette.text,
        )
        send_plain_switch = ft.Switch(
            label="Чистый текст",
            value=acc.send_plain,
            active_color=palette.accent,
            label_text_style=ft.TextStyle(size=13, color=palette.text),
        )
        send_switch_local = ft.Switch(
            label="Отправлять",
            value=acc.send_enabled,
            active_color=palette.accent,
            label_text_style=ft.TextStyle(size=13, color=palette.text),
        )

        for ctrl in [chat_field_local, chat_type_local, send_plain_switch, send_switch_local]:
            ctrl.on_change = lambda e, a=acc: self._auto_save_account(
                a,
                chat_field_local,
                chat_type_local,
                send_plain_switch,
                send_switch_local,
            )

        delete_btn = ft.TextButton(
            content="Удалить",
            on_click=lambda _=None, a=acc: self._delete_account(a),
            style=ft.ButtonStyle(color=palette.muted, padding=ft.Padding.symmetric(horizontal=8, vertical=4)),
        )

        return ft.Container(
            padding=12,
            bgcolor=palette.surface,
            border_radius=8,
            border=ft.Border.all(1, palette.border),
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Text(account_title, weight=ft.FontWeight.W_600, color=palette.text, size=13, expand=True),
                            ft.Text(status, color=palette.muted, size=11),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    chat_field_local,
                    chat_type_local,
                    ft.Row(
                        controls=[send_switch_local, send_plain_switch],
                        spacing=16,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(controls=[delete_btn], alignment=ft.MainAxisAlignment.END),
                ],
                spacing=8,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

    # ---------------------------------------------------------------- refresh

    def refresh(self) -> None:
        def _render() -> None:
            self.accounts_column.controls.clear()
            try:
                accounts = self.controller.tg_manager.list_accounts()
            except Exception as exc:
                self._sync_bulk_send_switch([])
                self.accounts_column.controls.append(ft.Text(f"Ошибка: {exc}", color=ERROR_COLOR, size=13))
                safe_update(self.page)
                return
            self._sync_bulk_send_switch(accounts)
            if not accounts:
                self.accounts_column.controls.append(
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=16, vertical=40),
                        content=ft.Column(
                            controls=[
                                ft.Text("Нет аккаунтов", color=self.palette.text, size=13),
                                ft.Text(
                                    "Добавьте аккаунт на вкладке «Телеграм»",
                                    color=self.palette.muted,
                                    size=11,
                                ),
                            ],
                            spacing=4,
                            tight=True,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    )
                )
            needs_title_sync = False
            for acc in accounts:
                self.accounts_column.controls.append(self._account_card(acc))
                if acc.is_authorized and not (acc.title or "").strip():
                    needs_title_sync = True
            safe_update(self.page)
            if needs_title_sync:
                self.controller.sync_missing_titles()

        post_ui(self.page, _render)

    # ------------------------------------------------------------- bulk send

    def _sync_bulk_send_switch(self, accounts: list) -> None:
        self._bulk_guard["syncing"] = True
        try:
            has_accounts = bool(accounts)
            self.bulk_send_switch.disabled = not has_accounts
            self.bulk_send_switch.value = all(acc.send_enabled for acc in accounts) if has_accounts else False
        finally:
            self._bulk_guard["syncing"] = False

    def _on_bulk_send_change(self, e: ft.Event[ft.Switch]) -> None:
        if self._bulk_guard["syncing"]:
            return
        self._toggle_bulk_send(bool(e.control.value))

    def _toggle_bulk_send(self, value: bool) -> None:
        def on_success() -> None:
            self.show_snack(f"Отправка {'включена' if value else 'выключена'} для всех аккаунтов")

        def on_error(exc: Exception) -> None:
            self.show_snack(str(exc), color=ERROR_COLOR)

        self.controller.set_bulk_send(
            value,
            on_success=on_success,
            on_error=on_error,
            on_done=self.controller.refresh_all,
        )

    # --------------------------------------------------------- card mutations

    def _auto_save_account(
        self,
        acc,
        chat_field_local: ft.TextField,
        chat_type_local: ft.Dropdown,
        send_plain_switch: ft.Switch,
        send_switch_local: ft.Switch,
    ) -> None:
        payload = {
            "chat_id": chat_field_local.value.strip(),
            "chat_type": chat_type_local.value or "auto",
            "send_plain": send_plain_switch.value,
            "send_enabled": send_switch_local.value,
        }

        def on_error(exc: Exception) -> None:
            self.show_snack(f"Не удалось сохранить аккаунт: {exc}", color=ERROR_COLOR)

        self.controller.schedule_account_save(acc.phone, payload, on_error=on_error)

    def _delete_account(self, acc) -> None:
        # Cancel a pending debounced save so it cannot resurrect/notify on a deleted account.
        self.controller.cancel_account_save(acc.phone)

        self.controller.delete_account(
            acc.phone,
            on_success=lambda: self.show_snack("Аккаунт удален"),
            on_error=lambda exc: self.show_snack(str(exc), color=ERROR_COLOR),
            on_done=self.controller.refresh_all,
        )

    # ----------------------------------------------------------------- layout

    def build(self) -> ft.Container:
        palette = self.palette
        header = ft.Row(
            controls=[
                section_label("Аккаунты", palette),
                ft.Container(expand=1),
                self.bulk_send_switch,
                subtle_button("Обновить", lambda _=None: self.refresh(), palette=palette),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        tab = ft.Container(
            expand=True,
            padding=16,
            content=ft.Column(
                controls=[
                    header,
                    ft.Container(
                        expand=True,
                        bgcolor=palette.surface_alt,
                        border_radius=8,
                        border=ft.Border.all(1, palette.border),
                        padding=8,
                        content=self.accounts_column,
                    ),
                ],
                spacing=16,
                expand=True,
            ),
        )
        self.refresh()
        return tab
