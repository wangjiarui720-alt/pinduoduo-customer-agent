"""Open a marked native conversation and observe its operator's confirmed reply."""
import json
import time
import uuid

from PyQt6.QtCore import QTimer

from core.reception_dom import build_staff_followup_snapshot, build_staff_followup_watch
from ui.reception_store_focus import build_review_selection


class HumanFollowup:
    def __init__(self, host, sid, case, store):
        self.host, self.sid, self.case, self.store = host, sid, case, store
        self.token = uuid.uuid4().hex
        self.navigation = host._shop_navigation_epoch
        self.deadline = time.monotonic() + 15
        self.page = None
        self.selected = False
        self.epoch = ""

    def _current(self):
        try:
            return self._bound()
        except (AttributeError, KeyError, OSError, RuntimeError, ValueError):
            return False

    def _bound(self):
        h = self.host
        if (h._disposed or getattr(h, "_active_staff_followup", None) is not self or
                h.current_session_id != self.sid or h._shop_navigation_epoch != self.navigation):
            return False
        session = h.registry.get(self.sid) or {}
        return (self.sid not in h._deleting_sessions and h.account_states.get(self.sid) == "verified"
                and session.get("identity_verified") is True and session.get("platform") == self.case["platform"]
                and session.get("shop_id") == self.case["shop_id"] and session.get("user_id") == self.case["operator_id"]
                and (self.page is None or h.auto_controller._page(h.browsers.get(self.sid)) is self.page))

    def stop(self):
        if self.page is not None:
            try:
                self.page.runJavaScript(self._call("stop"))
            except RuntimeError:
                pass
        if getattr(self.host, "_active_staff_followup", None) is self:
            popup = getattr(self.host, "_human_popup", None)
            if popup is not None:
                popup.edit_staff_question(None)
            self.host._active_staff_followup = None

    def _call(self, method):
        return "(function(){const w=window.__vutide_selected_staff_followup;return w?.token===" + json.dumps(self.token) + "?w." + method + "():{retired:true}})()"

    def start(self):
        try:
            if not self._current():
                self.stop()
                return
            if time.monotonic() > self.deadline:
                self.host.status.setText("尚未打开原会话。提醒已保留，可在店铺接待页就绪后再次点击。")
                self.stop()
                return
            ctrl = self.host.auto_controller
            self.page = ctrl._page(self.host.browsers.get(self.sid))
            if self.page is None or self.host.page_states.get(self.sid, ("",))[0] != "ready":
                QTimer.singleShot(350, self.start)
                return
            self.profile = ctrl._profile(self.host.registry.get(self.sid))
            self.reader = build_staff_followup_snapshot(self.case["platform"], self.profile)
            self.page.runJavaScript(self.reader, self._read)
        except (AttributeError, KeyError, RuntimeError, ValueError):
            self.stop()

    def _read(self, raw):
        if not self._current():
            self.stop()
            return
        raw = raw if isinstance(raw, dict) else {}
        identity, baseline = raw.get("identity") or {}, raw.get("baseline") or {}
        epoch = baseline.get("document_epoch")
        if (raw.get("adapter_verified") is not True or raw.get("platform") != self.case["platform"]
                or identity.get("shop_id") != self.case["shop_id"] or identity.get("operator_id") != self.case["operator_id"]
                or not isinstance(epoch, str) or not epoch):
            QTimer.singleShot(350, self.start)
            return
        if self.epoch and self.epoch != epoch:
            self.stop()
            return
        self.epoch = epoch
        if (identity.get("customer_id"), identity.get("conversation_id")) == (self.case["buyer_id"], self.case["conversation_id"]):
            config = {k: self.case[k] for k in ("platform", "shop_id", "operator_id", "buyer_id", "conversation_id")}
            config.update(token=self.token, epoch=epoch, source_id=self.case["source_id"], fallback_id=self.case.get("fallback_id", ""))
            self.page.runJavaScript(build_staff_followup_watch(config, self.reader), self._opened)
            return
        if not self.selected:
            self.selected = True
            try:
                action = build_review_selection(self.case, self.profile, epoch)
                self.page.runJavaScript(action)
            except ValueError:
                self.host.status.setText("当前店铺页面未能核实该买家，提醒已保留。")
                self.stop()
                return
        QTimer.singleShot(350, self.start)

    def _opened(self, ok):
        if not self._current():
            self.stop()
        elif ok is not True:
            QTimer.singleShot(350, self.start)
        else:
            self.host.status.setText("已打开原买家会话。请在平台输入框回复，发送确认后会保存人工答复。")
            popup = getattr(self.host, "_human_popup", None)
            media_question = (self.case.get("source_kind") in ("image", "video") or
                             self.case.get("reason") in ("buyer_video", "image_no_text", "opaque_media"))
            if popup is not None and media_question:
                popup.edit_staff_question(self.case, self.store.describe)
            self._poll()

    def _poll(self):
        if not self._current():
            self.stop()
            return
        self.page.runJavaScript(self._call("poll"), self._confirmed)

    def _confirmed(self, event):
        if not self._current():
            self.stop()
            return
        if isinstance(event, dict) and event.get("retired") is True:
            self.stop()
            return
        if isinstance(event, dict) and event.get("outgoing_id") and isinstance(event.get("text"), str):
            try:
                popup = getattr(self.host, "_human_popup", None)
                explicit = popup.staff_question(self.case["case_key"]) if popup is not None else ""
                done = self.store.finish(self.case, outgoing_id=event["outgoing_id"], reply=event["text"],
                    question=explicit or event.get("question", ""),
                    use_original_question=event.get("latest_buyer") == self.case["source_id"])
            except Exception:
                self.host.status.setText("人工回复已出现在平台，正在重新保存处理记录。")
            else:
                self.host.status.setText("人工回复已由平台确认，处理记录已保存。" if done else "这条回复未关联到原提醒，请核对会话。")
                self.stop()
                self.host._refresh_human_intervention()
                return
        QTimer.singleShot(1500, self._poll)
