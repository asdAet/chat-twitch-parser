"""MessageBus -> ChatView pump owned by the Flet event loop."""

from __future__ import annotations

import asyncio
import queue

import flet as ft

from ..bus import MessageBus
from .chat_view import ChatView
from .filters_view import FiltersView
from .page_ops import safe_update


class MessagePump:
    """Subscribe to the bus and apply batched messages to the chat view."""

    def __init__(
        self,
        page: ft.Page,
        bus: MessageBus,
        chat_view: ChatView,
        filters_view: FiltersView,
        *,
        max_batch_size: int = 250,
        queue_wait_timeout: float = 0.1,
    ) -> None:
        self.page = page
        self.bus = bus
        self.chat_view = chat_view
        self.filters_view = filters_view
        self.max_batch_size = max_batch_size
        self.queue_wait_timeout = queue_wait_timeout
        self._alive = False
        self._queue: queue.Queue | None = None
        self._task = None

    def start(self) -> None:
        self._alive = True
        self._queue = self.bus.subscribe()
        self._task = self.page.run_task(self._run)

    def stop(self) -> None:
        self._alive = False
        if self._task is not None:
            self._task.cancel()
            self._task = None
        if self._queue is not None:
            self.bus.unsubscribe(self._queue)
            self._queue = None

    async def _run(self) -> None:
        while self._alive:
            try:
                first_msg = await asyncio.to_thread(self._queue.get, True, self.queue_wait_timeout)
            except queue.Empty:
                continue

            batch: list[dict] = [first_msg]
            for _ in range(self.max_batch_size - 1):
                try:
                    batch.append(self._queue.get_nowait())
                except queue.Empty:
                    break

            needs_update = False
            for msg in batch:
                show_in_chat = msg.get("type") == "chat" and self.filters_view.passes(msg)
                if self.chat_view.handle_message(msg, show_in_chat):
                    needs_update = True
            if needs_update:
                safe_update(self.page)
                if self.chat_view.consume_chat_jump():
                    await self.chat_view.scroll_to_end()
            await asyncio.sleep(0)
