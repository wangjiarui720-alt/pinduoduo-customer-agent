import copy
import unittest

from core.reception_shop_labels import official_shop_label


class OfficialShopLabelTests(unittest.TestCase):
    def setUp(self):
        self.session = {"session_id": "a" * 32, "platform": "douyin",
            "display_name": "抖音店铺 aaaaaa", "identity_verified": True,
            "shop_id": "official-shop-A", "user_id": "official-user-A",
            "auto_reply_enabled": False, "ai_enabled": False}
        self.result = {"success": True, "identity_verified": True,
            "platform": "douyin", "session_id": "a" * 32,
            "shop_id": "official-shop-A", "user_id": "official-user-A",
            "identity_source": "douyin_currentuser_v1", "shop_name": "官方服饰店"}

    def label(self, session=None, result=None, **expected):
        return official_shop_label(self.session if session is None else session,
            self.result if result is None else result,
            expected_shop_id=expected.get("shop_id", "official-shop-A"),
            expected_user_id=expected.get("user_id", "official-user-A"))

    def test_official_chinese_and_english_names_are_returned_without_changing_inputs(self):
        for name in ("官方服饰店", "One Clothing Official Store", "童装 Kids · 上海", "旗舰店旗舰店"):
            with self.subTest(name=name):
                self.result["shop_name"] = name
                before = copy.deepcopy((self.session, self.result))
                self.assertEqual(self.label(), name)
                self.assertEqual((self.session, self.result), before)

    def test_existing_pdd_completion_shape_accepts_only_its_own_source(self):
        self.session.update(platform="pinduoduo", display_name="拼多多店铺 aaaaaa")
        self.result.update(platform="pinduoduo", identity_source="pdd_official_dual_api_v1",
            legacy_account={"channel_name": "pinduoduo", "shop_id": "official-shop-A",
                "user_id": "official-user-A", "username": "official-operator"})
        self.assertEqual(self.label(), "官方服饰店")
        self.result["identity_source"] = "douyin_currentuser_v1"
        self.assertIsNone(self.label())

    def test_exact_default_label_only_preserves_all_manual_remarks(self):
        for remark in ("我自己的备注", "抖音店铺", "抖音店铺 aaaaaa · 测试",
                       "抖音店铺 bbbbbb", " 抖音店铺 aaaaaa", "抖音店铺 aaaaaa ", "官方服饰店"):
            with self.subTest(remark=remark):
                self.session["display_name"] = remark
                self.assertIsNone(self.label())

    def test_no_nickname_title_or_alternate_name_is_used_when_official_name_missing(self):
        self.result.pop("shop_name")
        self.result.update(screen_name="客服昵称", nickname="客户昵称", title="页面标题", ShopName="未规范化资料")
        self.assertIsNone(self.label())

    def test_trimmed_name_has_an_eighty_character_limit(self):
        for name, expected in (("  官方店铺  ", "官方店铺"), ("店" * 80, "店" * 80),
                               ("A" * 80, "A" * 80), ("店" * 81, None),
                               ("A" * 81, None), ("", None), (" \u3000 ", None)):
            with self.subTest(length=len(name)):
                self.result["shop_name"] = name
                self.assertEqual(self.label(), expected)

    def test_controls_and_invisible_directional_formatting_are_rejected(self):
        for char in ("\n", "\r", "\t", "\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u200b", "\u2028", "\u2029", "\ud800"):
            with self.subTest(codepoint=ord(char)):
                self.result["shop_name"] = "官方" + char + "店铺"
                self.assertIsNone(self.label())

    def test_stale_expected_binding_cannot_rename_current_account(self):
        for changes in ({"shop_id": "old-shop"}, {"user_id": "old-user"},
                        {"shop_id": "old-shop", "user_id": "old-user"}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.label(**changes))

    def test_result_for_another_shop_operator_session_or_platform_is_rejected(self):
        for changes in ({"shop_id": "other-shop"}, {"user_id": "other-user"},
                        {"session_id": "b" * 32}, {"platform": "pinduoduo"}):
            with self.subTest(field=tuple(changes)):
                self.assertIsNone(self.label(result={**self.result, **changes}))

    def test_unverified_current_binding_or_result_is_rejected(self):
        for value in (False, None, 0, 1, "true"):
            with self.subTest(value=value):
                self.assertIsNone(self.label(session={**self.session, "identity_verified": value}))
                self.assertIsNone(self.label(result={**self.result, "identity_verified": value}))
                self.assertIsNone(self.label(result={**self.result, "success": value}))

    def test_unknown_missing_and_cross_platform_sources_are_rejected(self):
        for source in (None, "", "pdd_official_dual_api_v1", "douyin_dom_nickname", "douyin_currentuser_v1 "):
            with self.subTest(source=source):
                self.assertIsNone(self.label(result={**self.result, "identity_source": source}))

    def test_bad_container_types_do_not_throw_or_return_a_label(self):
        for value in (None, [], "text", 1, True, object()):
            with self.subTest(kind=type(value).__name__):
                self.assertIsNone(official_shop_label(value, self.result,
                    expected_shop_id="official-shop-A", expected_user_id="official-user-A"))
                self.assertIsNone(official_shop_label(self.session, value,
                    expected_shop_id="official-shop-A", expected_user_id="official-user-A"))

    def test_bad_name_label_and_session_identifier_types_are_rejected(self):
        for value in (None, 1, True, [], {}, b"shop"):
            with self.subTest(kind=type(value).__name__):
                self.assertIsNone(self.label(result={**self.result, "shop_name": value}))
                self.assertIsNone(self.label(session={**self.session, "display_name": value}))
                self.assertIsNone(self.label(session={**self.session, "session_id": value}))
        for sid in ("", "short", "A" * 32, "g" * 32, "a" * 31, "a" * 33):
            with self.subTest(sid=sid):
                self.assertIsNone(self.label(session={**self.session, "session_id": sid}))

    def test_id_types_placeholders_whitespace_and_controls_are_rejected(self):
        for value in (None, 1, True, [], {}, "", "0", "-1", "unknown", "NULL", " shop", "shop ",
                      "shop user", "shop\n", "shop\u200b", "x" * 257):
            with self.subTest(kind=type(value).__name__):
                self.assertIsNone(self.label(shop_id=value))
                self.assertIsNone(self.label(user_id=value))
                self.assertIsNone(self.label(result={**self.result, "shop_id": value}))
                self.assertIsNone(self.label(result={**self.result, "user_id": value}))

    def test_changed_current_binding_does_not_accept_the_old_official_result(self):
        for changes in ({"shop_id": "new-shop"}, {"user_id": "new-user"}):
            with self.subTest(field=tuple(changes)):
                self.assertIsNone(self.label(session={**self.session, **changes}))

    def test_unsupported_or_bad_platform_is_not_used_as_a_display_prefix(self):
        for platform in ("other", "", None, [], {}, 1, True):
            with self.subTest(kind=type(platform).__name__):
                self.assertIsNone(self.label(session={**self.session, "platform": platform}))

    def test_unknown_private_members_never_leave_the_pure_label_result(self):
        self.result.update(cookies="PRIVATE-COOKIE", token="PRIVATE-TOKEN", username="客服名")
        self.session.update(profile_dir="private-local-profile")
        self.assertEqual(self.label(), "官方服饰店")
        self.assertNotIn("PRIVATE", self.label())


if __name__ == "__main__":
    unittest.main()
