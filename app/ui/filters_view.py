"""Filters tab: filter controls, nickname list and debounced persistence."""

from __future__ import annotations

import logging
import threading

import flet as ft

from ..config import AppConfigStore
from ..filters import DEFAULT_FILTERS, passes_filters as message_passes_filters
from ..telegram.relay import TelegramRelay
from .page_ops import safe_update, show_snackbar
from .textfmt import nick_count_label
from .theme import (
    PALETTE,
    Palette,
    action_button,
    divider,
    empty_state,
    role_row,
    section_block,
    subtle_button,
    text_field,
)


class FiltersView:
    """Owns filter widgets and the nickname list; pushes snapshots to the relay."""

    def __init__(
        self,
        page: ft.Page,
        config_store: AppConfigStore,
        relay: TelegramRelay,
        palette: Palette = PALETTE,
    ) -> None:
        self.page = page
        self.config_store = config_store
        self.relay = relay
        self.palette = palette

        cfg_filters = dict(DEFAULT_FILTERS)
        cfg_filters.update((config_store.config.get("ui", {}) or {}).get("filters", {}) or {})
        self.nick_list: list[str] = list(cfg_filters.get("name_list", []))
        self.nick_list_lower: set[str] = {n.lower() for n in self.nick_list}
        self._save_timer: threading.Timer | None = None

        self.filter_name = text_field(
            "Ник содержит",
            value=cfg_filters.get("name_query", ""),
            expand=None,
            color=None,
            palette=palette,
        )
        self.filter_name.on_change = self._on_filter_change
        self.nick_input = text_field(
            "Добавить ник в список",
            expand=True,
            color=None,
            palette=palette,
        )
        self.nick_input.on_submit = self.add_nick

        self.only_mod = self._checkbox("Модераторы", cfg_filters.get("only_mod", False))
        self.only_owner = self._checkbox("Владелец канала", cfg_filters.get("only_owner", False))
        self.only_vip = self._checkbox("VIP", cfg_filters.get("only_vip", False))
        self.only_sub = self._checkbox("Подписчики", cfg_filters.get("only_sub", False))
        self.hide_bots = self._checkbox("Скрыть ботов", cfg_filters.get("hide_bots", False))

        self.nick_list_view = ft.ListView(spacing=0, expand=True, padding=0)
        self.nick_count = ft.Text("", size=11, color=palette.muted)

    # ------------------------------------------------------------------ state

    def _checkbox(self, label: str, value: bool) -> ft.Checkbox:
        return ft.Checkbox(
            label=label,
            value=value,
            on_change=self._on_filter_change,
            label_style=ft.TextStyle(size=13, color=self.palette.text),
            active_color=self.palette.accent,
        )

    def _on_filter_change(self, _=None) -> None:
        self.push()

    def current_filters(self) -> dict:
        return {
            "name_query": self.filter_name.value.strip(),
            "name_list": [n.lower() for n in self.nick_list],
            "only_owner": self.only_owner.value,
            "only_mod": self.only_mod.value,
            "only_vip": self.only_vip.value,
            "only_sub": self.only_sub.value,
            "hide_bots": self.hide_bots.value,
        }

    def passes(self, msg: dict) -> bool:
        return message_passes_filters(msg, self.current_filters())

    # ------------------------------------------------------------ persistence

    def push(self) -> None:
        filters_payload = self.current_filters()
        self.relay.update_filters(filters_payload)
        self._schedule_save(filters_payload)

    def _save(self, payload: dict) -> None:
        try:
            self.config_store.patch({"ui": {"filters": payload}})
        except Exception:
            logging.exception("Не удалось сохранить фильтры в %s", self.config_store.path)

    def _schedule_save(self, payload: dict) -> None:
        if self._save_timer and self._save_timer.is_alive():
            self._save_timer.cancel()
        # Debounce disk writes while user types in filter fields.
        self._save_timer = threading.Timer(0.35, self._save, args=(payload.copy(),))
        self._save_timer.daemon = True
        self._save_timer.start()

    def stop(self) -> None:
        if self._save_timer and self._save_timer.is_alive():
            self._save_timer.cancel()

    # ---------------------------------------------------------- nickname list

    def _nick_row(self, name: str) -> ft.Container:
        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=12, vertical=4),
            content=ft.Row(
                controls=[
                    ft.Text(name, color=self.palette.text, size=13, expand=True, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        icon_size=16,
                        icon_color=self.palette.muted,
                        tooltip=f"Удалить {name}",
                        on_click=lambda e, n=name: self.remove_nick(n),
                        style=ft.ButtonStyle(padding=ft.Padding.all(6)),
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def refresh_nick_list(self) -> None:
        rows: list[ft.Control] = []
        for idx, name in enumerate(self.nick_list):
            if idx > 0:
                rows.append(divider(self.palette))
            rows.append(self._nick_row(name))
        if not rows:
            rows.append(empty_state("Список пуст", "Показываются все сообщения", self.palette))
        self.nick_list_view.controls = rows
        self.nick_count.value = nick_count_label(len(self.nick_list))
        safe_update(self.page)

    def add_nick(self, _=None) -> None:
        name = (self.nick_input.value or "").strip().lstrip("@")
        if not name:
            return
        if name.lower() in self.nick_list_lower:
            self.nick_input.value = ""
            show_snackbar(self.page, "Этот ник уже есть в списке", color="#FFD36A")
            safe_update(self.page)
            return
        self.nick_list.append(name)
        self.nick_list_lower.add(name.lower())
        self.nick_input.value = ""
        self.refresh_nick_list()
        self.push()

    def remove_nick(self, name: str) -> None:
        try:
            self.nick_list.remove(name)
        except ValueError:
            return
        self.nick_list_lower.discard(name.lower())
        self.refresh_nick_list()
        self.push()

    def reset(self, _=None) -> None:
        self.filter_name.value = ""
        self.only_mod.value = False
        self.only_owner.value = False
        self.only_vip.value = False
        self.only_sub.value = False
        self.hide_bots.value = False
        self.push()

    # ----------------------------------------------------------------- layout

    def build(self) -> ft.Container:
        search_section = section_block(
            "Поиск",
            [self.filter_name],
            hint="Совпадение по части ника, без учёта регистра.",
            palette=self.palette,
        )
        roles_section = section_block(
            "Роли",
            [
                role_row(self.only_owner, self.palette),
                role_row(self.only_mod, self.palette),
                role_row(self.only_vip, self.palette),
                role_row(self.only_sub, self.palette),
                role_row(self.hide_bots, self.palette),
                ft.Container(expand=1),
                ft.Container(
                    padding=ft.Padding.only(top=8),
                    content=ft.Row(
                        controls=[subtle_button("Сбросить поиск и роли", self.reset, palette=self.palette)],
                        alignment=ft.MainAxisAlignment.START,
                    ),
                ),
            ],
            expand=True,
            spacing=0,
            palette=self.palette,
        )
        nick_list_section = section_block(
            "Список ников",
            [
                ft.Row(
                    controls=[
                        self.nick_input,
                        action_button("Добавить", self.add_nick, palette=self.palette),
                    ],
                    spacing=8,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Text("Только ники из списка. Пустой список — все сообщения.", size=11, color=self.palette.muted),
                ft.Container(
                    bgcolor=self.palette.surface_alt,
                    border=ft.Border.all(1, self.palette.border),
                    border_radius=8,
                    padding=0,
                    expand=True,
                    clip_behavior=ft.ClipBehavior.HARD_EDGE,
                    content=self.nick_list_view,
                ),
            ],
            expand=True,
            aside=self.nick_count,
            palette=self.palette,
        )
        return ft.Container(
            expand=True,
            padding=16,
            content=ft.Row(
                expand=True,
                spacing=16,
                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                controls=[
                    ft.Column(expand=2, spacing=16, controls=[search_section, roles_section]),
                    ft.Column(expand=3, spacing=16, controls=[nick_list_section]),
                ],
            ),
        )

    def start(self) -> None:
        """Render the initial nickname list and push filters to the relay."""
        self.refresh_nick_list()
        self.push()
