"""Cooperative cancellation for reception workers that own an asyncio loop."""
from __future__ import annotations

import asyncio
import threading

from PyQt6.QtCore import QThread


class CancellableReceptionThread(QThread):
    """Cancellation requests never terminate a thread or touch a browser page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_requested = threading.Event()
        self._task_lock = threading.Lock()
        self._loop = self._task = None

    @property
    def stop_requested(self):
        return self._stop_requested.is_set()

    def request_stop(self):
        """Cancel once, allowing an async client's finally block to finish."""
        with self._task_lock:
            if self._stop_requested.is_set():
                return
            self._stop_requested.set()
            loop, task = self._loop, self._task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The worker already closed its event loop.

    def run_async(self, coroutine_factory):
        """Call from run(); the factory and its coroutine stay on this worker."""
        async def execute():
            with self._task_lock:
                self._loop = asyncio.get_running_loop()
                self._task = asyncio.current_task()
            try:
                if self.stop_requested:
                    return None
                return await coroutine_factory()
            finally:
                with self._task_lock:
                    self._loop = self._task = None

        try:
            return asyncio.run(execute())
        except asyncio.CancelledError:
            return None
