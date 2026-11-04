"""低风险自动回复保护：同一店铺/客户短时间内防重复发送。"""
import time
import os
from threading import Lock


class ReplyFrequencyGuard:
    def __init__(self, interval_seconds: float = 8.0):
        self.interval_seconds = max(0.0, float(interval_seconds))
        self._last_sent = {}
        self._lock = Lock()

    def allow(self, shop_id: str, customer_uid: str, content: str = "") -> bool:
        key = (str(shop_id or ""), str(customer_uid or ""), str(content or "").strip())
        now = time.monotonic()
        with self._lock:
            previous = self._last_sent.get(key)
            if previous is not None and now - previous < self.interval_seconds:
                return False
            self._last_sent[key] = now
            if len(self._last_sent) > 2000:
                cutoff = now - self.interval_seconds * 2
                self._last_sent = {k: v for k, v in self._last_sent.items() if v >= cutoff}
            return True

    def clear(self) -> None:
        with self._lock:
            self._last_sent.clear()

    def forget(self, shop_id: str, customer_uid: str, content: str = "") -> None:
        """Remove a reservation when the send attempt did not commit.

        ``allow`` records before the network call to close the duplicate-click
        race.  A failed request must release that reservation, otherwise a
        later retry (or an unrelated test/session) is incorrectly suppressed.
        """
        key = (str(shop_id or ""), str(customer_uid or ""), str(content or "").strip())
        with self._lock:
            self._last_sent.pop(key, None)


try:
    _interval = float(os.getenv("PDD_REPLY_FREQUENCY_SECONDS", "8"))
except (TypeError, ValueError):
    _interval = 8.0
reply_frequency_guard = ReplyFrequencyGuard(_interval)
