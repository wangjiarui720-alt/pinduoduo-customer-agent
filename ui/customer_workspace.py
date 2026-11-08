# -*- coding: utf-8 -*-
"""客户会话三栏工作台视觉壳层。暂不接管现有消息业务。"""
import sys
print("[DEBUG] customer_workspace.py: 开始导入", file=sys.stderr)

import json
import re
import html
import time
import weakref
from datetime import datetime
from types import SimpleNamespace
print("[DEBUG] customer_workspace.py: 基础模块导入完成", file=sys.stderr)

from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QSize, QRectF
from PyQt6.QtGui import QPixmap, QPainter, QColor, QPen, QFont
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QSplitter, QVBoxLayout, QWidget, QMessageBox, QScrollArea, QSizePolicy, QStyledItemDelegate, QStyle, QStyleOptionViewItem, QPushButton
print("[DEBUG] customer_workspace.py: PyQt6 导入完成", file=sys.stderr)

from qfluentwidgets import BodyLabel, CaptionLabel, LineEdit, PrimaryPushButton, PushButton
print("[DEBUG] customer_workspace.py: qfluentwidgets 导入完成", file=sys.stderr)

from utils.logger_loguru import get_logger
from ui.theme import GlassPanel, TOKENS, get_ui_asset
print("[DEBUG] customer_workspace.py: utils/theme 导入完成", file=sys.stderr)

from ui.message_display import display_content, media_urls
from ui.message_media import MessageMediaLoader
print("[DEBUG] customer_workspace.py: message_display/media 导入完成", file=sys.stderr)

_SHOP_IDS_UNSET = object()


class ConversationItemDelegate(QStyledItemDelegate):
    """Paint compact, readable conversation rows without changing item data.

    QListWidgetItem.text() remains the compatibility representation used by
    draft helpers and existing tests; the delegate only changes presentation.
    """

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(max(120, size.width()), 76 if index.data(Qt.ItemDataRole.UserRole) else 64)

    def paint(self, painter, option, index):
        painter.save()
        rect = QRectF(option.rect).adjusted(5, 4, -5, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected:
            fill = QColor("#E6F2FF")
            border = QColor("#98C8F8")
        elif hovered:
            fill = QColor("#F4F9FF")
            border = QColor("#DDEBFA")
        else:
            fill = QColor(255, 255, 255, 140)
            border = QColor("#E2ECF6")
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1))
        painter.drawRoundedRect(rect, 10, 10)

        if index.data(Qt.ItemDataRole.UserRole) is None:
            painter.setPen(QColor("#7892AD"))
            painter.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.Normal))
            painter.drawText(rect.adjusted(16, 8, -16, -8), Qt.AlignmentFlag.AlignCenter,
                             str(index.data(Qt.ItemDataRole.DisplayRole) or "暂无会话"))
            painter.restore()
            return

        payload = index.data(Qt.ItemDataRole.UserRole + 1) or {}
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        lines = text.splitlines()
        customer = str(payload.get("customer") or (lines[0] if lines else "未识别客户"))
        shop = str(payload.get("shop") or (lines[1].split(" · ", 1)[0] if len(lines) > 1 else "未匹配店铺"))
        preview = str(payload.get("preview") or (lines[-1] if lines else "暂无消息"))
        status = str(payload.get("status") or (lines[1].split(" · ", 1)[1] if len(lines) > 1 and " · " in lines[1] else "回复状态未知"))
        stamp = str(payload.get("time") or "")
        uid = str(payload.get("uid") or customer)
        initial = next((char for char in uid if char.isalnum() or "\u4e00" <= char <= "\u9fff"), "客")[-1].upper()
        avatar = QRectF(rect.left() + 10, rect.top() + 14, 38, 38)
        painter.setBrush(QColor("#2E82D8") if selected else QColor("#86B5DC"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(avatar)
        painter.setPen(QColor("#FFFFFF"))
        painter.setFont(QFont("Microsoft YaHei UI", 12, QFont.Weight.DemiBold))
        painter.drawText(avatar, Qt.AlignmentFlag.AlignCenter, initial)

        # 未读红点（头像右上角）
        unread = payload.get("unread") or 0
        try:
            unread = int(unread)
        except (TypeError, ValueError):
            unread = 0
        if unread > 0:
            unread_label = "99+" if unread > 99 else str(unread)
            badge_f = QFont("Microsoft YaHei UI", 8, QFont.Weight.Bold)
            painter.setFont(badge_f)
            fm = painter.fontMetrics()
            d = 18 if unread < 10 else 24
            cx = avatar.right() - 2
            cy = avatar.top() + 2
            badge_rect = QRectF(cx - d, cy - d / 2, d, d)
            painter.setBrush(QColor("#F5222D"))
            painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
            painter.drawEllipse(badge_rect)
            painter.setPen(QColor("#FFFFFF"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, unread_label)

        left = rect.left() + 58
        text_width = max(30, int(rect.width() - 92))
        painter.setPen(QColor("#163B69"))
        customer_font = QFont("Microsoft YaHei UI", 11, QFont.Weight.DemiBold)
        painter.setFont(customer_font)
        customer_text = painter.fontMetrics().elidedText(customer, Qt.TextElideMode.ElideRight, text_width)
        painter.drawText(QRectF(left, rect.top() + 10, text_width, 19), Qt.AlignmentFlag.AlignLeft, customer_text)
        painter.setPen(QColor("#6C86A2"))
        shop_font = QFont("Microsoft YaHei UI", 9, QFont.Weight.Normal)
        painter.setFont(shop_font)
        shop_text = painter.fontMetrics().elidedText(shop, Qt.TextElideMode.ElideRight, max(30, int(rect.width() - 100)))
        painter.drawText(QRectF(left, rect.top() + 30, max(30, int(rect.width() - 100)), 16), Qt.AlignmentFlag.AlignLeft, shop_text)
        painter.setPen(QColor("#7189A3"))
        preview_font = QFont("Microsoft YaHei UI", 9, QFont.Weight.Normal)
        painter.setFont(preview_font)
        # Reserve the measured trailing status badge area.  The old fixed
        # width only reserved space for “待回复 N 条”, so longer error and
        # unknown-state labels could paint over the latest-message preview.
        badge_font = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        painter.setFont(badge_font)
        badge_width = min(
            max(54, painter.fontMetrics().horizontalAdvance(status) + 8),
            max(54, int(rect.width() * 0.58)),
        ) if status else 0
        badge_left = rect.right() - badge_width - 8
        preview_width = max(0, int(badge_left - left - 8)) if badge_width else max(0, int(rect.right() - left - 8))
        painter.setFont(preview_font)
        if preview_width >= 18:
            preview_text = painter.fontMetrics().elidedText(preview, Qt.TextElideMode.ElideRight, preview_width)
            painter.drawText(QRectF(left, rect.top() + 49, preview_width, 16), Qt.AlignmentFlag.AlignLeft, preview_text)
        if stamp:
            painter.setPen(QColor("#8CA2B9"))
            painter.drawText(QRectF(rect.right() - 63, rect.top() + 10, 52, 16), Qt.AlignmentFlag.AlignRight, stamp)
        if status and badge_width:
            if status.startswith(("待回复", "处理中", "待重试")):
                badge_color = QColor("#D6753D")
            elif status.startswith(("回复失败", "处理失败", "确认失败")):
                badge_color = QColor("#C55555")
            elif status.startswith("平台已确认"):
                badge_color = QColor("#31855A")
            elif status.startswith(("本地已处理", "商家已回复")):
                badge_color = QColor("#537B9D")
            else:
                badge_color = QColor("#7189A3")
            painter.setPen(badge_color)
            painter.setFont(badge_font)
            painter.drawText(QRectF(badge_left, rect.bottom() - 22, badge_width, 16), Qt.AlignmentFlag.AlignRight, status)
        painter.restore()




class _DraftWorker(QThread):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, workflow, context, metadata, parent=None):
        super().__init__(parent)
        self.workflow, self.context, self.metadata = workflow, context, metadata

    def run(self):
        try:
            import asyncio
            draft = asyncio.run(self.workflow.generate_draft(context=self.context, metadata=self.metadata))
            self.completed.emit(draft)
        except Exception as exc:
            self.failed.emit(str(exc))


class _HistorySyncWorker(QThread):
    """Run an explicit, read-only platform sync away from the UI thread."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, accounts, parent=None):
        super().__init__(parent)
        self.accounts = list(accounts or [])

    def run(self):
        try:
            from Channel.pinduoduo.utils.API.message_sync import MessageSyncClient
            from core.message_reconciliation import MessageReconciliationWorker
            from core.platform_message_source import PddSyncMessageSource

            accounts_by_shop = {
                str(account.get("shop_id") or ""): account
                for account in self.accounts
                if str(account.get("shop_id") or "")
            }

            def client_factory(shop_id):
                account = accounts_by_shop.get(str(shop_id))
                if not account:
                    return None
                return MessageSyncClient(
                    shop_id=str(shop_id),
                    user_id=str(account.get("user_id") or ""),
                    cookies=account.get("cookies"),
                )

            source = PddSyncMessageSource(client_factory=client_factory)
            reconciler = MessageReconciliationWorker(source=source)
            results = [reconciler.reconcile_sync_shop(account) for account in self.accounts]
            self.completed.emit(results)
        except Exception as exc:
            self.failed.emit(str(exc))


class CustomerWorkspaceUI(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("客户工作台")
        self.records_by_customer = {}
        self.current_draft = None
        self._draft_dirty = False
        self._draft_conversation_key = None
        self._draft_worker = None
        self._draft_request = None
        self._draft_revision = 0
        self._workspace_data_stale = False
        self._history_sync_worker = None
        self._media_cache = {}
        self._media_labels = {}
        self._media_loader = MessageMediaLoader(self)
        self._media_loader.loaded.connect(self._on_media_loaded)
        self._media_loader.failed.connect(self._on_media_failed)
        self._selected_conversation_key = None
        self._selected_records_signature = None
        # 人工接管（暂停自动回复）的会话集合
        self._paused_conversations = set()
        self._conversation_filter = "all"
        self._conversation_search = ""
        self._conversation_filter_buttons = {}
        self._workspace_kpis = {}
        # Keep the last rendered list signature.  The polling timer runs every
        # few seconds; rebuilding an identical QListWidget makes Qt move the
        # viewport and was the source of the "jump back to the first chat"
        # behaviour users saw while reading a conversation.
        self._conversation_snapshot = None
        self._shop_names = {}
        self._selected_shop_id = ""
        self.logger = get_logger("CustomerWorkspace")
        self.setStyleSheet("""
            QFrame#客户工作台 { background: transparent; font-family: "Microsoft YaHei", "DengXian", "Segoe UI", sans-serif; }
            QFrame#customer-panel { background: rgba(255,255,255,0.38); border: 1px solid rgba(255,255,255,0.76); border-radius: 15px; }
            QFrame#info-section { background: rgba(255,255,255,0.40); border: 1px solid rgba(255,255,255,0.76); border-radius: 11px; }
            QLabel#info-section-title { color: #123766; font-size: 13px; font-weight: 700; }
            QLabel#info-value { color: #1A3554; font-size: 13px; font-weight: 650; }
            QFrame#customer-panel > QLabel { color: #162235; font-weight: 650; }
            QListWidget { border: 0; background: transparent; color: #26364D; outline: none; }
            QListWidget::item { padding: 0; border: 0; margin: 0; }
            QTextEdit, QLineEdit { background: rgba(255,255,255,0.56); border: 1px solid rgba(214,230,246,0.82); border-radius: 8px; padding: 8px; color: #26364D; selection-background-color: #F5C77A; }
            QTextEdit:focus, QLineEdit:focus { border: 1px solid #71ADEC; background: rgba(255,255,255,0.88); }
            QLabel#bubble-customer, QFrame#bubble-customer { background: rgba(255,255,255,0.62); border: 1px solid rgba(224,232,242,0.92); border-radius: 13px; padding: 9px 12px; color: #26364D; }
            QLabel#bubble-agent, QFrame#bubble-agent, QLabel#bubble-merchant, QFrame#bubble-merchant { background: rgba(207,231,255,0.68); border: 1px solid rgba(183,215,246,0.92); border-radius: 13px; padding: 9px 12px; color: #174D91; }
            QLabel#bubble-system, QFrame#bubble-system { background: rgba(247,244,235,0.86); border: 1px solid rgba(224,211,177,0.92); border-radius: 13px; padding: 9px 12px; color: #6D5A32; }
            QLabel#message-caption-customer { color: #2F78B7; background: #EDF7FF; border: 1px solid #CFE7FA; border-radius: 7px; padding: 3px 8px; }
            QLabel#message-caption-merchant { color: #245A92; background: #EAF3FF; border: 1px solid #C9DDF5; border-radius: 7px; padding: 3px 8px; }
            QLabel#message-caption-system { color: #7A6439; background: #FBF7ED; border: 1px solid #E9DDBE; border-radius: 7px; padding: 3px 8px; }
            QLabel#message-live { color: #14795B; background: #E8F8F0; border: 1px solid #BFE8D3; border-radius: 7px; padding: 3px 8px; }
            QLabel#message-legend-customer, QLabel#message-legend-merchant { border-radius: 7px; padding: 3px 8px; }
            QLabel#message-legend-customer { color: #2F78B7; background: #EDF7FF; border: 1px solid #CFE7FA; }
            QLabel#message-legend-merchant { color: #245A92; background: #EAF3FF; border: 1px solid #C9DDF5; }
            QLabel#stream-status-live, QLabel#stream-status-sync, QLabel#stream-status-local { border-radius: 7px; padding: 3px 8px; }
            QLabel#stream-status-live { color: #14795B; background: #E8F8F0; border: 1px solid #BFE8D3; }
            QLabel#stream-status-sync { color: #8A6417; background: #FFF7E5; border: 1px solid #E9D49C; }
            QLabel#stream-status-local { color: #647A90; background: #F2F6FA; border: 1px solid #D8E4EF; }
            QPushButton#latest-button { min-height: 26px; padding: 0 9px; border-radius: 7px; color: #14795B; background: #E8F8F0; border: 1px solid #BFE8D3; }
            QPushButton#latest-button:hover { background: #D9F3E7; border-color: #8FD2B0; }
            QPushButton#workspace-review-button { color: #8A4E0B; background: #FFF5E5; border: 1px solid #E9C27E; }
            QPushButton#workspace-review-button:hover { color: #6E3D06; background: #FFECCB; border-color: #DCA54C; }
            QLabel#message-image { background: transparent; border-radius: 8px; padding: 0; }
            QLabel#message-text { background: transparent; color: #26364D; padding: 0; }
            QLabel#tag { background: #EEF6FF; border: 1px solid #CFE2F8; border-radius: 6px; padding: 4px 8px; color: #2F6EB9; }
            QFrame#order-card { background: rgba(255,255,255,0.38); border: 1px solid rgba(255,255,255,0.76); border-radius: 9px; }
            QSplitter::handle { background: #D6E7F8; width: 6px; margin: 14px 0; border-radius: 3px; }
            QSplitter::handle:hover { background: #E4B15A; }
            QPushButton { min-height: 30px; border-radius: 7px; padding: 0 12px; color: #455468; background: #F7F9FC; border: 1px solid #DCE3ED; }
            QPushButton:hover { background: #FFF4DF; border-color: #E8B45D; color: #7A4707; }
            QPushButton:disabled { color: #AAB4C1; background: #F5F7FA; border-color: #E7EBF0; }
            QLabel#muted { color: #667085; }
            QLabel#summary { color: #35618F; background: rgba(255,255,255,0.54); border: 1px solid rgba(201,221,243,0.82); border-radius: 9px; padding: 7px 11px; }
            QLabel#profile-name { color: #123766; font-size: 17px; font-weight: 750; }
            QLabel#profile-avatar { background: #E4F1FF; color: #2164A8; border: 1px solid #B9D9F5; border-radius: 24px; font-size: 17px; font-weight: 750; }
            QScrollArea#message-scroll { background: transparent; border: 0; }
            QScrollArea#message-scroll QWidget { background: transparent; }
            QScrollArea#customer-scroll { background: transparent; border: 0; }
            QScrollArea#customer-scroll > QWidget > QWidget { background: transparent; }
            QFrame#composer-card { background: rgba(255,255,255,0.40); border: 1px solid rgba(255,255,255,0.78); border-radius: 12px; }
            QFrame#composer-card QLabel#composer-title { color: #173D74; font-size: 12px; font-weight: 700; }
            QFrame#composer-card QLineEdit#reply-editor { background: rgba(255,255,255,0.72); border: 1px solid rgba(215,230,246,0.94); border-radius: 9px; padding: 10px 12px; color: #1D3F68; }
            QFrame#composer-card QLineEdit#reply-editor:focus { border: 1px solid #71ADEC; background: rgba(255,255,255,0.92); }
            QLabel#avatar { background: #1E344D; color: #FFFFFF; border-radius: 17px; font-weight: 650; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 18)
        root.setSpacing(10)
        root.addWidget(self._workspace_header())
        header = QHBoxLayout()
        header.addWidget(CaptionLabel("客户会话"))
        header.addStretch(1)
        summary = QLabel("待回复 0   ·   需人工处理 —")
        summary.setObjectName("summary")
        self.summary_label = summary
        header.addWidget(summary)
        self.btn_review = QPushButton("查看人工队列")
        self.btn_review.setObjectName("workspace-review-button")
        self.btn_review.setToolTip("打开人工复核队列，处理需要人工确认的回复")
        self.btn_review.clicked.connect(self._open_review_queue)
        header.addWidget(self.btn_review)
        self.btn_sync = QPushButton("拉取历史消息")
        self.btn_sync.clicked.connect(self._pull_history)
        header.addWidget(self.btn_sync)
        root.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        from ui.shop_sidebar import ShopSidebar
        self.shop_sidebar = ShopSidebar(self)
        self.shop_sidebar.shop_selected.connect(self._select_shop)
        splitter.addWidget(self.shop_sidebar)
        conversation_panel = self._conversation_panel()
        chat_panel = self._chat_panel()
        customer_panel = self._customer_panel()
        for panel, minimum in ((conversation_panel, 180), (chat_panel, 300), (customer_panel, 210)):
            panel.setMinimumWidth(minimum)
            splitter.addWidget(panel)
        # Match the reference workbench proportions: conversation list / chat / context.
        splitter.setSizes([210, 220, 470, 280])
        splitter.setHandleWidth(6)
        root.addWidget(splitter, 1)
        QTimer.singleShot(100, self._refresh_records_if_visible)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(5000)
        self._refresh_timer.timeout.connect(self._refresh_records_if_visible)
        self._refresh_timer.start()

    def _refresh_records_if_visible(self):
        """Hidden display polling does not need DB reads or widget reflows."""
        try:
            if self.isVisible() is not True:
                return False
        except (RuntimeError, AttributeError):
            return False
        self._load_recent_records()
        return True

    def showEvent(self, event):
        super().showEvent(event)
        # Reuse the existing refresh, which preserves selection, scroll and
        # drafts, rather than rebuilding or changing conversation identity.
        self._refresh_records_if_visible()

    def _select_shop(self, shop_id):
        self._selected_shop_id = str(shop_id or "")
        self._conversation_snapshot = None
        self._load_recent_records()

    def _open_review_queue(self):
        """Open the shared review queue while keeping the current chat intact."""
        main_window = self.window()
        monitor_view = getattr(main_window, "monitor_view", None)
        handler = getattr(monitor_view, "_open_manual_review_dialog", None)
        if callable(handler):
            try:
                handler()
            finally:
                # Resolving a review closes the modal before the next 5-second
                # poll.  Refresh now so the summary never keeps the old count.
                refresh = getattr(self, "_load_recent_records", None)
                if callable(refresh):
                    refresh()
            return
        QMessageBox.information(
            self,
            "人工复核",
            "人工复核队列暂时不可用，请先打开自动回复页面。",
        )

    def _workspace_header(self):
        """参考图的横向欢迎区：标题、实时指标和潮汐素材同一行。"""
        header = QFrame()
        header.setObjectName("workspace-header")
        header.setMinimumHeight(124)
        header.setMaximumHeight(142)
        header.setStyleSheet(
            "QFrame#workspace-header { background: rgba(255, 255, 255, 0.36); "
            "border: 1px solid rgba(255,255,255,0.84); border-radius: 16px; } "
            "QFrame#workspace-metric { background: rgba(255,255,255,0.32); "
            "border: 1px solid rgba(255,255,255,0.76); border-radius: 9px; }"
        )
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 12, 0, 12)
        layout.setSpacing(10)

        copy = QVBoxLayout()
        copy.setContentsMargins(0, 0, 0, 0)
        copy.setSpacing(1)
        greeting = BodyLabel("早上好，")
        greeting.setStyleSheet("color: #0D2E6B; font-size: 21px; font-weight: 750;")
        promise = BodyLabel("让每一次客户沟通都创造价值。")
        promise.setStyleSheet("color: #0D2E6B; font-size: 21px; font-weight: 750;")
        tagline = CaptionLabel("AI 驱动  ·  高效服务  ·  降低风险  ·  提升转化")
        tagline.setStyleSheet("color: #2E5A88; font-size: 11px;")
        copy.addWidget(greeting)
        copy.addWidget(promise)
        copy.addWidget(tagline)
        metrics = QHBoxLayout()
        metrics.setContentsMargins(0, 2, 0, 0)
        metrics.setSpacing(6)
        for key, label, value in (
            ("sessions", "当前会话", "0"),
            ("pending", "待回复", "0"),
            ("replied", "本地已处理", "—"),
            ("ingest24h", "近24小时接待", "—"),
            ("satisfaction", "客户满意度", "未接入"),
        ):
            card = QFrame()
            card.setObjectName("workspace-metric")
            card.setMinimumWidth(92)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(8, 5, 8, 5)
            card_layout.setSpacing(1)
            label_widget = CaptionLabel(label)
            if key == "replied":
                label_widget.setToolTip("收件箱状态为 REPLIED；仅表示本地流程已处理，不代表平台已确认送达")
            elif key == "ingest24h":
                label_widget.setToolTip("近24小时聊天记录里的买家消息/自动回复条数（含拼多多与抖音，原生接待链入库后持续累计）")
            value_widget = BodyLabel(value)
            value_widget.setStyleSheet("color: #102A72; font-size: 17px; font-weight: 750;")
            card_layout.addWidget(label_widget)
            card_layout.addWidget(value_widget)
            metrics.addWidget(card)
            self._workspace_kpis[key] = value_widget
        layout.addLayout(copy, 0)
        layout.addLayout(metrics, 1)
        return header

    def _set_workspace_kpis(self, sessions, pending, replied):
        if not self._workspace_kpis:
            return
        for key, value in (("sessions", sessions), ("pending", pending), ("replied", replied)):
            if value is None:
                self._workspace_kpis[key].setText("—")
            else:
                self._workspace_kpis[key].setText(str(max(0, int(value))))
        self._workspace_kpis["satisfaction"].setText("未接入")
        self._refresh_ingest_kpi()

    @staticmethod
    def _chat_record_24h_counts():
        """近24小时 chat_records 的买家消息/回复条数（跨平台）。

        原生接待链统一入库桥（P-003）写入后，此处覆盖拼多多与抖音两平台；
        读取失败返回 None，让卡片显示"—"而不是假装为零。
        """
        try:
            from datetime import datetime, timedelta
            from sqlalchemy import select, func
            from database.db_manager import db_manager
            from database.models import ChatRecord
            since = datetime.now() - timedelta(hours=24)
            with db_manager.session_scope() as session:
                rows = session.execute(
                    select(ChatRecord.role, func.count(ChatRecord.id))
                    .where(ChatRecord.created_at >= since)
                    .group_by(ChatRecord.role)
                ).all()
            counts = {str(role or ""): int(n or 0) for role, n in rows}
            return counts.get("customer", 0), counts.get("assistant", 0)
        except Exception:
            return None

    def _refresh_ingest_kpi(self):
        widget = self._workspace_kpis.get("ingest24h")
        if widget is None:
            return
        counts = self._chat_record_24h_counts()
        if counts is None:
            widget.setText("—")
        else:
            widget.setText(f"{counts[0]}/{counts[1]}")

    @staticmethod
    def _manual_review_pending_count():
        """Return the current human-review count without turning a read error into zero."""
        try:
            from core.manual_review import pending_count
            return int(pending_count(strict=True))
        except Exception:
            return None

    def _set_workspace_summary(self, pending, manual_review):
        """Keep the workspace summary aligned with the dashboard's two queues."""
        pending_text = "待回复数据不可用" if pending is None else f"待回复 {max(0, int(pending))}"
        review_text = "需人工处理 —" if manual_review is None else f"需人工处理 {max(0, int(manual_review))}"
        self.summary_label.setText(f"{pending_text}   ·   {review_text}")

    @staticmethod
    def _configured_pinduoduo_shop_ids(db_manager):
        """Return configured PDD shop IDs; ``None`` means registry read failed."""
        try:
            return {
                str(item.get("shop_id"))
                for item in db_manager.get_shops_by_channel("pinduoduo")
                if item.get("shop_id")
            }
        except Exception:
            return None

    @staticmethod
    def _inbox_truth_kpis():
        """直接从收件箱真实状态取 KPI，避免消息窗口截断导致的待回复虚高。

        返回 (pending, replied, active_sessions_24h)。任一环节失败返回 None，
        让上层显示“—”或“数据暂不可用”，不使用窗口截断数据估算。
        """
        try:
            from datetime import datetime, timedelta
            from sqlalchemy import select, func
            from database.db_manager import db_manager
            from database.models import MessageInbox
            valid_shop_ids = CustomerWorkspaceUI._configured_pinduoduo_shop_ids(db_manager)
            if valid_shop_ids is None:
                return None, None, None
            scope = [
                MessageInbox.channel == "pinduoduo",
                MessageInbox.source != "cdp_dom",
            ]
            if valid_shop_ids is not None:
                scope.append(MessageInbox.shop_id.in_(valid_shop_ids))
            with db_manager.session_scope() as session:
                pending = session.execute(
                    select(func.count(MessageInbox.id)).where(
                        *scope,
                        MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY"))
                    )
                ).scalar() or 0
                replied = session.execute(
                    select(func.count(MessageInbox.id)).where(
                        *scope,
                        MessageInbox.status == "REPLIED",
                    )
                ).scalar() or 0
                since = datetime.now() - timedelta(hours=24)
                # ``func.concat`` is not implemented by SQLite (the local
                # app database), so the previous expression raised and made
                # every KPI fall back to the truncated chat window.  Count
                # distinct shop/buyer pairs through a portable subquery
                # instead; this also avoids collisions when an identifier
                # itself contains ``|``.
                active_pairs = (
                    select(MessageInbox.shop_id, MessageInbox.buyer_id)
                    .where(*scope, MessageInbox.received_at >= since)
                    .distinct()
                    .subquery()
                )
                active = session.execute(
                    select(func.count()).select_from(active_pairs)
                ).scalar() or 0
            return int(pending), int(replied), int(active)
        except Exception:
            return None, None, None

    @staticmethod
    def _load_inbox_pending_map(db_manager, valid_shop_ids=_SHOP_IDS_UNSET):
        """返回 {(shop_id, buyer_id, conversation_id): 未完成处理条数}。

        会话列表的"待回复 N 条"标签与"待回复"筛选都以此为准，
        不再用消息窗口尾巴数（窗口截断会把已回复会话误判为待回复）。
        """
        try:
            from sqlalchemy import select, func
            from database.models import MessageInbox
            scope = [
                MessageInbox.channel == "pinduoduo",
                MessageInbox.source != "cdp_dom",
            ]
            if valid_shop_ids is None:
                raise RuntimeError("拼多多店铺注册表不可用")
            if valid_shop_ids is not _SHOP_IDS_UNSET:
                scope.append(MessageInbox.shop_id.in_(set(valid_shop_ids)))
            with db_manager.session_scope() as session:
                rows = session.execute(
                    select(MessageInbox.shop_id, MessageInbox.buyer_id,
                           MessageInbox.conversation_id,
                           func.count(MessageInbox.id))
                    .where(*scope, MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY")))
                    .group_by(
                        MessageInbox.shop_id,
                        MessageInbox.buyer_id,
                        MessageInbox.conversation_id,
                    )
                ).all()
            return {
                (str(shop or ""), str(buyer or ""), str(conversation or "")): int(n or 0)
                for shop, buyer, conversation, n in rows
            }
        except Exception as exc:
            # An unavailable Inbox must not look like an empty queue. Let the
            # caller render its explicit data-unavailable state instead of
            # labeling every conversation as already replied.
            raise RuntimeError("读取 Inbox 待回复统计失败") from exc

    @staticmethod
    def _pending_count_for_conversation(pending_map, conversation_key):
        """按左侧会话键读取待回复数；数据不可用时返回 None。"""
        if pending_map is None:
            return None
        key = tuple(conversation_key or ())
        if len(key) < 2:
            return 0
        identity = (str(key[0]), str(key[1]))
        conversation_id = str((key[2] if len(key) > 2 else "") or "")
        return int(pending_map.get((*identity, conversation_id), 0) or 0)

    def _panel(self, title):
        panel = GlassPanel(accent=TOKENS.blue)
        panel.setObjectName("customer-panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        layout.addWidget(BodyLabel(title))
        return panel, layout

    def _conversation_panel(self):
        panel, layout = self._panel("会话列表")
        filters = QHBoxLayout()
        for name, filter_key in (("全部", "all"), ("待回复", "pending")):
            button = PushButton(name)
            button.setCheckable(True)
            button.setChecked(filter_key == self._conversation_filter)
            button.setToolTip("显示全部会话" if filter_key == "all" else "只显示最后一条仍待回复的会话")
            button.clicked.connect(lambda checked=False, key=filter_key: self._set_conversation_filter(key))
            self._conversation_filter_buttons[filter_key] = button
            filters.addWidget(button)
        layout.addLayout(filters)
        search = LineEdit()
        search.setPlaceholderText("搜索客户、店铺或会话内容")
        search.setClearButtonEnabled(True)
        search.setMinimumHeight(34)
        search.textChanged.connect(self._on_conversation_search_changed)
        self.search_input = search
        layout.addWidget(search)
        conversations = QListWidget()
        self.conversations_list = conversations
        conversations.setItemDelegate(ConversationItemDelegate(conversations))
        conversations.setWordWrap(True)
        conversations.setUniformItemSizes(False)
        conversations.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        conversations.setTextElideMode(Qt.TextElideMode.ElideRight)
        empty_item = QListWidgetItem("暂无真实会话\n请先让拼多多店铺账号上线并接收消息")
        empty_item.setData(Qt.ItemDataRole.UserRole, None)
        conversations.addItem(empty_item)
        conversations.currentRowChanged.connect(self._on_conversation_changed)
        conversations.setCurrentRow(0)
        layout.addWidget(conversations, 1)
        return panel

    def _set_conversation_filter(self, filter_key):
        """切换会话筛选并保留可恢复的当前会话。"""
        filter_key = str(filter_key or "all")
        if filter_key not in {"all", "pending"}:
            filter_key = "all"
        self._conversation_filter = filter_key
        for key, button in self._conversation_filter_buttons.items():
            button.blockSignals(True)
            button.setChecked(key == filter_key)
            button.blockSignals(False)
        self._conversation_snapshot = None
        self._load_recent_records()

    def _on_conversation_search_changed(self, text):
        self._conversation_search = str(text or "").strip().casefold()
        self._conversation_snapshot = None
        self._load_recent_records()

    @staticmethod
    def _safe_customer_name(value):
        raw = str(value or "").strip()
        if not raw or raw.casefold() in {
            "buyer", "customer", "unknown", "none", "null", "undefined", "未识别", "-1", "0", "4"
        }:
            return "未识别客户"
        return f"客户 {raw}"

    @staticmethod
    def _safe_shop_name(value):
        raw = str(value or "").strip()
        if not raw or raw.casefold() in {
            "shop", "shop-name", "unknown", "none", "null", "undefined", "未匹配店铺", "-1", "0"
        }:
            return "未匹配店铺"
        return raw

    @classmethod
    def _conversation_matches(cls, conversation_key, record, records, *, filter_key="all", search="", shop_name=""):
        """Return whether a conversation belongs in the current list view.

        pending 筛选由上层的 Inbox 状态 map 做最终裁决。这里不能按
        ``record`` 的尾消息角色提前排除：本地商家回复可能比 Inbox 的
        未处理客户消息更新，导致真实待回复会话被隐藏。
        """
        search = str(search or "").strip().casefold()
        if not search:
            return True
        customer_uid = str(conversation_key[1] if len(conversation_key) > 1 else "")
        conversation_id = str((conversation_key[2] if len(conversation_key) > 2 else "") or "")
        preview = cls._display_content(record.content)
        haystack = " ".join((customer_uid, conversation_id, str(shop_name or ""), preview)).casefold()
        return search in haystack

    def _empty_conversation_item(self, message=None):
        if message is None:
            if self._conversation_search:
                message = f"没有找到包含“{self._conversation_search}”的会话"
            elif self._conversation_filter == "pending":
                message = "暂无待回复会话"
            else:
                message = "暂无真实会话\n请先让拼多多店铺账号上线并接收消息"
        item = QListWidgetItem(message)
        item.setData(Qt.ItemDataRole.UserRole, None)
        return item

    def _pull_history(self):
        """显式拉取平台增量消息，再刷新本地会话列表。"""
        if self._history_sync_worker and self._history_sync_worker.isRunning():
            return
        self.btn_sync.setText("拉取中...")
        self.btn_sync.setEnabled(False)
        try:
            from database.db_manager import db_manager
            accounts = [
                account for account in db_manager.get_all_accounts_with_details()
                if str(account.get("channel_name") or "").casefold() == "pinduoduo"
                and account.get("shop_id")
                and account.get("user_id")
                and account.get("cookies")
            ]
            # One explicit sync per shop is enough; prefer an online account
            # when several saved accounts point at the same shop.
            selected = {}
            for account in accounts:
                key = str(account.get("shop_id"))
                current = selected.get(key)
                if current is None or (bool(account.get("status")) and not bool(current.get("status"))):
                    selected[key] = account
            accounts = list(selected.values())
            if not accounts:
                self._load_recent_records()
                self.btn_sync.setText("暂无可同步账号")
                self.btn_sync.setEnabled(True)
                QTimer.singleShot(2000, lambda: self.btn_sync.setText("拉取历史消息"))
                return

            worker = _HistorySyncWorker(accounts, self)
            self._history_sync_worker = worker
            worker.completed.connect(self._on_history_sync_completed)
            worker.failed.connect(self._on_history_sync_failed)
            worker.finished.connect(worker.deleteLater)
            worker.start()
        except Exception as exc:
            self._on_history_sync_failed(str(exc))

    def _on_history_sync_completed(self, results):
        recovered = sum(int(getattr(item, "recovered", 0) or 0) for item in results or [])
        unknown = sum(1 for item in results or [] if str(getattr(item, "platform_state", "")) == "UNKNOWN")
        failed = sum(int(getattr(item, "failed", 0) or 0) for item in results or [])
        if recovered and (failed or unknown):
            details = [f"新增 {recovered} 条"]
            if failed:
                details.append(f"失败 {failed} 条")
            if unknown:
                details.append(f"{unknown} 店状态未知")
            self.btn_sync.setText("同步部分完成，" + "，".join(details))
        elif recovered:
            self.btn_sync.setText(f"同步完成，新增 {recovered} 条")
        elif failed:
            self.btn_sync.setText("同步失败，请查看日志")
        elif unknown:
            self.btn_sync.setText("平台状态未知")
        else:
            self.btn_sync.setText("同步完成，无新增")
        self._conversation_snapshot = None
        self._load_recent_records()
        self.btn_sync.setEnabled(True)
        QTimer.singleShot(2500, lambda: self.btn_sync.setText("拉取历史消息"))
        self._history_sync_worker = None

    def _on_history_sync_failed(self, error):
        self.logger.warning(f"历史消息同步失败: {error}")
        self.btn_sync.setText("同步失败，请查看日志")
        self.btn_sync.setEnabled(True)
        QTimer.singleShot(2500, lambda: self.btn_sync.setText("拉取历史消息"))
        self._history_sync_worker = None

    def _load_recent_records(self):
        """刷新真实记录；短暂读取失败时保留画面、选择和草稿。"""
        # Refreshing the list and message history does not touch the composer.
        # Keep polling while a draft is being edited so new platform messages
        # remain visible; switching conversations clears the draft explicitly.
        previous_shop_names = self._shop_names
        previous_pending_map = self.__dict__.get("_inbox_pending_map")
        try:
            from database.chat_record_service import ChatRecordService
            from database.db_manager import db_manager
            shop_registry_available = True
            try:
                self._shop_names = {
                    str(item.get("shop_id")): str(item.get("shop_name") or "")
                    for item in db_manager.get_shops_by_channel("pinduoduo")
                }
            except Exception:
                self._shop_names = {}
                shop_registry_available = False
            if not shop_registry_available:
                raise RuntimeError("拼多多店铺注册表不可用")
            valid_shop_ids = set(self._shop_names)
            # ChatRecord is a legacy learning table and has no platform
            # message/conversation identifiers.  Inbox is the authoritative
            # source for inbound messages, especially images/cards that are
            # intentionally not sent to AI.  Merge both sources below while
            # keeping the existing learning records as a compatibility
            # fallback.
            records = ChatRecordService().list_records(limit=300, strict=True)
            inbox_records = self._load_inbox_records(
                db_manager, limit=500, valid_shop_ids=valid_shop_ids
            )
            # 会话级真实待回复数（RECEIVED/PROCESSING/RETRY），用于会话标签和筛选，与顶部 KPI 同口径。
            self._inbox_pending_map = self._load_inbox_pending_map(
                db_manager, valid_shop_ids=valid_shop_ids
            )
            # 人工复核是独立队列：它可能包含已经发送但需要人工确认的 AI
            # 回复，不能并入 Inbox 的“待回复”数，但应在同一处明确展示。
            manual_review_pending = self._manual_review_pending_count()
            self._workspace_data_stale = False
            latest = {}
            grouped_raw = {}
            inbox_by_identity = {}
            conversation_keys = {}
            conversation_latest = {}

            for record in inbox_records:
                identity = (str(record.shop_key or ""), str(record.customer_uid or ""))
                conversation_id = str(getattr(record, "conversation_id", "") or "")
                key = (*identity, conversation_id)
                grouped_raw.setdefault(key, []).append(record)
                inbox_by_identity.setdefault(identity, []).append(record)
                conversation_keys.setdefault(identity, set()).add(key)
                current_stamp = self._timestamp_float(record)
                if current_stamp > conversation_latest.get(key, 0.0):
                    conversation_latest[key] = current_stamp

            for record in records:
                identity = (str(record.shop_key or ""), str(record.customer_uid or ""))
                key = (*identity, "")
                if valid_shop_ids and identity[0] not in valid_shop_ids:
                    continue
                if key[1] in {"", "-1", "4"} or not self._display_content(record.content):
                    continue
                # Prefer the Inbox copy of inbound messages.  It carries the
                # stable platform id and conversation id, so retaining both
                # rows would show the same customer message twice.
                if record.role == "customer" and self._matches_inbox_record(record, inbox_by_identity.get(identity, [])):
                    continue
                target_key = self._assign_conversation_key(identity, record, conversation_keys, conversation_latest)
                grouped_raw.setdefault(target_key, []).append(record)

            # ChatRecord deliberately has no platform message id (it is also
            # used by the learning page).  A reconnect can therefore leave the
            # same websocket event in this UI table twice.  De-duplicate only
            # an exact same role/content pair arriving within one second; a
            # real repeated customer message later in the conversation stays.
            grouped = {
                key: self._dedupe_records(items)
                for key, items in grouped_raw.items()
            }
            grouped = {key: items for key, items in grouped.items() if items}

            # A pending Inbox row can legitimately have no renderable
            # content (for example, a platform payload that has not been
            # decoded yet) or can fall outside the bounded Inbox preview.
            # Keep such a real queue entry discoverable with an explicit
            # placeholder instead of showing its count only in the KPI.
            for pending_key, pending_count in (self._inbox_pending_map or {}).items():
                if not pending_count or pending_key in grouped:
                    continue
                if len(pending_key) < 2 or not pending_key[0] or not pending_key[1]:
                    continue
                shop_key, customer_uid = str(pending_key[0]), str(pending_key[1])
                conversation_id = str(pending_key[2] if len(pending_key) > 2 else "")
                grouped[pending_key] = [SimpleNamespace(
                    id=f"pending-{shop_key}-{customer_uid}-{conversation_id}",
                    role="customer",
                    content="[待处理消息]",
                    shop_key=shop_key,
                    shop_name=self._shop_names.get(shop_key, ""),
                    customer_uid=customer_uid,
                    conversation_id=conversation_id,
                    created_at=None,
                    source="inbox_pending",
                    inbox_status="RECEIVED",
                    reply_status="",
                )]
            latest = {}
            for key, items in grouped.items():
                # 优先找最新的客户消息作为预览
                customer_records = [r for r in items if getattr(r, "role", "") == "customer"]
                if customer_records:
                    latest[key] = customer_records[0]
                else:
                    latest[key] = items[0]
            if not latest:
                self.records_by_customer = {}
                self._conversation_snapshot = None
                truth_pending, truth_replied, truth_sessions = self._inbox_truth_kpis()
                self._set_workspace_kpis(truth_sessions, truth_pending, truth_replied)
                self._set_workspace_summary(truth_pending, manual_review_pending)
                blocked = self.conversations_list.blockSignals(True)
                try:
                    self.conversations_list.clear()
                    self.conversations_list.addItem(self._empty_conversation_item())
                    self.conversations_list.setCurrentRow(0)
                finally:
                    self.conversations_list.blockSignals(blocked)
                self._on_conversation_changed(0)
                self._refresh_composer_actions()
                return
            current_key = self._selected_conversation_key
            ordered = sorted(
                latest.items(),
                key=lambda pair: self._record_sort_key(pair[1]),
                reverse=True,
            )
            ordered = [
                (conversation_key, record)
                for conversation_key, record in ordered
                if (not self.__dict__.get("_selected_shop_id", "") or str(conversation_key[0]) == self._selected_shop_id)
                and self._conversation_matches(
                    conversation_key,
                    record,
                    grouped.get(conversation_key, []),
                    filter_key=self._conversation_filter,
                    search=self._conversation_search,
                shop_name=self._safe_shop_name(
                    self._shop_names.get(str(record.shop_key)) or record.shop_name or record.shop_key
                ),
                )
            ]
            # "待回复"筛选：只保留收件箱未完成状态数 > 0 的会话（与顶部 KPI 同口径）。
            if self._conversation_filter == "pending":
                pending_map = getattr(self, "_inbox_pending_map", None)
                ordered = [
                    (k, rec) for (k, rec) in ordered
                    if self._pending_count_for_conversation(pending_map, k) is None
                    or self._pending_count_for_conversation(pending_map, k) > 0
                ]
                # Pending view is a queue: every unresolved conversation must
                # remain findable, even when the all-conversations view is
                # capped for readability.
            else:
                ordered = ordered[:30]
            # Never evict the chat the operator is currently reading merely
            # because more new conversations arrived.  Keep the selected row
            # at the end of the visible list so the next poll can restore it
            # instead of silently switching to row 0.
            current_matches = current_key in latest
            if current_matches and self.__dict__.get("_selected_shop_id", ""):
                current_matches = str(current_key[0]) == self._selected_shop_id
            if current_matches and self._conversation_filter == "pending":
                pending_map = getattr(self, "_inbox_pending_map", None)
                pending_count = self._pending_count_for_conversation(pending_map, current_key)
                current_matches = pending_count is None or pending_count > 0
            if current_matches:
                current_matches = self._conversation_matches(
                    current_key,
                    latest[current_key],
                    grouped.get(current_key, []),
                    filter_key=self._conversation_filter,
                    search=self._conversation_search,
                    shop_name=self._safe_shop_name(
                        self._shop_names.get(str(latest[current_key].shop_key))
                        or latest[current_key].shop_name
                        or latest[current_key].shop_key
                    ),
                )
            if current_matches and all(key != current_key for key, _ in ordered):
                ordered.append((current_key, latest[current_key]))
            rows = []
            for conversation_key, record in ordered:
                shop_key, customer_uid = conversation_key[:2]
                conversation_id = conversation_key[2] if len(conversation_key) > 2 else ""
                shop = self._safe_shop_name(
                    self._shop_names.get(str(record.shop_key)) or record.shop_name or record.shop_key
                )
                customer_label = self._safe_customer_name(customer_uid)
                preview = self._display_content(record.content).replace("\n", " ")[:44]
                # 待回复条数以收件箱未完成状态为准（与顶部 KPI 同口径），
                # 不再从消息窗口尾巴数（窗口截断会把已回复会话误判为待回复）。
                pending_count = self._pending_count_for_conversation(
                    getattr(self, "_inbox_pending_map", None), conversation_key
                )
                if pending_count is None:
                    waiting = "待回复数据不可用"
                elif pending_count:
                    waiting = f"待回复 {pending_count} 条"
                else:
                    waiting = self._conversation_status_label(grouped.get(conversation_key, []))
                stamp = getattr(record, "created_at", None)
                try:
                    stamp_text = stamp.strftime("%H:%M") if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp)).strftime("%H:%M")
                except Exception:
                    stamp_text = ""
                # Keep the list readable at a glance.  Platform conversation
                # identifiers remain available in the item's tooltip and data
                # payload, rather than competing with the customer message.
                rows.append((conversation_key, f"{customer_label}\n{shop} · {waiting}\n{preview}", {
                    "customer": customer_label,
                    "shop": shop,
                    "preview": preview or "暂无文字消息",
                    "status": waiting,
                    "time": stamp_text,
                    "uid": customer_uid,
                    "conversation_id": conversation_id,
                    "unread": int(pending_count) if isinstance(pending_count, int) and pending_count > 0 else 0,
                }))

            # Include every field visible in the delegate, including the
            # timestamp.  Otherwise a same-text message arriving later leaves
            # the left list showing a stale time even though the chat pane is
            # refreshed correctly.
            snapshot = tuple(
                (key, text, str(payload.get("time") or ""), str(payload.get("status") or ""))
                for key, text, payload in rows
            )
            self.records_by_customer = grouped
            # KPI 直接取收件箱真实状态：窗口尾巴数会把历史已回复会话误判为待回复。
            # 读取失败时保持未知，不能用当前截断窗口反推出看似准确的数字。
            truth_pending, truth_replied, truth_sessions = self._inbox_truth_kpis()
            pending_total = truth_pending
            replied_total = truth_replied
            sessions_total = truth_sessions
            self._set_workspace_kpis(sessions_total, pending_total, replied_total)
            if snapshot == self._conversation_snapshot:
                # Keep the current row and scroll position untouched.  We still
                # refresh records_by_customer above so opening the selected chat
                # immediately uses the newest deduplicated history.
                self._set_workspace_summary(pending_total, manual_review_pending)
                # A late-arriving message can change the selected conversation
                # without changing its list preview (for example, an image
                # URL or an older event).  Refresh only that panel when its
                # actual record signature changed; this avoids both stale
                # history and needless 5-second reflows.
                if current_key in grouped:
                    selected_signature = self._records_signature(grouped[current_key])
                    if selected_signature != self._selected_records_signature:
                        selected_records = grouped[current_key]
                        self._update_conversation_identity(current_key, selected_records)
                        self._render_records(selected_records, preserve_scroll=True)
                        self._selected_records_signature = selected_signature
                        context_tabs = self.__dict__.get("context_tabs")
                        if context_tabs is not None:
                            context_tabs.select_conversation(current_key, selected_records)
                self._refresh_composer_actions()
                return

            self._conversation_snapshot = snapshot
            self.conversations_list.blockSignals(True)
            self.conversations_list.clear()
            if rows:
                for conversation_key, text, payload in rows:
                    item = QListWidgetItem(text)
                    item.setData(Qt.ItemDataRole.UserRole, conversation_key)
                    item.setData(Qt.ItemDataRole.UserRole + 1, payload)
                    conversation_id = str(payload.get("conversation_id") or "")
                    status = str(payload.get("status") or "回复状态未知")
                    tooltip_lines = [f"状态：{status}", f"最新消息：{payload.get('preview') or '暂无文字消息'}"]
                    if conversation_id:
                        tooltip_lines.insert(0, f"平台会话：{conversation_id}")
                    item.setToolTip("\n".join(tooltip_lines))
                    self.conversations_list.addItem(item)
            else:
                self.conversations_list.addItem(self._empty_conversation_item())
            self._set_workspace_summary(pending_total, manual_review_pending)
            restore_row = 0
            for index in range(self.conversations_list.count()):
                if self.conversations_list.item(index).data(Qt.ItemDataRole.UserRole) == current_key:
                    restore_row = index
                    break
            self.conversations_list.setCurrentRow(restore_row)
            self.conversations_list.blockSignals(False)
            self._on_conversation_changed(restore_row)
            self._refresh_composer_actions()
        except Exception as exc:
            # A failed read is not an empty conversation.  Retain the last
            # rendered snapshot so recovery cannot switch customer or clear
            # an unsent reply.  Unavailable data is visibly marked as stale.
            if not self.__dict__.get("_workspace_data_stale", False):
                self.logger.warning("会话刷新失败，保留上次内容：{}", exc)
            self._workspace_data_stale = True
            self._shop_names = previous_shop_names
            self._inbox_pending_map = previous_pending_map
            self._set_workspace_kpis(None, None, None)
            has_snapshot = bool(self.records_by_customer)
            self.summary_label.setText(
                "刷新失败 · 保留上次内容，正在自动重试" if has_snapshot
                else "暂时无法读取会话 · 正在自动重试"
            )
            if not has_snapshot:
                self._conversation_snapshot = None
                blocked = self.conversations_list.blockSignals(True)
                try:
                    self.conversations_list.clear()
                    self.conversations_list.addItem(self._empty_conversation_item("暂时无法读取聊天记录\n正在自动重试"))
                    self.conversations_list.setCurrentRow(0)
                finally:
                    self.conversations_list.blockSignals(blocked)
            self._refresh_composer_actions()
            return

    def _load_inbox_records(self, db_manager, limit=500, valid_shop_ids=_SHOP_IDS_UNSET):
        """Return inbound Inbox rows as UI records without mutating storage.

        Inbox rows are the only local records that retain the platform
        conversation/message identifiers.  A small adapter object keeps the
        existing QWidget rendering code and legacy ChatRecord learning page
        unchanged.
        """
        try:
            from sqlalchemy import select
            from database.models import MessageInbox

            with db_manager.session_scope() as session:
                stmt = (
                    # Select scalar columns instead of ORM instances.  The
                    # shared session_scope commits/closes on exit and its
                    # default expire-on-commit behavior would otherwise
                    # detach rows before the UI adapter reads them.
                    select(
                        MessageInbox.id,
                        MessageInbox.shop_id,
                        MessageInbox.buyer_id,
                        MessageInbox.conversation_id,
                        MessageInbox.platform_message_id,
                        MessageInbox.message_timestamp,
                        MessageInbox.message_content,
                        MessageInbox.received_at,
                        MessageInbox.created_at,
                        MessageInbox.source,
                        MessageInbox.status,
                        MessageInbox.reply_status,
                    )
                    .where(
                        MessageInbox.channel == "pinduoduo",
                        MessageInbox.source != "cdp_dom",
                    )
                    .order_by(MessageInbox.received_at.desc(), MessageInbox.id.desc())
                    .limit(int(limit))
                )
                if valid_shop_ids is None:
                    raise RuntimeError("拼多多店铺注册表不可用")
                if valid_shop_ids is not _SHOP_IDS_UNSET:
                    stmt = stmt.where(MessageInbox.shop_id.in_(set(valid_shop_ids)))
                rows = list(session.execute(stmt).mappings())
        except Exception as exc:
            raise RuntimeError("读取消息 Inbox 失败") from exc

        result = []
        for row in rows:
            shop_id = str(row["shop_id"] or "")
            buyer_id = str(row["buyer_id"] or "")
            if not shop_id or buyer_id in {"", "-1", "4"}:
                continue
            content = str(row["message_content"] or "")
            if not self._display_content(content):
                continue
            from database.inbox_service import is_system_notice
            role = "system" if is_system_notice(content) else "customer"
            result.append(SimpleNamespace(
                id=f"inbox-{row['id']}",
                role=role,
                content=content,
                shop_key=shop_id,
                shop_name=self._shop_names.get(shop_id, ""),
                customer_uid=buyer_id,
                conversation_id=str(row["conversation_id"] or ""),
                platform_message_id=str(row["platform_message_id"] or ""),
                created_at=row["message_timestamp"] or row["received_at"] or row["created_at"],
                received_at=row["received_at"],
                source=str(row["source"] or ""),
                inbox_status=str(row["status"] or ""),
                reply_status=str(row["reply_status"] or ""),
            ))
        return result

    @classmethod
    def _timestamp_float(cls, record):
        return cls._record_sort_key(record)[0]

    @classmethod
    def _matches_inbox_record(cls, record, inbox_records):
        """Detect the same inbound message already represented in Inbox."""
        signature = cls._content_signature(getattr(record, "content", ""))
        created = cls._timestamp_float(record)
        for inbox_record in inbox_records:
            if cls._content_signature(getattr(inbox_record, "content", "")) != signature:
                continue
            if abs(created - cls._timestamp_float(inbox_record)) <= 15.0:
                return True
        return False

    @classmethod
    def _assign_conversation_key(cls, identity, record, conversation_keys, conversation_latest=None):
        """Attach legacy records to the best known platform conversation."""
        keys = list(conversation_keys.get(identity, set()))
        if len(keys) <= 1:
            return keys[0] if keys else (*identity, "")
        record_time = cls._timestamp_float(record)
        # Prefer the latest conversation that had already received a message
        # by the time this legacy row was written; otherwise use the newest
        # known conversation.  This prevents cross-session interleaving while
        # remaining deterministic for old rows without conversation_id.
        latest = conversation_latest or {}
        eligible = [key for key in keys if latest.get(key, 0.0) <= record_time]
        pool = eligible or keys
        return max(pool, key=lambda key: latest.get(key, 0.0))

    @staticmethod
    def _record_sort_key(record):
        """Return a deterministic newest-first key for ORM records."""
        value = getattr(record, "created_at", None)
        if isinstance(value, datetime):
            # SQLite timestamps are naive local datetimes in this project;
            # ordering by the value itself avoids timezone conversions.
            stamp = value.timestamp()
        else:
            try:
                stamp = datetime.fromisoformat(str(value)).timestamp()
            except Exception:
                stamp = 0.0
        try:
            row_id = int(getattr(record, "id", 0) or 0)
        except Exception:
            row_id = 0
        return stamp, row_id

    @staticmethod
    def _content_signature(value):
        """Stable signature for duplicate detection without exposing raw JSON."""
        text = str(value or "").strip()
        try:
            parsed = json.loads(text)
            return json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except Exception:
            return re.sub(r"\s+", " ", text)

    @classmethod
    def _dedupe_records(cls, records):
        ordered = sorted(records, key=cls._record_sort_key, reverse=True)
        seen = {}
        result = []
        for record in ordered:
            signature = (str(getattr(record, "role", "")), cls._content_signature(getattr(record, "content", "")))
            previous = seen.get(signature)
            if previous is not None:
                current_ts = cls._record_sort_key(record)[0]
                previous_ts = cls._record_sort_key(previous)[0]
                if abs(previous_ts - current_ts) <= 1.0:
                    continue
            seen[signature] = record
            result.append(record)
        return result

    @classmethod
    def _records_signature(cls, records):
        """Return a stable, compact signature for the currently rendered chat."""
        return tuple(
            (
                str(getattr(record, "role", "")),
                cls._content_signature(getattr(record, "content", "")),
                cls._record_sort_key(record),
                str(getattr(record, "source", "") or ""),
                str(getattr(record, "inbox_status", "") or "").upper(),
                str(getattr(record, "reply_status", "") or "").upper(),
                str(getattr(record, "platform_message_id", "") or ""),
                str(getattr(record, "conversation_id", "") or ""),
            )
            for record in records
        )

    @staticmethod
    def _pending_count(records):
        pending = 0
        for message in reversed(records):
            if message.role == "customer":
                pending += 1
            elif message.role in {"assistant", "human"}:
                pending = 0
        return pending

    @staticmethod
    def _display_content(value):
        """把原始消息转换为可读摘要，不再把列表显示成 JSON 字符串。"""
        return display_content(value)

    @staticmethod
    def _media_url(value):
        urls = media_urls(value)
        return urls[0] if urls else None

    @staticmethod
    def _find_media_url(value):
        """Find an image URL in nested card/image payloads."""
        keys = ("image_url", "img_url", "thumb_url", "goods_thumb_url", "url", "pic_url", "picture")
        if isinstance(value, dict):
            for key in keys:
                candidate = value.get(key)
                if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
                    return candidate
            for child in value.values():
                found = CustomerWorkspaceUI._find_media_url(child)
                if found:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = CustomerWorkspaceUI._find_media_url(child)
                if found:
                    return found
        elif isinstance(value, str) and value.startswith(("http://", "https://")):
            lowered = value.lower()
            if any(token in lowered for token in (".jpg", ".jpeg", ".png", ".webp", "/image", "/pic")):
                return value
        return None

    def _image_label(self, url):
        label = QLabel()
        label.setObjectName("message-image")
        label.setToolTip(url)
        label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText("图片加载中…")
        label.setMinimumSize(QSize(180, 48))
        label.setMaximumSize(QSize(260, 320))
        self._media_labels.setdefault(str(url), []).append(weakref.ref(label))
        self._media_loader.request(str(url))
        return label

    def _on_media_loaded(self, url, data):
        pixmap = QPixmap()
        if not pixmap.loadFromData(data):
            self._on_media_failed(url, "图片格式无法识别")
            return
        scaled = pixmap.scaled(
            QSize(260, 320),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        labels = self._media_labels.get(str(url), [])
        alive = []
        for ref in labels:
            label = ref()
            if label is None:
                continue
            alive.append(ref)
            label.setText("")
            label.setPixmap(scaled)
            label.setFixedSize(scaled.size())
        if alive:
            self._media_labels[str(url)] = alive
        else:
            self._media_labels.pop(str(url), None)

    def _on_media_failed(self, url, reason):
        labels = self._media_labels.pop(str(url), [])
        safe_url = html.escape(str(url), quote=True)
        for ref in labels:
            label = ref()
            if label is None:
                continue
            label.setMinimumSize(QSize(180, 32))
            label.setMaximumSize(QSize(460, 60))
            label.setOpenExternalLinks(True)
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(f'<a href="{safe_url}">[图片加载失败，点击打开]</a>')
            label.setToolTip(str(reason or "图片加载失败"))

    def closeEvent(self, event):
        context_tabs = self.__dict__.get("context_tabs")
        if context_tabs is not None and any(worker.isRunning() for worker in context_tabs.workers):
            event.ignore()
            return
        if hasattr(self, "_media_loader"):
            self._media_loader.dispose()
        super().closeEvent(event)

    @staticmethod
    def _dispose_layout_items(layout):
        """Detach and dispose every item, including nested row layouts.

        ``QVBoxLayout.takeAt`` returns a QLayoutItem for an embedded
        QHBoxLayout, so deleting only ``item.widget()`` leaves the old row and
        its children alive.  The poller then appends a second copy on every
        refresh and Qt paints the rows on top of each other.  Recurse through
        nested layouts and detach widgets before scheduling deletion.
        """
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
                continue
            child_layout = item.layout()
            if child_layout is not None:
                CustomerWorkspaceUI._dispose_layout_items(child_layout)
                child_layout.deleteLater()

    def _clear_message_layout(self):
        if hasattr(self, "message_layout"):
            if hasattr(self, "_media_labels"):
                self._media_labels.clear()
            self._dispose_layout_items(self.message_layout)

    def _on_conversation_changed(self, row):
        if row < 0 or row >= self.conversations_list.count():
            return
        conversation_key = self.conversations_list.item(row).data(Qt.ItemDataRole.UserRole)
        previous_key = self._selected_conversation_key
        self._selected_conversation_key = conversation_key
        if previous_key != conversation_key and getattr(self, "_draft_dirty", False):
            self._clear_draft_for_conversation_change()
        records = self.records_by_customer.get(conversation_key, [])
        self._update_conversation_identity(conversation_key, records)
        self._selected_records_signature = self._records_signature(records)
        self._render_records(records, preserve_scroll=(previous_key == conversation_key))
        self._refresh_pause_button()
        context_tabs = self.__dict__.get("context_tabs")
        if context_tabs is not None:
            context_tabs.select_conversation(conversation_key, records)

    def _pause_key(self, conversation_key):
        """把会话键归一化为可哈希的暂停标识。"""
        if not isinstance(conversation_key, tuple):
            return None
        shop_id, customer_uid = str(conversation_key[0]), str(conversation_key[1])
        conversation_id = str(conversation_key[2]) if len(conversation_key) > 2 else ""
        return (shop_id, customer_uid, conversation_id)

    def _toggle_pause_conversation(self):
        """暂停 / 恢复当前会话的自动回复。"""
        key = self._pause_key(self._selected_conversation_key)
        if key is None:
            return
        from core import conversation_pause
        paused = conversation_pause.toggle(key[0], key[1], key[2])
        if paused:
            self.logger.info("会话人工接管（暂停自动回复）: shop=%s customer=%s", key[0], key[1])
        else:
            self.logger.info("会话恢复自动接待: shop=%s customer=%s", key[0], key[1])
        self._refresh_pause_button()

    def _refresh_pause_button(self):
        """按当前会话是否暂停刷新按钮文字与样式。"""
        if not hasattr(self, "pause_conversation_btn"):
            return
        from core import conversation_pause
        key = self._pause_key(self._selected_conversation_key)
        paused = key is not None and conversation_pause.is_paused(key[0], key[1], key[2])
        if paused:
            self.pause_conversation_btn.setText("恢复接待")
            self.pause_conversation_btn.setToolTip("恢复该会话的自动回复")
            self.pause_conversation_btn.setStyleSheet(
                "background:#F5222D; color:white; border:none; border-radius:6px; padding:6px 14px;")
        else:
            self.pause_conversation_btn.setText("暂停接待")
            self.pause_conversation_btn.setToolTip("暂停该会话的自动回复，由人工接管")
            self.pause_conversation_btn.setStyleSheet("")

    def is_conversation_paused(self, shop_id, customer_uid, conversation_id=""):
        """供自动回复链路查询：该会话是否被人工接管。"""
        from core import conversation_pause
        return conversation_pause.is_paused(shop_id, customer_uid, conversation_id)

    def _update_conversation_identity(self, conversation_key, records):
        if not isinstance(conversation_key, tuple):
            return
        shop_id, customer_uid = conversation_key[:2]
        conversation_id = conversation_key[2] if len(conversation_key) > 2 else ""
        latest = records[0] if records else None
        # Use the same conversation-level outcome as the left list.  This
        # keeps system-only notices and merchant-only legacy records from
        # appearing as an unexplained "reply status unknown" in the header.
        platform_sync = CustomerWorkspaceUI._conversation_status_label(records)
        shop_name = self._safe_shop_name(
            self._shop_names.get(str(shop_id)) or ((latest.shop_name if latest else None) or shop_id)
        )
        display_shop_id = "未识别" if str(shop_id or "").casefold() in {
            "", "shop", "shop-name", "none", "null", "undefined", "-1", "0"
        } else shop_id
        customer_name = self._safe_customer_name(customer_uid)
        display_customer_id = "未识别" if customer_name == "未识别客户" else customer_uid
        stream_label, stream_state, _ = CustomerWorkspaceUI._message_stream_state(latest)
        if hasattr(self, "chat_title"):
            self.chat_title.setText(f"{customer_name} · 会话")
            # Keep the actual identifiers, but let the metadata breathe on
            # narrow chat panes instead of forming one unscannable string.
            session_line = f"会话：{conversation_id}   ·   " if conversation_id else ""
            self.chat_info.setText(
                f"客户 ID：{display_customer_id}   ·   店铺：{shop_name}（{display_shop_id}）\n"
                f"{session_line}消息流：{stream_label}   ·   回复状态：{platform_sync}"
            )
            self.chat_info.setToolTip(
                f"客户 ID：{display_customer_id}\n店铺：{shop_name}（{display_shop_id}）\n"
                f"平台会话：{conversation_id or '未提供'}\n消息流：{stream_label}\n回复状态：{platform_sync}"
            )
            if hasattr(self, "stream_status_badge"):
                self.stream_status_badge.setText(f"消息流：{stream_label}")
                self.stream_status_badge.setObjectName(f"stream-status-{stream_state}")
                self.stream_status_badge.style().unpolish(self.stream_status_badge)
                self.stream_status_badge.style().polish(self.stream_status_badge)
                self.stream_status_badge.update()
            initials = str(customer_uid)[-2:] if display_customer_id != "未识别" else "客"
            self.avatar_label.setText(initials)
        if hasattr(self, "customer_name_label"):
            self.customer_name_label.setText(customer_name)
        if hasattr(self, "profile_avatar"):
            self.profile_avatar.setText(str(customer_uid)[-1:] if display_customer_id != "未识别" else "客")
        if hasattr(self, "risk_status"):
            from core.review_recovery import analyze_review_risk
            from core.after_sales_agent import assess_after_sales
            from core.jev_decision import recommend_next_action
            latest_customer = next((item for item in records if item.role == "customer"), None)
            latest_text = latest_customer.content if latest_customer else ""
            risk = analyze_review_risk(latest_text)
            self.risk_status.setText("评价/投诉风险：高，需人工处理" if risk and risk["risk_level"] == "high" else ("评价/投诉风险：中，建议人工复核" if risk else "评价/投诉风险：未识别"))
            assessment = assess_after_sales(latest_text)
            if hasattr(self, "aftersales_status"):
                self.aftersales_status.setText(f"售后识别：{assessment.problem_type or '已识别'} · {'需人工处理' if assessment.requires_human else '建议核验'}" if assessment else "售后识别：未识别")
            if hasattr(self, "jev_status"):
                recommendation = recommend_next_action(
                    text=latest_text,
                    risk_level=(assessment.risk_level if assessment else ("high" if risk else "low")),
                    problem_type=(assessment.problem_type if assessment else ""),
                )
                action_labels = {
                    "transfer_after_sales_human": "转售后人工",
                    "verify_order_and_refund_policy": "核验订单与售后规则",
                    "answer_shipping_policy_or_verify": "按物流规则回复/先核实",
                    "continue_existing_customer_service": "继续当前客服流程",
                }
                action = action_labels.get(recommendation.action, "待人工复核")
                self.jev_status.setText(f"决策建议：{action} · 置信度 {recommendation.confidence:.0%} · 仅建议")
                self.jev_status.setToolTip(recommendation.reason)

    @staticmethod
    def _message_role(record):
        """Normalize stored roles into the three visual message lanes."""
        role = str(getattr(record, "role", "") or "").casefold()
        if role in {"customer", "buyer", "user"}:
            return "customer"
        if role in {"assistant", "human", "agent", "merchant", "shop"}:
            return "merchant"
        return "system"

    @classmethod
    def _message_stream_state(cls, record):
        """Return (human label, style state, is-current-live) for a record."""
        source = str(getattr(record, "source", "") or "").casefold()
        timestamp = cls._timestamp_float(record) if record is not None else 0.0
        age = max(0.0, time.time() - timestamp) if timestamp else None
        if source in {"websocket", "websocket_structured"}:
            if age is not None and age <= 180:
                return "实时接收", "live", True
            return "已接收", "local", False
        if source in {"reconcile_scan", "pdd_sync_message"}:
            return "历史同步", "sync", False
        return "本地记录", "local", False

    @classmethod
    def _conversation_status_label(cls, records):
        """Return the latest conversation outcome without reviving stale facts.

        Inbox rows describe inbound customer messages.  A confirmed reply on
        an older row must not make a newer customer message look answered, so
        the delivery label is derived from the newest customer row only.
        Legacy ChatRecord rows may have no Inbox state; in that case a newer
        merchant row is described as local handling rather than platform
        confirmation.
        """
        ordered = sorted(records or (), key=cls._record_sort_key, reverse=True)
        latest_customer = next((item for item in ordered if cls._message_role(item) == "customer"), None)
        if latest_customer is not None:
            return cls._platform_sync_label([latest_customer])
        if any(cls._message_role(item) == "merchant" for item in ordered):
            return "商家已回复"
        if ordered:
            return "系统通知"
        return "回复状态未知"

    @classmethod
    def _platform_sync_label(cls, records):
        """Describe delivery facts for the newest customer message only."""
        labels = {
            "VERIFIED": "平台已确认",
            "SENT_UNVERIFIED": "待确认",
            "UNKNOWN_SEND_RESULT": "结果未知",
            "FAILED": "回复失败",
            "VERIFY_FAILED": "确认失败",
        }
        ordered = sorted(records or (), key=cls._record_sort_key, reverse=True)
        customer = next((item for item in ordered if cls._message_role(item) == "customer"), None)
        if customer is None:
            return "回复状态未知"
        inbox_status = str(getattr(customer, "inbox_status", "") or "").upper()
        pending_labels = {
            "RECEIVED": "待回复",
            "PROCESSING": "处理中",
            "RETRY": "待重试",
            "FAILED": "处理失败",
        }
        if inbox_status in pending_labels:
            return pending_labels[inbox_status]
        reply_status = str(getattr(customer, "reply_status", "") or "").upper()
        if reply_status in labels:
            return labels[reply_status]
        if inbox_status == "REPLIED":
            return "本地已处理"
        return "回复状态未知"

    @classmethod
    def _message_caption(cls, record, shop_name, repeat_count=1):
        lane = cls._message_role(record)
        if lane == "customer":
            sender = f"客户 · {cls._safe_customer_name(getattr(record, 'customer_uid', ''))}"
        elif str(getattr(record, "role", "") or "").casefold() == "assistant":
            sender = f"商家 · AI客服 · {shop_name}"
        elif str(getattr(record, "role", "") or "").casefold() == "human":
            sender = f"商家 · 人工客服 · {shop_name}"
        elif lane == "merchant":
            sender = f"商家 · {shop_name}"
        else:
            sender = "系统消息"

        stream_label, _, is_live = cls._message_stream_state(record)
        stream = {"实时接收": "实时", "已接收": "已接收", "历史同步": "同步", "本地记录": "记录"}.get(stream_label, "记录")

        timestamp = cls._timestamp_float(record)
        if timestamp:
            age = max(0.0, time.time() - timestamp)
            stamp = "刚刚" if age <= 120 else datetime.fromtimestamp(timestamp).strftime("%H:%M")
        else:
            stamp = ""
        parts = [sender, stream]
        # Inbox reply state is a separate fact from the message stream.  Keep
        # it visible on the inbound bubble so a failed/uncertain send cannot
        # look like an ordinary received message.  Blank state is intentional
        # for legacy ChatRecord rows which have no Inbox delivery semantics.
        reply_state = str(getattr(record, "reply_status", "") or "").upper()
        inbox_state = str(getattr(record, "inbox_status", "") or "").upper()
        reply_label = {
            "SENT_UNVERIFIED": "发送待确认",
            "UNKNOWN_SEND_RESULT": "发送结果未知",
            "FAILED": "回复失败",
            "VERIFY_FAILED": "确认失败",
            "VERIFIED": "平台已确认",
        }.get(reply_state)
        if reply_label is None and inbox_state == "FAILED":
            reply_label = "处理失败"
        if reply_label:
            parts.append(reply_label)
        if stamp:
            parts.append(stamp)
        if repeat_count > 1:
            parts.append(f"媒体消息 ×{repeat_count}（已折叠）")
        return "  ·  ".join(parts), lane, stream == "实时"

    def _render_records(self, records, preserve_scroll=False):
        if not hasattr(self, "message_layout"):
            return
        previous_scroll = 0
        was_at_bottom = True
        if preserve_scroll and hasattr(self, "message_scroll"):
            scroll_bar = self.message_scroll.verticalScrollBar()
            previous_scroll = scroll_bar.value()
            was_at_bottom = previous_scroll >= scroll_bar.maximum() - 12
        self._clear_message_layout()
        if not records:
            self.message_layout.addWidget(CaptionLabel("暂无真实聊天记录，请先让拼多多店铺账号上线并接收消息"))
            self.message_layout.addStretch(1)
            return
        render_items = []
        for record in reversed(records[:30]):
            urls = tuple(dict.fromkeys(media_urls(record.content)))[:4]
            render_key = (str(getattr(record, "role", "")), urls)
            if urls and render_items and render_items[-1][0] == render_key:
                render_items[-1] = (render_key, render_items[-1][1], render_items[-1][2] + 1)
            else:
                render_items.append((render_key, record, 1))

        for _, record, repeat_count in render_items:
            content_preview = self._display_content(record.content)
            if not content_preview:
                continue
            shop_name = CustomerWorkspaceUI._safe_shop_name(
                self._shop_names.get(str(record.shop_key)) or record.shop_name or record.shop_key
            )
            role_caption, lane, is_live = CustomerWorkspaceUI._message_caption(record, shop_name, repeat_count)
            is_customer = lane == "customer"
            # A single card often repeats its thumbnail in several nested
            # fields.  Keep first-seen order but render each URL once.
            urls = list(dict.fromkeys(media_urls(record.content)))[:4]
            if urls:
                # Cards can contain a caption and several media items.  Keep
                # both rather than replacing the payload with raw JSON or
                # showing only the first image.
                bubble = QFrame()
                bubble_layout = QVBoxLayout(bubble)
                bubble_layout.setContentsMargins(8, 8, 8, 8)
                bubble_layout.setSpacing(6)
                if content_preview not in {"[图片]", "[视频]"}:
                    text_label = QLabel(content_preview)
                    text_label.setWordWrap(True)
                    text_label.setTextFormat(Qt.TextFormat.PlainText)
                    text_label.setObjectName("message-text")
                    text_label.setMaximumWidth(430)
                    bubble_layout.addWidget(text_label)
                for url in urls[:4]:
                    bubble_layout.addWidget(self._image_label(url))
            else:
                bubble = QLabel(content_preview)
            if isinstance(bubble, QLabel):
                bubble.setWordWrap(True)
                bubble.setTextFormat(Qt.TextFormat.PlainText)
            bubble.setMaximumWidth(460)
            bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            bubble.setObjectName(f"bubble-{lane}")

            # Keep each caption + bubble pair in one top-level widget.  The
            # parent message layout therefore only owns widgets, making
            # refresh cleanup deterministic and preventing stale rows from
            # overlapping newly rendered records.
            message_item = QWidget()
            message_item.setObjectName("message-item")
            message_item_layout = QVBoxLayout(message_item)
            message_item_layout.setContentsMargins(0, 0, 0, 0)
            message_item_layout.setSpacing(4)
            caption = CaptionLabel(role_caption)
            caption.setObjectName(f"message-caption-{lane}")
            source = str(getattr(record, "source", "") or "").casefold()
            caption.setToolTip(
                "实时消息：来自当前平台消息流"
                if is_live else (
                    "同步消息：来自显式历史同步"
                    if source in {"reconcile_scan", "pdd_sync_message"}
                    else ("已接收：来自平台实时流的历史记录" if source in {"websocket", "websocket_structured"}
                          else "本地记录：来自客服工作台历史记录")
                )
            )
            message_item_layout.addWidget(caption)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            if is_customer:
                row.addWidget(bubble)
                row.addStretch(1)
            else:
                row.addStretch(1)
                row.addWidget(bubble)
            message_item_layout.addLayout(row)
            self.message_layout.addWidget(message_item)
        self.message_layout.addStretch(1)
        if preserve_scroll and hasattr(self, "message_scroll"):
            QTimer.singleShot(
                0,
                lambda value=previous_scroll, follow_tail=was_at_bottom: self.message_scroll.verticalScrollBar().setValue(
                    self.message_scroll.verticalScrollBar().maximum() if follow_tail else value
                ),
            )
        if hasattr(self, "_refresh_latest_button"):
            QTimer.singleShot(0, self._refresh_latest_button)

    def _refresh_latest_button(self):
        if not hasattr(self, "latest_button") or not hasattr(self, "message_scroll"):
            return
        bar = self.message_scroll.verticalScrollBar()
        self.latest_button.setVisible(bar.maximum() - bar.value() > 12)

    def _jump_to_latest(self):
        if not hasattr(self, "message_scroll"):
            return
        bar = self.message_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._refresh_latest_button()

    def _chat_panel(self):
        panel, layout = self._panel("选择会话  ·  消息")
        self.chat_title = panel.findChild(BodyLabel)
        self.chat_title.setObjectName("profile-name")
        info = QLabel("客户 ID：—   ·   店铺待匹配   ·   回复状态未知")
        self.chat_info = info
        info.setObjectName("muted")
        info.setWordWrap(True)
        info.setMinimumHeight(32)
        info.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        identity_row = QHBoxLayout()
        avatar = QLabel("客")
        avatar.setObjectName("avatar")
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(34, 34)
        self.avatar_label = avatar
        identity_row.addWidget(avatar)
        identity_row.addWidget(info, 1)
        # 暂停接待 / 恢复接待（人工接管当前会话）
        self.pause_conversation_btn = PushButton("暂停接待")
        self.pause_conversation_btn.setObjectName("pause-conversation-button")
        self.pause_conversation_btn.setToolTip("暂停该会话的自动回复，由人工接管")
        self.pause_conversation_btn.clicked.connect(self._toggle_pause_conversation)
        identity_row.addWidget(self.pause_conversation_btn)
        layout.addLayout(identity_row)
        legend = QHBoxLayout()
        legend.setSpacing(6)
        for text, object_name in (
            ("客户消息", "message-legend-customer"),
            ("商家回复", "message-legend-merchant"),
            ("实时到达", "message-live"),
        ):
            marker = QLabel(text)
            marker.setObjectName(object_name)
            legend.addWidget(marker)
        legend.addStretch(1)
        stream_status = QLabel("消息流：等待选择")
        stream_status.setObjectName("stream-status-local")
        self.stream_status_badge = stream_status
        legend.addWidget(stream_status)
        latest_button = PushButton("回到最新")
        latest_button.setObjectName("latest-button")
        latest_button.setToolTip("跳到当前会话最新消息")
        latest_button.setVisible(False)
        latest_button.clicked.connect(self._jump_to_latest)
        self.latest_button = latest_button
        legend.addWidget(latest_button)
        layout.addLayout(legend)
        messages = QWidget()
        message_layout = QVBoxLayout(messages)
        message_layout.setContentsMargins(4, 4, 4, 4)
        message_layout.setSpacing(10)
        self.message_layout = message_layout
        message_layout.addWidget(CaptionLabel("选择真实会话后，这里显示客户消息、店铺回复和结构化消息摘要"))
        message_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("message-scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(messages)
        self.message_scroll = scroll
        scroll.verticalScrollBar().valueChanged.connect(lambda _value: self._refresh_latest_button())
        layout.addWidget(scroll, 1)
        # The composer is deliberately a separate glass card: the editor gets
        # a full readable row and the existing draft/send controls stay in a
        # calm footer.  ``reply_input`` remains the same LineEdit instance so
        # current draft and send signals keep their behaviour.
        composer = QFrame()
        composer.setObjectName("composer-card")
        composer_layout = QVBoxLayout(composer)
        composer_layout.setContentsMargins(10, 9, 10, 9)
        composer_layout.setSpacing(8)
        composer_head = QHBoxLayout()
        composer_title = QLabel("AI 回复草稿")
        composer_title.setObjectName("composer-title")
        composer_head.addWidget(composer_title)
        composer_head.addStretch(1)
        draft_button = PushButton("生成草稿")
        draft_button.setToolTip("调用现有 AI 生成草稿，不会自动发送")
        draft_button.clicked.connect(self._generate_ai_draft)
        self.draft_button = draft_button
        composer_head.addWidget(draft_button)
        composer_layout.addLayout(composer_head)
        reply_input = LineEdit()
        reply_input.setPlaceholderText("直接输入回复内容，点「发送」即可发给买家（也可先点「生成草稿」参考）")
        reply_input.setMinimumHeight(54)
        reply_input.setObjectName("reply-editor")
        self.reply_input = reply_input
        composer_layout.addWidget(reply_input)
        input_box = QHBoxLayout()
        input_box.setSpacing(8)
        self.draft_status = CaptionLabel("草稿状态：可直接输入发送")
        self.draft_status.setObjectName("muted")
        input_box.addWidget(self.draft_status)
        send_button = PrimaryPushButton("发送")
        send_button.setEnabled(False)
        send_button.setToolTip("输入回复内容后直接发送给买家，无需先生成 AI 草稿")
        self.send_button = send_button
        send_button.clicked.connect(self._confirm_send)
        copy_button = PushButton("复制草稿")
        copy_button.clicked.connect(self._copy_draft)
        input_box.addWidget(copy_button)
        input_box.addWidget(send_button)
        composer_layout.addLayout(input_box)
        layout.addWidget(composer)
        # 输入框有内容才启用发送按钮；回车也直接发送。
        # Track ownership so an edited draft cannot follow a different chat.
        reply_input.textChanged.connect(self._on_reply_text_changed)
        reply_input.returnPressed.connect(self._confirm_send)
        return panel

    def _on_reply_text_changed(self, text):
        text = str(text or "")
        self._draft_dirty = bool(text.strip())
        if self._draft_dirty:
            self._draft_conversation_key = self._selected_conversation_key
        elif not self.current_draft:
            self._draft_conversation_key = None
        if hasattr(self, "send_button"):
            self.send_button.setEnabled(bool(text.strip()))

    def _refresh_composer_actions(self):
        """Reconcile composer controls without replacing the operator's text."""
        reply_input = self.__dict__.get("reply_input")
        if reply_input is None:
            return
        selected_key = self.__dict__.get("_selected_conversation_key")
        draft_key = self.__dict__.get("_draft_conversation_key")
        if self.__dict__.get("_draft_dirty", False) and selected_key is not None and draft_key != selected_key:
            self._clear_draft_for_conversation_change()
            return
        send_button = self.__dict__.get("send_button")
        if send_button is not None:
            send_button.setEnabled(bool(reply_input.text().strip()))
        draft_button = self.__dict__.get("draft_button")
        if draft_button is not None:
            worker = self.__dict__.get("_draft_worker")
            draft_button.setEnabled(not worker or not worker.isRunning())

    def _clear_draft_for_conversation_change(self):
        """Never carry an unsent reply from one customer into another chat."""
        self._draft_revision = self.__dict__.get("_draft_revision", 0) + 1
        self._draft_request = None
        self.current_draft = None
        self._draft_dirty = False
        self._draft_conversation_key = None
        if hasattr(self, "reply_input"):
            blocked = self.reply_input.blockSignals(True)
            self.reply_input.clear()
            self.reply_input.blockSignals(blocked)
        if hasattr(self, "send_button"):
            self.send_button.setEnabled(False)
        if hasattr(self, "draft_status"):
            self.draft_status.setText("草稿状态：可直接输入发送")

    def _generate_local_draft(self):
        """生成本地示例草稿；不调用模型、不发送消息。"""
        if not hasattr(self, "reply_input"):
            return
        row = self.conversations_list.currentRow()
        item = self.conversations_list.item(row) if row >= 0 else None
        preview = (item.text().split("\n", 1)[-1] if item else "您的问题")
        self._draft_conversation_key = self._selected_conversation_key
        self.reply_input.setText(f"您好，关于“{preview}”，我先帮您确认一下，请稍等。")
        self._draft_dirty = True
        self.draft_status.setText("草稿状态：已生成，未发送")
        self.logger.info("生成本地回复草稿（未发送）")

    def _generate_ai_draft(self):
        row = self.conversations_list.currentRow()
        item = self.conversations_list.item(row) if row >= 0 else None
        conversation_key = item.data(Qt.ItemDataRole.UserRole) if item else None
        self._draft_conversation_key = conversation_key
        self._draft_revision = getattr(self, "_draft_revision", 0) + 1
        request = (conversation_key, self._draft_revision, self.reply_input.text() if hasattr(self, "reply_input") else "")
        self._draft_request = request
        customer_uid = str(conversation_key[1]) if isinstance(conversation_key, tuple) else str(conversation_key or "")
        records = self.records_by_customer.get(conversation_key, [])
        source = next((r for r in records if r.role == "customer"), None)
        if source is None:
            self._generate_local_draft()
            return
        try:
            from core.reply_workflow import ReplyWorkflow
            from database.db_manager import db_manager
            from bridge.context import Context, ContextType, ChannelType
            shop_id = str(source.shop_key)
            accounts = db_manager.get_accounts_by_shop("pinduoduo", shop_id) or []
            # A shop may have multiple CS accounts; never guess in that case.
            user_id = str(accounts[0].get("user_id") or "") if len(accounts) == 1 else ""
            context = Context.create_pinduoduo_context(
                content=source.content, msg_id=str(source.id), from_uid=customer_uid,
                shop_id=shop_id, user_id=user_id, shop_name=source.shop_name,
                user_msg_type=ContextType.TEXT, channel_type=ChannelType.PINDUODUO,
            )
            metadata = {"shop_id": shop_id, "user_id": user_id, "from_uid": customer_uid,
                        "customer_uid": customer_uid, "message_id": str(source.id), "channel": "pinduoduo"}
            self.draft_button.setEnabled(False)
            self.draft_status.setText("草稿状态：AI 生成中…")
            self._reply_workflow = ReplyWorkflow()
            self._draft_worker = _DraftWorker(self._reply_workflow, context, metadata, self)
            self._draft_worker.completed.connect(lambda draft, token=request: self._on_ai_draft_ready(draft, token))
            self._draft_worker.failed.connect(lambda reason, token=request: self._on_ai_draft_failed(reason, token))
            self._draft_worker.finished.connect(
                lambda token=request: self._on_draft_worker_finished(token)
            )
            self._draft_worker.start()
        except Exception as exc:
            self._on_ai_draft_failed(str(exc), request)

    def _on_draft_worker_finished(self, request):
        """Only the current AI request may re-enable the draft action."""
        current_request = self.__dict__.get("_draft_request")
        if current_request is not None and current_request != request:
            return
        draft_button = self.__dict__.get("draft_button")
        if draft_button is not None:
            draft_button.setEnabled(True)

    def _on_ai_draft_ready(self, draft, request=None):
        if request is not None:
            same_request = request == getattr(self, "_draft_request", None)
            same_conversation = request[0] == getattr(self, "_selected_conversation_key", None)
            input_unchanged = not hasattr(self, "reply_input") or self.reply_input.text() == request[2]
            if not (same_request and same_conversation and input_unchanged):
                self.logger.info("忽略已过期的 AI 草稿结果，保留当前会话输入")
                return
            self._draft_request = None
        self.current_draft = draft
        self._draft_dirty = True
        self._draft_conversation_key = self._selected_conversation_key
        self.reply_input.setText(draft.text)
        self.draft_status.setText("草稿状态：AI 已生成，待人工审核，未发送")
        self.send_button.setEnabled(bool(draft.user_id and draft.message_id))
        if draft.user_id:
            self.send_button.setToolTip("点击后还会弹出人工确认对话框")

    def _on_ai_draft_failed(self, reason, request=None):
        if request is not None and request != getattr(self, "_draft_request", None):
            return
        if request is not None:
            self._draft_request = None
        self.current_draft = None
        self.send_button.setEnabled(False)
        self._generate_local_draft()
        self.draft_status.setText("草稿状态：AI 失败，仅本地草稿，禁止发送")
        self.logger.warning("AI草稿生成失败：{}", reason)

    def _confirm_send(self):
        """人工直接发送：用当前选中会话 + 输入框内容发给买家，不依赖 AI 草稿。"""
        text = self.reply_input.text().strip()
        if not text:
            self.draft_status.setText("请先输入回复内容")
            return
        # 取当前选中会话
        row = self.conversations_list.currentRow()
        item = self.conversations_list.item(row) if row >= 0 else None
        conversation_key = item.data(Qt.ItemDataRole.UserRole) if item else None
        if self.current_draft and self._draft_conversation_key != conversation_key:
            self._clear_draft_for_conversation_change()
            self.draft_status.setText("草稿已清除，请为当前客户重新生成")
            return
        if not isinstance(conversation_key, tuple) or len(conversation_key) < 2:
            QMessageBox.warning(self, "提示", "请先在左侧会话列表选中一个客户。")
            return
        shop_id, customer_uid = str(conversation_key[0]), str(conversation_key[1])
        conversation_id = (
            str(conversation_key[2] or "")
            if len(conversation_key) > 2 else ""
        )
        if not shop_id or not customer_uid:
            QMessageBox.warning(self, "提示", "当前会话缺少店铺或客户信息。")
            return
        try:
            from core.manual_review import find_shop_user_id
            user_id = find_shop_user_id(shop_id)
            if not user_id:
                QMessageBox.warning(self, "发送失败", f"未找到店铺 {shop_id} 的登录账号。")
                return
            from Channel.pinduoduo.utils.API.send_message import SendMessage
            result = SendMessage(shop_id, user_id).send_text(customer_uid, text)
            if isinstance(result, dict) and result.get("success"):
                reply_message_id = ""
                result_payload = result.get("result") if isinstance(result.get("result"), dict) else {}
                reply_payload = result_payload.get("message") if isinstance(result_payload.get("message"), dict) else {}
                reply_message_id = str(
                    reply_payload.get("msg_id") or result.get("reply_message_id") or ""
                ).strip()
                self.draft_status.setText("草稿状态：已提交，平台未确认")
                self.reply_input.clear()
                self.send_button.setEnabled(False)
                self.current_draft = None
                self._draft_dirty = False
                self._draft_conversation_key = None
                # 写入聊天记录库，让会话区立即显示这条人工回复
                try:
                    from database.chat_record_service import ChatRecordService
                    ChatRecordService().add_record(
                        shop_key=shop_id,
                        shop_name=self._shop_names.get(shop_id, shop_id),
                        customer_uid=customer_uid,
                        role="human",
                        content=text,
                    )
                except Exception:
                    pass
                # 更新 inbox 状态：标记该买家的消息为已处理，待回复计数实时减少
                try:
                    from sqlalchemy import update
                    from datetime import datetime
                    from database.db_manager import db_manager
                    from database.models import MessageInbox
                    with db_manager.session_scope() as session:
                        predicates = [
                            MessageInbox.channel == "pinduoduo",
                            MessageInbox.shop_id == shop_id,
                            MessageInbox.buyer_id == customer_uid,
                            MessageInbox.status.in_(
                                ("RECEIVED", "PROCESSING", "RETRY")
                            ),
                        ]
                        if conversation_id:
                            predicates.append(
                                MessageInbox.conversation_id == conversation_id
                            )
                        statement = update(MessageInbox).where(*predicates)
                        # Keep the local state honest: API success means the
                        # request was accepted, not that the platform has
                        # displayed it.  Verification remains a later fact.
                        values = {
                            "status": "REPLIED",
                            "reply_status": "SENT_UNVERIFIED",
                            "processed_at": datetime.now(),
                        }
                        if reply_message_id:
                            values["reply_message_id"] = reply_message_id
                        session.execute(statement.values(**values))
                except Exception:
                    pass
                # Refresh only after the Inbox state write, so the pending
                # count and the new merchant bubble agree immediately.
                self._load_recent_records()
            else:
                self.draft_status.setText(f"发送失败：{str(result)[:80]}")
        except Exception as exc:
            self.draft_status.setText("发送失败")
            self.logger.error("人工直接发送失败：{}", exc)
            QMessageBox.warning(self, "发送失败", str(exc))

    def _copy_draft(self):
        text = self.reply_input.text().strip() if hasattr(self, "reply_input") else ""
        if text:
            QApplication.clipboard().setText(text)
            self.draft_status.setText("草稿状态：已复制，未发送")
            self.logger.info("复制本地回复草稿（未发送）")

    def _customer_panel(self):
        panel, layout = self._panel("客户信息")
        profile = QFrame(); profile.setObjectName("info-section")
        profile_layout = QVBoxLayout(profile)
        profile_layout.setContentsMargins(10, 9, 10, 9)
        profile_layout.setSpacing(6)
        identity = QHBoxLayout()
        profile_avatar = QLabel("客")
        profile_avatar.setObjectName("profile-avatar")
        profile_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        profile_avatar.setFixedSize(48, 48)
        self.profile_avatar = profile_avatar
        identity.addWidget(profile_avatar)
        identity_copy = QVBoxLayout()
        customer_name = BodyLabel("未识别客户")
        customer_name.setObjectName("profile-name")
        self.customer_name_label = customer_name
        identity_copy.addWidget(customer_name)
        identity_copy.addWidget(CaptionLabel("客户身份待确认 · 回复状态未知"))
        identity.addLayout(identity_copy, 1)
        profile_layout.addLayout(identity)
        tag_row = QHBoxLayout()
        tag = QLabel("客户价值：未知"); tag.setObjectName("tag"); tag_row.addWidget(tag)
        risk_tag = QLabel("风险待识别"); risk_tag.setObjectName("tag"); tag_row.addWidget(risk_tag)
        tag_row.addStretch(1)
        profile_layout.addLayout(tag_row)
        self.risk_status = CaptionLabel("评价/投诉风险：未识别")
        profile_layout.addWidget(self.risk_status)
        self.aftersales_status = CaptionLabel("售后识别：未识别")
        profile_layout.addWidget(self.aftersales_status)
        self.jev_status = CaptionLabel("决策建议：暂无，仅建议不自动执行")
        profile_layout.addWidget(self.jev_status)
        layout.addWidget(profile)

        stats = QFrame(); stats.setObjectName("info-section")
        stats_layout = QVBoxLayout(stats)
        stats_layout.setContentsMargins(10, 9, 10, 9)
        stats_layout.setSpacing(6)
        stats_title = BodyLabel("客户指标")
        stats_title.setObjectName("info-section-title")
        stats_layout.addWidget(stats_title)
        for label, value in [("历史订单", "未知"), ("累计消费", "未知"), ("售后次数", "未知")]:
            row = QHBoxLayout(); row.addWidget(CaptionLabel(label)); row.addStretch(1)
            value_label = BodyLabel(value); value_label.setObjectName("info-value")
            row.addWidget(value_label); stats_layout.addLayout(row)
        layout.addWidget(stats)

        ai_section = QFrame(); ai_section.setObjectName("info-section")
        ai_layout = QVBoxLayout(ai_section)
        ai_layout.setContentsMargins(10, 9, 10, 9)
        ai_layout.setSpacing(6)
        ai_title = BodyLabel("AI 辅助")
        ai_title.setObjectName("info-section-title")
        ai_layout.addWidget(ai_title)
        ai = QLabel("基于商品知识、会话和订单状态生成草稿；需人工审核后发送。")
        ai.setWordWrap(True); ai.setObjectName("muted")
        ai_layout.addWidget(ai)
        layout.addWidget(ai_section)

        layout.addStretch(1)
        # The right rail contains more context than a short laptop window can
        # show.  Keep the complete order and quick-reply sections reachable
        # with a vertical scroll instead of shrinking their typography.
        panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        scroll = QScrollArea()
        scroll.setObjectName("customer-scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setWidget(panel)
        from ui.conversation_context import ConversationContextTabs
        self.context_tabs = ConversationContextTabs(self, scroll)
        return self.context_tabs



