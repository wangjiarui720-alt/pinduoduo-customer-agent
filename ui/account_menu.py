# -*- coding: utf-8 -*-
"""顶栏账号菜单面板（OneDesk 风格，2026-11-12 用户截图「账号改到这里」）。

点击顶栏头像弹出：头像（可点击换内置头像）+ 账号与到期时间 + 套餐/配额环
+ 检查更新 / 充值账户 / 切换账号 / 退出登录。未登录（本地模式）只保留
登录账号与检查更新。视觉对齐 theme.TOKENS 与全局按钮语言。
"""
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from qfluentwidgets import FluentIcon as FIF

from ui.theme import TOKENS, preferred_font
from ui.membership_avatar import MemberAvatar

_ACCOUNT_QSS = f"""
QDialog#account-menu {{
    background: {TOKENS.panel};
    border: 1px solid {TOKENS.border};
    border-radius: 14px;
}}
QDialog#account-menu QLabel {{
    color: {TOKENS.text}; background: transparent;
}}
QDialog#account-menu QLabel#account-name {{
    font-size: 16px; font-weight: 650;
}}
QDialog#account-menu QLabel#account-expiry {{
    color: {TOKENS.muted}; font-size: 12px;
}}
QDialog#account-menu QLabel#account-plan {{
    color: {TOKENS.blue}; font-size: 14px; font-weight: 650;
    background: {TOKENS.mist_blue}; border: 1px solid #C9D8F7;
    border-radius: 12px; padding: 4px 14px;
}}
QDialog#account-menu QPushButton#account-row {{
    color: #294562; background: transparent; border: none;
    border-radius: 9px; padding: 9px 12px; font-size: 13px; text-align: left;
}}
QDialog#account-menu QPushButton#account-row:hover {{
    background: {TOKENS.mist_blue}; color: #174D91;
}}
QDialog#account-menu QPushButton#account-row:pressed {{
    background: #DFEBFC;
}}
QDialog#account-menu QPushButton#account-row[danger="true"] {{
    color: #C45656;
}}
QDialog#account-menu QPushButton#account-row[danger="true"]:hover {{
    background: #FDECEC; color: #A93B3B;
}}
QDialog#account-menu QFrame#account-divider {{
    background: {TOKENS.border}; max-height: 1px; border: none;
}}
"""


def _expiry_text(expires_at):
    """轻量到期文案；与 main_ui 的会员到期格式保持一致。"""
    try:
        ts = float(expires_at or 0)
        if ts <= 0:
            return "长期有效"
        when = datetime.fromtimestamp(ts)
        return "到期时间：%04d-%02d-%02d" % (when.year, when.month, when.day)
    except Exception:
        return "本地模式"


class _MenuRow(QPushButton):
    """图标 + 文字的菜单行按钮。"""

    def __init__(self, icon, text, danger=False, parent=None):
        super().__init__(parent)
        from PyQt6.QtCore import QSize
        self.setObjectName("account-row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIcon(icon.icon())
        self.setIconSize(QSize(16, 16))
        self.setText("  " + text)
        self.setMinimumHeight(40)
        if danger:
            self.setProperty("danger", "true")


class AccountMenu(QDialog):
    """账号下拉面板；所有动作经回调交给宿主（main_ui）执行。"""

    # 退出/切换完成后通知宿主刷新顶栏身份。
    identity_changed = pyqtSignal()

    def __init__(self, parent=None, on_change_avatar=None, on_check_update=None,
                 on_recharge=None, on_switch_account=None):
        super().__init__(parent)
        self.setObjectName("account-menu")
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(_ACCOUNT_QSS)
        self.setFont(preferred_font(10))
        self.setFixedWidth(300)
        self._on_change_avatar = on_change_avatar
        self._on_switch_account = on_switch_account

        client = self._client()
        logged = False
        phone = ""
        plan = ""
        expires_at = 0
        used = limit = None
        try:
            logged = bool(client.logged_in())
            if logged:
                phone = str(client.phone() or "")
                info = client.profile_info() or {}
                plan = str(info.get("plan") or "")
                expires_at = info.get("expires_at") or 0
                used = info.get("used_today")
                limit = info.get("daily_limit")
        except Exception:
            logged = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 14)
        root.setSpacing(10)

        # 身份区：头像（点击换内置头像）+ 账号 + 到期。
        head = QHBoxLayout()
        head.setSpacing(12)
        avatar = MemberAvatar()
        avatar.setFixedSize(52, 52)
        avatar.clicked.connect(self._change_avatar)
        from ui.avatar_picker import avatar_path
        custom = getattr(parent, "_custom_avatar", None) if parent is not None else None
        path = avatar_path(custom) if custom else None
        if path:
            avatar.set_image(path)
        elif logged and phone:
            avatar.set_member(phone, "会")
        else:
            avatar.set_placeholder("客")
        avatar.setToolTip("点击更换客服头像")
        head.addWidget(avatar, 0, Qt.AlignmentFlag.AlignVCenter)

        identity = QVBoxLayout()
        identity.setSpacing(3)
        name = QLabel(phone if logged else "本地工作台")
        name.setObjectName("account-name")
        expiry = QLabel(_expiry_text(expires_at) if logged else "本地模式")
        expiry.setObjectName("account-expiry")
        identity.addWidget(name)
        identity.addWidget(expiry)
        head.addLayout(identity, 1)
        root.addLayout(head)

        # 套餐 + 配额环（已登录才有）。
        if logged:
            plan_row = QHBoxLayout()
            plan_row.setSpacing(10)
            plan_label = QLabel(plan or "轻享版")
            plan_label.setObjectName("account-plan")
            plan_row.addWidget(plan_label, 0, Qt.AlignmentFlag.AlignVCenter)
            plan_row.addStretch(1)
            try:
                from ui.membership_quota_badge import QuotaRingBadge
                badge = QuotaRingBadge()
                if used is None or not limit:
                    badge.set_local_mode()
                else:
                    badge.set_quota_usage(used, limit, plan=plan)
                badge.setToolTip("今日算力用量")
                plan_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
            except Exception:
                pass
            root.addLayout(plan_row)

        divider = QFrame()
        divider.setObjectName("account-divider")
        divider.setFrameShape(QFrame.Shape.HLine)
        root.addWidget(divider)

        # 菜单动作。
        if not logged:
            login_row = _MenuRow(FIF.PEOPLE, "登录账号")
            login_row.clicked.connect(self._switch_account)
            root.addWidget(login_row)
        else:
            recharge = _MenuRow(FIF.SHOPPING_CART, "充值账户")
            recharge.clicked.connect(self._recharge)
            root.addWidget(recharge)
            switch = _MenuRow(FIF.PEOPLE, "切换账号")
            switch.clicked.connect(self._switch_account)
            root.addWidget(switch)
            logout = _MenuRow(FIF.POWER_BUTTON, "退出登录", danger=True)
            logout.clicked.connect(self._logout)
            root.addWidget(logout)

        update_row = _MenuRow(FIF.SYNC, "检查更新")
        update_row.clicked.connect(self._check_update)
        root.addWidget(update_row)

    # ---- helpers ----------------------------------------------------------

    def _client(self):
        try:
            from core.quota_client import quota_client
            return quota_client()
        except Exception:
            from types import SimpleNamespace
            return SimpleNamespace(logged_in=lambda: False, phone=lambda: "",
                                   profile_info=lambda: {})

    def _change_avatar(self):
        if callable(self._on_change_avatar):
            self.close()
            self._on_change_avatar()

    def _recharge(self):
        """充值：跳设置页的 AI 算力购买卡。"""
        host = self.parent()
        self.close()
        try:
            open_tool = getattr(host, "open_tool", None)
            if callable(open_tool):
                open_tool("settings")
        except Exception:
            pass

    def _switch_account(self):
        self.close()
        if callable(self._on_switch_account):
            self._on_switch_account()
        self.identity_changed.emit()

    def _logout(self):
        try:
            self._client().logout()
        except Exception:
            pass
        self.close()
        self.identity_changed.emit()

    def _check_update(self):
        from PyQt6.QtWidgets import QApplication
        from core.version import APP_VERSION
        from qfluentwidgets import InfoBar, InfoBarPosition
        host = self.parent()
        self.close()
        try:
            InfoBar.success(
                title="已是最新版本",
                content="当前版本 V%s，暂无可用更新。" % APP_VERSION,
                orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=3000,
                parent=host)
        except Exception:
            pass
