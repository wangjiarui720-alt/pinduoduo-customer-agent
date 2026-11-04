"""Pure offline cache candidates: no database, page, generator or sender."""
import copy
from dataclasses import FrozenInstanceError, replace
import json
import shutil
import unittest

from core.reception_ingress import OwnedIngressScope
from core.reception_cache_observer import (BoundedCacheObservationIndex, DIAGNOSTICS,
    ReadonlyCacheFrame, ScanProgress, normalize_cache_frame)


def scope(**changes):
    values = dict(platform="douyin", session_id="12345678123442348234123456789abc",
        shop_id="PRIVATE_SHOP", operator_id="PRIVATE_OPERATOR", document_epoch="PRIVATE_DOCUMENT",
        connection_epoch="local-cache-observer:1", page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace",
        session_exists=True, identity_verified=True, owned_page=True)
    values.update(changes)
    return OwnedIngressScope(**values)


def raw(*ids, conversation="PRIVATE_CONVERSATION"):
    ids = ids or ("PRIVATE_SERVER_1",)
    return {"schema_version": 1, "platform": "douyin", "source": "loaded_cache_current_model", "readonly": True,
        "status": "CACHE_READ", "cache_initialization_ready": True, "total_groups": 1,
        "groups": [{"conversation_id": conversation, "total_messages": len(ids),
            "messages": [{"observed_server_id": value, "conversation_id": conversation} for value in ids],
            "truncated": False}], "truncated": False, "diagnostics": [],
        "account_identity_verified": True, "binding_matches": True}


def raw_scan(*ids, empty=False, scan_changes=None, **changes):
    value = raw(*ids)
    value["schema_version"] = 2
    value["scan"] = dict(schema_version=1, persistent=True, pass_index=1, batch_index=1,
        groups_target=1, groups_started=1, groups_finished=1, messages_examined=1,
        pending_groups=0, finished=True, reset=True)
    value["scan"].update(scan_changes or {})
    if empty:
        value["groups"] = []
    if not value["scan"]["finished"]:
        value.update(status="CACHE_PARTIAL", truncated=True, diagnostics=["CACHE_SWEEP_IN_PROGRESS"])
    value.update(changes)
    return value


class CacheObservationCoreTests(unittest.TestCase):
    def frame(self, value=None, *, owned_scope=None, generation=1):
        return normalize_cache_frame(raw() if value is None else value,
                                     scope() if owned_scope is None else owned_scope, generation=generation)

    def test_valid_frame_is_immutable_id_only_with_unknown_business_facts_and_private_repr(self):
        original = raw()
        original["groups"][0]["messages"][0].update(text="PRIVATE_BODY", sender="PRIVATE_SENDER", type=1,
            isBot=False, history=False, customer_id="PRIVATE_CUSTOMER", map_key="PRIVATE_LOCAL_ID")
        frame = self.frame(original)
        self.assertTrue(frame.valid)
        self.assertIs(type(frame.valid), bool)
        self.assertEqual(frame.source, "loaded_cache_current_model")
        self.assertEqual((frame.total_groups, frame.sampled_groups, frame.sampled_messages), (1, 1, 1))
        record = frame.records[0]
        for key in ("role", "customer_id", "direction", "automation", "history"):
            self.assertIsNone(getattr(record, key))
        self.assertFalse(hasattr(record, "source_text"))
        self.assertFalse(record.can_schedule)
        self.assertFalse(frame.can_schedule)
        original["groups"][0]["messages"][0]["observed_server_id"] = "MUTATED_LATER"
        self.assertEqual(record.observed_server_id, "PRIVATE_SERVER_1")
        with self.assertRaises(FrozenInstanceError):
            record.can_schedule = True
        with self.assertRaises(FrozenInstanceError):
            frame.generation = 2
        self.assertNotIn("PRIVATE_", repr(frame) + repr(record))

    def test_scope_generation_and_account_proof_are_strict_and_raw_cannot_supply_missing_scope(self):
        for changes in ({"session_exists": False}, {"identity_verified": False}, {"owned_page": False},
                        {"shop_id": ""}, {"document_epoch": ""}, {"connection_epoch": ""},
                        {"page_url": "https://example.invalid/pc_seller_v2/main/workspace"}):
            with self.subTest(changes=changes):
                frame = self.frame(owned_scope=scope(**changes))
                self.assertFalse(frame.valid)
                self.assertTrue(frame.reason.startswith("SCOPE_"))
                self.assertEqual(frame.records, ())
        for generation in (True, False, 0, -1, "1", 2147483648):
            self.assertFalse(self.frame(generation=generation).valid)
        for key in ("account_identity_verified", "binding_matches", "cache_initialization_ready", "readonly"):
            for value in (False, 1, "true", None):
                with self.subTest(key=key, value=value):
                    frame = self.frame({**raw(), key: value})
                    self.assertFalse(frame.valid)
                    self.assertEqual(frame.records, ())

    def test_headers_counts_arrays_and_identifiers_reject_bool_coercion_and_fallback_keys(self):
        changes = ({"schema_version": True}, {"schema_version": "1"}, {"source": "Pigeon.Msg"},
                   {"platform": "pinduoduo"}, {"total_groups": True}, {"total_groups": 1000001},
                   {"groups": []}, {"groups": [raw()["groups"][0]] * 33}, {"truncated": 0},
                   {"status": "CACHE_PARTIAL"})
        for change in changes:
            self.assertFalse(self.frame({**raw(), **change}).valid)
        for key, value in (("total_messages", True), ("total_messages", 1000001), ("conversation_id", " "),
                           ("truncated", "false"), ("messages", raw()["groups"][0]["messages"] * 33)):
            value_raw = raw()
            value_raw["groups"][0][key] = value
            self.assertFalse(self.frame(value_raw).valid)
        for bad_id in (None, "", " ", "0", "unknown", 123, True, "x" * 257, "PRIVATE\nID"):
            value_raw = raw()
            value_raw["groups"][0]["messages"][0]["observed_server_id"] = bad_id
            value_raw["groups"][0]["messages"][0].update(map_key="VALID_BUT_LOCAL", identifier="VALID_BUT_NODE")
            self.assertFalse(self.frame(value_raw).valid)

    def test_only_fixed_diagnostics_can_pass_and_fatal_or_unknown_frames_remain_unverified(self):
        self.assertEqual(len(DIAGNOSTICS), 13)
        for codes in (["PRIVATE_ERROR_TEXT_URL"], [1], ["CACHE_SAMPLE_TRUNCATED"] * 17, "CACHE_READ_FAILED"):
            frame = self.frame({**raw(), "diagnostics": codes})
            self.assertFalse(frame.valid)
            self.assertEqual(frame.reason, "CACHE_FIELD_UNVERIFIED")
            self.assertNotIn("PRIVATE_", repr(frame))
        for code in ("OFFICIAL_WORKSPACE_REQUIRED", "CACHE_NOT_READY", "CACHE_MAP_UNAVAILABLE", "CACHE_READ_FAILED",
                     "CACHE_NO_CURRENT_MESSAGES", "CACHE_ACCOUNT_UNVERIFIED", "CACHE_CURSOR_UNVERIFIED"):
            frame = self.frame({**raw(), "diagnostics": [code]})
            self.assertFalse(frame.valid)
            self.assertEqual(frame.reason, code)
        frame = self.frame({**raw(), "diagnostics": ["CACHE_CONVERSATION_CONFLICT"]})
        self.assertEqual(frame.status, "CACHE_CONFLICT")
        self.assertFalse(frame.valid)

    def test_bounded_partial_valid_subset_is_cache_only_not_a_complete_history_baseline(self):
        value = raw()
        value.update(status="CACHE_PARTIAL", total_groups=21, truncated=True, diagnostics=["CACHE_SAMPLE_TRUNCATED"])
        value["groups"][0].update(total_messages=50, truncated=True)
        frame = self.frame(value)
        self.assertTrue(frame.valid)
        self.assertTrue(frame.truncated)
        index = BoundedCacheObservationIndex()
        summary = index.accept(frame).metadata()
        self.assertEqual((summary["total_groups"], summary["sampled_groups"], summary["sampled_messages"]), (21, 1, 1))
        self.assertEqual(summary["first_seen_cache_ids"], 1)
        self.assertEqual(summary["status"], "CACHE_PARTIAL")
        self.assertFalse(summary["can_schedule"])
        self.assertFalse(hasattr(frame, "baseline_complete"))
        self.assertFalse(hasattr(index, "baseline_complete"))

    def test_duplicates_in_a_frame_and_across_polls_are_never_counted_as_new_inbound(self):
        index = BoundedCacheObservationIndex()
        frame = self.frame(raw("PRIVATE_SERVER_1", "PRIVATE_SERVER_1"))
        self.assertTrue(frame.valid)
        self.assertEqual(frame.sampled_messages, 2)
        self.assertEqual(len(frame.records), 1)
        first = index.accept(frame).metadata()
        second = index.accept(frame).metadata()
        self.assertEqual((first["reason"], first["first_seen_cache_ids"], first["retained_ids"]), ("CACHE_OBSERVED", 1, 1))
        self.assertEqual((second["reason"], second["first_seen_cache_ids"], second["retained_ids"]), ("UNCHANGED_CACHE", 0, 1))
        self.assertEqual(index.retained_count, 1)
        self.assertNotIn("PRIVATE_", json.dumps(first) + repr(index.accept(frame)))

    def test_same_server_id_in_different_conversations_is_conflict_without_overwrite_or_partial_insertion(self):
        value = raw()
        value["total_groups"] = 2
        value["groups"].append(raw(conversation="PRIVATE_OTHER_CONVERSATION")["groups"][0])
        conflicted = self.frame(value)
        self.assertFalse(conflicted.valid)
        self.assertEqual(conflicted.status, "CACHE_CONFLICT")
        wrong_group = raw()
        wrong_group["groups"][0]["messages"][0]["conversation_id"] = "PRIVATE_OTHER_CONVERSATION"
        self.assertEqual(self.frame(wrong_group).status, "CACHE_CONFLICT")
        index = BoundedCacheObservationIndex()
        original = self.frame()
        index.accept(original)
        conflict = self.frame(raw("PRIVATE_SERVER_1", "PRIVATE_NEW_SERVER", conversation="PRIVATE_OTHER_CONVERSATION"))
        summary = index.accept(conflict).metadata()
        self.assertEqual(summary["status"], "CACHE_CONFLICT")
        self.assertEqual(summary["first_seen_cache_ids"], 0)
        self.assertEqual(index.retained_count, 1)
        self.assertEqual(index.accept(original).metadata()["reason"], "UNCHANGED_CACHE")

    def test_invalid_frame_does_not_change_old_cache_and_explicit_reset_clears_display_state(self):
        index = BoundedCacheObservationIndex()
        original = self.frame()
        index.accept(original)
        invalid = self.frame({**raw("PRIVATE_NEW_SERVER"), "binding_matches": False})
        self.assertFalse(invalid.valid)
        self.assertEqual(index.accept(invalid).metadata()["retained_ids"], 0)
        self.assertEqual(index.retained_count, 1)
        self.assertTrue(index.cache_initialized(scope().session_id))
        self.assertEqual(index.accept(original).metadata()["first_seen_cache_ids"], 0)
        index.reset(scope().session_id)
        self.assertEqual(index.retained_count, 0)
        self.assertFalse(index.cache_initialized(scope().session_id))
        index.accept(invalid)
        self.assertFalse(index.cache_initialized(scope().session_id))

    def test_scope_and_local_generation_changes_cannot_merge_or_restore_old_context(self):
        index = BoundedCacheObservationIndex()
        index.accept(self.frame())
        changed_scope = scope(shop_id="PRIVATE_DIFFERENT_SHOP")
        rejected = index.accept(self.frame(raw("PRIVATE_SERVER_2"), owned_scope=changed_scope)).metadata()
        self.assertEqual(rejected["reason"], "CACHE_SCOPE_CHANGED")
        self.assertEqual(index.retained_count, 1)
        new = self.frame(raw("PRIVATE_SERVER_2"), owned_scope=changed_scope, generation=2)
        self.assertEqual(index.accept(new).metadata()["first_seen_cache_ids"], 1)
        self.assertEqual(index.retained_count, 1)
        self.assertEqual(index.accept(self.frame()).metadata()["reason"], "CACHE_STALE_GENERATION")
        index.reset(scope().session_id, generation=3)
        self.assertEqual(index.accept(new).metadata()["reason"], "CACHE_STALE_GENERATION")
        self.assertEqual(index.retained_count, 0)
        accepted = self.frame(raw("PRIVATE_SERVER_2"), owned_scope=changed_scope, generation=3)
        self.assertEqual(index.accept(accepted).metadata()["first_seen_cache_ids"], 1)

    def test_global_ram_limits_and_metadata_do_not_leak_ids_or_recount_evicted_messages(self):
        index = BoundedCacheObservationIndex(max_records=2, max_scopes=2)
        frame = self.frame(raw("PRIVATE_A", "PRIVATE_B", "PRIVATE_C"))
        first, second = index.accept(frame).metadata(), index.accept(frame).metadata()
        self.assertEqual((first["retained_ids"], first["first_seen_cache_ids"]), (2, 2))
        self.assertTrue(first["index_saturated"])
        self.assertEqual(second["first_seen_cache_ids"], 0)
        self.assertTrue(second["index_saturated"])
        self.assertEqual(index.retained_count, 2)
        index.reset(scope().session_id)
        for sid in ("22345678123442348234123456789abc", "32345678123442348234123456789abc"):
            index.accept(self.frame(owned_scope=scope(session_id=sid)))
        overflow = index.accept(self.frame(owned_scope=scope(session_id="42345678123442348234123456789abc"))).metadata()
        self.assertTrue(overflow["index_saturated"])
        self.assertEqual(index.scope_count, 2)
        self.assertEqual(index.retained_count, 2)
        self.assertEqual(set(overflow), {"status", "reason", "total_groups", "sampled_groups", "sampled_messages",
            "retained_ids", "first_seen_cache_ids", "truncated", "index_saturated", "can_schedule"})
        self.assertNotIn("PRIVATE_", json.dumps(overflow))
        for options in ({"max_records": True}, {"max_records": 4097}, {"max_records": 0},
                        {"max_scopes": 17}, {"max_scopes": False}):
            with self.assertRaises(ValueError):
                BoundedCacheObservationIndex(**options)

    @unittest.skipUnless(shutil.which("node"), "Node required for offline real-reader composition")
    def test_actual_cache_js_fixture_normalizes_to_id_only_ram_observations(self):
        from tests.test_reception_douyin_cache_reader import DouyinCacheReaderTests
        value = DouyinCacheReaderTests().read()
        # These two booleans belong to the independent owned collector, not
        # the cache source. Here the account proof is a synthetic fixture.
        value.update(account_identity_verified=True, binding_matches=True)
        frame = self.frame(value)
        self.assertTrue(frame.valid)
        self.assertGreater(len(frame.records), 0)
        index = BoundedCacheObservationIndex()
        metadata = index.accept(frame).metadata()
        self.assertEqual(metadata["first_seen_cache_ids"], len(frame.records))
        self.assertEqual(metadata["sampled_groups"], len(value["groups"]))
        self.assertFalse(metadata["can_schedule"])
        self.assertEqual(index.accept(frame).metadata()["reason"], "UNCHANGED_CACHE")
        serialized = json.dumps(metadata)
        for record in frame.records:
            self.assertNotIn(record.observed_server_id, serialized)
            self.assertNotIn(record.conversation_id, serialized)

    def test_v2_scan_is_frozen_strict_metadata_and_v1_keeps_original_ten_keys(self):
        value = raw_scan()
        frame = self.frame(value)
        self.assertTrue(frame.valid)
        self.assertIs(type(frame.scan), ScanProgress)
        with self.assertRaises(FrozenInstanceError):
            frame.scan.finished = False
        value["scan"]["messages_examined"] = 999
        self.assertEqual(frame.scan.messages_examined, 1)
        metadata = BoundedCacheObservationIndex().accept(frame).metadata()
        self.assertEqual(len(metadata), 11)
        self.assertEqual(metadata["cache_scan"], frame.scan.metadata())
        self.assertEqual(len(BoundedCacheObservationIndex().accept(self.frame()).metadata()), 10)
        self.assertNotIn("PRIVATE_", json.dumps(metadata))
        self.assertFalse(metadata["can_schedule"])
        self.assertFalse(hasattr(frame, "baseline_complete"))

    def test_v2_scan_rejects_missing_extra_boolean_bounds_and_inconsistent_progress(self):
        mutations = ({"schema_version": True}, {"persistent": 1}, {"pass_index": 0},
            {"batch_index": 2147483648}, {"groups_target": True}, {"groups_target": 1000001},
            {"groups_started": 2}, {"groups_finished": 2}, {"messages_examined": True},
            {"messages_examined": 1000000000001}, {"pending_groups": 33}, {"pending_groups": 1},
            {"finished": 1}, {"reset": 0}, {"finished": False}, {"PRIVATE_BODY": "PRIVATE_BODY"})
        for mutation in mutations:
            value = raw_scan(scan_changes=mutation)
            frame = self.frame(value)
            with self.subTest(mutation=mutation):
                self.assertFalse(frame.valid)
                self.assertEqual(frame.reason, "CACHE_CURSOR_UNVERIFIED")
                self.assertIsNone(frame.scan)
                self.assertNotIn("cache_scan", BoundedCacheObservationIndex().accept(frame).metadata())
        for value in (raw_scan(scan=None), {key: value for key, value in raw_scan().items() if key != "scan"},
                      {**raw(), "scan": raw_scan()["scan"]}):
            self.assertFalse(self.frame(value).valid)

    def test_v2_unfinished_pass_requires_partial_sweep_but_batch_need_not_cover_target(self):
        value = raw_scan(scan_changes=dict(groups_target=21, groups_started=2, groups_finished=1,
            pending_groups=1, finished=False))
        value["total_groups"] = 22  # Current map count need not equal the initial scan quota.
        self.assertTrue(self.frame(value).valid)
        for changes in ({"status": "CACHE_READ", "truncated": False}, {"diagnostics": []}, {"truncated": False}):
            self.assertFalse(self.frame({**value, **changes}).valid)
        completed = raw_scan(scan_changes=dict(groups_target=21, groups_started=21, groups_finished=21),
                             total_groups=22)
        self.assertTrue(self.frame(completed).valid)
        completed.update(status="CACHE_PARTIAL", truncated=True, diagnostics=["CACHE_SAMPLE_TRUNCATED"])
        self.assertTrue(self.frame(completed).valid)
        self.assertFalse(self.frame({**raw(), "status": "CACHE_PARTIAL", "truncated": True,
            "diagnostics": ["CACHE_SWEEP_IN_PROGRESS"]}).valid)

    def test_v2_account_or_initialization_failure_precedes_missing_scan_diagnostic(self):
        # This is the real bridge's empty pre/post-account failure shape. It
        # deliberately has no scan because no trusted cursor read occurred.
        empty = {"schema_version": 2, "platform": "douyin", "source": "loaded_cache_current_model",
            "readonly": True, "status": "UNVERIFIED", "cache_initialization_ready": False,
            "total_groups": None, "groups": [], "truncated": False,
            "diagnostics": ["CACHE_ACCOUNT_UNVERIFIED"],
            "account_identity_verified": False, "binding_matches": False}
        frame = self.frame(empty)
        self.assertFalse(frame.valid)
        self.assertEqual(frame.reason, "CACHE_ACCOUNT_UNVERIFIED")
        self.assertIsNone(frame.scan)
        self.assertNotIn("cache_scan", BoundedCacheObservationIndex().accept(frame).metadata())
        empty.update(account_identity_verified=True, binding_matches=True, diagnostics=["CACHE_NOT_READY"])
        self.assertEqual(self.frame(empty).reason, "CACHE_NOT_READY")
        empty["cache_initialization_ready"] = True
        self.assertEqual(self.frame(empty).reason, "CACHE_CURSOR_UNVERIFIED")

    def test_v2_empty_progress_and_empty_completed_pass_never_initialize_messages_or_schedule(self):
        index = BoundedCacheObservationIndex()
        for value in (raw_scan(empty=True, scan_changes=dict(groups_target=21, groups_started=1,
                         groups_finished=0, pending_groups=1, messages_examined=0, finished=False)),
                      raw_scan(empty=True, scan_changes=dict(groups_target=0, groups_started=0,
                         groups_finished=0, messages_examined=0), total_groups=0)):
            frame = self.frame(value)
            self.assertTrue(frame.valid)
            self.assertEqual(frame.records, ())
            summary = index.accept(frame).metadata()
            self.assertEqual((summary["first_seen_cache_ids"], summary["retained_ids"], summary["sampled_messages"]),
                             (0, 0, 0))
            self.assertFalse(summary["can_schedule"])
            self.assertFalse(index.cache_initialized(scope().session_id))
            index.reset(scope().session_id)
        for key, bad in (("status", "UNVERIFIED"), ("binding_matches", False), ("account_identity_verified", False)):
            self.assertFalse(self.frame(raw_scan(empty=True, **{key: bad})).valid)
        self.assertFalse(self.frame({**raw(), "groups": []}).valid)

    def test_v2_batch_replay_is_idempotent_and_changed_or_regressing_progress_is_atomic(self):
        index = BoundedCacheObservationIndex()
        initial = raw_scan(scan_changes=dict(groups_target=3, groups_started=2, groups_finished=1,
            pending_groups=1, messages_examined=10, finished=False))
        first = self.frame(initial)
        self.assertEqual(index.accept(first).metadata()["first_seen_cache_ids"], 1)
        self.assertEqual(index.accept(first).metadata()["first_seen_cache_ids"], 0)
        second = raw_scan("PRIVATE_SECOND", scan_changes=dict(batch_index=2, reset=False, groups_target=3,
            groups_started=3, groups_finished=2, pending_groups=1, messages_examined=20, finished=False))
        self.assertEqual(index.accept(self.frame(second)).metadata()["retained_ids"], 2)
        invalid = [initial, {**second, "groups": raw("PRIVATE_CHANGED")["groups"]}]
        for updates in ({"messages_examined": 19}, {"groups_started": 2, "groups_finished": 1},
                        {"groups_target": 4}, {"pass_index": 0}, {"reset": True}):
            value = copy.deepcopy(second)
            value["scan"].update(batch_index=3, **updates)
            invalid.append(value)
        for value in invalid:
            with self.subTest(value=value["scan"]):
                summary = index.accept(self.frame(value)).metadata()
                self.assertEqual(summary["reason"], "CACHE_CURSOR_UNVERIFIED")
                self.assertEqual(summary["first_seen_cache_ids"], 0)
                self.assertEqual(index.retained_count, 2)
        self.assertEqual(index.accept(self.frame(second)).metadata()["retained_ids"], 2)

    def test_v2_pass_reset_generation_and_conflict_preserve_cache_only_boundaries(self):
        index = BoundedCacheObservationIndex()
        original = raw_scan()
        index.accept(self.frame(original))
        next_pass = raw_scan("PRIVATE_SECOND", scan_changes=dict(pass_index=2, batch_index=2, reset=False))
        self.assertEqual(index.accept(self.frame(next_pass)).metadata()["retained_ids"], 2)
        reset_pass = raw_scan("PRIVATE_THIRD", scan_changes=dict(pass_index=3, batch_index=3, reset=True))
        reset_frame = self.frame(reset_pass)
        self.assertEqual(index.accept(reset_frame).metadata()["retained_ids"], 1)
        self.assertEqual(index.accept(reset_frame).metadata()["first_seen_cache_ids"], 0)
        self.assertEqual(index.retained_count, 1)
        conflict = raw_scan("PRIVATE_THIRD", scan_changes=dict(pass_index=3, batch_index=4, reset=False))
        conflict["groups"] = raw("PRIVATE_THIRD", conversation="PRIVATE_OTHER_CONVERSATION")["groups"]
        self.assertEqual(index.accept(self.frame(conflict)).metadata()["status"], "CACHE_CONFLICT")
        self.assertEqual(index.retained_count, 1)
        # A new document/generation clears old scan watermarks as well as old IDs.
        later = self.frame(raw_scan("PRIVATE_NEW"), owned_scope=scope(document_epoch="PRIVATE_NEW_DOCUMENT"), generation=2)
        self.assertEqual(index.accept(later).metadata()["first_seen_cache_ids"], 1)
        self.assertEqual(index.accept(reset_frame).metadata()["reason"], "CACHE_STALE_GENERATION")
        index.reset(scope().session_id, generation=3)
        self.assertEqual(index.retained_count, 0)
        self.assertFalse(index.cache_initialized(scope().session_id))

    def test_v2_progress_replay_after_saturation_does_not_recount_or_evict_ids(self):
        index = BoundedCacheObservationIndex(max_records=1)
        frame = self.frame(raw_scan("PRIVATE_FIRST", "PRIVATE_SECOND"))
        first, replay = index.accept(frame).metadata(), index.accept(frame).metadata()
        self.assertEqual((first["first_seen_cache_ids"], replay["first_seen_cache_ids"]), (1, 0))
        self.assertTrue(replay["index_saturated"])
        self.assertEqual(replay["retained_ids"], 1)
        self.assertEqual(replay["cache_scan"], frame.scan.metadata())


if __name__ == "__main__":
    unittest.main()
