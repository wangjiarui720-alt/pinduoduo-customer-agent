"""The original Windows mutex is acquired once and before app imports."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core import application_instance as instance


class ApplicationInstanceTests(unittest.TestCase):
    def setUp(self):
        self.saved = instance._mutex_handle, instance._result
        instance._mutex_handle, instance._result = None, None

    def tearDown(self):
        instance._mutex_handle, instance._result = self.saved

    def windows_gate(self, handle, error):
        kernel = SimpleNamespace(CreateMutexW=Mock(return_value=handle))
        with patch.object(instance.os, "name", "nt"), \
                patch.object(instance.ctypes, "WinDLL", return_value=kernel, create=True), \
                patch.object(instance.ctypes, "set_last_error", create=True) as clear, \
                patch.object(instance.ctypes, "get_last_error", return_value=error, create=True):
            first = instance.ensure_single_instance()
            second = instance.ensure_single_instance()
        kernel.CreateMutexW.assert_called_once_with(None, False, "Global\\VutideCustomerAgentSingleInstance_v2")
        clear.assert_called_once_with(0)
        self.assertIs(first, second)
        return first

    def test_first_process_keeps_handle_and_is_idempotent(self):
        self.assertIs(self.windows_gate(1234, 0), True)
        self.assertEqual(instance._mutex_handle, 1234)

    def test_duplicate_process_remains_rejected(self):
        self.assertIs(self.windows_gate(1234, 183), False)

    def test_creation_unavailable_preserves_existing_app_behavior(self):
        self.assertIs(self.windows_gate(None, 5), True)

    def test_non_windows_never_loads_windows_library(self):
        with patch.object(instance.os, "name", "posix"), \
                patch.object(instance.ctypes, "WinDLL", create=True) as library:
            self.assertIs(instance.ensure_single_instance(), True)
            self.assertIs(instance.ensure_single_instance(), True)
        library.assert_not_called()


if __name__ == "__main__":
    unittest.main()
