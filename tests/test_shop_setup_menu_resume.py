import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from tests import test_shop_setup_embed_guards as fixture


class ShopSetupMenuResumeTests(unittest.TestCase):
    """Opening the same shop's menu must not invalidate its saved form."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    setUp = fixture.EmbeddedSetupGuardTests.setUp
    tearDown = fixture.EmbeddedSetupGuardTests.tearDown
    menu = fixture.EmbeddedSetupGuardTests.menu
    trigger = staticmethod(fixture.EmbeddedSetupGuardTests.trigger)

    def test_reopen_same_shop_from_menu_and_save_preserves_original_chat(self):
        self.trigger(self.menu(self.b["session_id"]))
        state = self.host._embedded_shop_setup
        dialog = state["dialog"]
        dialog.controls["origins"].setPlainText("模拟仓库")
        dialog.reject()
        self.app.processEvents()

        self.trigger(self.menu(self.b["session_id"]))
        self.app.processEvents()
        self.assertIs(self.host._embedded_shop_setup, state)
        self.assertIs(self.host.pages.currentWidget(), dialog)
        self.assertTrue(state["guard"]())
        self.assertEqual(dialog.controls["origins"].toPlainText(), "模拟仓库")
        dialog.set_step(5)
        self.assertTrue(dialog.save())
        self.assertIn("模拟仓库", self.store.get("pinduoduo", "shop-B")["service_profile"]["origins"])
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.draft_text.toPlainText(), "原店回复草稿")

    def test_reopening_after_target_account_change_cannot_reauthorize_old_form(self):
        self.trigger(self.menu(self.b["session_id"]))
        state = self.host._embedded_shop_setup
        dialog = state["dialog"]
        dialog.controls["origins"].setPlainText("仍未保存")
        dialog.reject()
        get_record = self.registry.get
        list_records = self.registry.list_sessions
        sid = self.b["session_id"]

        def new_operator(record):
            return {**record, "user_id": "new-operator"} if record["session_id"] == sid else record

        def rebound(sid):
            record = get_record(sid)
            return new_operator(record) if record is not None else None

        def rebound_list(*args, **kwargs):
            return [new_operator(record) for record in list_records(*args, **kwargs)]

        with patch.object(self.registry, "get", side_effect=rebound), \
                patch.object(self.registry, "list_sessions", side_effect=rebound_list):
            # The previous card is stale, so the operator must refresh before reopening its menu.
            self.assertIsNone(self.menu(sid))
            self.assertTrue(self.host._shop_menu_notice.isVisible())
            self.host._retry_stale_shop_menu()
            self.trigger(self.menu(sid))
            self.app.processEvents()
            self.assertIs(self.host._embedded_shop_setup, state)
            self.assertFalse(state["guard"]())
            self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
            self.assertFalse(self.store.path.exists())
        self.host._discard_embedded_shop_setup(force=True)

    def test_replaced_menu_action_cannot_start_setup(self):
        old_menu = self.menu(self.b["session_id"])
        self.menu(self.b["session_id"])
        self.trigger(old_menu)
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assertFalse(self.store.path.exists())

    def test_menu_replaced_during_selection_cannot_promote_old_request(self):
        old_menu = self.menu(self.b["session_id"])
        select = self.view.select_current_shop
        def select_then_replace(sid):
            result = select(sid)
            self.menu(self.b["session_id"])
            return result
        with patch.object(self.view, "select_current_shop", side_effect=select_then_replace):
            self.trigger(old_menu)
        self.app.processEvents()
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assertFalse(self.store.path.exists())

    def test_reopening_after_shop_round_trip_keeps_old_form_read_only(self):
        self.trigger(self.menu(self.b["session_id"]))
        state = self.host._embedded_shop_setup
        dialog = state["dialog"]
        dialog.reject()
        self.host.open_session(self.b["session_id"])
        self.host.open_session(self.a["session_id"])
        self.trigger(self.menu(self.b["session_id"]))
        self.app.processEvents()
        self.assertIs(self.host._embedded_shop_setup, state)
        self.assertFalse(state["guard"]())
        self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
        self.assertFalse(self.store.path.exists())
        self.host._discard_embedded_shop_setup(force=True)


if __name__ == "__main__":
    unittest.main()
