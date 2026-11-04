"""Real temporary registry/files, fake lifecycle callbacks; no Qt/accounts."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_lifecycle import ReceptionShopLifecycle


STOPPED = {"enabled": False, "pending": False, "in_flight": False,
           "unverified_dispatch": False, "stop_unverified": False, "source_stopped": True}


class ReceptionShopLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.registry = EmbeddedSessionRegistry(self.root / "runtime" / "embedded_sessions.json")
        self.a = self.registry.create("douyin", "synthetic-a")
        self.b = self.registry.create("pinduoduo", "synthetic-b")
        self.sid, self.other = self.a["session_id"], self.b["session_id"]
        self.base = Path(self.a["profile_dir"]).parent
        for item in (self.a, self.b):
            Path(item["profile_dir"]).mkdir(parents=True)
            Path(item["cache_dir"]).mkdir()
            (Path(item["profile_dir"]) / "synthetic.txt").write_text("synthetic-profile", "utf-8")
        self.events = []
        self.pause = Mock(side_effect=lambda sid: self.events.append(("pause", sid)))
        self.state = Mock(return_value=copy.deepcopy(STOPPED))
        self.close = Mock(side_effect=lambda sid: self.events.append(("close", sid)) or True)
        self.drafts = {self.sid: "a-draft", self.other: "b-draft"}
        self.current = self.other
        def clear(sid):
            self.events.append(("clear", sid))
            self.drafts.pop(sid, None)
            return True
        self.clear = Mock(side_effect=clear)
        self.lifecycle = self.make_lifecycle(archive=True)

    def make_lifecycle(self, *, archive):
        return ReceptionShopLifecycle(self.registry, pause_shop=self.pause,
            shutdown_state=self.state, close_browser=self.close, clear_local_state=self.clear,
            workspace_root=self.root,
            archive_root=self.root / "runtime" / "shop_archive" if archive else None)

    def test_default_construction_does_not_stop_delete_archive_or_open_anything(self):
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertTrue(self.base.exists())
        self.assertFalse((self.root / "runtime" / "shop_archive").exists())
        self.assertEqual(self.events, [])

    def test_only_target_is_stopped_closed_forgotten_and_archived_without_changing_other_page(self):
        other_before = self.registry.get(self.other)
        result = self.lifecycle.delete(self.sid)
        self.assertEqual((result["status"], result["deleted"]), ("DELETED", True))
        self.assertIsNone(self.registry.get(self.sid))
        self.assertEqual(self.registry.get(self.other), other_before)
        self.assertFalse(self.base.exists())
        archived = Path(result["archive_path"])
        self.assertTrue(archived.is_relative_to(self.root / "runtime" / "shop_archive"))
        self.assertEqual((archived / "storage" / "synthetic.txt").read_text("utf-8"), "synthetic-profile")
        self.assertTrue(Path(self.b["profile_dir"]).exists())
        self.assertEqual(self.events, [("pause", self.sid), ("close", self.sid), ("clear", self.sid)])
        self.assertEqual(self.current, self.other)
        self.assertEqual(self.drafts, {self.other: "b-draft"})
        self.assertFalse(result["can_send"])

    def test_any_missing_non_boolean_or_active_shutdown_proof_preserves_record_and_profile(self):
        for field in STOPPED:
            for mutation in ("missing", "active", "number"):
                with self.subTest(field=field, mutation=mutation):
                    state = copy.deepcopy(STOPPED)
                    if mutation == "missing":
                        state.pop(field)
                    elif mutation == "active":
                        state[field] = False if field == "source_stopped" else True
                    else:
                        state[field] = 1 if field == "source_stopped" else 0
                    self.state.return_value = state
                    result = self.lifecycle.delete(self.sid)
                    self.assertEqual(result["status"], "BLOCKED")
                    self.assertFalse(result["deleted"])
                    self.assertIsNotNone(self.registry.get(self.sid))
                    self.assertTrue(self.base.exists())
        self.close.assert_not_called()
        self.clear.assert_not_called()

    def test_observer_cleanup_pending_can_be_retried_without_automatic_deletion(self):
        self.state.return_value = {**STOPPED, "source_stopped": False}
        result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["reason"], "SOURCE_CLEANUP_PENDING")
        self.assertTrue(result["retryable"])
        self.state.return_value = copy.deepcopy(STOPPED)
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertEqual(self.lifecycle.delete(self.sid)["status"], "DELETED")

    def test_browser_must_be_fully_released_before_registry_or_profile_changes(self):
        self.close.side_effect = None
        self.close.return_value = False
        result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["reason"], "BROWSER_CLOSE_PENDING")
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertTrue(self.base.exists())
        self.clear.assert_not_called()

    def test_registry_commit_failure_restores_the_same_profile_without_recursive_delete(self):
        with patch.object(self.registry, "_write", side_effect=OSError("synthetic write failure")):
            result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["reason"], "ARCHIVE_OR_REGISTRY_COMMIT_FAILED")
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertEqual((self.base / "storage" / "synthetic.txt").read_text("utf-8"), "synthetic-profile")
        self.assertFalse(result["profile_archived"])
        self.clear.assert_not_called()

    def test_failed_rollback_reports_recovery_and_preserves_both_record_and_archived_profile(self):
        actual_replace = os.replace
        calls = []
        def replace(source, destination):
            calls.append((source, destination))
            if len(calls) > 1:
                raise OSError("synthetic rollback failure")
            return actual_replace(source, destination)
        with patch.object(self.registry, "_write", side_effect=OSError("synthetic registry failure")), \
                patch("core.reception_shop_lifecycle.os.replace", side_effect=replace):
            result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["status"], "RECOVERY_REQUIRED")
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertFalse(self.base.exists())
        self.assertEqual((Path(result["archive_path"]) / "storage" / "synthetic.txt").read_text("utf-8"),
                         "synthetic-profile")
        self.clear.assert_not_called()

    def test_compare_and_swap_refuses_changed_record_and_restores_archived_profile(self):
        original_remove = self.registry.remove
        def changed(sid, *, expected):
            self.registry.rename(sid, "changed-during-delete")
            return original_remove(sid, expected=expected)
        with patch.object(self.registry, "remove", side_effect=changed):
            result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(self.registry.get(self.sid)["display_name"], "changed-during-delete")
        self.assertTrue(self.base.exists())

    def test_identity_change_during_shutdown_cannot_delete_replacement_account(self):
        def close_and_rebind(sid):
            self.registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
                "shop_id": "official-shop", "user_id": "official-operator"})
            return True
        self.close.side_effect = close_and_rebind
        result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["reason"], "REGISTRY_REPLACED")
        self.assertIsNotNone(self.registry.get(self.sid))
        self.assertTrue(self.base.exists())

    def test_local_draft_cleanup_failure_is_explicit_and_retry_does_not_repeat_browser_close(self):
        self.clear.side_effect = RuntimeError("synthetic local cleanup failure")
        result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["status"], "DELETED_LOCAL_CLEANUP_PENDING")
        self.assertTrue(result["deleted"])
        self.assertIsNone(self.registry.get(self.sid))
        self.clear.side_effect = None
        self.clear.return_value = True
        retry = self.lifecycle.delete(self.sid)
        self.assertEqual(retry["status"], "DELETED")
        self.assertEqual(retry["archive_path"], result["archive_path"])
        self.close.assert_called_once_with(self.sid)

    def test_no_archive_option_forgets_registration_but_preserves_profile_directory(self):
        lifecycle = self.make_lifecycle(archive=False)
        result = lifecycle.delete(self.sid)
        self.assertEqual(result["status"], "DELETED")
        self.assertFalse(result["profile_archived"])
        self.assertTrue(self.base.exists())

    def test_nonexistent_profile_can_be_forgotten_without_creating_archive(self):
        extra = self.registry.create("douyin", "never-opened")
        result = self.lifecycle.delete(extra["session_id"])
        self.assertEqual(result["status"], "DELETED")
        self.assertFalse(result["profile_archived"])
        self.assertTrue(self.base.exists())

    def test_bad_session_ids_are_refused_before_callbacks_and_missing_session_is_idempotent(self):
        for bad in ("../", "", True, "A" * 32, "f" * 33):
            self.assertEqual(self.lifecycle.delete(bad)["reason"], "SESSION_UNVERIFIED")
        self.assertEqual(self.lifecycle.delete("f" * 32)["status"], "NOT_FOUND")
        self.pause.assert_not_called()

    def test_escaping_archive_root_and_profile_root_are_refused(self):
        with self.assertRaises(ValueError):
            ReceptionShopLifecycle(self.registry, pause_shop=self.pause, shutdown_state=self.state,
                close_browser=self.close, clear_local_state=self.clear, workspace_root=self.root,
                archive_root=self.root.parent / "outside-archive")
        with self.assertRaises(ValueError):
            ReceptionShopLifecycle(self.registry, pause_shop=self.pause, shutdown_state=self.state,
                close_browser=self.close, clear_local_state=self.clear, workspace_root=self.root / "other-workspace")

    def test_profile_symlink_or_windows_junction_is_refused_without_touching_target(self):
        extra = self.registry.create("douyin", "linked-profile")
        base = Path(extra["profile_dir"]).parent
        base.parent.mkdir(parents=True, exist_ok=True)
        target = self.root / "unrelated-preserve"
        target.mkdir()
        marker = target / "preserve.txt"
        marker.write_text("keep", "utf-8")
        try:
            os.symlink(target, base, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("test host cannot create symlinks")
        self.addCleanup(lambda: base.unlink(missing_ok=True))
        result = self.lifecycle.delete(extra["session_id"])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(marker.read_text("utf-8"), "keep")
        self.assertIsNotNone(self.registry.get(extra["session_id"]))
        self.pause.assert_not_called()

    def test_windows_reparse_directory_attribute_is_refused_without_following_target(self):
        actual_lstat = os.lstat
        def junction(path, *args, **kwargs):
            value = actual_lstat(path, *args, **kwargs)
            if Path(path) == self.base:
                return SimpleNamespace(st_mode=value.st_mode, st_file_attributes=0x400)
            return value
        with patch("core.reception_shop_lifecycle.os.lstat", side_effect=junction):
            result = self.lifecycle.delete(self.sid)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(self.base.exists())
        self.assertIsNotNone(self.registry.get(self.sid))
        self.pause.assert_not_called()

    def test_owner_thread_and_reentrant_delete_are_guarded(self):
        errors = []
        def foreign():
            try:
                self.lifecycle.delete(self.sid)
            except RuntimeError as exc:
                errors.append(str(exc))
        thread = threading.Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["shop_lifecycle_owner_thread_required"])
        nested = []
        self.pause.side_effect = lambda sid: nested.append(self.lifecycle.delete(sid))
        self.assertEqual(self.lifecycle.delete(self.sid)["status"], "DELETED")
        self.assertEqual(nested[0]["reason"], "DELETE_IN_PROGRESS")


class EmbeddedRegistryRemoveTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.directory.name) / "runtime" / "sessions.json")
        self.a, self.b = self.registry.create("douyin"), self.registry.create("pinduoduo")

    def test_remove_is_single_record_atomic_and_idempotent_without_file_cleanup(self):
        profile = Path(self.a["profile_dir"])
        profile.mkdir(parents=True)
        removed = self.registry.remove(self.a["session_id"], expected=self.a)
        self.assertEqual(removed, self.a)
        self.assertIsNone(self.registry.get(self.a["session_id"]))
        self.assertEqual(self.registry.get(self.b["session_id"]), self.b)
        self.assertTrue(profile.exists())
        self.assertIsNone(self.registry.remove(self.a["session_id"], expected=self.a))
        payload = json.loads(self.registry.path.read_text("utf-8"))
        self.assertEqual(set(payload["sessions"]), {self.b["session_id"]})

    def test_stale_snapshot_malformed_snapshot_and_invalid_id_never_remove(self):
        self.registry.rename(self.a["session_id"], "new-name")
        for sid, expected in ((self.a["session_id"], self.a), (self.a["session_id"], {}), ("../", self.a)):
            with self.subTest(sid=sid, expected=bool(expected)), self.assertRaises(ValueError):
                self.registry.remove(sid, expected=expected)
        self.assertIsNotNone(self.registry.get(self.a["session_id"]))

    def test_failed_write_keeps_original_registry_record(self):
        before = self.registry.path.read_bytes()
        with patch.object(self.registry, "_write", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                self.registry.remove(self.a["session_id"], expected=self.a)
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.registry.get(self.a["session_id"]), self.a)


if __name__ == "__main__":
    unittest.main()
