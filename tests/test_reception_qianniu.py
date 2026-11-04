import unittest

from core.reception_qianniu import (build_qn_probe_script, diagnose_qn, next_step_text,
                                    parse_qn_probe, supports, QN_SCHEMA)


def payload(**overrides):
    data = {
        "schema_version": QN_SCHEMA,
        "platform": "taobao",
        "route": {"host": "qn.taobao.com", "path": "/home.htm"},
        "globals": {"imsdk": "object", "IMSDK": "absent", "intelligentservice": "absent",
                    "abilitycenter": "object", "onInvokeNotify": "function"},
        "methods": {"imsdk": ["invoke", "on"], "abilitycenter": ["ability", "createSequenceId"],
                    "window_candidates": ["imsdk"]},
        "counts": {"textarea": 1, "contenteditable": 2, "iframes": 0,
                   "message_like": 40, "session_like": 12},
        "diagnostics": [],
    }
    data.update(overrides)
    return data


class SupportsTests(unittest.TestCase):
    def test_only_taobao_and_tmall(self):
        self.assertTrue(supports("taobao"))
        self.assertTrue(supports("tmall"))
        self.assertFalse(supports("jd"))
        self.assertFalse(supports("pinduoduo"))


class ScriptTests(unittest.TestCase):
    def test_script_has_no_calls_into_order_apis(self):
        script = build_qn_probe_script("taobao", session_verified=True)
        self.assertIn('"platform": "taobao"', script)
        self.assertIn("qianniu_probe_v1", script)
        # 探测脚本只枚举，不许出现任何调用式发送
        self.assertNotIn("SendSmartTipMsg(", script)
        self.assertNotIn(".invoke(", script)

    def test_rejects_bad_platform(self):
        with self.assertRaises(ValueError):
            build_qn_probe_script("")


class ParseTests(unittest.TestCase):
    def test_accepts_well_formed_probe(self):
        parsed = parse_qn_probe(payload(), "taobao")
        self.assertEqual(parsed["globals"]["imsdk"], "object")
        self.assertIn("invoke", parsed["methods"]["imsdk"])

    def test_rejects_schema_platform_kind_and_bounds(self):
        self.assertIsNone(parse_qn_probe(payload(schema_version="x"), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(), "jd"))
        self.assertIsNone(parse_qn_probe(payload(globals={"imsdk": "weird"}), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(methods={"imsdk": ["bad name!"]}), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(counts={"textarea": -1}), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(counts={"textarea": True}), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(diagnostics=["x" * 200]), "taobao"))
        # 入口候选也要严格：未知字段、超长文本、超量条目一律判无效
        self.assertIsNone(parse_qn_probe(payload(entries=[{"text": "聊天", "tag": "a", "cls": "", "x": 1}]), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(entries=[{"text": "聊" * 40, "tag": "a", "cls": ""}]), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(entries=[{"text": "聊天", "tag": "a", "cls": ""}] * 13), "taobao"))
        self.assertIsNone(parse_qn_probe(payload(entries=[{"text": "", "tag": "a", "cls": ""}]), "taobao"))

    def test_missing_entries_field_is_backward_compatible(self):
        data = payload()
        data.pop("entries", None)
        parsed = parse_qn_probe(data, "taobao")
        self.assertEqual(parsed["entries"], [])


class DiagnoseTests(unittest.TestCase):
    def test_sdk_invoke_means_can_continue(self):
        result = diagnose_qn(parse_qn_probe(payload(), "taobao"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["path"], "sdk")
        self.assertIn("imsdk.invoke", " ".join(result["lines"]))

    def test_plugin_channel_is_also_accepted(self):
        data = payload(globals={"intelligentservice": "object"}, methods={"intelligentservice": ["invoke"]})
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertTrue(result["ok"])
        self.assertEqual(result["path"], "plugin")

    def test_frame_only_page_points_at_iframe_injection(self):
        data = payload(globals={"imsdk": "absent", "IMSDK": "absent", "intelligentservice": "absent",
                                "abilitycenter": "absent", "onInvokeNotify": "absent"},
                       methods={"window_candidates": []}, counts={"iframes": 3},
                       diagnostics=["FRAME_BOUNDARY_PRESENT"])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertFalse(result["ok"])
        self.assertIn("iframe", " ".join(result["blockers"]))

    def test_logged_out_page_asks_for_login(self):
        data = payload(globals={"imsdk": "absent", "IMSDK": "absent", "intelligentservice": "absent",
                                "abilitycenter": "absent", "onInvokeNotify": "absent"},
                       methods={"window_candidates": []}, counts={"iframes": 0},
                       diagnostics=["SESSION_IDENTITY_UNVERIFIED"])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertFalse(result["ok"])
        self.assertIn("扫码登录", " ".join(result["blockers"]))

    def test_visible_entries_are_reported(self):
        data = payload(entries=[{"text": "客服总览", "tag": "a", "cls": "menu-item"},
                                {"text": "消息中心", "tag": "div", "cls": "nav-item"}])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertIn("页面可见入口：客服总览、消息中心", " ".join(result["lines"]))

    def test_no_entry_and_no_frame_names_the_web_console_gap(self):
        data = payload(globals={"imsdk": "absent", "IMSDK": "absent",
                                "intelligentservice": "absent", "abilitycenter": "absent",
                                "onInvokeNotify": "absent"},
                       methods={"window_candidates": []}, counts={"iframes": 0},
                       entries=[], diagnostics=["NO_CHAT_ENTRY_VISIBLE"])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertFalse(result["ok"])
        message = " ".join(result["blockers"])
        self.assertIn("桌面客户端", message)
        self.assertIn("人工接待", message)

    def test_chat_entry_without_api_asks_to_open_the_panel(self):
        data = payload(globals={"imsdk": "absent", "IMSDK": "absent",
                                "intelligentservice": "absent", "abilitycenter": "absent",
                                "onInvokeNotify": "absent"},
                       methods={"window_candidates": []}, counts={"iframes": 0},
                       entries=[{"text": "在线接待", "tag": "a", "cls": "entry"}])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertIn("点开聊天面板", " ".join(result["blockers"]))

    def test_hidden_chat_container_points_at_the_icon_instead_of_giving_up(self):
        """面板预挂成隐藏容器时，不能直接判"网页版没有"，要让人去点图标。"""
        data = payload(globals={"imsdk": "absent", "IMSDK": "absent",
                                "intelligentservice": "absent", "abilitycenter": "absent",
                                "onInvokeNotify": "absent"},
                       methods={"window_candidates": []},
                       counts={"iframes": 0, "hidden_chat": 2, "chat_iframes": 1},
                       entries=[], diagnostics=["NO_CHAT_ENTRY_VISIBLE"])
        result = diagnose_qn(parse_qn_probe(data, "taobao"))
        self.assertFalse(result["ok"])
        message = " ".join(result["blockers"])
        self.assertIn("被隐藏", message)
        self.assertIn("右上角", message)
        self.assertNotIn("人工接待", message)
        self.assertIn("疑似聊天 frame 1 个", " ".join(result["lines"]))

    def test_next_step_is_one_sentence(self):
        ready = next_step_text(parse_qn_probe(payload(), "taobao"))
        self.assertIn("可以继续", ready)
        blocked = next_step_text(parse_qn_probe(payload(
            globals={"imsdk": "absent"}, methods={"window_candidates": []},
            counts={"iframes": 2}, diagnostics=["FRAME_BOUNDARY_PRESENT"]), "taobao"))
        self.assertNotIn("可以继续", blocked)


if __name__ == "__main__":
    unittest.main()
