"""Pilot UI must not treat malformed receive status as a cleared warning."""
from types import SimpleNamespace
import unittest

from ui.native_reception import NativeReceptionUI


class PilotReceiveMetadataTests(unittest.TestCase):
    def test_only_boolean_status_or_omission_has_known_meaning(self):
        for value in (None, 0, 1, "false", [], {}):
            with self.subTest(value=value):
                host = SimpleNamespace(store_source=SimpleNamespace(
                    metadata=lambda sid: {"receive_result_unverified": value}))
                self.assertTrue(NativeReceptionUI._pilot_receive_unverified(host, "store"))

        for data, expected in (({}, False), ({"receive_result_unverified": False}, False),
                               ({"receive_result_unverified": True}, True)):
            with self.subTest(data=data):
                host = SimpleNamespace(store_source=SimpleNamespace(metadata=lambda sid: data))
                self.assertIs(NativeReceptionUI._pilot_receive_unverified(host, "store"), expected)


if __name__ == "__main__":
    unittest.main()
