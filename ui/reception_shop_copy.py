"""Explicit multi-shop selection and overwrite review for six-step settings."""
from html import escape
from PyQt6 import sip
from PyQt6.QtCore import Qt, QSignalBlocker, QRect, QTimer, QEvent
from PyQt6.QtGui import QColor, QPalette, QShortcut, QKeySequence
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox,
                            QListWidget, QListWidgetItem, QPushButton, QScrollArea, QFrame,
                            QSizePolicy, QWidget, QPlainTextEdit)

from core.reception_service_profile import BOOL_FIELDS, DEFAULT_PROFILE, LIST_FIELDS, TEXT_FIELDS
from core.reception_shop_settings import DEFAULT_SETTINGS
from ui.reception_visual import apply_reception_palette
from ui.reception_shop_setup import _PlainWrapLabel, _SetupHorizontalStrip


_COPY_FIELD_NAMES = {"reply_length": "回复长度", **LIST_FIELDS, **BOOL_FIELDS,
                     **{key: label for key, (label, _) in TEXT_FIELDS.items()},
                     "insurance_overage": "运费险超额承担方", "compensation_limit": "小额补偿上限（元）"}


def describe_basic_copy(source_settings, target_settings):
    """Describe the same saved fields the existing copy transaction overwrites."""
    def shown(value):
        if isinstance(value, bool):
            return "是" if value else "否"
        if isinstance(value, list):
            return "、".join(value) if value else "未配置"
        return str(value) if value else "未配置"

    source = source_settings["service_profile"]
    target = target_settings.get("service_profile", DEFAULT_PROFILE)
    old_style = target_settings.get("reply_style", DEFAULT_SETTINGS["reply_style"])
    new_style = source_settings["reply_style"]
    result = []
    if "service_profile" not in target_settings:
        result.append(("六步配置", "尚未保存", "保存源店铺的基础配置"))
    if old_style != new_style:
        result.append(("客服风格", shown(old_style), shown(new_style)))
    for key, label in _COPY_FIELD_NAMES.items():
        if target[key] != source[key]:
            result.append((label, shown(target[key]), shown(source[key])))
    return result


class _CopyReadableLabel(_PlainWrapLabel):
    """Leave a small glyph overhang margin for wrapped shop identity and warnings."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setContentsMargins(0, 0, 8, 0)

    def heightForWidth(self, width):
        margins = self.contentsMargins()
        text_width = max(1, width - margins.left() - margins.right())
        return super().heightForWidth(text_width) + margins.top() + margins.bottom()


class _CopySourceScroll(QScrollArea):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        source = self.widget()
        if source is not None:
            height = max(40, min(80, source.heightForWidth(self.viewport().width())))
            if self.maximumHeight() != height:
                self.setMaximumHeight(height)


class ReceptionShopCopyDialog(QDialog):
    def _available_screen_rect(self):
        screen = self.screen()
        return screen.availableGeometry() if screen else QRect()

    def showEvent(self, event):
        super().showEvent(event)
        # showEvent 期间窗口正被平台层首次定位，此时 move 会被覆盖——
        # 推迟到事件循环里按已确定的 frame 修正。
        QTimer.singleShot(0, self._clamp_frame_to_screen)

    def _clamp_frame_to_screen(self):
        # 2026-11-21 windows 度量：居中定位按 geometry 高度计算，但窗口装
        # 饰（标题栏+边框）让 frameGeometry 比 geometry 高 ~31px——小屏上
        # frame 底会探出任务栏（availableGeometry）。show 后 frame 尺寸
        # 才确定，在此按 frame 实测把窗口整体上移回屏幕内。
        avail = self._available_screen_rect()
        if not avail.isValid():
            return
        frame = self.frameGeometry()
        if frame.bottom() > avail.bottom():
            self.move(frame.x(), frame.y() - (frame.bottom() - avail.bottom()))

    def __init__(self, source_label, targets, copy_callback, parent=None):
        super().__init__(parent)
        self.copy_callback = copy_callback
        self._completed = False
        self._copy_in_flight = False
        self._copy_result_unknown = False
        self._copy_attempted_targets = ()
        self.setWindowTitle("复制基础配置")
        self.setObjectName("shopCopyDialog")
        available = self._available_screen_rect()
        if available.isValid():
            # Leave room for native window decorations while retaining the
            # existing desktop dimensions whenever the screen can fit them.
            # 2026-11-21 windows 度量：frameGeometry 比 geometry 高 ~31px
            # （标题栏+边框）。居中定位 y=(avail-h)/2 时 frame 底 =
            # (avail-h)/2 + h + 31 ≤ avail ⇒ h ≤ avail - 62——预留少于 62
            # frame 探出 availableGeometry（任务栏），多于 62 会挤掉正文
            # 滚动区高度使长提示无法完整滚读。
            width = max(1, available.width() - 32)
            height = max(1, available.height() - 62)
            self.setMinimumSize(min(500, width), min(420, height))
            self.resize(min(640, width), min(560, height))
            if width < 640 or height < 560:
                self.move(available.x() + (available.width() - self.width()) // 2,
                          available.y() + (available.height() - self.height()) // 2)
        else:
            self.setMinimumSize(500, 420)
            self.resize(640, 560)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#F3F7FC"))
        self.setPalette(palette)
        self.setAutoFillBackground(True)
        apply_reception_palette(self)
        self.setStyleSheet(self.styleSheet() + """
            QDialog#shopCopyDialog {background:#F3F7FC;}
            QScrollArea#copy-body-scroll, QWidget#copy-body-content {background:#F3F7FC;border:0;}
            QScrollArea#copy-footer-scroll, QWidget#copy-footer-content {background:transparent;border:0;}
            QLabel {color:#142235;background:transparent;font-size:14px;}
            QListWidget::item {padding:12px;}
            QListWidget#copy-targets::item:selected {background:#DCEBFF;color:#142235;}
            QPlainTextEdit#copy-change-details {selection-background-color:#DCEBFF;selection-color:#142235;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        self.body_scroll = QScrollArea(self)
        self.body_scroll.setObjectName('copy-body-scroll')
        self.body_scroll.setAccessibleName('复制配置审阅内容，可滚动')
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        body = QWidget()
        body.setObjectName('copy-body-content')
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)
        self.body_scroll.setWidget(body)
        layout.addWidget(self.body_scroll, 1)
        heading = QLabel("复制基础配置")
        heading.setStyleSheet("font-size:20px;font-weight:600;color:#142235")
        body_layout.addWidget(heading)
        source = _CopyReadableLabel("复制来源：" + source_label)
        source.setObjectName("copy-source-label")
        source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        source_scroll = _CopySourceScroll()
        source_scroll.setObjectName("copy-source-scroll")
        source_scroll.setWidgetResizable(True)
        source_scroll.setFrameShape(QFrame.Shape.NoFrame)
        source_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        source_scroll.setMinimumHeight(40)
        source_scroll.setMaximumHeight(80)
        source_scroll.setWidget(source)
        body_layout.addWidget(source_scroll)
        notice = _CopyReadableLabel("将覆盖所选店铺的客服风格、物流、发货与售后政策，源配置中的“未配置”项也会覆盖。\n保留目标店的商品知识、知识来源、商家指令和回复前缀；不复制账号或登录资料。复制后将按配置更新流程请求暂停受影响店铺接待；请逐店核对实际状态。")
        notice.setObjectName("copy-impact-notice")
        notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        body_layout.addWidget(notice)
        self.select_all = QCheckBox("全选 / 取消全选")
        self.select_all.clicked.connect(self._select_all)
        body_layout.addWidget(self.select_all)
        self.targets = QListWidget()
        self.targets.setObjectName("copy-targets")
        self.targets.setAccessibleName("选择需要覆盖基础配置的店铺")
        self._unchanged_target_count = 0
        show_preview_control = False
        for target in targets:
            self._unchanged_target_count += int(target.get("unchanged") is True)
            reason = target.get("blocked_reason") or "有未保存草稿，请先处理"
            differences = target.get("differences") or ()
            suffix = ("\n" + str(reason) if target.get("blocked") else
                      f"\n{len(differences)} 项配置将变更" if differences else "")
            show_preview_control = show_preview_control or bool(differences and not target.get("blocked"))
            item = QListWidgetItem(target["label"] + suffix)
            item.setData(Qt.ItemDataRole.UserRole, target["scope"])
            if differences:
                item.setData(Qt.ItemDataRole.UserRole + 1, differences)
                item.setData(Qt.ItemDataRole.UserRole + 2, target["label"])
            # Tooltips auto-detect rich text; show merchant-provided names
            # literally without changing the displayed label or target scope.
            item.setToolTip('<qt>' + escape(target["label"] + suffix, quote=True).replace('\n', '<br>') + '</qt>')
            item.setData(Qt.ItemDataRole.AccessibleTextRole, target["label"] + suffix)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            if target.get("blocked"):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.targets.addItem(item)
        self.targets.setMinimumHeight(80)
        body_layout.addWidget(self.targets, 1)
        self.show_changes = QCheckBox("查看配置差异")
        self.show_changes.setObjectName("copy-show-changes")
        self.show_changes.setAccessibleDescription("显示列表中当前店铺复制前后的字段")
        self.show_changes.setVisible(show_preview_control)
        body_layout.addWidget(self.show_changes, alignment=Qt.AlignmentFlag.AlignLeft)
        self.change_details = QPlainTextEdit()
        self.change_details.setObjectName("copy-change-details")
        self.change_details.setAccessibleName("目标店铺复制前后的配置差异")
        self.change_details.setReadOnly(True)
        self.change_details.setTabChangesFocus(True)
        self.change_details.setMinimumHeight(96)
        self.change_details.setMaximumHeight(160)
        self.change_details.hide()
        body_layout.addWidget(self.change_details)
        self.targets.currentItemChanged.connect(self._update_change_details)
        self.show_changes.toggled.connect(self._toggle_change_details)
        self._update_change_details()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        footer_content = QWidget()
        footer_content.setObjectName('copy-footer-content')
        buttons = QHBoxLayout(footer_content)
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setMinimumHeight(32)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm = QPushButton("确认覆盖并复制")
        self.confirm.setMinimumHeight(32)
        self.confirm.clicked.connect(self.copy)
        # A QDialog otherwise makes its first button the implicit default:
        # Enter in the target list could silently cancel and discard selection.
        # Do not make the overwrite action a dialog-wide default either.
        # Return/Enter only activate the action that explicitly has focus;
        # native Space activation is left to QPushButton.
        for button in (self.cancel_button, self.confirm):
            button.setAutoDefault(False)
            button.setDefault(False)
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                shortcut = QShortcut(QKeySequence(key), button)
                shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(button.click)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm)
        self.footer_scroll = _SetupHorizontalStrip(footer_content, 40, 'copy-footer-scroll', self)
        self.footer_scroll.setAccessibleName('复制操作，可水平滚动')
        self.footer_scroll.horizontalScrollBar().rangeChanged.connect(self._ensure_focused_action_visible)
        layout.addWidget(self.footer_scroll)
        self._footer_layout_timer = QTimer(self)
        self._footer_layout_timer.setSingleShot(True)
        self._footer_layout_timer.timeout.connect(self._sync_footer_width)
        for button in (self.cancel_button, self.confirm):
            button.installEventFilter(self)
        self.targets.itemChanged.connect(self._update)
        self._update()

    def _update_change_details(self, *_):
        item = self.targets.currentItem()
        differences = item.data(Qt.ItemDataRole.UserRole + 1) if item is not None else None
        expanded = self.show_changes.isChecked()
        self.change_details.setVisible(expanded)
        if expanded:
            if differences:
                header = item.data(Qt.ItemDataRole.UserRole + 2)
                fields = "\n\n".join(f"{field}\n复制前 {before}\n将复制为 {after}"
                                     for field, before, after in differences)
                text = f"{header}\n\n{fields}"
            else:
                text = "请选择一行有配置变更的店铺。"
            self.change_details.setPlainText(text)

    def _toggle_change_details(self, expanded):
        self._update_change_details()
        if expanded:
            QTimer.singleShot(0, self._reveal_change_details)

    def _reveal_change_details(self):
        if not sip.isdeleted(self) and self.change_details.isVisible():
            # Use the editor's lower edge rather than its internal text cursor.
            self.body_scroll.ensureVisible(0, self.change_details.geometry().bottom(), 0, 4)

    def eventFilter(self, watched, event):
        if (watched in (getattr(self, 'cancel_button', None), getattr(self, 'confirm', None))
                and event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange)):
            self._footer_layout_timer.start(0)
        return super().eventFilter(watched, event)

    def _sync_footer_width(self):
        content = self.footer_scroll.widget()
        row = content.layout()
        content.setMinimumWidth(0)
        row.invalidate()
        content.setMinimumWidth(row.minimumSize().width())
        self._ensure_focused_action_visible()

    def _ensure_focused_action_visible(self, *_):
        # The selected-count suffix can widen the confirmation button after
        # focus arrives. Keep that focused action reachable once Qt updates
        # the scroll range, without changing selection or invoking a callback.
        for button in (self.cancel_button, self.confirm):
            if button.hasFocus():
                self.footer_scroll.ensureWidgetVisible(button, 0, 0)
                break

    def selected_scopes(self):
        return [self.targets.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.targets.count())
                if self.targets.item(i).flags() & Qt.ItemFlag.ItemIsEnabled
                and self.targets.item(i).checkState() == Qt.CheckState.Checked]

    def _select_all(self, checked):
        if self._copy_in_flight or self._copy_result_unknown:
            return
        with QSignalBlocker(self.targets):
            for i in range(self.targets.count()):
                item = self.targets.item(i)
                if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._update()

    def _update(self, *_):
        if self._copy_result_unknown:
            # A late programmatic item change must not obscure which targets
            # were actually submitted before the uncertain result.
            self._restore_attempted_selection()
        selected = len(self.selected_scopes())
        count = sum(bool(self.targets.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(self.targets.count()))
        with QSignalBlocker(self.select_all):
            self.select_all.setCheckState(Qt.CheckState.Checked if count and selected == count else
                                         Qt.CheckState.PartiallyChecked if selected else Qt.CheckState.Unchecked)
        available = not self._copy_in_flight and not self._copy_result_unknown
        self.select_all.setEnabled(count > 0 and available)
        self.targets.setEnabled(available)
        self.confirm.setEnabled(selected > 0 and available)
        self.confirm.setText(f"确认覆盖并复制（{selected}）" if selected else "确认覆盖并复制")
        self._footer_layout_timer.start(0)
        if self._copy_result_unknown:
            self.status.setText("复制结果未确认，所选目标可能已修改；请关闭窗口逐店核对配置与接待状态，确认前不要重复复制。")
        elif self._copy_in_flight:
            self.status.setText("正在提交复制，请等待结果；不要重复操作。")
        else:
            summary = (f"已选择 {selected} / {count} 家可复制的店铺。" if count else
                       "暂无需要复制的可选店铺。")
            if self._unchanged_target_count:
                summary += f" {self._unchanged_target_count} 家配置一致。"
            unavailable = self.targets.count() - count - self._unchanged_target_count
            if unavailable:
                summary += f" {unavailable} 家暂不可选。"
            self.status.setText(summary)

    def reject(self):
        # A modal close during a synchronous, reentrant callback cannot
        # cancel the underlying write; keep the review visible until it ends.
        if self._copy_in_flight:
            self.status.setText("正在提交复制，请等待结果；不要重复操作。")
            return
        super().reject()

    def _restore_attempted_selection(self):
        # User input is disabled during a commit, but a nested callback may
        # still change check states programmatically. Keep the original target
        # selection visible when the result needs review.
        with QSignalBlocker(self.targets):
            for i in range(self.targets.count()):
                item = self.targets.item(i)
                selected = item.data(Qt.ItemDataRole.UserRole) in self._copy_attempted_targets
                item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)

    def copy(self):
        if self._completed or self._copy_in_flight or self._copy_result_unknown:
            return False
        targets = self.selected_scopes()
        if not targets:
            return False
        self._copy_attempted_targets = tuple(targets)
        self._copy_in_flight = True
        self.cancel_button.setEnabled(False)
        self._update()
        try:
            result = self.copy_callback(targets)
        except Exception:
            # The callback may have completed the write before raising. Do
            # not claim failure or permit another overwrite in this dialog.
            if not sip.isdeleted(self):
                self._copy_result_unknown = True
            result = None
        finally:
            self._copy_in_flight = False
        if sip.isdeleted(self):
            return result is True
        self.cancel_button.setEnabled(True)
        if type(result) is not bool:
            self._copy_result_unknown = True
        if self._copy_result_unknown:
            self._restore_attempted_selection()
            self._update()
            return False
        if result is not True:
            self._restore_attempted_selection()
            self._update()
            self.status.setText("未完成复制。请核对店铺是否仍已核验、是否有未保存草稿或配置变化，再重新打开此窗口。当前选择保留。")
            return False
        self._completed = True
        self.accept()
        return True
