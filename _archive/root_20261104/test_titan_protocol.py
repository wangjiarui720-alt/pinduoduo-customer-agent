"""titan_protocol 编解码与识别测试 —— 字段布局对齐真实抓包。"""
import json
import unittest

from Channel.pinduoduo.core.titan_protocol import (
    ENVELOPE_SIZE,
    FLAG_REQUEST,
    MAGIC1,
    MAGIC2,
    TOPIC_NOTIFY,
    TOPIC_NOTIFY_ACK,
    TOPIC_SESSION,
    TOPIC_SYNC,
    UA_WEB,
    build_titan_ack_frame,
    build_titan_envelope,
    build_titan_keepalive_frame,
    build_titan_session_frame,
    build_titan_sync_frame,
    decode_fields,
    describe_titan_frame,
    is_titan_control_frame,
    is_titan_session_ok,
    parse_titan_push_meta,
)
from Channel.pinduoduo.core.titan_protocol import _b, _s, _v  # noqa: PLC2701 - 测试用


class TitanProtocolEnvelopeTests(unittest.TestCase):
    def test_envelope_header_math(self):
        body = b"\x08\x02" * 20
        frame = build_titan_envelope(101, body)
        self.assertEqual(len(frame), ENVELOPE_SIZE + len(body))
        self.assertEqual(frame[:2], MAGIC1)
        self.assertEqual(frame[2:4], MAGIC2)
        self.assertEqual(int.from_bytes(frame[4:8], "big"), 101)     # seq
        self.assertEqual(int.from_bytes(frame[8:12], "big"), FLAG_REQUEST)  # flag
        self.assertEqual(int.from_bytes(frame[12:16], "big"), len(body))    # body_len

    def test_session_frame_structure(self):
        frame = build_titan_session_frame("fake-token", "181836360", 101)
        body = frame[ENVELOPE_SIZE:]
        self.assertEqual(int.from_bytes(frame[12:16], "big"), len(body))
        fields = decode_fields(body)
        by_field = {f: (w, v) for f, w, v in fields}
        self.assertEqual(by_field[1], (0, 2))                      # cmd=2 请求
        self.assertEqual(by_field[2], (2, b"titan.session"))
        self.assertEqual(by_field[6], (2, b"mms.pinduoduo.com"))
        self.assertEqual(by_field[11], (0, 101))                   # seq 回显
        inner = decode_fields(by_field[8][1])
        inner_fields = {f: (w, v) for f, w, v in inner}
        session = decode_fields(inner_fields[7][1])
        session_fields = {f: (w, v) for f, w, v in session}
        self.assertEqual(session_fields[1], (2, b"181836360"))
        self.assertIn(UA_WEB.encode(), session_fields[3][1])
        self.assertEqual(session_fields[12], (2, b"fake-token"))
        self.assertEqual(session_fields[19], (0, 1001))

    def test_sync_frame_golden_size(self):
        # 抓包：sync 帧总 59B，body 43B
        frame = build_titan_sync_frame(102)
        self.assertEqual(len(frame), 59)
        self.assertEqual(len(frame) - ENVELOPE_SIZE, 43)
        fields = decode_fields(frame[ENVELOPE_SIZE:])
        self.assertEqual(fields[0], (1, 0, 2))
        self.assertEqual(fields[1], (2, 2, b"titan.sync"))

    def test_keepalive_frame_golden_hex(self):
        # 抓包：浏览器每 ~45s 发送的 16B 保活帧（seq 延续会话计数器）。
        # seq=104 → 00 00 00 00 | 00 00 00 68 | 00 00 00 01 | 00 00 00 00
        for seq, expected_hex in (
            (104, "00000000000000680000000100000000"),
            (105, "00000000000000690000000100000000"),
            (106, "000000000000006a0000000100000000"),
            (107, "000000000000006b0000000100000000"),
        ):
            frame = build_titan_keepalive_frame(seq)
            self.assertEqual(len(frame), ENVELOPE_SIZE)
            self.assertEqual(frame.hex(), expected_hex)

    def test_ack_frame_golden_size_and_structure(self):
        # 抓包：ack 帧总 157B，body 141B，扩展按序回显
        extensions = [("startTime", "1791458715613"), ("frontend", "null"), ("set", "sh2")]
        frame = build_titan_ack_frame("1791458715598#304de339", 20007, extensions, 103)
        self.assertEqual(len(frame), 157)
        self.assertEqual(len(frame) - ENVELOPE_SIZE, 141)
        fields = decode_fields(frame[ENVELOPE_SIZE:])
        by_field = {f: (w, v) for f, w, v in fields}
        self.assertEqual(by_field[2], (2, b"titan.notifyDataLite.ack"))
        self.assertEqual(by_field[11], (0, 103))
        ack9 = decode_fields(by_field[9][1])
        ack9_fields = {f: (w, v) for f, w, v in ack9}
        self.assertEqual(ack9_fields[1], (2, b"1791458715598#304de339"))
        self.assertEqual(ack9_fields[2], (0, 20007))
        ext_keys = []
        for f, w, v in ack9:
            if f == 3 and w == 2:
                sub = {sf: (sw, sv) for sf, sw, sv in decode_fields(v)}
                ext_keys.append((sub[1][1].decode(), sub[2][1].decode()))
        self.assertEqual(ext_keys, extensions)


class TitanProtocolRecognitionTests(unittest.TestCase):
    def _fake_session_response(self, topic: bytes = b"titan.session") -> bytes:
        body = _b(1, topic) + _v(2, 1) + _v(13, 18446744071621518858)
        return build_titan_envelope(101, body)

    def test_session_ok_recognizes_response(self):
        self.assertTrue(is_titan_session_ok(self._fake_session_response()))

    def test_session_ok_rejects_wrong_topic(self):
        self.assertFalse(is_titan_session_ok(self._fake_session_response(b"titan.sync")))

    def test_session_ok_rejects_non_frame(self):
        self.assertFalse(is_titan_session_ok("text-frame"))
        self.assertFalse(is_titan_session_ok(b"short"))
        self.assertFalse(is_titan_session_ok(b"\x00\x0a\x00\x66" + b"\x00" * 20))

    def test_describe_frame_sanitized(self):
        desc = describe_titan_frame(self._fake_session_response())
        self.assertEqual(desc["topic"], "titan.session")
        self.assertEqual(desc["field2"], 1)
        self.assertEqual(desc["seq"], 101)
        self.assertTrue(desc["fields"])
        self.assertEqual(desc["fields"][0][:3], [1, 2, "bytes"])
        self.assertNotIn("token", json.dumps(desc))
        self.assertEqual(describe_titan_frame("text")["kind"], "str")
        self.assertEqual(describe_titan_frame(b"x")["kind"], "unknown")

    def test_push_meta_extracted_from_gzip(self):
        # 构造与抓包一致的 notifyDataLite 推送：field10 内为 gzip protobuf
        import gzip
        inner = (
            _s(1, "181836360")
            + _v(3, 5)
            + _v(4, 20007)
            + _s(5, "1791458715598#304de339")
            + _s(6, '{"result":"ok"}')
            + _b(7, _s(1, "startTime") + _s(2, "1791458715613"))
            + _b(7, _s(1, "frontend") + _s(2, "null"))
            + _b(7, _s(1, "set") + _s(2, "sh2"))
        )
        body = _s(1, TOPIC_NOTIFY) + _b(10, gzip.compress(inner)) + _v(2, 1)
        frame = build_titan_envelope(0, body, flag=0)
        meta = parse_titan_push_meta(frame)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["msg_id"], "1791458715598#304de339")
        self.assertEqual(meta["msg_type"], 20007)
        self.assertEqual(meta["extensions"],
                         [("startTime", "1791458715613"), ("frontend", "null"), ("set", "sh2")])

    def test_push_meta_rejects_non_push(self):
        self.assertIsNone(parse_titan_push_meta(build_titan_sync_frame(102)))
        self.assertIsNone(parse_titan_push_meta("not-bytes"))
        self.assertIsNone(parse_titan_push_meta(b"\x00\x01garbage"))

    def test_control_frame_recognition_is_transport_only(self):
        """Transport/control frames must be distinguishable from business pushes.

        The lifecycle loop receives both the 16-byte keepalive and protobuf
        session/sync/ack envelopes.  They must be filtered before the generic
        message handler, while a notifyDataLite envelope remains a business
        push (even if its compressed payload is malformed).
        """
        self.assertTrue(is_titan_control_frame(build_titan_keepalive_frame(104)))
        self.assertTrue(is_titan_control_frame(bytearray(build_titan_keepalive_frame(105))))
        for frame in (
            build_titan_session_frame("fake-token", "181836360", 101),
            build_titan_sync_frame(102),
            build_titan_ack_frame("m1#abc", 20007, [], 103),
        ):
            self.assertTrue(is_titan_control_frame(frame))

        notify = build_titan_envelope(
            0,
            _s(1, TOPIC_NOTIFY) + _b(10, b"not-a-valid-gzip"),
            flag=0,
        )
        self.assertFalse(is_titan_control_frame(notify))

    def test_control_frame_recognition_is_safe_for_non_binary_and_legacy_gzip(self):
        """Do not classify text or legacy gzip business frames as control."""
        self.assertFalse(is_titan_control_frame("text-frame"))
        self.assertFalse(is_titan_control_frame(b"\x01\x02\x03"))
        self.assertFalse(is_titan_control_frame(b"\x1f\x8b\x08legacy-business-payload"))
        self.assertFalse(is_titan_control_frame(memoryview(b"\x1f\x8b\x08payload")))

    def test_ack_roundtrip_meta_matches_push(self):
        import gzip
        inner = (
            _s(1, "181836360") + _v(4, 20007) + _s(5, "m1#abc")
            + _b(7, _s(1, "k1") + _s(2, "v1"))
        )
        push = build_titan_envelope(0, _s(1, TOPIC_NOTIFY) + _b(10, gzip.compress(inner)), flag=0)
        meta = parse_titan_push_meta(push)
        ack = build_titan_ack_frame(meta["msg_id"], meta["msg_type"], meta["extensions"], 104)
        fields = decode_fields(ack[ENVELOPE_SIZE:])
        by_field = {f: (w, v) for f, w, v in fields}
        self.assertEqual(by_field[2], (2, b"titan.notifyDataLite.ack"))
        self.assertEqual(by_field[11], (0, 104))


if __name__ == "__main__":
    unittest.main()
