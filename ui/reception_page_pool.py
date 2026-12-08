"""Page pool policy: bound resident Chromium render processes.

普通客户机器（无独显 / 低显存）跑 9 家店时，每个 ``QWebEngineProfile`` 各占
一个 Chromium 渲染进程，显存/内存吃满后渲染进程崩溃（render_dead）。页面池
把「登录态」和「渲染壳」拆开：每店保留 ``QWebEngineProfile``（登录持久），
只保留少量 ``QWebEngineView`` 渲染壳，闲置的店挂起（销毁 view）、有消息/义务
时再唤醒。

本模块只放纯策略（不 import Qt，也不 import fleet），便于单测。真正的挂起/
恢复编排在 ``reception_fleet`` 里，通过本策略的 ``decide`` 拿到该挂起/唤醒的店。

安全约束（挂起前必须满足）：
- 店必须是 RUNNING 且已闲置足够久（``park_idle``），否则不碰。
- 正在收发/有义务/在途的店（``busy``）永不挂起。
- 挂起前必须先干净停掉来源（store_source 的 stop 确认），否则 ``_owned`` 返回
  None 会被 store_source 当作 SCOPE_CHANGED 打「接收未验证」标、锁店数分钟。
"""
from __future__ import annotations

import os


class PagePoolConfig:
    """Env-driven knobs. Default disabled until verified on real hardware."""

    def __init__(self, enabled, max_active, park_idle, probe_interval, probe_window):
        self.enabled = enabled
        self.max_active = max_active
        self.park_idle = park_idle
        self.probe_interval = probe_interval
        self.probe_window = probe_window

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        enabled = env.get("VUTIDE_PAGE_POOL", "0").strip().lower() not in {"0", "false", "no", "off", ""}
        max_active = _as_int(env.get("VUTIDE_PAGE_POOL_MAX_ACTIVE"), 3, minimum=1, maximum=16)
        park_idle = _as_float(env.get("VUTIDE_PAGE_POOL_PARK_IDLE"), 90.0, minimum=5.0)
        probe_interval = _as_float(env.get("VUTIDE_PAGE_POOL_PROBE"), 90.0, minimum=10.0)
        probe_window = _as_float(env.get("VUTIDE_PAGE_POOL_PROBE_WINDOW"), 25.0, minimum=5.0)
        return cls(enabled, max_active, park_idle, probe_interval, probe_window)


class PagePoolPolicy:
    """Decide which stores to park (suspend) and which to wake (resume).

    ``decide`` is pure: it reads the per-store snapshots and its own bookkeeping
    and returns two sets. The caller executes the actual suspend/resume and then
    reports the outcome via :meth:`note_parked` / :meth:`note_woken`.
    """

    def __init__(self, config: PagePoolConfig):
        self.config = config
        self._last_activity = {}   # sid -> clock (last busy/activity timestamp)
        self._parked = set()       # sid (view suspended)
        self._wake_due = {}        # sid -> clock (parked stores: next probe)

    # -- lifecycle bookkeeping (called by the orchestrator) -------------------
    def mark_activity(self, sid, now):
        self._last_activity[sid] = now

    def note_parked(self, sid, now):
        self._parked.add(sid)
        self._wake_due[sid] = now + self.config.probe_interval
        self._last_activity.pop(sid, None)

    def note_woken(self, sid, now):
        self._parked.discard(sid)
        self._wake_due.pop(sid, None)
        self._last_activity[sid] = now

    def forget(self, sid):
        self._parked.discard(sid)
        self._wake_due.pop(sid, None)
        self._last_activity.pop(sid, None)

    def parked(self, sid):
        return sid in self._parked

    # -- decision -------------------------------------------------------------
    def decide(self, now, stores):
        """``stores``: {sid: snapshot} where snapshot is a dict with keys
        ``loaded`` (view present), ``running`` (source active+ready),
        ``busy`` (in-flight work — never park), ``obligation_due`` (has an
        unreplied message — wake trigger). Returns ``(to_park, to_wake)``.
        """
        if not self.config.enabled:
            return set(), set()

        to_wake = set()
        for sid in list(self._wake_due):
            snap = stores.get(sid)
            if snap is None:
                continue
            if snap.get("obligation_due") or now >= self._wake_due[sid]:
                to_wake.add(sid)

        loaded = [sid for sid, s in stores.items() if s.get("loaded")]
        parkable = [sid for sid in loaded
                    if stores[sid].get("running") and not stores[sid].get("busy")
                    and sid not in to_wake]
        # Park the longest-idle first: oldest _last_activity (missing -> 0).
        parkable.sort(key=lambda sid: self._last_activity.get(sid, 0.0))

        # After waking, loaded count grows by parked stores not yet loaded.
        loaded_set = set(loaded)
        projected = len(loaded) + len(to_wake - loaded_set)
        to_park = set()
        for sid in parkable:
            idle = now - self._last_activity.get(sid, now)
            if idle >= self.config.park_idle or projected > self.config.max_active:
                to_park.add(sid)
                projected -= 1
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
