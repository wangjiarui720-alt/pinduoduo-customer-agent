"""
知识库管理UI模块
==============

提供产品知识、案例库、场景知识库和通用规则管理界面，包含：
- 顶部店铺选择器
- 四个标签页：产品知识 / 案例库 / 场景知识库 / 通用规则
- 自动同步产品知识（拼多多API + LLM提取）
- 客服知识人工添加/编辑/删除
"""
from __future__ import annotations
import os
import re
import subprocess
import time
from datetime import datetime
from html import escape
from PyQt6 import sip
from collections import Counter, OrderedDict, deque
from dataclasses import dataclass
from uuid import uuid4
from weakref import WeakSet
from typing import TYPE_CHECKING, Any, Optional, List, Dict
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QStackedWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QPushButton, QMessageBox, QDialog, QDialogButtonBox,
    QLineEdit, QTextEdit, QPlainTextEdit, QCheckBox, QProgressBar, QFrame, QFileDialog, QSpinBox, QGridLayout,
    QApplication, QListWidget, QBoxLayout, QSizePolicy, QStyledItemDelegate,
    QStyleOptionViewItem, QStyle, QStyleOptionButton, QStylePainter, QScrollArea,
    QProgressDialog, QLayout
)
from PyQt6.QtCore import Qt, QEvent, pyqtSignal, QThread, QTimer, QSignalBlocker, QRect, QSize, QBuffer, QIODevice, QItemSelectionModel
from PyQt6.QtGui import QColor, QBrush, QIcon, QPainter, QPen, QImageReader, QPixmap, QTextOption, QKeySequence, QShortcut
from qfluentwidgets import (
    PrimaryPushButton, PushButton,
    InfoBar, InfoBarPosition, TableWidget, SegmentedWidget,
    ComboBox, FluentIcon,
    StrongBodyLabel, CaptionLabel,
)

from core.di_container import container
from database.knowledge_service import KnowledgeService
from database.product_sync import ProductSyncService, SyncProgress, build_extract_command
from database.models import ProductKnowledge, CustomerServiceKnowledge, KnowledgeMetaEntry, Shop
from utils.logger_loguru import get_logger
from ui.knowledge_visual import apply_knowledge_dialog
from ui.product_knowledge_entry import ProductEntryDialog, record_product_entries

if TYPE_CHECKING:
    from database.knowledge_service import KnowledgeService

logger = get_logger("KnowledgeUI")

# 单店案例可达 500+ 条，一次性铺满表格会明显卡顿；超出的靠搜索定位。
CS_TABLE_ROW_LIMIT = 500
_PRODUCT_GOODS_ROLE = Qt.ItemDataRole.UserRole + 1


@dataclass(frozen=True)
class CatalogProductStrategyRequest:
    shop_id: int
    shop_identity: tuple[int, str]
    goods_id: int | str
    product_id: int
    platform: str
    shop_name: str
    view_context: tuple[int, int]

    @property
    def record_identity(self):
        return self.shop_id, self.shop_identity, self.goods_id, self.product_id, self.platform


@dataclass(frozen=True)
class _ProductCatalogView:
    criteria: tuple[str | None, str, str, str | None] = (None, '', '', None)
    page: int = 0
    sort_column: int | None = None
    sort_descending: bool = False
    selected_identity: tuple | None = None
    scroll_value: int = 0


class _ProductCatalogTable(TableWidget):
    """Keep a readable product column when the catalog has little width."""

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_columns()

    def fit_columns(self, *, refresh_rows=False):
        if self.columnCount() != 5:
            return
        compact = self.width() < 460
        if not refresh_rows and compact == self.isColumnHidden(2):
            return
        self.setColumnHidden(2, compact)
        self.setColumnHidden(3, compact)
        height = max(38, self.fontMetrics().lineSpacing() * 2 + 12) if compact else 38
        self.verticalHeader().setDefaultSectionSize(height)
        for row in range(self.rowCount()):
            product, platform, shop = (self.item(row, column) for column in (1, 2, 3))
            if product is None or platform is None or shop is None:
                continue
            name = product.data(Qt.ItemDataRole.UserRole)
            identity = f'{platform.text()} · {shop.text()}'
            product.setText(f'{name}\n{identity}' if compact else name)
            product.setToolTip(_literal_product_tooltip(f'{name}\n{identity}'))


def _knowledge_shop_labels(shops):
    names = [str(shop.shop_name or shop.shop_id) for shop in shops]
    counts = Counter(names)
    return [
        f"{name}（店铺 {shop.shop_id}｜记录 {shop.id}）" if counts[name] > 1 else name
        for shop, name in zip(shops, names)
    ]


def _product_platform_label(key):
    from core.embedded_sessions import PLATFORMS

    if key == 'douyin':
        return '抖音飞鸽'
    return PLATFORMS.get(key, {}).get('name') or key or '待核验'


def _confirm_batch_product_learning(parent, message):
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setWindowTitle("批量学习")
    dialog.setTextFormat(Qt.TextFormat.RichText)
    dialog.setText(message)
    dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    dialog.button(QMessageBox.StandardButton.Yes).setText("开始学习")
    dialog.button(QMessageBox.StandardButton.No).setText("取消")
    dialog.setDefaultButton(QMessageBox.StandardButton.No)
    dialog.setEscapeButton(QMessageBox.StandardButton.No)
    return dialog.exec() == QMessageBox.StandardButton.Yes


def _product_display_learn_status(product):
    """Display recorded learning states without inferring them from content."""
    status = getattr(product, 'learn_status', None)
    if type(status) is str and status in ('pending', 'learning', 'learned', 'failed'):
        return status
    return 'unknown'


def _edit_fields(record, fields):
    """Copy exactly the fields an editor writes; incomplete reads fail closed."""
    try:
        if isinstance(record, dict):
            return tuple(record[key] for key in fields)
        return tuple(getattr(record, key) for key in fields)
    except Exception:
        return None


_SCENE_EDIT_FIELDS = ('section_title', 'sub_intent', 'aliases', 'answer', 'priority', 'enabled')
_CASE_EDIT_FIELDS = ('title', 'content', 'tags', 'enabled')
_PRODUCT_EDIT_FIELDS = ('goods_name', 'extracted_content')
_CASE_DELETE_FIELDS = ('id', 'shop_id', 'title', 'content', 'tags', 'enabled', 'created_at', 'updated_at')
_PRODUCT_DELETE_FIELDS = ('id', 'shop_id', 'goods_id', 'goods_name', 'price', 'price_min', 'price_max',
                          'sold_quantity', 'thumb_url', 'specifications', 'extracted_content', 'created_at',
                          'updated_at', 'last_extracted_at')


class KnowledgeTabScrollArea(QScrollArea):
    """Keep the existing segmented navigation reachable at narrow widths."""

    def __init__(self, pivot, parent=None):
        super().__init__(parent)
        self.pivot = pivot
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumWidth(520)
        self.setMinimumWidth(0)
        self.setWidget(pivot)
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.timeout.connect(self._sync_layout)
        self.pivot.currentItemChanged.connect(self._schedule_layout)
        self.pivot.installEventFilter(self)
        # Prevent the layout from stretching the strip before the deferred
        # width-dependent scrollbar calculation runs on first show.
        self.setFixedHeight(self.pivot.minimumSizeHint().height())

    def _schedule_layout(self, *_args):
        self._layout_timer.start(0)

    def eventFilter(self, watched, event):
        if watched is self.pivot and event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.FontChange,
                                                     QEvent.Type.StyleChange):
            self._schedule_layout()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._schedule_layout()

    def showEvent(self, event):
        super().showEvent(event)
        self.pivot.ensurePolished()
        self.pivot.layout().activate()
        self._sync_layout()
        self._schedule_layout()

    def _sync_layout(self):
        hint = self.pivot.minimumSizeHint()
        scrollbar_height = self.horizontalScrollBar().sizeHint().height()
        height = hint.height() + (scrollbar_height if self.viewport().width() < hint.width() else 0)
        if height != self.height():
            self.setFixedHeight(height)
        current = self.pivot.currentItem()
        if current is not None:
            self.ensureWidgetVisible(current, 0, 0)


class ProductKnowledgeTable(TableWidget):
    """Draw subtle horizontal separators without replacing the item delegates."""

    viewportChanged = pyqtSignal()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewportChanged.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self.viewportChanged.emit()

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        self.viewportChanged.emit()

    def paintEvent(self, event):
        super().paintEvent(event)
        row = self.rowAt(0)
        if row < 0:
            return

        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor("#E5EAF1"), 1))
        viewport_height = self.viewport().height()
        while row < self.rowCount():
            if not self.isRowHidden(row):
                top = self.rowViewportPosition(row)
                if top >= viewport_height:
                    break
                bottom = top + self.rowHeight(row) - 1
                if bottom >= 0:
                    painter.drawLine(0, bottom, self.viewport().width() - 1, bottom)
            row += 1
        painter.end()


class ProductIdDelegate(QStyledItemDelegate):
    """Paint selection and focus while the cell widget draws the ID text."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)


class ProductIdCell(QWidget):
    """Reserve space for the table style's inset when sizing the ID column."""

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width() + 12, hint.height())


class ProductNameDelegate(QStyledItemDelegate):
    """Keep the underlying name item while the information cell draws its text."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        opt.icon = QIcon()
        style = opt.widget.style() if opt.widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class ProductElidedLabel(QLabel):
    """Show a bounded label while retaining its full value for assistive tools."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = str(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setToolTip(_literal_product_tooltip(self._full_text))
        self.setAccessibleName(self._full_text)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._update_text()

    def _update_text(self):
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def set_full_text(self, text):
        self._full_text = str(text)
        self.setToolTip(_literal_product_tooltip(self._full_text))
        self.setAccessibleName(self._full_text)
        self._update_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()


def _literal_product_tooltip(text):
    """Display user-supplied product fields literally in Qt tooltips."""
    return '<qt><span style="white-space:pre-wrap">' + escape(str(text), quote=True) + '</span></qt>'


def _set_product_learning_action(button, online_learning, learning):
    button.setEnabled(online_learning and not learning)
    if learning or not online_learning:
        notice = ('本店该商品正在学习，请核对任务进度。' if learning
                  else '在线学习使用拼多多商家后台，商品资料可在详情中维护。')
        button.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        button.setAccessibleDescription(notice)
        button.setToolTip(_literal_product_tooltip(notice))


class ProductActionIconButton(PushButton):
    """Compact icon action that retains its text for accessibility and callers."""

    def __init__(self, text, icon, accessible_name, parent=None):
        super().__init__(parent)
        self.setText(text)
        self._product_icon = icon
        self.setFixedSize(40, 32)
        self.setAccessibleName(accessible_name)
        self.setToolTip(_literal_product_tooltip(accessible_name))
        self.setStyleSheet('''
            QPushButton { background:transparent; border:1px solid transparent; border-radius:4px; padding:0; }
            QPushButton:hover { background:#ECF4FF; }
            QPushButton:focus { border:1px solid #3D5BD6; }
            QPushButton:disabled { background:transparent; }
        ''')

    def paintEvent(self, event):
        # Keep QPushButton.text() and accessibility intact while displaying
        # the compact icon layout used by the reference table.
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ''
        option.icon = self._product_icon
        option.iconSize = QSize(18, 18)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)


class ProductContentBadgeDelegate(QStyledItemDelegate):
    """Draw the existing content state as a badge without replacing table items."""

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or '')
        hint.setWidth(max(hint.width(), option.fontMetrics.horizontalAdvance(text) + 26))
        return hint

    def badge_rect(self, option, text):
        width = min(max(0, option.rect.width() - 8), option.fontMetrics.horizontalAdvance(text) + 18)
        height = min(max(0, option.rect.height() - 6), option.fontMetrics.height() + 6)
        return QRect(option.rect.center().x() - width // 2,
                     option.rect.center().y() - height // 2, width, height)

    def paint(self, painter, option, index):
        # Let the style paint selection and focus, but reserve item text and
        # its background for the compact badge rather than the whole cell.
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        background = QBrush(opt.backgroundBrush)
        opt.text = ''
        opt.backgroundBrush = QBrush(Qt.BrushStyle.NoBrush)
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        rect = self.badge_rect(option, text)
        if rect.isEmpty():
            return
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(background)
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        painter.setPen(foreground.color() if foreground is not None else opt.palette.color(opt.palette.ColorRole.Text))
        painter.setFont(option.font)
        label = option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width() - 8))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()


def filter_cs_rows(rows: List[Any], keyword: str = "",
                   limit: int = CS_TABLE_ROW_LIMIT) -> tuple[List[Any], int, bool]:
    """按关键词过滤案例并按上限截断。

    返回 (要显示的条目, 过滤后的总数, 是否被截断)。
    关键词同时匹配标题和内容，忽略大小写；空关键词表示不过滤。
    """
    text = (keyword or "").strip().lower()
    if text:
        rows = [
            row for row in rows
            if text in str(getattr(row, "title", "") or "").lower()
            or text in str(getattr(row, "content", "") or "").lower()
        ]
    total = len(rows)
    truncated = limit is not None and limit > 0 and total > limit
    if truncated:
        rows = rows[:limit]
    return rows, total, truncated


SCENE_KNOWLEDGE_LIGHT_STYLE = """
QDialog, QWidget {
    background: #ffffff;
    color: #142235;
}
QLabel, QCheckBox {
    color: #142235;
}
QLineEdit, QTextEdit, QSpinBox {
    background: #ffffff;
    color: #142235;
    border: 1px solid #c9cdd4;
    border-radius: 4px;
    selection-background-color: #2b73d2;
    selection-color: #ffffff;
}
QLineEdit:disabled, QTextEdit:disabled, QSpinBox:disabled {
    background: #f3f4f6;
    color: #66758A;
}
QTableWidget, QTableView {
    background: #ffffff;
    alternate-background-color: #f7f8fa;
    color: #142235;
    gridline-color: #d8dce3;
    selection-background-color: #dcecff;
    selection-color: #142235;
}
QHeaderView::section {
    background: #f0f2f5;
    color: #142235;
    border: 1px solid #d8dce3;
    padding: 6px;
}
QTableCornerButton::section {
    background: #f0f2f5;
    border: 1px solid #d8dce3;
}
"""


class SyncWorker(QThread):
    """同步工作线程"""
    progress_updated = pyqtSignal(int, int, int, str, str)  # current, total, success, current_name, phase
    sync_finished = pyqtSignal(int, int, bool)  # success, failed, cancelled

    def __init__(
        self,
        shop_db_id: int,
        pdd_shop_id: str,
        user_id: str,
        is_full_sync: bool,
        product_sync: ProductSyncService,
        parent=None,
    ):
        super().__init__(parent)
        self.shop_db_id = shop_db_id
        self.pdd_shop_id = pdd_shop_id
        self.user_id = user_id
        self.is_full_sync = is_full_sync
        self.product_sync = product_sync
        self._cancelled = False

    def run(self):
        """运行同步：走浏览器提取脚本（商家后台商品接口要求 anti-content）。

        以子进程调用 scripts/extract_product_knowledge.py，本线程只做进度解析，
        不在 Qt 线程内直接使用 Playwright，避免 sync/async 事件循环冲突。
        同步过程同时落一条持久化任务记录（重启可追踪，失败不冒充成功）。
        """
        def progress_callback(progress: SyncProgress):
            self.progress_updated.emit(
                progress.current,
                progress.total,
                progress.success,
                progress.current_goods_name,
                progress.phase,
            )

        try:
            from database.product_sync_tasks import ProductSyncTaskStore, run_sync_task
            store = ProductSyncTaskStore()
            task = store.create_task(
                shop_db_id=self.shop_db_id,
                max_goods=500 if self.is_full_sync else 200,
                include_existing=self.is_full_sync,
            )
            record = run_sync_task(store, self.product_sync, task["task_id"],
                                   progress_callback=progress_callback)
            status = record.get("status", "failed")
            self.sync_finished.emit(
                int(record.get("success", 0)),
                int(record.get("failed", 0)) if status != "succeeded" else 0,
                status == "cancelled",
            )
        except Exception as exc:  # 子进程/环境异常也要把 UI 状态收回
            logger.error(f"商品知识同步失败: {type(exc).__name__}: {exc}")
            self.sync_finished.emit(0, 1, False)


def _extract_success_reports(process, goods_id):
    if process.returncode != 0:
        return []
    return [
        line for line in (process.stdout or "").splitlines()
        if line.split(maxsplit=2)[:2] == [str(goods_id), "OK"]
    ]


def _extract_reported_success(process, goods_id):
    return bool(_extract_success_reports(process, goods_id))


def _reported_knowledge_size(process, goods_id):
    reports = _extract_success_reports(process, goods_id)
    if len(reports) != 1:
        return None
    match = re.search(r"知识([1-9][0-9]*)字\s*$", reports[0])
    try:
        return int(match[1]) if match else None
    except ValueError:
        return None


def _count_verified_learning_writes(service, shop_id, shop_identity, baselines, started_at, reports):
    """Check the original shop's local records even if the operator has switched shops."""
    expected = {goods_id: size for goods_id, size in reports.items()
                if type(size) is int and size > 0 and goods_id in baselines}
    if service is None or shop_identity is None or not expected:
        return 0
    try:
        if KnowledgeUI._identity_map(service.get_all_shops()).get(shop_id) != shop_identity:
            return 0
        products = service.list_products_by_shop(shop_id)
        read_at = datetime.now()
        if KnowledgeUI._identity_map(service.get_all_shops()).get(shop_id) != shop_identity:
            return 0
        matches = {goods_id: [] for goods_id in expected}
        for product in products:
            if product.goods_id in matches:
                matches[product.goods_id].append(product)

        verified = 0
        for goods_id, records in matches.items():
            if len(records) != 1:
                continue
            product = records[0]
            product_id, previous = baselines[goods_id]
            extracted_at = product.last_extracted_at
            content = product.extracted_content
            if (product.id == product_id and product.shop_id == shop_id
                    and _product_display_learn_status(product) == 'learned'
                    and isinstance(content, str) and len(content) == expected[goods_id] and content.strip()
                    and isinstance(extracted_at, datetime) and extracted_at.tzinfo is None
                    and started_at < extracted_at <= read_at
                    and (previous is None or (isinstance(previous, datetime)
                                             and previous.tzinfo is None and previous < extracted_at))):
                verified += 1
    except Exception as exc:
        logger.warning(f"商品学习结果回读失败: {type(exc).__name__}")
        return 0
    return verified


class LearnWorker(QThread):
    """单商品学习工作线程：子进程执行浏览器提取脚本（--goods-id 模式）。

    与同步链路一致走 Playwright 子进程（商家后台接口要求 anti-content），
    本线程只做进程封装与结果判定，不在 Qt 线程内使用 Playwright。
    """
    learn_finished = pyqtSignal(object, bool, str)  # goods_id, success, message

    def __init__(self, shop_db_id: int, goods_id: int, parent=None):
        super().__init__(parent)
        self.shop_db_id = shop_db_id
        self.goods_id = goods_id
        self.reported_knowledge_size = None

    def run(self):
        goods_id = self.goods_id
        self.reported_knowledge_size = None
        try:
            from database.learning_service import ProductLearningService
            ProductLearningService().set_learn_status(self.shop_db_id, goods_id, 'learning')
        except Exception as exc:
            logger.warning(f"学习状态预置失败（继续学习流程）: {type(exc).__name__}")
        try:
            command = build_extract_command(self.shop_db_id, 1) + ["--goods-id", str(goods_id)]
            process = subprocess.run(command, capture_output=True, text=True,
                                     encoding="utf-8", timeout=900)
            output = (process.stdout or "") + (process.stderr or "")
            success = _extract_reported_success(process, goods_id)
            self.reported_knowledge_size = _reported_knowledge_size(process, goods_id)
            lines = [line.strip() for line in output.splitlines() if line.strip()]
            message = lines[-1] if lines else f"退出码 {process.returncode}"
            self.learn_finished.emit(goods_id, success, message)
        except Exception as exc:
            self.learn_finished.emit(goods_id, False, f"{type(exc).__name__}: {exc}")


class BatchLearnWorker(QThread):
    """批量学习线程（OneDesk 1:1 E03）：逐商品子进程浏览器提取。

    每个商品复用 --goods-id 单商品模式（商家后台接口要求 anti-content，
    必须走浏览器子进程），顺序执行以避免并发占用登录态；学习状态由
    线程直接落库，UI 通过信号同步行内徽章。
    """
    item_started = pyqtSignal(object)         # goods_id
    item_finished = pyqtSignal(object, bool)  # goods_id, success
    batch_finished = pyqtSignal(int, int, int, int, bool)  # total, done, success, failed, cancelled

    def __init__(self, shop_db_id: int, items, parent=None):
        super().__init__(parent)
        self.shop_db_id = shop_db_id
        self.items = list(items)
        self._cancelled = False
        self.reported_knowledge_sizes = {}

    def cancel(self):
        self._cancelled = True

    def run(self):
        from database.learning_service import (ProductLearningService,
                                               LEARN_STATUS_LEARNING,
                                               LEARN_STATUS_FAILED)
        service = ProductLearningService()
        self.reported_knowledge_sizes.clear()
        total = len(self.items)
        done = success = failed = 0
        cancelled = False
        for item in self.items:
            if self._cancelled:
                cancelled = True
                break
            goods_id = item['goods_id']
            self.item_started.emit(goods_id)
            try:
                service.set_learn_status(self.shop_db_id, goods_id, LEARN_STATUS_LEARNING)
            except Exception:
                pass
            try:
                command = build_extract_command(self.shop_db_id, 1) + ["--goods-id", str(goods_id)]
                process = subprocess.run(command, capture_output=True, text=True,
                                         encoding="utf-8", timeout=900)
                ok = _extract_reported_success(process, goods_id)
                size = _reported_knowledge_size(process, goods_id)
                if size is not None:
                    self.reported_knowledge_sizes[goods_id] = size
            except Exception:
                ok = False
            if not ok:
                try:
                    service.set_learn_status(self.shop_db_id, goods_id, LEARN_STATUS_FAILED)
                except Exception:
                    pass
            self.item_finished.emit(goods_id, ok)
            done += 1
            if ok:
                success += 1
            else:
                failed += 1
        self.batch_finished.emit(total, done, success, failed, cancelled)


def _product_thumbnail_placeholder_icon():
    pixmap = QPixmap(38, 38)
    pixmap.fill(QColor('#F1F4F8'))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor('#A8B5C5'), 1.2))
    painter.drawRoundedRect(8, 9, 22, 19, 2, 2)
    painter.drawEllipse(12, 13, 4, 4)
    painter.drawLine(10, 24, 16, 18)
    painter.drawLine(16, 18, 22, 24)
    painter.drawLine(22, 24, 26, 20)
    painter.end()
    return QIcon(pixmap)


def _product_detail_initial_size(available: QRect) -> QSize:
    """Use the reference-sized dialog while leaving screen-edge room."""
    return QSize(max(1, min(940, available.width() - 32)),
                 max(1, min(740, available.height() - 32)))


class ProductDetailDialog(QDialog):
    """产品知识详情对话框，支持编辑"""

    def __init__(self, product: ProductKnowledge, parent=None):
        super().__init__(parent)
        self.product = product
        self.setWindowTitle("产品知识详情")
        screen = parent.window().screen() if parent is not None else QApplication.primaryScreen()
        if screen is not None:
            self.resize(_product_detail_initial_size(screen.availableGeometry()))
        else:
            self.resize(700, 500)
        self._init_ui()
        apply_knowledge_dialog(self)
        self.setStyleSheet(self.styleSheet() + """
            QFrame#product-summary { background:#F3F7FA; border:0; border-radius:6px; }
            QLabel#product-summary-caption { color:#66758A; font-size:12px; }
            QLabel#product-knowledge-heading { color:#263A54; font-size:14px; font-weight:600; }
        """)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_learning_points(event.size())

    def _resize_learning_points(self, size):
        if hasattr(self, 'learn_points_scroll'):
            # Reserve room for the editor in a compact dialog, while making
            # more of a long, read-only result visible in larger windows.
            limit = min(200, 48 + max(0, size.height() - 400) * 2 // 5)
            if hasattr(self, 'copy_status') and not self.copy_status.isHidden():
                limit = max(32, limit - self.copy_status.sizeHint().height())
            width = max(80, size.width() - 100)
            needed = self.learn_points_label.fontMetrics().boundingRect(
                QRect(0, 0, width, 100000), int(Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere),
                self.learn_points_label.toPlainText()).height() + 6
            height = min(limit, max(32, needed))
            if self.learn_points_scroll.maximumHeight() != height:
                self.learn_points_scroll.setMaximumHeight(height)
                self.learn_points_frame.setMaximumHeight(height + 55)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # The summary uses a snapshot from the list; it never loads images itself.
        summary = QFrame()
        summary.setObjectName("product-summary")
        summary_layout = QHBoxLayout(summary)
        summary_layout.setContentsMargins(14, 10, 14, 10)
        summary_layout.setSpacing(12)
        self.product_image = QLabel()
        self.product_image.setFixedSize(64, 64)
        self.product_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_product_thumbnail(None)
        summary_layout.addWidget(self.product_image)
        product_facts = QVBoxLayout()
        product_facts.setSpacing(6)
        self.name_label = QLabel("商品名称")
        self.name_edit = QLineEdit(self.product.goods_name)
        self.name_edit.setAccessibleName("商品名称")
        self.name_edit.setMinimumHeight(32)
        product_facts.addWidget(self.name_label)
        product_facts.addWidget(self.name_edit)
        goods_id = getattr(self.product, "goods_id", None)
        if goods_id is not None:
            self.product_id_label = ProductElidedLabel(f"商品 ID：{goods_id}")
            self.product_id_label.setObjectName("product-summary-caption")
            self.product_id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            product_facts.addWidget(self.product_id_label)
        recorded_status = _product_display_learn_status(self.product)
        status_text = {'pending': '未学习', 'learning': '学习中', 'learned': '已学习',
                       'failed': '学习失败', 'unknown': '待核验'}[recorded_status]
        self.learning_status_label = QLabel(f"知识库学习状态：{status_text}")
        self.learning_status_label.setObjectName("product-summary-caption")
        self.learning_status_label.setToolTip("显示知识库保存的状态字段。现有商品知识可独立查看和编辑。")
        product_facts.addWidget(self.learning_status_label)
        summary_layout.addLayout(product_facts, 1)
        # Keep the name, editor and optional ID from overlapping when the
        # remaining dialog space is tight or the application font is larger.
        summary.setMinimumHeight(max(64, product_facts.minimumSize().height()) + 20)
        layout.addWidget(summary)

        # OneDesk 1:1（E03）：学习卖点展示（AI 学习产出的 key_points，只读）
        self.learn_points_label = QPlainTextEdit()
        self.learn_points_label.setObjectName("product-summary-caption")
        self.learn_points_label.setReadOnly(True)
        self.learn_points_label.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.learn_points_label.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.learn_points_label.setStyleSheet('QPlainTextEdit {background:transparent; border:0; color:#66758A; font-size:12px;}')
        self.learn_points_frame = QFrame()
        self.learn_points_frame.setObjectName("product-summary")
        learn_points_layout = QVBoxLayout(self.learn_points_frame)
        learn_points_layout.setContentsMargins(14, 10, 14, 10)
        points_heading = QLabel("已保存的学习卖点")
        points_heading.setToolTip("来自当前商品的知识库记录，可能来自较早的学习任务。")
        points_heading.setObjectName("product-knowledge-heading")
        learn_points_layout.addWidget(points_heading)
        self.learn_points_scroll = self.learn_points_label
        self.learn_points_scroll.setObjectName("product-points-scroll")
        self.learn_points_scroll.setAccessibleName("学习卖点内容")
        self.learn_points_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.learn_points_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.learn_points_scroll.setMinimumHeight(32)
        self.learn_points_scroll.setMaximumHeight(48)
        learn_points_layout.addWidget(self.learn_points_scroll)
        self._load_learning_points()
        self.learn_points_frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.learn_points_frame.setMaximumHeight(103)
        layout.addWidget(self.learn_points_frame, 1)

        # 提取内容
        self.content_label = QLabel("商品知识")
        self.content_label.setObjectName("product-knowledge-heading")
        content_header = QHBoxLayout()
        content_header.addWidget(self.content_label, 1)
        self.copy_content_button = QPushButton("复制内容")
        self.copy_content_button.setToolTip("复制当前编辑框中的商品知识，不会保存修改")
        self.copy_content_button.clicked.connect(self._copy_content)
        content_header.addWidget(self.copy_content_button)
        self.content_edit = QTextEdit()
        self.content_edit.setMinimumHeight(90)
        self.content_edit.setPlainText(self.product.extracted_content or "")
        self.content_edit.setAccessibleName("商品知识内容")
        self.content_edit.setPlaceholderText("暂无商品知识，可在这里手动编辑")
        layout.addLayout(content_header)
        layout.addWidget(self.content_edit, 1)
        self.copy_status = QLabel("")
        self.copy_status.setWordWrap(True)
        self.copy_status.hide()
        layout.addWidget(self.copy_status)

        # 按钮
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def set_shop_context(self, shop_name):
        """Show the already verified list's shop name as a read-only snapshot."""
        if not hasattr(self, 'product_id_label') or not isinstance(shop_name, str) or not shop_name.strip():
            return
        text = f"商品 ID：{self.product.goods_id} · 店铺：{shop_name.strip()}"
        self.product_id_label.set_full_text(text)

    def _load_learning_points(self):
        """解析 AI 学习产出的卖点（OneDesk 1:1 E03），无产物时隐藏整块区域。"""
        import json as _json
        raw = getattr(self.product, 'selling_points', None)
        points = []
        if raw:
            try:
                parsed = _json.loads(raw)
                if isinstance(parsed, list):
                    points = [str(p).strip() for p in parsed if str(p).strip()]
            except Exception:
                points = []
        if not points:
            self.learn_points_frame.hide()
            return
        self.learn_points_label.setPlainText("、".join(points))
        self.learn_points_label.setAccessibleName("学习卖点内容")

    def set_product_thumbnail(self, icon):
        available = isinstance(icon, QIcon) and not icon.isNull()
        displayed = icon if available else _product_thumbnail_placeholder_icon()
        self.product_image.setPixmap(displayed.pixmap(QSize(64, 64)))
        description = '商品图片' if available else '商品图片不可用，显示占位图'
        self.product_image.setAccessibleName(description)
        self.product_image.setToolTip(description)

    def _copy_content(self):
        text = self.content_edit.toPlainText()
        if not text.strip():
            self.copy_status.setText("暂无内容可复制，剪贴板未改变。")
        else:
            try:
                clipboard = QApplication.clipboard()
                if clipboard is None:
                    raise RuntimeError("clipboard_unavailable")
                clipboard.setText(text)
                if clipboard.text() == text:
                    self.copy_status.setText("已复制当前内容；未保存的修改仍需保存。")
                else:
                    self.copy_status.setText("复制结果未确认，请手动选择内容复制。")
            except Exception:
                self.copy_status.setText("复制失败，请手动选择内容复制。")
        self.copy_status.show()
        self._resize_learning_points(self.size())

    def get_data(self):
        """获取编辑后的数据"""
        return {
            "goods_name": self.name_edit.text().strip(),
            "extracted_content": self.content_edit.toPlainText().strip(),
        }

    def get_raw_snapshot(self):
        return {"goods_name": self.name_edit.text(),
                "extracted_content": self.content_edit.toPlainText()}


class CsAddEditDialog(QDialog):
    """客服知识添加/编辑对话框"""

    def __init__(
        self,
        shop_id: int,
        existing: Optional[CustomerServiceKnowledge] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.shop_id = shop_id
        self.existing = existing
        self.default_tags = ["物流", "售后", "支付", "商品规格", "优惠券", "会员", "发货时间", "退换货"]
        self.setWindowTitle("添加客服知识" if not existing else "编辑客服知识")
        self.resize(650, 500)
        self._init_ui()
        apply_knowledge_dialog(self)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        # 标题
        self.title_label = QLabel("标题:")
        self.title_edit = QLineEdit()
        if self.existing:
            self.title_edit.setText(self.existing.title)
        layout.addWidget(self.title_label)
        layout.addWidget(self.title_edit)

        # 内容
        self.content_label = QLabel("内容:")
        self.content_edit = QTextEdit()
        self.content_edit.setPlaceholderText("输入客服知识内容，例如：退换货政策说明...")
        if self.existing:
            self.content_edit.setPlainText(self.existing.content)
        layout.addWidget(self.content_label)
        layout.addWidget(self.content_edit)

        # 标签 - 预设复选框
        self.tags_label = QLabel("选择标签 (可多选):")
        layout.addWidget(self.tags_label)

        self.tag_checkboxes: List[QCheckBox] = []
        existing_tags = []
        if self.existing and self.existing.tags:
            existing_tags = [t.strip() for t in self.existing.tags.split(',') if t.strip()]

        tags_frame = QFrame()
        tags_layout = QGridLayout(tags_frame)
        tags_layout.setContentsMargins(0, 0, 0, 0)
        tags_layout.setSpacing(8)

        for index, tag in enumerate(self.default_tags):
            cb = QCheckBox(tag)
            if tag in existing_tags:
                cb.setChecked(True)
            tags_layout.addWidget(cb, index // 4, index % 4)
            self.tag_checkboxes.append(cb)

        layout.addWidget(tags_frame)

        # 自定义标签
        self.custom_label = QLabel("自定义标签 (逗号分隔):")
        self.custom_edit = QLineEdit()
        if self.existing and self.existing.tags:
            # 已有标签中不在预设列表的合并到自定义
            existing_custom = [
                t for t in existing_tags
                if t not in self.default_tags
            ]
            if existing_custom:
                self.custom_edit.setText(','.join(existing_custom))
        layout.addWidget(self.custom_label)
        layout.addWidget(self.custom_edit)

        # 启用
        self.enabled_cb = QCheckBox("启用")
        self.enabled_cb.setChecked(True)
        if self.existing:
            self.enabled_cb.setChecked(self.existing.enabled)
        layout.addWidget(self.enabled_cb)

        # 按钮
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def get_data(self):
        """获取数据"""
        title = self.title_edit.text().strip()
        content = self.content_edit.toPlainText().strip()
        enabled = self.enabled_cb.isChecked()

        # 收集选中的预设标签
        selected_tags = [
            cb.text() for cb in self.tag_checkboxes
                if cb.isChecked()
        ]

        # 添加自定义标签
        custom = self.custom_edit.text().strip()
        if custom:
            selected_tags.extend([t.strip() for t in custom.split(',') if t.strip()])

        # 去重
        selected_tags = list(dict.fromkeys(selected_tags))
        tags_str = ','.join(selected_tags) if selected_tags else None

        return {
            "title": title,
            "content": content,
            "tags": tags_str,
            "enabled": enabled,
        }

    def get_raw_snapshot(self):
        """Capture the actual editor fields, including whitespace and unchecked state."""
        return {
            "title": self.title_edit.text(),
            "content": self.content_edit.toPlainText(),
            "tags": [(cb.text(), cb.isChecked()) for cb in self.tag_checkboxes],
            "custom_tags": self.custom_edit.text(),
            "enabled": self.enabled_cb.isChecked(),
        }


class BaseRuleEditDialog(QDialog):
    """通用基础规则编辑对话框（全平台共享，不分店铺）。"""

    def __init__(self, rule: KnowledgeMetaEntry, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.setWindowTitle(f"编辑通用规则 - {rule.section_title or rule.scenario or ''}")
        self.resize(620, 440)
        self._init_ui()
        apply_knowledge_dialog(self)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("场景（规则名）:"))
        self.scenario_edit = QLineEdit(self.rule.scenario or "")
        layout.addWidget(self.scenario_edit)

        layout.addWidget(QLabel("买家问法（用 | 分隔）:"))
        self.aliases_edit = QTextEdit()
        self.aliases_edit.setFixedHeight(90)
        self.aliases_edit.setPlainText(self.rule.aliases or "")
        self.aliases_edit.setPlaceholderText("例如：掉色|破损|破洞|脱线|起球|瑕疵")
        layout.addWidget(self.aliases_edit)

        layout.addWidget(QLabel("处理口径:"))
        placeholder_help = QLabel("可使用 {发货地}、{默认快递}、{发货时效}。"
                                  "变量来自店铺六步配置，缺少对应信息时跳过本条规则。")
        placeholder_help.setWordWrap(True)
        layout.addWidget(placeholder_help)
        self.answer_edit = QTextEdit()
        self.answer_edit.setPlainText(self.rule.answer or "")
        layout.addWidget(self.answer_edit)

        self.enabled_cb = QCheckBox("启用（关闭后所有店都不再使用这条规则）")
        self.enabled_cb.setChecked(bool(self.rule.enabled))
        layout.addWidget(self.enabled_cb)

        self.answer_error = QLabel("请填写处理口径。")
        self.answer_error.hide()
        self.answer_edit.textChanged.connect(self.answer_error.hide)
        layout.addWidget(self.answer_error)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        if not self.answer_edit.toPlainText().strip():
            self.answer_error.show()
            self.answer_edit.setFocus()
            return
        super().accept()

    def get_data(self) -> Dict[str, object]:
        return {
            "scenario": self.scenario_edit.text().strip(),
            "aliases": self.aliases_edit.toPlainText().strip(),
            "answer": self.answer_edit.toPlainText().strip(),
            "enabled": self.enabled_cb.isChecked(),
        }

    def get_raw_snapshot(self):
        return {"scenario": self.scenario_edit.text(),
                "aliases": self.aliases_edit.toPlainText(),
                "answer": self.answer_edit.toPlainText(),
                "enabled": self.enabled_cb.isChecked()}


class SceneKnowledgeEditDialog(QDialog):
    """场景知识编辑对话框。"""

    def __init__(self, entry: Dict, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.setWindowTitle("编辑场景知识")
        self.resize(760, 560)
        self.setStyleSheet(SCENE_KNOWLEDGE_LIGHT_STYLE)
        self._init_ui()
        apply_knowledge_dialog(self)

    def _init_ui(self):
        layout = QVBoxLayout(self)

        self.section_edit = QLineEdit(self.entry.get("section_title", ""))
        self.intent_edit = QLineEdit(self.entry.get("sub_intent", ""))
        self.aliases_edit = QTextEdit()
        self.aliases_edit.setPlainText(self.entry.get("aliases", ""))
        self.aliases_edit.setPlaceholderText("多个问法用 / 分隔，例如：续航多久/能用多久/充满电能用多久")
        self.answer_edit = QTextEdit()
        self.answer_edit.setPlainText(self.entry.get("answer", ""))
        self.answer_edit.setPlaceholderText("填写客服可直接参考的标准答案")

        self.priority_spin = QSpinBox()
        self.priority_spin.setRange(0, 999)
        self.priority_spin.setValue(int(self.entry.get("priority", 0) or 0))
        self.enabled_cb = QCheckBox("启用")
        self.enabled_cb.setChecked(bool(self.entry.get("enabled", True)))

        layout.addWidget(QLabel("分类标题:"))
        layout.addWidget(self.section_edit)
        layout.addWidget(QLabel("细分意图:"))
        layout.addWidget(self.intent_edit)
        layout.addWidget(QLabel("问法 aliases（用 / 分隔）:"))
        layout.addWidget(self.aliases_edit, 1)
        layout.addWidget(QLabel("答案 answer:"))
        layout.addWidget(self.answer_edit, 2)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("优先级:"))
        bottom.addWidget(self.priority_spin)
        bottom.addWidget(self.enabled_cb)
        bottom.addStretch()
        layout.addLayout(bottom)

        self.required_field_hint = QLabel()
        self.required_field_hint.hide()
        self.aliases_edit.textChanged.connect(self.required_field_hint.hide)
        self.answer_edit.textChanged.connect(self.required_field_hint.hide)
        layout.addWidget(self.required_field_hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        for field, message in ((self.aliases_edit, "请填写买家问法。"),
                               (self.answer_edit, "请填写答案。")):
            if not field.toPlainText().strip():
                self.required_field_hint.setText(message)
                self.required_field_hint.show()
                field.setFocus()
                return
        super().accept()

    def get_data(self) -> Dict:
        return {
            "section_title": self.section_edit.text().strip(),
            "sub_intent": self.intent_edit.text().strip(),
            "aliases": self.aliases_edit.toPlainText().strip(),
            "answer": self.answer_edit.toPlainText().strip(),
            "priority": self.priority_spin.value(),
            "enabled": self.enabled_cb.isChecked(),
        }

    def get_raw_snapshot(self):
        return {"section_title": self.section_edit.text(), "sub_intent": self.intent_edit.text(),
                "aliases": self.aliases_edit.toPlainText(), "answer": self.answer_edit.toPlainText(),
                "priority": self.priority_spin.value(), "enabled": self.enabled_cb.isChecked()}


class SceneKnowledgeListDialog(QDialog):
    """某个商品某个场景的知识列表。"""

    def __init__(
        self,
        knowledge_service: KnowledgeService,
        shop_id: int,
        goods_id: int,
        goods_name: str,
        scene_key: str,
        parent=None,
        identity_guard=None,
        entry_guard=None,
        save_draft=None,
    ):
        super().__init__(parent)
        self.knowledge_service = knowledge_service
        self.shop_id = shop_id
        self.goods_id = goods_id
        self.goods_name = goods_name
        self.scene_key = scene_key
        self.identity_guard = identity_guard or (lambda: False)
        self.entry_guard = entry_guard or (lambda _entry: False)
        self.save_draft = save_draft or (lambda _entry, _snapshot, _state: None)
        self.entries: List[Dict] = []
        scene_label = {"presale": "售前", "insale": "售中", "aftersale": "售后"}.get(scene_key, scene_key)
        self.setWindowTitle(f"{scene_label}知识 - {goods_id}")
        self.resize(1100, 720)
        self.setStyleSheet(SCENE_KNOWLEDGE_LIGHT_STYLE)
        self._init_ui()
        self.ready = self._refresh_entries()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        title = QLabel(f"{self.goods_id}  {self.goods_name}")
        layout.addWidget(title)

        self.table = TableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["分类", "细分意图", "优先级", "问法", "答案", "操作"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 90)
        self.table.cellDoubleClicked.connect(lambda row, _: self._edit_entry(row))
        layout.addWidget(self.table, 1)

        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("点击知识行后，这里显示完整问法和答案")
        self.table.cellClicked.connect(self._show_entry_detail)
        layout.addWidget(self.detail)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _refresh_entries(self):
        if not self.identity_guard():
            self.entries = []
            self.table.setRowCount(0)
            self.detail.clear()
            return False
        try:
            entries = self.knowledge_service.list_scene_knowledge_by_goods(
                self.scene_key, self.shop_id, self.goods_id)
        except Exception:
            self.entries = []
            self.table.setRowCount(0)
            self.detail.clear()
            return False
        if not self.identity_guard():
            self.entries = []
            self.table.setRowCount(0)
            self.detail.clear()
            return False
        self.entries = entries
        self.table.setRowCount(len(self.entries))
        for row, item in enumerate(self.entries):
            values = [
                item.get("section_title", ""),
                item.get("sub_intent", ""),
                str(item.get("priority", 0)),
                item.get("aliases", ""),
                item.get("answer", ""),
            ]
            for col, value in enumerate(values):
                preview = value or ""
                if col in (3, 4) and len(preview) > 120:
                    preview = preview[:120] + "..."
                table_item = QTableWidgetItem(preview)
                if col in (0, 1, 2):
                    table_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, col, table_item)

            edit_btn = PushButton("编辑")
            edit_btn.clicked.connect(lambda _, r=row: self._edit_entry(r))
            self.table.setCellWidget(row, 5, edit_btn)

        self.detail.clear()
        return True

    def _show_entry_detail(self, row: int, column: int):
        if not self.identity_guard():
            self.detail.clear()
            self.table.setRowCount(0)
            self.entries = []
            self.reject()
            return
        if row < 0 or row >= len(self.entries):
            return
        item = self.entries[row]
        self.detail.setPlainText(
            "分类：{section}\n细分意图：{intent}\n优先级：{priority}\n\n问法：\n{aliases}\n\n答案：\n{answer}".format(
                section=item.get("section_title", ""),
                intent=item.get("sub_intent", ""),
                priority=item.get("priority", 0),
                aliases=item.get("aliases", ""),
                answer=item.get("answer", ""),
            )
        )

    def _edit_entry(self, row: int):
        if row < 0 or row >= len(self.entries):
            return
        entry = dict(self.entries[row])
        if not self.identity_guard() or not self.entry_guard(entry):
            QMessageBox.warning(self, "无法编辑", "店铺、商品或知识身份无法确认，请重新打开。")
            return
        original = _edit_fields(entry, _SCENE_EDIT_FIELDS)
        dialog = SceneKnowledgeEditDialog(entry, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.get_data()
        snapshot = dialog.get_raw_snapshot()
        if not data["aliases"] or not data["answer"]:
            self.save_draft(entry, snapshot, '未提交')
            QMessageBox.warning(self, "保存失败", "问法和答案不能为空")
            return
        if not self.identity_guard() or not self.entry_guard(entry) or not self.identity_guard():
            self.save_draft(entry, snapshot, '未提交')
            QMessageBox.warning(self, "保存失败", "店铺、商品或知识已变化，草稿已保留。")
            return
        try:
            rows = self.knowledge_service.list_scene_knowledge_by_goods(
                self.scene_key, self.shop_id, self.goods_id)
            matches = [item for item in rows if item.get('id') == entry['id']]
            current = _edit_fields(matches[0], _SCENE_EDIT_FIELDS) if len(matches) == 1 else None
        except Exception:
            current = None
        if (original is None or current is None or current != original
                or not self.identity_guard() or not self.entry_guard(entry) or not self.identity_guard()):
            self.save_draft(entry, snapshot, '未提交')
            QMessageBox.warning(self, "保存失败", "知识内容或状态已变化，或读取失败；草稿已保留，请重新核对。")
            return
        try:
            ok = self.knowledge_service.update_scene_knowledge(
                self.scene_key, entry["id"], aliases=data["aliases"], answer=data["answer"],
                sub_intent=data["sub_intent"], section_title=data["section_title"],
                priority=data["priority"], enabled=data["enabled"])
        except Exception:
            self.save_draft(entry, snapshot, '结果未确认')
            QMessageBox.warning(self, "保存结果未确认", "草稿已保留，请先核对，避免重复操作。")
            return
        if ok:
            if not self._refresh_entries():
                self.detail.setPlainText("保存已完成，但列表读取失败；请关闭后重新打开核对。")
        else:
            self.save_draft(entry, snapshot, '结果未确认')
            QMessageBox.warning(self, "保存失败", "知识不存在或场景无效，草稿已保留。")


class KnowledgeUI(QWidget):
    """知识库管理主界面"""

    product_strategy_requested = pyqtSignal(object)
    shop_ai_settings_requested = pyqtSignal()
    PRODUCT_PAGE_SIZE = 50

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName('KnowledgeUI')
        self.resize(900, 700)

        # 从DI容器获取服务
        self.knowledge_service: KnowledgeService = container.get(KnowledgeService)
        self.product_sync = ProductSyncService(self.knowledge_service)

        # 当前选中的店铺
        self.current_shop_id: Optional[int] = None
        self._current_shop_identity = None
        self._shop_identities = {}
        # 店铺缓存 {shop_id: shop_name}
        self._shop_cache: Dict[int, str] = {}
        # OneDesk 对齐（2026-11-12）：任务进度抽屉（productlearncontrol TaskDrawer）
        self._task_drawer = None

        # 懒加载标志：只在首次切换到对应标签页时加载数据
        self._product_loaded = False
        self._cs_loaded = False
        self._scene_loaded = False
        self._base_rules_loaded = False
        self._base_rules_refresh_required = False
        self._base_rules_generation = 0
        self._base_rule_drafts = []
        self._scene_products: List[ProductKnowledge] = []
        self._product_cache: List[ProductKnowledge] = []
        self._product_cache_shop_id: Optional[int] = None
        self._product_page_index = 0
        self._product_page_count = 0
        self._product_page_key = None
        self._shop_view_epoch = 0
        self._knowledge_hidden = False
        self._product_search_dirty = False
        self._cs_search_dirty = False
        self._knowledge_view_epoch = 0
        self._cs_refresh_depth = 0
        self._cs_read_generation = 0
        self._product_scene_read_generation = {"product": 0, "scene": 0}
        self._product_scene_depth = {"product": 0, "scene": 0}
        self._product_read_dirty = False
        self._scene_read_dirty = False
        self._sync_workers = set()
        self._sync_starting = False
        self._thumbnail_generation = 0
        self._thumbnail_rows = {}
        self._thumbnail_requested = set()
        self._thumbnail_pixmaps = OrderedDict()
        self._thumbnail_bad = OrderedDict()
        self._thumbnail_placeholder_icon = None
        self._thumbnail_loader = None
        self._thumbnail_closed = False
        self._thumbnail_timer = QTimer(self)
        self._thumbnail_timer.setSingleShot(True)
        self._thumbnail_timer.timeout.connect(self._request_visible_product_thumbnails)
        self._thumbnail_retry_timer = QTimer(self)
        self._thumbnail_retry_timer.setSingleShot(True)
        self._thumbnail_retry_timer.timeout.connect(self._schedule_product_thumbnails)
        self._product_read_failed = False
        self._scene_read_failed = False
        # OneDesk 1:1（E03 商品学习）：正在学习的商品 ID 集合（学习按钮去抖）。
        self._learning_product_keys: set = set()
        self._active_learning_tasks = {}
        self._recent_learning_tasks = deque(maxlen=50)
        # 标签缓存，避免重复重建下拉框
        self._last_cs_tags: tuple = ()
        self._cs_tag_popup_pending = False
        self._cs_drafts = []
        self._cs_draft_viewers = WeakSet()
        self._case_read_notice = None

        self._init_ui()
        self._load_shops()

    def _init_ui(self):
        """初始化UI"""
        main_layout = QVBoxLayout(self)
        # A wide filter row may temporarily raise the layout minimum above a
        # later requested window width, preventing the resize event that wraps
        # that row. Let the responsive layouts handle the smaller width.
        main_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        title = QLabel("知识库", self)
        title.setObjectName("knowledge-title")
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        self.content_import_button = PushButton("内容导入", self)
        self.content_import_button.clicked.connect(self._toggle_content_import)
        header.addWidget(self.content_import_button)
        main_layout.addLayout(header)

        # 顶部店铺选择栏
        shop_bar = QHBoxLayout()
        shop_bar.setSpacing(8)

        shop_label = QLabel("当前店铺:")
        shop_label.setFixedWidth(60)
        self.shop_combo = ComboBox()
        shop_label.setBuddy(self.shop_combo)
        self.shop_combo.setAccessibleName("当前知识库店铺")
        self.shop_combo.setMinimumWidth(180)
        self.shop_combo.setMaximumWidth(320)
        self.shop_combo.currentIndexChanged.connect(self._on_shop_changed)

        shop_bar.addWidget(shop_label)
        shop_bar.addWidget(self.shop_combo)
        shop_bar.addStretch()

        self.knowledge_shop_controls = QWidget(self)
        shop_controls = QVBoxLayout(self.knowledge_shop_controls)
        shop_controls.setContentsMargins(0, 0, 0, 0)
        shop_controls.setSpacing(main_layout.spacing())
        shop_controls.addLayout(shop_bar)

        self.shop_empty_hint = QLabel(
            '已接入的店铺可在<a href="shop-ai-settings">店铺 AI 配置</a>中点击「创建本店知识库」。'
            '首次接入请从左侧「＋」添加店铺。', self)
        self.shop_empty_hint.setObjectName("knowledge-shop-empty-hint")
        self.shop_empty_hint.setTextFormat(Qt.TextFormat.RichText)
        self.shop_empty_hint.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                                     | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.shop_empty_hint.setOpenExternalLinks(False)
        self.shop_empty_hint.linkActivated.connect(self._open_shop_ai_settings_from_hint)
        self.shop_empty_hint.setWordWrap(True)
        self.shop_empty_hint.setStyleSheet("color: #586B89; font-size: 12px;")
        self.shop_empty_hint.hide()
        shop_controls.addWidget(self.shop_empty_hint)
        self.shop_setup_hint = QLabel(
            '其他已接入店铺可在<a href="shop-ai-settings">店铺 AI 配置</a>中建立本店知识库。', self)
        self.shop_setup_hint.setObjectName("knowledge-shop-setup-hint")
        self.shop_setup_hint.setTextFormat(Qt.TextFormat.RichText)
        self.shop_setup_hint.setTextInteractionFlags(self.shop_empty_hint.textInteractionFlags())
        self.shop_setup_hint.setOpenExternalLinks(False)
        self.shop_setup_hint.linkActivated.connect(self._open_shop_ai_settings_from_hint)
        self.shop_setup_hint.setWordWrap(True)
        self.shop_setup_hint.setStyleSheet(self.shop_empty_hint.styleSheet())
        self.shop_setup_hint.hide()
        shop_controls.addWidget(self.shop_setup_hint)
        main_layout.addWidget(self.knowledge_shop_controls)

        # SegmentedWidget 标签切换
        self.pivot = SegmentedWidget(self)
        self.pivot.setIndicatorColor('#1B5CFF', '#1B5CFF')
        self.pivot.setMaximumWidth(680)
        self.stacked_widget = QStackedWidget(self)

        # 初始化页面
        self._init_product_tab()
        self._init_cs_tab()
        self._init_scene_tab()
        self._init_base_rules_tab()
        self._init_content_import_tab()

        # 添加页面到 stacked_widget
        self.stacked_widget.addWidget(self.product_tab)
        self.stacked_widget.addWidget(self.cs_tab)
        self.stacked_widget.addWidget(self.scene_tab)
        self.stacked_widget.addWidget(self.base_rules_tab)
        self.stacked_widget.addWidget(self.content_import_tab)

        # 添加 SegmentedWidget 按钮（带懒加载）
        self.pivot.addItem(
            routeKey="product",
            text="产品知识",
            onClick=lambda: self._switch_to_product_tab()
        )
        self.pivot.addItem(
            routeKey="cs_knowledge",
            text="案例库",
            onClick=lambda: self._switch_to_cs_tab()
        )
        self.pivot.addItem(
            routeKey="scene_knowledge",
            text="场景知识库",
            onClick=lambda: self._switch_to_scene_tab()
        )
        self.pivot.addItem(
            routeKey="base_rules",
            text="通用规则",
            onClick=lambda: self._switch_to_base_rules_tab()
        )
        self.pivot.setCurrentItem("product")
        self.stacked_widget.currentChanged.connect(self._update_content_import_button)

        # Preserve all four labels at narrow widths; the scrollbar is shown
        # only when the existing segmented control cannot fit in the viewport.
        self.pivot_scroll = KnowledgeTabScrollArea(self.pivot, self)
        pivot_layout = QHBoxLayout()
        pivot_layout.addWidget(self.pivot_scroll, 1)
        pivot_layout.addStretch()
        main_layout.addLayout(pivot_layout)

        main_layout.addWidget(self.stacked_widget)

        self.setLayout(main_layout)
        from ui.knowledge_visual import apply_knowledge_visual
        apply_knowledge_visual(self)
        self._cs_empty_default = self.cs_table.empty_hint.text()
        self._product_empty_default = self.product_table.empty_hint.text()
        self._scene_empty_default = self.scene_product_table.empty_hint.text()
        logger.info("KnowledgeUI 初始化完成")

    def _open_shop_ai_settings_from_hint(self, target):
        if target == "shop-ai-settings" and (
                not self.shop_empty_hint.isHidden() or not self.shop_setup_hint.isHidden()):
            self.shop_ai_settings_requested.emit()

    @staticmethod
    def _identity_map(shops):
        """Only unambiguous persisted platform identities may own a draft."""
        by_id = {}
        identities = {}
        for shop in shops:
            db_id = getattr(shop, 'id', None)
            channel = getattr(shop, 'channel_id', None)
            platform_id = getattr(shop, 'shop_id', None)
            identity = (channel, platform_id) if (
                isinstance(channel, int) and not isinstance(channel, bool) and channel > 0
                and isinstance(platform_id, str) and platform_id.strip()
                and platform_id == platform_id.strip()
            ) else None
            by_id.setdefault(db_id, []).append(identity)
            if identity is not None:
                identities[identity] = identities.get(identity, 0) + 1
        return {db_id: values[0] if len(values) == 1 and values[0] is not None
                and identities[values[0]] == 1 else None for db_id, values in by_id.items()}

    def _verified_shop_identity(self, shop_id):
        if shop_id is None or self.current_shop_id != shop_id or self._current_shop_identity is None:
            return None
        try:
            identity = self._identity_map(self.knowledge_service.get_all_shops()).get(shop_id)
        except Exception:
            return None
        if self.current_shop_id != shop_id or identity != self._current_shop_identity:
            return None
        return identity

    def _clear_shop_view(self):
        self._close_case_read_notice()
        self._shop_view_epoch += 1
        self._thumbnail_generation += 1
        self._thumbnail_rows.clear()
        self._thumbnail_requested.clear()
        self._thumbnail_timer.stop()
        self._product_search_timer.stop()
        self._cs_search_timer.stop()
        for field in (self.product_id_search, self.product_name_search,
                      self.cs_search_edit, self.scene_product_search):
            with QSignalBlocker(field):
                field.clear()
        self._product_search_dirty = False
        self._cs_search_dirty = False
        self._scene_search_timer.stop()
        self._scene_search_dirty = False
        self.scene_product_table.setEnabled(True)
        self._product_cache = []
        self._product_cache_shop_id = None
        self._product_page_index = 0
        self._product_page_key = None
        self._reset_product_pagination()
        self._scene_products = []
        for table in (self.product_table, self.cs_table, self.scene_product_table):
            table.setRowCount(0)
        self.product_hint_label.clear()
        self._product_read_failed = self._scene_read_failed = False
        self.product_retry_btn.hide()
        self.scene_retry_btn.hide()
        self.sync_btn.hide()
        self.product_entry_btn.setEnabled(False)
        self.clear_btn.setEnabled(False)
        self._arrange_product_toolbar()
        self.product_table.empty_hint.setText(self._product_empty_default)
        self.scene_product_table.empty_hint.setText(self._scene_empty_default)
        self.cs_hint_label.clear()
        self.cs_retry_btn.hide()
        self.cs_table.empty_hint.setText(self._cs_empty_default)

    def show_source_cases(self, source, *, request_current):
        """Open the case tab for an exact local shop row and platform identity."""
        return self._show_verified_shop_tab(source, "cs_knowledge", request_current)

    def show_shop_products(self, source, *, request_current):
        """Open products under the exact local shop row and platform identity."""
        return self._show_verified_shop_tab(source, "product", request_current)

    def _show_verified_shop_tab(self, source, tab, request_current):
        if (not isinstance(source, tuple) or len(source) != 3 or type(source[0]) is not int
                or source[0] <= 0 or not all(isinstance(value, str) and value for value in source[1:])
                or not request_current()):
            return False
        return self._load_shops(source=source, tab=tab, request_current=request_current)

    def _load_shops(self, *, source=None, tab=None, request_current=None):
        """重载店铺列表；同一店铺仍存在时保留页签、筛选与当前表格。"""
        previous_id = self.current_shop_id
        try:
            shops = self.knowledge_service.get_all_shops()
            identities = self._identity_map(shops)
        except Exception:
            if source is not None:
                return False
            self.shop_empty_hint.hide()
            self.shop_setup_hint.hide()
            if self.shop_combo.count() == 0:
                with QSignalBlocker(self.shop_combo):
                    self.shop_combo.addItem("店铺读取失败")
                    self.shop_combo.setItemData(0, None)
            elif (self.shop_combo.count() == 1 and self.shop_combo.itemData(0) is None
                    and self.shop_combo.itemText(0) == "暂无可用店铺"):
                self.shop_combo.setItemText(0, "店铺读取失败")
            self._shop_identities = {}
            self._current_shop_identity = None
            self._sync_shop_picker_description()
            self._invalidate_cs_draft_viewers()
            self._clear_shop_view()
            self._product_scene_read_error('product')
            self._product_scene_read_error('scene')
            self._case_read_error()
            self._sync_cs_draft_button()
            self._show_message('warning', '店铺身份读取失败，暂无法查看草稿或提交案例。')
            return
        if source is not None:
            source_id, platform, official_id = source
            identity = identities.get(source_id)
            if identity is None or identity[1] != official_id or not request_current():
                return False
            metadata = self._shop_name_platform_map(shop_id=source_id, identity=identity).get(source_id)
            if not metadata or metadata[1] != platform or not request_current():
                return False
        self._shop_identities = identities
        blocker = QSignalBlocker(self.shop_combo)
        self.shop_combo.clear()
        self._shop_cache.clear()
        if not shops:
            self._close_case_read_notice()
            self._shop_view_epoch += 1
            self.shop_combo.addItem("暂无可用店铺")
            self.shop_combo.setItemData(0, None)
            self._sync_shop_picker_description()
            self.shop_empty_hint.show()
            self.shop_setup_hint.hide()
            del blocker
            self.current_shop_id = None
            self._current_shop_identity = None
            self._invalidate_cs_draft_viewers()
            self._product_loaded = self._cs_loaded = self._scene_loaded = False
            self._last_cs_tags = ()
            self._scene_products = []
            self._product_cache = []
            self._product_cache_shop_id = None
            self._product_search_timer.stop()
            self.product_hint_label.clear()
            self._product_read_failed = self._scene_read_failed = False
            self.product_retry_btn.hide()
            self.scene_retry_btn.hide()
            self.sync_btn.hide()
            self.product_entry_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)
            self.product_sync_scope_label.clear()
            self._arrange_product_toolbar()
            self.product_table.empty_hint.setText(self._product_empty_default)
            self.scene_product_table.empty_hint.setText("暂无可显示的场景商品")
            with QSignalBlocker(self.tag_combo):
                self.tag_combo.clear()
                self.tag_combo.addItem("全部", None)
            for table in (self.product_table, self.cs_table, self.scene_product_table):
                table.setRowCount(0)
            self.cs_table.empty_hint.setText("暂无可显示的案例")
            self.cs_hint_label.clear()
            self.cs_retry_btn.hide()
            self._sync_cs_draft_button()
            return

        self.shop_empty_hint.hide()
        self.shop_setup_hint.show()
        selected_index = 0
        desired_id = source[0] if source is not None else previous_id
        for i, (shop, label) in enumerate(zip(shops, _knowledge_shop_labels(shops))):
            self.shop_combo.addItem(label)
            self.shop_combo.setItemData(i, shop.id)
            self._shop_cache[shop.id] = shop.shop_name
            if shop.id == desired_id:
                selected_index = i
        self.shop_combo.setCurrentIndex(selected_index)
        self._sync_shop_picker_description()
        selected_id = self.shop_combo.itemData(selected_index)
        del blocker
        if source is not None:
            target_page = self.product_tab if tab == "product" else self.cs_tab
            self._suspend_search_timers()
            self.pivot.setCurrentItem(tab)
            self.stacked_widget.setCurrentWidget(target_page)
        if selected_id != previous_id or self._current_shop_identity != identities.get(selected_id):
            self._on_shop_changed(selected_index)
        elif source is not None:
            if tab == "product":
                self._refresh_product_table()
                self._product_loaded = True
            else:
                self._refresh_cs_table()
                self._cs_loaded = True
        if source is not None:
            return (request_current() and self.current_shop_id == source_id
                    and self._current_shop_identity == identity
                    and self.stacked_widget.currentWidget() is target_page)

    def _switch_to_product_tab(self):
        """切换到产品知识标签页（懒加载）"""
        self._suspend_search_timers()
        self.stacked_widget.setCurrentWidget(self.product_tab)
        if self.current_shop_id is not None:
            self._refresh_product_table()
            self._product_loaded = True

    def _switch_to_cs_tab(self):
        """切换到案例库（本店已积累的问答案例，含禁用条目）。"""
        self._suspend_search_timers()
        self.stacked_widget.setCurrentWidget(self.cs_tab)
        if self.current_shop_id is not None:
            self._refresh_cs_table()
            self._cs_loaded = True

    def _switch_to_scene_tab(self):
        """切换到场景知识库标签页。"""
        self._suspend_search_timers()
        self.stacked_widget.setCurrentWidget(self.scene_tab)
        if self.current_shop_id is not None:
            self._refresh_scene_products()
            self._scene_loaded = True

    def _switch_to_base_rules_tab(self):
        """切换到通用规则标签页（不分店铺，懒加载）。"""
        self._suspend_search_timers()
        self.stacked_widget.setCurrentWidget(self.base_rules_tab)
        if not self._base_rules_loaded:
            self._refresh_base_rules_table()

    def _init_content_import_tab(self):
        """初始化内容导入标签页（导入聊天记录导出/问答文本，自动提取入库）。"""
        self.content_import_tab = ContentImportTab(self, knowledge_service=self.knowledge_service)
        self.content_import_tab.cases_changed.connect(self._invalidate_imported_cases)

    def _invalidate_imported_cases(self, scope):
        if scope == (self.current_shop_id, self._current_shop_identity):
            self._cs_loaded = False

    def _switch_to_content_import_tab(self):
        """首次打开沿用知识库店铺，之后保留独立的导入选择。"""
        preferred_scope = (self.current_shop_id, self._current_shop_identity)
        self._suspend_search_timers()
        self.pivot.setCurrentItem("cs_knowledge")
        self.stacked_widget.setCurrentWidget(self.content_import_tab)
        self.content_import_tab.load_shops(preferred_scope=preferred_scope)

    def _toggle_content_import(self):
        if self.stacked_widget.currentWidget() is self.content_import_tab:
            self._switch_to_cs_tab()
        else:
            self._switch_to_content_import_tab()

    def _update_content_import_button(self, _index):
        page = self.stacked_widget.currentWidget()
        importing = page is self.content_import_tab
        self.content_import_button.setText("返回案例库" if importing else "内容导入")
        self.knowledge_shop_controls.setVisible(not importing and page is not self.base_rules_tab)

    def _sync_shop_picker_description(self):
        label = self.shop_combo.currentText()
        selected = self.shop_combo.currentData()
        description = label
        if selected is not None and self._shop_identities.get(selected) is None:
            description = f"{label}（店铺身份待核验）"
        self.shop_combo.setAccessibleName(f"当前知识库店铺：{description}" if description else "当前知识库店铺")
        self.shop_combo.setToolTip(_literal_product_tooltip(description) if description else "")
        self.shop_combo.setAccessibleDescription(description)

    def _on_shop_changed(self, index: int):
        """店铺切换（懒加载，只刷新当前可见标签页）"""
        self._sync_shop_picker_description()
        shop_id = self.shop_combo.itemData(index)
        if shop_id is not None:
            identity = self._shop_identities.get(shop_id)
            if shop_id != self.current_shop_id or identity != self._current_shop_identity:
                # 不让旧店缓存或未触发的防抖回调显示在新店下。
                self._clear_shop_view()
            self.current_shop_id = shop_id
            self._current_shop_identity = identity
            self._invalidate_cs_draft_viewers()
            self._sync_cs_draft_button()
            self._product_loaded = False
            self._cs_loaded = False
            self._scene_loaded = False
            self._last_cs_tags = ()
            # 换店后旧标签可能在本店不存在，重置到「全部」否则会显示 0 条
            self._cs_tag_popup_pending = False
            menu = self.tag_combo.dropMenu
            try:
                if menu is not None and menu.isVisible():
                    menu.close()
            except RuntimeError:
                pass
            with QSignalBlocker(self.tag_combo):
                self.tag_combo.clear()
                self.tag_combo.addItem("全部", None)
            # 只刷新当前可见的标签页（通用规则与店铺无关，不刷新）
            if self.stacked_widget.currentWidget() == self.product_tab:
                self._refresh_product_table()
                self._product_loaded = True
            elif self.stacked_widget.currentWidget() == self.cs_tab:
                self._refresh_cs_table()
                self._cs_loaded = True
            elif self.stacked_widget.currentWidget() == self.scene_tab:
                self._refresh_scene_products()
                self._scene_loaded = True

    def _shop_name_platform_map(self, *, shop_id=None, identity=None, include_binding=False):
        """Read task drawer metadata or resolve a verified shop for product rows."""
        try:
            with self.knowledge_service.get_session() as session:
                from sqlalchemy import select
                from sqlalchemy.orm import joinedload
                query = select(Shop).options(joinedload(Shop.channel))
                if shop_id is not None:
                    if identity is None:
                        return {}
                    channel_id, official_shop_id = identity
                    query = query.where(Shop.id == shop_id, Shop.channel_id == channel_id,
                                        Shop.shop_id == official_shop_id)
                rows = session.execute(query).scalars().all()
                bindings = self._identity_map(rows) if include_binding else {}
                result = {}
                for shop in rows:
                    metadata = (shop.shop_name, getattr(getattr(shop, 'channel', None), 'channel_name', '') or '')
                    if include_binding:
                        metadata += (bindings.get(shop.id),)
                    result[shop.id] = metadata
                return result
        except Exception:
            if shop_id is None:
                # The task drawer distinguishes read failures from an empty shop directory.
                raise
            return {}

    def _open_task_drawer(self):
        """打开任务进度抽屉（OneDesk TaskDrawer 对齐）。"""
        from ui.sync_task_drawer import SyncTaskDrawer
        if self._task_drawer is None or sip.isdeleted(self._task_drawer):
            self._task_drawer = SyncTaskDrawer(
                self, shop_lookup=lambda: self._shop_name_platform_map(include_binding=True),
                learning_tasks=self._learning_task_records,
                product_knowledge=self._learning_product_knowledge)
        self._task_drawer.load_tasks()
        self._task_drawer.show()
        self._task_drawer.raise_()
        self._task_drawer.activateWindow()

    def _learning_task_records(self):
        return [dict(task) for task in (
            *reversed(self._active_learning_tasks.values()), *self._recent_learning_tasks)]

    def _learning_product_knowledge(self, target):
        """Read the task's original product independently of the selected store."""
        shop_id, identity, goods_id, product_id = target
        service = self.knowledge_service
        try:
            if identity is None or self._identity_map(service.get_all_shops()).get(shop_id) != identity:
                return None
            product = service.get_product_by_goods_id(shop_id, goods_id)
            if product is None or (product.shop_id, product.goods_id, product.id) != (shop_id, goods_id, product_id):
                return None
            shops = service.get_all_shops()
            if self._identity_map(shops).get(shop_id) != identity:
                return None
            shop = next(shop for shop in shops if shop.id == shop_id)
            status = {
                'pending': '未学习', 'learning': '学习中', 'learned': '已学习',
                'failed': '学习失败', 'unknown': '待核验',
            }[_product_display_learn_status(product)]
            updated = getattr(product, 'updated_at', None)
            rows = [
                '以下为当前知识库记录。任务结果见任务详情。',
                '',
                f'店铺  {shop.shop_name or shop_id}',
                f'商品  {product.goods_name or "—"}',
                f'商品 ID  {goods_id}',
                f'库内学习状态  {status}',
            ]
            if isinstance(updated, datetime):
                rows.append(f'最近更新  {updated:%Y-%m-%d %H:%M:%S}')
            content = (product.extracted_content or '').strip() or '暂无已保存的商品知识。'
            return '\n'.join((*rows, '', '商品知识', content))
        except Exception as exc:
            logger.warning(f'学习任务商品知识回读失败: {type(exc).__name__}')
            return None

    def _open_product_catalog(self):
        from sqlalchemy import func, select
        from core.reception_reply_strategies import official_id_present
        from database.models import Channel

        view_context = (self._shop_view_epoch, self._knowledge_view_epoch)
        saved_view = getattr(self, '_product_catalog_view', None) or _ProductCatalogView()
        criteria = saved_view.criteria
        dialog = QDialog(self)
        dialog.setWindowTitle('跨店商品总览')
        screen = dialog.screen()
        available = screen.availableGeometry() if screen is not None else None
        if available is not None and available.isValid():
            dialog.resize(min(760, max(1, available.width() - 24)),
                          min(480, max(1, available.height() - 48)))
        else:
            dialog.resize(760, 480)
        layout = QVBoxLayout(dialog)
        source_note = QLabel('显示各店铺已入库的商品知识。', dialog)
        source_note.setWordWrap(True)
        layout.addWidget(source_note)
        filters = QGridLayout()
        platform = ComboBox(dialog)
        platform.setAccessibleName('按平台筛选商品')
        platform.addItem('全部平台', userData=None)
        for key in ('douyin', 'pinduoduo'):
            platform.addItem(_product_platform_label(key), userData=key)
        if criteria[0] is not None and platform.findData(criteria[0]) < 0:
            platform.addItem(_product_platform_label(criteria[0]), userData=criteria[0])
        platform.setCurrentIndex(platform.findData(criteria[0]))
        search = QLineEdit(dialog)
        search.setAccessibleName('按商品名称或完整商品 ID 搜索')
        search.setPlaceholderText('商品名称或完整商品 ID')
        search.setText(criteria[1])
        shop_search = QLineEdit(dialog)
        shop_search.setPlaceholderText('店铺名称')
        shop_search.setAccessibleName('按店铺名称筛选')
        shop_search.setText(criteria[2])
        state_labels = {'pending': '未学习', 'learning': '学习中',
                        'learned': '已学习', 'failed': '学习失败'}
        learning_state = ComboBox(dialog)
        learning_state.setAccessibleName('按学习状态筛选')
        learning_state.addItem('全部状态', userData=None)
        for key, label in state_labels.items():
            learning_state.addItem(label, userData=key)
        learning_state.addItem('状态待核验', userData='unknown')
        learning_state.setCurrentIndex(learning_state.findData(criteria[3]))
        search_button = PushButton('搜索')
        reset_button = PushButton('重置')
        filters.addWidget(search, 0, 0, 1, 2)
        filters.addWidget(shop_search, 0, 2, 1, 2)
        filters.addWidget(platform, 1, 0)
        filters.addWidget(learning_state, 1, 1)
        filters.addWidget(search_button, 1, 2)
        filters.addWidget(reset_button, 1, 3)
        filters.setColumnStretch(1, 1)
        filters.setColumnStretch(2, 1)
        layout.addLayout(filters)
        table = _ProductCatalogTable(dialog)
        table.setAccessibleName('跨店商品结果')
        table.setAccessibleDescription('选中商品后按回车打开。')
        table.setColumnCount(5)
        table.setHorizontalHeaderLabels(['商品 ID', '商品名称', '平台', '店铺', '学习状态'])
        table.verticalHeader().hide()
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = table.horizontalHeader()
        header.setMinimumSectionSize(54)
        for column, width in ((0, 72), (2, 74), (3, 90), (4, 82)):
            table.setColumnWidth(column, width)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        footer = QGridLayout()
        footer.setColumnStretch(0, 1)
        status = QLabel()
        status.setObjectName('productCatalogStatus')
        status.setWordWrap(True)
        selection_note = CaptionLabel('', dialog)
        selection_note.setObjectName('productCatalogSelection')
        selection_note.setWordWrap(True)
        selection_note.setTextFormat(Qt.TextFormat.PlainText)
        selection_note.hide()
        previous = PushButton('上一页')
        following = PushButton('下一页')
        page_number = QSpinBox(dialog)
        page_number.setAccessibleName('目标页码')
        page_number.setRange(1, 1)
        jump = PushButton('跳页')
        page_number.setEnabled(False)
        jump.setEnabled(False)
        retry = PushButton('重试')
        retry.hide()
        open_button = PushButton('打开商品')
        open_button.setEnabled(False)
        strategy_button = PushButton('新增商品策略')
        strategy_button.setEnabled(False)
        strategy_button.setToolTip('按所选抖音或拼多多商品的店铺和商品范围准备策略草稿。')
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        footer.addWidget(status, 0, 0, 1, 3)
        footer.addWidget(selection_note, 1, 0, 1, 3)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(retry)
        actions.addWidget(open_button)
        actions.addWidget(strategy_button)
        close_button = PushButton('关闭总览')
        close_button.clicked.connect(dialog.reject)
        actions.addWidget(close_button)
        footer.addLayout(actions, 2, 0, 1, 3)
        pagination = QHBoxLayout()
        pagination.addWidget(previous)
        pagination.addWidget(following)
        pagination.addWidget(page_number)
        pagination.addWidget(jump)
        pagination.addStretch()
        footer.addLayout(pagination, 3, 0, 1, 3)
        layout.addLayout(footer)
        page = 0
        page_count = 0
        page_size = 50
        selected_product = None
        strategy_request = None
        retry_request = (saved_view.page, True)
        load_generation = 0
        platform_options_loaded = False
        sort_column = saved_view.sort_column
        sort_descending = saved_view.sort_descending
        sort_fields = (ProductKnowledge.goods_id, ProductKnowledge.goods_name,
                       Channel.channel_name, Shop.shop_name, ProductKnowledge.learn_status)
        if sort_column is not None:
            header.setSortIndicator(sort_column, Qt.SortOrder.DescendingOrder if sort_descending
                                    else Qt.SortOrder.AscendingOrder)
            header.setSortIndicatorShown(True)

        def draft_criteria():
            return (platform.currentData(), search.text().strip(), shop_search.text().strip(),
                    learning_state.currentData())

        def selected_row():
            if not table.isEnabled():
                return None
            rows = table.selectionModel().selectedRows(0)
            return rows[0].data(Qt.ItemDataRole.UserRole) if len(rows) == 1 else None

        def update_actions():
            selected = selected_row()
            unapplied = draft_criteria() != criteria
            can_page = table.isEnabled() and not unapplied
            previous.setEnabled(can_page and page > 0)
            following.setEnabled(can_page and page + 1 < page_count)
            page_number.setEnabled(can_page and page_count > 1)
            jump.setEnabled(can_page and page_count > 1)
            retry.setEnabled(not unapplied)
            open_button.setEnabled(selected is not None and not unapplied)
            strategy_issue = ''
            search_notice = '筛选条件已改动，请点击搜索更新结果。' if unapplied else ''
            if unapplied:
                strategy_issue = search_notice
            elif selected is None:
                strategy_issue = '请先选择商品。'
            elif selected.platform not in ('douyin', 'pinduoduo'):
                strategy_issue = '该平台暂未接入商品策略。'
            elif (not official_id_present(selected.shop_identity[1])
                  or type(selected.goods_id) not in (int, str)
                  or not official_id_present(str(selected.goods_id))):
                strategy_issue = '请先核对官方店铺 ID 和商品 ID。'
            strategy_button.setEnabled(not strategy_issue)
            if selected is not None:
                description = (f'{_product_platform_label(selected.platform)} · {selected.shop_name}\n'
                               f'官方店铺 ID {selected.shop_identity[1] or "—"} · 商品 ID {selected.goods_id}')
            else:
                description = ''
            open_button.setAccessibleDescription(search_notice or description)
            strategy_description = '\n'.join(filter(None, (description, strategy_issue)))
            strategy_button.setAccessibleDescription(strategy_description)
            note = search_notice or (strategy_description if selected is not None else '')
            selection_note.setText(note)
            selection_note.setVisible(bool(note))

        def load(target, restore=False):
            nonlocal page, page_count, retry_request, platform_options_loaded, load_generation
            load_generation += 1
            generation = load_generation
            table.setEnabled(False)
            update_actions()
            platform_key, keyword, shop_keyword, state = criteria
            query = (select(ProductKnowledge.goods_id, ProductKnowledge.goods_name,
                            Channel.channel_name, Shop.shop_name, Shop.id, Shop.channel_id,
                            Shop.shop_id, ProductKnowledge.id, ProductKnowledge.learn_status)
                     .join(Shop, ProductKnowledge.shop_id == Shop.id)
                     .join(Channel, Shop.channel_id == Channel.id))
            if platform_key:
                query = query.where(Channel.channel_name == platform_key)
            if shop_keyword:
                query = query.where(Shop.shop_name.icontains(shop_keyword, autoescape=True))
            if state == 'unknown':
                recorded_state = ProductKnowledge.learn_status
                query = query.where(recorded_state.is_(None) | recorded_state.not_in(tuple(state_labels)))
            elif state:
                query = query.where(ProductKnowledge.learn_status == state)
            if keyword:
                from sqlalchemy import String, cast
                query = query.where(ProductKnowledge.goods_name.icontains(keyword, autoescape=True)
                                    | (cast(ProductKnowledge.goods_id, String) == keyword))
            count_query = select(func.count()).select_from(query.subquery())
            if sort_column is not None:
                field = sort_fields[sort_column]
                query = query.order_by(field.desc() if sort_descending else field.asc())
            query = query.order_by(ProductKnowledge.id.desc()).offset(target * page_size).limit(page_size)
            try:
                with self.knowledge_service.get_session() as session:
                    total = session.scalar(count_query)
                    rows = session.execute(query).all()
                    if not platform_options_loaded:
                        available_platforms = session.scalars(
                            select(Channel.channel_name).join(Shop, Shop.channel_id == Channel.id)
                            .join(ProductKnowledge, ProductKnowledge.shop_id == Shop.id)
                            .distinct().order_by(Channel.channel_name)).all()
            except Exception:
                if generation != load_generation:
                    return
                retry_request = (target, restore)
                status.setText('商品总览读取失败，请重试。')
                retry.show()
                return
            if generation != load_generation:
                return
            if not platform_options_loaded:
                with QSignalBlocker(platform):
                    for key in available_platforms:
                        if key and platform.findData(key) < 0:
                            platform.addItem(_product_platform_label(key), userData=key)
                platform_options_loaded = True
            page_count = (total + page_size - 1) // page_size
            if not rows and target > 0:
                # Other windows can remove or update products between page requests.
                load(max(0, page_count - 1) if target >= page_count else 0, restore)
                return
            page = target
            retry.hide()
            table.setRowCount(0)
            table.setRowCount(min(len(rows), page_size))
            restored_row = None
            for index, row in enumerate(rows[:page_size]):
                for column, value in enumerate(row[:4]):
                    if column == 2:
                        value = _product_platform_label(value)
                    label = str(value or '')
                    item = QTableWidgetItem(label)
                    item.setToolTip(_literal_product_tooltip(label))
                    if column == 1:
                        item.setData(Qt.ItemDataRole.UserRole, label)
                    table.setItem(index, column, item)
                request = CatalogProductStrategyRequest(
                    shop_id=row[4], shop_identity=(row[5], row[6]), goods_id=row[0],
                    product_id=row[7], platform=row[2], shop_name=row[3], view_context=view_context)
                table.item(index, 0).setData(Qt.ItemDataRole.UserRole, request)
                if restore and request.record_identity == saved_view.selected_identity:
                    restored_row = index
                table.setItem(index, 4, QTableWidgetItem(state_labels.get(row[8], '状态待核验')))
            table.fit_columns(refresh_rows=True)
            status.setText(f'第 {page + 1} / {page_count} 页 · 共 {total} 条' if rows else '暂无匹配商品')
            page_number.setRange(1, max(1, page_count))
            page_number.setValue(page + 1)
            table.setEnabled(True)
            if restored_row is not None:
                table.selectRow(restored_row)
            if restore:
                def restore_scroll():
                    if not sip.isdeleted(dialog) and dialog.isVisible() and generation == load_generation:
                        table.verticalScrollBar().setValue(saved_view.scroll_value)

                # Qt scrolls the current cell into view when the modal is first laid out.
                QTimer.singleShot(0, restore_scroll)
            update_actions()

        previous.setEnabled(False)
        following.setEnabled(False)

        def apply_filters():
            nonlocal criteria
            criteria = draft_criteria()
            table.setRowCount(0)
            load(0)

        search_button.clicked.connect(apply_filters)
        def reset_filters():
            with QSignalBlocker(platform), QSignalBlocker(learning_state):
                platform.setCurrentIndex(0)
                learning_state.setCurrentIndex(0)
            search.clear()
            shop_search.clear()
            apply_filters()

        reset_button.clicked.connect(reset_filters)
        search.returnPressed.connect(apply_filters)
        shop_search.returnPressed.connect(apply_filters)
        search.textChanged.connect(update_actions)
        shop_search.textChanged.connect(update_actions)
        platform.currentIndexChanged.connect(apply_filters)
        learning_state.currentIndexChanged.connect(apply_filters)
        previous.clicked.connect(lambda: load(page - 1))
        following.clicked.connect(lambda: load(page + 1))
        jump.clicked.connect(lambda: load(page_number.value() - 1))
        retry.clicked.connect(lambda: load(*retry_request))

        def sort_results(column):
            nonlocal sort_column, sort_descending
            if draft_criteria() != criteria:
                return
            sort_descending = sort_column == column and not sort_descending
            sort_column = column
            header = table.horizontalHeader()
            header.setSortIndicator(column, Qt.SortOrder.DescendingOrder if sort_descending
                                    else Qt.SortOrder.AscendingOrder)
            header.setSortIndicatorShown(True)
            table.setRowCount(0)
            load(0)

        table.horizontalHeader().setSectionsClickable(True)
        table.horizontalHeader().sectionClicked.connect(sort_results)

        def open_selected(*, for_strategy=False):
            nonlocal selected_product, strategy_request
            if draft_criteria() != criteria:
                return
            selected = selected_row()
            if selected is None:
                return
            if for_strategy:
                if not strategy_button.isEnabled():
                    return
                if (self._shop_view_epoch, self._knowledge_view_epoch) != view_context:
                    status.setText('知识库页面已变化，请重新打开跨店总览。')
                    return
                strategy_request = selected
            else:
                selected_product = (selected.shop_id, selected.shop_identity, selected.goods_id, selected.product_id)
            dialog.accept()

        table.itemSelectionChanged.connect(update_actions)
        open_button.clicked.connect(lambda: open_selected())
        strategy_button.clicked.connect(lambda: open_selected(for_strategy=True))
        table.itemActivated.connect(lambda *_: open_selected())
        load(saved_view.page, True)
        result = dialog.exec()
        if not sip.isdeleted(dialog):
            if (not sip.isdeleted(self)
                    and (self._shop_view_epoch, self._knowledge_view_epoch) == view_context):
                if table.isEnabled():
                    selected = selected_row()
                    self._product_catalog_view = _ProductCatalogView(
                        criteria, page, sort_column, sort_descending,
                        selected.record_identity if selected is not None else None,
                        table.verticalScrollBar().value())
                elif criteria != saved_view.criteria:
                    # Keep the applied filters after a read failure, without retaining stale rows.
                    self._product_catalog_view = _ProductCatalogView(
                        criteria, retry_request[0], sort_column, sort_descending)
            dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted or sip.isdeleted(self):
            return
        if strategy_request is not None:
            self.product_strategy_requested.emit(strategy_request)
        elif selected_product is not None:
            self._open_catalog_product(*selected_product)

    def _catalog_strategy_request_current(self, request):
        view_context = (self._shop_view_epoch, self._knowledge_view_epoch)
        return (request.view_context == view_context and self._catalog_strategy_product_current(request)
                and view_context == (self._shop_view_epoch, self._knowledge_view_epoch))

    def _catalog_strategy_product_current(self, request):
        """Check the catalog record independently of the current visible shop."""
        from sqlalchemy import select
        from database.models import Channel

        if sip.isdeleted(self) or request.platform not in ('douyin', 'pinduoduo'):
            return False
        query = (select(ProductKnowledge.goods_id, Shop.channel_id, Shop.shop_id, Channel.channel_name)
                 .join(Shop, ProductKnowledge.shop_id == Shop.id)
                 .join(Channel, Shop.channel_id == Channel.id)
                 .where(ProductKnowledge.id == request.product_id, Shop.id == request.shop_id))
        with self.knowledge_service.get_session() as session:
            row = session.execute(query).one_or_none()
        return (row is not None and tuple(row) == (request.goods_id, *request.shop_identity, request.platform)
                and not sip.isdeleted(self))

    def _open_catalog_product(self, shop_id, identity, goods_id, product_id):
        index = self.shop_combo.findData(shop_id)
        if index >= 0 and self._shop_identities.get(shop_id) == identity:
            try:
                current_identity = self._identity_map(self.knowledge_service.get_all_shops()).get(shop_id)
                product = self.knowledge_service.get_product_by_goods_id(shop_id, goods_id)
            except Exception:
                product = None
            if (product is not None and current_identity == identity and product.id == product_id
                    and product.shop_id == shop_id and product.goods_id == goods_id
                    and self.shop_combo.itemData(index) == shop_id
                    and self._shop_identities.get(shop_id) == identity):
                self.shop_combo.setCurrentIndex(index)
                if self._product_for_identity(shop_id, goods_id, product_id, identity) is not None:
                    self._view_product_identity(shop_id, goods_id, product_id)
                    return
        self._show_message('warning', '店铺或商品已变化，请重新打开跨店总览。')

    def _init_product_tab(self):
        """初始化产品知识标签页"""
        self.product_tab = QWidget()
        layout = QVBoxLayout(self.product_tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        filter_card = QFrame(self.product_tab)
        filter_card.setObjectName('productFilterCard')
        filter_card.setStyleSheet('QFrame#productFilterCard { background:#F3F6FA; border-radius:8px; }')
        filters = QGridLayout(filter_card)
        filters.setContentsMargins(12, 8, 12, 8)
        filters.setHorizontalSpacing(8)
        self.product_id_search = QLineEdit()
        self.product_id_search.setPlaceholderText("输入完整商品 ID")
        self.product_id_search.setClearButtonEnabled(True)
        self.product_name_search = QLineEdit()
        self.product_name_search.setPlaceholderText("输入商品名称")
        self.product_name_search.setClearButtonEnabled(True)
        for search_input in (self.product_id_search, self.product_name_search):
            search_input.setMinimumHeight(32)
        self.product_content_filter = ComboBox()
        # OneDesk 对齐（2026-11-12）：学习状态筛选文案与商品列表徽章一致。
        for label, value in (("全部", "all"), ("已学习", "learned"), ("未学习", "unlearned"),
                             ("学习中", "learning"), ("学习失败", "failed"), ("状态待核验", "unknown")):
            self.product_content_filter.addItem(label, userData=value)
        self.product_hint_label = QLabel("")
        self.product_hint_label.setWordWrap(True)
        self._product_id_label = QLabel("产品 ID")
        self._product_name_label = QLabel("商品名")
        self._product_content_label = QLabel("学习状态")
        for label, control in (
            (self._product_id_label, self.product_id_search),
            (self._product_name_label, self.product_name_search),
            (self._product_content_label, self.product_content_filter),
        ):
            label.setBuddy(control)
            control.setAccessibleName(label.text())
        filters.addWidget(self._product_id_label, 0, 0)
        filters.addWidget(self.product_id_search, 0, 1)
        filters.addWidget(self._product_name_label, 0, 2)
        filters.addWidget(self.product_name_search, 0, 3)
        filters.addWidget(self._product_content_label, 1, 0)
        filters.addWidget(self.product_content_filter, 1, 1)
        filters.addWidget(self.product_hint_label, 1, 2, 1, 2)
        filters.setColumnStretch(1, 1)
        filters.setColumnStretch(3, 1)
        self._product_filters = filters
        self._product_filters_wide = False
        layout.addWidget(filter_card)
        # OneDesk 对齐（2026-11-12）：任务进度入口（TaskDrawer）。
        self.task_progress_btn = PushButton("任务进度", self.product_tab)
        self.task_progress_btn.clicked.connect(self._open_task_drawer)
        catalog_button = self.product_catalog_btn = PushButton('跨店总览', self.product_tab)
        catalog_button.setObjectName('productCatalogButton')
        catalog_button.clicked.connect(self._open_product_catalog)
        self._arrange_product_filters()
        self._product_search_timer = QTimer(self)
        self._product_search_timer.setSingleShot(True)
        self._product_search_timer.setInterval(300)
        self._product_search_timer.timeout.connect(self._finish_product_search)
        self.product_id_search.textChanged.connect(self._product_search_changed)
        self.product_name_search.textChanged.connect(self._product_search_changed)
        self.product_content_filter.currentIndexChanged.connect(self._render_product_table)

        # 顶部工具栏
        toolbar = QGridLayout()
        toolbar.setHorizontalSpacing(8)
        toolbar.setVerticalSpacing(8)
        self.sync_btn = PrimaryPushButton("同步产品知识")
        self.sync_btn.hide()
        self.sync_btn.setToolTip("现有同步流程使用拼多多商家后台；其他平台尚未验证。")
        self.sync_btn.clicked.connect(self._on_sync_clicked)
        self.product_entry_btn = PushButton("录入商品")
        self.product_entry_btn.setAccessibleName("录入商品知识或导入 CSV")
        self.product_entry_btn.clicked.connect(self._on_product_entry_clicked)
        # OneDesk 1:1（E03）：批量学习按钮（原 BatchLearn，逐商品浏览器提取）
        self.batch_learn_btn = PushButton("批量学习")
        self.batch_learn_btn.setToolTip("逐件学习本店未学习或学习失败的商品，包括筛选隐藏的商品。")
        self.batch_learn_btn.setAccessibleDescription(self.batch_learn_btn.toolTip())
        self.batch_learn_btn.clicked.connect(self._on_batch_learn_clicked)
        self.clear_btn = PushButton("清空本店商品")
        self.clear_btn.setEnabled(False)
        self.clear_btn.setToolTip("清空当前店铺的全部商品知识；商品筛选不会缩小清空范围。")
        self.clear_btn.setAccessibleDescription(self.clear_btn.toolTip())
        self.clear_btn.clicked.connect(self._on_clear_clicked)

        toolbar.addWidget(self.sync_btn, 0, 0)
        toolbar.addWidget(self.product_entry_btn, 0, 1)
        toolbar.addWidget(self.clear_btn, 0, 2)
        self.product_retry_btn = PushButton("重试读取")
        self.product_retry_btn.clicked.connect(lambda: self._retry_product_scene('product'))
        self.product_retry_btn.hide()
        toolbar.addWidget(self.product_retry_btn, 0, 3)
        self.product_drafts_btn = PushButton("查看本店草稿")
        self.product_drafts_btn.clicked.connect(self._show_cs_drafts)
        self.product_drafts_btn.hide()
        toolbar.addWidget(self.product_drafts_btn, 0, 4)
        toolbar.addWidget(self.task_progress_btn, 0, 5)
        toolbar.addWidget(self.product_catalog_btn, 0, 6)
        toolbar.setColumnStretch(7, 1)
        self._product_toolbar = toolbar
        self._product_toolbar_state = None
        layout.addLayout(toolbar)
        sync_scope = self.product_sync_scope_label = QLabel("请先选择店铺，再查看可用的商品操作。")
        sync_scope.setObjectName("product-sync-scope")
        sync_scope.setTextFormat(Qt.TextFormat.PlainText)
        sync_scope.setWordWrap(True)
        layout.addWidget(sync_scope)

        # 进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_label = QLabel("")
        self.progress_label.setVisible(False)
        self.cancel_sync_btn = PushButton("取消")
        self.cancel_sync_btn.clicked.connect(self._on_cancel_sync)
        self.cancel_sync_btn.setVisible(False)

        progress_layout = QHBoxLayout()
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.cancel_sync_btn)
        layout.addLayout(progress_layout)

        # 产品表格
        self.product_table = ProductKnowledgeTable()
        self.product_table.setAccessibleName("产品知识表")
        self.product_table.setAccessibleDescription("选中商品后按 Enter 打开商品详情。")
        self.product_table.setIconSize(QSize(38, 38))
        self.product_table.viewportChanged.connect(self._schedule_product_thumbnails)
        self.product_table.setColumnCount(8)
        self.product_table.setHorizontalHeaderLabels(["商品ID", "产品信息", "价格", "记录时间", "学习状态", "操作", "平台", "店铺名称"])
        self.product_table.horizontalHeader().moveSection(6, 2)
        self.product_table.horizontalHeader().moveSection(7, 3)
        self.product_table.horizontalHeaderItem(3).setToolTip(
            "本地知识记录时间，创建或更新商品资料也可能刷新，不代表完成学习或平台时间。")
        self.product_table.setItemDelegateForColumn(0, ProductIdDelegate(self.product_table))
        self.product_table.setItemDelegateForColumn(1, ProductNameDelegate(self.product_table))
        self.product_table._compact_products = False
        self.product_table.setItemDelegateForColumn(4, ProductContentBadgeDelegate(self.product_table))
        # The observed OneDesk reference uses white rows with separators.
        self.product_table.setAlternatingRowColors(False)
        self.product_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)  # 选择整行
        self.product_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)  # 单选
        self._product_selection_revision = 0
        self.product_table.selectionModel().selectionChanged.connect(self._product_selection_changed)
        self.product_table.verticalHeader().setVisible(False)  # 隐藏行号
        self.product_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.product_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(3, 140)
        self.product_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        for column, width in ((6, 85), (7, 125)):
            self.product_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.product_table.setColumnWidth(column, width)
        self.product_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(5, 132)  # 四个 32px 操作按钮及左右边距
        self.product_table.verticalHeader().setDefaultSectionSize(50)  # 设置默认行高
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.product_table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._view_selected_product)
        layout.addWidget(self.product_table)

        pagination = QGridLayout()
        pagination.setContentsMargins(0, 0, 0, 0)
        pagination.setHorizontalSpacing(8)
        self.product_page_label = QLabel()
        self.product_page_label.setWordWrap(True)
        self.product_page_label.setStyleSheet('font-size:12px; color:#66758A; border:none;')
        self.product_page_label.setToolTip('仅对当前店铺已加载的商品缓存筛选和分页；不代表平台商品总数。')
        self.product_previous_page_button = PushButton('上一页')
        self.product_next_page_button = PushButton('下一页')
        self.product_previous_page_button.clicked.connect(lambda: self._change_product_page(-1))
        self.product_next_page_button.clicked.connect(lambda: self._change_product_page(1))
        self._product_pagination = pagination
        self._product_pagination_narrow = None
        layout.addLayout(pagination)
        self._arrange_product_pagination()
        self._reset_product_pagination()

    def _init_scene_tab(self):
        """初始化场景知识库标签页。"""
        self.scene_tab = QWidget()
        layout = QVBoxLayout(self.scene_tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("商品"))
        self.scene_product_search = QLineEdit()
        self.scene_product_search.setPlaceholderText("搜索商品ID或商品名")
        self.scene_product_search.setAccessibleName("搜索当前店铺的场景商品")
        self.scene_product_search.setClearButtonEnabled(True)
        self.scene_product_search.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.scene_product_search.setMinimumWidth(100)
        self._scene_search_dirty = False
        self._scene_search_timer = QTimer(self)
        self._scene_search_timer.setSingleShot(True)
        self._scene_search_timer.setInterval(300)
        self._scene_search_timer.timeout.connect(self._finish_scene_search)
        self.scene_product_search.textChanged.connect(self._scene_search_changed)
        self.scene_product_search.returnPressed.connect(self._finish_pending_scene_search)
        toolbar.addWidget(self.scene_product_search)
        self.scene_retry_btn = PushButton("重试读取")
        self.scene_retry_btn.clicked.connect(lambda: self._retry_product_scene('scene'))
        self.scene_retry_btn.hide()
        toolbar.addWidget(self.scene_retry_btn)
        self.scene_drafts_btn = PushButton("查看本店草稿")
        self.scene_drafts_btn.clicked.connect(self._show_cs_drafts)
        self.scene_drafts_btn.hide()
        toolbar.addWidget(self.scene_drafts_btn)
        layout.addLayout(toolbar)

        self.scene_product_table = TableWidget()
        self.scene_product_table.setAccessibleName("场景知识商品表")
        self.scene_product_table.setColumnCount(6)
        self.scene_product_table.setHorizontalHeaderLabels(["商品ID", "商品名称", "价格", "售前", "售中", "售后"])
        self.scene_product_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.scene_product_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._scene_selection_revision = 0
        self._scene_selection_identity = None
        self.scene_product_table.selectionModel().selectionChanged.connect(self._scene_selection_changed)
        self.scene_product_table.verticalHeader().setVisible(False)
        self.scene_product_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.scene_product_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.scene_product_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for col in (3, 4, 5):
            self.scene_product_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.scene_product_table.setColumnWidth(col, 90)
        self.scene_product_table.setStyleSheet(SCENE_KNOWLEDGE_LIGHT_STYLE)
        layout.addWidget(self.scene_product_table)

    def _init_cs_tab(self):
        """初始化客服知识标签页"""
        self.cs_tab = QWidget()
        layout = QVBoxLayout(self.cs_tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # 顶部工具栏
        toolbar = QHBoxLayout()
        self.add_cs_btn = PrimaryPushButton("添加客服知识")
        self.add_cs_btn.clicked.connect(self._on_add_cs_clicked)

        # 标签筛选
        self.tag_label = QLabel("标签筛选:")
        self.tag_combo = ComboBox()
        self.tag_combo.setAccessibleName("按案例标签筛选")
        self.tag_label.setBuddy(self.tag_combo)
        self.tag_combo.addItem("全部", None)
        self.tag_combo.currentIndexChanged.connect(self._on_tag_filter_changed)

        self.batch_import_btn = PushButton("批量导入")
        self.batch_import_btn.clicked.connect(self._on_batch_import_clicked)

        self.cs_drafts_btn = PushButton("查看本店草稿 (0)")
        self.cs_drafts_btn.setToolTip("草稿仅保存在内存，关闭应用后丢失。")
        self.cs_drafts_btn.clicked.connect(self._show_cs_drafts)

        toolbar.addWidget(self.add_cs_btn)
        toolbar.addWidget(self.batch_import_btn)
        toolbar.addStretch()
        toolbar.addWidget(self.tag_label)
        toolbar.addWidget(self.tag_combo)
        layout.addLayout(toolbar)
        self._cs_toolbar = toolbar
        self._cs_filter_row = QWidget(self.cs_tab)
        self._cs_filter_layout = QHBoxLayout(self._cs_filter_row)
        self._cs_filter_layout.setContentsMargins(0, 0, 0, 0)
        self._cs_filter_layout.setSpacing(8)
        self._cs_filter_layout.addStretch()
        self._cs_filter_row.hide()
        self._cs_filter_separate = False
        layout.addWidget(self._cs_filter_row)

        # 搜索行：大店单店案例可达 500 条，不搜索无法定位
        search_row = QHBoxLayout()
        self.cs_search_edit = QLineEdit()
        self.cs_search_edit.setPlaceholderText("搜索标题或内容")
        self.cs_search_edit.setAccessibleName("搜索客服案例标题或内容")
        self.cs_search_edit.setClearButtonEnabled(True)
        # 防抖：每次全量刷新 500 行约 1.5s，逐键刷新会卡顿
        self._cs_search_timer = QTimer(self)
        self._cs_search_timer.setSingleShot(True)
        self._cs_search_timer.setInterval(300)
        self._cs_search_timer.timeout.connect(self._finish_cs_search)
        self.cs_search_edit.textChanged.connect(self._cs_search_changed)
        self.cs_hint_label = QLabel("")
        self.cs_hint_label.setWordWrap(True)
        self.cs_hint_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cs_hint_label.setStyleSheet("color: #888888;")
        search_row.addWidget(self.cs_search_edit, 1)
        search_row.addWidget(self.cs_drafts_btn)
        layout.addLayout(search_row)
        hint_row = QHBoxLayout()
        hint_row.addWidget(self.cs_hint_label, 1)
        self.cs_retry_btn = PushButton("重试")
        self.cs_retry_btn.clicked.connect(self._retry_cs_table)
        self.cs_retry_btn.hide()
        hint_row.addWidget(self.cs_retry_btn)
        layout.addLayout(hint_row)

        # 客服知识表格
        self.cs_table = TableWidget()
        self.cs_table.setAccessibleName("客服案例表")
        case_keyboard_hint = "选中案例后按 Enter 编辑。"
        self.cs_table.setAccessibleDescription(case_keyboard_hint)
        self.cs_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.cs_table.horizontalScrollBar().rangeChanged.connect(
            lambda minimum, maximum: self.cs_table.setAccessibleDescription(
                case_keyboard_hint + ("可横向滚动查看其余列。" if maximum > minimum else ""))
        )
        self.cs_table.setColumnCount(6)
        self.cs_table.setHorizontalHeaderLabels(["标题", "内容", "标签", "状态", "更新时间", "操作"])
        self.cs_table.setAlternatingRowColors(True)  # 交替行颜色
        self.cs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)  # 选择整行
        self.cs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)  # 单选
        self._case_selection_revision = 0
        self._case_selection_identity = None
        self.cs_table.selectionModel().selectionChanged.connect(self._case_selection_changed)
        self.cs_table.verticalHeader().setVisible(False)  # 隐藏行号
        self.cs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.cs_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.cs_table.setColumnWidth(0, 160)  # 标题列固定宽度
        self.cs_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.cs_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.cs_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.cs_table.setColumnWidth(5, 240)  # 操作列：编辑 / 停用 / 删除
        self._arrange_case_columns()
        self.cs_table.verticalHeader().setDefaultSectionSize(50)  # 设置默认行高
        self.cs_table.cellDoubleClicked.connect(lambda row, _column: self._on_edit_cs(row))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.cs_table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._edit_selected_case)
        layout.addWidget(self.cs_table)

    def _init_base_rules_tab(self):
        """初始化通用规则标签页：全平台共享，不随店铺切换。"""
        self.base_rules_tab = QWidget()
        layout = QVBoxLayout(self.base_rules_tab)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        self._base_rules_toolbar = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.base_rules_hint = QLabel("通用规则由所有店铺共享，双击或选中后按 Enter 编辑。支持 {发货地}、{默认快递}、{发货时效}："
                                      "按各店六步配置替换；缺少被引用的事实时跳过本条规则。")
        self.base_rules_hint.setWordWrap(True)
        self.base_rules_hint.setMinimumWidth(0)
        self.base_rules_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._base_rules_toolbar.addWidget(self.base_rules_hint, 1)
        self.base_rules_actions = QWidget()
        self.base_rules_actions.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        actions = QHBoxLayout(self.base_rules_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.base_rules_refresh_btn = PushButton("刷新")
        self.base_rules_refresh_btn.clicked.connect(self._refresh_base_rules_table)
        actions.addWidget(self.base_rules_refresh_btn)
        self.base_rules_drafts_btn = PushButton("查看全局草稿 (0)")
        self.base_rules_drafts_btn.clicked.connect(self._show_base_rule_drafts)
        actions.addWidget(self.base_rules_drafts_btn)
        self._base_rules_toolbar.addWidget(self.base_rules_actions)
        layout.addLayout(self._base_rules_toolbar)

        self.base_rules_table = TableWidget()
        self.base_rules_table.setAccessibleName("通用规则表")
        self.base_rules_table.setColumnCount(4)
        self.base_rules_table.setHorizontalHeaderLabels(["场景", "买家问法", "处理口径", "状态"])
        self.base_rules_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.base_rules_table.setAlternatingRowColors(True)
        self.base_rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.base_rules_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._base_rule_selection_revision = 0
        self._base_rule_selection_identity = None
        self.base_rules_table.selectionModel().selectionChanged.connect(self._base_rule_selection_changed)
        self.base_rules_table.verticalHeader().setVisible(False)
        self.base_rules_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.base_rules_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.base_rules_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.base_rules_table.verticalHeader().setDefaultSectionSize(72)
        self.base_rules_table.cellDoubleClicked.connect(
            lambda row, _column: self._on_edit_base_rule(row))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            shortcut = QShortcut(QKeySequence(key), self.base_rules_table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._edit_selected_base_rule)
        layout.addWidget(self.base_rules_table)

        self._base_rules: List[KnowledgeMetaEntry] = []

    def _edit_selected_base_rule(self):
        selected = self.base_rules_table.selectionModel().selectedRows(0)
        if len(selected) == 1:
            self._on_edit_base_rule(selected[0].row())

    def _base_rule_selection_changed(self, *_args):
        self._base_rule_selection_revision += 1
        selected = self.base_rules_table.selectionModel().selectedRows(0)
        item = self.base_rules_table.item(selected[0].row(), 0) if len(selected) == 1 else None
        self._base_rule_selection_identity = item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _invalidate_base_rules(self, message):
        """Do not allow stale global rules to be edited after an uncertain result."""
        self._base_rules_generation += 1
        generation = self._base_rules_generation
        self._base_rules_loaded = False
        self._base_rules_refresh_required = True
        self._base_rules = []
        self.base_rules_table.setRowCount(0)
        if self._base_rules_generation != generation:
            return False
        self.base_rules_table.empty_hint.setText(message)
        return self._base_rules_generation == generation

    def _refresh_base_rules_table(self):
        """重新读取通用规则。"""
        if not hasattr(self, "base_rules_table"):
            return
        self._base_rules_generation += 1
        generation = self._base_rules_generation
        self._base_rules_loaded = False
        self._base_rules_refresh_required = True
        try:
            rules = self.knowledge_service.list_base_rules()
        except Exception as exc:
            if self._base_rules_generation != generation:
                return None
            logger.warning(f"读取通用规则失败: {type(exc).__name__}")
            if not self._invalidate_base_rules("通用规则读取失败\n请点击刷新重试"):
                return None
            self._show_message("warning", "通用规则读取失败，请点击刷新重试")
            return False
        if self._base_rules_generation != generation:
            return None
        self.base_rules_table.empty_hint.setText("暂无可显示的通用规则\n可点击刷新重新读取")
        if self._base_rules_generation != generation:
            return None
        table = self.base_rules_table
        selected = table.selectionModel().selectedRows(0)
        item = table.item(selected[0].row(), 0) if len(selected) == 1 else None
        selected_identity = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        selection_revision = self._base_rule_selection_revision
        # Keep existing selected indexes alive until new identities are known.
        table.setRowCount(max(table.rowCount(), len(rules)))
        if self._base_rules_generation != generation:
            return None
        for row, rule in enumerate(rules):
            title_item = QTableWidgetItem(rule.section_title or rule.scenario or "未命名")
            title_item.setData(Qt.ItemDataRole.UserRole, rule.id)
            self.base_rules_table.setItem(row, 0, title_item)
            if self._base_rules_generation != generation:
                return None

            aliases_item = QTableWidgetItem((rule.aliases or "").replace("|", " / "))
            aliases_item.setToolTip(_literal_product_tooltip(rule.aliases or ""))
            self.base_rules_table.setItem(row, 1, aliases_item)
            if self._base_rules_generation != generation:
                return None

            answer_item = QTableWidgetItem(rule.answer or "")
            answer_item.setToolTip(_literal_product_tooltip(rule.answer or ""))
            self.base_rules_table.setItem(row, 2, answer_item)
            if self._base_rules_generation != generation:
                return None

            status_item = QTableWidgetItem("启用" if rule.enabled else "已停用")
            self.base_rules_table.setItem(row, 3, status_item)
            if self._base_rules_generation != generation:
                return None
            if not rule.enabled:
                for column in range(self.base_rules_table.columnCount()):
                    item = self.base_rules_table.item(row, column)
                    if item:
                        item.setForeground(Qt.GlobalColor.gray)
                        if self._base_rules_generation != generation:
                            return None
        if self._base_rules_generation != generation:
            return None
        if self._base_rule_selection_revision != selection_revision:
            selected_identity = self._base_rule_selection_identity
        if selected_identity is not None:
            matches = [i for i, rule in enumerate(rules) if rule.id == selected_identity]
            if len(matches) == 1:
                row = matches[0]
                if table.currentRow() != row or not table.selectionModel().isRowSelected(row, table.rootIndex()):
                    table.setCurrentCell(row, max(0, table.currentColumn()),
                                         QItemSelectionModel.SelectionFlag.ClearAndSelect |
                                         QItemSelectionModel.SelectionFlag.Rows)
            else:
                table.selectionModel().setCurrentIndex(table.model().index(-1, -1),
                                                        QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if self._base_rules_generation != generation:
            return None
        table.setRowCount(len(rules))
        if self._base_rules_generation != generation:
            return None
        self._base_rules = rules
        self._base_rules_loaded = True
        self._base_rules_refresh_required = False
        return True

    @staticmethod
    def _base_rule_fingerprint(rule):
        return tuple(getattr(rule, field, None) for field in
                     ('id', 'scenario', 'aliases', 'answer', 'enabled', 'updated_at'))

    def _save_base_rule_draft(self, rule_id, snapshot, state):
        self._base_rule_drafts.append({'rule_id': rule_id, 'snapshot': dict(snapshot), 'state': state})
        self.base_rules_drafts_btn.setText(f"查看全局草稿 ({len(self._base_rule_drafts)})")

    def _create_base_rule_drafts_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('全局规则草稿')
        dialog.resize(600, 480)
        layout = QVBoxLayout(dialog)
        notice = QLabel('草稿仅保存在本次运行的内存中，关闭应用后丢失。结果未确认时请先刷新核对。')
        notice.setWordWrap(True)
        layout.addWidget(notice)
        drafts = list(self._base_rule_drafts)
        dialog.draft_list = QListWidget()
        for index, draft in enumerate(drafts, 1):
            dialog.draft_list.addItem(f"草稿 {index} · 规则 {draft['rule_id']} · {draft['state']}")
        layout.addWidget(dialog.draft_list)
        dialog.draft_preview = QTextEdit()
        dialog.draft_preview.setReadOnly(True)
        layout.addWidget(dialog.draft_preview)
        dialog.copy_button = PushButton('复制当前草稿')
        dialog.copy_button.setEnabled(False)
        layout.addWidget(dialog.copy_button)

        def select(index):
            if not 0 <= index < len(drafts):
                dialog.draft_preview.clear()
                dialog.copy_button.setEnabled(False)
                return
            draft = drafts[index]
            raw = draft['snapshot']
            dialog.draft_preview.setPlainText(
                f"规则 ID：{draft['rule_id']}\n状态：{draft['state']}\n"
                f"场景：\n{raw['scenario']}\n买家问法：\n{raw['aliases']}\n"
                f"处理口径：\n{raw['answer']}\n启用：{'是' if raw['enabled'] else '否'}")
            dialog.copy_button.setEnabled(True)

        dialog.draft_list.currentRowChanged.connect(select)
        dialog.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(
            dialog.draft_preview.toPlainText()) if dialog.draft_list.currentRow() >= 0 else None)
        if drafts:
            dialog.draft_list.setCurrentRow(0)
        return dialog

    def _show_base_rule_drafts(self):
        dialog = self._create_base_rule_drafts_dialog()
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _on_edit_base_rule(self, row: int):
        """双击编辑一条通用规则。"""
        if self._base_rules_refresh_required:
            self._show_message("warning", "请先刷新并核对通用规则。")
            return
        if row < 0 or row >= self.base_rules_table.rowCount():
            return
        title_item = self.base_rules_table.item(row, 0)
        rule_id = title_item.data(Qt.ItemDataRole.UserRole) if title_item else None
        if not isinstance(rule_id, int) or isinstance(rule_id, bool) or rule_id <= 0:
            self._show_message('warning', '规则身份无法确认，请刷新后重试。')
            return
        candidates = [item for item in self._base_rules if getattr(item, 'id', None) == rule_id]
        if len(candidates) != 1:
            self._show_message('warning', '规则身份无法确认，请刷新后重试。')
            return
        rule = candidates[0]
        fingerprint = self._base_rule_fingerprint(rule)
        if sum(getattr(item, 'id', None) == rule.id for item in self._base_rules) != 1:
            self._show_message('warning', '规则身份无法确认，请刷新后重试。')
            return
        dialog = BaseRuleEditDialog(rule, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.get_data()
        snapshot = dialog.get_raw_snapshot()
        if self._base_rules_refresh_required:
            self._save_base_rule_draft(rule.id, snapshot, '未提交')
            self._show_message('warning', '规则读取状态已变化，草稿已保留，请刷新核对。')
            return
        refreshed = self._refresh_base_rules_table()
        if refreshed is not True:
            self._save_base_rule_draft(rule.id, snapshot, '未提交')
            self._show_message('warning', '规则读取未确认，草稿已保留，请刷新核对。')
            return
        matches = [item for item in self._base_rules if getattr(item, 'id', None) == rule.id]
        if (self._base_rules_refresh_required or len(matches) != 1
                or self._base_rule_fingerprint(matches[0]) != fingerprint):
            self._save_base_rule_draft(rule.id, snapshot, '未提交')
            self._show_message('warning', '规则已变化或不存在，草稿已保留，请核对后再操作。')
            return
        try:
            updated = self.knowledge_service.update_base_rule(rule.id, **data)
        except ValueError as exc:
            self._save_base_rule_draft(rule.id, snapshot, '未提交')
            self._show_message("warning", str(exc))
            return
        except Exception as exc:
            self._save_base_rule_draft(rule.id, snapshot, '结果未确认')
            logger.warning(f"保存通用规则结果未确认: {type(exc).__name__}")
            self._invalidate_base_rules("保存结果未确认\n请点击刷新核对后再操作")
            self._show_message("warning", "保存结果未确认。请先刷新核对，修改内容可在「查看全局草稿」中复制。")
            return
        if not updated:
            self._save_base_rule_draft(rule.id, snapshot, '未提交')
            self._show_message("warning", "这条规则已不存在，请刷新后重试")
            self._refresh_base_rules_table()
            return
        refreshed = self._refresh_base_rules_table()
        if refreshed is True:
            self._show_message("success", "已保存")
        elif refreshed is None:
            self._show_message("warning", "已保存，规则列表正在更新，请核对。")
        else:
            self._show_message("warning", "已保存，但列表读取失败，请刷新核对。")

    def _product_scene_read_error(self, kind):
        if kind == 'product':
            self._product_read_failed = True
            self._product_cache = []
            self._product_cache_shop_id = None
            self._thumbnail_generation += 1
            self._thumbnail_rows.clear()
            self._thumbnail_requested.clear()
            self._thumbnail_timer.stop()
            self._reset_product_pagination(error=True)
            self.product_table.setRowCount(0)
            self.product_table.empty_hint.setText('产品知识读取失败或店铺身份无法确认\n请点击重试读取')
            self.product_hint_label.setText('读取失败，请重试')
            self.product_sync_scope_label.setText('商品操作待核验，请重试读取。')
            self.product_retry_btn.show()
            self.sync_btn.hide()
            self.product_entry_btn.setEnabled(False)
            self.clear_btn.setEnabled(False)
            self._arrange_product_toolbar()
        else:
            self._scene_read_failed = True
            self._scene_products = []
            self.scene_product_table.setRowCount(0)
            self.scene_product_table.empty_hint.setText('场景商品读取失败或店铺身份无法确认\n请点击重试读取')
            self.scene_retry_btn.show()
            if not self._scene_search_dirty and not self._scene_search_timer.isActive():
                self.scene_product_table.setEnabled(True)

    def _retry_product_scene(self, kind):
        # Re-read the store list first so a temporary identity failure can recover.
        self._load_shops()
        if kind == 'product':
            self._refresh_product_table()
        else:
            self._refresh_scene_products()

    def _read_product_scene(self, kind):
        self._product_scene_read_generation[kind] += 1
        generation = self._product_scene_read_generation[kind]
        self._product_scene_depth[kind] += 1
        try:
            return self._read_product_scene_view(kind, generation)
        finally:
            self._product_scene_depth[kind] -= 1

    def _read_product_scene_view(self, kind, generation):
        shop_id, identity, epoch = self.current_shop_id, self._current_shop_identity, self._shop_view_epoch
        view_epoch = self._knowledge_view_epoch
        view = self.product_tab if kind == 'product' else self.scene_tab
        if shop_id is None:
            return None

        def current():
            return (self.current_shop_id == shop_id and self._current_shop_identity == identity
                    and self._shop_view_epoch == epoch and self._knowledge_view_epoch == view_epoch
                    and self._product_scene_read_generation[kind] == generation
                    and not self._knowledge_hidden and self.stacked_widget.currentWidget() is view)

        if not current():
            return None
        if identity is None or self._verified_shop_identity(shop_id) != identity:
            if current():
                self._product_scene_read_error(kind)
            return None
        if not current():
            return None
        try:
            products = self.knowledge_service.list_products_by_shop(shop_id)
            if not isinstance(products, (list, tuple)) or any(
                getattr(product, "shop_id", None) != shop_id for product in products
            ):
                raise ValueError("product_shop_scope_mismatch")
        except Exception:
            if current():
                self._product_scene_read_error(kind)
            return None
        if not current():
            return None
        if self._verified_shop_identity(shop_id) != identity:
            if current():
                self._product_scene_read_error(kind)
            return None
        if not current():
            return None
        return products

    def _refresh_product_table(self):
        """刷新产品知识表格"""
        self._product_search_timer.stop()
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.product_tab:
            self._product_read_dirty = True
            return
        self._product_search_dirty = False
        self._product_read_dirty = False
        if self.current_shop_id is None:
            return

        shop_id = self.current_shop_id
        def current_scope():
            return (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                    self._knowledge_view_epoch, self._thumbnail_generation)

        scope = current_scope()
        products = self._read_product_scene('product')
        if products is None:
            return
        shop_details = self._shop_name_platform_map(shop_id=shop_id, identity=scope[1]).get(shop_id)
        if (scope != current_scope() or self._verified_shop_identity(shop_id) != scope[1]
                or scope != current_scope()):
            return
        self._product_read_failed = False
        self.product_retry_btn.hide()
        self._arrange_product_toolbar()
        if scope != current_scope():
            return
        self.product_table.empty_hint.setText(self._product_empty_default)
        self._product_cache = products
        self._product_cache_shop_id = shop_id
        self._product_shop_context = (scope[0], scope[1], shop_details)
        self._render_product_table()

    def _product_selection_changed(self, *_args):
        self._product_selection_revision += 1

    def _render_product_table(self, *_args):
        """筛选当前店铺已加载的缓存，然后只渲染当前页。"""
        if self._product_read_failed:
            return
        from ui.product_thumbnails import valid_product_thumbnail_url
        table = self.product_table
        selection_revision = self._product_selection_revision
        selected = table.selectionModel().selectedRows(0)
        selected_item = table.item(selected[0].row(), 0) if len(selected) == 1 else None
        selected_identity = ((selected_item.data(Qt.ItemDataRole.UserRole), selected_item.text())
                             if selected_item is not None else None)
        selected_scope = (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                          self._knowledge_view_epoch)
        id_query = self.product_id_search.text().strip().casefold()
        name_query = self.product_name_search.text().strip().casefold()
        state = self.product_content_filter.currentData()
        products = []
        source = self._product_cache if (self.current_shop_id is not None
                                          and self._product_cache_shop_id == self.current_shop_id) else []
        for product in source:
            if id_query and id_query != str(product.goods_id).casefold():
                continue
            if name_query and name_query not in (product.goods_name or '').casefold():
                continue
            learning = ((product.shop_id, product.goods_id) in self._learning_product_keys
                        or getattr(self, '_batch_learning_item', None) == (product.shop_id, product.goods_id))
            status = 'learning' if learning else _product_display_learn_status(product)
            # The filter must agree with the status badge shown in each row.
            if state in ('learned', 'learning', 'failed', 'unknown') and status != state:
                continue
            if state == 'unlearned' and status != 'pending':
                continue
            products.append(product)
        key = (self.current_shop_id, self._current_shop_identity, id_query, name_query, state)
        if key != self._product_page_key:
            self._product_page_index = 0
            self._product_page_key = key
        total = len(products)
        empty_hint = self._product_empty_default
        context = getattr(self, '_product_shop_context', None)
        details = context[2] if (context and context[:2] == selected_scope[:2]) else None
        shop_name, platform = details if isinstance(details, tuple) and len(details) == 2 else ('', '')
        self.sync_btn.setVisible(platform == 'pinduoduo')
        self.product_entry_btn.setEnabled(bool(platform))
        if platform == 'pinduoduo':
            operation_note = '可从拼多多商家后台同步与学习，也可按官方商品 ID 录入。'
        elif platform:
            operation_note = '本店支持按官方商品 ID 录入，暂未接入在线同步。'
        else:
            operation_note = '店铺平台待核验，请核对店铺后操作。'
        if shop_name and platform:
            scope_label = shop_name
            if self._shop_cache.get(self.current_shop_id) == shop_name:
                scope_label = self.shop_combo.currentText() or shop_name
            operation_note = f'商品操作范围为「{scope_label}」。{operation_note}'
        self.product_sync_scope_label.setText(operation_note)
        self.clear_btn.setEnabled(bool(source))
        self._arrange_product_toolbar()
        if source and not total:
            empty_hint = "当前筛选无匹配商品，可清空关键词或将学习状态切换为「全部」。"
        elif not source and context and context[:2] == selected_scope[:2]:
            if platform == "pinduoduo":
                empty_hint = "本店暂无商品记录，可点击「同步产品知识」或「录入商品」。"
            elif platform:
                empty_hint = "本店暂无商品记录，可点击「录入商品」并填写官方商品 ID。"
            else:
                empty_hint = "本店暂无商品记录。请先核对店铺平台，以确认可用的录入方式。"
        self.product_table.empty_hint.setText(empty_hint)
        self._product_page_count = (total + self.PRODUCT_PAGE_SIZE - 1) // self.PRODUCT_PAGE_SIZE
        self._product_page_index = min(self._product_page_index, max(0, self._product_page_count - 1))
        first = self._product_page_index * self.PRODUCT_PAGE_SIZE
        page_products = products[first:first + self.PRODUCT_PAGE_SIZE]
        shop_name = str(shop_name or '待核验')
        online_learning = platform == 'pinduoduo'
        platform = _product_platform_label(platform)
        verb = '匹配' if total > self.PRODUCT_PAGE_SIZE else '显示'
        self.product_hint_label.setText(f"{verb} {total} / {len(source)} 条")
        page_number = self._product_page_index + 1 if total else 0
        if total:
            self.product_page_label.setText(f'第 {page_number} / {self._product_page_count} 页 · 共 {total} 条')
        else:
            self.product_page_label.setText('没有匹配商品' if source else '暂无商品')
        pending_search = self._product_search_timer.isActive()
        reason = "搜索结果更新中。" if pending_search else ""
        self._update_product_page_buttons(page_number, reason)
        self._thumbnail_generation += 1
        render_generation = self._thumbnail_generation
        self._thumbnail_rows.clear()
        self._thumbnail_requested.clear()
        # Keep selected indexes alive until new row identities are available.
        table.setRowCount(max(table.rowCount(), len(page_products)))
        def current_render():
            return (not self._product_read_failed and
                    selected_scope == (self.current_shop_id, self._current_shop_identity,
                                       self._shop_view_epoch, self._knowledge_view_epoch) and
                    self._thumbnail_generation == render_generation and
                    self._product_page_key == key and
                    self.product_id_search.text().strip().casefold() == id_query and
                    self.product_name_search.text().strip().casefold() == name_query and
                    self.product_content_filter.currentData() == state)
        if not current_render():
            return
        from pathlib import Path
        view_icon = FluentIcon.VIEW.icon()
        copy_icon = FluentIcon.COPY.icon()
        learn_icon = FluentIcon.LEARN.icon() if hasattr(FluentIcon, 'LEARN') else FluentIcon.EDUCATION.icon()
        delete_asset = Path(__file__).resolve().parents[1] / 'icon' / 'onedesk_icons' / 'delete-danger.png'
        delete_icon = QIcon(str(delete_asset)) if delete_asset.is_file() else FluentIcon.DELETE.icon()
        # The bundled 40 px asset has a wide transparent margin. Trim that
        # margin before fitting the glyph into the same action slot as its peers.
        if delete_asset.is_file():
            delete_pixmap = QPixmap(str(delete_asset))
            if delete_pixmap.size() == QSize(40, 40):
                delete_icon = QIcon(delete_pixmap.copy(8, 6, 26, 30))
        from utils.runtime_path import get_resource_path
        def reference_icon(name, fallback):
            path = get_resource_path(f'assets/onedesk-product-actions/{name}-v239.png')
            pixmap = QPixmap(str(path)) if path.is_file() else QPixmap()
            return fallback if pixmap.isNull() else QIcon(pixmap)
        learn_icon = reference_icon('learn', learn_icon)
        view_icon = reference_icon('view', view_icon)
        delete_icon = reference_icon('delete', delete_icon)
        if self._thumbnail_placeholder_icon is None:
            self._thumbnail_placeholder_icon = self._product_thumbnail_placeholder()

        for row, product in enumerate(page_products):
            if not current_render():
                return
            # 商品ID
            item = QTableWidgetItem(str(product.goods_id))
            item.setData(Qt.ItemDataRole.UserRole, product.id)
            item.setData(_PRODUCT_GOODS_ROLE, product.goods_id)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.product_table.setItem(row, 0, item)
            if not current_render():
                return

            # 保留原表格项与 UserRole，复制入口仅作为显示层的补充。
            id_cell = ProductIdCell()
            id_layout = QHBoxLayout(id_cell)
            id_layout.setContentsMargins(6, 0, 6, 0)
            id_layout.setSpacing(4)
            id_label = QLabel(str(product.goods_id) if product.goods_id is not None else '')
            id_label.setObjectName('product-id-label')
            id_label.setTextFormat(Qt.TextFormat.PlainText)
            id_label.setStyleSheet('background: transparent;')
            id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            copy_btn = ProductActionIconButton('复制商品', copy_icon, f'复制商品 ID：{product.goods_id}')
            copy_btn.setFixedSize(26, 28)
            copy_btn.setEnabled(product.goods_id is not None and bool(str(product.goods_id).strip()))
            copy_btn.clicked.connect(lambda _, sid=self.current_shop_id, shop_identity=self._current_shop_identity,
                                     gid=product.goods_id, pid=product.id, epoch=self._shop_view_epoch,
                                     generation=self._thumbnail_generation:
                                     self._copy_product_id(sid, shop_identity, gid, pid, epoch, generation))
            id_layout.addStretch(1)
            id_layout.addWidget(id_label)
            id_layout.addWidget(copy_btn)
            id_layout.addStretch(1)
            self.product_table.setCellWidget(row, 0, id_cell)
            if not current_render():
                return

            # 商品名称
            item = QTableWidgetItem(product.goods_name)
            url = getattr(product, 'thumb_url', None)
            identity = (self.current_shop_id, self._current_shop_identity, product.id,
                        product.goods_id, url, self._shop_view_epoch, self._thumbnail_generation)
            self._thumbnail_rows[row] = identity
            item.setIcon(self._thumbnail_placeholder_icon)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole,
                         '商品图片等待加载' if valid_product_thumbnail_url(url) else '商品图片不可用或来源未验证')
            sync_time = product.last_extracted_at.strftime("%Y-%m-%d %H:%M") if product.last_extracted_at else "未记录"
            item.setToolTip(_literal_product_tooltip(
                f"商品 ID：{product.goods_id}\n价格：{product.price or '未记录'}\n记录时间：{sync_time}"
                "\n本地记录可能在商品创建或资料更新时刷新，不代表完成学习。"
                f"\n平台：{platform}\n店铺：{shop_name}"))
            self.product_table.setItem(row, 1, item)
            if not current_render():
                return

            # 价格
            price_str = product.price or ""
            item = QTableWidgetItem(price_str)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.product_table.setItem(row, 2, item)
            if not current_render():
                return

            # 服务会在创建及资料更新时填充此字段，不能当作学习完成时间。
            dt_str = product.last_extracted_at.strftime("%Y-%m-%d %H:%M") if product.last_extracted_at else ""
            item = QTableWidgetItem(dt_str)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.product_table.setItem(row, 3, item)
            if not current_render():
                return

            for column, text in ((6, str(platform)), (7, shop_name)):
                item = QTableWidgetItem(text)
                item.setToolTip(_literal_product_tooltip(text))
                self.product_table.setItem(row, column, item)
                if not current_render():
                    return

            # 学习状态徽章（OneDesk 1:1 E03：真实学习状态机，2026-11-13）
            learning = ((product.shop_id, product.goods_id) in self._learning_product_keys
                        or getattr(self, '_batch_learning_item', None) == (product.shop_id, product.goods_id))
            status = 'learning' if learning else _product_display_learn_status(product)
            status_text, status_fg, status_bg = {
                'learned': ("已学习", "#13835A", "#E7F7EF"),
                'learning': ("学习中", "#155EEF", "#E8F1FB"),
                'failed': ("学习失败", "#B42318", "#FEECEB"),
                'unknown': ("状态待核验", "#9A6414", "#FFF4E5"),
            }.get(status, ("未学习", "#66758A", "#F2F4F7"))
            item = QTableWidgetItem(status_text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setForeground(QColor(status_fg))
            item.setBackground(QColor(status_bg))
            item.setToolTip("学习状态无法识别，请核对商品学习记录。" if status == 'unknown'
                            else "知识库记录为学习中，请结合任务进度核对是否仍在运行。" if status == 'learning'
                            else "表示本店商品知识的学习状态（学习按钮触发 AI 提取）。")
            self.product_table.setItem(row, 4, item)
            if not current_render():
                return

            # 操作按钮 - 详情/编辑 删除
            # 使用容器放按钮
            cell_widget = QWidget()
            btn_layout = QHBoxLayout(cell_widget)
            btn_layout.setContentsMargins(2, 4, 2, 4)
            btn_layout.setSpacing(0)

            detail_btn = ProductActionIconButton("查看学习信息", view_icon,
                                                 f"查看学习信息：{product.goods_name}（商品 ID：{product.goods_id}）")
            detail_btn.clicked.connect(lambda _, sid=self.current_shop_id, gid=product.goods_id, pid=product.id,
                                       generation=self._thumbnail_generation:
                                       self._product_page_action('detail', sid, gid, pid, generation))
            learn_btn = ProductActionIconButton("学习中" if learning else "学习", learn_icon,
                                                f"AI 学习商品：{product.goods_name}（商品 ID：{product.goods_id}）")
            _set_product_learning_action(learn_btn, online_learning, learning)
            learn_btn.clicked.connect(lambda _, sid=self.current_shop_id, gid=product.goods_id, pid=product.id,
                                      generation=self._thumbnail_generation:
                                      self._product_page_action('learn', sid, gid, pid, generation))
            delete_btn = ProductActionIconButton("删除", delete_icon,
                                                 f"删除商品知识：{product.goods_name}（商品 ID：{product.goods_id}）")
            strategy_btn = ProductActionIconButton("新增商品策略", self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
                                                   f"新增商品策略：{product.goods_name}（商品 ID：{product.goods_id}）")
            strategy_btn.clicked.connect(lambda _, sid=self.current_shop_id, gid=product.goods_id, pid=product.id,
                                         generation=self._thumbnail_generation:
                                         self._product_page_action('strategy', sid, gid, pid, generation))
            for action_button in (strategy_btn, learn_btn, detail_btn, delete_btn):
                action_button.setFixedSize(32, 28)
            delete_btn.clicked.connect(lambda _, sid=self.current_shop_id, gid=product.goods_id, pid=product.id,
                                       generation=self._thumbnail_generation:
                                       self._product_page_action('delete', sid, gid, pid, generation))

            btn_layout.addWidget(strategy_btn)
            btn_layout.addWidget(learn_btn)
            btn_layout.addWidget(detail_btn)
            btn_layout.addWidget(delete_btn)
            cell_widget.setLayout(btn_layout)
            self.product_table.setCellWidget(row, 5, cell_widget)
            if not current_render():
                return
            compact_cell = self._product_compact_cell(product, identity, view_icon, delete_icon, copy_icon, learn_icon,
                                                      online_learning,
                                                      item_description='商品图片等待加载' if valid_product_thumbnail_url(url)
                                                      else '商品图片不可用或来源未验证')
            name_label = compact_cell.findChild(QLabel, 'compact-product-name')
            name_label.setToolTip(_literal_product_tooltip(
                f"{product.goods_name or ''}\n平台：{platform}\n店铺：{shop_name}"))
            name_label.setAccessibleDescription(f"平台：{platform}，店铺：{shop_name}")
            self.product_table.setCellWidget(row, 1, compact_cell)
            if not current_render():
                return
        if not current_render():
            return
        if selected_identity is not None and self._product_selection_revision == selection_revision:
            matches = [row for row, product in enumerate(page_products)
                       if (product.id, str(product.goods_id)) == selected_identity]
            if len(matches) == 1:
                row = matches[0]
                column = max(0, table.currentColumn())
                if table.currentRow() != row or not table.selectionModel().isRowSelected(row, table.rootIndex()):
                    table.setCurrentCell(row, column, QItemSelectionModel.SelectionFlag.ClearAndSelect |
                                         QItemSelectionModel.SelectionFlag.Rows)
            else:
                table.selectionModel().setCurrentIndex(
                    table.model().index(-1, -1), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if not current_render():
            return
        table.setRowCount(len(page_products))
        if not current_render():
            return
        self._arrange_product_table()
        self._schedule_product_thumbnails()

    def _product_compact_cell(self, product, identity, view_icon, delete_icon, copy_icon, learn_icon,
                              online_learning, item_description):
        container = QWidget()
        wrapper = QHBoxLayout(container)
        wrapper.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        container._compact_content = content
        wrapper.addWidget(content, 1)
        cell = content
        cell.setObjectName('compact-product-cell')
        cell.setStyleSheet('QWidget#compact-product-cell { background: transparent; }')
        outer = QHBoxLayout(cell)
        outer.setContentsMargins(4, 3, 4, 3)
        outer.setSpacing(5)
        image = QLabel()
        image.setObjectName('compact-product-image')
        image.setFixedSize(38, 38)
        image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image.setPixmap(self._thumbnail_placeholder_icon.pixmap(QSize(38, 38)))
        image.setAccessibleName(item_description)
        image.setToolTip(item_description)
        outer.addWidget(image)
        facts = QVBoxLayout()
        facts.setSpacing(0)
        name = ProductElidedLabel(product.goods_name or '')
        name.setObjectName('compact-product-name')
        facts.addWidget(name)
        bottom = QHBoxLayout()
        bottom.setSpacing(2)
        goods_text = '' if product.goods_id is None else str(product.goods_id)
        identifier = ProductElidedLabel(goods_text)
        identifier.setObjectName('compact-product-id')
        # Let long IDs elide when needed, while keeping the copy icon beside
        # short IDs instead of stretching it to the far edge of a wide row.
        identifier.setMaximumWidth(identifier.fontMetrics().horizontalAdvance(goods_text) + 4)
        bottom.addWidget(identifier, 1)
        copy = ProductActionIconButton('复制商品', copy_icon, f'复制商品 ID：{goods_text}')
        copy.setFixedSize(24, 24)
        copy.setEnabled(bool(goods_text.strip()))
        copy.clicked.connect(lambda _, sid=identity[0], shop_identity=identity[1], gid=identity[3],
                             pid=identity[2], epoch=identity[5], generation=identity[6]:
                             self._copy_product_id(sid, shop_identity, gid, pid, epoch, generation))
        bottom.addWidget(copy)
        learning = ((product.shop_id, product.goods_id) in self._learning_product_keys
                    or getattr(self, '_batch_learning_item', None) == (product.shop_id, product.goods_id))
        learn = ProductActionIconButton('学习中' if learning else '学习', learn_icon,
                                        f'AI 学习商品：{product.goods_name}（商品 ID：{goods_text}）')
        learn.setFixedSize(24, 24)
        _set_product_learning_action(learn, online_learning, learning)
        learn.clicked.connect(lambda _, sid=identity[0], gid=identity[3], pid=identity[2],
                              generation=identity[6]: self._product_page_action('learn', sid, gid, pid, generation))
        bottom.addWidget(learn)
        strategy = ProductActionIconButton('新增商品策略', self.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
                                           f'新增商品策略：{product.goods_name}（商品 ID：{goods_text}）')
        strategy.setFixedSize(24, 24)
        strategy.clicked.connect(lambda _, sid=identity[0], gid=identity[3], pid=identity[2],
                                 generation=identity[6]: self._product_page_action('strategy', sid, gid, pid, generation))
        bottom.addWidget(strategy)
        learn_status = 'learning' if learning else _product_display_learn_status(product)
        status_text, status_color, status_background = {
            'learned': ('已学习', '#13835A', '#E7F7EF'),
            'learning': ('学习中', '#155EEF', '#E8F1FB'),
            'failed': ('学习失败', '#B42318', '#FEECEB'),
            'unknown': ('状态待核验', '#9A6414', '#FFF4E5'),
        }.get(learn_status, ('未学习', '#66758A', '#F2F4F7'))
        status = QLabel(status_text)
        status.setObjectName('compact-product-status')
        status.setToolTip('学习状态无法识别，请核对商品学习记录。' if learn_status == 'unknown'
                          else "知识库记录为学习中，请结合任务进度核对是否仍在运行。" if learn_status == 'learning'
                          else '表示本店商品知识的学习状态（学习按钮触发 AI 提取）。')
        status.setAccessibleName(status_text)
        status.setStyleSheet(f'color:{status_color}; background:{status_background}; '
                             'border-radius:8px; padding:1px 4px;')
        container._compact_status = status
        bottom.addWidget(status)
        bottom.addStretch(1)
        facts.addLayout(bottom)
        outer.addLayout(facts, 1)
        actions = QVBoxLayout()
        actions.setSpacing(0)
        container._compact_actions = [learn, strategy]
        for text, icon, action in (('查看学习信息', view_icon, 'detail'), ('删除', delete_icon, 'delete')):
            button = ProductActionIconButton(text, icon, f'{text}：{product.goods_name}（商品 ID：{goods_text}）')
            button.setFixedSize(28, 26)
            button.clicked.connect(lambda _, act=action, sid=identity[0], gid=identity[3], pid=identity[2],
                                   generation=identity[6]: self._product_page_action(act, sid, gid, pid, generation))
            actions.addWidget(button)
            container._compact_actions.append(button)
        outer.addLayout(actions)
        return container

    @staticmethod
    def _set_product_thumbnail_image(image, icon):
        size = image.size()
        pixmap = icon.pixmap(size)
        if not pixmap.isNull():
            pixmap = pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        image.setPixmap(pixmap)

    def _arrange_product_table(self):
        if not hasattr(self, 'product_table') or sip.isdeleted(self):
            return
        compact = self.width() < 850
        show_shop_columns = self.width() >= 1100
        table = self.product_table
        if sip.isdeleted(table):
            return
        self._product_arrange_generation = getattr(self, '_product_arrange_generation', 0) + 1
        arrange_generation = self._product_arrange_generation
        scope = (self.current_shop_id, self._current_shop_identity,
                 self._shop_view_epoch, self._thumbnail_generation)

        def current_layout():
            return (not sip.isdeleted(self) and not sip.isdeleted(table)
                    and self.product_table is table
                    and self._product_arrange_generation == arrange_generation
                    and (self.current_shop_id, self._current_shop_identity,
                         self._shop_view_epoch, self._thumbnail_generation) == scope
                    and (self.width() < 850) == compact
                    and (self.width() >= 1100) == show_shop_columns)

        changing = compact != table._compact_products
        anchor_row = table.rowAt(0) if changing else -1
        anchor_offset = -table.rowViewportPosition(anchor_row) if anchor_row >= 0 else 0
        selected_row = table.currentRow()
        selected_item = table.item(selected_row, 0) if selected_row >= 0 else None
        selected_id = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item else None
        scroll = table.verticalScrollBar()
        scroll_value = scroll.value()
        table._compact_products = compact
        current = table.currentIndex()
        if current.isValid() and (current.column() == 0 or (compact and current.column() != 1)):
            # Keep the current row navigable when its original column is hidden.
            # NoUpdate preserves the existing selection and does not reload data.
            table.selectionModel().setCurrentIndex(table.model().index(current.row(), 1),
                                                    QItemSelectionModel.SelectionFlag.NoUpdate)
            if not current_layout():
                return
        table.setColumnHidden(0, True)
        for column in (2, 3, 4, 5, 6, 7):
            if not current_layout():
                return
            table.setColumnHidden(column, compact or (column in (6, 7) and not show_shop_columns))
        if not current_layout():
            return
        table.horizontalHeaderItem(1).setText('产品信息')
        if not current_layout():
            return
        table.verticalHeader().setDefaultSectionSize(62)
        if not current_layout():
            return
        for row in range(table.rowCount()):
            if not current_layout():
                return
            widget = table.cellWidget(row, 1)
            if widget is not None:
                widget._compact_content.setVisible(True)
                if not current_layout() or sip.isdeleted(widget):
                    return
                widget._compact_status.setVisible(compact)
                for action in widget._compact_actions:
                    if not current_layout() or sip.isdeleted(action):
                        return
                    action.setVisible(compact)
                if not current_layout() or sip.isdeleted(widget):
                    return
                image = widget.findChild(QLabel, 'compact-product-image')
                item = table.item(row, 1)
                if image is not None and item is not None:
                    size = 38 if compact else 52
                    if image.width() != size or image.height() != size:
                        image.setFixedSize(size, size)
                        if (not current_layout() or sip.isdeleted(widget) or sip.isdeleted(image)
                                or sip.isdeleted(item) or table.cellWidget(row, 1) is not widget
                                or table.item(row, 1) is not item):
                            return
                        self._set_product_thumbnail_image(image, item.icon())
        if not current_layout():
            return
        table.doItemsLayout()
        if not current_layout():
            return
        current_row = table.currentRow()
        current_item = table.item(current_row, 0) if current_row >= 0 else None
        current_id = current_item.data(Qt.ItemDataRole.UserRole) if current_item else None
        if (0 <= anchor_row < table.rowCount() and current_id == selected_id
                and not sip.isdeleted(scroll) and scroll.value() == scroll_value):
            bar = table.verticalScrollBar()
            offset = min(anchor_offset, max(0, table.rowHeight(anchor_row) - 1))
            bar.setValue(bar.value() + table.rowViewportPosition(anchor_row) + offset)
        if current_layout():
            table.viewport().update()

    def _product_search_changed(self, _text):
        self._product_search_dirty = True
        if not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.product_tab:
            self._product_search_timer.start()
        # 搜索防抖期间不能对旧筛选结果翻页或执行旧行操作。
        self._thumbnail_generation += 1
        if hasattr(self, 'product_previous_page_button'):
            self._update_product_page_buttons(0, "搜索结果更新中。")

    def _reset_product_pagination(self, error=False):
        self._product_page_count = 0
        if hasattr(self, 'product_page_label'):
            self.product_page_label.setText('商品数量待核验' if error else '暂无可分页商品')
            self._update_product_page_buttons(0, self.product_page_label.text())

    def _update_product_page_buttons(self, page_number, reason):
        page_text = self.product_page_label.text()
        controls = (
            (self.product_previous_page_button, page_number > 1, "查看上一页", "已是第一页"),
            (self.product_next_page_button, page_number < self._product_page_count, "查看下一页", "已是最后一页"),
        )
        for button, can_move, action, boundary in controls:
            button.setEnabled(can_move and not reason)
            hint = reason or (f"{page_text}。{action if can_move else boundary}。" if page_number else page_text)
            button.setToolTip(hint)
            button.setAccessibleDescription(hint)

    def _change_product_page(self, delta):
        if self._product_read_failed or self._product_search_timer.isActive():
            return
        target = self._product_page_index + delta
        if not 0 <= target < self._product_page_count:
            return
        scope = (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                 self._knowledge_view_epoch, self._thumbnail_generation)
        self._product_page_index = target
        self.product_table.clearSelection()
        if scope != (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                     self._knowledge_view_epoch, self._thumbnail_generation):
            return
        self._render_product_table()
        if (scope[:4] != (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                          self._knowledge_view_epoch)
                or self._thumbnail_generation != scope[4] + 1 or self._product_page_index != target):
            return
        self.product_table.verticalScrollBar().setValue(0)

    def _product_page_action(self, action, shop_id, goods_id, product_id, generation):
        if generation != self._thumbnail_generation or self._product_search_timer.isActive():
            self._show_message('warning', '商品列表已更新，请重新选择商品。')
            return
        if action == 'strategy':
            identity = self._verified_shop_identity(shop_id)
            epoch = self._shop_view_epoch
            product = self._product_for_identity(shop_id, goods_id, product_id, identity)
            if (not product or self._shop_view_epoch != epoch or self._thumbnail_generation != generation
                    or self._product_search_timer.isActive()):
                self._show_message('warning', '店铺或商品身份已变化或无法确认，请刷新后重试。')
                return
            self.product_strategy_requested.emit((shop_id, goods_id, product_id, identity, epoch, generation))
        elif action == 'detail':
            self._view_product_identity(shop_id, goods_id, product_id)
        elif action == 'learn':
            identity = self._current_shop_identity
            epoch = self._shop_view_epoch
            product = (self._product_for_identity(shop_id, goods_id, product_id, identity)
                       if shop_id == self.current_shop_id and identity is not None else None)
            if (not product or self.current_shop_id != shop_id or self._current_shop_identity != identity
                    or self._shop_view_epoch != epoch or self._thumbnail_generation != generation
                    or self._product_search_timer.isActive()):
                self._show_message('warning', '店铺或商品身份已变化或无法确认，请刷新后重试。')
                return
            metadata = self._shop_name_platform_map(shop_id=shop_id, identity=identity).get(shop_id)
            if (not metadata or metadata[1] != 'pinduoduo' or self.current_shop_id != shop_id
                    or self._current_shop_identity != identity or self._shop_view_epoch != epoch
                    or self._thumbnail_generation != generation or self._product_search_timer.isActive()):
                self._show_message('warning', '请核对当前店铺平台。在线学习使用拼多多商家后台。')
                return
            self._learn_product_identity(shop_id, goods_id, product_id, generation)
        elif action == 'delete':
            self._delete_product_identity(shop_id, goods_id, product_id)

    def _learn_product_identity(self, shop_id, goods_id, product_id, generation):
        """AI 学习单个商品（OneDesk 1:1 E03）：置学习中 → 子进程提取 → 回写状态。"""
        view_identity = getattr(self, '_current_shop_identity', None)
        if goods_id is None or not str(goods_id).strip():
            self._show_message('warning', '商品 ID 不可用，请刷新后重试。')
            return
        if getattr(self, '_batch_learn_worker', None) is not None:
            self._show_message('warning', '批量学习正在进行，请等待结束后再学习单个商品。')
            return
        task_key = (shop_id, goods_id)
        if task_key in self._learning_product_keys:
            self._show_message('warning', '该商品正在学习中，请稍候。')
            return
        context = getattr(self, '_product_shop_context', None)
        shop_details = context[2] if context and context[:2] == (shop_id, view_identity) else None
        shop_name, platform = shop_details or ('', '')
        product = next((
            product for product in getattr(self, '_product_cache', ())
            if (product.shop_id, product.goods_id, product.id) == (shop_id, goods_id, product_id)
        ), None)
        product_name = product.goods_name if product is not None else ''
        baselines = {}
        if product is not None:
            baselines[goods_id] = product_id, getattr(product, 'last_extracted_at', None)
        self._learning_product_keys.add(task_key)
        self._render_product_table()

        worker = LearnWorker(shop_id, goods_id, self)
        self._learn_worker = worker  # 持引用，防 GC
        task_id = f'learn-{uuid4().hex}'
        self._active_learning_tasks[task_id] = {
            'task_id': task_id, 'shop_db_id': shop_id,
            'shop_name': shop_name, 'platform': _product_platform_label(platform) if platform else '',
            'goods_id': str(goods_id), 'current_goods_name': product_name,
            'status': 'running', 'current': 0, 'total': 1,
            'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
        if view_identity is not None and product is not None:
            self._active_learning_tasks[task_id]['product_scope'] = (shop_id, view_identity, goods_id, product_id)
        result_received = False
        outcome = ('unverified', 0, '学习线程退出，未收到任务结果。')

        def finish_task(status, current, detail):
            task = self._active_learning_tasks.pop(task_id, None)
            if task is not None:
                task.update(status=status, current=current, detail=detail,
                            finished_at=time.strftime('%Y-%m-%d %H:%M:%S'))
                self._recent_learning_tasks.appendleft(task)

        def on_finished(reported_gid, ok, _message):
            nonlocal result_received, outcome
            if result_received or task_id not in self._active_learning_tasks:
                return
            result_received = True
            product_ref = f'知识库店铺记录 ID {shop_id} · 商品 {goods_id}'
            if reported_gid != goods_id:
                outcome = ('unverified', 0, '学习结果与任务商品不一致。')
                self._show_message('warning', f'{product_ref} 的学习结果与任务商品不一致，请核对商品知识。')
                return
            verified = ok and _count_verified_learning_writes(
                getattr(self, 'knowledge_service', None), shop_id, view_identity, baselines, started_at,
                {goods_id: getattr(worker, 'reported_knowledge_size', None)},
            )
            if verified:
                outcome = ('succeeded', 1, '已在本地知识库核对本次更新。')
                notice = f'{product_ref} 的学习内容已更新。'
            elif ok:
                outcome = ('unverified', 1, '执行器报告完成，请核对该商品的学习内容。')
                notice = f'{product_ref} 的学习任务报告完成，请核对所属店铺和商品知识。'
            else:
                outcome = ('failed', 1, '执行器报告失败，请核对商品知识和运行日志。')
                notice = f'{product_ref} 学习失败，请核对商品知识和运行日志。'
            # Keep updates tied to the shop and product that launched this worker.
            recorded_status = None
            if (view_identity is not None and self.current_shop_id == shop_id
                    and self._current_shop_identity == view_identity):
                if (self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.product_tab
                        or self._product_search_dirty or self._product_search_timer.isActive()):
                    self._product_read_dirty = True
                elif not self._product_read_failed:
                    previous_cache = self._product_cache
                    self._refresh_product_table()
                    if (not verified and self._product_cache is not previous_cache and not self._product_read_failed
                            and self.current_shop_id == self._product_cache_shop_id == shop_id
                            and self._current_shop_identity == view_identity):
                        matches = [product for product in self._product_cache
                                   if product.id == product_id and product.goods_id == goods_id
                                   and product.shop_id == shop_id]
                        if len(matches) == 1:
                            label = {'pending': '未学习', 'learning': '学习中', 'learned': '已学习',
                                     'failed': '学习失败', 'unknown': '待核验'}
                            recorded_status = _product_display_learn_status(matches[0])
                            notice += f' 知识库当前记录：{label[recorded_status]}。'
            self._show_message('info' if ok and recorded_status != 'failed' else 'warning', notice)

        def release_task():
            self._learning_product_keys.discard(task_key)
            finish_task(*outcome)
            if not result_received:
                self._show_message(
                    'warning', f'知识库店铺记录 ID {shop_id} · 商品 {goods_id} 的学习线程已退出，'
                    '未收到任务结果，请核对商品知识。')
            if (view_identity is not None and self.current_shop_id == shop_id
                    and self._current_shop_identity == view_identity
                    and self._product_cache_shop_id == shop_id and not self._product_read_failed
                    and not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.product_tab
                    and not self._product_search_dirty and not self._product_search_timer.isActive()):
                if result_received:
                    self._render_product_table()
                else:
                    self._refresh_product_table()

        worker.learn_finished.connect(on_finished)
        worker.finished.connect(release_task)
        worker.finished.connect(worker.deleteLater)
        started_at = datetime.now()
        try:
            worker.start()
        except RuntimeError:
            if not worker.isRunning():
                self._learning_product_keys.discard(task_key)
                finish_task('unverified', 0, '学习启动结果待核验。')
                worker.deleteLater()
                if self._learn_worker is worker:
                    self._learn_worker = None
                if self.current_shop_id == shop_id and self._current_shop_identity == view_identity:
                    self._render_product_table()
            self._show_message('warning', f'商品 {goods_id} 的学习启动结果待核验，请刷新商品列表后核对。')
            return
        self._show_message('info', f'知识库店铺记录 ID {shop_id} · 商品 {goods_id} 学习已开始（浏览器提取，通常需要 1-3 分钟）。')

    def _copy_product_id(self, shop_id, identity, goods_id, product_id, epoch, generation):
        def current():
            return (identity is not None and self.current_shop_id == shop_id
                    and self._current_shop_identity == identity and self._shop_view_epoch == epoch
                    and self._thumbnail_generation == generation and not self._product_read_failed
                    and self._product_cache_shop_id == shop_id and not self._product_search_timer.isActive())

        if goods_id is None or not str(goods_id).strip() or not current():
            self._show_message('warning', '商品列表已更新或商品 ID 不可用，请重新选择商品。')
            return
        product = self._product_for_identity(shop_id, goods_id, product_id, identity)
        if not product or not current():
            self._show_message('warning', '店铺或商品身份无法确认，请刷新后重试。')
            return
        try:
            clipboard = QApplication.clipboard()
            if clipboard is None:
                raise RuntimeError('clipboard_unavailable')
            if not current():
                self._show_message('warning', '商品列表已更新，请重新选择商品。')
                return
            text = str(goods_id)
            clipboard.setText(text)
            if clipboard.text() != text:
                self._show_message('warning', '复制结果未确认，请手动选择商品 ID 复制。')
                return
        except Exception:
            self._show_message('warning', '复制失败，请手动选择商品 ID 复制。')
            return
        self._show_message('success', '商品 ID 已复制。')

    @staticmethod
    def _product_thumbnail_placeholder():
        return _product_thumbnail_placeholder_icon()

    @staticmethod
    def _decode_product_thumbnail(data):
        try:
            buffer = QBuffer()
            buffer.setData(data)
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                return None
            reader = QImageReader(buffer)
            size = reader.size()
            if (not size.isValid() or size.width() > 4096 or size.height() > 4096
                    or size.width() * size.height() > 8_000_000):
                return None
            reader.setScaledSize(size.scaled(QSize(76, 76), Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if image.isNull():
                return None
            return QIcon(QPixmap.fromImage(image))
        except Exception:
            return None

    def _ensure_product_thumbnail_loader(self):
        if self._thumbnail_loader is None:
            from ui.product_thumbnails import ProductThumbnailLoader
            self._thumbnail_loader = ProductThumbnailLoader(self)
            self._thumbnail_loader.loaded.connect(self._product_thumbnail_loaded)
            self._thumbnail_loader.available.connect(self._schedule_product_thumbnails)
            self._thumbnail_loader.failed.connect(self._defer_product_thumbnails)
            self._thumbnail_loader.deferred.connect(self._defer_busy_product_thumbnails)
        return self._thumbnail_loader

    def _defer_product_thumbnails(self):
        if not self._thumbnail_closed and not self._thumbnail_retry_timer.isActive():
            self._thumbnail_retry_timer.start(30_000)

    def _defer_busy_product_thumbnails(self):
        if (not self._thumbnail_closed and (not self._thumbnail_retry_timer.isActive()
                or self._thumbnail_retry_timer.remainingTime() > 5_000)):
            self._thumbnail_retry_timer.start(5_000)

    def _schedule_product_thumbnails(self, *_args):
        if not self._thumbnail_closed:
            self._thumbnail_timer.start(0)

    def _request_visible_product_thumbnails(self):
        if (self._thumbnail_closed or not self.isVisible() or not self.product_table.isVisible()
                or self._product_read_failed or self._product_cache_shop_id != self.current_shop_id):
            return
        from ui.product_thumbnails import valid_product_thumbnail_url
        loader = self._ensure_product_thumbnail_loader()
        viewport = self.product_table.viewport().rect()
        first = self.product_table.rowAt(0)
        last = self.product_table.rowAt(max(0, viewport.height() - 1))
        first = max(0, first)
        last = self.product_table.rowCount() - 1 if last < 0 else last
        for row in range(first, last + 1):
            identity = self._thumbnail_rows.get(row)
            if identity is None:
                continue
            item = self.product_table.item(row, 1)
            if item is None or not self.product_table.visualItemRect(item).intersects(viewport):
                continue
            url = identity[4]
            if not valid_product_thumbnail_url(url):
                continue
            retry_at = self._thumbnail_bad.get(url, 0)
            if time.monotonic() < retry_at:
                continue
            self._thumbnail_bad.pop(url, None)
            self._thumbnail_requested.add(identity)
            icon = self._thumbnail_pixmaps.get(url)
            if icon is not None:
                self._thumbnail_pixmaps.move_to_end(url)
                self._apply_product_thumbnail(row, identity, icon)
                continue
            data = loader.request(url)
            if data:
                self._product_thumbnail_loaded(url, data)

    def _apply_product_thumbnail(self, row, identity, icon):
        if (self._thumbnail_closed or not self.isVisible() or not self.product_table.isVisible()
                or self._product_read_failed
                or self.current_shop_id != identity[0] or self._current_shop_identity != identity[1]
                or self._shop_view_epoch != identity[5] or self._thumbnail_generation != identity[6]
                or self._thumbnail_rows.get(row) != identity or identity not in self._thumbnail_requested):
            return
        key_item = self.product_table.item(row, 0)
        name_item = self.product_table.item(row, 1)
        if (key_item is None or name_item is None
                or key_item.data(Qt.ItemDataRole.UserRole) != identity[2]
                or key_item.text() != str(identity[3])):
            return

        def current_target():
            try:
                return (not sip.isdeleted(self) and not sip.isdeleted(self.product_table)
                        and not sip.isdeleted(key_item) and not sip.isdeleted(name_item)
                        and not self._thumbnail_closed and self.isVisible() and self.product_table.isVisible()
                        and not self._product_read_failed and self.current_shop_id == identity[0]
                        and self._current_shop_identity == identity[1] and self._shop_view_epoch == identity[5]
                        and self._thumbnail_generation == identity[6] and self._thumbnail_rows.get(row) == identity
                        and identity in self._thumbnail_requested
                        and self.product_table.item(row, 0) is key_item
                        and self.product_table.item(row, 1) is name_item
                        and key_item.data(Qt.ItemDataRole.UserRole) == identity[2]
                        and key_item.text() == str(identity[3]))
            except RuntimeError:
                return False

        name_item.setIcon(icon)
        if not current_target():
            return
        name_item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, '商品图片已显示')
        if not current_target():
            return
        cell = self.product_table.cellWidget(row, 1)
        image = cell.findChild(QLabel, 'compact-product-image') if cell is not None else None
        if image is not None:
            self._set_product_thumbnail_image(image, icon)
            if (not current_target() or sip.isdeleted(cell) or sip.isdeleted(image)
                    or self.product_table.cellWidget(row, 1) is not cell):
                return
            image.setAccessibleName('商品图片已显示')
            if not current_target() or sip.isdeleted(image):
                return
            image.setToolTip('商品图片已显示')

    def _product_thumbnail_loaded(self, url, data):
        if self._thumbnail_closed:
            return
        icon = self._decode_product_thumbnail(data)
        if icon is None:
            self._thumbnail_bad[url] = time.monotonic() + 30
            self._thumbnail_bad.move_to_end(url)
            while len(self._thumbnail_bad) > 128:
                self._thumbnail_bad.popitem(last=False)
            reject = getattr(self._thumbnail_loader, 'reject_data', None)
            if callable(reject):
                reject(url)
            for row, identity in tuple(self._thumbnail_rows.items()):
                if identity[4] == url and identity in self._thumbnail_requested:
                    item = self.product_table.item(row, 1)
                    if item is not None:
                        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, '商品图片暂不可用')
                        cell = self.product_table.cellWidget(row, 1)
                        image = cell.findChild(QLabel, 'compact-product-image') if cell is not None else None
                        if image is not None:
                            image.setAccessibleName('商品图片暂不可用')
                            image.setToolTip('商品图片暂不可用')
            self._defer_product_thumbnails()
            return
        self._thumbnail_pixmaps[url] = icon
        self._thumbnail_pixmaps.move_to_end(url)
        while len(self._thumbnail_pixmaps) > 64:
            self._thumbnail_pixmaps.popitem(last=False)
        for row, identity in tuple(self._thumbnail_rows.items()):
            if identity[4] == url:
                self._apply_product_thumbnail(row, identity, icon)

    def _sync_is_busy(self, *, ignore_starting=False):
        """Only an actually finished QThread is safe for its parent to destroy."""
        if self._sync_starting and not ignore_starting:
            return True
        workers = set(self._sync_workers)
        current = getattr(self, '_sync_worker', None)
        if current is not None:
            workers.add(current)
        for worker in workers:
            try:
                if worker.isFinished() is not True:
                    return True
            except Exception:
                return True
        return False

    def _learning_is_busy(self):
        """Do not destroy the page while a child learning thread is unfinished."""
        try:
            workers = self.findChildren(LearnWorker) + self.findChildren(BatchLearnWorker)
            return any(worker.isFinished() is not True for worker in workers)
        except Exception:
            return True

    def closeEvent(self, event):
        if self._sync_is_busy() or self._learning_is_busy():
            event.ignore()
            self._show_message('warning', '商品同步或学习仍在运行或状态待确认，请等待结束后再关闭。')
            return
        self._thumbnail_closed = True
        self._thumbnail_requested.clear()
        self._thumbnail_timer.stop()
        self._thumbnail_retry_timer.stop()
        if self._thumbnail_loader is not None:
            self._thumbnail_loader.dispose()
            self._thumbnail_loader.deleteLater()
            self._thumbnail_loader = None
        self._thumbnail_pixmaps.clear()
        self._thumbnail_bad.clear()
        super().closeEvent(event)

    def _case_selection_changed(self, *_args):
        self._case_selection_revision += 1
        rows = self.cs_table.selectionModel().selectedRows(0)
        item = self.cs_table.item(rows[0].row(), 0) if len(rows) == 1 else None
        self._case_selection_identity = item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _scene_selection_changed(self, *_args):
        self._scene_selection_revision += 1
        rows = self.scene_product_table.selectionModel().selectedRows(0)
        item = self.scene_product_table.item(rows[0].row(), 0) if len(rows) == 1 else None
        self._scene_selection_identity = ((item.data(Qt.ItemDataRole.UserRole), item.text())
                                          if item is not None else None)

    def _refresh_scene_products(self):
        """刷新场景知识商品列表，只加载商品摘要。"""
        self._scene_search_timer.stop()
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.scene_tab:
            self._scene_read_dirty = True
            return
        self._scene_search_dirty = False
        self._scene_read_dirty = False
        if self.current_shop_id is None or not hasattr(self, "scene_product_table"):
            return

        scope = (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                 self._knowledge_view_epoch)
        expected_generation = self._product_scene_read_generation['scene'] + 1
        products = self._read_product_scene('scene')
        if products is None:
            return
        if (scope != (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                      self._knowledge_view_epoch)
                or self._product_scene_read_generation['scene'] != expected_generation):
            return
        self._scene_read_failed = False
        self.scene_retry_btn.hide()
        has_products = bool(products)
        keyword = self.scene_product_search.text().strip().lower() if hasattr(self, "scene_product_search") else ""
        if keyword:
            products = [
                p for p in products
                if keyword in str(p.goods_id).lower() or keyword in str(p.goods_name or "").lower()
            ]
        table = self.scene_product_table
        selected = table.selectionModel().selectedRows(0)
        selected_item = table.item(selected[0].row(), 0) if len(selected) == 1 else None
        selected_identity = ((selected_item.data(Qt.ItemDataRole.UserRole), selected_item.text())
                             if selected_item is not None else None)
        selection_revision = self._scene_selection_revision
        def current_render():
            return (not self._scene_read_failed and not self._scene_search_dirty
                    and not self._scene_search_timer.isActive() and not self._knowledge_hidden
                    and self.stacked_widget.currentWidget() is self.scene_tab
                    and scope == (self.current_shop_id, self._current_shop_identity, self._shop_view_epoch,
                                  self._knowledge_view_epoch)
                    and self._product_scene_read_generation['scene'] == expected_generation
                    and self.scene_product_search.text().strip().lower() == keyword)
        if not current_render():
            return
        table.empty_hint.setText(
            "未找到匹配的商品，可清空商品 ID 或名称关键词。"
            if has_products and not products else self._scene_empty_default
        )
        self._scene_products = products
        table.setRowCount(max(table.rowCount(), len(products)))
        if not current_render(): return
        for row, product in enumerate(products):
            if not current_render(): return
            gid_item = QTableWidgetItem(str(product.goods_id))
            gid_item.setToolTip(str(product.goods_id))
            gid_item.setData(Qt.ItemDataRole.UserRole, product.id)
            gid_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 0, gid_item)
            if not current_render(): return
            table.setItem(row, 1, QTableWidgetItem(product.goods_name or ""))
            if not current_render(): return
            price_item = QTableWidgetItem(product.price or "")
            price_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 2, price_item)
            if not current_render(): return

            for col, (label, scene_key) in enumerate(
                (("售前", "presale"), ("售中", "insale"), ("售后", "aftersale")),
                start=3,
            ):
                btn = PushButton(label)
                btn.clicked.connect(lambda _, sid=self.current_shop_id, gid=product.goods_id,
                                    pid=product.id, s=scene_key: self._open_scene_identity(sid, gid, pid, s))
                table.setCellWidget(row, col, btn)
                if not current_render(): return
        if self._scene_selection_revision != selection_revision:
            selected_identity = self._scene_selection_identity
        if selected_identity is not None:
            matches = [i for i, product in enumerate(products)
                       if (product.id, str(product.goods_id)) == selected_identity]
            if len(matches) == 1:
                row = matches[0]
                if table.currentRow() != row or not table.selectionModel().isRowSelected(row, table.rootIndex()):
                    table.setCurrentCell(row, max(0, table.currentColumn()),
                                         QItemSelectionModel.SelectionFlag.ClearAndSelect |
                                         QItemSelectionModel.SelectionFlag.Rows)
            else:
                table.selectionModel().setCurrentIndex(table.model().index(-1, -1),
                                                        QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if not current_render(): return
        table.setRowCount(len(products))
        if not current_render(): return
        if (not self._scene_search_dirty and not self._scene_search_timer.isActive()
                and not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.scene_tab):
            self.scene_product_table.setEnabled(True)

    def _open_scene_dialog(self, row: int, scene_key: str):
        """打开某个商品某个场景的知识明细。"""
        if row < 0 or row >= len(self._scene_products):
            return
        product = self._scene_products[row]
        self._open_scene_identity(self.current_shop_id, product.goods_id, product.id, scene_key)

    def _scene_scope_valid(self, shop_id, identity, goods_id, product_id):
        if self._product_for_identity(shop_id, goods_id, product_id, identity) is None:
            return False
        try:
            shops = self.knowledge_service.get_all_shops()
            conflict = any(s.id != shop_id and s.shop_id == str(shop_id) for s in shops)
        except Exception:
            return False
        return not conflict and self._verified_shop_identity(shop_id) == identity

    def _scene_entry_current(self, scene_key, shop_id, goods_id, entry):
        model = KnowledgeService._SCENE_MODEL_MAP.get(scene_key)
        if model is None or not entry.get('id'):
            return False
        try:
            with self.knowledge_service.get_session() as session:
                row = session.get(model, entry['id'])
                return bool(row and row.shop_id == shop_id and row.goods_id == goods_id)
        except Exception:
            return False

    def _open_scene_identity(self, shop_id, goods_id, product_id, scene_key):
        identity = self._verified_shop_identity(shop_id)
        epoch = self._shop_view_epoch
        guard = lambda: (self._shop_view_epoch == epoch
                         and self._scene_scope_valid(shop_id, identity, goods_id, product_id)
                         and self._shop_view_epoch == epoch)
        if not guard():
            self._show_message('warning', '店铺或商品身份无法确认，请刷新后重试。')
            return
        product = self._product_for_identity(shop_id, goods_id, product_id, identity)
        if product is None:
            self._show_message('warning', '店铺或商品身份无法确认，请刷新后重试。')
            return
        dialog = SceneKnowledgeListDialog(
            self.knowledge_service,
            shop_id,
            int(goods_id),
            product.goods_name or "",
            scene_key,
            self,
            identity_guard=guard,
            entry_guard=lambda entry: self._scene_entry_current(scene_key, shop_id, goods_id, entry),
            save_draft=lambda entry, snapshot, state: self._save_product_scene_draft(
                shop_id, identity, entry['id'], goods_id, '场景编辑', snapshot, state),
        )
        if dialog.ready:
            dialog.exec()
        else:
            self._show_message('warning', '场景知识读取失败或店铺身份已变化，请重试。')

    def _case_read_error(self):
        self.cs_table.setEnabled(False)
        self.cs_table.setRowCount(0)
        self.cs_table.empty_hint.setText("案例读取失败\n请点击重试重新读取")
        self.cs_hint_label.setText("案例读取失败，请刷新后重试")
        self.cs_retry_btn.show()

    def _retry_cs_table(self):
        self._load_shops()
        self._refresh_cs_table()

    def _refresh_cs_table(self):
        self._cs_read_generation += 1
        generation = self._cs_read_generation
        self._cs_refresh_depth += 1
        table = self.cs_table
        updates_were_enabled = table.updatesEnabled()
        if updates_were_enabled:
            table.setUpdatesEnabled(False)
        try:
            return self._refresh_cs_table_view(generation)
        finally:
            self._cs_refresh_depth -= 1
            if updates_were_enabled and not sip.isdeleted(table):
                table.setUpdatesEnabled(True)

    def _refresh_cs_table_view(self, generation):
        """刷新客服知识表格"""
        self._cs_search_timer.stop()
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.cs_tab:
            self._cs_search_dirty = True
            return
        self._cs_search_dirty = False
        if self.current_shop_id is None:
            return

        current_selection = self.tag_combo.currentData()
        shop_id, identity, epoch = self.current_shop_id, self._current_shop_identity, self._shop_view_epoch
        view_epoch = self._knowledge_view_epoch

        def current():
            return (self.current_shop_id == shop_id and self._current_shop_identity == identity
                    and self._shop_view_epoch == epoch and self._knowledge_view_epoch == view_epoch
                    and self._cs_read_generation == generation
                    and not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.cs_tab)

        def fail():
            if not current():
                return
            self._case_read_error()
            self._show_message("error", "案例读取失败，请刷新后重试")

        if not current():
            self._cs_search_dirty = True
            return
        if identity is None or self._verified_shop_identity(shop_id) != identity:
            fail()
            return
        if not current():
            return

        # 先完成读取，再更新界面；读取失败时不能把上一家店的案例留在当前页面。
        try:
            all_tags = tuple(sorted(self.knowledge_service.get_all_tags(shop_id)))
            if all_tags != self._last_cs_tags and self._case_tag_menu_visible():
                if current():
                    close_signal = getattr(self.tag_combo.dropMenu, 'closedSignal', None)
                    if close_signal is not None and not self._cs_tag_popup_pending:
                        close_signal.connect(self._on_case_tag_menu_closed)
                    self._cs_tag_popup_pending = True
                    self._cs_search_dirty = True
                    self.cs_table.setEnabled(False)
                    self.cs_hint_label.setText('标签有更新，关闭筛选菜单后刷新')
                    self._cs_search_timer.start()
                return
            self._cs_tag_popup_pending = False
            if current_selection not in all_tags:
                current_selection = None
            # The tag filter is a management view: disabled cases must remain
            # visible so the user can re-enable them. Match a complete tag,
            # rather than the retrieval service's substring/active-only search.
            cs_list = self.knowledge_service.list_customer_service_with_disabled(shop_id)
            if current_selection is not None:
                cs_list = [cs for cs in cs_list if current_selection in
                           (tag.strip() for tag in (cs.tags or "").split(","))]
        except Exception:
            fail()
            return
        if not current():
            return
        if self._verified_shop_identity(shop_id) != identity:
            fail()
            return
        if not current():
            return
        self._close_case_read_notice()
        self.cs_table.empty_hint.setText(self._cs_empty_default)
        self.cs_retry_btn.hide()

        # 更新标签下拉框（只有标签变化时才重建，避免卡顿）
        if all_tags != self._last_cs_tags:
            self._last_cs_tags = all_tags

            with QSignalBlocker(self.tag_combo):
                self.tag_combo.clear()
                self.tag_combo.addItem("全部")
                self.tag_combo.setItemData(0, None)
                for i, tag in enumerate(all_tags, 1):
                    self.tag_combo.addItem(tag)
                    self.tag_combo.setItemData(i, tag)
                # 恢复选中
                if current_selection is None:
                    self.tag_combo.setCurrentIndex(0)
                else:
                    # 查找索引
                    for i in range(self.tag_combo.count()):
                        if self.tag_combo.itemData(i) == current_selection:
                            self.tag_combo.setCurrentIndex(i)
                            break
            current_selection = self.tag_combo.currentData()

        keyword = (self.cs_search_edit.text() or "").strip()
        cs_list, total, truncated = filter_cs_rows(cs_list, keyword)
        if hasattr(self, "cs_hint_label"):
            count = f"匹配 {total} 条" if keyword or current_selection is not None else f"共 {total} 条"
            if truncated:
                count += f"，仅显示前 {CS_TABLE_ROW_LIMIT} 条。可用关键词或标签缩小范围。"
            self.cs_hint_label.setText(count)

        table = self.cs_table
        selected = table.selectionModel().selectedRows(0)
        selected_item = table.item(selected[0].row(), 0) if len(selected) == 1 else None
        selected_identity = selected_item.data(Qt.ItemDataRole.UserRole) if selected_item is not None else None
        selection_revision = self._case_selection_revision
        def current_render():
            return (current() and not self._cs_search_dirty and not self._cs_search_timer.isActive()
                    and self.cs_search_edit.text().strip() == keyword
                    and self.tag_combo.currentData() == current_selection)
        if not current_render(): return
        table.setRowCount(max(table.rowCount(), len(cs_list)))
        if not current_render(): return

        for row, cs in enumerate(cs_list):
            if not current_render(): return
            # 构建只读预览，保留案例 ID 供行操作定位。
            status_text = {True: "启用", False: "禁用"}[cs.enabled] if type(cs.enabled) is bool else "待核验"
            tags = cs.tags or ""
            item = QTableWidgetItem(cs.title)
            item.setData(Qt.ItemDataRole.UserRole, cs.id)
            case_metadata = f"状态：{status_text}\n标签：{tags or '无'}"
            item.setToolTip(_literal_product_tooltip(f"{cs.title}\n{case_metadata}"))
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, case_metadata)
            self.cs_table.setItem(row, 0, item)
            if not current_render(): return

            # 内容（截断避免过长）
            content_preview = cs.content
            if len(content_preview) > 60:
                content_preview = content_preview[:60] + "..."
            item = QTableWidgetItem(content_preview)
            item.setToolTip(_literal_product_tooltip(cs.content))
            self.cs_table.setItem(row, 1, item)
            if not current_render(): return

            # 标签
            item = QTableWidgetItem(tags)
            if tags:
                item.setToolTip(_literal_product_tooltip(tags))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cs_table.setItem(row, 2, item)
            if not current_render(): return

            # 状态
            item = QTableWidgetItem(status_text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cs_table.setItem(row, 3, item)
            if not current_render(): return

            # 更新时间
            dt_str = cs.updated_at.strftime("%Y-%m-%d %H:%M") if cs.updated_at else ""
            item = QTableWidgetItem(dt_str)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cs_table.setItem(row, 4, item)
            if not current_render(): return

            # 操作按钮
            cell_widget = QWidget()
            btn_layout = QHBoxLayout(cell_widget)
            btn_layout.setContentsMargins(4, 4, 4, 4)
            btn_layout.setSpacing(4)

            edit_btn = PushButton("编辑")
            edit_btn.setAccessibleName(f"编辑案例 {cs.id}")
            edit_btn.clicked.connect(lambda _, sid=self.current_shop_id, cid=cs.id, epoch=self._shop_view_epoch:
                                     self._queue_case_edit(sid, cid, epoch))
            toggle_btn = PushButton("停用" if cs.enabled is True else "启用")
            toggle_btn.setAccessibleName(f"{toggle_btn.text()}案例 {cs.id}")
            if cs.enabled is True:
                toggle_btn.setToolTip("停用后保留案例，可随时重新启用。")
            if type(cs.enabled) is not bool:
                toggle_btn.setEnabled(False)
                toggle_btn.setToolTip("案例状态待核验，请刷新后再操作。")
            toggle_btn.clicked.connect(lambda _, sid=self.current_shop_id, cid=cs.id, enabled=cs.enabled,
                                       epoch=self._shop_view_epoch:
                                       self._toggle_cs_identity(sid, cid, expected_enabled=enabled, expected_epoch=epoch))
            delete_btn = PushButton("删除")
            delete_btn.setAccessibleName(f"删除案例 {cs.id}")
            delete_btn.setToolTip("永久删除案例。暂时停止使用时可选择停用。")
            delete_btn.clicked.connect(lambda _, sid=self.current_shop_id, cid=cs.id, epoch=self._shop_view_epoch:
                                       self._delete_cs_identity(sid, cid, expected_epoch=epoch))

            for button in (edit_btn, toggle_btn, delete_btn):
                button.setAccessibleDescription(
                    "\n".join(part for part in (cs.title, case_metadata, button.toolTip()) if part))
                button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                btn_layout.addWidget(button, 1)
            cell_widget.setLayout(btn_layout)
            self.cs_table.setCellWidget(row, 5, cell_widget)
            if not current_render(): return

            # 禁用行灰色显示
            if cs.enabled is False:
                for col in range(self.cs_table.columnCount()):
                    if self.cs_table.item(row, col):
                        self.cs_table.item(row, col).setForeground(Qt.GlobalColor.gray)
                        if not current_render(): return
        if not current_render(): return
        if self._case_selection_revision != selection_revision:
            selected_identity = self._case_selection_identity
        if selected_identity is not None:
            matches = [i for i, cs in enumerate(cs_list) if cs.id == selected_identity]
            if len(matches) == 1:
                row = matches[0]
                if table.currentRow() != row or not table.selectionModel().isRowSelected(row, table.rootIndex()):
                    table.setCurrentCell(row, max(0, table.currentColumn()),
                                         QItemSelectionModel.SelectionFlag.ClearAndSelect |
                                         QItemSelectionModel.SelectionFlag.Rows)
            else:
                table.selectionModel().setCurrentIndex(table.model().index(-1, -1),
                                                        QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if not current_render(): return
        table.setRowCount(len(cs_list))
        if not current_render(): return
        # A search can change synchronously while a read or a row is built.
        # Only the current completed result can make its actions available.
        if current() and not self._cs_search_dirty and not self._cs_search_timer.isActive():
            self.cs_table.setEnabled(True)

    def _view_selected_product(self):
        if (self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.product_tab
                or self._product_read_failed or self._product_read_dirty or self._product_search_dirty
                or self._product_search_timer.isActive() or not self.product_table.isEnabled()):
            return
        selected = self.product_table.selectionModel().selectedRows(0)
        if len(selected) == 1:
            self._view_product(selected[0].row())

    def _view_product(self, row: int):
        """查看/编辑产品详情"""
        item = self.product_table.item(row, 0)
        if item is not None:
            self._view_product_identity(self.current_shop_id, item.data(_PRODUCT_GOODS_ROLE),
                                        item.data(Qt.ItemDataRole.UserRole))

    def _product_for_identity(self, shop_id, goods_id, product_id, identity):
        if identity is None or self._verified_shop_identity(shop_id) != identity:
            return None
        try:
            product = self.knowledge_service.get_product_by_goods_id(shop_id, goods_id)
            valid = bool(product and product.id == product_id and product.shop_id == shop_id
                         and product.goods_id == goods_id)
        except Exception:
            return None
        if not valid or self._verified_shop_identity(shop_id) != identity:
            return None
        return product

    def _product_detail_thumbnail(self, product, shop_id, identity, epoch, generation):
        if (identity is None or self._thumbnail_closed or self._product_read_failed
                or self.current_shop_id != shop_id or self._current_shop_identity != identity
                or self._shop_view_epoch != epoch or self._thumbnail_generation != generation
                or self._product_cache_shop_id != shop_id or self._product_search_timer.isActive()):
            return None
        url = getattr(product, 'thumb_url', None)
        if not url:
            return None
        target = (shop_id, identity, product.id, product.goods_id, url, epoch, generation)
        for row, row_identity in self._thumbnail_rows.items():
            if row_identity != target or target not in self._thumbnail_requested:
                continue
            key_item = self.product_table.item(row, 0)
            image_item = self.product_table.item(row, 1)
            if (key_item is None or image_item is None
                    or key_item.data(Qt.ItemDataRole.UserRole) != product.id
                    or key_item.text() != str(product.goods_id)
                    or image_item.data(Qt.ItemDataRole.AccessibleDescriptionRole) != '商品图片已显示'):
                return None
            return QIcon(image_item.icon())
        return None

    def _view_product_identity(self, shop_id, goods_id, product_id):
        epoch, generation = self._shop_view_epoch, self._thumbnail_generation
        identity = self._verified_shop_identity(shop_id)
        product = self._product_for_identity(shop_id, goods_id, product_id, identity)
        if not product:
            if identity is None:
                self._show_message("warning", "店铺或商品身份无法确认，请刷新后重试。")
            else:
                QMessageBox.warning(self, "错误", "产品不存在或店铺身份已变化")
            return

        original = _edit_fields(product, _PRODUCT_EDIT_FIELDS)
        dialog = ProductDetailDialog(product, self)
        if self.current_shop_id == shop_id and self._current_shop_identity == identity and self._shop_view_epoch == epoch:
            dialog.set_shop_context(self._shop_cache.get(shop_id))
        dialog.set_product_thumbnail(self._product_detail_thumbnail(product, shop_id, identity, epoch, generation))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            # 更新
            if original is None or original != (data["goods_name"], data["extracted_content"]):
                snapshot = dialog.get_raw_snapshot()
                current = self._product_for_identity(shop_id, goods_id, product_id, identity)
                if (not current or original is None or _edit_fields(current, _PRODUCT_EDIT_FIELDS) != original
                        or self._shop_view_epoch != epoch):
                    self._save_product_scene_draft(shop_id, identity, product_id, goods_id, '商品编辑', snapshot, '未提交')
                    self._show_message("warning", "店铺或商品内容已变化，或读取失败；草稿已保留，请重新核对。")
                    return
                try:
                    with self.knowledge_service.get_session() as session:
                        prod = session.get(ProductKnowledge, product.id)
                        if (not prod or prod.shop_id != shop_id or prod.goods_id != goods_id
                                or _edit_fields(prod, _PRODUCT_EDIT_FIELDS) != original
                                or self._shop_view_epoch != epoch
                                or self._verified_shop_identity(shop_id) != identity
                                or self._shop_view_epoch != epoch):
                            self._save_product_scene_draft(shop_id, identity, product_id, goods_id, '商品编辑', snapshot, '未提交')
                            self._show_message("warning", "店铺或商品内容已变化，或读取失败；草稿已保留，请重新核对。")
                            return
                        prod.goods_name = data["goods_name"]
                        prod.extracted_content = data["extracted_content"]
                        session.commit()
                except Exception:
                    self._save_product_scene_draft(shop_id, identity, product_id, goods_id, '商品编辑', snapshot, '结果未确认')
                    self._show_message("warning", "保存结果未确认，草稿已保留；请先核对，避免重复操作。")
                    return
                self._show_message("success", "更新成功")
                self._refresh_product_table()

    def _on_delete_product(self, row: int):
        """删除产品"""
        item = self.product_table.item(row, 0)
        if item is not None:
            self._delete_product_identity(self.current_shop_id, item.data(_PRODUCT_GOODS_ROLE),
                                        item.data(Qt.ItemDataRole.UserRole))

    def _delete_product_identity(self, shop_id, goods_id, product_id):
        epoch = self._shop_view_epoch
        identity = self._verified_shop_identity(shop_id)
        product = self._product_for_identity(shop_id, goods_id, product_id, identity)
        original = _edit_fields(product, _PRODUCT_DELETE_FIELDS) if product else None
        if not product or original is None or self._shop_view_epoch != epoch:
            self._show_message("warning", "店铺或商品身份无法确认，请刷新后重试。")
            return

        confirm = QMessageBox.question(
            self, "确认删除",
            f"<p>确定要删除产品「{escape(str(product.goods_name))}」吗？</p>"
            f"<p>商品 ID：{escape(str(goods_id))}</p><p>删除后无法恢复。</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            current = self._product_for_identity(shop_id, goods_id, product_id, identity)
            if (not current or self._shop_view_epoch != epoch
                    or self._verified_shop_identity(shop_id) != identity or self._shop_view_epoch != epoch
                    or _edit_fields(current, _PRODUCT_DELETE_FIELDS) != original or self._shop_view_epoch != epoch):
                self._show_message("warning", "店铺或商品已变化，请重新选择")
                return
            try:
                success = self.knowledge_service.delete_product(product_id)
            except Exception:
                self._show_message("warning", "删除结果未确认，请先核对商品后再操作。")
                return
            if success:
                self._show_message("success", "删除成功")
                self._refresh_product_table()
            else:
                self._show_message("error", "删除失败")

    def _on_clear_clicked(self):
        """清空全部产品知识"""
        if self.current_shop_id is None:
            return
        target_shop_id = self.current_shop_id
        shop_epoch = self._shop_view_epoch
        identity = self._verified_shop_identity(target_shop_id)
        if identity is None or self._shop_view_epoch != shop_epoch:
            self._show_message("warning", "店铺身份无法确认，请刷新后重试。")
            return

        shop_name = self.shop_combo.currentText() if self.shop_combo.currentData() == target_shop_id else ""
        shop_label = f"「{escape(shop_name)}」" if shop_name else "当前店铺"
        confirm = QMessageBox.question(
            self, "确认清空",
            f"<p>确定要清空{shop_label}的所有产品知识吗？</p>"
            f"<p>店铺 ID：{escape(str(identity[1]))}</p>"
            "<p>此操作不受当前筛选限制，清空后无法恢复。</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            if (self._shop_view_epoch != shop_epoch
                    or self._verified_shop_identity(target_shop_id) != identity
                    or self._shop_view_epoch != shop_epoch):
                self._show_message("warning", "店铺已切换，请重新确认清空范围")
                return
            try:
                total_deleted = self.knowledge_service.clear_products_by_shop(target_shop_id)
            except Exception:
                self._show_message("warning", "清空结果未确认，请先核对商品后再操作。")
                return
            self._show_message("success", f"已清空，共删除 {total_deleted} 条记录")
            self._refresh_product_table()

    def _on_batch_learn_clicked(self):
        """批量学习（OneDesk 1:1 E03）：对本店未学习商品逐个执行 AI 学习。"""
        if self.current_shop_id is None:
            self._show_message('warning', '请先选择店铺')
            return
        shop_id = self.current_shop_id
        shop_epoch = self._shop_view_epoch
        if getattr(self, '_batch_learn_worker', None) is not None:
            self._show_message('warning', '批量学习正在进行中。')
            return
        if self._learning_product_keys:
            self._show_message('warning', '商品学习正在进行，请等待结束后再开始批量学习。')
            return
        products = self._product_cache
        if self._product_read_failed or self._product_cache_shop_id != shop_id:
            self._show_message('warning', '请刷新当前店铺商品后，再开始批量学习。')
            return
        items = []
        baselines = {}
        retry_count = 0
        for product in products:
            if getattr(product, 'shop_id', None) != shop_id:
                continue
            status = _product_display_learn_status(product)
            if status not in ('pending', 'failed'):
                continue
            retry_count += status == 'failed'
            items.append({'goods_id': product.goods_id, 'goods_name': product.goods_name})
            product_id = getattr(product, 'id', None)
            if product_id is not None:
                baselines[product.goods_id] = product_id, getattr(product, 'last_extracted_at', None)
        if not items:
            self._show_message('info', '本店没有待学习的商品（未学习或学习失败为空）。')
            return
        view_identity = getattr(self, '_current_shop_identity', None)
        context = getattr(self, '_product_shop_context', None)
        shop_details = context[2] if context and context[:2] == (shop_id, view_identity) else None
        shop_name, platform = shop_details or ('', '')
        shop_label = (f"{_product_platform_label(platform)} · {shop_name}" if shop_name and platform
                      else shop_name or "当前店铺")
        if not _confirm_batch_product_learning(
            self,
            f'<p>{escape(shop_label)}<br>知识库店铺记录 ID：{shop_id}</p>'
            f'<p>将逐个学习本店商品列表中符合条件的 {len(items)} 件商品，包含当前筛选未显示的商品。'
            f'<br>未学习 {len(items) - retry_count} 件，学习失败待重试 {retry_count} 件。</p>'
            '<p>每件商品通常需要 1-3 分钟。点击停止后，当前商品处理完毕才会停止。</p><p>是否开始？</p>',
        ):
            return

        def scope_is_current():
            return (self._shop_view_epoch == shop_epoch and self.current_shop_id == shop_id
                    and getattr(self, '_current_shop_identity', None) == view_identity
                    and getattr(self, '_product_shop_context', None) == context
                    and not self._product_read_failed and self._product_cache_shop_id == shop_id
                    and self._product_cache is products and not self._learning_product_keys)

        changed_message = '店铺、商品列表或学习状态已变化，请重新核对后开始。'
        if not scope_is_current() or getattr(self, '_batch_learn_worker', None) is not None:
            self._show_message('warning', changed_message)
            return

        progress = QProgressDialog('准备开始…', '完成当前商品后停止', 0, len(items), self)
        progress.setWindowTitle('批量学习')
        progress.setMinimumDuration(0)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setAutoClose(False)
        progress.setAutoReset(False)

        worker = BatchLearnWorker(shop_id, items, self)
        self._batch_learn_worker = worker
        self._batch_learning_item = None
        item_names = {item['goods_id']: item['goods_name'] for item in items}
        task_id = f'learn-{uuid4().hex}'
        task = {
            'task_id': task_id, 'shop_db_id': shop_id, 'shop_name': shop_name,
            'platform': _product_platform_label(platform) if platform else '',
            'batch': True, 'status': 'running', 'current': 0, 'total': len(items),
            'success': 0, 'failed': 0, 'created_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
        self._active_learning_tasks[task_id] = task
        batch_result = None
        item_results = {}
        mismatched_items = False
        stop_requested = False

        def on_started(goods_id):
            nonlocal mismatched_items
            if self._batch_learn_worker is not worker:
                return
            if goods_id not in item_names or goods_id in item_results or self._batch_learning_item is not None:
                mismatched_items = True
                return
            self._batch_learning_item = (shop_id, goods_id)
            task.update(goods_id=str(goods_id), current_goods_name=item_names.get(goods_id, ''))
            progress.setLabelText(f'正在学习商品 {goods_id}（{task["current"] + 1}/{task["total"]}）')
            if self.current_shop_id == shop_id and self._shop_view_epoch == shop_epoch:
                self._render_product_table()

        def on_finished_item(goods_id, ok):
            nonlocal mismatched_items
            if self._batch_learn_worker is not worker:
                return
            if (goods_id in item_results or goods_id not in item_names
                    or self._batch_learning_item != (shop_id, goods_id) or type(ok) is not bool):
                mismatched_items = True
                return
            item_results[goods_id] = ok
            self._batch_learning_item = None
            task['current'] += 1
            task['success' if ok else 'failed'] += 1
            task.update(goods_id='', current_goods_name='')
            if task['current'] == task['total']:
                progress.setLabelText('商品处理结束，正在核对批次结果…')
            elif not stop_requested:
                progress.setLabelText(f'已处理 {task["current"]}/{task["total"]} 件，等待下一件商品…')
            progress.setValue(task['current'])
            if (self.current_shop_id == shop_id and self._shop_view_epoch == shop_epoch
                    and self._current_shop_identity == view_identity):
                self._refresh_product_table()

        def on_batch_result(total, done, success, failed, cancelled):
            nonlocal batch_result
            batch_result = total, done, success, failed, cancelled

        def on_finished():
            if self._batch_learn_worker is not worker:
                return
            self._batch_learn_worker = None
            self._batch_learning_item = None
            status, level = 'unverified', 'warning'
            verification_note = '请核对商品知识。'
            if batch_result is None:
                detail = '批量学习线程已退出，未收到任务结果。'
            else:
                total, done, success, failed, cancelled = batch_result
                counts = (task['total'], task['current'], task['success'], task['failed'])
                if (mismatched_items or (total, done, success, failed) != counts
                        or (done != total and not cancelled)):
                    detail = '批量学习的进度和结束记录不一致。'
                else:
                    sizes = getattr(worker, 'reported_knowledge_sizes', None)
                    reports = ({gid: size for gid, size in sizes.items() if item_results.get(gid)}
                               if isinstance(sizes, dict) else {})
                    verified = _count_verified_learning_writes(
                        getattr(self, 'knowledge_service', None), shop_id, view_identity, baselines, started_at, reports,
                    )
                    task.update(verified=verified, unverified=success - verified)
                    if cancelled:
                        status = 'cancelled'
                    elif failed:
                        status = 'failed'
                    elif verified == total:
                        status = 'succeeded'
                    level = 'warning' if failed else 'info'
                    detail = '批量学习已取消。' if cancelled else '批量学习已结束。'
                    if verified:
                        verification_note = f'本地已核对 {verified} 件，待核验 {success - verified} 件。'
            task.update(status=status, detail=detail if 'verified' in task else detail + verification_note,
                        goods_id='', current_goods_name='',
                        finished_at=time.strftime('%Y-%m-%d %H:%M:%S'))
            self._active_learning_tasks.pop(task_id)
            self._recent_learning_tasks.appendleft(task)
            progress.reset()
            progress.deleteLater()
            shop_label = shop_name or f'店铺 {shop_id}'
            self._show_message(level, f'{shop_label} · {detail}已处理 {task["current"]}/{task["total"]} 件，'
                               f'报告成功 {task["success"]} 件，失败 {task["failed"]} 件。{verification_note}')
            if self.current_shop_id == shop_id and self._shop_view_epoch == shop_epoch:
                self._refresh_product_table()

        def request_stop():
            nonlocal stop_requested
            if self._batch_learn_worker is not worker or stop_requested:
                return
            stop_requested = True
            task['detail'] = ('正在等待当前商品处理结束。' if self._batch_learning_item is not None
                              else '已请求停止，正在等待批次结果。')
            worker.cancel()

        worker.item_started.connect(on_started)
        worker.item_finished.connect(on_finished_item)
        worker.batch_finished.connect(on_batch_result)
        worker.finished.connect(on_finished)
        worker.finished.connect(worker.deleteLater)
        progress.canceled.connect(request_stop)
        progress.show()
        if not scope_is_current() or self._batch_learn_worker is not worker or stop_requested:
            if self._batch_learn_worker is worker:
                self._batch_learn_worker = None
                self._batch_learning_item = None
            self._active_learning_tasks.pop(task_id, None)
            progress.reset()
            progress.deleteLater()
            worker.deleteLater()
            self._show_message('info' if stop_requested else 'warning',
                               '已取消，批量学习尚未启动。' if stop_requested else changed_message)
            return
        started_at = datetime.now()
        try:
            worker.start()
        except RuntimeError:
            if not worker.isRunning():
                on_finished()
                worker.deleteLater()
            else:
                self._show_message('warning', f'店铺 {shop_id}：批量学习启动结果待核验，请查看任务进度。')

    def _on_product_entry_clicked(self):
        if getattr(self, '_product_entry_open', False):
            return
        shop_id = self.current_shop_id
        epoch = self._shop_view_epoch
        view_epoch = self._knowledge_view_epoch
        identity = self._current_shop_identity

        def current():
            return (not sip.isdeleted(self) and not self._knowledge_hidden
                    and self.current_shop_id == shop_id and self._current_shop_identity == identity
                    and self._shop_view_epoch == epoch and self._knowledge_view_epoch == view_epoch
                    and self.stacked_widget.currentWidget() is self.product_tab
                    and not getattr(self.window(), '_closing', False))

        if shop_id is None or identity is None:
            self._show_message('warning', '请先选择已核对的本店知识库。')
            return
        self._product_entry_open = True
        try:
            if not current():
                return
            verified = self._verified_shop_identity(shop_id)
            if not current():
                return
            if verified != identity:
                self._show_message('warning', '店铺身份待核对，请刷新后重新录入。')
                return
            details = self._shop_name_platform_map(shop_id=shop_id, identity=identity).get(shop_id)
            if not current():
                return
            if not details or not details[1]:
                self._show_message('warning', '无法核对店铺平台，请刷新后重试。')
                return
            shop_name, platform = details

            def save(entries):
                return record_product_entries(self.knowledge_service, shop_id, identity, platform, entries,
                                              current=current)

            dialog = ProductEntryDialog(f'{_product_platform_label(platform)} · {shop_name} · 官方店铺 {identity[1]}',
                                        save, self)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            counts = dialog.saved_counts
            dialog.deleteLater()
            if not accepted or counts is None or not current():
                return
            added, skipped = counts
            self._refresh_product_table()
            if not current():
                return
            message = f'已录入 {added} 件商品。'
            if skipped:
                message += f'已存在的 {skipped} 件保留原记录。'
            if self._product_read_failed:
                message += '商品列表读取失败，请重试读取。'
            self._show_message('success' if added else 'info', message)
        finally:
            self._product_entry_open = False

    def _on_sync_clicked(self):
        """点击同步按钮，弹出选择同步模式"""
        if self.current_shop_id is None:
            self._show_message("warning", "请先选择店铺")
            return

        target_shop_id = self.current_shop_id
        view_epoch = self._shop_view_epoch
        try:
            shop_identity = self._verified_shop_identity(target_shop_id)
        except Exception:
            shop_identity = None
        if sip.isdeleted(self):
            return
        if shop_identity is None:
            self._show_message("warning", "店铺身份无法确认，请刷新后重试。")
            return

        # 获取当前选中的店铺
        try:
            shop_to_sync = self._get_shop_by_id(target_shop_id)
        except Exception:
            if not sip.isdeleted(self):
                self._show_message("warning", "店铺或账号无法读取，本次未启动同步。")
            return
        if sip.isdeleted(self):
            return
        try:
            initial_valid = (shop_to_sync and self.current_shop_id == target_shop_id
                             and self._shop_view_epoch == view_epoch
                             and (shop_to_sync.channel_id, shop_to_sync.shop_id) == shop_identity
                             and self._verified_shop_identity(target_shop_id) == shop_identity
                             and not sip.isdeleted(self) and self.current_shop_id == target_shop_id
                             and self._shop_view_epoch == view_epoch)
        except Exception:
            initial_valid = False
        if not initial_valid:
            if not sip.isdeleted(self):
                self._show_message("error", "无法获取店铺信息，本次未启动同步。")
            return
        metadata = self._shop_name_platform_map(shop_id=target_shop_id, identity=shop_identity)
        _, platform_key = metadata.get(target_shop_id, ('', ''))
        if sip.isdeleted(self) or self.current_shop_id != target_shop_id or self._shop_view_epoch != view_epoch:
            return
        if not platform_key:
            self._show_message('warning', '无法核对店铺平台，请刷新店铺后重试。')
            return
        if platform_key != 'pinduoduo':
            self._show_message('warning', '当前商品同步仅支持拼多多店铺。')
            return
        account_binding = self._sync_account_binding(shop_to_sync)
        if sip.isdeleted(self):
            return
        if self.current_shop_id != target_shop_id or self._shop_view_epoch != view_epoch:
            self._show_message("warning", "店铺已变化，本次未启动同步。")
            return
        if account_binding is None:
            self._show_message("warning", "无法确定唯一的店铺同步账号，本次未启动同步。")
            return
        if account_binding == (None, None):
            self._show_message('warning', '店铺没有账号信息，请在店铺管理中核对登录。')
            return

        def choice_is_current():
            if (sip.isdeleted(self) or self.current_shop_id != target_shop_id
                    or self._shop_view_epoch != view_epoch):
                return False
            try:
                if self._verified_shop_identity(target_shop_id) != shop_identity:
                    return False
                current = self._get_shop_by_id(target_shop_id)
                if (current is None or getattr(current, 'id', None) != target_shop_id
                        or (getattr(current, 'channel_id', None), getattr(current, 'shop_id', None)) != shop_identity
                        or self._sync_account_binding(current) != account_binding
                        or self._sync_account_binding(shop_to_sync) != account_binding
                        or sip.isdeleted(self)):
                    return False
                metadata = self._shop_name_platform_map(shop_id=target_shop_id, identity=shop_identity)
                if sip.isdeleted(self) or metadata.get(target_shop_id, ('', ''))[1] != 'pinduoduo':
                    return False
                return (self.current_shop_id == target_shop_id and self._shop_view_epoch == view_epoch
                        and self._verified_shop_identity(target_shop_id) == shop_identity
                        and not sip.isdeleted(self) and self.current_shop_id == target_shop_id
                        and self._shop_view_epoch == view_epoch)
            except Exception:
                return False

        # 弹出选择同步模式对话框
        dialog = QDialog(self)
        dialog.setWindowTitle("选择同步模式")
        dialog.resize(350, 180)

        layout = QVBoxLayout(dialog)

        label = QLabel("即将同步产品知识，请核对店铺后选择同步模式：")
        label.setWordWrap(True)
        layout.addWidget(label)
        name_label = ProductElidedLabel(f"店铺：{shop_to_sync.shop_name}", dialog)
        name_label.setObjectName("sync-target-shop-name")
        layout.addWidget(name_label)
        identity_label = ProductElidedLabel(f"店铺标识：{shop_identity[1]} · 本地记录：{target_shop_id}", dialog)
        identity_label.setObjectName("sync-target-shop-id")
        layout.addWidget(identity_label)

        incremental_btn = PrimaryPushButton("增量同步（仅同步本地不存在的商品）")
        full_btn = PushButton("全量同步（同步所有商品，覆盖已提取知识）")
        full_btn.setAutoDefault(False)
        incremental_btn.setDefault(True)

        layout.addWidget(incremental_btn)
        layout.addWidget(full_btn)

        attempted = False

        def start_sync(is_full):
            nonlocal attempted
            if attempted:
                return
            attempted = True
            dialog.close()
            if not choice_is_current():
                if not sip.isdeleted(self):
                    self._show_message("warning", "店铺、平台或账号已变化，或无法核对；本次未启动同步。")
                return
            self._start_sync(shop_to_sync, is_full, choice_guard=choice_is_current)

        incremental_btn.clicked.connect(lambda: start_sync(False))
        full_btn.clicked.connect(lambda: start_sync(True))
        incremental_btn.setFocus()

        dialog.setLayout(layout)
        dialog.exec()

    def _get_shop_by_id(self, shop_id: int) -> Optional[Shop]:
        """根据ID获取店铺对象"""
        # 根据ID查询店铺对象，同时预加载关联的accounts，避免懒加载问题
        with self.knowledge_service.get_session() as session:
            from sqlalchemy import select
            from sqlalchemy.orm import joinedload
            stmt = select(Shop).where(Shop.id == shop_id).options(joinedload(Shop.accounts))
            return session.scalar(stmt)

    @staticmethod
    def _sync_account_binding(shop):
        """Resolve the account only when the store has an unambiguous binding."""
        try:
            accounts = shop.accounts
            if not accounts:
                return (None, None)
            if len(accounts) != 1:
                return None
            account, = accounts
            if not isinstance(account.user_id, str) or not account.user_id.strip():
                return None
            return (getattr(account, 'id', None), account.user_id)
        except Exception:
            return None

    def _start_sync(self, shop: Shop, is_full_sync: bool, *, choice_guard=None):
        if self._sync_starting:
            if not sip.isdeleted(self):
                self._show_message('warning', '商品同步仍在运行或状态待确认，请等待结束后再启动。')
            return
        self._sync_starting = True
        try:
            if self._sync_is_busy(ignore_starting=True) or getattr(self.window(), '_closing', False):
                if not sip.isdeleted(self):
                    self._show_message('warning', '商品同步仍在运行或状态待确认，请等待结束后再启动。')
                return
            return self._start_sync_impl(shop, is_full_sync, choice_guard=choice_guard)
        finally:
            self._sync_starting = False

    def _start_sync_impl(self, shop: Shop, is_full_sync: bool, *, choice_guard=None):
        """开始同步"""
        identity = (getattr(shop, 'channel_id', None), getattr(shop, 'shop_id', None))
        if ((choice_guard is not None and not choice_guard())
                or self._verified_shop_identity(getattr(shop, 'id', None)) != identity
                or (choice_guard is not None and not choice_guard())):
            if not sip.isdeleted(self):
                self._show_message("warning", "店铺身份已变化或无法确认，本次未启动同步。")
            return
        # 获取pdd shop_id和user_id
        pdd_shop_id = shop.shop_id
        # 同步任务当前按本地店铺记录启动。多账号店铺需要后台支持显式绑定后才能选择账号。
        if not shop.accounts:
            self._show_message("error", "店铺没有账号信息")
            return

        account_binding = self._sync_account_binding(shop)
        if account_binding is None:
            self._show_message("warning", "无法确定唯一的店铺同步账号，本次未启动同步。")
            return
        _, user_id = account_binding
        origin_name = getattr(shop, 'shop_name', None) or self._shop_cache.get(shop.id) or f'ID {shop.id}'

        def same_scope():
            try:
                if choice_guard is not None:
                    return choice_guard()
                return self._verified_shop_identity(shop.id) == identity
            except Exception:
                return False

        def original_binding_unchanged():
            try:
                current = self._get_shop_by_id(shop.id)
                return (current is not None and getattr(current, 'id', None) == shop.id
                        and (getattr(current, 'channel_id', None), getattr(current, 'shop_id', None)) == identity
                        and account_binding is not None
                        and self._sync_account_binding(current) == account_binding
                        and self._sync_account_binding(shop) == account_binding)
            except Exception:
                return False

        # 显示进度条
        self.progress_bar.setVisible(True)
        self.progress_label.setVisible(True)
        self.cancel_sync_btn.setText("取消")
        self.cancel_sync_btn.setEnabled(True)
        self.cancel_sync_btn.setVisible(True)
        self.sync_btn.setEnabled(False)

        # 创建工作线程
        previous_worker = getattr(self, '_sync_worker', None)
        worker = SyncWorker(
            shop_db_id=shop.id,
            pdd_shop_id=pdd_shop_id,
            user_id=user_id,
            is_full_sync=is_full_sync,
            product_sync=self.product_sync,
            parent=self,
        )
        if choice_guard is not None and (sip.isdeleted(self)
                                         or getattr(self, '_sync_worker', None) is not previous_worker):
            try:
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        self._sync_worker = worker
        self._sync_workers.add(worker)

        # A queued signal may arrive after another worker has taken ownership.
        # Checking again after calls that can re-enter Qt avoids letting the old
        # task update or unlock the new task's controls.
        finished = False

        def owns_worker():
            return not sip.isdeleted(self) and getattr(self, '_sync_worker', None) is worker

        def update_if_owned(action, *, active=False):
            if not owns_worker() or (active and finished):
                return False
            action()
            return owns_worker() and not (active and finished)

        # 连接信号
        def on_progress(current: int, total: int, success: int, current_name: str, phase: str):
            if finished or not owns_worker():
                return
            scope_current = same_scope()
            if finished or not owns_worker():
                return
            if not scope_current:
                update_if_owned(lambda: self.progress_label.setText("原店同步进行中，当前页面不刷新"), active=True)
                return
            if not update_if_owned(lambda: self.progress_bar.setMaximum(total), active=True):
                return
            if not update_if_owned(lambda: self.progress_bar.setValue(current), active=True):
                return
            if not same_scope() or finished or not owns_worker():
                return
            # 根据阶段显示不同的提示
            if phase == "fetching":
                update_if_owned(lambda: self.progress_label.setText(f"[1/2] 抓取商品列表: {current_name} ({current}/{total})"), active=True)
            elif phase == "saving_basic":
                if not update_if_owned(lambda: self.progress_label.setText(f"[2/2] 保存商品信息: {current_name} ({current}/{total}, 成功 {success})"), active=True):
                    return
                # 保存阶段定期刷新表格，让用户能看到新同步出来的商品。
                if (current == 1 or current % 10 == 0) and same_scope() and not finished and owns_worker():
                    self._refresh_product_table()
            elif phase == "extracting":
                if not update_if_owned(lambda: self.progress_label.setText(f"[3/3] 提取商品知识: {current_name} ({current}/{total}, 成功 {success})"), active=True):
                    return
                # 提取阶段也定期刷新，显示更新的知识
                if current % 5 == 0 and same_scope() and not finished and owns_worker():
                    self._refresh_product_table()
            else:
                update_if_owned(lambda: self.progress_label.setText(f"正在同步: {current_name} ({current}/{total}, 成功 {success})"), active=True)

        pending_result = None
        completed = False

        def on_finished(success: int, failed: int, cancelled: bool):
            nonlocal finished
            if finished or not owns_worker():
                return
            finished = True
            nonlocal pending_result
            pending_result = (success, failed, cancelled)
            try:
                thread_finished = worker.isFinished() is True
            except Exception:
                thread_finished = False
            if not thread_finished:
                update_if_owned(lambda: self.progress_label.setText('同步结果已返回，正在等待后台线程结束'))
                return
            complete()

        def complete():
            nonlocal completed
            if completed or pending_result is None or not owns_worker():
                return
            completed = True
            success, failed, cancelled = pending_result
            cancel_summary = "同步已取消，已处理商品可能保留"
            if success or failed:
                cancel_summary += f"（报告成功 {success}、失败 {failed}）"
            scope_current = same_scope()
            if not owns_worker():
                return
            for action in (lambda: self.progress_bar.setVisible(False),
                           lambda: self.progress_label.setVisible(False),
                           lambda: self.cancel_sync_btn.setVisible(False),
                           lambda: self.sync_btn.setEnabled(True)):
                if not update_if_owned(action):
                    return

            scope_current = scope_current and same_scope()
            if not owns_worker():
                return
            if not scope_current:
                binding_current = original_binding_unchanged()
                if not owns_worker():
                    return
                if not binding_current:
                    result = "同步结果待核对"
                elif cancelled:
                    result = cancel_summary
                elif success == 0 and failed == 0:
                    result = "同步结果待核对"
                else:
                    result = f"同步报告成功 {success}、失败 {failed}"
                self._show_message(
                    "warning", f"启动时所选店铺 «{origin_name}»：{result}；店铺或账号已变化，请重新核对商品知识。")
                return
            self._refresh_product_table()
            if not owns_worker() or not same_scope() or not owns_worker():
                return

            if cancelled:
                self._show_message("info", f"店铺 «{origin_name}» 的{cancel_summary}。")
            elif success == 0 and failed == 0:
                self._show_message("warning", f"店铺 «{origin_name}» 的同步结果待核对，请检查商品知识。")
            else:
                msg = f"店铺 «{origin_name}» 的同步已结束：报告成功 {success}、失败 {failed}，请核对商品知识。"
                self._show_message("warning" if failed else "info", msg)

        def on_thread_finished():
            self._sync_workers.discard(worker)
            if not owns_worker():
                return
            if pending_result is None:
                on_finished(0, 0, False)
            else:
                complete()

        worker.progress_updated.connect(on_progress)
        worker.sync_finished.connect(on_finished)
        worker.finished.connect(on_thread_finished)
        def discard_unstarted(message):
            # A nested callback may already own a different worker.
            try:
                self._sync_workers.discard(worker)
                worker.deleteLater()
            except RuntimeError:
                pass
            if not sip.isdeleted(self) and self._sync_worker is worker:
                del self._sync_worker
                self.progress_bar.setVisible(False)
                self.progress_label.setVisible(False)
                self.cancel_sync_btn.setVisible(False)
                self.sync_btn.setEnabled(True)
                self._show_message("warning", message)

        if choice_guard is not None and (not choice_guard() or self._sync_worker is not worker):
            discard_unstarted("店铺或账号已变化，或无法核对；本次未启动同步。")
            return
        try:
            worker.start()
        except RuntimeError:
            if not sip.isdeleted(self) and self._sync_worker is worker:
                if worker.isRunning() is False:
                    discard_unstarted("同步线程未启动，请重试。")
                else:
                    self._show_message("warning", "同步启动结果待核验，请查看任务进度。")

    def _on_cancel_sync(self):
        """取消同步"""
        worker = getattr(self, '_sync_worker', None)
        if worker is None or not worker.isRunning() or not self.cancel_sync_btn.isEnabled():
            return
        self.cancel_sync_btn.setEnabled(False)
        self.cancel_sync_btn.setText("正在停止…")
        try:
            self.product_sync.cancel()
        except Exception:
            if self._sync_worker is worker and not sip.isdeleted(self):
                self.cancel_sync_btn.setText("停止结果待核验")

    def _on_add_cs_clicked(self):
        """添加客服知识"""
        if self.current_shop_id is None:
            self._show_message("warning", "请先选择店铺")
            return

        shop_id = self.current_shop_id
        shop_identity = self._verified_shop_identity(shop_id)
        if shop_identity is None:
            self._show_message('warning', '店铺身份无法确认，请刷新店铺后重试。')
            return
        dialog = CsAddEditDialog(shop_id, None, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            snapshot = dialog.get_raw_snapshot()
            if self._verified_shop_identity(shop_id) != shop_identity:
                self._save_cs_draft(shop_id, None, "未提交", snapshot, shop_identity)
                self._show_message("warning", "店铺已变化，本次未添加案例，请重新选择店铺。")
                return
            try:
                self.knowledge_service.add_customer_service(
                    shop_id=shop_id,
                    title=data["title"],
                    content=data["content"],
                    tags=data["tags"],
                    enabled=data["enabled"],
                )
            except Exception:
                self._save_cs_draft(shop_id, None, "结果未确认", snapshot, shop_identity)
                self._case_write_uncertain(shop_id)
                return
            self._show_message("success", "添加成功")
            self._refresh_cs_table()

    def _on_batch_import_clicked(self):
        """批量导入客服知识"""
        if self.current_shop_id is None:
            self._show_message("warning", "请先选择店铺")
            return

        shop_id = self.current_shop_id
        shop_identity = self._verified_shop_identity(shop_id)
        if shop_identity is None:
            self._show_message("warning", "店铺身份无法确认，请刷新店铺后重试。")
            return
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "选择客服话术文件",
            "",
            "Excel 文件 (*.xls *.xlsx)",
        )
        if not filepath:
            return
        if self._verified_shop_identity(shop_id) != shop_identity:
            self._show_message("warning", "店铺已变化，本次未导入案例，请重新选择店铺。")
            return

        try:
            rows, parse_skipped = self._parse_excel(filepath)
        except Exception as e:
            self._show_message("error", f"文件读取失败: {e}")
            return

        if self._verified_shop_identity(shop_id) != shop_identity:
            self._show_message("warning", "店铺已变化，本次未导入案例，请重新选择店铺。")
            return

        try:
            success, import_skipped = self.knowledge_service.batch_import_customer_service(
                shop_id, rows
            )
        except Exception:
            self._case_write_uncertain(shop_id)
            return
        total_skipped = parse_skipped + import_skipped
        self._show_message("success", f"导入完成：成功 {success} 条，跳过 {total_skipped} 条")
        self._refresh_cs_table()

    def _parse_excel(self, filepath: str) -> tuple[list, int]:
        """解析 Excel 文件，返回 (有效行列表, 跳过行数)

        列顺序：0=一级分类, 1=二级分类, 2=话术标题, 3=话术内容
        """
        import pandas as pd

        df = pd.read_excel(filepath, header=0, dtype=str)
        df = df.fillna("")

        rows = []
        skipped = 0
        for _, row in df.iterrows():
            values = row.tolist()
            # 补齐不足4列的情况
            while len(values) < 4:
                values.append("")

            cat1 = str(values[0]).strip()
            cat2 = str(values[1]).strip()
            title = str(values[2]).strip()
            content = str(values[3]).strip()

            if not cat1 or not content:
                skipped += 1
                continue

            tags = f"{cat1},{cat2}" if cat2 else cat1
            rows.append({"title": title, "content": content, "tags": tags})

        return rows, skipped

    def _edit_selected_case(self):
        if not self.cs_table.isEnabled():
            return
        selected = self.cs_table.selectionModel().selectedRows(0)
        if len(selected) == 1:
            case_id = self._get_cs_id_from_row(selected[0].row())
            if case_id:
                self._queue_case_edit(self.current_shop_id, case_id, self._shop_view_epoch)

    def _on_edit_cs(self, row: int):
        """编辑客服知识"""
        cs_id = self._get_cs_id_from_row(row)
        return self._edit_cs_identity(self.current_shop_id, cs_id)

    def _case_write_uncertain(self, shop_id):
        # A write can raise after committing: never retry it automatically.
        if self.current_shop_id == shop_id:
            self.cs_hint_label.setText("操作结果未确认，请重试读取后核对案例。")
            self.cs_retry_btn.show()
        self._show_message("warning", "操作结果未确认，请核对案例后再操作，避免重复提交。")

    def _sync_cs_draft_button(self):
        count = sum(d["shop_id"] == self.current_shop_id and self._current_shop_identity is not None
                    and d['shop_identity'] == self._current_shop_identity for d in self._cs_drafts)
        self.cs_drafts_btn.setText(f"查看本店草稿 ({count})")
        for name in ('product_drafts_btn', 'scene_drafts_btn'):
            button = getattr(self, name, None)
            if button is not None:
                button.setText(f"查看草稿 ({count})")
                button.setVisible(count > 0)
        self._arrange_product_toolbar()

    def _arrange_product_filters(self):
        if not hasattr(self, '_product_filters'):
            return
        wide = self.width() >= 850
        if wide == self._product_filters_wide:
            return
        self._product_filters_wide = wide
        filters = self._product_filters
        if wide:
            filters.addWidget(self._product_content_label, 0, 4)
            filters.addWidget(self.product_content_filter, 0, 5)
            filters.addWidget(self.product_hint_label, 0, 6)
        else:
            filters.addWidget(self._product_content_label, 1, 0)
            filters.addWidget(self.product_content_filter, 1, 1)
            filters.addWidget(self.product_hint_label, 1, 2, 1, 2)

    def _arrange_product_pagination(self):
        if not hasattr(self, '_product_pagination'):
            return
        narrow = self.width() < 420
        if narrow == self._product_pagination_narrow:
            return
        self._product_pagination_narrow = narrow
        layout = self._product_pagination
        for widget in (self.product_page_label, self.product_previous_page_button, self.product_next_page_button):
            layout.removeWidget(widget)
        if narrow:
            layout.addWidget(self.product_page_label, 0, 0, 1, 2)
            layout.addWidget(self.product_previous_page_button, 1, 0)
            layout.addWidget(self.product_next_page_button, 1, 1)
        else:
            layout.addWidget(self.product_page_label, 0, 0)
            layout.addWidget(self.product_previous_page_button, 0, 1)
            layout.addWidget(self.product_next_page_button, 0, 2)
        layout.setColumnStretch(0, 1)

    def _arrange_product_toolbar(self):
        if not hasattr(self, '_product_toolbar'):
            return
        # Arrange only controls installed in the product toolbar.
        buttons = (self.sync_btn, self.product_entry_btn, self.clear_btn, self.product_retry_btn,
                   self.product_drafts_btn, self.task_progress_btn, self.product_catalog_btn)
        visible = [button for button in buttons if not button.isHidden()]
        required = sum(button.sizeHint().width() for button in visible)
        required += max(0, len(visible) - 1) * self._product_toolbar.horizontalSpacing()
        available = max(0, self.width() - 32)
        columns = max(1, len(visible))
        if required > available:
            spacing = self._product_toolbar.horizontalSpacing()
            widest = max(button.sizeHint().width() for button in visible)
            columns = max(1, (available + spacing) // (widest + spacing))
        state = (columns, tuple(visible))
        if state == self._product_toolbar_state:
            return
        self._product_toolbar_state = state
        for button in buttons:
            self._product_toolbar.removeWidget(button)
        for index, button in enumerate(visible):
            row, column = divmod(index, columns)
            self._product_toolbar.addWidget(button, row, column)

    def _save_cs_draft(self, shop_id, case_id, state, snapshot, shop_identity=None, draft_label=None):
        if shop_identity is None:
            shop_identity = self._verified_shop_identity(shop_id)
        self._cs_drafts.append({"shop_id": shop_id, "case_id": case_id,
                                "shop_identity": shop_identity, "state": state, "snapshot": snapshot,
                                "draft_label": draft_label})
        self._sync_cs_draft_button()

    def _save_product_scene_draft(self, shop_id, identity, product_id, goods_id, label, snapshot, state):
        if label == '商品编辑':
            title = snapshot['goods_name']
            content = snapshot['extracted_content']
        else:
            title = snapshot['section_title']
            content = (f"细分意图：\n{snapshot['sub_intent']}\n问法：\n{snapshot['aliases']}\n"
                       f"答案：\n{snapshot['answer']}\n优先级：{snapshot['priority']}")
        raw = {'title': title, 'content': content, 'tags': [], 'custom_tags': '',
               'enabled': snapshot.get('enabled', True)}
        self._save_cs_draft(shop_id, product_id, state, raw, identity,
                            f'{label} · 商品 {goods_id} · 记录 {product_id}')
        self._cs_drafts[-1]['editor_snapshot'] = dict(snapshot)

    def _invalidate_cs_draft_viewers(self):
        for viewer in list(self._cs_draft_viewers):
            if (viewer._draft_shop_id != self.current_shop_id or self._current_shop_identity is None
                    or viewer._draft_shop_identity != self._current_shop_identity):
                viewer.draft_preview.clear()
                viewer.copy_button.setEnabled(False)
                viewer.draft_list.clear()
                viewer.close()

    def _create_cs_drafts_dialog(self, shop_id):
        dialog = QDialog(self)
        dialog._draft_shop_id = shop_id
        identity = self._verified_shop_identity(shop_id)
        dialog._draft_shop_identity = identity
        dialog.setWindowTitle("本店知识草稿")
        dialog.resize(600, 480)
        layout = QVBoxLayout(dialog)
        notice = QLabel("仅保存在本次运行的内存中，关闭应用后丢失。结果未确认时请先核对对应知识，避免重复提交。")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        drafts = [draft for draft in self._cs_drafts if identity is not None
                  and draft["shop_id"] == shop_id and draft['shop_identity'] == identity]
        dialog.draft_list = QListWidget()
        for index, draft in enumerate(drafts, 1):
            case_label = draft.get('draft_label') or ("新增案例" if draft["case_id"] is None else f"编辑案例 {draft['case_id']}")
            dialog.draft_list.addItem(f"草稿 {index} · {case_label} · {draft['state']}")
        layout.addWidget(dialog.draft_list)
        dialog.draft_preview = QTextEdit()
        dialog.draft_preview.setReadOnly(True)
        layout.addWidget(dialog.draft_preview)
        dialog.copy_button = PushButton("复制当前草稿")
        dialog.copy_button.setEnabled(False)
        layout.addWidget(dialog.copy_button)
        self._cs_draft_viewers.add(dialog)
        dialog.finished.connect(lambda _result: self._cs_draft_viewers.discard(dialog))

        def select(index):
            if identity is None or self._verified_shop_identity(shop_id) != identity:
                dialog.draft_preview.clear()
                dialog.copy_button.setEnabled(False)
                dialog.close()
                return
            if index < 0 or index >= len(drafts):
                dialog.draft_preview.clear()
                dialog.copy_button.setEnabled(False)
                return
            draft = drafts[index]
            raw = draft["snapshot"]
            checks = "\n".join(f"{'已选' if checked else '未选'}：{tag}" for tag, checked in raw["tags"])
            dialog.draft_preview.setPlainText(
                f"店铺 ID：{shop_id}\n状态：{draft['state']}\n"
                f"标题：\n{raw['title']}\n正文：\n{raw['content']}\n"
                f"预设标签：\n{checks}\n自定义标签：\n{raw['custom_tags']}\n"
                f"启用：{'是' if raw['enabled'] else '否'}")
            dialog.copy_button.setEnabled(True)

        def copy_selected():
            if identity is None or self._verified_shop_identity(shop_id) != identity:
                dialog.draft_preview.clear()
                dialog.copy_button.setEnabled(False)
                dialog.close()
                self._show_message("warning", "店铺已变化，请切回草稿所属店铺后查看。")
                return
            if dialog.draft_list.currentRow() >= 0:
                QApplication.clipboard().setText(dialog.draft_preview.toPlainText())

        dialog.draft_list.currentRowChanged.connect(select)
        dialog.copy_button.clicked.connect(copy_selected)
        if drafts:
            dialog.draft_list.setCurrentRow(0)
        return dialog

    def _show_cs_drafts(self):
        if self._verified_shop_identity(self.current_shop_id) is None:
            self._show_message("warning", "店铺身份无法确认，请刷新店铺后查看草稿。")
            return
        dialog = self._create_cs_drafts_dialog(self.current_shop_id)
        try:
            dialog.exec()
        finally:
            self._cs_draft_viewers.discard(dialog)
            dialog.deleteLater()

    def _case_for_identity(self, shop_id, cs_id):
        if shop_id is None or self.current_shop_id != shop_id or not cs_id:
            self._show_message("warning", "店铺或案例已变化，请刷新后重试。")
            return None
        try:
            cs = self.knowledge_service.get_customer_service_by_id(cs_id)
        except Exception:
            self._show_message("error", "案例读取失败，请重试；本次未修改。")
            return None
        if self.current_shop_id != shop_id or not cs or cs.id != cs_id or cs.shop_id != shop_id:
            self._show_message("warning", "案例不存在或不属于当前店铺，请刷新后重试。")
            return None
        return cs

    def _queue_case_edit(self, shop_id, cs_id, epoch):
        # A modal editor can run a nested event loop in which filtering deletes
        # its table row. Start after the button's native click handler returns.
        if getattr(self, '_case_edit_pending', False):
            return
        self._case_edit_pending = True
        view_epoch = self._knowledge_view_epoch
        read_generation = self._cs_read_generation
        def open_editor():
            try:
                if (not sip.isdeleted(self) and not self._knowledge_hidden
                        and self._knowledge_view_epoch == view_epoch
                        and self._cs_read_generation == read_generation
                        and not self._cs_search_dirty and not self._cs_search_timer.isActive()
                        and self.cs_table.isEnabled()
                        and self.stacked_widget.currentWidget() is self.cs_tab):
                    self._edit_cs_identity(shop_id, cs_id, expected_epoch=epoch)
            finally:
                if not sip.isdeleted(self):
                    self._case_edit_pending = False
        QTimer.singleShot(0, open_editor)

    def _edit_cs_identity(self, shop_id, cs_id, expected_epoch=None):
        epoch = self._shop_view_epoch
        if expected_epoch is not None and expected_epoch != epoch:
            self._show_message('warning', '店铺或案例已变化，请刷新后重试。')
            return
        shop_identity = self._verified_shop_identity(shop_id)
        if shop_identity is None:
            self._show_message('warning', '店铺身份无法确认，请刷新店铺后重试。')
            return
        cs = self._case_for_identity(shop_id, cs_id)
        if cs is None:
            return
        if self._shop_view_epoch != epoch or self._verified_shop_identity(shop_id) != shop_identity or self._shop_view_epoch != epoch:
            self._show_message('warning', '店铺身份已变化，请刷新后重试。')
            return
        original = _edit_fields(cs, _CASE_EDIT_FIELDS)
        dialog = CsAddEditDialog(cs.shop_id, cs, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            data = dialog.get_data()
            snapshot = dialog.get_raw_snapshot()
            current = self._case_for_identity(shop_id, cs_id)
            if (self._shop_view_epoch != epoch or self._verified_shop_identity(shop_id) != shop_identity
                    or current is None or original is None or _edit_fields(current, _CASE_EDIT_FIELDS) != original
                    or self._verified_shop_identity(shop_id) != shop_identity or self._shop_view_epoch != epoch):
                self._save_cs_draft(shop_id, cs_id, "未提交", snapshot, shop_identity)
                self._show_message('warning', '店铺、案例内容或状态已变化，或读取失败；草稿已保留，请重新核对。')
                return
            try:
                updated = self.knowledge_service.update_customer_service(
                    cs_id,
                    title=data["title"],
                    content=data["content"],
                    tags=data["tags"],
                    enabled=data["enabled"],
                )
            except Exception:
                self._save_cs_draft(shop_id, cs_id, "结果未确认", snapshot, shop_identity)
                self._case_write_uncertain(shop_id)
                return
            if updated:
                self._show_message("success", "更新成功")
                self._refresh_cs_table()
            else:
                self._save_cs_draft(shop_id, cs_id, "结果未确认", snapshot, shop_identity)
                self._show_message("warning", "案例未更新，可能已发生变化，请重新核对。")
                self._refresh_cs_table()

    def _on_toggle_cs(self, row: int):
        """一键停用/启用一条案例（停用比删除安全，可随时恢复）。"""
        cs_id = self._get_cs_id_from_row(row)
        return self._toggle_cs_identity(self.current_shop_id, cs_id)

    def _toggle_cs_identity(self, shop_id, cs_id, expected_enabled=None, expected_epoch=None):
        epoch = self._shop_view_epoch
        if expected_epoch is not None and expected_epoch != epoch:
            self._show_message("warning", "店铺或案例已变化，请刷新后重试。")
            return
        shop_identity = self._verified_shop_identity(shop_id)
        if shop_identity is None:
            self._show_message("warning", "店铺身份无法确认，请刷新店铺后重试。")
            return
        cs = self._case_for_identity(shop_id, cs_id)
        if cs is None:
            return
        if self._shop_view_epoch != epoch or self._verified_shop_identity(shop_id) != shop_identity or self._shop_view_epoch != epoch:
            self._show_message("warning", "店铺身份已变化，请刷新后重试。")
            return
        if type(cs.enabled) is not bool:
            self._show_message("warning", "案例状态待核验，请刷新后再操作。")
            return
        if expected_enabled is not None and cs.enabled != expected_enabled:
            self._show_message("warning", "案例状态已变化，请核对后重新操作。")
            self._refresh_cs_table()
            return
        target = not cs.enabled
        try:
            updated = self.knowledge_service.update_customer_service(cs_id, enabled=target)
        except Exception:
            self._case_write_uncertain(shop_id)
            return
        if updated:
            self._show_message("success", "已启用" if target else "已停用")
            self._refresh_cs_table()
        else:
            self._show_message("error", "操作失败")

    def _on_delete_cs(self, row: int):
        """删除客服知识"""
        cs_id = self._get_cs_id_from_row(row)
        return self._delete_cs_identity(self.current_shop_id, cs_id)

    def _delete_cs_identity(self, shop_id, cs_id, expected_epoch=None):
        epoch = self._shop_view_epoch
        if expected_epoch is not None and expected_epoch != epoch:
            self._show_message('warning', '店铺或案例已变化，请刷新后重试。')
            return
        shop_identity = self._verified_shop_identity(shop_id)
        if shop_identity is None:
            self._show_message("warning", "店铺身份无法确认，请刷新店铺后重试。")
            return
        cs = self._case_for_identity(shop_id, cs_id)
        if cs is None:
            return
        if self._shop_view_epoch != epoch or self._verified_shop_identity(shop_id) != shop_identity or self._shop_view_epoch != epoch:
            self._show_message("warning", "店铺身份已变化，请刷新后重试。")
            return
        original = _edit_fields(cs, _CASE_DELETE_FIELDS)
        if original is None or self._shop_view_epoch != epoch:
            self._show_message("warning", "案例内容无法确认，请刷新后重试。")
            return

        confirm = QMessageBox.question(
            self, "确认删除",
            f"<p>确定要删除客服知识 «{escape(str(cs.title))}» 吗？</p>"
            f"<p>案例 ID：{cs_id}</p>"
            "<p>删除后无法恢复。如需暂时停止使用，可取消并选择「停用」。</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            current = self._case_for_identity(shop_id, cs_id)
            if (self._verified_shop_identity(shop_id) != shop_identity
                    or current is None or self._shop_view_epoch != epoch
                    or self._verified_shop_identity(shop_id) != shop_identity or self._shop_view_epoch != epoch
                    or _edit_fields(current, _CASE_DELETE_FIELDS) != original or self._shop_view_epoch != epoch):
                self._show_message("warning", "店铺或案例已变化，请重新核对；本次未删除。")
                return
            try:
                success = self.knowledge_service.delete_customer_service(cs_id)
            except Exception:
                self._case_write_uncertain(shop_id)
                return
            if success:
                self._show_message("success", "删除成功")
                self._refresh_cs_table()
            else:
                self._show_message("error", "删除失败")

    def _get_cs_id_from_row(self, row: int) -> int:
        """Use the rendered record ID, since case titles can be duplicated."""
        item = self.cs_table.item(row, 0)
        stored = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return stored if type(stored) is int and stored > 0 else 0

    def _on_tag_filter_changed(self, index: int):
        """标签筛选变化"""
        self._refresh_cs_table()

    def _forget_case_read_notice(self, token):
        notice = self._case_read_notice
        if notice is not None and notice[1] is token:
            self._case_read_notice = None

    def _close_case_read_notice(self):
        notice, self._case_read_notice = self._case_read_notice, None
        if notice is not None:
            try:
                notice[2].close()
            except RuntimeError:
                # A Qt-owned notification may already have been destroyed.
                pass

    def _show_message(self, level: str, content: str):
        """显示消息条"""
        is_case_read_error = level == 'error' and content == '案例读取失败，请刷新后重试'
        if is_case_read_error:
            key = (self.current_shop_id, self._current_shop_identity)
            if self._case_read_notice is not None and self._case_read_notice[0] == key:
                return
            self._close_case_read_notice()
        method = getattr(InfoBar, level)
        notice = method(
            title="",
            content=content,
            orient=Qt.Orientation.Horizontal,
            position=InfoBarPosition.TOP,
            parent=self,
        )
        if is_case_read_error and isinstance(notice, InfoBar):
            token = object()
            self._case_read_notice = (key, token, notice)
            notice.closedSignal.connect(lambda: self._forget_case_read_notice(token))
            notice.destroyed.connect(lambda _obj=None: self._forget_case_read_notice(token))

    def _arrange_case_columns(self):
        if not hasattr(self, 'cs_table') or self.cs_table.columnCount() != 6:
            return
        header = self.cs_table.horizontalHeader()
        compact = self.width() < 620
        if getattr(self, '_case_columns_compact', None) == compact:
            return
        self._case_columns_compact = compact
        header.moveSection(header.visualIndex(5), 2 if compact else 5)
        self.cs_table.setColumnWidth(0, 105 if compact else 160)
        self.cs_table.setColumnWidth(5, 180 if compact else 240)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed if compact else QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed if compact
                                    else QHeaderView.ResizeMode.ResizeToContents)
        if compact:
            self.cs_table.setColumnWidth(1, 130)
            self.cs_table.setColumnWidth(2, 100)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_case_columns()
        if hasattr(self, 'scene_product_table'):
            compact = event.size().width() < 620
            if compact != getattr(self, '_scene_columns_compact', False):
                self._scene_columns_compact = compact
                table = self.scene_product_table
                header = table.horizontalHeader()
                header.setMinimumSectionSize(40 if compact else -1)
                for column, width in ((0, 76), (2, 56)):
                    header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed if compact
                                                else QHeaderView.ResizeMode.ResizeToContents)
                    if compact:
                        table.setColumnWidth(column, width)
                for column in (3, 4, 5):
                    table.setColumnWidth(column, 64 if compact else 90)
        if hasattr(self, '_base_rules_toolbar'):
            narrow = event.size().width() < 500
            self._base_rules_toolbar.setDirection(QBoxLayout.Direction.TopToBottom if narrow
                                                  else QBoxLayout.Direction.LeftToRight)
            self._base_rules_toolbar.setStretch(0, 0 if narrow else 1)
        self._arrange_product_filters()
        self._arrange_product_pagination()
        self._arrange_product_table()
        self._arrange_product_toolbar()
        if hasattr(self, '_cs_filter_separate'):
            separate = event.size().width() < 400
            if separate != self._cs_filter_separate:
                self._cs_filter_separate = separate
                if separate:
                    self._cs_filter_layout.insertWidget(0, self.tag_label)
                    self._cs_filter_layout.insertWidget(1, self.tag_combo)
                else:
                    self._cs_toolbar.addWidget(self.tag_label)
                    self._cs_toolbar.addWidget(self.tag_combo)
                self._cs_filter_row.setVisible(separate)

    def _suspend_search_timers(self):
        # Invalidate reads that reenter the event loop while a view changes.
        self._knowledge_view_epoch += 1
        if self._cs_refresh_depth:
            self._cs_search_dirty = True
        if self._product_scene_depth['product']:
            self._product_read_dirty = True
        if self._product_scene_depth['scene']:
            self._scene_read_dirty = True
        # Keep the entered query, but do not update an inactive or hidden page.
        for name, attr in (('_product_search_timer', '_product_search_dirty'),
                           ('_cs_search_timer', '_cs_search_dirty'),
                           ('_scene_search_timer', '_scene_search_dirty')):
            timer = getattr(self, name, None)
            if timer is not None and timer.isActive():
                timer.stop()
                setattr(self, attr, True)

    def _scene_search_changed(self, _text):
        self._scene_search_dirty = True
        self.scene_product_table.setEnabled(False)
        if not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.scene_tab:
            self._scene_search_timer.start()

    def _finish_scene_search(self):
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.scene_tab:
            self._scene_search_dirty = True
            return
        self._refresh_scene_products()

    def _finish_pending_scene_search(self):
        if self._scene_search_timer.isActive():
            self._scene_search_timer.stop()
            self._finish_scene_search()

    def _cs_search_changed(self, _text):
        self._cs_search_dirty = True
        # A visible row belongs to the previous search until this query has
        # been read. Prevent stale edit/enable/delete actions during debounce.
        self.cs_table.setEnabled(False)
        if not self._knowledge_hidden and self.stacked_widget.currentWidget() is self.cs_tab:
            self.cs_hint_label.setText("正在筛选案例…")
            self._cs_search_timer.start()

    def _finish_cs_search(self):
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.cs_tab:
            self._cs_search_dirty = True
            return
        if self._cs_tag_popup_pending and self._case_tag_menu_visible():
            self._cs_search_timer.start()
            return
        self._refresh_cs_table()

    def _case_tag_menu_visible(self):
        try:
            menu = self.tag_combo.dropMenu
            return menu is not None and menu.isVisible()
        except RuntimeError:
            return False

    def _on_case_tag_menu_closed(self):
        if self._cs_tag_popup_pending:
            QTimer.singleShot(0, self._flush_case_tag_menu_refresh)

    def _flush_case_tag_menu_refresh(self):
        if self._cs_tag_popup_pending:
            self._finish_cs_search()

    def _finish_product_search(self):
        if self._knowledge_hidden or self.stacked_widget.currentWidget() is not self.product_tab:
            self._product_search_dirty = True
            return
        if self._product_read_dirty and not self._product_read_failed:
            self._refresh_product_table()
            return
        self._product_search_dirty = False
        self._render_product_table()

    def hideEvent(self, event):
        self._knowledge_hidden = True
        self._suspend_search_timers()
        super().hideEvent(event)

    def showEvent(self, event):
        """显示时刷新"""
        super().showEvent(event)
        self._thumbnail_closed = False
        # 刷新店铺列表，可能有新增
        self._knowledge_hidden = False
        self._load_shops()
        current = self.stacked_widget.currentWidget()
        if current is self.cs_tab and self._cs_search_dirty and self.cs_retry_btn.isHidden():
            self._refresh_cs_table()
        elif current is self.product_tab and self._product_read_dirty and not self._product_read_failed:
            self._refresh_product_table()
        elif current is self.product_tab and self._product_search_dirty and not self._product_read_failed:
            self._finish_product_search()
        elif current is self.scene_tab and (self._scene_read_dirty or self._scene_search_dirty):
            self._refresh_scene_products()
        self._schedule_product_thumbnails()


class ContentImportTab(QFrame):
    """Preview a source file and manage customer-service cases for its shop."""

    cases_changed = pyqtSignal(object)
    _FILE_FILTER = "文本或表格 (*.txt *.csv *.tsv *.log *.md);;所有文件 (*.*)"

    def __init__(self, parent=None, *, knowledge_service=None):
        super().__init__(parent=parent)
        self.logger = get_logger("ContentImportUI")
        self.knowledge_service = (container.get(KnowledgeService)
                                  if knowledge_service is None else knowledge_service)
        self._preview = None
        self._import_results = {}
        self._preview_generation = 0
        self._shop_identities = {}
        self._shop_load_error = False
        self._case_scope = None
        self._case_load_generation = 0
        self._shop_load_generation = 0
        self._setup_ui()

    # ---------- 布局 ----------
    def _setup_ui(self):
        main = QVBoxLayout(self)
        main.setContentsMargins(4, 8, 4, 0)
        main.setSpacing(12)

        title = StrongBodyLabel("内容导入")
        main.addWidget(title)
        desc = CaptionLabel("从聊天记录或问答文件提取内容。确认店铺和预览后，写入该店案例库。")
        desc.setWordWrap(True)
        main.addWidget(desc)

        toolbar = QGridLayout()
        toolbar.setSpacing(8)
        toolbar.setColumnStretch(3, 1)
        target_label = QLabel("目标店铺")
        toolbar.addWidget(target_label, 0, 0)
        self.shop_combo = ComboBox()
        self.shop_combo.setAccessibleName("导入目标店铺")
        target_label.setBuddy(self.shop_combo)
        self.shop_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.shop_combo.setMaximumWidth(420)
        self.shop_combo.setEnabled(False)
        self.shop_combo.currentIndexChanged.connect(self.on_shop_changed)
        toolbar.addWidget(self.shop_combo, 0, 1, 1, 3)
        self.pick_btn = PushButton("选择文件")
        self.pick_btn.setEnabled(False)
        self.pick_btn.clicked.connect(self.choose_file)
        toolbar.addWidget(self.pick_btn, 1, 0)
        self.import_btn = PrimaryPushButton("写入知识库")
        self.import_btn.setToolTip("确认目标店铺与预览后，写入该店案例库。")
        self.import_btn.setAccessibleDescription(self.import_btn.toolTip())
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self.do_import)
        toolbar.addWidget(self.import_btn, 1, 1)
        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.setToolTip("重新读取店铺和案例")
        self.refresh_btn.clicked.connect(self.load_shops)
        toolbar.addWidget(self.refresh_btn, 1, 2)
        main.addLayout(toolbar)

        self.status = CaptionLabel("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        main.addWidget(self.status)

        self.preview_table = TableWidget()
        self.preview_table.setAccessibleName("待导入案例预览")
        self.preview_table.setColumnCount(2)
        self.preview_table.setRowCount(0)
        self.preview_table.verticalHeader().hide()
        self.preview_table.verticalHeader().setDefaultSectionSize(26)
        self.preview_table.horizontalHeader().setFixedHeight(30)
        self.preview_table.setMinimumHeight(62)
        self.preview_table.setHorizontalHeaderLabels(["提取的问句", "对应回答"])
        self.preview_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.preview_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.preview_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.preview_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        main.addWidget(self.preview_table, 2)

        case_bar = QHBoxLayout()
        case_bar.addWidget(QLabel("已入库案例"))
        self.toggle_btn = PushButton("停用")
        self.toggle_btn.setEnabled(False)
        self.toggle_btn.clicked.connect(self.toggle_selected_case)
        case_bar.addWidget(self.toggle_btn)
        self.delete_btn = PushButton("删除")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self.delete_selected_case)
        case_bar.addWidget(self.delete_btn)
        case_bar.addStretch(1)
        main.addLayout(case_bar)
        self.case_count = CaptionLabel("")
        self.case_count.setWordWrap(True)
        main.addWidget(self.case_count)

        self.case_table = TableWidget()
        self.case_table.setColumnCount(3)
        self.case_table.setRowCount(0)
        self.case_table.verticalHeader().hide()
        self.case_table.setHorizontalHeaderLabels(["标题", "内容", "状态"])
        self.case_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.case_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.case_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.case_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.case_table.setColumnWidth(0, 130)
        self.case_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.case_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.case_table.itemSelectionChanged.connect(self._sync_case_actions)
        main.addWidget(self.case_table, 3)

    # ---------- 店铺 ----------
    def load_shops(self, *, preferred_scope=None) -> bool:
        self._shop_load_generation += 1
        generation = self._shop_load_generation
        try:
            shops = self.knowledge_service.get_all_shops()
            identities = KnowledgeUI._identity_map(shops)
        except Exception as exc:
            if generation != self._shop_load_generation:
                return False
            self._shop_load_error = True
            self.logger.warning(f"读取导入店铺失败: {type(exc).__name__}")
            self.shop_combo.setEnabled(False)
            self.pick_btn.setEnabled(False)
            self.import_btn.setEnabled(False)
            self.case_table.setEnabled(False)
            self._sync_case_actions()
            self.status.setText("店铺列表读取失败，请点「刷新」重试。")
            return False

        if generation != self._shop_load_generation:
            return False
        previous = self._shop_scope()
        awaiting_selection = self.shop_combo.count() > 0 and self.shop_combo.currentIndex() < 0
        self._shop_identities = identities
        self._shop_load_error = False
        options = [
            shop
            for shop in shops
            if type(shop.id) is int and shop.id > 0 and identities.get(shop.id) is not None
        ]
        with QSignalBlocker(self.shop_combo):
            self.shop_combo.clear()
            for shop, label in zip(options, _knowledge_shop_labels(options)):
                self.shop_combo.addItem(label, userData=shop.id)
            desired = previous if previous is not None else preferred_scope
            if awaiting_selection:
                self.shop_combo.setCurrentIndex(-1)
            elif desired is not None and desired[1] is not None and identities.get(desired[0]) == desired[1]:
                self.shop_combo.setCurrentIndex(self.shop_combo.findData(desired[0]))
            elif desired is not None and desired[1] is not None:
                self.shop_combo.setCurrentIndex(-1)

        scope = self._shop_scope()
        self.shop_combo.setEnabled(bool(options))
        self.pick_btn.setEnabled(scope is not None)
        self._update_shop_description()
        if scope != previous or scope is None:
            self._clear_preview()
        if scope is None and options:
            self.status.setText("请重新选择导入店铺和文件。")
        elif scope is None:
            self.status.setText("暂无身份可核对的店铺，请检查店铺管理。")
        elif previous is not None and scope != previous:
            self.status.setText("店铺范围已变化，请核对店铺并重新选择文件。")
        elif self._preview is not None:
            self.import_btn.setEnabled(True)
            self._show_preview_result(self._preview[1])
        else:
            self._show_idle_import_status()
        self.load_cases()
        return True

    def current_shop_db_id(self):
        value = self.shop_combo.currentData()
        return value if type(value) is int and value > 0 else None

    def _shop_scope(self):
        shop_id = self.current_shop_db_id()
        identity = self._shop_identities.get(shop_id)
        return (shop_id, identity) if identity is not None else None

    def _shop_is_current(self, scope):
        if scope is None or self._shop_load_error or self._shop_scope() != scope:
            return False
        try:
            identities = KnowledgeUI._identity_map(self.knowledge_service.get_all_shops())
        except Exception:
            return False
        return self._shop_scope() == scope and identities.get(scope[0]) == scope[1]

    def _clear_preview(self):
        self._preview_generation += 1
        self._preview = None
        self.preview_table.setRowCount(0)
        self.import_btn.setEnabled(False)

    def _update_shop_description(self):
        label = self.shop_combo.currentText()
        self.shop_combo.setToolTip(_literal_product_tooltip(label) if label else "")
        self.shop_combo.setAccessibleDescription(label)

    def on_shop_changed(self):
        self._clear_preview()
        self.pick_btn.setEnabled(not self._shop_load_error and self._shop_scope() is not None)
        self._update_shop_description()
        self._show_idle_import_status()
        self.load_cases()

    def _show_idle_import_status(self):
        scope = self._shop_scope()
        self.status.setText(self._import_results.get(scope, "请选择文件，提取的问答会显示在下方。")
                            if scope is not None and not self._shop_load_error else "")

    def _record_import_result(self, scope, generation, message):
        self._import_results[scope] = message
        if self._preview_generation == generation and self._shop_scope() == scope:
            self.status.setText(message)

    # ---------- 导入 ----------
    def choose_file(self):
        from core.content_import import _parse_file
        scope = self._shop_scope()
        if self._shop_load_error or scope is None:
            return
        generation = self._preview_generation
        path, _ = QFileDialog.getOpenFileName(self, "选择聊天记录或问答文件", "", self._FILE_FILTER)
        if not path or generation != self._preview_generation or self._shop_scope() != scope:
            return
        self._clear_preview()
        generation = self._preview_generation
        try:
            parsed = _parse_file(path)
        except Exception as exc:
            self.logger.warning(f"解析导入文件失败: {type(exc).__name__}")
            if generation == self._preview_generation:
                detail = str(exc) if isinstance(exc, ValueError) else "请检查文件是否存在且可读。"
                self.status.setText(f"文件解析失败。{detail}")
            return
        if generation != self._preview_generation:
            return
        current = self._shop_is_current(scope)
        if generation != self._preview_generation:
            return
        if not current:
            self.status.setText("店铺身份无法确认，请刷新店铺后重新选择文件。")
            return
        rows = parsed.pairs[:200]
        self.preview_table.setRowCount(len(rows))
        for row, pair in enumerate(rows):
            for column, field in enumerate(("title", "content")):
                text = str(pair[field])
                item = QTableWidgetItem(text.replace("\n", " ")[:200])
                item.setToolTip(_literal_product_tooltip(text))
                item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
                self.preview_table.setItem(row, column, item)
        if parsed.pairs:
            self._preview = (scope, parsed)
        self.import_btn.setEnabled(bool(parsed.pairs))
        self._show_preview_result(parsed)

    def _show_preview_result(self, parsed):
        rejected = sum(parsed.rejected.values())
        self.status.setText(
            f"{parsed.source} · 提取 {len(parsed.pairs)} 组问答"
            + (f"，解析时排除 {rejected} 条" if rejected else "")
            + ("（预览前 200 组）" if len(parsed.pairs) > 200 else "")
            + (f"。将全部问答写入「{self.shop_combo.currentText()}」的案例库。"
               if parsed.pairs else "。请检查文件格式和内容。"))

    def do_import(self):
        preview = self._preview
        if preview is None or self._shop_load_error:
            return
        scope, parsed = preview
        current = self._shop_is_current(scope)
        if preview is not self._preview:
            return
        if not current:
            self._clear_preview()
            self.status.setText("店铺身份已变化或无法确认，请刷新店铺后重新选择文件。")
            return
        # Consume the approved preview before invoking the existing batch writer.
        # The file on disk can change after the user reviews it.
        self._preview = None
        self.import_btn.setEnabled(False)
        generation = self._preview_generation
        target_label = self.shop_combo.currentText()
        try:
            success, skipped = self.knowledge_service.batch_import_customer_service(
                scope[0], [dict(pair) for pair in parsed.pairs])
        except Exception as exc:
            self.logger.warning(f"导入写入结果待核验: {type(exc).__name__}")
            self._record_import_result(
                scope, generation,
                f"{parsed.source} · 「{target_label}」的 {len(parsed.pairs)} 组问答导入结果待核验，请刷新并核对下方已入库案例。",
            )
            return
        self._record_import_result(
            scope, generation,
            f"{parsed.source} · 「{target_label}」 · 提取 {len(parsed.pairs)} 组，写入 {success} 条，跳过 {skipped} 条。",
        )
        if success:
            self.cases_changed.emit(scope)
        if self._shop_scope() == scope:
            self.load_cases()

    # ---------- 案例管理 ----------
    def load_cases(self):
        self._case_load_generation += 1
        generation = self._case_load_generation
        scope = self._shop_scope()
        selected_id = self._selected_case_id()
        scroll = self.case_table.verticalScrollBar()
        scroll_position = scroll.value() if self._case_scope == scope else 0
        self._case_scope = None
        self.case_count.clear()
        self.case_table.setRowCount(0)
        self.case_table.setEnabled(False)
        self._sync_case_actions()
        if scope is None or self._shop_load_error:
            self.case_count.setText("核对店铺后可查看已入库案例。")
            return
        try:
            cases = self.knowledge_service.list_customer_service_with_disabled(scope[0])
        except Exception as exc:
            self.logger.warning(f"读取导入页案例失败: {type(exc).__name__}")
            if self._case_load_generation == generation and self._shop_scope() == scope:
                self.case_count.setText("案例读取失败，请点击「刷新」重试。")
            return
        if self._case_load_generation != generation or self._shop_scope() != scope:
            return
        self._case_scope = scope
        self.case_table.setEnabled(True)
        selected_row = None
        for case in cases[:CS_TABLE_ROW_LIMIT]:
            row = self.case_table.rowCount()
            self.case_table.insertRow(row)
            title_item = QTableWidgetItem(case.title or "")
            title_item.setData(Qt.ItemDataRole.UserRole, case.id)
            self.case_table.setItem(row, 0, title_item)
            content = str(case.content or "").replace("\n", " ")
            self.case_table.setItem(row, 1, QTableWidgetItem(content[:200]))
            state = ("启用" if case.enabled is True else "已停用" if case.enabled is False else "待核验")
            status_item = QTableWidgetItem(state)
            status_item.setData(Qt.ItemDataRole.UserRole, case.enabled)
            self.case_table.setItem(row, 2, status_item)
            if selected_id is not None and case.id == selected_id:
                selected_row = row
        if selected_row is not None:
            self.case_table.selectRow(selected_row)
        scroll.setValue(scroll_position)
        enabled = sum(1 for c in cases if c.enabled is True)
        unverified = sum(1 for c in cases if type(c.enabled) is not bool)
        pending = f"，待核验 {unverified}" if unverified else ""
        limit = f"，显示前 {CS_TABLE_ROW_LIMIT} 条" if len(cases) > CS_TABLE_ROW_LIMIT else ""
        self.case_count.setText(
            f"共 {len(cases)} 条（启用 {enabled}{pending}）{limit}" if cases
            else "本店暂无已入库案例。"
        )
        self._sync_case_actions()

    def _selected_case_id(self):
        row = self.case_table.currentRow()
        if (row < 0 or self._shop_load_error or self._case_scope is None
                or self._case_scope != self._shop_scope()):
            return None
        item = self.case_table.item(row, 0)
        case_id = item.data(Qt.ItemDataRole.UserRole) if item is not None and item.isSelected() else None
        return case_id if type(case_id) is int and case_id > 0 else None

    def _sync_case_actions(self):
        case_id = self._selected_case_id()
        status = self.case_table.item(self.case_table.currentRow(), 2) if case_id is not None else None
        enabled = status.data(Qt.ItemDataRole.UserRole) if status is not None else None
        self.toggle_btn.setText("启用" if enabled is False else "停用")
        self.toggle_btn.setEnabled(type(enabled) is bool)
        self.delete_btn.setEnabled(case_id is not None)

    def _case_for_action(self, scope, case_id):
        try:
            case = self.knowledge_service.get_customer_service_by_id(case_id)
        except Exception:
            case = None
        if (case is None or case.id != case_id or case.shop_id != scope[0]
                or not self._shop_is_current(scope) or self._selected_case_id() != case_id):
            if self._shop_scope() == scope:
                self.status.setText("店铺或案例已变化，请刷新并重新选择。")
            return None
        return case

    def _show_case_action_result(self, scope, message, *, changed=False):
        if self._shop_scope() == scope:
            self.status.setText(message)
        if changed:
            self.cases_changed.emit(scope)
            if self._shop_scope() == scope:
                self.load_cases()

    def toggle_selected_case(self):
        case_id = self._selected_case_id()
        if case_id is None:
            return
        scope = self._case_scope
        status = self.case_table.item(self.case_table.currentRow(), 2)
        displayed_enabled = status.data(Qt.ItemDataRole.UserRole) if status is not None else None
        case = self._case_for_action(scope, case_id)
        if case is None:
            return
        if type(displayed_enabled) is not bool or case.enabled is not displayed_enabled:
            self.status.setText("案例状态已变化，请重新核对。")
            self.load_cases()
            return
        target = not displayed_enabled
        try:
            updated = self.knowledge_service.update_customer_service(case_id, enabled=target)
        except Exception:
            self._show_case_action_result(scope, "案例状态修改结果待核验，请刷新后检查。")
            return
        if updated:
            self._show_case_action_result(scope, "案例已启用。" if target else "案例已停用。", changed=True)
        else:
            self._show_case_action_result(scope, "案例状态修改未生效，请刷新后检查。")

    def delete_selected_case(self):
        case_id = self._selected_case_id()
        if case_id is None:
            return
        scope = self._case_scope
        case = self._case_for_action(scope, case_id)
        original = _edit_fields(case, _CASE_DELETE_FIELDS) if case is not None else None
        if original is None:
            self._show_case_action_result(scope, "案例内容无法确认，请刷新后再操作。")
            return
        answer = QMessageBox.question(
            self, "确认删除",
            f"<p>确定删除「{escape(str(case.title))}」吗？案例 ID：{case_id}</p>"
            "<p>删除后无法恢复。暂时停止使用时可以选择「停用」。</p>",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        current = self._case_for_action(scope, case_id)
        if current is None or _edit_fields(current, _CASE_DELETE_FIELDS) != original:
            self._show_case_action_result(scope, "案例已变化，请刷新并重新核对。")
            return
        try:
            deleted = self.knowledge_service.delete_customer_service(case_id)
        except Exception:
            self._show_case_action_result(scope, "删除结果待核验，请刷新后检查。")
            return
        if deleted:
            self._show_case_action_result(scope, "案例已删除。", changed=True)
        else:
            self._show_case_action_result(scope, "删除未生效，请刷新后检查。")

    # ---------- 关闭保护接口 ----------
    def _sync_is_busy(self) -> bool:
        # 导入为同步短任务（单文件上限 10MB/2000 对），无后台线程可关。
        return False
