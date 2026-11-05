"""Explicit multi-shop selection and overwrite review for six-step settings."""
from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QCheckBox,
                            QListWidget, QListWidgetItem, QPushButton, QScrollArea, QFrame, QSizePolicy)

from ui.reception_visual import apply_reception_palette
from ui.reception_shop_setup import _PlainWrapLabel


class ReceptionShopCopyDialog(QDialog):
    def __init__(self, source_label, targets, copy_callback, parent=None):
        super().__init__(parent)
        self.copy_callback = copy_callback
        self._completed = False
        self.setWindowTitle("复制基础配置")
        self.setObjectName("shopCopyDialog")
        self.resize(640, 560)
        self.setMinimumSize(500, 420)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#F5F7FA"))
        self.setPalette(palette)
        self.setAutoFillBackground(True)
        apply_reception_palette(self)
        self.setStyleSheet(self.styleSheet() + """
            QDialog#shopCopyDialog {background:#F5F7FA;}
            QLabel {color:#2C3E50;background:transparent;font-size:14px;}
            QListWidget::item {padding:12px;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        heading = QLabel("复制基础配置")
        heading.setStyleSheet("font-size:20px;font-weight:600;color:#2C3E50")
        layout.addWidget(heading)
        source = _PlainWrapLabel("复制来源：" + source_label)
        source.setObjectName("copy-source-label")
        source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        source_scroll = QScrollArea()
        source_scroll.setObjectName("copy-source-scroll")
        source_scroll.setWidgetResizable(True)
        source_scroll.setFrameShape(QFrame.Shape.NoFrame)
        source_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        source_scroll.setMinimumHeight(40)
        source_scroll.setMaximumHeight(80)
        source_scroll.setWidget(source)
        layout.addWidget(source_scroll)
        notice = QLabel("将覆盖所选店铺的客服风格、物流、发货与售后政策，源配置中的“未配置”项也会覆盖。\n保留目标店的商品知识、知识来源、商家指令和回复前缀；不复制账号或登录资料。受影响店铺按原配置更新流程暂停接待，请核对后重新启用。")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.select_all = QCheckBox("全选 / 取消全选")
        self.select_all.clicked.connect(self._select_all)
        layout.addWidget(self.select_all)
        self.targets = QListWidget()
        self.targets.setAccessibleName("选择需要覆盖基础配置的店铺")
        for target in targets:
            suffix = "\n有未保存草稿，请先处理" if target.get("blocked") else ""
            item = QListWidgetItem(target["label"] + suffix)
            item.setData(Qt.ItemDataRole.UserRole, target["scope"])
            item.setToolTip(target["label"] + suffix)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, target["label"] + suffix)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            if target.get("blocked"):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            self.targets.addItem(item)
        layout.addWidget(self.targets, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton("确认覆盖并复制")
        self.confirm.clicked.connect(self.copy)
        buttons.addWidget(cancel)
        buttons.addWidget(self.confirm)
        layout.addLayout(buttons)
        self.targets.itemChanged.connect(self._update)
        self._update()

    def selected_scopes(self):
        return [self.targets.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.targets.count())
                if self.targets.item(i).flags() & Qt.ItemFlag.ItemIsEnabled
                and self.targets.item(i).checkState() == Qt.CheckState.Checked]

    def _select_all(self, checked):
        with QSignalBlocker(self.targets):
            for i in range(self.targets.count()):
                item = self.targets.item(i)
                if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                    item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._update()

    def _update(self, *_):
        selected = len(self.selected_scopes())
        count = sum(bool(self.targets.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(self.targets.count()))
        with QSignalBlocker(self.select_all):
            self.select_all.setCheckState(Qt.CheckState.Checked if count and selected == count else
                                         Qt.CheckState.PartiallyChecked if selected else Qt.CheckState.Unchecked)
        self.select_all.setEnabled(count > 0)
        self.confirm.setEnabled(selected > 0)
        self.confirm.setText(f"确认覆盖并复制（{selected}）" if selected else "确认覆盖并复制")
        self.status.setText(f"已选择 {selected} 家目标店铺。" if count else "暂无可复制的目标店铺；请先核验其他店铺并处理未保存草稿。")

    def copy(self):
        if self._completed:
            return False
        targets = self.selected_scopes()
        if not targets:
            return False
        self.confirm.setEnabled(False)
        try:
            result = self.copy_callback(targets)
        except Exception:
            result = False
        if result is not True:
            self.confirm.setEnabled(True)
            self.status.setText("未完成复制。请核对店铺是否仍已核验、是否有未保存草稿或配置变化，再重新打开此窗口。当前选择保留。")
            return False
        self._completed = True
        self.accept()
        return True
