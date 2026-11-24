# -*- coding: utf-8 -*-
"""identity 算法（原版 sub_140015410 逆向破解）验证。

算法：GetProcessTimes 的 CreationTime FILETIME（64 位小端整数）；
GetProcessTimes/OpenProcess 失败 → None（fail-closed 兜底不变）。
真实进程（os.getpid 自身）上 identity 必须非零且与 win32 进程创建
时间一致；无权限/不存在进程返回 None。
"""
import ctypes
import os
import sys
import unittest
import ctypes.wintypes as wt

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")

from loguru import logger
logger.remove()

from core.reception_qianniu_host import compute_process_identity


def creation_filetime_via_win32(pid: int) -> int | None:
    """独立参照实现：直接走 GetProcessTimes，交叉验证算法口径。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        creation = wt.FILETIME()
        dummy = wt.FILETIME()
        ok = kernel32.GetProcessTimes(handle, ctypes.byref(creation),
                                      ctypes.byref(dummy),
                                      ctypes.byref(dummy), ctypes.byref(dummy))
        if not ok:
            return None
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


class QianniuIdentityTests(unittest.TestCase):
    def test_identity_of_own_process_is_nonzero(self):
        identity = compute_process_identity(os.getpid())
        self.assertIsNotNone(identity)
        self.assertGreater(identity, 0)

    def test_identity_matches_independent_implementation(self):
        pid = os.getpid()
        self.assertEqual(compute_process_identity(pid),
                         creation_filetime_via_win32(pid))

    def test_identity_stable_within_process_lifetime(self):
        pid = os.getpid()
        first = compute_process_identity(pid)
        second = compute_process_identity(pid)
        self.assertEqual(first, second)

    def test_identity_of_dead_process_returns_none(self):
        # 找一个几乎不可能存在的 pid（Windows pid 理论上限内）
        self.assertIsNone(compute_process_identity(4_000_000))

    def test_identity_rejects_invalid_input(self):
        self.assertIsNone(compute_process_identity(-1))

    def test_identity_is_process_creation_filetime(self):
        # 语义验证：identity ≈ 进程创建时间（最近 30 天内的 FILETIME 量级）
        import time
        identity = compute_process_identity(os.getpid())
        # FILETIME 是 1601-01-01 起 100ns；本进程创建时间必然在近期
        recent_low = (int(time.time()) - 30 * 86400) * 10_000_000 + 116444736000000000
        self.assertGreater(identity, recent_low)


if __name__ == "__main__":
    unittest.main()
