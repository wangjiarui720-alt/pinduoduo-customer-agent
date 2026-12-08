"""Page pool policy: bound resident Chromium render processes.

普通客户机器（无独显 / 低显存）跑 11 家店时，每个 ``QWebEngineProfile`` 各占
一个 Chromium 渲染进程，显存/内存吃满后渲染进程崩溃（render_dead）。页面池
把「登录态」和「渲染壳」拆开：每店保留 ``QWebEngineProfile``（登录持久），
只保留少量 ``QWebEngineView`` 渲染壳，闲置的店挂起（销毁 view）、有消息/义务
时再唤醒。

本模块只放纯策略（不 import Qt，也不 import fleet），便于单测。真正的挂起/
恢复编排在 ``reception_fleet`` 里，通过本策略的 ``decide`` 拿到该挂起/唤醒的店。

策略要点（防抖、防抖振）：
- 只在店「闲置够久」才挂起；busy 的店永不挂起。
- 唤醒分两种：有义务（必须回，无视并发上限）与定期探活（尊重 max_active）。
- 探活是短窗口：醒来后 ``probe_window`` 内没发现活动就重新挂起，不会一直占着
  渲染进程；忙起来就转成常驻（``mark_activity`` 清掉探活窗口）。
"""
from __future__ import annotations

import os


class PagePoolConfig:
    """Env-driven knobs. Default enabled; explicit opt-out for rollback."""

    def __init__(self, enabled, max_active, park_idle, probe_interval, probe_window):
        self.enabled = enabled
        self.max_active = max_active
        self.park_idle = park_idle
        self.probe_interval = probe_interval
        self.probe_window = probe_window

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        # 默认开启：按 OneDesk WebViewPool 的池化思路，限制常驻渲染壳数量，
        # 低配机器（无独显/低显存）跑多店不再每店常驻一个渲染进程。显式设
        # 0/false/no/off/空 仍可关闭（真机验证或回退用）。
        enabled = env.get("VUTIDE_PAGE_POOL", "1").strip().lower() not in {"0", "false", "no", "off", ""}
        max_active = _as_int(env.get("VUTIDE_PAGE_POOL_MAX_ACTIVE"), 3, minimum=1, maximum=16)
        park_idle = _as_float(env.get("VUTIDE_PAGE_POOL_PARK_IDLE"), 300.0, minimum=10.0)
        probe_interval = _as_float(env.get("VUTIDE_PAGE_POOL_PROBE"), 300.0, minimum=10.0)
        probe_window = _as_float(env.get("VUTIDE_PAGE_POOL_PROBE_WINDOW"), 30.0, minimum=5.0)
        return cls(enabled, max_active, park_idle, probe_interval, probe_window)


class PagePoolPolicy:
    """Decide which stores to park (suspend) and which to wake (resume)."""

    def __init__(self, config: PagePoolConfig):
        self.config = config
        self._last_activity = {}   # sid -> clock (last busy/first-seen timestamp)
        self._parked = set()       # sid (view suspended)
        self._wake_due = {}        # sid -> clock (parked stores: next probe)
        self._probe_until = {}     # sid -> clock (woken store's probe window end)

    # -- lifecycle bookkeeping (called by the orchestrator) -------------------
    def mark_activity(self, sid, now):
        """A store became busy: it is active, leave probe mode, keep it loaded."""
        self._last_activity[sid] = now
        self._probe_until.pop(sid, None)

    def ensure_known(self, sid, now):
        """First observation of a running store: start its park_idle grace clock."""
        if sid not in self._last_activity and sid not in self._parked:
            self._last_activity[sid] = now

    def note_parked(self, sid, now):
        self._parked.add(sid)
        self._wake_due[sid] = now + self.config.probe_interval
        self._last_activity.pop(sid, None)
        self._probe_until.pop(sid, None)

    def note_woken(self, sid, now):
        self._parked.discard(sid)
        self._wake_due.pop(sid, None)
        self._last_activity[sid] = now
        self._probe_until[sid] = now + self.config.probe_window

    def forget(self, sid):
        self._parked.discard(sid)
        self._wake_due.pop(sid, None)
        self._last_activity.pop(sid, None)
        self._probe_until.pop(sid, None)

    def parked(self, sid):
        return sid in self._parked

    # -- decision -------------------------------------------------------------
    def decide(self, now, stores):
        """``stores``: {sid: {loaded, running, busy, obligation_due}}.

        Returns ``(to_park, to_wake)``. ``max_active`` bounds only the number of
        probe wakes per pass (never forces parking of a busy store).
        """
        if not self.config.enabled:
            return set(), set()

        to_wake, to_park = set(), set()
        loaded_count = sum(1 for s in stores.values() if s.get("loaded"))

        # Wake parked stores: obligations always, probe-due within the cap.
        for sid in list(self._wake_due):
            snap = stores.get(sid)
            if snap is None:
                continue
            if snap.get("obligation_due"):
                to_wake.add(sid)
                loaded_count += 1
            elif now >= self._wake_due[sid] and loaded_count < self.config.max_active:
                to_wake.add(sid)
                loaded_count += 1

        # Park loaded, non-busy stores.
        for sid, snap in stores.items():
            if not snap.get("loaded") or sid in to_wake:
                continue
            if snap.get("busy") or not snap.get("running"):
                continue
            if sid in self._probe_until:
                # Probe window elapsed with no activity: re-park quickly.
                if now >= self._probe_until[sid]:
                    to_park.add(sid)
            else:
                idle = now - self._last_activity.get(sid, 0.0)
                if idle >= self.config.park_idle:
                    to_park.add(sid)
        return to_park, to_wake


def _as_int(value, default, *, minimum, maximum):
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return min(maximum, max(minimum, parsed))


def _as_float(value, default, *, minimum):
    try:
        parsed = float(str(value).strip())
    except (TypeError, ValueError):
        return default
    if parsed != parsed or parsed in (float("inf"), float("-inf")):  # NaN/inf
        return default
    return max(minimum, parsed)
