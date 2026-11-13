# -*- coding: utf-8 -*-
"""Small platform brand controls shared by account cards."""

from pathlib import Path

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QLabel


def pinduoduo_logo(parent=None):
    """Return a compact Pinduoduo logo label with a text fallback."""
    label = QLabel(parent)
    label.setObjectName("pinduoduo-logo")
    label.setFixedSize(30, 30)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setToolTip("拼多多")
    label.setStyleSheet(
        "QLabel#pinduoduo-logo { background: #FFFFFF; border: 1px solid #D7E3F0; "
        "border-radius: 7px; padding: 2px; color: #E02D36; font-weight: 700; }"
    )
    asset = Path(__file__).resolve().parents[1] / "icon" / "PddWorkbench.ico"
    pixmap = QIcon(str(asset)).pixmap(QSize(24, 24)) if asset.exists() else None
    if pixmap is not None and not pixmap.isNull():
        label.setPixmap(pixmap)
    else:
        label.setText("拼")
    return label


__all__ = ["pinduoduo_logo"]
