from __future__ import annotations

import queue
import threading
from typing import Optional

from telegram_manager import TelegramManager
from message_bus import MessageBus


class TelegramRelay(threading.Thread):
    """Subscribe to Twitch chat bus and forward to Telegram accounts."""

    def __init__(self, bus: MessageBus, tg_manager: TelegramManager) -> None:
        super().__init__(daemon=True)
        self.bus = bus
        self.tg_manager = tg_manager
        self._stop = threading.Event()
        self._queue = bus.subscribe()
        self._filters = {
            "name_query": "",
            "name_list": [],
            "only_owner": False,
            "only_mod": False,
            "only_vip": False,
            "only_sub": False,
            "hide_bots": False,
        }

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if msg.get("type") == "chat":
                if self._passes_filters(msg):
                    self._relay_chat(msg)

    def stop(self) -> None:
        self._stop.set()
        self.bus.unsubscribe(self._queue)

    def update_filters(self, filters: dict) -> None:
        self._filters.update(filters or {})

    def _relay_chat(self, msg: dict) -> None:
        self.tg_manager.enqueue_message(msg)

    def _passes_filters(self, msg: dict) -> bool:
        f = self._filters
        name_query = (f.get("name_query") or "").strip().lower()
        if name_query:
            display = (msg.get("display") or msg.get("user", "")).lower()
            if name_query not in display:
                return False
        names = [n.lower() for n in f.get("name_list") or []]
        if names:
            display = (msg.get("display") or msg.get("user", "")).lower()
            if display not in names:
                return False
        role_flags = []
        if f.get("only_owner"):
            role_flags.append(bool(msg.get("is_owner")))
        if f.get("only_mod"):
            role_flags.append(bool(msg.get("is_mod") or msg.get("is_owner")))
        if f.get("only_vip"):
            role_flags.append(bool(msg.get("is_vip")))
        if f.get("only_sub"):
            role_flags.append(bool(msg.get("is_sub")))
        if role_flags and not any(role_flags):
            return False
        if f.get("hide_bots"):
            uname = (msg.get("user") or "").lower()
            if "bot" in uname or uname.endswith("bot"):
                return False
        return True
