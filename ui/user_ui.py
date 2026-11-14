# 账号管理界面

import asyncio
from typing import Any, Dict, Optional
from PyQt6.QtCore import Qt, pyqtSignal, QThread, pyqtSignal as Signal, QTimer
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QVBoxLayout, QWidget, QLabel,
                            QMessageBox, QDialog, QFormLayout, QGridLayout)
from PyQt6.QtGui import QFont, QPixmap, QPainter, QPainterPath
from qfluentwidgets import (CardWidget, SubtitleLabel, CaptionLabel, BodyLabel,
                           PrimaryPushButton, PushButton, StrongBodyLabel,
                           InfoBadge, ScrollArea, FluentIcon as FIF,
                           SwitchButton, TransparentToolButton, ToolButton)
from database.db_manager import db_manager
from Channel.pinduoduo.pdd_login import login_pdd
from utils.logger_loguru import get_logger
import requests

logger = get_logger("UserUI")

class LogoLoaderThread(QThread):
    """异步加载Logo的线程"""
    logo_loaded = pyqtSignal(QPixmap)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            response = requests.get(self.url, timeout=10)
            response.raise_for_status()
            
            pixmap = QPixmap()
            pixmap.loadFromData(response.content)

            if pixmap.isNull():
                raise ValueError("Loaded data is not a valid image.")

            # 创建圆形pixmap
            size = 60
            circular_pixmap = QPixmap(size, size)
            circular_pixmap.fill(Qt.GlobalColor.transparent)

            painter = QPainter(circular_pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            path = QPainterPath()
            path.addEllipse(0, 0, size, size)
            
            painter.setClipPath(path)
            
            # 缩放并绘制原始图片
            scaled_pixmap = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap(0, 0, scaled_pixmap)
            painter.end()

            self.logo_loaded.emit(circular_pixmap)
        except Exception as e:
            logger.error(f"Failed to load logo from {self.url}: {e}")
            self.logo_loaded.emit(QPixmap()) # 失败时发射空pixmap

class LoginThread(QThread):
    """登录验证线程"""
    login_finished = Signal(object)  # 登录完成信号，传递结果(字典或bool)
    
    def __init__(self, account_data):
        super().__init__()
        self.account_data = account_data
        
    def run(self):
        """在后台线程中执行登录"""
        try:
            # 创建事件循环
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            # 执行登录
            result = loop.run_until_complete(
                login_pdd(
                    name=self.account_data["username"],
                    password=self.account_data["password"]
                )
            )
            
            loop.close()
            self.login_finished.emit(result)
            
        except Exception as e:
            logger.error(f"登录线程异常: {e}")
            self.login_finished.emit(False)


class AccountCard(CardWidget):
    """账号卡片组件（竖版 · 玻璃科技质感）"""

    # 定义信号
    edit_clicked = pyqtSignal(dict)
    delete_clicked = pyqtSignal(dict)
    verify_clicked = pyqtSignal(dict)
    flags_changed = pyqtSignal(dict)

    GLASS_QSS = """
    AccountCard {
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
            stop:0 rgba(40, 60, 100, 0.28),
            stop:1 rgba(20, 30, 60, 0.22));
        border: 1px solid rgba(120, 160, 255, 0.22);
        border-radius: 16px;
    }
    AccountCard:hover {
        border: 1px solid rgba(120, 170, 255, 0.55);
    }
    """

    def __init__(self, account_data: dict, parent=None):
        super().__init__(parent)
        self.account_data = account_data
        self.shop_id = str(account_data.get("shop_id", ""))
        self.shop_name = account_data.get("shop_name", "")
        self.shop_logo = account_data.get("shop_logo")
        self.account_name = account_data.get("username", "")
        self.platform = account_data.get("channel_name", "")
        self.status = self.getStatusText(account_data.get("status", 0))
        self.account_type = account_data.get("account_type") or "unknown"
        self.auto_reply = account_data.get("auto_reply_enabled", True)
        self.ai_enabled = account_data.get("ai_enabled", True)
        self.setStyleSheet(self.GLASS_QSS)
        self.setupUI()
        self.connectSignals()
        self.loadLogo()

    def getStatusText(self, status_code) -> str:
        status_map = {0: "休息", 1: "在线", 3: "离线", None: "未验证"}
        return status_map.get(status_code, "未知")

    def setupUI(self):
        self.setMinimumHeight(230)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        layout.addWidget(self._createTopRow())
        layout.addWidget(self._createRoleBadge())

        name_label = StrongBodyLabel(self.shop_name or "未命名店铺")
        name_label.setFont(QFont("Microsoft YaHei UI", 13, QFont.Weight.Bold))
        name_label.setStyleSheet("color: #1B2938;")
        name_label.setWordWrap(True)
        layout.addWidget(name_label)

        layout.addWidget(self._createMetaLine("登录名", self.account_name))
        layout.addWidget(self._createMetaLine("店铺ID", self.shop_id))
        layout.addWidget(self._createSwitchRow())
        layout.addStretch()
        layout.addWidget(self._createButtons())

    def _createTopRow(self):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)

        self.logo_label = QLabel()
        self.logo_label.setFixedSize(56, 56)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setStyleSheet(
            "border-radius: 28px; border: 1px solid rgba(120,160,255,0.55);"
            " background-color: rgba(255,255,255,0.35); color: #66758A;")
        self.logo_label.setText("加载中")
        self.logo_label.setWordWrap(True)

        self.status_dot = QLabel()
        self.status_dot.setFixedSize(12, 12)
        color = {"在线": "#3fb950", "离线": "#f85149", "休息": "#58a6ff"}.get(self.status, "#d29922")
        self.status_dot.setStyleSheet(f"background:{color}; border-radius:6px; border:none;")
        self.status_text = CaptionLabel(self.status)
        self.status_text.setStyleSheet("color: #66758A; border:none; background:transparent;")

        h.addWidget(self.logo_label)
        h.addStretch()
        h.addWidget(self.status_dot)
        h.addWidget(self.status_text)
        return row

    def _createRoleBadge(self):
        text = {"main": "主账号", "sub": "子账号"}.get(self.account_type, "身份未知")
        badge = QLabel(text)
        is_sub = self.account_type == "sub"
        bg = "rgba(210,153,34,0.18)" if is_sub else "rgba(63,185,80,0.16)"
        bd = "rgba(210,153,34,0.45)" if is_sub else "rgba(63,185,80,0.4)"
        fg = "#e3b341" if is_sub else "#7ee787"
        badge.setStyleSheet(
            f"background:{bg}; border:1px solid {bd}; color:{fg};"
            " border-radius:9px; padding:2px 10px;")
        badge.setFixedHeight(22)
        badge.setMaximumWidth(90)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return badge

    def _createMetaLine(self, label, value):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        lab = CaptionLabel(label)
        lab.setStyleSheet("color:#6b7c93; border:none; background:transparent;")
        lab.setFixedWidth(48)
        val = CaptionLabel(str(value) if value else "-")
        val.setStyleSheet("color:#142235; border:none; background:transparent;")
        val.setWordWrap(True)
        h.addWidget(lab)
        h.addWidget(val, 1)
        return row

    def _createSwitchRow(self):
        wrap = QWidget()
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(6)

        self.auto_reply_switch = SwitchButton()
        self.auto_reply_switch.setChecked(bool(self.auto_reply))
        self.ai_switch = SwitchButton()
        self.ai_switch.setChecked(bool(self.ai_enabled))

        for text, sw in (("自动回复", self.auto_reply_switch), ("AI 接待", self.ai_switch)):
            r = QWidget()
            rh = QHBoxLayout(r)
            rh.setContentsMargins(0, 0, 0, 0)
            lab = CaptionLabel(text)
            lab.setStyleSheet("color:#142235; border:none; background:transparent;")
            rh.addWidget(lab)
            rh.addStretch()
            rh.addWidget(sw)
            v.addWidget(r)
        return wrap

    def _createButtons(self):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.verify_btn = TransparentToolButton(FIF.SYNC)
        self.edit_btn = TransparentToolButton(FIF.EDIT)
        self.delete_btn = TransparentToolButton(FIF.DELETE)
        for b, tip in ((self.verify_btn, "验证连接"), (self.edit_btn, "编辑"),
                       (self.delete_btn, "删除")):
            b.setToolTip(tip)
            b.setFixedSize(38, 34)
            h.addWidget(b)
        h.addStretch()
        return row

    def loadLogo(self):
        if self.shop_logo:
            def _start():
                self.logo_loader_thread = LogoLoaderThread(self.shop_logo)
                self.logo_loader_thread.logo_loaded.connect(self.setLogo)
                self.logo_loader_thread.start()
            QTimer.singleShot(200, _start)
        else:
            self.logo_label.setText("无Logo")

    def setLogo(self, pixmap: QPixmap):
        if not pixmap.isNull():
            scaled = pixmap.scaled(56, 56, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            out = QPixmap(56, 56)
            out.fill(Qt.GlobalColor.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            path.addEllipse(0, 0, 56, 56)
            p.setClipPath(path)
            p.drawPixmap(0, 0, scaled)
            p.end()
            self.logo_label.setPixmap(out)
        else:
            self.logo_label.setText("加载失败")

    def connectSignals(self):
        self.verify_btn.clicked.connect(lambda: self.verify_clicked.emit(self.account_data))
        self.edit_btn.clicked.connect(lambda: self.edit_clicked.emit(self.account_data))
        self.delete_btn.clicked.connect(lambda: self.delete_clicked.emit(self.account_data))
        self.auto_reply_switch.checkedChanged.connect(self._onFlagsChanged)
        self.ai_switch.checkedChanged.connect(self._onFlagsChanged)

    def _onFlagsChanged(self, *_):
        self.account_data["auto_reply_enabled"] = self.auto_reply_switch.isChecked()
        self.account_data["ai_enabled"] = self.ai_switch.isChecked()
        self.flags_changed.emit(self.account_data)

    def setVerifyStatus(self, is_verifying: bool):
        self.verify_btn.setEnabled(not is_verifying)

    def updateStatus(self, new_status):
        self.account_data["status"] = new_status
        self.status = self.getStatusText(new_status)
        color = {"在线": "#3fb950", "离线": "#f85149", "休息": "#58a6ff"}.get(self.status, "#d29922")
        self.status_dot.setStyleSheet(f"background:{color}; border-radius:6px; border:none;")
        self.status_text.setText(self.status)




class UserManagerWidget(QFrame):
    """用户管理主界面"""
    
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.accounts_data = []  # 存储账号数据
        self._loaded_once = False
        self.setupUI()
        QTimer.singleShot(300, self._maybeLoadOnShow)
        
    def showEvent(self, event):
        super().showEvent(event)
        self._maybeLoadOnShow()
    
    def _maybeLoadOnShow(self):
        if not self._loaded_once and self.isVisible():
            self._loaded_once = True
            self.loadAccountsFromDB()
        
    def setupUI(self):
        """设置主界面UI"""
        # 主布局
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(30, 30, 30, 30)
        main_layout.setSpacing(25)
        
        # 创建头部区域
        header_widget = self.createHeaderWidget()
        
        # 创建内容区域
        content_widget = self.createContentWidget()
        
        # 连接按钮信号
        self.add_btn.clicked.connect(self.onAddAccount)
        self.refresh_btn.clicked.connect(self.reloadAccounts)
        
        # 添加到主布局
        main_layout.addWidget(header_widget)
        main_layout.addWidget(content_widget, 1)
        
        # 设置对象名
        self.setObjectName("账号管理")
    
    def createHeaderWidget(self):
        """创建头部区域"""
        header_widget = QWidget()
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(20)
        
        # 标题
        title_label = SubtitleLabel("账号管理")
        # 统计信息
        self.stats_label = CaptionLabel("共 0 个账号")
        
        # 左侧标题区域
        title_area = QWidget()
        title_layout = QVBoxLayout(title_area)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(5)
        title_layout.addWidget(title_label)
        title_layout.addWidget(self.stats_label)
        
        # 添加账号按钮
        self.add_btn = PrimaryPushButton("添加账号")
        self.add_btn.setIcon(FIF.ADD)
        self.add_btn.setFixedSize(120, 40)
        
        # 刷新按钮
        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.setIcon(FIF.UPDATE)
        self.refresh_btn.setFixedSize(80, 40)
        
        # 按钮容器
        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(10)
        buttons_layout.addWidget(self.refresh_btn)
        buttons_layout.addWidget(self.add_btn)
        
        # 添加到头部布局
        header_layout.addWidget(title_area)
        header_layout.addStretch()
        header_layout.addWidget(buttons_widget)
        
        return header_widget
    
    def createContentWidget(self):
        """创建内容区域"""
        content_widget = QWidget()# 内容区域
        content_layout = QVBoxLayout(content_widget)# 内容区域布局
        content_layout.setContentsMargins(0, 0, 0, 0)# 设置内容区域边距
        content_layout.setSpacing(0)# 设置内容区域间距
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)# 设置内容区域顶部对齐

        # 滚动区域
        self.scroll_area = ScrollArea()# 滚动区域
        self.scroll_area.setWidgetResizable(True)# 设置滚动区域可调整大小
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)# 设置水平滚动条不可见
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)# 设置垂直滚动条根据需要显示
        # 去除边框
        self.scroll_area.setStyleSheet("""
            ScrollArea {
                border: none;
                background-color: transparent;
            }
        """)
        
        # 账号列表容器
        self.accounts_container = QWidget()
        self.accounts_layout = QGridLayout(self.accounts_container)
        self.accounts_layout.setSpacing(16)  # 卡片间距
        self.accounts_layout.setContentsMargins(20, 20, 20, 20)  # 容器内边距
        self.accounts_layout.setAlignment(Qt.AlignmentFlag.AlignTop)  # 顶部对齐
        # 4 列等宽
        for col in range(4):
            self.accounts_layout.setColumnStretch(col, 1)
        
        # 设置容器样式，去除边框
        self.accounts_container.setStyleSheet("""
            QWidget {
                background-color: transparent;
                border: none;
            }
        """)
        
        # 设置滚动区域内容
        self.scroll_area.setWidget(self.accounts_container)
        
        # 添加到内容布局
        content_layout.addWidget(self.scroll_area)
        
        return content_widget
    
    def loadAccountsFromDB(self):
        """从数据库加载账号数据"""
        try:
            self.accounts_data = []
            
            # 获取所有渠道
            channels = db_manager.get_all_channels()
            
            for channel in channels:
                channel_name = channel["channel_name"]
                
                # 获取该渠道下的所有店铺
                shops = db_manager.get_shops_by_channel(channel_name)
                
                for shop in shops:
                    shop_id = shop["shop_id"]
                    
                    # 获取该店铺下的所有账号
                    accounts = db_manager.get_accounts_by_shop(channel_name, shop_id)
                    
                    for account in accounts:
                        account_data = {
                            "channel_name": channel_name,
                            "shop_id": shop_id,
                            "shop_name": shop["shop_name"],
                            "shop_logo": shop.get("shop_logo"),
                            "user_id": account["user_id"],
                            "username": account["username"],
                            "password": account["password"],
                            "status": account["status"],
                            "cookies": account.get("cookies"),
                            "account_type": account.get("account_type"),
                            "auto_reply_enabled": account.get("auto_reply_enabled", True),
                            "ai_enabled": account.get("ai_enabled", True),
                        }
                        self.accounts_data.append(account_data)
            
            self.refreshAccountList()
            
        except Exception as e:
            logger.error(f"加载账号数据失败: {e}")

    

    def refreshAccountList(self):
        """刷新账号列表"""
        # 清空现有卡片
        self.clearAccountList()

        # 添加账号卡片到 4 列网格
        for index, account_data in enumerate(self.accounts_data):
            account_card = AccountCard(account_data)
            row, col = divmod(index, 4)
            self.accounts_layout.addWidget(account_card, row, col)

            # 连接卡片信号
            account_card.verify_clicked.connect(self.onVerifyAccount)
            account_card.edit_clicked.connect(self.onEditAccount)
            account_card.delete_clicked.connect(self.onDeleteAccount)
            account_card.flags_changed.connect(self.onAccountFlagsChanged)

        # 更新统计信息
        self.updateStats()

    def clearAccountList(self):
        """清空账号列表"""
        while self.accounts_layout.count():
            child = self.accounts_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def onAccountFlagsChanged(self, account_data: dict):
        """卡片开关变化：回写数据库的自动回复 / AI 开关。"""
        try:
            db_manager.update_account_flags(
                channel_name=account_data.get("channel_name", "pinduoduo"),
                shop_id=str(account_data.get("shop_id", "")),
                user_id=str(account_data.get("user_id", "")),
                auto_reply_enabled=account_data.get("auto_reply_enabled"),
                ai_enabled=account_data.get("ai_enabled"),
            )
        except Exception as e:
            logger.warning(f"账号开关回写失败: {e}")
    
    def updateStats(self):
        """更新统计信息"""
        count = len(self.accounts_data)
        self.stats_label.setText(f"共 {count} 个账号")

    def reloadAccounts(self):
        """重新加载账号"""
        self.loadAccountsFromDB()
    
    def onVerifyAccount(self, account_data: dict):
        """验证账号"""
        if not account_data.get("password"):
            from ui.shop_login import ShopLoginDialog
            dialog = ShopLoginDialog(self, account=account_data)
            dialog.verified.connect(self.onAddAccountLoginFinished)
            self._shop_login_dialogs = getattr(self, "_shop_login_dialogs", []) + [dialog]
            dialog.show()
            dialog.open_browser()
            return
        # 找到对应的账号卡片
        account_card = None
        for i in range(self.accounts_layout.count() - 1):  # -1 因为最后一个是stretch
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AccountCard) and widget.account_data == account_data:
                account_card = widget
                break
        
        if not account_card:
            return
            
        # 设置验证状态
        account_card.setVerifyStatus(True)
        
        # 创建并启动登录线程
        self.login_thread = LoginThread(account_data)
        self.login_thread.login_finished.connect(
            lambda result: self.onLoginFinished(account_card, account_data, result)
        )
        self.login_thread.start()
    
    def onLoginFinished(self, account_card: AccountCard, account_data: dict, result: Optional[Dict[str, Any]]):
        """登录完成回调"""
        # 恢复验证按钮状态
        account_card.setVerifyStatus(False)
        
        try:
            if result:  # 登录成功，result是一个包含信息的字典
                # 首先更新cookies（重要！）
                cookies_updated = db_manager.update_account_cookies(
                    channel_name=account_data["channel_name"],
                    shop_id=account_data["shop_id"],
                    user_id=account_data["user_id"],
                    cookies=result.get("cookies")
                )
                
                # 然后更新账号状态为在线
                status_updated = db_manager.update_account_status(
                    account_data["channel_name"],
                    account_data["shop_id"],
                    account_data["user_id"],
                    1  # 在线状态
                )
                
                if cookies_updated and status_updated:
                    # 更新卡片状态显示
                    account_card.updateStatus(1)
                    QMessageBox.information(self, "验证成功", f"账号 '{account_data['username']}")
               
            else:  # 登录失败，result为False
                # 登录失败，更新数据库状态为离线
                db_manager.update_account_status(
                    account_data["channel_name"],
                    account_data["shop_id"],
                    account_data["user_id"],
                    3  # 离线状态
                )
                
                # 更新卡片状态显示
                account_card.updateStatus(3)
                
                QMessageBox.warning(self, "验证失败", f"账号 '{account_data['username']}' 验证失败，请检查账号密码！")
                
        except Exception as e:
            QMessageBox.critical(self, "错误", f"更新账号状态时发生错误：{str(e)}")
            
        # 重新加载数据以确保同步
        self.reloadAccounts()

    def onAddAccount(self):
        """Add only a browser-verified real platform account."""
        main = self.parentWidget()
        while main is not None:
            reception = getattr(main, "native_reception_view", None)
            if reception is not None:
                main.switchTo(reception)
                reception.open_add_shop(platform="pinduoduo")
                return
            main = main.parentWidget()
        from ui.shop_login import ShopLoginDialog
        dialogs = getattr(self, "_shop_login_dialogs", [])
        dialog = ShopLoginDialog(self)
        dialog.verified.connect(self.onAddAccountLoginFinished)
        dialogs.append(dialog)
        self._shop_login_dialogs = dialogs
        dialog.show()
        dialog.open_browser()

    @staticmethod
    def _bind_browser_result(result):
        if result.get("browser_session_id"):
            from core.shop_sessions import ShopSessionRegistry
            ShopSessionRegistry().bind(result["browser_session_id"], result)

    def onAddAccountLoginFinished(self, result: Optional[Dict[str, Any]]):
        """处理添加账号时的登录结果"""
        # 恢复添加按钮状态
        self.add_btn.setEnabled(True)
        self.add_btn.setText("添加账号")

        if not result:
            QMessageBox.warning(self, "添加失败", "登录验证失败，请检查账号和密码后重试。")
            return

        try:
            channel_name = result["channel_name"]
            shop_id = result["shop_id"]
            shop_name = result["shop_name"]
            user_id = result["user_id"]
            username = result["username"]
            # 1. 检查账号是否已存在
            existing_account = db_manager.get_account(channel_name, shop_id, user_id)
            if existing_account:
                self._bind_browser_result(result)
                if not db_manager.update_account_cookies(channel_name, shop_id, user_id, result.get("cookies")):
                    raise RuntimeError("登录凭据保存失败，请重试核验")
                QMessageBox.information(self, "提示", f"店铺 '{shop_name}' 的登录信息已更新。请在工作台接入会话。")
                self.reloadAccounts()
                return

            # 2. 检查店铺是否存在，不存在则添加
            existing_shop = db_manager.get_shop(channel_name, shop_id)
            if not existing_shop:
                db_manager.add_shop(
                    channel_name=channel_name,
                    shop_id=shop_id,
                    shop_name=shop_name,
                    shop_logo=result.get("shop_logo"),
                    description=f"由登录自动添加"
                )
                logger.info(f"新店铺 '{shop_name}' 已自动添加。")

            # 3. 添加新账号
            # 注意：这里的add_account可能需要更多参数，我们传递所有已知信息
            success = db_manager.add_account(
                channel_name=channel_name,
                shop_id=shop_id,
                username=username,
                password=result["password"],
                user_id=result.get("user_id"),
                cookies=result.get("cookies"),
                account_type=result.get("account_type"),
                # 扫码登录的新店铺默认直接在线接待（运营者登录就是为了开店接待）。
                auto_reply_enabled=True,
                ai_enabled=True,
            )

            if success:
                self._bind_browser_result(result)
                QMessageBox.information(self, "成功", f"账号 '{username}' 已成功添加到店铺 '{shop_name}'！")
                self.reloadAccounts()
            else:
                QMessageBox.warning(self, "失败", "账号添加失败，数据写入时发生错误。")

        except Exception as e:
            QMessageBox.critical(self, "严重错误", f"添加账号过程中发生严重错误：{str(e)}")
            logger.error(f"添加账号过程中发生错误: {e}")
    
    def onEditAccount(self, account_data: dict):
        """编辑账号回调"""
        dialog = EditAccountDialog(account_data, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_data = dialog.getAccountData()
            try:
                # 检查密码或状态是否变化
                username_changed = new_data["username"] != account_data["username"]
                password_changed = new_data["password"] != account_data["password"]
                status_changed = new_data["status"] != account_data["status"]

                if not (username_changed or password_changed or status_changed):
                    QMessageBox.information(self, "提示", "账号信息未发生变化。")
                    return

                update_info_success = True
                update_status_success = True

                # 如果用户名或密码发生变化，则统一更新
                if username_changed or password_changed:
                    update_info_success = db_manager.update_account_info(
                        channel_name=new_data["channel_name"],
                        shop_id=new_data["shop_id"],
                        user_id=new_data["user_id"],
                        username=new_data["username"],
                        password=new_data["password"],
                        cookies=account_data.get("cookies")
                    )
                
                # 如果状态变化，仅更新状态
                if status_changed:
                    update_status_success = db_manager.update_account_status(
                        channel_name=new_data["channel_name"],
                        shop_id=new_data["shop_id"],
                        user_id=new_data["user_id"],
                        status=new_data["status"]
                    )
                
                if update_info_success and update_status_success:
                    QMessageBox.information(self, "成功", "账号信息更新成功！")
                    self.reloadAccounts()
                else:
                    error_parts = []
                    if not update_info_success:
                        error_parts.append("基本信息(用户名/密码)")
                    if not update_status_success:
                        error_parts.append("状态")
                    error_message = f"更新以下信息失败: {', '.join(error_parts)}。\n数据库未找到对应条目或发生错误，请检查日志。"
                    QMessageBox.warning(self, "更新失败", error_message)
                
            except Exception as e:
                QMessageBox.critical(self, "错误", f"更新账号信息时发生错误：{str(e)}")
    

    
    def onDeleteAccount(self, account_data: dict):
        """删除账号回调"""
        reply = QMessageBox.question(
            self,
            "确认删除",
            f"确定要删除账号 '{account_data['username']}' 吗？\n"
            f"店铺：{account_data['shop_name']}\n"
            "此操作不可撤销！",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            try:
                success = db_manager.delete_account(
                    account_data["channel_name"],
                    account_data["shop_id"],
                    account_data["user_id"]
                )
                
                if success:
                    QMessageBox.information(self, "成功", "账号删除成功！")
                    self.reloadAccounts()
                else:
                    QMessageBox.warning(self, "失败", "账号删除失败！")
                    
            except Exception as e:
                QMessageBox.critical(self, "错误", f"删除账号时发生错误：{str(e)}")


class EditAccountDialog(QDialog):
    """编辑账号对话框"""
    
    def __init__(self, account_data: dict, parent=None):
        super().__init__(parent)
        self.account_data = account_data
        self.setWindowTitle("编辑账号")
        self.setModal(True)
        self.resize(400, 350)
        self.setupUI()
    
    def setupUI(self):
        """设置对话框UI"""
        from qfluentwidgets import LineEdit, ComboBox
        
        layout = QFormLayout(self)
        
        # 显示不可编辑的信息
        
        # 渠道信息（只读）
        self.channel_label = QLabel(self.account_data["channel_name"])
        self.channel_label.setStyleSheet("color: #66758A; font-weight: bold;")
        layout.addRow("渠道:", self.channel_label)
        
        # 店铺信息（只读）
        shop_info = f"{self.account_data['shop_name']} ({self.account_data['shop_id']})"
        self.shop_label = QLabel(shop_info)
        self.shop_label.setStyleSheet("color: #66758A; font-weight: bold;")
        layout.addRow("店铺:", self.shop_label)
        
        # 用户名（可编辑）
        self.username_edit = LineEdit()
        self.username_edit.setText(self.account_data["username"])
        self.username_edit.setPlaceholderText("请输入用户名")
        layout.addRow("用户名:", self.username_edit)
        
        # 密码（可编辑）
        self.password_edit = LineEdit()
        self.password_edit.setText(self.account_data["password"])
        self.password_edit.setEchoMode(LineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("输入新密码")
        
        # 显示密码按钮
        self.show_password_btn = PushButton("显示")
        self.show_password_btn.setFixedSize(60, 32)
        self.show_password_btn.clicked.connect(self.togglePasswordVisibility)
        
        # 密码行容器
        password_container = QWidget()
        password_layout = QHBoxLayout(password_container)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.addWidget(self.password_edit)
        password_layout.addWidget(self.show_password_btn)
        
        layout.addRow("密码:", password_container)
        
        # 状态选择
        self.status_combo = ComboBox()
        status_options = [
            ("休息", 0),
            ("在线", 1), 
            ("离线", 3),
            ("未验证", None)
        ]
        
        current_status_index = 0
        for i, (text, value) in enumerate(status_options):
            self.status_combo.addItem(text)
            self.status_combo.setItemData(i, value)
            if value == self.account_data["status"]:
                current_status_index = i
        
        self.status_combo.setCurrentIndex(current_status_index)
        layout.addRow("状态:", self.status_combo)
        
        # 按钮
        from qfluentwidgets import PrimaryPushButton
        buttons_layout = QHBoxLayout()
        self.ok_btn = PrimaryPushButton("确定")
        self.cancel_btn = PushButton("取消")
        
        buttons_layout.addStretch()
        buttons_layout.addWidget(self.cancel_btn)
        buttons_layout.addWidget(self.ok_btn)
        
        layout.addRow(buttons_layout)
        
        # 连接信号
        self.ok_btn.clicked.connect(self.validateAndAccept)
        self.cancel_btn.clicked.connect(self.reject)
    
    def togglePasswordVisibility(self):
        """切换密码显示/隐藏"""
        from qfluentwidgets import LineEdit
        if self.password_edit.echoMode() == LineEdit.EchoMode.Password:
            self.password_edit.setEchoMode(LineEdit.EchoMode.Normal)
            self.show_password_btn.setText("隐藏")
        else:
            self.password_edit.setEchoMode(LineEdit.EchoMode.Password)
            self.show_password_btn.setText("显示")
    
    def validateAndAccept(self):
        """验证输入并接受"""
        if not self.username_edit.text().strip():
            QMessageBox.warning(self, "输入错误", "用户名不能为空！")
            return
            
        if not self.password_edit.text().strip():
            QMessageBox.warning(self, "输入错误", "密码不能为空！")
            return
            
        self.accept()
    
    def getAccountData(self) -> dict:
        """获取编辑后的账号数据"""
        return {
            "channel_name": self.account_data["channel_name"],
            "shop_id": self.account_data["shop_id"],
            "shop_name": self.account_data["shop_name"],
            "user_id": self.account_data["user_id"],  # 传递user_id
            "username": self.username_edit.text().strip(),
            "password": self.password_edit.text().strip(),
            "status": self.status_combo.currentData()
        }


class AddAccountDialog(QDialog):
    """添加账号对话框（通过登录）"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("通过登录添加账号")
        self.setModal(True)
        self.resize(400, 200)
        self.setupUI()
    
    def setupUI(self):
        """设置对话框UI"""
        from qfluentwidgets import LineEdit, PrimaryPushButton, PushButton

        layout = QFormLayout(self)
        layout.setSpacing(15)
        
        # 账号信息
        self.username_edit = LineEdit(self)
        self.username_edit.setPlaceholderText("请输入拼多多账号用户名")
        self.username_edit.setFixedSize(300, 32)
        self.password_edit = LineEdit(self)
        self.password_edit.setEchoMode(LineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("请输入密码")
        self.password_edit.setFixedSize(300, 32)
        layout.addRow("用户名:", self.username_edit)
        layout.addRow("密码:", self.password_edit)
        
        # 按钮
        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 15, 0, 0)
        buttons_layout.addStretch()
        
        self.ok_btn = PrimaryPushButton("确定")
        self.cancel_btn = PushButton("取消")
        
        buttons_layout.addWidget(self.cancel_btn)
        buttons_layout.addWidget(self.ok_btn)
        
        layout.addRow(buttons_widget)
        
        # 连接信号
        self.ok_btn.clicked.connect(self.validateAndAccept)
        self.cancel_btn.clicked.connect(self.reject)
    
    def validateAndAccept(self):
        """验证输入并接受"""
        if not self.username_edit.text().strip():
            QMessageBox.warning(self, "输入错误", "用户名不能为空！")
            return
            
        if not self.password_edit.text().strip():
            QMessageBox.warning(self, "输入错误", "密码不能为空！")
            return
            
        self.accept()
        
    def getAccountInfo(self) -> dict:
        """获取账号信息"""
        return {
            "username": self.username_edit.text().strip(),
            "password": self.password_edit.text().strip()
        }
