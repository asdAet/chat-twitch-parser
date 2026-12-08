"""Shared Telegram UI state and asynchronous operations.

Views own their controls; this controller owns cross-tab state (refreshers,
title-sync flag, debounced account saves) and runs blocking TelegramManager
calls on worker threads. Callbacks run on the worker thread, so views marshal
their own UI updates via page_ops.post_ui.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import flet as ft

from ...telegram.manager import TelegramManager


class TelegramUiController:
    def __init__(self, page: ft.Page, tg_manager: TelegramManager) -> None:
        self.page = page
        self.tg_manager = tg_manager
        self._refreshers: list[Callable[[], None]] = []
        self._title_sync_running = False
        self._save_timers: dict[str, threading.Timer] = {}
        self._save_timers_lock = threading.Lock()

    # ---------------------------------------------------------- cross-tab sync

    def register_refresher(self, refresher: Callable[[], None]) -> None:
        if refresher not in self._refreshers:
            self._refreshers.append(refresher)

    def refresh_all(self) -> None:
        for target in list(self._refreshers):
            try:
                target()
            except Exception:
                logging.exception("Не удалось обновить список аккаунтов")

    def sync_missing_titles(self) -> None:
        if self._title_sync_running:
            return
        self._title_sync_running = True

        def task() -> None:
            changed = False
            try:
                changed = self.tg_manager.refresh_missing_titles()
            except Exception:
                logging.exception("Не удалось обновить заголовки Telegram-аккаунтов")
                changed = False
            finally:
                self._title_sync_running = False
            if changed:
                self.refresh_all()

        threading.Thread(target=task, daemon=True).start()

    # ------------------------------------------------------------- operations

    def _run_async(
        self,
        work: Callable[[], None],
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        def task() -> None:
            try:
                work()
            except Exception as exc:
                if on_error is not None:
                    on_error(exc)
            else:
                if on_success is not None:
                    on_success()
            finally:
                if on_done is not None:
                    on_done()

        threading.Thread(target=task, daemon=True).start()

    def request_code(
        self,
        api_id: int,
        api_hash: str,
        phone: str,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._run_async(
            lambda: self.tg_manager.request_code(api_id, api_hash, phone),
            on_success=on_success,
            on_error=on_error,
            on_done=on_done,
        )

    def confirm_code(
        self,
        phone: str,
        code: str,
        password: str | None,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._run_async(
            lambda: self.tg_manager.confirm_code(phone, code, password),
            on_success=on_success,
            on_error=on_error,
            on_done=on_done,
        )

    def import_session(
        self,
        api_id: int,
        api_hash: str,
        phone: str,
        session_string: str,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._run_async(
            lambda: self.tg_manager.import_session_string(api_id, api_hash, phone, session_string),
            on_success=on_success,
            on_error=on_error,
            on_done=on_done,
        )

    def save_chat(
        self,
        phone: str,
        chat_id: str,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._run_async(
            lambda: self.tg_manager.update_chat(phone, chat_id),
            on_success=on_success,
            on_error=on_error,
            on_done=on_done,
        )

    def delete_account(
        self,
        phone: str,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        self._run_async(
            lambda: self.tg_manager.delete_account(phone, remove_session_file=True),
            on_success=on_success,
            on_error=on_error,
            on_done=on_done,
        )

    def set_bulk_send(
        self,
        value: bool,
        *,
        on_success: Callable[[], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        def work() -> None:
            for account in self.tg_manager.list_accounts():
                self.tg_manager.update_account(account.phone, send_enabled=value)

        self._run_async(work, on_success=on_success, on_error=on_error, on_done=on_done)

    # --------------------------------------------------- debounced card saves

    def schedule_account_save(
        self,
        phone: str,
        payload: dict,
        *,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        def save() -> None:
            with self._save_timers_lock:
                self._save_timers.pop(phone, None)
            try:
                self.tg_manager.update_account(phone=phone, **payload)
            except Exception as exc:
                logging.exception("Не удалось сохранить настройки аккаунта %s", phone)
                if on_error is not None:
                    on_error(exc)

        # Debounce per-account saves: every keystroke used to rewrite accounts.json.
        with self._save_timers_lock:
            timer = self._save_timers.pop(phone, None)
        if timer and timer.is_alive():
            timer.cancel()
        timer = threading.Timer(0.4, save)
        timer.daemon = True
        with self._save_timers_lock:
            self._save_timers[phone] = timer
        timer.start()

    def cancel_account_save(self, phone: str) -> None:
        with self._save_timers_lock:
            timer = self._save_timers.pop(phone, None)
        if timer and timer.is_alive():
            timer.cancel()
