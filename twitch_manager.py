import threading
from typing import Optional

from config import Settings
from message_bus import MessageBus
from twitch_client import TwitchChatClient


class TwitchClientManager:
    """Manage background TwitchChatClient with restart capability."""

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus
        self._lock = threading.Lock()
        self._client: Optional[TwitchChatClient] = None
        self._client_stop: Optional[threading.Event] = None
        self.current_settings: Optional[Settings] = None

    def start(self, settings: Settings) -> None:
        with self._lock:
            if self._client:
                return
            self._start_client(settings)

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
        self._client_stop = stop_event
        self.current_settings = settings
        self.bus.publish(
            {"type": "status", "message": f"Подключение к #{settings.channel}...", "timestamp": None}
        )

    def _stop_client_locked(self) -> None:
        if self._client_stop:
            self._client_stop.set()
        if self._client:
            self._client.join(timeout=3)
        self._client = None
        self._client_stop = None
