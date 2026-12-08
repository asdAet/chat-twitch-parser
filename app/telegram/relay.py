from __future__ import annotations

import logging
import queue
import threading

from ..bus import MessageBus
from ..filters import DEFAULT_FILTERS, passes_filters as message_passes_filters
from .manager import TelegramManager


class TelegramRelay(threading.Thread):
    """Subscribe to the Twitch chat bus and forward matching messages to Telegram."""

    def __init__(self, bus: MessageBus, tg_manager: TelegramManager) -> None:
        super().__init__(daemon=True)
        self.bus = bus
        self.tg_manager = tg_manager
        self._stop = threading.Event()
        self._queue = bus.subscribe()
        self._filters = dict(DEFAULT_FILTERS)

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if not isinstance(msg, dict) or msg.get("type") != "chat":
                continue
            try:
                if message_passes_filters(msg, self._filters):
                    self._relay_chat(msg)
            except Exception:
                logging.exception("Telegram relay failed to process a chat message")

    def stop(self) -> None:
        self._stop.set()
        self.bus.unsubscribe(self._queue)

    def update_filters(self, filters: dict) -> None:
        # Replace the snapshot atomically so the relay thread never sees a mixed update.
        self._filters = dict(filters or {})

    def _relay_chat(self, msg: dict) -> None:
        self.tg_manager.enqueue_message(msg)
