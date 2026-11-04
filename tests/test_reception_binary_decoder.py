"""Actual Qt decoder, fake process transport; no account, socket or sender."""
import json
import copy
import os
import shutil
import time
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, QProcess, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest

from core.reception_binary_resources import BinaryWorkerCommand
from core.reception_cdp_ingress import CdpConnectionLease, CdpTransportEnvelope
from core.reception_ingress import OwnedIngressScope
from ui.reception_binary_decoder import OwnedBinaryCandidateDecoder, OUTPUT_LIMIT, checked_candidate


if QApplication.instance() is None:
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
APP = QApplication.instance() or QApplication([])
SID = "a933c20a-946b-49f4-aa91-075e66c3c0eb"


class FakeProcess(QObject):
    started = pyqtSignal()
    readyReadStandardOutput = pyqtSignal()
    readyReadStandardError = pyqtSignal()
    errorOccurred = pyqtSignal(object)
    finished = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.out = b""
        self.wires = []
        self.running = True
        self.terminates = self.kills = 0
        self.short_write = False

    def setProcessChannelMode(self, *_): pass
    def setWorkingDirectory(self, *_): pass
    def start(self, *args): self.command = args
    def write(self, raw):
        self.wires.append(json.loads(raw))
        return len(raw) - int(self.short_write)
    def readAllStandardOutput(self):
        raw, self.out = self.out, b""
        return raw
    def readAllStandardError(self): return b"PRIVATE_ERROR_CONTENT"
    def terminate(self): self.terminates += 1
    def kill(self): self.kills += 1
    def state(self):
        return QProcess.ProcessState.Running if self.running else QProcess.ProcessState.NotRunning
    def reply(self, raw):
        self.out = json.dumps(raw).encode("utf-8") + b"\n"
        self.readyReadStandardOutput.emit()
    def finish(self):
        self.running = False
        self.finished.emit()


def candidate():
    return {"client_message_id": "PRIVATE_CLIENT", "shop_id": "PRIVATE_SHOP", "sender_role": "1",
        "security_conversation_id": "PRIVATE_CONVERSATION", "security_biz_conversation_id": "PRIVATE_CONVERSATION",
        "wire_type": "text", "content": "PRIVATE_BUYER_BODY"}


def response(sequence=1, private=None):
    return {"schema_version": 1, "sequence": sequence, "status": "INSPECTED", "reason": "NONE",
        "private_payload": True, "metadata": {"schema_version": 1, "source": "onedesk_binary_candidate_metadata",
            "readonly": True, "values_redacted": True, "can_schedule": False, "official_id_verified": False,
            "candidate_present": private is not None, "status": "CANDIDATE_READ" if private is not None else "UNVERIFIED"},
        "private_candidate": private}


class BinaryDecoderTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.host = QObject()
        self.command_patch = patch("ui.reception_binary_decoder.prepare_binary_worker_command",
            return_value=BinaryWorkerCommand("PRIVATE_NODE", ("PRIVATE_WORKER",), "PRIVATE_DIRECTORY"))
        self.command_patch.start()
        self.decoder = OwnedBinaryCandidateDecoder(self.host, "PRIVATE_NODE", process_factory=FakeProcess,
            clock=lambda: self.now)
        self.process = self.decoder._process
        self.lease = CdpConnectionLease(1, "PRIVATE_OWNER", "PRIVATE_DOCUMENT", "PRIVATE_CONNECTION")
        self.scope = OwnedIngressScope(session_id=SID, shop_id="PRIVATE_SHOP", operator_id="PRIVATE_OPERATOR",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", document_epoch="PRIVATE_DOCUMENT",
            connection_epoch="PRIVATE_CONNECTION", session_exists=True, identity_verified=True, owned_page=True)
        self.frame = CdpTransportEnvelope("DIAGNOSTIC", "BINARY_UNVERIFIED", self.lease, 73, self.now,
            "binary", 2, 3, "", binary_payload=b"\x01\x02\x03")
        self.results = []

    def tearDown(self):
        self.decoder.dispose()
        self.process.finish()
        self.command_patch.stop()

    def submit(self, frame=None, scope=None, guard=None):
        return self.decoder.submit(frame or self.frame, scope or self.scope,
            guard=guard or (lambda: True), on_result=lambda *args: self.results.append(args))

    def test_readiness_is_fresh_detached_and_never_copies_diagnostics(self):
        with patch("ui.reception_binary_decoder.copy.deepcopy", side_effect=AssertionError("diagnostic copy")):
            self.assertEqual(self.decoder.readiness_metadata(),
                {"closed": False, "worker_ready": False, "counts": {"failures": 0}})
            self.process.started.emit()
            result = self.decoder.readiness_metadata()
            self.assertIs(result["worker_ready"], True)
            result["counts"]["failures"] = 99
            self.assertEqual(self.decoder.readiness_metadata()["counts"]["failures"], 0)
            self.process.errorOccurred.emit(object())
            result = self.decoder.readiness_metadata()
            self.assertIs(result["closed"], True)
            self.assertEqual(result["counts"]["failures"], 1)

    def test_original_frame_scope_and_core_sequence_survive_worker_local_sequence(self):
        self.process.started.emit()
        self.assertTrue(self.submit())
        self.assertEqual(self.process.wires[0]["sequence"], 1)
        self.process.reply(response(1, candidate()))
        self.assertEqual(len(self.results), 1)
        self.assertIs(self.results[0][0], self.frame)
        self.assertIs(self.results[0][1], self.scope)
        self.assertEqual(self.results[0][0].sequence, 73)
        self.assertEqual(self.results[0][2], candidate())
        self.assertEqual(self.decoder.capacity_available, 4)

    def test_unknown_frames_release_capacity_and_pump_next(self):
        self.process.started.emit()
        for seq in range(4):
            self.assertTrue(self.submit(replace(self.frame, sequence=100 + seq)))
        self.assertFalse(self.submit(replace(self.frame, sequence=104)))
        self.assertEqual(len(self.process.wires), 1)
        for seq in range(1, 5): self.process.reply(response(seq))
        self.assertEqual(len(self.process.wires), 4)
        self.assertEqual([x[0].sequence for x in self.results], [100, 101, 102, 103])
        self.assertTrue(all(x[2] is None for x in self.results))

    def test_scope_lease_text_or_bad_payload_never_enters_worker(self):
        for frame, scope in [(self.frame, replace(self.scope, connection_epoch="OTHER")),
            (replace(self.frame, opcode=True), self.scope), (replace(self.frame, opcode=1), self.scope),
            (replace(self.frame, payload_bytes=4), self.scope), (replace(self.frame, sequence=True), self.scope),
            (self.frame, replace(self.scope, identity_verified=False))]:
            self.assertFalse(self.submit(frame, scope))
        self.assertEqual(self.process.wires, [])

    def test_guard_io_crossing_original_deadline_rejects_before_write(self):
        self.process.started.emit()
        def guard():
            self.now = 18.0
            return True
        self.assertFalse(self.submit(guard=guard))
        self.assertEqual(self.process.wires, [])

    def test_guard_revocation_and_late_result_never_deliver(self):
        held = SimpleNamespace(valid=True)
        self.process.started.emit()
        self.assertTrue(self.submit(guard=lambda: held.valid))
        held.valid = False
        self.process.reply(response(1, candidate()))
        self.assertEqual(self.results, [])
        self.assertEqual(self.decoder.metadata()["counts"]["stale"], 1)
        self.assertTrue(self.submit())
        self.now = 18.0
        self.process.reply(response(2, candidate()))
        self.assertEqual(self.results, [])
        self.assertFalse(self.decoder.metadata()["closed"])
        self.assertEqual(self.decoder.metadata()["counts"]["stale"], 2)

    def test_callback_guard_io_crossing_deadline_is_rejected(self):
        self.process.started.emit()
        held = SimpleNamespace(slow=False)
        def guard():
            if held.slow: self.now = 18.0
            return True
        self.assertTrue(self.submit(guard=guard))
        held.slow = True
        self.process.reply(response(1, candidate()))
        self.assertEqual(self.results, [])

    def test_guard_disposing_during_submit_cannot_append_or_write(self):
        def guard():
            self.decoder.dispose()
            return True
        self.assertFalse(self.submit(guard=guard))
        self.assertEqual(self.decoder.metadata()["pending"], 0)
        self.assertEqual(self.process.wires, [])

    def test_guard_disposing_in_pump_cannot_write_or_restore_active_work(self):
        state = SimpleNamespace(retire=False)
        def guard():
            if state.retire: self.decoder.dispose()
            return True
        self.assertTrue(self.submit(guard=guard))
        state.retire = True
        self.process.started.emit()
        self.assertEqual(self.decoder.metadata()["pending"], 0)
        self.assertEqual(self.process.wires, [])

    def test_guard_disposing_at_result_cannot_deliver_candidate(self):
        self.process.started.emit()
        state = SimpleNamespace(retire=False)
        def guard():
            if state.retire: self.decoder.dispose()
            return True
        self.assertTrue(self.submit(guard=guard))
        state.retire = True
        self.process.reply(response(1, candidate()))
        self.assertEqual(self.results, [])
        self.assertTrue(self.decoder.metadata()["closed"])
        self.assertEqual(self.decoder.metadata()["pending"], 0)

    def test_bad_sequence_and_invalid_candidate_fail_closed(self):
        self.process.started.emit()
        self.assertTrue(self.submit())
        failures = []
        self.decoder.failure.connect(failures.append)
        self.process.reply(response(2, candidate()))
        self.assertEqual(failures, ["WORKER_OUTPUT_INVALID"])
        self.assertEqual(self.results, [])
        with self.assertRaisesRegex(ValueError, "binary_candidate_unverified"):
            checked_candidate({**candidate(), "message_id": "PRIVATE_FAKE_OFFICIAL"})
        with self.assertRaisesRegex(ValueError, "binary_candidate_unverified"):
            checked_candidate({**candidate(), "client_message_id": "PRIVATE CLIENT"})
        with self.assertRaisesRegex(ValueError, "binary_candidate_unverified"):
            checked_candidate({**candidate(), "content": "字" * 6000})

    def test_startup_timeout_retires_worker(self):
        self.now = 15.0
        self.decoder.tick()
        self.assertEqual(self.decoder.metadata()["reason"], "WORKER_TIMEOUT")
        self.assertEqual(self.process.terminates, 1)
        self.assertEqual(self.results, [])

    def test_unterminated_output_is_bounded(self):
        self.process.started.emit()
        self.submit()
        self.process.out = b"x" * (OUTPUT_LIMIT + 1)
        self.process.readyReadStandardOutput.emit()
        self.assertEqual(self.decoder.metadata()["reason"], "WORKER_OUTPUT_INVALID")
        self.assertEqual(self.results, [])

    def test_partial_write_cannot_continue_a_corrupted_worker_stream(self):
        self.process.started.emit()
        self.process.short_write = True
        self.submit()
        self.assertEqual(self.decoder.metadata()["reason"], "WORKER_WRITE_FAILED")
        self.process.reply(response(1, candidate()))
        self.assertEqual(self.results, [])

    def test_extra_root_and_conflicting_metadata_reject(self):
        for change in ({"extra": "PRIVATE_UNEXPECTED"}, {"private_candidate": {**candidate(), "extra": "PRIVATE"}},
                {"metadata": {}}):
            decoder = OwnedBinaryCandidateDecoder(self.host, "PRIVATE_NODE", process_factory=FakeProcess,
                clock=lambda: self.now)
            process = decoder._process
            try:
                process.started.emit()
                decoder.submit(self.frame, self.scope, guard=lambda: True,
                    on_result=lambda *args: self.results.append(args))
                process.reply({**response(1, candidate()), **change})
                self.assertEqual(decoder.metadata()["reason"], "WORKER_OUTPUT_INVALID")
                self.assertEqual(self.results, [])
            finally:
                decoder.dispose()
                process.finish()

    def test_shutdown_releases_private_work_and_waits_for_process_ack(self):
        self.process.started.emit()
        self.assertTrue(self.submit())
        self.assertFalse(self.decoder.dispose())
        self.assertFalse(self.decoder.is_finished)
        self.assertEqual(self.decoder.capacity_available, 0)
        self.assertEqual(self.decoder.metadata()["pending"], 0)
        self.process.reply(response(1, candidate()))
        self.assertEqual(self.results, [])
        self.decoder._kill_if_running()
        self.assertEqual(self.process.kills, 1)
        self.process.finish()
        self.assertTrue(self.decoder.dispose())

    def test_metadata_repr_and_stderr_do_not_expose_private_data(self):
        self.process.started.emit()
        self.submit()
        self.process.reply(response(1, candidate()))
        self.process.readyReadStandardError.emit()
        text = json.dumps(self.decoder.metadata()) + repr(self.decoder)
        self.assertNotIn("PRIVATE", text)
        self.assertFalse(self.decoder.metadata()["can_schedule"])
        self.assertFalse(self.decoder.metadata()["official_id_verified"])

    def test_public_parser_diagnostics_are_fixed_bounded_counters_not_raw_metadata(self):
        self.process.started.emit()
        self.submit()
        raw = response()
        raw["metadata"].update(diagnostics=["METADATA_UNVERIFIED", "PRIVATE_ERROR_BODY"],
            metadata={"diagnostics": ["SCHEMA_PATH_NOT_FOUND", {"PRIVATE_ID": "PRIVATE_BODY"}]},
            format={"PRIVATE_EXTRA": "PRIVATE_BODY", "known_paths": [
                {"path": "8/6/500/5", "levels": [
                    {"field_number": n, "found_count": int(i < 2), "parse_status": status}
                    for i, (n, status) in enumerate(zip((8, 6, 500, 5),
                        ("MATCHED", "MATCHED", "FIELD_NOT_FOUND", "NOT_ATTEMPTED")))]},
                {"path": "PRIVATE_OTHER_PATH", "levels": []}]})
        self.process.reply(raw)
        self.assertEqual(len(self.results), 1)
        diag = self.decoder.metadata()["diagnostics"]
        self.assertEqual(diag["candidate_diagnostics"]["METADATA_UNVERIFIED"], 1)
        self.assertEqual(diag["candidate_diagnostics"]["OTHER"], 1)
        self.assertEqual(diag["layout_diagnostics"]["SCHEMA_PATH_NOT_FOUND"], 1)
        self.assertEqual(diag["layout_diagnostics"]["OTHER"], 1)
        self.assertEqual(diag["known_paths_progress"][0]["max_matched_prefix"], 2)
        self.assertEqual(diag["known_paths_progress"][0]["levels"][2]["statuses"]["FIELD_NOT_FOUND"], 1)
        self.assertEqual(diag["counts"]["path_shape_unverified"], 1)
        self.assertNotIn("PRIVATE", json.dumps(self.decoder.metadata()))
        # Returned diagnostic dictionaries cannot mutate the persistent counters.
        diag["candidate_diagnostics"]["OTHER"] = -1
        self.assertEqual(self.decoder.metadata()["diagnostics"]["candidate_diagnostics"]["OTHER"], 1)
        self.decoder._diagnostics["candidate_diagnostics"]["OTHER"] = 999999999
        self.decoder._worker_metadata({"diagnostics": ["PRIVATE"] * 100})
        self.assertEqual(self.decoder.metadata()["diagnostics"]["candidate_diagnostics"]["OTHER"], 1000000000)

    @staticmethod
    def missing_metadata_response(sequence=1, entries=6):
        raw = response(sequence)
        keys = ("s:client_message_id", "shop_id", "sender_role", "security_conversation_id", "security_biz_conversation_id")
        raw["metadata"].update(diagnostics=["REQUIRED_METADATA_MISSING"], metadata={
            "status": "METADATA_READ", "PRIVATE_VALUE": "PRIVATE_BODY", "paths": [
                {"path": path, "found": index == 0, "known_key_presence": {
                    **dict.fromkeys(keys, index == 0), "PRIVATE_KEY": "PRIVATE_ID", "sender": False},
                 "content_nonempty": True if index == 0 else None,
                 "metadata_entries": entries if index == 0 else 0, "unknown_metadata_key_count": 1 if index == 0 else 0,
                 "metadata_duplicate_keys": False, "PRIVATE_EXTRA": "PRIVATE_BODY"}
                for index, path in enumerate(("8/6/500/5", "6/2041/1/2"))]})
        return raw

    def test_required_metadata_samples_preserve_only_fixed_presence_and_return_detached_copies(self):
        self.process.started.emit()
        self.assertTrue(self.submit())
        raw = self.missing_metadata_response()
        self.process.reply(raw)
        self.assertEqual(self.results, [(self.frame, self.scope, None)])
        self.assertEqual(self.decoder.metadata()["counts"]["unknown"], 1)
        metadata = self.decoder.metadata()
        sample = metadata["diagnostics"]["required_metadata_samples"][0]
        self.assertEqual(sample["paths"][0]["metadata_entries"], 6)
        self.assertTrue(sample["paths"][0]["known_key_presence"]["shop_id"])
        self.assertFalse(sample["paths"][1]["found"])
        self.assertEqual(len(sample["paths"][0]["known_key_presence"]), 5)
        self.assertNotIn("type", sample["paths"][0]["known_key_presence"])
        self.assertNotIn("PRIVATE", json.dumps(metadata))
        sample["paths"][0]["known_key_presence"]["shop_id"] = False
        raw["metadata"]["metadata"]["paths"][0]["metadata_entries"] = 99
        fresh = self.decoder.metadata()["diagnostics"]["required_metadata_samples"][0]
        self.assertTrue(fresh["paths"][0]["known_key_presence"]["shop_id"])
        self.assertEqual(fresh["paths"][0]["metadata_entries"], 6)
        self.assertEqual(self.decoder.metadata()["diagnostics"]["candidate_diagnostics"]["REQUIRED_METADATA_MISSING"], 1)

    def test_required_metadata_samples_keep_first_eight_and_count_dropped_without_affecting_delivery(self):
        self.process.started.emit()
        for sequence in range(1, 11):
            self.assertTrue(self.submit(replace(self.frame, sequence=sequence)))
            self.process.reply(self.missing_metadata_response(sequence, sequence))
        diag = self.decoder.metadata()["diagnostics"]
        self.assertEqual([s["paths"][0]["metadata_entries"] for s in diag["required_metadata_samples"]], list(range(1, 9)))
        self.assertEqual(diag["counts"]["required_metadata_samples_dropped"], 2)
        self.assertEqual(diag["counts"]["required_metadata_samples_invalid"], 0)
        self.assertEqual(len(self.results), 10)
        self.assertTrue(all(row[2] is None for row in self.results))
        self.assertEqual(self.decoder.metadata()["counts"]["unknown"], 10)
        self.decoder.dispose()
        self.assertEqual(self.decoder.metadata()["diagnostics"]["required_metadata_samples"], diag["required_metadata_samples"])

    def test_required_metadata_invalid_fields_are_counted_without_leaking_or_retiring(self):
        mutations = (
            lambda row: row.update(path="PRIVATE_PATH"),
            lambda row: row.update(found=1),
            lambda row: row["known_key_presence"].update(shop_id=1),
            lambda row: row.update(content_nonempty="PRIVATE_BODY"),
            lambda row: row.update(metadata_entries=True),
            lambda row: row.update(unknown_metadata_key_count=129),
            lambda row: row.update(metadata_duplicate_keys=0),
        )
        self.process.started.emit()
        for sequence, mutation in enumerate(mutations, 1):
            self.assertTrue(self.submit(replace(self.frame, sequence=sequence)))
            raw = self.missing_metadata_response(sequence)
            mutation(raw["metadata"]["metadata"]["paths"][0])
            self.process.reply(raw)
        diag = self.decoder.metadata()["diagnostics"]
        self.assertEqual(diag["required_metadata_samples"], [])
        self.assertEqual(diag["counts"]["required_metadata_samples_invalid"], len(mutations))
        self.assertEqual(len(self.results), len(mutations))
        self.assertFalse(self.decoder.metadata()["closed"])
        self.assertNotIn("PRIVATE", json.dumps(self.decoder.metadata()))
        # A different or mixed reason is not a missing-fields observation.
        for reasons in (["METADATA_UNVERIFIED"], ["REQUIRED_METADATA_MISSING", "OTHER"], "REQUIRED_METADATA_MISSING"):
            raw = copy.deepcopy(self.missing_metadata_response()["metadata"])
            raw["diagnostics"] = reasons
            self.decoder._worker_metadata(raw)
        self.assertEqual(self.decoder.metadata()["diagnostics"]["required_metadata_samples"], [])
        self.assertEqual(self.decoder.metadata()["diagnostics"]["counts"]["required_metadata_samples_invalid"], len(mutations))

    def test_complete_expired_stdout_is_consumed_and_fresh_queue_continues(self):
        self.process.started.emit()
        expired = []
        def submit(frame):
            return self.decoder.submit(frame, self.scope, guard=lambda: True,
                on_result=lambda *args: self.results.append(args),
                on_expired=lambda frame, scope: expired.append((frame, scope)))
        self.assertTrue(submit(self.frame))
        self.assertTrue(submit(replace(self.frame, sequence=74)))
        self.now = 12.
        fresh = replace(self.frame, sequence=75, received_monotonic=self.now)
        self.assertTrue(submit(fresh))
        self.process.out = json.dumps(response(1)).encode("utf-8") + b"\n"
        self.now = 18.1
        self.process.readyReadStandardOutput.emit()
        diag = self.decoder.metadata()["diagnostics"]
        self.assertFalse(self.decoder.metadata()["closed"])
        self.assertIsNone(diag["close_snapshot"])
        self.assertEqual([x[0].sequence for x in expired], [73, 74])
        self.assertEqual([x["sequence"] for x in self.process.wires], [1, 3])
        self.assertIs(self.decoder._active.frame, fresh)
        self.assertEqual(diag["counts"]["complete_lines"], 1)
        self.assertEqual(diag["counts"]["newline_notifications"], 1)
        self.assertEqual(self.results, [])
        self.process.reply(response(3, candidate()))
        self.assertIs(self.results[0][0], fresh)
        self.assertEqual(self.process.terminates, 0)

    def test_queued_receipt_expiry_does_not_kill_fresh_active_worker(self):
        self.process.started.emit()
        self.now = 11.
        self.assertTrue(self.submit(replace(self.frame, received_monotonic=11.)))
        self.assertTrue(self.submit(replace(self.frame, sequence=74)))
        self.now = 18.1
        self.decoder.tick()
        self.assertFalse(self.decoder.metadata()["closed"])
        self.assertEqual(self.decoder.metadata()["pending"], 1)
        self.assertEqual(len(self.process.wires), 1)
        self.process.reply(response(1, candidate()))
        self.assertEqual(len(self.results), 1)

    def test_timer_drains_complete_stdout_before_ready_read_signal(self):
        self.process.started.emit(); self.assertTrue(self.submit())
        self.now = 18.1
        self.process.out = json.dumps(response(1, candidate())).encode() + b"\n"
        self.decoder.tick()
        self.assertFalse(self.decoder.metadata()["closed"])
        self.assertEqual(self.decoder.capacity_available, 4)
        self.assertEqual(self.results, [])
        self.assertEqual(self.decoder.metadata()["counts"]["stale"], 1)

    def test_partial_or_wrong_sequence_expired_response_is_terminal(self):
        self.process.started.emit(); self.assertTrue(self.submit())
        self.process.out = b'{"schema_version":1'
        self.now = 18.
        self.decoder.tick()
        self.assertEqual(self.decoder.metadata()["reason"], "FRAME_EXPIRED")
        self.assertEqual(self.results, [])

    def test_extra_unsolicited_line_cannot_be_assigned_to_next_work(self):
        self.process.started.emit(); self.assertTrue(self.submit())
        self.assertTrue(self.submit(replace(self.frame, sequence=74)))
        self.process.out = (json.dumps(response(1)) + "\n" + json.dumps(response(2, candidate())) + "\n").encode()
        self.decoder._stdout()
        self.assertEqual(self.decoder.metadata()["reason"], "WORKER_OUTPUT_INVALID")
        self.assertEqual(len(self.process.wires), 1)
        self.assertEqual(self.results, [])

    def test_expired_notification_reentrant_submit_never_overwrites_active(self):
        self.process.started.emit(); self.assertTrue(self.submit())
        fresh = replace(self.frame, sequence=75, received_monotonic=12.)
        def expired(*_):
            self.assertTrue(self.submit(fresh))
            self.assertTrue(self.submit(replace(fresh, sequence=76)))
        self.assertTrue(self.decoder.submit(replace(self.frame, sequence=74), self.scope,
            guard=lambda: True, on_result=lambda *_: None, on_expired=expired))
        self.now = 18.1
        self.process.reply(response(1))
        self.assertEqual(len(self.process.wires), 2)
        self.assertIs(self.decoder._active.frame, fresh)
        self.assertEqual(len(self.decoder._queue), 1)
        self.process.reply(response(3, candidate()))
        self.assertIs(self.results[0][0], fresh)
        self.assertEqual([wire["sequence"] for wire in self.process.wires], [1, 3, 4])

    def test_invalid_clock_is_terminal_even_without_stdout(self):
        self.process.started.emit(); self.assertTrue(self.submit())
        def invalid(): raise RuntimeError("PRIVATE_CLOCK")
        self.decoder.clock = invalid
        self.decoder.tick()
        self.assertEqual(self.decoder.metadata()["reason"], "WORKER_TIMEOUT")
        self.assertEqual(self.results, [])

    def test_perf_diagnostics_add_no_semantic_clock_or_guard_calls(self):
        self.process.started.emit()
        from unittest.mock import Mock
        semantic_clock = Mock(side_effect=lambda: self.now)
        self.decoder.clock = semantic_clock
        perf = SimpleNamespace(now=100.)
        def guard():
            perf.now += .02
            return True
        observed_guard = Mock(side_effect=guard)
        with patch("ui.reception_binary_decoder.time.perf_counter", side_effect=lambda: perf.now):
            self.assertTrue(self.submit(guard=observed_guard))
            self.assertEqual(semantic_clock.call_count, 3)
            self.assertEqual(observed_guard.call_count, 3)
            semantic_clock.reset_mock(); observed_guard.reset_mock()
            perf.now += .5
            self.process.reply(response())
            # The completed response is checked once after the ownership IO;
            # stdout no longer runs the timer's pre-parse expiry checks.
            self.assertEqual(semantic_clock.call_count, 1)
            self.assertEqual(observed_guard.call_count, 1)
        diag = self.decoder.metadata()["diagnostics"]
        self.assertEqual(diag["counts"]["guard_calls"], 4)
        self.assertEqual(diag["duration_buckets"]["guard"]["10_100ms"], 4)
        self.assertEqual(diag["duration_buckets"]["write_to_first_stdout"]["100_1000ms"], 1)
        self.assertEqual(diag["duration_buckets"]["write_to_complete_line"]["100_1000ms"], 1)
        self.assertEqual(len(self.results), 1)

    def test_early_close_snapshot_is_fixed_private_and_not_overwritten(self):
        self.decoder.dispose()
        snapshot = self.decoder.metadata()["diagnostics"]["close_snapshot"]
        self.assertEqual(snapshot["phase"], "DISPOSED")
        self.assertFalse(snapshot["active"])
        self.assertEqual(snapshot["queued"], 0)
        self.decoder._fail("FRAME_EXPIRED")
        self.process.finish()
        self.assertEqual(self.decoder.metadata()["diagnostics"]["close_snapshot"], snapshot)
        self.assertNotIn("PRIVATE", json.dumps(self.decoder.metadata()))

    @unittest.skipUnless(shutil.which("node"), "Local Node required for real offline worker fixture")
    def test_actual_qprocess_pinned_worker_decodes_synthetic_wire_and_cleans_up(self):
        from tests.test_reception_binary_codec import body
        payload = body()
        self.command_patch.stop()
        decoder = OwnedBinaryCandidateDecoder(self.host, shutil.which("node"))
        received, failures = [], []
        decoder.failure.connect(failures.append)
        frame = replace(self.frame, received_monotonic=time.monotonic(), payload_bytes=len(payload), binary_payload=payload)
        try:
            self.assertTrue(decoder.submit(frame, self.scope, guard=lambda: True,
                on_result=lambda *args: received.append(args)))
            until = time.monotonic() + 6
            while not received and not failures and time.monotonic() < until:
                APP.processEvents()
                QTest.qWait(10)
            self.assertEqual(failures, [])
            self.assertEqual(len(received), 1)
            self.assertIs(received[0][0], frame)
            self.assertEqual(received[0][2]["client_message_id"], "PRIVATE_CLIENT")
            self.assertEqual(received[0][2]["content"], "\nPRIVATE_BODY\n")
            self.assertNotIn("message_id", received[0][2])
        finally:
            decoder.dispose()
            until = time.monotonic() + 2
            while not decoder.is_finished and time.monotonic() < until:
                APP.processEvents()
                QTest.qWait(10)
            self.assertTrue(decoder.is_finished)
            self.command_patch.start()


if __name__ == "__main__": unittest.main()
