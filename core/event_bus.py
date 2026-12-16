"""
Шина событий — плагины и ядро общаются только через неё.
"""
from typing import Callable, Dict, List
import threading


class _EventBus:
    def __init__(self):
        self._subs: Dict[str, List[Callable]] = {}
        self._lock = threading.Lock()

    def on(self, event: str, cb: Callable[[dict], None]):
        with self._lock:
            self._subs.setdefault(event, []).append(cb)

    def off(self, event: str, cb: Callable):
        with self._lock:
            lst = self._subs.get(event, [])
            if cb in lst:
                lst.remove(cb)

    def emit(self, event: str, **data):
        """Эмитит событие. Любой ключ в **data допустим, включая 'name'."""
        with self._lock:
            cbs = list(self._subs.get(event, []))
        for cb in cbs:
            try:
                cb(data)
            except Exception as e:
                from core.logger import log
                log.warn(f"event '{event}' handler failed: {e}")

    def clear(self, event: str = None):
        with self._lock:
            if event is None:
                self._subs.clear()
            else:
                self._subs.pop(event, None)


bus = _EventBus()