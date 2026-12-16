"""Thread-safe Server-Sent Events (SSE) broker for live multi-browser synchronization."""

from __future__ import annotations

import json
import queue
import threading
from typing import Any


class SSEBroker:
    """In-process pub/sub fan-out for live EventSync dashboard and kiosk updates."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        sub_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.add(sub_queue)
        return sub_queue

    def unsubscribe(self, sub_queue: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.discard(sub_queue)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"event": event_type, "data": payload}
        with self._lock:
            subscribers = list(self._subscribers)

        dead: list[queue.Queue[dict[str, Any]]] = []
        for sub_queue in subscribers:
            try:
                sub_queue.put_nowait(message)
            except queue.Full:
                dead.append(sub_queue)

        if dead:
            with self._lock:
                for sub_queue in dead:
                    self._subscribers.discard(sub_queue)

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


def format_sse_message(event_name: str, payload: dict[str, Any]) -> str:
    """Serialize a dict payload as an SSE frame."""
    return f"event: {event_name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"
