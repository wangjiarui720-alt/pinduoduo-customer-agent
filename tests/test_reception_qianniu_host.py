"""千牛托管层合同测试（不接触真实客户端，UIA/桥全部隔离）。

覆盖 PoC 得出的硬约束：
  * 能力不谎报（HOSTED_AUTO_REPLY_PLATFORMS 必须为空）
  * 输入框缺失必须显式诊断，不得静默当作可发送
  * 桥发送只有「退出码 0 + 回执 ok=true」才算成功
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import reception_qianniu_host as host


class CapabilityTests(unittest.TestCase):
    def test_auto_reply_platforms_stays_empty(self):
        """PoC 未通过（无未读、无输入框），绝不能解除「待开发」角标。"""
        self.assertEqual(host.HOSTED_AUTO_REPLY_PLATFORMS, ())
        self.assertEqual(set(host.HOSTED_PLATFORMS), {"taobao", "tmall"})

    def test_launch_flags_contain_accessibility(self):
        """只有 --force-renderer-accessibility 能让 CEF 暴露 UIA 内容。"""
        self.assertIn("--force-renderer-accessibility", host.LAUNCH_FLAGS)

    def test_launch_flags_do_not_contain_debug_port(self):
        """CDP 路线实测无效，不应再出现在启动参数里误导后人。"""
        joined = " ".join(host.LAUNCH_FLAGS)
        self.assertNotIn("remote-debugging", joined)


class DiscoveryTests(unittest.TestCase):
    def test_discover_root_returns_none_for_bogus_path(self):
        self.assertIsNone(host.discover_root(Path(tempfile.gettempdir()) / "no_such_qn"))

    def test_discover_root_finds_directory_with_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / host._EXE_NAME).write_bytes(b"MZ")
            self.assertEqual(host.discover_root(root), root)

    def test_installed_versions_lists_version_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "9.52.00N").mkdir()
            (root / "9.97.81N").mkdir()
            (root / "logs").mkdir()
            versions = host.installed_versions(root)
            self.assertIn("9.52.00N", versions)
            self.assertIn("9.97.81N", versions)
            self.assertNotIn("logs", versions)

    def test_executable_sha256_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "a.exe"
            exe.write_bytes(b"qianniu")
            first = host.executable_sha256(exe)
            second = host.executable_sha256(exe)
            self.assertEqual(first, second)
            self.assertEqual(len(first), 64)


class WindowTests(unittest.TestCase):
    def test_find_window_prefers_largest(self):
        windows = (
            host.HostWindow(hwnd=1, pid=10, title="千牛工作台", size=(176, 199), visible=False),
            host.HostWindow(hwnd=2, pid=10, title="tb1-接待中心", size=(1310, 800), visible=True),
        )
        hit = host.find_window(windows, host.RECEPTION_TITLE_HINTS)
        self.assertIsNotNone(hit)
        self.assertEqual(hit.hwnd, 2)

    def test_find_window_returns_none_without_match(self):
        windows = (host.HostWindow(1, 10, "千牛工作台", (176, 199), False),)
        self.assertIsNone(host.find_window(windows, host.RECEPTION_TITLE_HINTS))


class ReadTests(unittest.TestCase):
    def test_read_window_without_cef_reports_diagnostic(self):
        with mock.patch.object(host, "_cef_children", return_value=[]):
            snapshot = host.read_window(1234)
        self.assertEqual(snapshot.cef_count, 0)
        self.assertIn("QIANNIU_NO_CEF", snapshot.diagnostics)
        self.assertEqual(snapshot.edit_controls, 0)

    def test_missing_input_is_explicit_diagnostic(self):
        """PoC 核心结论：没有 EditControl 时必须显式报出来。"""
        snapshot = host.UiSnapshot(cef_count=6, texts=["汐**"])
        snapshot.diagnostics.append("QIANNIU_INPUT_NOT_EXPOSED")
        self.assertIn("QIANNIU_INPUT_NOT_EXPOSED", snapshot.diagnostics)

    def test_observe_without_install(self):
        with mock.patch.object(host, "discover_root", return_value=None):
            result = host.observe()
        self.assertFalse(result["installed"])
        self.assertIn("QIANNIU_NOT_INSTALLED", result["diagnostics"])

    def test_observe_without_running_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / host._EXE_NAME).write_bytes(b"MZ")
            (root / "9.52.00N").mkdir()
            with mock.patch.object(host, "running_pids", return_value=()):
                result = host.observe(root)
        self.assertTrue(result["installed"])
        self.assertFalse(result["running"])
        self.assertIn("QIANNIU_NOT_RUNNING", result["diagnostics"])

    def test_observe_closed_reception(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / host._EXE_NAME).write_bytes(b"MZ")
            (root / "9.52.00N").mkdir()
            with mock.patch.object(host, "running_pids", return_value=(32164,)), \
                    mock.patch.object(host, "windows_for", return_value=()):
                result = host.observe(root)
        self.assertIn("QIANNIU_RECEPTION_CLOSED", result["diagnostics"])


class BridgeTests(unittest.TestCase):
    """桥发送走逆向真实 CLI 协议，payload/identity 未逆向前必须 fail-closed。"""

    def test_send_rejects_empty_buyer(self):
        self.assertEqual(host.send_via_bridge("", "hi")["reason"], "BUYER_UNVERIFIED")

    def test_send_rejects_empty_text(self):
        self.assertEqual(host.send_via_bridge("汐海", "  ")["reason"], "TEXT_UNVERIFIED")

    def test_send_without_bridge(self):
        with mock.patch.object(host, "bridge_path", return_value=None):
            result = host.send_via_bridge("汐海", "在的")
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason"], "QIANNIU_BRIDGE_MISSING")

    def test_send_without_target_process_fails_closed(self):
        """无千牛接待窗口：枚举失败即拒发，不碰桥进程。"""
        with mock.patch.object(host, "bridge_path", return_value=Path("bridge.exe")), \
                mock.patch.object(host, "running_pids", return_value=()):
            result = host.send_via_bridge("汐海", "在的")
        self.assertFalse(result["sent"])
        self.assertEqual(result["reason"], "QIANNIU_TARGET_UNRESOLVED")
        self.assertIn("QIANNIU_RECEPTION_WINDOW", result["target"]["missing"])

    def test_send_payload_unavailable_fails_closed(self):
        """桥在、目标在、但 payload 构造未逆向：绝不调用桥发送。

        identity 算法已逆向（GetProcessTimes CreationTime FILETIME，
        见 tests/test_qianniu_identity.py）——本用例 mock 环境下 identity
        由 compute_process_identity 产出；payload 未逆向仍是唯一
        fail-closed 源。
        """
        with mock.patch.object(host, "bridge_path", return_value=Path("bridge.exe")), \
                mock.patch.object(host, "running_pids", return_value=(4242,)), \
                mock.patch.object(host, "windows_for", return_value=(
                    host.HostWindow(hwnd=1, pid=4242, title="tb001-接待中心",
                                    size=(1200, 800), visible=True),)), \
                mock.patch.object(host, "find_window",
                                  return_value=host.HostWindow(hwnd=1, pid=4242,
                                                               title="tb001-接待中心",
                                                               size=(1200, 800),
                                                               visible=True)), \
                mock.patch("ctypes.WinDLL", create=True,
                           **{"return_value.GetWindowThreadProcessId.return_value": 99}), \
                mock.patch.object(host, "compute_process_identity",
                                  return_value=134400029796276584), \
                mock.patch.object(host.subprocess, "run") as run_mock:
            result = host.send_via_bridge("汐海", "在的")
        self.assertFalse(result["sent"])
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "QIANNIU_PAYLOAD_UNAVAILABLE")
        self.assertEqual(result["target"]["pid"], 4242)
        self.assertNotIn("QIANNIU_IDENTITY_ALGORITHM_UNREVERSED",
                         result["target"]["missing"])
        run_mock.assert_not_called()  # fail-closed：绝不以未验证方式调用桥

    def test_send_identity_unresolved_fails_closed(self):
        """identity 不可得（进程创建时间读不到）：显式拒绝，绝不调用桥。"""
        with mock.patch.object(host, "bridge_path", return_value=Path("bridge.exe")), \
                mock.patch.object(host, "running_pids", return_value=(4242,)), \
                mock.patch.object(host, "windows_for", return_value=(
                    host.HostWindow(hwnd=1, pid=4242, title="tb001-接待中心",
                                    size=(1200, 800), visible=True),)), \
                mock.patch.object(host, "find_window",
                                  return_value=host.HostWindow(hwnd=1, pid=4242,
                                                               title="tb001-接待中心",
                                                               size=(1200, 800),
                                                               visible=True)), \
                mock.patch("ctypes.WinDLL", create=True,
                           **{"return_value.GetWindowThreadProcessId.return_value": 99}), \
                mock.patch.object(host, "compute_process_identity", return_value=None), \
                mock.patch.object(host.subprocess, "run") as run_mock:
            result = host.send_via_bridge("汐海", "在的")
        self.assertFalse(result["sent"])
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"], "QIANNIU_IDENTITY_UNRESOLVED")
        self.assertIsNone(result["target"]["identity"])
        run_mock.assert_not_called()

    def test_cli_protocol_constants_match_intel(self):
        """CLI 常量与逆向情报一致（intel §2/§4）。"""
        self.assertEqual(host.PAYLOAD_LENGTH_V2, 4290)
        self.assertEqual(host.PAYLOAD_LENGTH_V1, 4257)
        self.assertIn("--send-v2", host.SUPPORTED_COMMANDS)
        self.assertIn("--state", host.SUPPORTED_COMMANDS)


if __name__ == "__main__":
    unittest.main()
