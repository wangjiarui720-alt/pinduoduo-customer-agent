"""OrayIdd 虚拟显示检测：向日葵（Oray）用 SESSIONNAME=Console 而非 RDP，
单靠 RDP 判断会把远程虚拟显示误判成本地 GPU 渲染导致 render_dead。
这里的 _detect_oray_virtual_display 负责枚举 ROOT\DISPLAY 下的 OrayIdd 设备。"""
import sys
import types
import unittest
from unittest import mock


class _FakeRegistryKey:
    def __init__(self, children, values):
        self._children = list(children)
        self._values = dict(values)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install_fake_winreg(instances):
    """instances: dict {DISPLAY 实例名 -> DeviceDesc 字符串}。"""
    fake = types.SimpleNamespace()
    fake.HKEY_LOCAL_MACHINE = object()

    def open_key(_hkey, path):
        parts = path.replace("/", "\\").rstrip("\\").split("\\")
        if parts[-1] == "DISPLAY":
            return _FakeRegistryKey(list(instances), {})
        instance = parts[-1]
        return _FakeRegistryKey([], {"DeviceDesc": instances.get(instance, "")})

    def enum_key(key, index):
        if index < len(key._children):
            return key._children[index]
        raise OSError("no more keys")

    def query_value(key, name):
        return (key._values.get(name, ""), 1)

    fake.OpenKey = open_key
    fake.EnumKey = enum_key
    fake.QueryValueEx = query_value
    return fake


class OrayVirtualDisplayDetectionTests(unittest.TestCase):
    def _detect(self, instances):
        with mock.patch.dict(sys.modules, {"winreg": _install_fake_winreg(instances)}):
            from app import _detect_oray_virtual_display
            return _detect_oray_virtual_display()

    def test_orayidd_device_forces_software_rendering(self):
        self.assertTrue(self._detect({
            "0001": "@oem15.inf,%devicename%;OrayIddDriver Device",
        }))

    def test_orayidd_not_first_instance_is_still_found(self):
        self.assertTrue(self._detect({
            "0000": "@basicdisplay.inf,%msbddfallbackname%;Microsoft Basic Display Driver",
            "0001": "@oem15.inf,%devicename%;OrayIddDriver Device",
        }))

    def test_plain_display_without_orayidd_returns_false(self):
        self.assertFalse(self._detect({
            "0001": "@basicdisplay.inf,%msbddfallbackname%;Microsoft Basic Display Driver",
        }))

    def test_empty_display_enum_returns_false(self):
        self.assertFalse(self._detect({}))

    def test_open_key_failure_returns_false(self):
        # DISPLAY 路径打不开（OpenKey 抛 OSError）时静默返回 False，不阻断启动。
        fake = _install_fake_winreg({})
        original = fake.OpenKey

        def open_key(hkey, path):
            if path.replace("/", "\\").rstrip("\\").endswith("DISPLAY"):
                raise OSError("registry unavailable")
            return original(hkey, path)

        fake.OpenKey = open_key
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            from app import _detect_oray_virtual_display
            self.assertFalse(_detect_oray_virtual_display())


if __name__ == "__main__":
    unittest.main()
