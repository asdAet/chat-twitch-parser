import logging
import threading
from typing import Optional

from ..bus import MessageBus
from ..config import Settings
from .client import TwitchChatClient


class TwitchClientManager:
    """Manage background TwitchChatClient with restart capability."""

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus
        self._lock = threading.Lock()
        self._client: Optional[TwitchChatClient] = None
        self.current_settings: Optional[Settings] = None

    def restart(self, settings: Settings) -> None:
        with self._lock:
            self._stop_client_locked()
            self._start_client(settings)

    def shutdown(self) -> None:
        with self._lock:
            self._stop_client_locked()

    def _start_client(self, settings: Settings) -> None:
        stop_event = threading.Event()
        client = TwitchChatClient(settings, self.bus, stop_event)
        client.start()
        self._client = client
        self.current_settings = settings
        self.bus.publish(
            {"type": "status", "message": f"Подключение к #{settings.channel}...", "timestamp": None}
        )

    def _stop_client_locked(self) -> None:
        client = self._client
        self._client = None
        if not client:
            return
        client.stop()
        client.join(timeout=5)
        if client.is_alive():
            logging.warning("Twitch client did not stop within 5s")
