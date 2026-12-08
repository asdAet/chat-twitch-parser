import queue
import threading
from typing import Any, Set


class MessageBus:
    """Thread-safe pub/sub bus for chat messages."""

    def __init__(self, max_queue_size: int = 200) -> None:
        self._subscribers: Set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._max_queue_size = max_queue_size

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, message: Any) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(message)
            except queue.Full:
                # Drop oldest and retry to keep the stream flowing.
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(message)
                except queue.Full:
                    # If it is still full, skip this subscriber.
                    continue

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)
