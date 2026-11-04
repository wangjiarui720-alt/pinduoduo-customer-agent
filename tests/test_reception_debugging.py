"""Startup configuration against injected mappings only; never opens a port."""
from dataclasses import FrozenInstanceError
import os
import sys
import unittest
from unittest.mock import patch

from core.reception_debugging import OwnedDebuggingConfig, configure_owned_debugging


class OwnedDebuggingStartupTests(unittest.TestCase):
    def test_explicit_loopback_configuration_has_exact_origin_endpoint_and_hidden_repr(self):
        environment = {"UNRELATED": "PRIVATE_TOKEN"}
        original_real_environment = dict(os.environ)
        config = configure_owned_debugging(23456, environment, argv=())
        self.assertEqual(environment, {"UNRELATED": "PRIVATE_TOKEN",
            "QTWEBENGINE_REMOTE_DEBUGGING": "127.0.0.1:23456",
            "QTWEBENGINE_CHROMIUM_FLAGS": "--remote-allow-origins=http://127.0.0.1:23456"})
        self.assertEqual(config.origin, "http://127.0.0.1:23456")
        self.assertEqual(config.exact_endpoint("PRIVATE_PAGE_ID"), "ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID")
        self.assertNotIn("PRIVATE_", repr(config))
        self.assertNotIn("23456", repr(config))
        self.assertNotIn("*", environment["QTWEBENGINE_CHROMIUM_FLAGS"])
        self.assertEqual(dict(os.environ), original_real_environment)
        with self.assertRaises(FrozenInstanceError):
            config.port = 12345

    def test_unrelated_existing_flags_and_process_arguments_are_preserved(self):
        flags = '--disable-gpu --log-level=2 --some-option="two words"'
        environment = {"QTWEBENGINE_CHROMIUM_FLAGS": flags}
        arguments = ["--disable-gpu", "--some-option=PRIVATE_VALUE"]
        before_arguments = arguments[:]
        config = configure_owned_debugging(1, environment, argv=arguments)
        self.assertEqual(environment["QTWEBENGINE_CHROMIUM_FLAGS"], flags + " --remote-allow-origins=http://127.0.0.1:1")
        self.assertEqual(arguments, before_arguments)
        self.assertEqual(config.port, 1)
        highest = configure_owned_debugging(65534, {}, argv=())
        self.assertEqual(highest.port, 65534)

    def test_any_inherited_remote_setting_is_refused_without_overwrite(self):
        for value in ("", "9222", "127.0.0.1:23456", "0.0.0.0:9222", "PRIVATE_SECRET_VALUE", None):
            environment = {"QTWEBENGINE_REMOTE_DEBUGGING": value, "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"}
            before = environment.copy()
            with self.assertRaisesRegex(ValueError, "^owned_debugging_environment_conflict$"):
                configure_owned_debugging(23456, environment, argv=())
            self.assertEqual(environment, before)
        environment = {}
        configure_owned_debugging(23456, environment, argv=())
        before = environment.copy()
        with self.assertRaisesRegex(ValueError, "^owned_debugging_environment_conflict$"):
            configure_owned_debugging(23456, environment, argv=())
        self.assertEqual(environment, before)

    def test_remote_flags_in_environment_or_argv_refuse_all_variants(self):
        forbidden = ("--remote-debugging-port=9222", "--remote-debugging-address=0.0.0.0",
            "--remote-debugging-pipe", "--remote-debugging", "--remote-allow-origins=*",
            "--remote-allow-origins=http://127.0.0.1:23456", '--remote-debugging-port="9222"',
            '"--REMOTE-DEBUGGING-PORT=9222"', "--remote-debugging-future-flag=PRIVATE_VALUE")
        for flag in forbidden:
            for location in ("environment", "arguments"):
                with self.subTest(flag=flag, location=location):
                    environment = {"QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu " + flag} if location == "environment" else {}
                    before = environment.copy()
                    args = () if location == "environment" else (flag,)
                    with self.assertRaisesRegex(ValueError, "^owned_debugging_environment_conflict$"):
                        configure_owned_debugging(23456, environment, argv=args)
                    self.assertEqual(environment, before)

    def test_default_argv_is_checked_without_changing_global_arguments(self):
        arguments = ["app.py", "--remote-debugging-port=PRIVATE_PORT"]
        with patch.object(sys, "argv", arguments):
            with self.assertRaisesRegex(ValueError, "^owned_debugging_environment_conflict$"):
                configure_owned_debugging(23456, {})
            self.assertEqual(sys.argv, arguments)
        with patch.object(sys, "argv", ["app.py", "--disable-gpu"]):
            environment = {}
            configure_owned_debugging(23456, environment)
            self.assertIn("QTWEBENGINE_REMOTE_DEBUGGING", environment)

    def test_ports_arguments_flags_and_endpoint_id_are_strict_and_errors_are_fixed(self):
        for port in (True, False, 0, -1, 65535, 65536, "23456", 23456.0, None):
            environment = {}
            with self.assertRaisesRegex(ValueError, "^owned_debugging_port_invalid$"):
                configure_owned_debugging(port, environment, argv=())
            self.assertEqual(environment, {})
        for value in (None, 123, "PRIVATE\nFLAGS", "PRIVATE\x00FLAGS"):
            environment = {"QTWEBENGINE_CHROMIUM_FLAGS": value}
            before = environment.copy()
            with self.assertRaisesRegex(ValueError, "^owned_debugging_flags_invalid$"):
                configure_owned_debugging(23456, environment, argv=())
            self.assertEqual(environment, before)
        for args in ("--disable-gpu", (1,), (True,)):
            with self.assertRaisesRegex(ValueError, "^owned_debugging_arguments_invalid$"):
                configure_owned_debugging(23456, {}, argv=args)
        with self.assertRaisesRegex(ValueError, "^owned_debugging_environment_invalid$"):
            configure_owned_debugging(23456, None, argv=())
        config = configure_owned_debugging(23456, {}, argv=())
        for value in ("", "../PRIVATE_PAGE", "PRIVATE_PAGE?token=PRIVATE_TOKEN", "PRIVATE PAGE", True, None):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_endpoint_invalid$"):
                config.exact_endpoint(value)

    def test_configuration_failure_rolls_back_and_never_echoes_mapping_exception(self):
        class RejectRemote(dict):
            def __setitem__(self, key, value):
                if key == "QTWEBENGINE_REMOTE_DEBUGGING":
                    raise RuntimeError("PRIVATE_EXCEPTION_SECRET")
                super().__setitem__(key, value)
        for initial in ({}, {"QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu", "UNRELATED": "PRIVATE"}):
            environment = RejectRemote(initial)
            with self.assertRaisesRegex(RuntimeError, "^owned_debugging_configuration_failed$") as caught:
                configure_owned_debugging(23456, environment, argv=())
            self.assertEqual(environment, initial)
            self.assertNotIn("PRIVATE", str(caught.exception))

    def test_direct_config_cannot_enable_nonloopback_or_wildcard_origin(self):
        for port, origin in ((True, "http://127.0.0.1:1"), (23456, "*"), (23456, "http://localhost:23456"),
                             (23456, "http://127.0.0.1:23457"), (23456, "http://0.0.0.0:23456")):
            with self.assertRaisesRegex(ValueError, "^owned_debugging_configuration_invalid$"):
                OwnedDebuggingConfig(port, origin)


if __name__ == "__main__":
    unittest.main()
