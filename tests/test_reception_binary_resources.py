"""Only temporary files: no Node discovery, QProcess, browser or message."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import reception_binary_resources as resources

PACKAGED_DIRECTORY = resources.RESOURCE_DIRECTORY
PACKAGED_SHA256 = resources.RESOURCE_SHA256


class BinaryResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root / "PRIVATE_PACKAGE"
        self.directory.mkdir()
        self.node = self.root / "PRIVATE_EXPLICIT_NODE.exe"
        self.node.write_bytes(b"synthetic not executed")
        self.contents = {name: ("// checked synthetic " + name).encode() for name in resources.RESOURCE_NAMES}
        for name, raw in self.contents.items():
            (self.directory / name).write_bytes(raw)
        self.hashes = {name: hashlib.sha256(raw).hexdigest() for name, raw in self.contents.items()}
        self.addCleanup(patch.stopall)
        patch.object(resources, "RESOURCE_DIRECTORY", self.directory).start()
        patch.object(resources, "RESOURCE_SHA256", self.hashes).start()

    def prepare(self, node=None):
        return resources.prepare_binary_worker_command(self.node if node is None else node)

    def test_explicit_absolute_program_and_single_fixed_worker_argument(self):
        command = self.prepare()
        self.assertEqual(command.program, str(self.node))
        self.assertEqual(command.arguments, (str(self.directory / "reception_binary_worker.cjs"),))
        self.assertEqual(command.working_directory, str(self.directory))
        with self.assertRaises(AttributeError):
            command.arguments = ("--eval", "PRIVATE_CODE")

    def test_real_checked_in_resources_validate_without_starting_fake_node(self):
        with patch.object(resources, "RESOURCE_DIRECTORY", PACKAGED_DIRECTORY), \
             patch.object(resources, "RESOURCE_SHA256", PACKAGED_SHA256):
            command = self.prepare()
        self.assertEqual(command.arguments, (str(PACKAGED_DIRECTORY / "reception_binary_worker.cjs"),))
        self.assertEqual(command.metadata()["resource_count"], 3)

    def test_repr_and_metadata_never_include_private_paths_or_resource_values(self):
        command = self.prepare()
        metadata = command.metadata()
        self.assertEqual(set(metadata), {"schema_version", "source", "status", "node_path_explicit",
            "node_file_present", "resources_verified", "resource_count", "process_launched", "uses_shell",
            "can_schedule", "official_id_verified"})
        self.assertFalse(metadata["process_launched"] or metadata["uses_shell"] or metadata["can_schedule"])
        self.assertNotIn("PRIVATE", repr(command) + str(command) + json.dumps(metadata))
        metadata["resources_verified"] = False
        self.assertIs(command.metadata()["resources_verified"], True)

    def test_no_path_lookup_download_process_launch_or_environment_read(self):
        with patch("shutil.which", side_effect=AssertionError("PATH forbidden")), \
             patch("subprocess.Popen", side_effect=AssertionError("launch forbidden")), \
             patch("subprocess.run", side_effect=AssertionError("launch forbidden")), \
             patch.object(resources.os, "getenv", side_effect=AssertionError("environment forbidden")):
            command = self.prepare()
        self.assertEqual(len(command.arguments), 1)

    def test_relative_missing_directory_and_command_text_are_rejected_with_fixed_errors(self):
        values = (None, True, b"node.exe", "node", "./node.exe", "node --version", " ",
                  str(self.node) + "\n", self.root / "PRIVATE_MISSING.exe", self.directory)
        for value in values:
            with self.subTest(kind=type(value).__name__), self.assertRaises(ValueError) as raised:
                resources.prepare_binary_worker_command(value)
            self.assertNotIn("PRIVATE", str(raised.exception))
            self.assertTrue(str(raised.exception).startswith("binary_worker_node_"))

    def test_each_missing_or_modified_sibling_fails_without_fallback(self):
        for name in resources.RESOURCE_NAMES:
            with self.subTest(name=name):
                path = self.directory / name
                path.unlink()
                with self.assertRaisesRegex(ValueError, "^binary_worker_resources_unavailable$"):
                    self.prepare()
                path.write_bytes(self.contents[name] + b" modified")
                with self.assertRaisesRegex(ValueError, "^binary_worker_resource_unverified$"):
                    self.prepare()
                path.write_bytes(self.contents[name])

    def test_exact_manifest_names_and_hash_shape_are_required(self):
        for manifest in ({}, {**self.hashes, "PRIVATE_OTHER.cjs": "0"*64},
                         {**self.hashes, resources.RESOURCE_NAMES[0]: "INVALID"}):
            with self.subTest(entries=len(manifest)), patch.object(resources, "RESOURCE_SHA256", manifest):
                with self.assertRaisesRegex(ValueError, "^binary_worker_resource_manifest_unverified$"):
                    self.prepare()

    def test_resources_remain_relative_to_module_directory_not_current_working_directory(self):
        with patch.object(resources.Path, "cwd", side_effect=AssertionError("cwd discovery forbidden")):
            command = self.prepare()
        self.assertEqual(command.working_directory, str(self.directory))

    def test_resource_read_is_bounded_and_repreparing_detects_changed_bytes(self):
        self.prepare()
        path = self.directory / resources.RESOURCE_NAMES[0]
        path.write_bytes(b"x" * 33)
        with patch.object(resources, "MAX_RESOURCE_BYTES", 32):
            with self.assertRaisesRegex(ValueError, "^binary_worker_resource_unverified$"):
                self.prepare()


if __name__ == "__main__":
    unittest.main()
