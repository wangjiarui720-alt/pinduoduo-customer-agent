# -*- coding: utf-8 -*-
"""内置客服头像选择器。

从 ``icon/avatars/`` 读取一批内置头像，网格展示，点选即返回文件名；
「恢复默认」返回 None，回退到原来的「客」字占位头像。缩略图按进程缓存，
避免每次打开都重新解码高分辨率原图。视觉对齐全局主题（theme.TOKENS /
preferred_font / PrimaryPushButton 按钮语言）。
"""
from pathlib import Path

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QToolButton, QVBoxLayout,
                             QWidget)

from ui.theme import TOKENS, preferred_font

_AVATAR_DIR = Path(__file__).resolve().parents[1] / "icon" / "avatars"
_THUMB_SIZE = 72
_thumb_cache = {}  # path -> QPixmap(72x72 圆形)

# 与 APP_QSS 一致的弹窗内样式：面板白底、主题蓝强调、同一套按钮语言。
_PICKER_QSS = f"""
QDialog#avatar-picker {{
    background: {TOKENS.panel};
}}
QDialog#avatar-picker QLabel {{
    color: {TOKENS.text}; background: transparent;
}}
QDialog#avatar-picker QLabel#avatar-picker-title {{
    font-size: 15px; font-weight: 650;
}}
QDialog#avatar-picker QLabel#avatar-picker-tip {{
    color: {TOKENS.muted}; font-size: 12px;
}}
QDialog#avatar-picker QScrollArea {{
    background: #F7FAFD; border: 1px solid {TOKENS.border}; border-radius: 10px;
}}
QDialog#avatar-picker QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QDialog#avatar-picker QToolButton {{
    border: 2px solid transparent; border-radius: 44px; background: transparent;
}}
QDialog#avatar-picker QToolButton:hover {{
    background: {TOKENS.mist_blue};
}}
QDialog#avatar-picker QToolButton:checked {{
    border: 2px solid {TOKENS.blue}; background: {TOKENS.mist_blue};
}}
QDialog#avatar-picker QPushButton#avatar-reset {{
    color: #1F5EA8; background: #EAF3FF;
    border: 1px solid #A7C7EB; border-radius: 8px; padding: 7px 14px; font-size: 13px;
}}
QDialog#avatar-picker QPushButton#avatar-reset:hover {{
    color: #164D8F; background: #DCEBFF; border-color: #6FA5E3;
}}
QDialog#avatar-picker QPushButton#avatar-reset:pressed {{
    background: #C7DEFA; border-color: #4F8ED4;
}}
QDialog#avatar-picker QPushButton#avatar-close {{
    color: #FFFFFF;
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2675D8, stop:1 #216BD6);
    border: 1px solid #216BD6; border-radius: 8px; padding: 7px 18px;
    font-weight: 650; font-size: 13px;
}}
QDialog#avatar-picker QPushButton#avatar-close:hover {{
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #5AA2F8, stop:1 #2C78DE);
    border-color: #2C78DE;
}}
QDialog#avatar-picker QPushButton#avatar-close:pressed {{
    background: #1D5EBE; border-color: #1D5EBE;
}}
"""


def builtin_avatars():
    """返回内置头像文件名列表（按文件名排序）。"""
    try:
        names = sorted(p.name for p in _AVATAR_DIR.glob("*.png"))
    except Exception:
        names = []
    return names


def avatar_path(name):
    """文件名 -> 绝对路径；非法文件名返回 None。"""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    path = _AVATAR_DIR / name
    return str(path) if path.is_file() else None


def _circular(pixmap, size):
    from PyQt6.QtGui import QPainter, QPainterPath
    from PyQt6.QtCore import QRectF
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(QRectF(0, 0, size, size))
    p.setClipPath(path)
    scaled = pixmap.scaled(size, size,
                           Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
    x = (scaled.width() - size) / 2.0
    y = (scaled.height() - size) / 2.0
    p.drawPixmap(int(-x), int(-y), scaled)
    p.end()
    return out


def _thumb(name):
    if name in _thumb_cache:
        return _thumb_cache[name]
    path = avatar_path(name)
    if path is None:
        _thumb_cache[name] = None
        return None
    try:
        src = QPixmap(path)
        if src.isNull():
            _thumb_cache[name] = None
            return None
        thumb = _circular(src, _THUMB_SIZE)
        _thumb_cache[name] = thumb
        return thumb
    except Exception:
        _thumb_cache[name] = None
        return None


class _AvatarButton(QToolButton):
    """可选中高亮的圆形头像按钮。"""

    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self.setIconSize(QSize(_THUMB_SIZE, _THUMB_SIZE))
        thumb = _thumb(name)
        if thumb is not None:
            self.setIcon(QIcon(thumb))
        self.setToolTip(name)
        self.setFixedSize(_THUMB_SIZE + 16, _THUMB_SIZE + 16)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setAutoExclusive(True)


class AvatarPicker(QDialog):
    """网格头像选择对话框；exec 后取 selected_name（None 表示恢复默认）。"""

    def __init__(self, current_name=None, parent=None):
        super().__init__(parent)
        self.setObjectName("avatar-picker")
        self.setWindowTitle("选择客服头像")
        self.setFont(preferred_font(10))
        self.setStyleSheet(_PICKER_QSS)
        self.selected_name = current_name
        self._chosen = current_name

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(14)

        title = QLabel("选择客服头像")
        title.setObjectName("avatar-picker-title")
        root.addWidget(title)

        tip = QLabel("从内置头像中选择一个作为你的客服头像（点击即生效）")
        tip.setObjectName("avatar-picker-tip")
        root.addWidget(tip)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        grid_host = QWidget(scroll)
        grid_host.setStyleSheet("background: transparent;")
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(12, 12, 12, 12)
        grid.setSpacing(10)

        names = builtin_avatars()
        columns = 7
        self._buttons = []
        for index, name in enumerate(names):
            btn = _AvatarButton(name)
            if name == current_name:
                btn.setChecked(True)
            btn.clicked.connect(lambda _checked, n=name: self._pick(n))
            self._buttons.append(btn)
            grid.addWidget(btn, index // columns, index % columns,
                           Qt.AlignmentFlag.AlignCenter)
        scroll.setWidget(grid_host)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        reset = QPushButton("恢复默认")
        reset.setObjectName("avatar-reset")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(lambda: self._pick(None))
        footer.addWidget(reset)
        footer.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("avatar-close")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.reject)
        footer.addWidget(close)
        root.addLayout(footer)

        self.setMinimumSize(660, 470)

    def _pick(self, name):
        self._chosen = name
        self.accept()

    def result_name(self):
        return self._chosen if self.result() == QDialog.DialogCode.Accepted else self.selected_name
