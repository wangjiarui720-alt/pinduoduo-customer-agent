import sys
from pathlib import Path
from PyQt6 import sip
from PyQt6.QtCore import Qt, QTimer, QEvent, QRectF, pyqtSignal
from PyQt6.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QWidget, QAbstractScrollArea, QPushButton, QScrollArea, QButtonGroup
from PyQt6.QtGui import QFont, QIcon, QPixmap, QPainter, QLinearGradient, QColor
from qfluentwidgets import FluentWindow, FluentTitleBar, qrouter, NavigationItemPosition, NavigationWidget, NavigationTreeWidget, Theme
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import SubtitleLabel, TeachingTip, TeachingTipTailPosition, LineEdit, PushButton, CaptionLabel
from qfluentwidgets import Action, DropDownPushButton, RoundMenu, InfoBar, InfoBarPosition
from utils.logger_loguru import get_logger
from ui.theme import apply_theme, get_ui_asset, preferred_font
from core.version import APP_VERSION
import time
from datetime import datetime, timezone
import json
import os

class Widget(QFrame):

    def __init__(self, text: str, parent=None):
        super().__init__(parent=parent)
        # 创建标题标签
        self.label = SubtitleLabel(text, self)
        # 创建水平布局
        self.hBoxLayout = QHBoxLayout(self)
        # 设置标签文本居中对齐
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 将标签添加到布局中,设置居中对齐和拉伸因子1
        self.hBoxLayout.addWidget(self.label, 1, Qt.AlignmentFlag.AlignCenter)
        # 必须给子界面设置全局唯一的对象名
        self.setObjectName(text.replace(' ', '-'))


class SidebarBackground(QWidget):
    """等比覆盖侧栏，仅显示原图的中央裁切区域。"""

    def __init__(self, parent):
        super().__init__(parent)
        self._image = QPixmap(str(get_ui_asset("vutide_sidebar_background.png")))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.lower()

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
            self.update()
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        if self._image.isNull() or self.width() <= 0 or self.height() <= 0:
            return
        scale = max(self.width() / self._image.width(), self.height() / self._image.height())
        source_width, source_height = self.width() / scale, self.height() / scale
        source = QRectF(
            (self._image.width() - source_width) / 2,
            (self._image.height() - source_height) / 2,
            source_width, source_height,
        )
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRectF(self.rect()), self._image, source)


class BrandNavigationWidget(NavigationWidget):
    """导航顶部的观潮品牌锚点，不参与路由选择。"""

    def __init__(self, parent=None):
        super().__init__(isSelectable=False, parent=parent)
        self.setObjectName("brand-navigation")
        self.setCompacted(False)

    def setCompacted(self, isCompacted: bool):
        self.isCompacted = isCompacted
        self.setFixedSize(40 if isCompacted else 240, 104)
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(12, 12, -12, -8)
        if not self.isCompacted:
            brand = QPixmap(str(get_ui_asset("vutide_logo_white_transparent.png")))
            if not brand.isNull():
                scaled = brand.scaled(
                    rect.size(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                painter.drawPixmap(
                    rect.left() + (rect.width() - scaled.width()) // 2,
                    rect.top() + (rect.height() - scaled.height()) // 2,
                    scaled,
                )
                return
        gradient = QLinearGradient(0.0, 0.0, float(rect.width()), float(rect.height()))
        gradient.setColorAt(0, QColor(57, 129, 219, 115))
        gradient.setColorAt(1, QColor(41, 70, 127, 45))
        painter.setBrush(gradient)
        painter.setPen(QColor(126, 214, 239, 85))
        painter.drawRoundedRect(rect, 11, 11)
        icon = QPixmap(str(Path(__file__).resolve().parents[1] / "icon" / "vutide_customer_service.png"))
        if not icon.isNull():
            painter.drawPixmap(12, 15, icon.scaled(35, 35, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        if not self.isCompacted:
            painter.setPen(QColor("#FFFFFF"))
            painter.setFont(preferred_font(13, QFont.Weight.DemiBold))
            painter.drawText(55, 30, "Vutide 观潮")
            painter.setPen(QColor("#B7D8F1"))
            painter.setFont(preferred_font(9))
            painter.drawText(55, 49, "OneDesk AI")


class NavigationGroupLabel(NavigationWidget):
    """导航分组标题，保持参考图中的信息层级但不新增路由。"""

    def __init__(self, text, parent=None):
        super().__init__(isSelectable=False, parent=parent)
        self.group_text = text
        self.setCompacted(False)

    def setCompacted(self, isCompacted: bool):
        self.isCompacted = isCompacted
        self.setFixedSize(40 if isCompacted else 240, 42)
        self.update()

    def paintEvent(self, event):  # noqa: N802 - Qt API
        if self.isCompacted:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setPen(QColor("#94B6DA"))
        painter.setFont(preferred_font(10, QFont.Weight.Normal))
        # 与参考图保持一致：分组标题与子项左边缘留出更宽的呼吸空间。
        painter.drawText(30, 26, self.group_text)


def _wire_profile_avatar_sync(title_bar, profile_card):
    """Connect both avatar paths once without reloading other profile fields."""
    pairs = (
        (getattr(profile_card, "avatar_changed", None),
         getattr(title_bar, "_sync_avatar_from_profile", None)),
        (getattr(title_bar, "local_avatar_changed", None),
         getattr(profile_card, "sync_avatar_from_titlebar", None)),
    )
    for signal, slot in pairs:
        connect = getattr(signal, "connect", None)
        if not callable(connect) or not callable(slot):
            continue
        try:
            connect(slot, type=Qt.ConnectionType.UniqueConnection)
        except TypeError as exc:
            # Only the known duplicate is benign; do not hide a broken slot.
            if str(exc) != "connection is not unique":
                raise


class VutideTitleBar(FluentTitleBar):
    """保留 Fluent 窗口控制的接待工作台顶栏。"""

    local_avatar_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("main-shell-titlebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(75)
        for widget in (self.iconLabel, self.titleLabel):
            self.hBoxLayout.removeWidget(widget)
            widget.hide()

        self.hBoxLayout.setContentsMargins(20, 0, 0, 0)
        self.hBoxLayout.setSpacing(20)
        brand = QWidget(self)
        self._brand_widget = brand
        brand.setObjectName("main-shell-brand")
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(8)
        logo = QLabel(brand)
        self._brand_logo = logo
        logo.setFixedHeight(36)
        pm = QPixmap(str(Path(__file__).resolve().parents[1] / "icon" / "vutide_brand_long.png"))
        self._brand_logo_pixmaps = {height: pm.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
                                    for height in (12, 14, 16, 24, 36)}
        logo.setPixmap(self._brand_logo_pixmaps[36])
        brand_layout.addWidget(logo)
        # 值班状态只保留右侧横幅一处（2026-11-12 用户截图「这两个为什么会在这个位置」）：
        # 原 logo 旁的「值班中 X/Y·Z%」与右上角横幅读同一份 fleet 数据、画了两遍，
        # 信息重复且分散两端；合并后由 _status_banner 独自承担（可点击、三态配色）。
        self._health_timer = QTimer(self)
        self._health_timer.setInterval(10000)
        self._health_timer.timeout.connect(self._refresh_health)
        self._health_timer.start()
        self._refresh_health()
        self.hBoxLayout.insertWidget(0, brand, 0, Qt.AlignmentFlag.AlignVCenter)
        # OneDesk 风格横幅位（brand 与 shortcuts 之间）：不放营销假文案，
        # 而是真实车队状态横幅——有店铺未值班时醒目提示，点击直达店铺管理。
        self._status_banner = QPushButton("", self)
        self._status_banner.setObjectName("main-shell-banner")
        self._status_banner.setFlat(True)
        self._status_banner.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._status_banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self._status_banner.setFixedHeight(30)
        self._status_banner.clicked.connect(lambda: parent.open_tool("shop"))
        self._status_banner.hide()
        self.hBoxLayout.insertWidget(1, self._status_banner, 0, Qt.AlignmentFlag.AlignVCenter)

        shortcuts = QWidget(self)
        self._shortcuts_widget = shortcuts
        shortcut_layout = QHBoxLayout(shortcuts)
        shortcut_layout.setContentsMargins(0, 0, 0, 0)
        shortcut_layout.setSpacing(8)
        self.shortcut_buttons = {}
        self._shortcut_labels = {}
        self._overflow_actions = {}
        self._menu_aliases = {}
        self._alias_enabled = {}
        self._pending_menu_entries = None
        self._tools_ready = False
        self._active_section = None
        button_style = """
            QPushButton {
                background-color: transparent;
                color: #66758A;
                border: none;
                border-bottom: 3px solid transparent;
                border-radius: 0;
                padding: 6px 16px;
                outline: none;
            }
            QPushButton:hover {
                background-color: #EFF4FF;
                color: #2864E8;
            }
            QPushButton:pressed {
                background-color: #E0EBFF;
                color: #245ACE;
            }
            QPushButton:disabled {
                color: #9AA5B1;
                background-color: transparent;
            }
            QPushButton[shellActive="true"] {
                background-color: #E8F1FB;
                color: #4265F5;
                border-bottom: 3px solid #4265F5;
                font-weight: 600;
            }
        """
        self._shortcut_button_style = button_style
        self._shortcut_compact_style = button_style.replace("padding: 6px 16px;", "padding: 6px 4px;")
        self._shortcuts_compact = None
        for key, text in (("settings", "通用设置"), ("ai_management", "AI配置"), ("help", "使用说明书"), ("contact", "联系客服")):
            button = QPushButton(text, shortcuts)
            button.setObjectName("shell-shortcut-" + key)
            font = preferred_font(10)
            font.setPixelSize(14)
            button.setFont(font)
            button.setStyleSheet(button_style)
            button.setFixedHeight(75)
            button.setMinimumWidth(88)
            button.setFlat(True)
            button.setEnabled(False)
            button.clicked.connect(lambda checked=False, route=key: parent.open_tool(route))
            button.installEventFilter(self)
            shortcut_layout.addWidget(button)
            self.shortcut_buttons[key] = button
            self._shortcut_labels[key] = text
        # 2026-11-17 顶栏常驻「返回聊天」：左侧「更多功能」导航栏移除后，
        # 轻页面（套餐购买/算力消耗等）原有的侧栏底部返回入口一并消失，
        # 顶栏保留唯一的全局回聊天路径；参与溢出计算，窄窗口收进菜单。
        chat_button = QPushButton("返回聊天", shortcuts)
        chat_button.setObjectName("shell-shortcut-chat")
        chat_font = preferred_font(10)
        chat_font.setPixelSize(14)
        chat_button.setFont(chat_font)
        chat_button.setStyleSheet(button_style)
        chat_button.setFixedHeight(75)
        chat_button.setMinimumWidth(88)
        chat_button.setFlat(True)
        chat_button.setEnabled(False)
        chat_button.clicked.connect(lambda checked=False: parent._return_to_reception_chat())
        chat_button.installEventFilter(self)
        shortcut_layout.addWidget(chat_button)
        self.shortcut_buttons["chat"] = chat_button
        self._shortcut_labels["chat"] = "返回聊天"
        self.more_button = DropDownPushButton("更多功能", shortcuts)
        self._titlebar_font_timer = QTimer(self)
        self._titlebar_font_timer.setSingleShot(True)
        self._titlebar_font_timer.timeout.connect(self._layout_for_current_width)
        self.more_button.installEventFilter(self)
        self.more_button.setObjectName("shell-more-tools")
        self.more_button.setAccessibleName("更多功能")
        self.more_button.show()  # Retain access to the integrated product modules.
        self.more_button.setFixedHeight(38)
        self.more_button.setMinimumWidth(104)
        self.more_button.setFlat(True)
        self.more_button.setEnabled(False)
        self.more_menu = RoundMenu(parent=self.more_button)
        self.more_menu.aboutToHide.connect(self._menu_closing)
        self.more_menu.installEventFilter(self)
        self.more_menu.view.installEventFilter(self)
        self.more_button.setMenu(self.more_menu)
        self.more_actions = {}
        # Show the existing overflow menu only when the window is too narrow.
        shortcut_layout.addWidget(self.more_button)
        self.more_button.hide()
        self.hBoxLayout.insertWidget(1, shortcuts, 0, Qt.AlignmentFlag.AlignVCenter)
        # With the overflow button gone, push the shortcut row right so the
        # header breathes instead of hugging the brand block.
        self.hBoxLayout.insertSpacing(1, 32)
        self._brand_gap = self.hBoxLayout.itemAt(1)

        # Right side: user profile (OneDesk style)
        user_widget = QWidget(self)
        self._user_widget = user_widget
        user_widget.setObjectName("main-shell-user")
        user_widget.setAccessibleName("本地工作台，账户信息未接入")
        user_widget.setToolTip("当前未接入工作台账户信息")
        user_layout = QHBoxLayout(user_widget)
        user_layout.setContentsMargins(0, 0, 16, 0)
        user_layout.setSpacing(9)
        # Per-member gradient avatar (色相由手机号派生，每个会员不同).
        from ui.membership_avatar import MemberAvatar
        user_avatar = MemberAvatar(user_widget)
        self._user_avatar = user_avatar
        user_avatar.setAccessibleName("会员头像")
        # 点击头像弹出账号菜单面板（2026-11-12 用户截图「账号改到这里」）：
        # 面板内含头像（可点换内置头像）、账号/到期、套餐配额、充值/切换/退出。
        user_avatar.clicked.connect(self._open_account_menu)
        self._custom_avatar = self._load_custom_avatar()
        self._apply_local_avatar()
        # Quota ring badge (membership): remaining daily quota as a
        # conical-gradient arc with the percentage centered; hidden until
        # a quota snapshot arrives so local mode keeps the old look.
        from ui.membership_quota_badge import QuotaRingBadge
        self._quota_badge = QuotaRingBadge(user_widget)
        self._quota_badge.hide()
        self._quota_has_data = False
        # Full status text stays as the accessibility/tooltip carrier but
        # leaves the layout: the visible header now shows member identity
        # (avatar + nickname + expiry) instead of the long quota string.
        user_name = QLabel("本地工作台", user_widget)
        self._user_name = user_name
        user_name.setObjectName("shell-user-label")
        self._user_status_raw = "本地工作台"
        self._refreshing_user_status = False
        user_name.installEventFilter(self)
        user_name.setStyleSheet("color: #142235; font-size: 14px; background: transparent;")
        user_name.move(-5000, -5000)
        user_name.show()
        # Visible identity, two lines with a deliberate rhythm against the
        # 64px avatar: membership expiry on top (12.5px, 500) and the honest
        # version placeholder below (10.5px, grey). 2px apart so the pair
        # optically centres on the avatar's midline.
        user_expiry = QLabel("本地模式", user_widget)
        self._user_expiry = user_expiry
        user_expiry.setObjectName("shell-user-expiry")
        user_expiry.setStyleSheet(
            "color: #334155; font-size: 12px; font-weight: 500;"
            " background: transparent;")
        version_label = QLabel(APP_VERSION, user_widget)
        self._version_label = version_label
        version_label.setObjectName("shell-version-label")
        version_label.setStyleSheet(
            "color: #9AA5B1; font-size:12px; background: transparent;")
        identity_layout = QVBoxLayout()
        identity_layout.setContentsMargins(0, 0, 0, 0)
        identity_layout.setSpacing(2)
        identity_layout.addWidget(user_expiry)
        identity_layout.addWidget(version_label)
        # Host keeps the pair at its natural height; without the stretch pair
        # the vertical box stretches both labels to the avatar's 64px and the
        # two lines drift apart.
        identity_host = QWidget(user_widget)
        identity_host.setObjectName("main-shell-identity")
        host_layout = QVBoxLayout(identity_host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.setSpacing(0)
        host_layout.addStretch(1)
        host_layout.addLayout(identity_layout)
        host_layout.addStretch(1)
        user_layout.addWidget(user_avatar)
        user_layout.addWidget(identity_host, 0, Qt.AlignmentFlag.AlignVCenter)
        # Badge leads the avatar so the quota state reads before identity.
        user_layout.insertWidget(0, self._quota_badge)
        # Keep the account block after the shortcut group, as in the reference
        # workspace; resolve the index so the spacer remains independent.
        self.hBoxLayout.insertWidget(self.hBoxLayout.indexOf(shortcuts) + 1,
                                     user_widget, 0, Qt.AlignmentFlag.AlignVCenter)

        self._apply_shell_style()

    def _apply_shell_style(self):
        self.setStyleSheet("""
            VutideTitleBar#main-shell-titlebar { background: #FFFFFF; border-bottom: 1px solid #E2E7EF; }
            QWidget#main-shell-brand { background: transparent; }
            QWidget#main-shell-brand QLabel { color: #142235; background: transparent; }
            QWidget#main-shell-user { background: transparent; }
        """)

    def _refresh_health(self):
        """值班健康度：fleet JSON 的 ready/total，真实数据，10s 周期刷新。

        仅在取得有效的值班统计后展示横幅。
        """
        try:
            path = Path(__file__).resolve().parents[1] / "runtime" / "reception_fleet_status.json"
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            updated = datetime.fromisoformat(data["updated_at_utc"])
            age = (datetime.now(timezone.utc) - updated).total_seconds()
            # The reporter writes a heartbeat about every six seconds.
            if data.get("host_state") != "running" or not 0 <= age <= 20:
                raise ValueError("fleet status is not current")
            fleet = data.get("fleet") or {}
            ready = fleet.get("ready")
            total = fleet.get("total")
            if type(ready) is not int or type(total) is not int or not 0 <= ready <= total:
                raise ValueError("invalid fleet counts")
            self._refresh_banner(ready, total, fleet.get("phase", ""))
        except Exception:
            self._refresh_banner(0, 0, "")

    def _refresh_banner(self, ready, total, phase):
        banner = getattr(self, "_status_banner", None)
        if banner is None:
            return
        try:
            if total > 0 and ready < total:
                off = total - ready
                banner.setText("  值班中 %d/%d · %d 家未值班 · 点击处理  " % (ready, total, off))
                banner.setStyleSheet(
                    "QPushButton#main-shell-banner { background:#FDF3E7; color:#B87514;"
                    " border:1px solid #F3D9A8; border-radius:15px; font-size:12px; padding:0 4px; }"
                    "QPushButton#main-shell-banner:hover { background:#FBE9CB; }")
                banner.setToolTip("有 %d 家店铺未值班（fleet phase=%s），点击进入店铺管理处理。" % (off, phase))
                self._banner_has_data = True
            elif total > 0:
                banner.setText("  全部 %d 家值班中  " % total)
                banner.setStyleSheet(
                    "QPushButton#main-shell-banner { background:#EAF6EF; color:#2E7D4F;"
                    " border:1px solid #C6E7D2; border-radius:15px; font-size:12px; padding:0 4px; }"
                    "QPushButton#main-shell-banner:hover { background:#DDF0E3; }")
                banner.setToolTip("全部 %d 家店铺值班中（fleet phase=%s）。" % (total, phase))
                self._banner_has_data = True
            else:
                self._banner_has_data = False
            # 显隐由 _layout_titlebar 按窗口宽度决定，避免横幅挤占窄窗口
            # 导航/焦点（这是 OneDesk 顶栏的牺牲顺序：横幅最先退场）。
            self._layout_titlebar(self.width())
        except Exception:
            pass

    def set_user_status(self, text):
        """Membership panel label (quota snapshot summary or 本地模式)."""
        try:
            self._user_status_raw = str(text)
            self._user_widget.setToolTip("会员额度状态：" + self._user_status_raw)
            self._user_widget.setAccessibleName("账户状态：" + self._user_status_raw)
            self._update_user_status_display()
        except Exception:
            pass

    def set_quota_usage(self, used, limit, plan="", detail=""):
        """Update the ring badge (hidden entirely in local mode)."""
        try:
            badge = getattr(self, "_quota_badge", None)
            if badge is None:
                return
            if limit is None or int(limit or 0) <= 0:
                self._quota_has_data = False
                badge.set_local_mode()
                badge.hide()
                return
            self._quota_has_data = True
            badge.set_quota_usage(used, limit, plan=plan, detail=detail)
            badge.updateGeometry()
            # Visibility is resolved by the responsive layout so narrow
            # windows can drop the ring before navigation breaks.
            self._layout_titlebar(self.width())
        except Exception:
            pass

    def set_member_profile(self, phone="", plan="", expires_at=0, expires_text="", cached=False):
        """Visible header identity: avatar, membership expiry and version.

        expires_text wins when the caller already formatted it (e.g. offline
        cache); otherwise it is derived from expires_at. cached=True labels the
        values as offline so the header never presents stale data as live.
        """
        try:
            expiry = getattr(self, '_user_expiry', None)
            avatar = getattr(self, '_user_avatar', None)
            if expiry is None or avatar is None:
                return
            digits = ''.join(ch for ch in str(phone or '') if ch.isdigit())
            if not digits:
                # Local mode: neutral placeholder identity (or a chosen built-in avatar).
                self._apply_local_avatar()
                expiry.setText('本地模式')
                window = self.window()
                if hasattr(window, "_update_membership_banner"):
                    window._update_membership_banner('', expires_at=0)
                self._user_widget.setToolTip('当前未接入工作台账户信息；点击头像可更换内置头像')
                self._user_widget.setAccessibleName('本地工作台，账户信息未接入')
                self._layout_titlebar(self.width())
                return
            avatar.set_member(digits, '会')
            text = str(expires_text or '').strip() or self._membership_expiry_text(expires_at)
            expiry.setText(text)
            label = ('会员 %s' % digits[-4:]) + (' · ' + plan if plan else '')
            suffix = '（离线缓存）' if cached else ''
            self._user_widget.setToolTip('%s · %s%s' % (label, text, suffix))
            self._user_widget.setAccessibleName(label + ' ' + text)
            window = self.window()
            if hasattr(window, "_update_membership_banner"):
                window._update_membership_banner(digits, plan, expires_at, cached)
            self._layout_titlebar(self.width())
        except Exception:
            pass

    # ---- 内置客服头像 -----------------------------------------------------

    def _user_profile_path(self):
        return Path(__file__).resolve().parents[1] / "runtime" / "user_profile.json"

    def _load_custom_avatar(self):
        """读取已选内置头像文件名；无效/未选返回 None。

        2026-11-14 起走 ui/avatar_prefs.py 共享模块（设置页「用户信息」
        卡与顶栏共用同一份 user_profile.json，含 nickname 键）。
        """
        try:
            from ui.avatar_prefs import load_custom_avatar
            return load_custom_avatar()
        except Exception:
            return None

    def _save_custom_avatar(self, name):
        try:
            from ui.avatar_prefs import save_custom_avatar
            return bool(save_custom_avatar(name))
        except Exception:
            return False

    def _apply_local_avatar(self):
        """本地模式下应用已选头像；无选择则回退「客」字占位。"""
        avatar = getattr(self, "_user_avatar", None)
        if avatar is None:
            return
        name = getattr(self, "_custom_avatar", None)
        if name:
            from ui.avatar_picker import avatar_path
            path = avatar_path(name)
            if path:
                avatar.set_image(path)
                avatar.setToolTip("客服头像：" + name + "（点击更换）")
                return
            self._custom_avatar = None
        avatar.set_placeholder("客")
        avatar.setToolTip("点击更换客服头像")

    def _open_account_menu(self):
        """点击头像：弹出账号菜单面板（头像/套餐/充值/切换/退出）。"""
        from ui.account_menu import AccountMenu
        menu = AccountMenu(
            parent=self,
            on_change_avatar=self._change_avatar,
            on_switch_account=self._switch_account)
        menu.identity_changed.connect(self._refresh_identity_display)
        # 弹在头像正下方（标题栏内）。
        avatar = getattr(self, "_user_avatar", None)
        if avatar is not None:
            pos = avatar.mapToGlobal(avatar.rect().bottomLeft())
            menu.adjustSize()
            menu.move(pos.x() - 10, pos.y() + 8)
        menu.exec()

    def _change_avatar(self):
        """弹出内置头像选择器（账号菜单头像触发），选完即生效并持久化。"""
        from PyQt6.QtWidgets import QDialog
        from ui.avatar_picker import AvatarPicker
        picker = AvatarPicker(current_name=getattr(self, "_custom_avatar", None), parent=self)
        if picker.exec() == QDialog.DialogCode.Accepted:
            name = picker.result_name()
            if not self._save_custom_avatar(name):
                InfoBar.warning("头像保存状态未确认", "界面暂未更新，请检查本地资料后重试。",
                                orient=Qt.Orientation.Horizontal, isClosable=True,
                                position=InfoBarPosition.TOP, duration=3000, parent=self)
                return
            self._custom_avatar = name
            self._apply_local_avatar()
            self.local_avatar_changed.emit(name)

    def _sync_avatar_from_profile(self):
        """设置页「用户信息」卡更换头像/恢复默认后同步顶栏头像。"""
        self._custom_avatar = self._load_custom_avatar()
        self._apply_local_avatar()

    def _switch_account(self):
        """退出当前会话并重新弹出登录对话框（切换账号）。"""
        try:
            from core.quota_client import quota_client
            quota_client().logout()
        except Exception:
            pass
        try:
            from ui.membership_login import ensure_membership_login
            ensure_membership_login(self)
        except Exception:
            pass
        self._refresh_identity_display()

    def _refresh_identity_display(self):
        """按当前登录态刷新顶栏身份（会员/本地）与配额环。"""
        try:
            from core.quota_client import quota_client
            client = quota_client()
            info = client.profile_info() or {}
            if client.logged_in():
                self.set_member_profile(
                    phone=client.phone(), plan=info.get("plan", ""),
                    expires_at=info.get("expires_at", 0),
                    expires_text="", cached=bool(info.get("cached")))
                self.set_quota_usage(info.get("used_today"), info.get("daily_limit"),
                                     plan=info.get("plan", ""))
            else:
                self.set_member_profile()
                self.set_quota_usage(0, None)
        except Exception:
            self.set_member_profile()
            self.set_quota_usage(0, None)

    @staticmethod
    def _membership_expiry_text(expires_at):
        try:
            import datetime
            ts = float(expires_at or 0)
            if ts <= 0:
                return '长期有效'
            when = datetime.datetime.fromtimestamp(ts)
            now = datetime.datetime.now()
            if (when - now).days > 365 * 5:
                return '长期有效'
            if when < now:
                if when.year == now.year:
                    return '已于 %02d-%02d 到期' % (when.month, when.day)
                return '已于 %04d-%02d-%02d 到期' % (when.year, when.month, when.day)
            if when.year == now.year:
                return '到期 %02d-%02d' % (when.month, when.day)
            return '到期 %04d-%02d-%02d' % (when.year, when.month, when.day)
        except Exception:
            return '长期有效'

    def _update_user_status_display(self):
        """Elide only when needed; expose the complete unchanged status."""
        if (getattr(self, '_refreshing_user_status', False)
                or any(not hasattr(self, name) for name in
                       ('_user_name', '_user_avatar', '_user_widget', '_brand_gap', '_shortcuts_widget'))):
            return
        self._refreshing_user_status = True
        try:
            label = self._user_name
            raw = getattr(self, '_user_status_raw', '本地工作台')
            # Reserve the real controls, brand and shortcut size hints before
            # allocating the remaining width to account status. This keeps
            # the full value accessible without covering actionable controls.
            outer = self.hBoxLayout.contentsMargins()
            user_layout = self._user_widget.layout()
            user_margins = user_layout.contentsMargins()
            # The status carrier label is hidden; reserve just the avatar and
            # ring so its elide budget stays independent of the identity chip.
            badge = getattr(self, '_quota_badge', None)
            badge_w = (badge.width() if badge is not None and badge.isVisible()
                       else 0)
            fixed_user = (self._user_avatar.width() + badge_w
                          + (2 if badge_w else 1) * user_layout.spacing()
                          + user_margins.left() + user_margins.right())
            controls = self.hBoxLayout.itemAt(self.hBoxLayout.count() - 1)
            controls_width = controls.minimumSize().width() if controls is not None else 138
            reserved = (max(20, outer.left()) + outer.right()
                        + self._brand_widget.minimumSizeHint().width()
                        + self._brand_gap.sizeHint().width()
                        + 3 * max(20, self.hBoxLayout.spacing()) + fixed_user
                        + self._shortcuts_widget.sizeHint().width() + controls_width)
            cap = max(24, self.width() - reserved)
            metrics = label.fontMetrics()
            shown = metrics.elidedText(raw, Qt.TextElideMode.ElideRight, cap) if metrics.horizontalAdvance(raw) > cap else raw
            target = min(cap, max(1, metrics.horizontalAdvance(shown)))
            if label.minimumWidth() != target:
                label.setMinimumWidth(0)
                label.setMaximumWidth(cap)
                label.setMinimumWidth(target)
            elif label.maximumWidth() != cap:
                label.setMaximumWidth(cap)
            if label.text() != shown:
                label.setText(shown)
            label.setAccessibleName(raw)
            label.setToolTip('完整账户状态：' + raw)
        finally:
            self._refreshing_user_status = False

    def set_menu_entries(self, entries):
        if self.more_menu.isVisible():
            self._pending_menu_entries = list(entries)
            return
        self.more_menu.clear()
        self.more_actions = {}
        self._overflow_actions = {}
        self._menu_aliases = {}
        self._alias_enabled = {}
        for entry in entries:
            key, label, callback = entry[:3]
            alias = entry[3] if len(entry) > 3 else None
            action = Action(label, self.more_menu)
            action.triggered.connect(lambda checked=False, callback=callback: callback())
            self.more_menu.addAction(action)
            self.more_actions[key] = action
            if alias in self.shortcut_buttons:
                self._menu_aliases[alias] = action
        self._sync_overflow_actions()

    def set_tools_ready(self):
        self._tools_ready = True
        for button in self.shortcut_buttons.values():
            button.setEnabled(True)
        self._sync_overflow_actions()
        self._layout_for_current_width()

    def _menu_closing(self):
        # RoundMenu is still visible during aboutToHide; mutate its backing
        # QListWidget only after the popup has actually closed.
        QTimer.singleShot(0, self._sync_overflow_actions)

    def _sync_overflow_actions(self):
        if self.more_menu.isVisible():
            return
        if self._pending_menu_entries is not None:
            entries, self._pending_menu_entries = self._pending_menu_entries, None
            self.set_menu_entries(entries)
            return
        hidden = {key for key, button in self.shortcut_buttons.items() if button.isHidden()}
        needed = hidden - set(self._menu_aliases)
        for key, action in self._menu_aliases.items():
            if key in hidden:
                if key not in self._alias_enabled:
                    self._alias_enabled[key] = action.isEnabled()
                action.setEnabled(self._alias_enabled[key] and self.shortcut_buttons[key].isEnabled())
            elif key in self._alias_enabled:
                action.setEnabled(self._alias_enabled.pop(key))
        for key in tuple(self._overflow_actions):
            if key not in needed:
                action = self._overflow_actions.pop(key)
                self.more_menu.removeAction(action)
                action.deleteLater()
        for key in self.shortcut_buttons:
            if key in needed and key not in self._overflow_actions:
                label = self._shortcut_labels[key]
                if key == "ai_management" and self.more_actions:
                    label = "AI配置（定位当前店铺）"
                action = Action(label, self.more_menu)
                action.setEnabled(self.shortcut_buttons[key].isEnabled())
                action.triggered.connect(lambda checked=False, route=key: self.shortcut_buttons[route].click())
                self.more_menu.addAction(action)
                self._overflow_actions[key] = action
            elif key in self._overflow_actions:
                self._overflow_actions[key].setEnabled(self.shortcut_buttons[key].isEnabled())
        self.more_button.setEnabled(self._tools_ready and bool(self.more_actions or self._overflow_actions))
        self._sync_active_overflow()

    def _sync_active_overflow(self):
        section = self._active_section
        button = self.shortcut_buttons.get(section)
        if button is not None and button.isHidden():
            description = "更多功能，当前页面：" + self._shortcut_labels[section]
        else:
            description = "更多功能"
        self.more_button.setToolTip(description)
        self.more_button.setAccessibleName(description)

    def eventFilter(self, watched, event):
        if (watched is getattr(self, 'more_button', None)
                and event.type() == QEvent.Type.FontChange
                and hasattr(self, '_titlebar_font_timer')):
            self._titlebar_font_timer.start(0)
        if (watched is getattr(self, 'more_button', None)
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
                and watched.isEnabled() and not event.isAutoRepeat()):
            watched._showMenu()
            return True
        if (event.type() == QEvent.Type.FontChange
                and watched in getattr(self, 'shortcut_buttons', {}).values()):
            if self._shortcuts_compact:
                minimum = watched.fontMetrics().horizontalAdvance(watched.text()) + 12
                if watched.minimumWidth() != minimum:
                    watched.setMinimumWidth(minimum)
            self._shortcuts_widget.layout().invalidate()
            self._update_user_status_display()
        if (watched is getattr(self, '_user_name', None)
                and event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange)):
            self._update_user_status_display()
        if watched is getattr(self, "more_menu", None) and event.type() == QEvent.Type.Hide:
            QTimer.singleShot(0, self._sync_overflow_actions)
        if (watched is getattr(getattr(self, "more_menu", None), "view", None)
                and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)):
            item = watched.currentItem()
            for action in (*self.more_actions.values(), *self._overflow_actions.values()):
                if action.property("item") is item and item is not None and action.isEnabled():
                    self.more_menu.close()
                    action.trigger()
                    return True
        if event.type() == QEvent.Type.EnabledChange:
            for key, button in getattr(self, "shortcut_buttons", {}).items():
                if watched is button and key in getattr(self, "_overflow_actions", {}):
                    self._overflow_actions[key].setEnabled(button.isEnabled())
                    break
                if watched is button and key in getattr(self, "_alias_enabled", {}):
                    self._menu_aliases[key].setEnabled(self._alias_enabled[key] and button.isEnabled())
                    break
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_titlebar(event.size().width())

    def _layout_for_current_width(self):
        self._layout_titlebar(self.width())

    def _layout_titlebar(self, width):
        if not hasattr(self, "more_button") or not hasattr(self, "_user_widget"):
            return
        # Keep window controls and the real product identity visible. Reduce
        # spacing only when the menu itself would not fit, then move the
        # rightmost shortcuts into the existing menu as width shrinks.
        controls = self.hBoxLayout.itemAt(self.hBoxLayout.count() - 1)
        controls_width = controls.minimumSize().width() if controls is not None else 138
        # At exceptionally narrow window sizes preserve the logo, window
        # controls and navigation before the decorative metadata labels.
        narrow = width < 1100
        if self._shortcuts_compact != narrow:
            self._shortcuts_compact = narrow
            self._shortcuts_widget.layout().setSpacing(4 if narrow else 8)
            for button in self.shortcut_buttons.values():
                button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 12 if narrow else 88)
                button.setStyleSheet(self._shortcut_compact_style if narrow else self._shortcut_button_style)
        self._user_name.setVisible(True)
        self._user_widget.setVisible(True)
        # Identity chip shrinks with the window: the nickname/expiry column
        # and then the quota ring drop out before navigation loses space.
        # Keep the enlarged avatar on normal windows; very narrow windows
        # shrink it back so navigation and window controls never overflow.
        avatar_size = 64 if width >= 620 else 40
        if self._user_avatar.width() != avatar_size:
            self._user_avatar.setFixedSize(avatar_size, avatar_size)
            self._user_widget.layout().invalidate()
        self._user_expiry.setVisible(width >= 1040)
        self._version_label.setVisible(width >= 1040)
        self._quota_badge.setVisible(
            width >= 560 and getattr(self, '_quota_has_data', False))
        # 横幅（唯一值班状态位）窄窗口先退场，避免挤占导航。
        more_min = max(72, self.more_button.fontMetrics().horizontalAdvance("更多") + 24)
        logo_height = ((12 if more_min > 82 else 14 if more_min > 72 else 16)
                       if width < 500 else (24 if narrow else 36))
        if self._brand_logo.height() != logo_height:
            self._brand_logo.setFixedHeight(logo_height)
            self._brand_logo.setPixmap(self._brand_logo_pixmaps[logo_height])
        self._brand_widget.layout().invalidate()
        self._user_widget.layout().invalidate()
        self._update_user_status_display()
        brand_width = self._brand_widget.minimumSizeHint().width()
        # OneDesk 风格横幅：最先退场的元素。仅在足够宽的窗口且有真实
        # 车队数据时显示；其宽度计入布局，避免挤占导航与焦点。
        banner = getattr(self, "_status_banner", None)
        banner_visible = bool(banner is not None
                              and getattr(self, "_banner_has_data", False)
                              and width >= 1400)
        if banner is not None:
            banner.setVisible(banner_visible)
        banner_width = (banner.sizeHint().width() if banner_visible else 0)
        user_layout = self._user_widget.layout()
        user_margins = user_layout.contentsMargins()
        # Mirrors the visibility breakpoints above: badge 40 + avatar 36 +
        # spacing + identity column, so the route math never races sizeHint.
        if width >= 1040:
            identity_w = 40 + 9 + 64 + 9 + 92
        elif width >= 620:
            identity_w = 40 + 9 + 64
        elif width >= 560:
            identity_w = 40 + 9 + 40
        else:
            identity_w = 40
        user_width = identity_w + user_margins.left() + user_margins.right() + 16
        self.more_button.setText("更多" if width < 500 else "更多功能")
        self.more_button.setMinimumWidth(more_min if width < 500 else 104)
        self.more_button.setMaximumWidth(more_min if width < 500 else 16777215)
        more_width = max(self.more_button.minimumWidth(), self.more_button.sizeHint().width())
        more_width = min(more_width, self.more_button.maximumWidth())
        wide_fixed = 20 + 20 * 4 + brand_width + user_width + controls_width + banner_width
        compact = width < wide_fixed + more_width
        margin, spacing = (1, 1) if width < 500 else ((12, 8) if compact else (20, 20))
        self.hBoxLayout.setContentsMargins(margin, 0, 0, 0)
        self.hBoxLayout.setSpacing(spacing)
        self._brand_gap.changeSize(0 if compact else 32, 0)
        self.hBoxLayout.invalidate()
        # Preserve account and window controls; overflow rightmost routes only.
        buttons = list(self.shortcut_buttons.items())
        shortcut_gap = self._shortcuts_widget.layout().spacing()
        fixed = (margin + self.hBoxLayout.contentsMargins().right()
                 + brand_width + user_width + controls_width + banner_width
                 + self._brand_gap.sizeHint().width() + spacing * 3 + 8)
        available = max(0, width - fixed)
        widths = [max(button.minimumWidth(), button.sizeHint().width())
                  for _, button in buttons]
        total = sum(widths) + max(0, len(widths) - 1) * shortcut_gap
        visible_count = len(buttons)
        # The menu holds real routes even when shortcuts all fit.
        # Reserve its width in both expanded and compact layouts.
        if total + (shortcut_gap if buttons else 0) + more_width > available:
            visible_count = 0
            for n in range(len(buttons)):
                required = sum(widths[:n + 1]) + (n + 1) * shortcut_gap + more_width
                if required > available:
                    break
                visible_count = n + 1
        visible = {key for key, _ in buttons[:visible_count]}
        overflowing = visible_count < len(buttons)
        if self.more_menu.isVisible() and any(
            (key in visible) == button.isHidden() for key, button in buttons
        ):
            self.more_menu.close()
        focused_hidden = any(button.hasFocus() and key not in visible for key, button in buttons)
        self.more_button.setVisible(True)
        for key, button in buttons:
            button.setVisible(key in visible)
        self._sync_overflow_actions()
        if focused_hidden and overflowing:
            self.more_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._update_user_status_display()
        # Apply the new narrow-width allocation before the next paint; leaving
        # it pending can momentarily squeeze the fixed-size window controls.
        self.hBoxLayout.activate()
        self.buttonLayout.activate()

    def set_active_section(self, section):
        """Reflect the selected page without emitting clicks or changing routes."""
        self._active_section = section
        for key, button in self.shortcut_buttons.items():
            active = key == section
            if button.property("shellActive") != active:
                button.setProperty("shellActive", active)
                button.style().unpolish(button)
                button.style().polish(button)
                button.update()
        self._sync_active_overflow()


class _SettingsShellButton(QPushButton):
    """Keep keyboard-focused section buttons visible in a short rail."""

    def __init__(self, text, scroll, parent=None):
        super().__init__(text, parent)
        self._section_scroll = scroll

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._section_scroll.ensureWidgetVisible(self, 4, 4)


class MainWindow(FluentWindow):
    # ---- G-2 会员到期横幅（OneDesk TopBar 下方对照） ---------------------

    def _build_membership_banner(self):
        """顶栏下方的会员到期提醒条（原版 5 天阈值触发 + 立即续费）。

        数据与顶栏身份区同源（VutideTitleBar.set_member_profile 经
        self.window() 转发）：无账户/正常订阅时整条隐藏。widgetLayout
        首位（FluentWindow 内容区顶部）与原版横幅位置一致。
        """
        from PyQt6.QtWidgets import QHBoxLayout
        banner = QFrame(self)
        banner.setObjectName("membership-expiry-banner")
        layout = QHBoxLayout(banner)
        layout.setContentsMargins(16, 6, 16, 6)
        layout.setSpacing(10)
        message = QLabel("", banner)
        message.setObjectName("membership-expiry-text")
        message.setWordWrap(True)
        layout.addWidget(message, 1)
        renew = PushButton("立即续费", banner)
        renew.setObjectName("membership-renew-button")
        renew.setFixedHeight(28)
        # lambda 延迟绑定：_build 可被子类/测试宿主复用（此时方法已存在）。
        renew.clicked.connect(lambda: self._goto_renew())
        layout.addWidget(renew, 0, Qt.AlignmentFlag.AlignVCenter)
        banner.hide()
        self._membership_banner = banner
        self._membership_banner_text = message
        self._membership_banner_renew = renew
        self.widgetLayout.insertWidget(0, banner)

    def _update_membership_banner(self, phone, plan="", expires_at=0, cached=False):
        """三态：无账户/正常订阅隐藏；过期红色；≤5 天橙色（原版阈值）。"""
        banner = getattr(self, "_membership_banner", None)
        if banner is None:
            return
        digits = ''.join(ch for ch in str(phone or '') if ch.isdigit())
        expires_at = float(expires_at or 0)
        if not digits:
            banner.hide()
            return
        now = time.time()
        suffix = '（离线缓存）' if cached else ''
        if expires_at <= now:
            self._membership_banner_text.setText(
                '会员已过期，AI 自动回复已停止服务%s，续费后立即恢复' % suffix)
            banner.setStyleSheet(
                'QFrame#membership-expiry-banner { background:#FDECEC;'
                ' border:1px solid #F5B5B5; border-radius:6px; }'
                ' QLabel#membership-expiry-text { color:#B42318;'
                ' font-size:12.5px; background:transparent; }')
            banner.show()
            return
        days = (expires_at - now) / 86400.0
        if days <= 5:
            # 文案 1:1 对齐原版实拍（UIA 证据 2026-11-24：原版 3 天触发时
            # 为「会员仅剩 3 天到期，请及时续费，避免中断店铺接待。」）。
            self._membership_banner_text.setText(
                '会员仅剩 %.0f 天到期，请及时续费，避免中断店铺接待。%s' % (
                    max(1, round(days)), suffix))
            banner.setStyleSheet(
                'QFrame#membership-expiry-banner { background:#FDF3E7;'
                ' border:1px solid #F0C987; border-radius:6px; }'
                ' QLabel#membership-expiry-text { color:#B87514;'
                ' font-size:12.5px; background:transparent; }')
            banner.show()
            return
        banner.hide()

    def _goto_renew(self):
        try:
            view = getattr(self, 'membership_plans_view', None)
            if view is not None:
                self.switchTo(view)
        except Exception:
            pass

    def __init__(self, *, store_runtime_factory=None):
        if store_runtime_factory is not None and not callable(store_runtime_factory):
            raise ValueError("store_runtime_factory_must_be_callable")
        super().__init__()
        self._store_runtime_factory = store_runtime_factory
        self.setTitleBar(VutideTitleBar(self))
        # Both the navigation and the existing stacked pages start below the
        # same header; FluentWindow still owns their layout and page routing.
        self.hBoxLayout.setContentsMargins(0, 75, 0, 0)
        self.widgetLayout.setContentsMargins(0, 0, 0, 0)
        t = time.perf_counter()
        self.setWindowTitle('Vutide Agent')
        self.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "icon" / "vutide_customer_service.ico")))
        # 定期给 Chromium 后台小窗口加 Tool 样式（暂时关闭，导致启动崩溃）
        # self._fix_tool_timer = QTimer(self)
        # self._fix_tool_timer.timeout.connect(self._hide_aux_windows)
        # self._fix_tool_timer.start(2000)
        apply_theme(self)
        self.setMicaEffectEnabled(False)
        self.setCustomBackgroundColor("#F3F7FC", "#F3F7FC")
        # QMessageBox 弹窗白底黑字，避免深色主题下文字看不见
        self.setStyleSheet(self.styleSheet() + """
            QMessageBox { background-color: #FFFFFF; color: #1B2938; }
            QMessageBox QLabel { color: #1B2938; background: transparent; }
            QMessageBox QPushButton { background: #4265F5; color: white; border: none; padding: 6px 16px; border-radius: 4px; min-width: 60px; }
            QMessageBox QPushButton:hover { background: #1A75E0; }
        """)
        # Fluent's window/theme setup may replace the title-bar stylesheet.
        self.titleBar._apply_shell_style()
        self.logger = get_logger("MainWindow")
        self.logger.info(f"  基础属性初始化: {time.perf_counter()-t:.2f}s")

        # Startup belongs to the constructor, never to the disabled auxiliary
        # Chromium-window helper below. Otherwise Qt opens an empty default box.
        for name in ("knowledge_view", "chat_learning_view", "monitor_view", "keyword_manager_view",
                     "user_manager_view", "log_view", "settingInterface", "customer_workspace_view",
                     "native_reception_view", "reception_shop_manager_view", "reception_help_view",
                     "manual_view",
                     "reception_strategy_editor_view", "reception_shop_settings_view", "review_recovery_view",
                     "compensation_policy_view", "auto_reply_policy_view", "reception_pacing_view",
                     "learning_workspace_view"):
            setattr(self, name, None)
        self._views_loaded = False
        self._views_loading = False
        self._views_failed = False
        self._closing = False
        self.stackedWidget.currentChanged.connect(self._sync_shell_navigation)
        self._startup_page = QFrame(self)
        self._startup_page.setObjectName("startup-status")
        startup_layout = QVBoxLayout(self._startup_page)
        self._startup_status = QLabel("正在加载店铺接待与配置…")
        self._startup_status.setWordWrap(True)
        self._startup_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        startup_layout.addWidget(self._startup_status)
        self.stackedWidget.addWidget(self._startup_page)
        self.stackedWidget.setCurrentWidget(self._startup_page)
        self._build_membership_banner()
        self.initWindow()
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self.lazy_load_views)
        self._startup_timer.start(200)

    def _hide_aux_windows(self):
        """给 Chromium 后台小窗口加 Tool 样式，不让它们出现在任务栏。"""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            import ctypes.wintypes as w
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_APPWINDOW = 0x00040000
            WENUM = ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)
            my_pid = kernel32.GetCurrentProcessId()
            def cb(h, l):
                if user32.IsWindowVisible(h):
                    p = w.DWORD(); user32.GetWindowThreadProcessId(h, ctypes.byref(p))
                    if p.value == my_pid:
                        r = w.RECT(); user32.GetWindowRect(h, ctypes.byref(r))
                        size = (r.right-r.left, r.bottom-r.top)
                        # 只改小窗口（<200x100），不动主窗口
                        if 0 < size[0] < 200 and 0 < size[1] < 100:
                            ex = user32.GetWindowLongPtrW(h, GWL_EXSTYLE)
                            ex = ex & ~WS_EX_APPWINDOW
                            ex = ex | WS_EX_TOOLWINDOW
                            user32.SetWindowLongPtrW(h, GWL_EXSTYLE, ex)
                return True
            user32.EnumWindows(WENUM(cb), 0)
        except Exception:
            pass

    def lazy_load_views(self):
        """延迟加载各个视图，提高启动速度"""
        if self._views_loaded or self._views_loading or self._views_failed or self._closing:
            return
        self._startup_timer.stop()
        self._views_loading = True
        try:
            self._load_views()
            self._views_loaded = True
            self.stackedWidget.removeWidget(self._startup_page)
            self._startup_page.deleteLater()
            # 数据概览菜单项现在指向仪表盘，但启动仍默认进入客户接待页，
            # 避免 removeWidget 后 QStackedWidget 自动落在第一个注册页（仪表盘）。
            if self.native_reception_view is not None:
                self.switchTo(self.native_reception_view)
        except Exception:
            self._views_failed = True
            self.logger.exception("主窗口页面加载失败")
            self._startup_status.setText("页面加载未完成，请关闭后重新打开客户端。\n详细错误已写入应用日志，现有店铺登录资料未清除。")
            self.stackedWidget.setCurrentWidget(self._startup_page)
        finally:
            self._views_loading = False

    def _load_views(self):
        t0 = time.perf_counter()
        # 局部按需导入，减少启动时的重依赖加载
        t = time.perf_counter()
        from ui.auto_reply_ui import AutoReplyUI
        self.logger.info(f"  import AutoReplyUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        from ui.keyword_ui import KeywordManagerWidget
        self.logger.info(f"  import KeywordManagerWidget: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        from ui.log_ui import LogUI
        self.logger.info(f"  import LogUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        from ui.setting_ui import SettingUI
        self.logger.info(f"  import SettingUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        from ui.Knowledge_ui import KnowledgeUI
        from ui.chat_learning_ui import ChatLearningUI
        from ui.customer_workspace import CustomerWorkspaceUI
        from ui.learning_workspace import LearningWorkspaceUI
        from ui.native_reception import NativeReceptionUI
        from ui.reception_strategy_editor import ReceptionStrategyEditorUI
        from ui.reception_shop_settings import ReceptionShopSettingsUI
        from ui.review_recovery_ui import ReviewRecoveryUI
        from ui.compensation_policy_ui import CompensationPolicyUI
        from ui.auto_reply_policy_ui import AutoReplyPolicyUI
        self.logger.info(f"  import KnowledgeUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        self.monitor_view = AutoReplyUI(self, automatic_restore=False)
        # Retain only the existing manual-review dialog service. Store login
        # and reception now have one entry in the native workbench.
        self.monitor_view.hide()
        self.logger.info(f"  AutoReplyUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        self.keyword_manager_view = KeywordManagerWidget(self)
        self.logger.info(f"  KeywordManagerWidget: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        self.log_view = LogUI(self)
        self.monitor_view.set_log_panel(self.log_view)
        self.logger.info(f"  LogUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        self.knowledge_view = KnowledgeUI(self)
        self.chat_learning_view = ChatLearningUI(self)
        self.customer_workspace_view = CustomerWorkspaceUI(self)
        self.customer_workspace_view.setObjectName("AI辅助记录")
        self.learning_workspace_view = LearningWorkspaceUI(self)
        from ui.reception_store_factory import create_store_reception_bundle
        self.native_reception_view = NativeReceptionUI(self, enable_cache_observer=True,
            import_legacy=False,
            store_runtime_factory=(self._store_runtime_factory if self._store_runtime_factory is not None
                                   else create_store_reception_bundle))
        attach_review_host = getattr(self.learning_workspace_view, 'set_reception_host', None)
        if callable(attach_review_host):
            attach_review_host(self.native_reception_view)
        from ui.reception_shop_manager import ReceptionShopManagerUI
        self.reception_shop_manager_view = ReceptionShopManagerUI(self.native_reception_view, self)
        self.reception_shop_manager_view.activate_reception.connect(lambda: self.switchTo(self.native_reception_view))
        # OneDesk 1:1：店铺卡「策略」先弹绑定对话框（在切换到列表页之前）。
        # getattr 防御：壳测试的 stub shop_manager 无该信号时不连。
        binding_signal = getattr(self.reception_shop_manager_view,
                                 "store_binding_requested", None)
        if binding_signal is not None:
            binding_signal.connect(
                lambda sid: self.reception_strategy_editor_view.open_shop_binding_dialog(sid))
        from ui.reception_dashboard import ReceptionDashboard
        self.reception_dashboard_view = ReceptionDashboard(self.native_reception_view, self)
        self.reception_dashboard_view.enter_reception.connect(self._return_to_reception_chat)
        self.reception_dashboard_view.open_shop.connect(self._open_dashboard_shop)
        self.reception_dashboard_view.open_pending_reviews.connect(self._open_pending_reviews)
        from ui.reception_help import ReceptionHelpUI
        self.reception_help_view = ReceptionHelpUI(self)
        self.reception_help_view.return_requested.connect(self._return_to_reception_chat)
        self.reception_strategy_editor_view = ReceptionStrategyEditorUI(self.native_reception_view, self)
        self.reception_strategy_editor_view.rules_changed.connect(self.native_reception_view.pause_native_auto)
        product_strategy_signal = getattr(self.knowledge_view, 'product_strategy_requested', None)
        if product_strategy_signal is not None:
            product_strategy_signal.connect(self._open_product_strategy)
        self.reception_shop_settings_view = ReceptionShopSettingsUI(self.native_reception_view, self)
        self.reception_shop_settings_view.changed.connect(self.native_reception_view.pause_native_scope)
        self.review_recovery_view = ReviewRecoveryUI(self)
        from ui.reply_quality_ui import ReplyQualityUI
        self.reply_quality_view = ReplyQualityUI(self)
        # 会员购买闭环（内置导航页，不弹窗）：套餐购买 + 我的订单
        from ui.membership_plans import MembershipPlansView
        from ui.membership_orders import MembershipOrdersView
        self.membership_plans_view = MembershipPlansView(self)
        self.membership_orders_view = MembershipOrdersView(self)
        # OneDesk 三个轻页面 1:1（算力消耗明细/邀请有奖/联系我们）
        from ui.onedesk_light_pages import (ContactUsView, InviteRewardView,
                                            PowerUsageView)
        self.power_usage_view = PowerUsageView(self)
        self.invite_reward_view = InviteRewardView(self)
        self.contact_us_view = ContactUsView(self)
        # 使用说明书（OneDesk helpcentercontrol 1:1，12 章目录+详情）。
        from ui.manual_page import ManualPage
        self.manual_view = ManualPage(self)
        back_btn = getattr(self.manual_view, "back_btn", None)
        if back_btn is not None:
            back_btn.clicked.connect(self._return_to_reception_chat)
        self.compensation_policy_view = CompensationPolicyUI(self)
        self.auto_reply_policy_view = AutoReplyPolicyUI(self)
        from ui.reception_pacing_ui import ReceptionPacingUI
        self.reception_pacing_view = ReceptionPacingUI(self, reception_host=self.native_reception_view)
        self.logger.info(f"  KnowledgeUI: {time.perf_counter()-t:.2f}s")
        t = time.perf_counter()
        self.settingInterface = SettingUI(self)
        # 设置页「用户信息」卡更换头像/恢复默认 → 同步顶栏头像（头像
        # 方法族在 VutideTitleBar 上，MainWindow 经 titleBar 转发）。
        profile_card = getattr(self.settingInterface, "user_profile_card", None)
        _wire_profile_avatar_sync(self.titleBar, profile_card)
        self.logger.info(f"  SettingUI: {time.perf_counter()-t:.2f}s")

        # 初始化导航
        self.initNavigation()
        self.native_reception_view.tool_requested.connect(self.open_tool)
        self.titleBar.set_tools_ready()
        # 延迟切换到接待页面，确保所有布局完成后显示接待界面
        QTimer.singleShot(500, self._show_initial_reception)
        # All store creation, login and deletion lives in native reception.
        self.logger.info(f"延迟视图初始化耗时: {time.perf_counter() - t0:.2f}s")

    def _show_initial_reception(self):
        """Complete startup only while the user is still on the loading page.

        The loading page is removed by ``lazy_load_views``, which then switches
        to the reception page; this timer only catches the case where loading
        finished late and the user has not navigated anywhere yet. It must not
        pull the user back from a configuration page they already opened.
        """
        if (not self._closing
                and self.stackedWidget.currentWidget() is self._startup_page
                and self.native_reception_view is not None):
            self.switchTo(self.native_reception_view)

    def _open_pending_reviews(self):
        workspace = self.learning_workspace_view
        sequence = self._navigation_sequence + 1
        self.switchTo(workspace)
        if (not sip.isdeleted(self) and not sip.isdeleted(workspace)
                and self._navigation_sequence == sequence
                and self.stackedWidget.currentWidget() is workspace):
            workspace.open_pending_reviews()

    def _open_dashboard_shop(self, session_id):
        """Open the dashboard's selected shop after reaching reception."""
        reception = self.native_reception_view
        if not session_id or reception is None or sip.isdeleted(reception):
            return
        expected_sequence = getattr(self, "_navigation_sequence", 0) + 1
        self._return_to_reception_chat()
        if (not sip.isdeleted(self) and not sip.isdeleted(reception)
                and self._navigation_sequence == expected_sequence
                and self.native_reception_view is reception
                and self.stackedWidget.currentWidget() is reception):
            reception.open_session(session_id)

    # 初始化导航栏
    def initNavigation(self):
        # Business settings remain available; obsolete login/store pages do
        # not appear in either navigation surface.
        navigation = self.navigationInterface
        navigation.setReturnButtonVisible(False)
        navigation.setMenuButtonVisible(False)
        # REA ManageControl: configuration menu ColumnDefinition.Width = 200.
        navigation.setExpandWidth(200)
        navigation.setMinimumWidth(200)
        policy = navigation.sizePolicy()
        policy.setRetainSizeWhenHidden(False)
        navigation.setSizePolicy(policy)
        navigation.setCollapsible(False)
        navigation.expand(False)
        panel = navigation.panel
        panel.topLayout.setSpacing(4)
        panel.scrollLayout.setSpacing(4)
        panel.bottomLayout.setSpacing(4)
        self.configuration_heading = QLabel("AI配置", panel)
        self.configuration_heading.setObjectName("configuration-heading")
        self.configuration_heading.setStyleSheet("font-size:18px;font-weight:600;color:#142235;padding:24px 0 20px 20px;")
        panel.topLayout.insertWidget(0, self.configuration_heading)
        # 「返回设置分区」已迁至 SettingUI 自身（setupUI）：侧栏按页面区分
        # 后 navigationInterface 在 settings 页不可见，宿主在 panel 里的
        # 返回按钮永远无法显示——override 语义失去唯一表达入口。
        self.return_to_chat_button = PushButton("返回聊天", panel)
        self.return_to_chat_button.setObjectName("return-to-chat")
        self.return_to_chat_button.setIcon(QIcon(str(Path(__file__).resolve().parents[1] / "icon/onedesk_icons/back.png")))
        self.return_to_chat_button.setFixedHeight(36)
        self.return_to_chat_button.setStyleSheet("font-size:14px;background:transparent;border:0;color:#142235;")
        self.return_to_chat_button.clicked.connect(self._return_to_reception_chat)
        panel.bottomLayout.addWidget(self.return_to_chat_button)

        def solid_nav_icon(name: str):
            # 原程序 MenuIcon_* 图标资产齐备（icons.baml 证据：dashboard/shop/
            # quality/strategy/learn/power/invite/contact/order/user/bell/
            # network/settings/ai/fallback），优先用原程序图标保持视觉 1:1。
            resource = {"dashboard": "dashboard", "shop": "shop", "record": "quality",
                        "sliders": "strategy", "book": "learn", "learn": "learn",
                        "power": "power", "invite": "invite", "contact": "contact",
                        "order": "order", "gear": "settings", "chat": "ai",
                        "ai": "ai", "fallback": "fallback", "user": "user",
                        "bell": "bell", "network": "network"}.get(name)
            if resource:
                return QIcon(str(Path(__file__).resolve().parents[1] / "icon/onedesk_icons" / (resource + ".png")))
            icons = {
                "star": FIF.HEART, "gift": FIF.MARKET, "tag": FIF.TAG,
            }
            return icons[name].icon(color=QColor("#60779D"))

        reception = getattr(self, "native_reception_view", None)
        # 一级菜单与 OneDesk AI 的 AI配置 1:1（用户要求）：数据概览/店铺管理/
        # 回复质检/回复策略/AI产品学习/算力消耗明细/邀请有奖/联系我们。
        # 数据概览对齐 OneDesk DashboardControl（欢迎横幅 + 汇总指标卡），
        # 客户接待页由仪表盘"进入客户接待"入口跳转，不再占用一级菜单。
        # 原程序一级菜单顺序 1:1（managecontrol BAML 证据）：AI配置 →
        # 数据概览 → 店铺管理 → 回复质检 → 回复策略 → AI产品学习 →
        # （套餐购买/我的订单为本项目会员体系，邻接放置）→ 算力消耗明细
        # → 邀请有奖 → 联系我们 → 我的订单尾部锚点由下方 addItem 补齐。
        routes = [
            (self.reception_shop_settings_view, "ai", "AI配置", "按已核验店铺配置 AI 回复要求与事实"),
            (self.reception_dashboard_view, "dashboard", "数据概览", "今日店铺接待概览"),
            (self.reception_shop_manager_view, "shop", "店铺管理", "统一管理当前接待店铺"),
            (self.reply_quality_view, "record", "回复质检", "人工复核 AI 回复质量"),
            (self.reception_strategy_editor_view, "sliders", "回复策略", "按店铺与关键词匹配的回复规则"),
            (self.knowledge_view, "book", "AI产品学习", "知识库：产品资料与问答学习"),
            (self.membership_plans_view, "star", "套餐购买", "选择适合您的套餐与自定义额度"),
            (self.membership_orders_view, "order", "我的订单", "购买记录与支付状态"),
        ]
        menu_entries = []
        for view, icon, label, tooltip in routes:
            if view is not None:
                item = self.addSubInterface(view, solid_nav_icon(icon), label, NavigationItemPosition.SCROLL)
                item.setToolTip(tooltip)
                alias = "help" if view is self.manual_view else None
                callback = (lambda: self.open_tool("help")) if alias else (lambda page=view: self.switchTo(page))
                menu_entries.append((view.objectName(), label, callback, alias))
        # Register these after reception so they cannot become the startup page.
        # Internal callers can still open them without exposing old menu items.
        # （reply_quality_view 已升入一级菜单"回复质检"；旧版页面仅保留内部路由。）
        for page in (self.customer_workspace_view,
                     self.compensation_policy_view, self.keyword_manager_view,
                     self.review_recovery_view,
                     self.native_reception_view,
                     self.reception_help_view):
            self.stackedWidget.addWidget(page)
        # OneDesk 对齐后从一级菜单收编的能力：全部经"更多功能"保持可达。
        # （reception_shop_settings_view/AI配置已按原程序菜单升为一级第 1 项。）
        folded_routes = [
            (self.auto_reply_policy_view, "sliders", "回复范围", "全局自动回复范围"),
            (self.reception_pacing_view, "sliders", "回复节奏", "高风险复核、等待延时与未答超时兜底"),
            (self.chat_learning_view, "learn", "聊天学习", "聊天学习"),
            (self.learning_workspace_view, "record", "学习工作台", "学习候选、发送对账、备注建议与售后动作"),
            (self.manual_view, "book", "使用说明", "使用说明书：注册登录 + 11 个功能章节"),
        ]
        for view, icon, label, tooltip in folded_routes:
            if view is None:
                continue
            self.stackedWidget.addWidget(view)
            alias = "help" if view is self.manual_view else None
            callback = (lambda: self.open_tool("help")) if alias else (lambda page=view: self.switchTo(page))
            menu_entries.append((view.objectName(), label, callback, alias))
        # 原程序菜单第 6-9 位：算力消耗明细 → 邀请有奖 → 联系我们 →（我的订单
        # 已在 routes）。dialogs-light-pages 步骤已建三个真实内置页面
        # （aipowerusage/invitereward/contactuscontrol 1:1），onClick 切页。
        def _open_quota_detail():
            self.switchTo(self.power_usage_view)

        self.stackedWidget.addWidget(self.power_usage_view)
        self.stackedWidget.addWidget(self.invite_reward_view)
        self.stackedWidget.addWidget(self.contact_us_view)
        navigation.addItem(
            routeKey="quota_detail", icon=solid_nav_icon("power"), text="算力消耗明细",
            onClick=_open_quota_detail, selectable=True, position=NavigationItemPosition.SCROLL,
        )
        menu_entries.append(("quota_detail", "算力消耗明细",
                             lambda: self.switchTo(self.power_usage_view), None))
        navigation.addItem(
            routeKey="invite_reward", icon=solid_nav_icon("invite"), text="邀请有奖",
            onClick=lambda: self.switchTo(self.invite_reward_view), selectable=True,
            position=NavigationItemPosition.SCROLL,
        )
        menu_entries.append(("invite_reward", "邀请有奖",
                             lambda: self.switchTo(self.invite_reward_view), None))
        navigation.addItem(
            routeKey="contact_us", icon=solid_nav_icon("contact"), text="联系我们",
            onClick=lambda: self.switchTo(self.contact_us_view), selectable=True,
            position=NavigationItemPosition.SCROLL,
        )
        menu_entries.append(("contact_us", "联系我们",
                             lambda: self.switchTo(self.contact_us_view), None))
        self.addSubInterface(self.settingInterface, solid_nav_icon("gear"), "设置", NavigationItemPosition.BOTTOM)

        menu_entries.extend([
            # 2026-11-17 侧栏移除后「返回聊天」进入顶栏溢出菜单兜底。
            ("chat", "返回聊天", self._return_to_reception_chat, "chat"),
            (self.settingInterface.objectName(), "设置", lambda: self.open_tool("settings"), "settings"),
            # 顶栏「联系我们」保持二维码提示（不切页）；导航轻项才是
            # contactuscontrol 内置页面。
            ("contact_qr", "联系我们", lambda: self.open_tool("contact"), "contact"),
        ])
        self.titleBar.set_menu_entries(menu_entries)
        mount_sidebar = getattr(reception, "mount_shared_shop_sidebar", None)
        if callable(mount_sidebar):
            self._shared_shop_sidebar = mount_sidebar(self)
            self.hBoxLayout.insertWidget(0, self._shared_shop_sidebar)
            self._shared_shop_sidebar.show()
        self._install_settings_shell_navigation()
        self._sync_shell_navigation()

        # Local overrides remove the old dark artwork without changing the
        # shared theme or the native platform page rendered inside reception.
        navigation.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        # 2026-11-18 侧栏视觉统一（用户要求与「通用设置」壳导航完全一致）：
        # 背景底色 #F4F7FC + 右边框 #D7E3F0，与 settings-shell-navigation 同源。
        navigation.setStyleSheet("""
            NavigationInterface { background: #F4F7FC; border: none; }
            NavigationInterface NavigationPanel { background: #F4F7FC; border: none; border-right: 1px solid #D7E3F0; }
        """)
        panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        panel.setStyleSheet("""
            NavigationPanel { background: #F4F7FC; border: none; border-right: 1px solid #D7E3F0; }
            QScrollArea, QScrollArea QWidget { background: transparent; border: none; }
        """)
        self.stackedWidget.setObjectName("main-shell-pages")
        self.stackedWidget.view.setObjectName("main-shell-page-view")
        self.stackedWidget.setStyleSheet("QFrame#main-shell-pages { background: #F3F7FC; border: none; border-radius: 0; }")
        self.stackedWidget.view.setStyleSheet("QStackedWidget#main-shell-page-view { background: #F3F7FC; border: none; }")
        self._tune_navigation_colors()

    def _install_settings_shell_navigation(self):
        """Place settings sections in the shell's existing navigation slot."""
        view = getattr(self, "settingInterface", None)
        setter = getattr(view, "set_shell_integrated_navigation", None)
        sections = getattr(view, "_settings_sections", None)
        group = getattr(view, "_settings_nav_group", None)
        if not callable(setter) or not sections or group is None:
            return
        rail = QFrame(self)
        rail.setObjectName("settings-shell-navigation")
        rail.setFixedWidth(200)
        rail.setStyleSheet("QFrame#settings-shell-navigation {background:#F4F7FC;border-right:1px solid #D7E3F0;}")
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(12, 20, 12, 14)
        layout.setSpacing(6)
        heading = QLabel("通用设置", rail)
        heading.setStyleSheet("font-size:18px;font-weight:600;color:#142235;padding:4px 0 12px 8px;")
        layout.addWidget(heading)
        scroll = QScrollArea(rail)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea {background:transparent;border:0;}")
        content = QWidget(scroll)
        content.setStyleSheet("background:transparent;")
        buttons_layout = QVBoxLayout(content)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(3)
        buttons = []
        shell_group = QButtonGroup(rail)
        shell_group.setExclusive(True)

        def activate_section(index):
            if (not self._closing and self.stackedWidget.currentWidget() is view
                    and not self._settings_shell_override):
                view._show_settings_section(index)

        for index, (name, _card) in enumerate(sections):
            button = _SettingsShellButton(name, scroll, content)
            button.setObjectName("settings-shell-section")
            button.setAccessibleName("定位到" + name)
            button.setCheckable(True)
            button.setMinimumHeight(36)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            shell_group.addButton(button, index)
            button.setStyleSheet("""QPushButton#settings-shell-section {text-align:left;padding:0 12px;
                color:#66758A;background:transparent;border:1px solid transparent;border-radius:4px;}
                QPushButton#settings-shell-section:hover {background:#EDF3FF;}
                QPushButton#settings-shell-section:checked {color:#205BFF;background:#E7F0FF;}
                QPushButton#settings-shell-section:focus {border:1px solid #205BFF;}""")
            button.clicked.connect(lambda _checked=False, i=index: activate_section(i))
            buttons_layout.addWidget(button)
            buttons.append(button)
        buttons_layout.addStretch(1)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        other = QPushButton("其他功能", rail)
        other.setObjectName("settings-shell-other")
        other.setToolTip("显示其他功能导航，保留当前设置草稿")
        other.clicked.connect(lambda: self._show_settings_shell_navigation(False))
        layout.addWidget(other)
        back = QPushButton("返回聊天", rail)
        back.setObjectName("settings-shell-back")
        back.clicked.connect(self._return_to_reception_chat)
        layout.addWidget(back)

        def sync_selection(button, checked):
            if not checked:
                return
            index = group.id(button)
            for pos, target in enumerate(buttons):
                target.setChecked(pos == index)
            if 0 <= index < len(buttons):
                scroll.ensureWidgetVisible(buttons[index], 4, 4)

        group.buttonToggled.connect(sync_selection)
        checked = group.checkedButton()
        if checked is not None:
            sync_selection(checked, True)
        self._settings_shell_navigation = rail
        self._settings_shell_buttons = buttons
        self._settings_shell_other = other
        self._settings_shell_back = back
        self._settings_shell_override = False
        self._settings_shell_intent = 0
        self._settings_shell_current = None
        position = self.hBoxLayout.indexOf(self.navigationInterface)
        self.hBoxLayout.insertWidget(max(0, position), rail)
        rail.hide()
        setter(True)

    def _show_settings_shell_navigation(self, show_sections):
        if self.stackedWidget.currentWidget() is not getattr(self, "settingInterface", None):
            return
        self._settings_shell_intent += 1
        intent = self._settings_shell_intent
        navigation_sequence = getattr(self, "_navigation_sequence", 0)
        self._settings_shell_override = not bool(show_sections)
        self._sync_shell_navigation()
        if (self._closing or self._settings_shell_intent != intent
                or getattr(self, "_navigation_sequence", 0) != navigation_sequence
                or self.stackedWidget.currentWidget() is not self.settingInterface):
            return
        if show_sections:
            index = self.settingInterface._settings_nav_group.checkedId()
            if 0 <= index < len(self._settings_shell_buttons):
                self._settings_shell_buttons[index].setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            return_button = getattr(self.settingInterface, "settings_sections_return", None)
            if return_button is not None:
                return_button.setFocus(Qt.FocusReason.OtherFocusReason)

    def _sync_shell_navigation(self, _index=None):
        """参考配置页显示 200px 导航，接待页将空间留给原生聊天。"""
        reception = getattr(self, "native_reception_view", None)
        reception_selected = reception is not None and self.stackedWidget.currentWidget() is reception
        current = self.stackedWidget.currentWidget()
        settings_rail = getattr(self, "_settings_shell_navigation", None)
        if settings_rail is not None and current is not getattr(self, "_settings_shell_current", None):
            self._settings_shell_current = current
            self._settings_shell_override = False
        settings_selected = settings_rail is not None and current is self.settingInterface
        show_sections = settings_selected and not self._settings_shell_override
        # 2026-11-17 侧栏按页面区分（用户要求）：AI 配置系页面保持「AI配置」
        # 侧栏；接待页/说明书/轻页面隐藏——入口走顶栏快捷按钮与「更多功能」
        # 下拉（more_menu 承载全部路由）。此前一刀切永久隐藏，AI 配置页侧栏
        # 被误伤，本轮恢复。
        ai_management_pages = (getattr(self, "reception_shop_manager_view", None),
                               getattr(self, "reception_strategy_editor_view", None),
                               getattr(self, "reception_shop_settings_view", None),
                               getattr(self, "auto_reply_policy_view", None),
                               getattr(self, "reception_pacing_view", None))
        ai_management_selected = current is not None and current in ai_management_pages
        self.navigationInterface.setVisible(ai_management_selected)
        if settings_rail is not None:
            settings_rail.setVisible(show_sections)
        return_button = getattr(getattr(self, "settingInterface", None),
                                "settings_sections_return", None)
        if return_button is not None:
            return_button.setVisible(settings_selected and self._settings_shell_override)
        section = None
        if reception is not None and not reception_selected and current is not getattr(self, "_startup_page", None):
            section = ("settings" if current is self.settingInterface else
                       "help" if current is self.manual_view else "ai_management")
        self.titleBar.set_active_section(section)
        heading = getattr(self, "configuration_heading", None)
        if heading is not None:
            current = self.stackedWidget.currentWidget()
            heading.setText("AI配置" if current in (
                self.reception_shop_manager_view, self.reception_strategy_editor_view,
                self.reception_shop_settings_view, self.auto_reply_policy_view,
                self.reception_pacing_view)
                else "通用设置" if current is self.settingInterface else "更多功能")
        self.hBoxLayout.invalidate()
        self.hBoxLayout.activate()

    def _tune_navigation_colors(self):
        """2026-11-18 侧栏视觉统一：取色对齐「通用设置」壳导航（图1 基准）。

        字色 #66758A（默认）/ #205BFF（选中）、字号 14px；左侧 Fluent 指示
        条透明化——基准壳导航为纯文字按钮无指示条；选中底色由 Fluent 承担
        （浅蓝系），文字取值与壳导航完全一致。
        """
        transparent = QColor(0, 0, 0, 0)
        for item in self.navigationInterface.panel.findChildren(NavigationTreeWidget):
            menu_font = preferred_font(10)
            menu_font.setPixelSize(14)
            item.setFont(menu_font)
            item.itemWidget.setFont(menu_font)
            item.itemWidget.setIndicatorColor(transparent, transparent)
            item.setTextColor(QColor("#66758A"), QColor("#66758A"))
            item.selectedChanged.connect(
                lambda selected, target=item: target.setTextColor(
                    QColor("#205BFF" if selected else "#66758A"),
                    QColor("#205BFF" if selected else "#66758A"),
                )
            )
            if item.isSelected:
                item.setTextColor(QColor("#205BFF"), QColor("#205BFF"))

    def _return_to_reception_chat(self):
        """Return to chat while keeping any unfinished setup wizard intact."""
        reception = getattr(self, "native_reception_view", None)
        if reception is None or sip.isdeleted(reception):
            return
        sequence = getattr(self, "_navigation_sequence", 0)
        outer_page = self.stackedWidget.currentWidget()
        sid = getattr(reception, "current_session_id", None)
        state = getattr(reception, "_embedded_shop_setup", None)
        if (isinstance(state, dict) and reception.pages.currentWidget() is state.get("dialog")):
            # Defer before outer navigation so switchTo's context notification
            # cannot leave a stale warning on an otherwise valid draft.
            reception._defer_embedded_shop_setup(state)
            if (sip.isdeleted(self) or sip.isdeleted(reception)
                    or self._navigation_sequence != sequence
                    or self.stackedWidget.currentWidget() is not outer_page
                    or getattr(self, "native_reception_view", None) is not reception
                    or getattr(reception, "_embedded_shop_setup", None) is not state
                    or getattr(reception, "current_session_id", None) != sid
                    or reception.pages.currentWidget() is state.get("dialog")):
                return
        self.switchTo(reception)

    def switchTo(self, interface):
        # All ordinary management navigation, including the side navigation
        # and title-bar menu, follows the currently selected reception shop.
        # A card can supply one explicit target for this navigation only.
        sequence = getattr(self, "_navigation_sequence", 0) + 1
        self._navigation_sequence = sequence
        manager = getattr(self, "reception_shop_manager_view", None)
        if manager is not None and interface is manager:
            target = getattr(self, "_shop_manager_navigation_target", None)
            self._shop_manager_navigation_target = None
            reception = getattr(self, "native_reception_view", None)
            sid = target[0] if target is not None else getattr(reception, "current_session_id", "")
            manager.select_current_shop(sid)
            # A callback during selection may have navigated elsewhere. The
            # older request must not pull the user back to this page.
            if self._navigation_sequence != sequence:
                return
        result = super().switchTo(interface)
        reception = getattr(self, "native_reception_view", None)
        if interface is reception and reception is not None:
            notify = getattr(reception, "_notify_embedded_shop_setup_context", None)
            if callable(notify):
                notify()
        return result

    def _open_shop_setup_request(self, reception, request):
        """Open the existing setup wizard only for the requested verified shop."""
        view = self.reception_shop_settings_view

        def failed():
            # Do not write an old target's error into a subsequently opened page.
            # A rejected request can remain on reception, for example when
            # the target has not yet been verified. Both this notice and the
            # settings notice belong only to the still-current source menu.
            try:
                source_guard = request[2] if isinstance(request, tuple) and len(request) == 4 else None
                sequence = getattr(self, "_navigation_sequence", 0)
                page = self.stackedWidget.currentWidget()
                if (page in (view, reception) and callable(source_guard) and source_guard() is True
                        and not sip.isdeleted(page) and self.stackedWidget.currentWidget() is page
                        and getattr(self, "_navigation_sequence", 0) == sequence
                        and source_guard() is True and self.stackedWidget.currentWidget() is page
                        and getattr(self, "_navigation_sequence", 0) == sequence):
                    if page is view:
                        view.status_label.setText("指定店铺状态未能核对，基础设置未打开；请重新选择店铺。")
                    else:
                        reception.status.setText("基础设置未打开：目标店铺身份或状态未能核验，请先核对登录信息。")
            except Exception:
                pass
            return False

        try:
            sid, binding, guard, promote = request
            if (not isinstance(sid, str) or not sid or not isinstance(binding, tuple)
                    or len(binding) != 11 or binding[0] != sid or binding[6] is not True
                    or not isinstance(binding[1], str) or not binding[1]
                    or not isinstance(binding[8], str) or not binding[8]
                    or not isinstance(binding[9], str) or not binding[9]
                    or not callable(guard) or not callable(promote) or guard() is not True):
                return failed()
            existing = getattr(reception, "_embedded_shop_setup", None)
            if existing:
                if existing.get("sid") == sid:
                    self.switchTo(reception)
                    return reception._resume_embedded_shop_setup()
                reception.status.setText("已有未完成的店铺基础设置，请先继续或取消。")
                return False
            expected_scope = (binding[1], binding[8])
            if reception._shop_card_binding(reception.registry.get(sid)) != binding or guard() is not True:
                return failed()
            expected_sequence = getattr(self, "_navigation_sequence", 0) + 1
            self.switchTo(view)
            if (getattr(self, "_navigation_sequence", 0) != expected_sequence
                    or self.stackedWidget.currentWidget() is not view or guard() is not True):
                return failed()
            if view.select_current_shop(sid) is not True:
                return failed()
            if (view._load_failed or view._selected_scope != expected_scope
                    or view.shop_combo.currentData() != expected_scope
                    or expected_scope in view._conflicts
                    or reception._shop_card_binding(reception.registry.get(sid)) != binding
                    or guard() is not True
                    or getattr(self, "_navigation_sequence", 0) != expected_sequence
                    or self.stackedWidget.currentWidget() is not view
                    or getattr(self, "_navigation_sequence", 0) != expected_sequence):
                return failed()
        except Exception:
            return failed()
        lifecycle = {"armed": False, "dialog": None, "sequence": None, "page_epoch": None}

        def active_context():
            try:
                if guard() is not True:
                    return False
                if not lifecycle["armed"]:
                    return True
                window_page = self.stackedWidget.currentWidget()
                setup_page = reception.pages.currentWidget()
                return (guard() is True
                        and getattr(self, "_navigation_sequence", 0) == lifecycle["sequence"]
                        and reception._embedded_page_epoch == lifecycle["page_epoch"]
                        and window_page is reception and setup_page is lifecycle["dialog"])
            except Exception:
                return False

        def rearm_context(sequence):
            # An explicit return to the same unfinished form may resume it
            # only if the original menu/shop and main-window scope survived.
            try:
                window_page = self.stackedWidget.currentWidget()
                setup_page = reception.pages.currentWidget()
                if (guard() is not True or window_page is not reception
                        or setup_page is not lifecycle["dialog"]
                        or getattr(self, "_navigation_sequence", 0) != sequence):
                    return False
                epoch = reception._embedded_page_epoch
                if (guard() is not True or epoch != reception._embedded_page_epoch
                        or getattr(self, "_navigation_sequence", 0) != sequence):
                    return False
                lifecycle["sequence"] = sequence
                lifecycle["page_epoch"] = epoch
                return True
            except Exception:
                return False

        dialog = None
        try:
            dialog = view.build_setup_wizard(context_guard=active_context)
            if active_context() is not True:
                dialog.deleteLater()
                return failed()
            next_sequence = getattr(self, "_navigation_sequence", 0) + 1
            self.switchTo(reception)
            if (getattr(self, "_navigation_sequence", 0) != next_sequence
                    or self.stackedWidget.currentWidget() is not reception
                    or active_context() is not True):
                dialog.deleteLater()
                return failed()
            lifecycle["dialog"] = dialog
            lifecycle["sequence"] = next_sequence
            if not reception._show_embedded_shop_setup(
                    sid, dialog, active_context, rearm_context,
                    lambda: getattr(self, "_navigation_sequence", 0)):
                return failed()
            if active_context() is not True or promote() is not True:
                reception._discard_embedded_shop_setup(force=True)
                return failed()
            lifecycle["page_epoch"] = reception._embedded_page_epoch
            lifecycle["armed"] = True
            if active_context() is not True:
                reception._discard_embedded_shop_setup(force=True)
                return failed()
            return True
        except Exception:
            if dialog is not None and getattr(reception, "_embedded_shop_setup", None) is None:
                dialog.deleteLater()
            if self.stackedWidget.currentWidget() is view:
                view.status_label.setText("基础设置操作结果未确认；请核对店铺配置。")
            return False

    def _open_shop_fallback_request(self, reception, request):
        """Open one verified shop's existing pacing editor without saving."""
        view = getattr(self, 'reception_pacing_view', None)
        if (reception is None or view is None or not isinstance(request, tuple) or len(request) != 4):
            return False
        sid, binding, identity_epoch, source_guard = request
        if (not isinstance(binding, tuple) or len(binding) != 11 or binding[0] != sid
                or binding[6] is not True or not callable(source_guard)):
            return False
        scope = (binding[1], binding[8])
        sequence = [getattr(self, '_navigation_sequence', 0)]
        token = None
        selected_epoch = None

        def current():
            try:
                return (not getattr(self, '_closing', False) and not sip.isdeleted(view)
                        and not sip.isdeleted(reception)
                        and self._navigation_sequence == sequence[0]
                        and source_guard() is True and self._navigation_sequence == sequence[0])
            except Exception:
                return False

        def invalidate_if_owned():
            if selected_epoch is not None and not sip.isdeleted(view):
                view.invalidate_shop_navigation(scope, selected_epoch)

        def report_source_failure():
            try:
                if (not sip.isdeleted(reception) and source_guard() is True
                        and self.stackedWidget.currentWidget() is reception):
                    reception.status.setText('本店兜底设置未打开，请核对店铺身份与来源后重试；草稿仍保留。')
            except Exception:
                pass

        try:
            if not current():
                return False
            token = view.begin_shop_navigation()
            if token is None or not current():
                report_source_failure()
                return False
            if not view.select_verified_shop(sid, binding, identity_epoch, current):
                report_source_failure()
                return False
            selected_epoch = view._shop_selection_epoch
            if not current() or view._current_shop() != scope:
                invalidate_if_owned()
                return False
            sequence[0] += 1
            self.switchTo(view)
            if (not current() or self.stackedWidget.currentWidget() is not view
                    or view._shop_selection_epoch != selected_epoch or view._current_shop() != scope):
                invalidate_if_owned()
                return False
            # showEvent may refresh the store list and can synchronously
            # change the binding. Revalidate before exposing a save action.
            if not view.select_verified_shop(sid, binding, identity_epoch, current):
                invalidate_if_owned()
                return False
            selected_epoch = view._shop_selection_epoch
            if (not current() or self.stackedWidget.currentWidget() is not view
                    or view._current_shop() != scope):
                invalidate_if_owned()
                return False
            view.settings_scroll.ensureWidgetVisible(view.fallback_scope_note)
            if (not current() or self.stackedWidget.currentWidget() is not view
                    or view._shop_selection_epoch != selected_epoch or view._current_shop() != scope):
                invalidate_if_owned()
                return False
            return True
        except Exception:
            invalidate_if_owned()
            return False
        finally:
            if token is not None and not sip.isdeleted(view):
                view.end_shop_navigation(token)

    def _open_product_strategy(self, request):
        """Open an unsaved product strategy only for one verified store mapping."""
        knowledge = self.knowledge_view
        editor = self.reception_strategy_editor_view
        navigation_sequence = getattr(self, '_navigation_sequence', 0)
        try:
            shop_id, goods_id, product_id, identity, epoch, generation = request
            if getattr(self, '_closing', False) or self.stackedWidget.currentWidget() is not knowledge:
                return False
            from core.reception_reply_engine import list_shared_knowledge_sources
            sources = list_shared_knowledge_sources()
            matches = [row for row in sources if isinstance(row, dict)
                       and row.get('internal_id') == shop_id and row.get('shop_id') == identity[1]]
            if (len(matches) != 1 or knowledge._shop_view_epoch != epoch
                    or knowledge._thumbnail_generation != generation
                    or knowledge._product_search_timer.isActive()
                    or knowledge._product_for_identity(shop_id, goods_id, product_id, identity) is None
                    or knowledge._shop_view_epoch != epoch
                    or knowledge._thumbnail_generation != generation):
                raise ValueError('店铺或商品身份无法唯一确认，请刷新后重试。')
            scope = (matches[0]['platform'], matches[0]['shop_id'])
            def request_current():
                return (knowledge._shop_view_epoch == epoch
                        and knowledge._thumbnail_generation == generation
                        and knowledge.current_shop_id == shop_id
                        and knowledge._current_shop_identity == identity
                        and not getattr(self, '_closing', False)
                        and getattr(self, '_navigation_sequence', 0) == navigation_sequence
                        and self.stackedWidget.currentWidget() is knowledge
                        and not knowledge._product_search_timer.isActive())
            if not request_current():
                return False
            if getattr(editor, '_mutation_in_flight', False):
                raise ValueError('策略正在保存或更新，请完成后重试。')
            if scope not in editor._verified_scopes:
                if not editor.refresh_rules(select_id=editor._current_id) or not request_current():
                    raise ValueError('策略或店铺状态无法更新，请刷新后重试。')
                if scope not in editor._verified_scopes:
                    raise ValueError('店铺身份尚未核验，请检查登录状态后重试。')
            if not editor.prepare_product_rule(scope, shop_id, goods_id, request_current=request_current):
                raise ValueError(editor.status.text() or '策略草稿无法准备，请核对后重试。')
            if not request_current():
                return False
            if not self.open_tool('strategy'):
                raise ValueError('策略草稿已准备，但页面未能打开；草稿已保留。')
            return True
        except Exception as exc:
            if (not getattr(self, '_closing', False)
                    and getattr(self, '_navigation_sequence', 0) == navigation_sequence
                    and self.stackedWidget.currentWidget() is knowledge):
                knowledge._show_message('warning', str(exc) if isinstance(exc, ValueError)
                                        else '店铺或商品读取失败，请刷新后重试。')
            return False

    def open_tool(self, tool: str):
        """Shared entry for header shortcuts and the native JVE tool panel."""
        if tool == "pending_reviews":
            return self._open_pending_reviews()
        reception = getattr(self, "native_reception_view", None)
        explicit_manager_sid = getattr(reception, "management_session_id", "")
        setup_request = getattr(reception, "_pending_shop_setup_request", None)
        fallback_request = getattr(reception, "_pending_shop_fallback_request", None)
        if reception is not None:
            # Consume even if routing fails or a different shortcut is used.
            reception.management_session_id = ""
            reception._pending_shop_setup_request = None
            reception._pending_shop_fallback_request = None
        if tool == "shop_setup":
            return self._open_shop_setup_request(reception, setup_request)
        if tool == "shop_fallback":
            return self._open_shop_fallback_request(reception, fallback_request)
        if tool == "contact":
            self.showQRCode()
            return True
        if tool == "review":
            # Manual response review is the real dialog on AutoReplyUI.
            # ReviewRecoveryUI is a separate post-sale evaluation workflow.
            opener = getattr(self.monitor_view, "_open_manual_review_dialog", None)
            if callable(opener):
                opener()
                return True
            return False
        view = {
            "reception": self.native_reception_view,
            "settings": self.settingInterface,
            "ai_settings": self.reception_shop_settings_view,
            "shop_settings": self.reception_shop_settings_view,
            "model_settings": self.settingInterface,
            "knowledge": self.knowledge_view,
            "learning": self.chat_learning_view,
            "learning_workspace": self.learning_workspace_view,
            "strategy": self.reception_strategy_editor_view,
            "shop_strategy": self.reception_strategy_editor_view,
            "shop_manager": self.reception_shop_manager_view,
            "help": self.manual_view,
            "ai_management": self.reception_shop_manager_view,
            "scope": self.auto_reply_policy_view,
        }.get(tool)
        if view is None:
            return False
        ai_scope = None
        ai_scope_check = None
        if tool == 'ai_settings' and getattr(reception, 'current_session_id', ''):
            capture = getattr(reception, '_capture_shop_action_scope', None)
            ai_scope_check = getattr(reception, '_shop_action_scope_current', None)
            if callable(capture) and callable(ai_scope_check):
                original_sid = reception.current_session_id
                original_epoch = getattr(reception, '_shop_card_menu_epoch', None)
                original_selection = getattr(reception, '_workspace_selection_revision', None)
                ai_scope = capture()
                if ai_scope is None:
                    if (original_sid == getattr(reception, 'current_session_id', None)
                            and original_epoch == getattr(reception, '_shop_card_menu_epoch', None)
                            and original_selection == getattr(reception, '_workspace_selection_revision', None)):
                        status = getattr(reception, 'status', None)
                        if status is not None:
                            status.setText('店铺页面状态待核验，请重新选择店铺后打开设置。')
                    return False
        navigation_sequence = getattr(self, "_navigation_sequence", 0) + 1
        if tool in {"shop_manager", "ai_management"}:
            current_sid = getattr(reception, "current_session_id", "")
            sid = explicit_manager_sid if tool == "shop_manager" and explicit_manager_sid else current_sid
            self._shop_manager_navigation_target = (sid,)
            try:
                self.switchTo(view)
            finally:
                self._shop_manager_navigation_target = None
        else:
            self.switchTo(view)
        if (getattr(self, "_closing", False)
                or self._navigation_sequence != navigation_sequence
                or self.stackedWidget.currentWidget() is not view):
            return True
        if tool in {"settings", "model_settings"}:
            # Re-entering the same settings page does not emit currentChanged.
            # Restore its section rail only for the still-current request;
            # a synchronous callback may already have chosen another page.
            if (getattr(self, "_closing", False)
                    or self._navigation_sequence != navigation_sequence
                    or self.stackedWidget.currentWidget() is not view):
                return True
            if (getattr(self, "_settings_shell_navigation", None) is not None
                    and getattr(self, "_settings_shell_override", False)):
                shell_intent = self._settings_shell_intent + 1
                self._show_settings_shell_navigation(True)
                if (getattr(self, "_closing", False)
                        or self._navigation_sequence != navigation_sequence
                        or self.stackedWidget.currentWidget() is not view
                        or self._settings_shell_intent != shell_intent):
                    return True
        if tool == "ai_settings":
            if ai_scope is not None and not ai_scope_check(ai_scope):
                if (not getattr(self, '_closing', False)
                        and self._navigation_sequence == navigation_sequence
                        and self.stackedWidget.currentWidget() is view):
                    label = getattr(view, 'status_label', None)
                    if label is not None:
                        label.setText('店铺已变化，请在此页面重新选择并核对店铺。')
                return True
            if ai_scope is None:
                view.select_current_shop()
            else:
                view.select_current_shop(ai_scope[0], scope_guard=lambda: ai_scope_check(ai_scope))
                if (not ai_scope_check(ai_scope) and not getattr(self, '_closing', False)
                        and self._navigation_sequence == navigation_sequence
                        and self.stackedWidget.currentWidget() is view):
                    label = getattr(view, 'status_label', None)
                    if label is not None:
                        label.setText('店铺已变化，请在此页面重新选择并核对店铺。')
        if tool == "shop_settings":
            view.select_current_shop(getattr(self.native_reception_view, "settings_session_id", ""))
        if tool == "shop_strategy":
            # 保持进入规则列表；店铺绑定对话框由店铺管理的「策略」按钮
            # （store_binding_requested）触发（OneDesk ShopReplyStrategyDialogWindow）。
            view.show_shop_rules(getattr(self.native_reception_view, "strategy_session_id", ""))
        if tool == "model_settings":
            # AI configuration lives in the AI设置 independent page of
            # SettingUI（多页面结构 2026-11-14）：整页切换后再页内定位
            # 模型卡（AI设置页含多个原程序卡，模型卡位于页下方）。
            names = getattr(view, "_settings_sections", ()) or ()
            index = next((i for i, (name, _c) in enumerate(names)
                          if name == "AI设置"), None)
            card = getattr(view, "llm_config_card", None)
            if index is not None and card is not None:
                focus = getattr(view, "_focus_settings_field", None)
                if callable(focus):
                    focus(index, card.model_name_edit)
                else:
                    show_section = getattr(view, "show_settings_section", None)
                    if callable(show_section):
                        show_section(index)
        return True

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # FluentWindow normally reserves 46 px for a compact menu button.
        # This fixed rail has no menu button and uses a full-width header.
        self.titleBar.setGeometry(0, 0, self.width(), self.titleBar.height())
        self.titleBar.raise_()

    def initWindow(self):
        self.setWindowState(Qt.WindowState.WindowNoState)
        screen = self.screen() or QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        width = min(1480, available.width()) if available is not None else 1480
        height = min(768, available.height()) if available is not None else 768
        self.setMinimumSize(min(960, width), min(600, height))
        self.resize(width, height)
        if available is not None:
            self.move(available.x() + (available.width() - width) // 2,
                      available.y() + (available.height() - height) // 2)
        self.showNormal()


    def showQRCode(self):
        """显示二维码TeachingTip"""
        if getattr(self, '_contact_tip_creating', False):
            return
        target = (self.titleBar if self.navigationInterface.isHidden()
                  else self.navigationInterface)
        existing = getattr(self, '_contact_tip', None)
        try:
            if existing is not None and existing.isVisible() is True:
                if getattr(self, '_contact_tip_target', None) is target:
                    existing.raise_()
                    return
                # The user moved to a different shell: the old anchor may no
                # longer be visible, so retire that tip before opening one at
                # the current entry point.
                self._contact_tip_creating = True
                try:
                    existing.close()
                finally:
                    self._contact_tip_creating = False
        except RuntimeError:
            # Qt may already have deleted a previously closed tip.
            self._contact_tip = None
        self._contact_tip_creating = True
        try:
            tip = TeachingTip.create(
                target=target,
                image="icon/Customer-Agent-qr.png",
                icon=FIF.PEOPLE,
                title="联系我们",
                content="扫码关注获取更多信息和支持",
                isClosable=True,
                duration=-1,
                tailPosition=(TeachingTipTailPosition.TOP if self.navigationInterface.isHidden()
                              else TeachingTipTailPosition.LEFT),
                parent=self
            )
            self._contact_tip = tip
            self._contact_tip_target = target
            # 显示TeachingTip
            tip.show()
        except Exception as e:
            self.logger.error(f"显示二维码失败: {e}")
        finally:
            self._contact_tip_creating = False

    def closeEvent(self, a0):
        """停止后台回复线程后再关闭主窗口，避免 QThread 残留导致闪退。"""
        def knowledge_busy():
            knowledge = getattr(self, 'knowledge_view', None)
            if knowledge is None:
                return False
            try:
                if knowledge._sync_is_busy() is not False:
                    return True
                learning_busy = getattr(knowledge, '_learning_is_busy', None)
                return callable(learning_busy) and learning_busy() is not False
            except Exception:
                return True

        def block_for_sync():
            if not knowledge_busy():
                return False
            a0.ignore()
            notice = getattr(self, '_knowledge_close_notice', None)
            try:
                visible = notice is not None and notice.isVisible() is True
            except RuntimeError:
                visible = False
            if not visible and not getattr(self, '_knowledge_close_notice_creating', False):
                self._knowledge_close_notice_creating = True
                try:
                    self._knowledge_close_notice = InfoBar.warning(
                        title='暂不能关闭', content='商品同步或学习仍在运行或状态待确认，请等待结束后再关闭。',
                        parent=self, position=InfoBarPosition.TOP, duration=6000)
                finally:
                    self._knowledge_close_notice_creating = False
            return True

        def notify_draft_busy():
            notice = getattr(self, '_draft_close_notice', None)
            try:
                visible = notice is not None and notice.isVisible() is True
            except RuntimeError:
                visible = False
            if visible or getattr(self, '_draft_close_notice_creating', False):
                return
            self._draft_close_notice_creating = True
            try:
                self._draft_close_notice = InfoBar.warning(
                    title='暂不能关闭',
                    content='草稿请求仍在进行，请稍后关闭；若已请求暂停，请核对各店接待状态。',
                    parent=self, position=InfoBarPosition.TOP, duration=6000)
            finally:
                self._draft_close_notice_creating = False

        if getattr(self, '_close_check_active', False):
            a0.ignore()
            return
        if block_for_sync():
            return
        reception = getattr(self, "native_reception_view", None)
        confirm_setup = getattr(reception, "_confirm_embedded_setup_close", None)
        self._close_check_active = True
        try:
            setup_confirmed = not callable(confirm_setup) or confirm_setup()
        finally:
            self._close_check_active = False
        if not setup_confirmed:
            a0.ignore()
            return
        if block_for_sync():
            return
        if reception is not None and any(worker.isRunning() for worker in reception.workers):
            a0.ignore()
            reception.status.setText("正在完成当前草稿请求，请稍后关闭")
            notify_draft_busy()
            return
        self._closing = True
        self._startup_timer.stop()
        if reception is not None:
            try:
                reception.pause_native_auto()
            except Exception as exc:
                a0.ignore()
                self._closing = False
                self.logger.warning(f"关闭时暂停接待请求异常：{type(exc).__name__}")
                InfoBar.warning(title='暂不能关闭',
                                content='暂停接待的结果未确认，请核对各店接待状态后再操作。',
                                parent=self, position=InfoBarPosition.TOP, duration=6000)
                return
        if reception is not None and any(worker.isRunning() for worker in reception.workers):
            a0.ignore()
            # This branch asks the operator to close again later; no close
            # retry is scheduled, so normal navigation must remain available.
            self._closing = False
            reception.status.setText("已请求暂停接待，请核对接待状态；草稿完成后可再关闭")
            notify_draft_busy()
            return
        if reception is not None:
            if not reception.dispose():
                a0.ignore()
                QTimer.singleShot(150, self.close)
                return
        shop_manager = getattr(self, "reception_shop_manager_view", None)
        if shop_manager is not None:
            shop_manager.dispose()
        try:
            from ui.auto_reply.manager import auto_reply_manager
            auto_reply_manager.stop_all()
        except Exception as exc:
            self.logger.warning(f"关闭窗口时停止自动回复失败：{exc}")
        a0.accept()
