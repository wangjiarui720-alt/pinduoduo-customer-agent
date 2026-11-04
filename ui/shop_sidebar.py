"""Shop selection and reception controls for the existing conversation workspace."""
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QListWidget, QListWidgetItem, QCheckBox


class ShopSidebar(QFrame):
    shop_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("customer-panel")
        self.setMinimumWidth(190)
        self.selected_shop = ""
        self.accounts = []
        self._snapshot = None
        self._filter = "all"
        layout = QVBoxLayout(self)
        title = QHBoxLayout()
        title.addWidget(QLabel("拼多多店铺"))
        add = QPushButton("登录")
        add.clicked.connect(self._login)
        title.addWidget(add)
        layout.addLayout(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索店铺名称")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)
        tabs = QHBoxLayout()
        self.tabs = {}
        for key, text in (("all", "全部"), ("duty", "值班"), ("online", "已登录"), ("offline", "待登录")):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setChecked(key == "all")
            button.setStyleSheet("QPushButton {padding: 2px; min-height: 28px;} QPushButton:checked {color:#245A92; background:#EAF3FF; border-color:#8AB5DE;}")
            button.clicked.connect(lambda checked=False, k=key: self._set_filter(k))
            tabs.addWidget(button)
            self.tabs[key] = button
        layout.addLayout(tabs)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._selected)
        layout.addWidget(self.list, 1)
        self.state = QLabel("选择店铺后可核验登录、接入会话")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.auto = QCheckBox("自动回复")
        self.ai = QCheckBox("AI 接待")
        self.auto.clicked.connect(self._save_flags)
        self.ai.clicked.connect(self._save_flags)
        layout.addWidget(self.auto)
        layout.addWidget(self.ai)
        self.login_button = QPushButton("核验 / 重新登录")
        self.login_button.clicked.connect(self._relogin)
        layout.addWidget(self.login_button)
        self.connect_button = QPushButton("接入会话")
        self.connect_button.clicked.connect(self._connect)
        layout.addWidget(self.connect_button)
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def _set_filter(self, key):
        self._filter = key
        for name, button in self.tabs.items():
            button.setChecked(name == key)
        self.refresh()

    @staticmethod
    def _account_key(account):
        return (str(account["shop_id"]), str(account["user_id"]))

    def refresh(self, *_):
        previous_item = self.list.currentItem()
        previous_key = previous_item.data(Qt.ItemDataRole.UserRole) if previous_item else None
        previous_text = previous_item.text() if previous_item else ""
        try:
            from database.db_manager import db_manager
            from Channel.pinduoduo.core.pdd_utils import get_pdd_connection_status
            from ui.auto_reply.manager import auto_reply_manager
            from core.shop_sessions import ShopSessionRegistry
            import time
            registry = ShopSessionRegistry()
            self.accounts = [a for a in db_manager.get_all_accounts_with_details() if a["channel_name"] == "pinduoduo"]
            connections = {(str(s.shop_id), str(s.user_id)): s for s in get_pdd_connection_status()}
            rows = []
            counts = {"all": 0, "duty": 0, "online": 0, "offline": 0}
            for account in self.accounts:
                key = self._account_key(account)
                connection = connections.get(key)
                connected = bool(connection and connection.state.value == "connected")
                binding = registry.find(*key)
                verified = bool(binding and 0 <= time.time() - binding.get("verified_at", 0) < 60)
                online = connected or (verified and not (connection and connection.last_error))
                duty = connected and bool(account.get("auto_reply_enabled")) and bool(account.get("ai_enabled"))
                account["_connected"] = connected
                account["_running"] = auto_reply_manager.is_running(account)
                category = "duty" if duty else "online" if online else "offline"
                counts["all"] += 1
                counts["online"] += int(online)
                counts["duty"] += int(duty)
                counts["offline"] += int(not online)
                if self._filter != "all" and not (self._filter == category or self._filter == "online" and online):
                    continue
                if self.search.text().strip().casefold() not in str(account["shop_name"]).casefold():
                    continue
                label = "值班中" if duty else "已接入 · 自动回复暂停" if connected else "已登录 · 尚未接入" if online else "连接中" if account["_running"] else "未接入 · 请核验登录"
                rows.append((key, f"{account['shop_name']}\n{label}\n{account['username']}"))
            # A background status refresh must not change the shop being read
            # just because it moved from duty to offline while filtering.
            if (previous_key and previous_key not in {key for key, _ in rows}
                    and any(self._account_key(a) == previous_key for a in self.accounts)):
                rows.append((previous_key, previous_text.split("\n当前选择")[0] + "\n当前选择（筛选外保留）"))
            for key, title in (("all", "全部"), ("duty", "值班"), ("online", "已登录"), ("offline", "待登录")):
                self.tabs[key].setText(f"{title} {counts[key]}")
            snapshot = tuple(rows)
            current = self.list.currentItem()
            selected = current.data(Qt.ItemDataRole.UserRole) if current else None
            if snapshot != self._snapshot:
                self._snapshot = snapshot
                self.list.blockSignals(True)
                self.list.clear()
                all_item = QListWidgetItem("全部店铺")
                all_item.setData(Qt.ItemDataRole.UserRole, None)
                self.list.addItem(all_item)
                for key, text in rows:
                    item = QListWidgetItem(text)
                    item.setData(Qt.ItemDataRole.UserRole, key)
                    item.setToolTip(text)
                    self.list.addItem(item)
                    if key == selected:
                        self.list.setCurrentItem(item)
                if self.list.currentRow() < 0:
                    self.list.setCurrentRow(0)
                self.list.blockSignals(False)
                self._selected(self.list.currentItem(), None)
            self._update_controls()
        except Exception:
            self.state.setText("店铺状态暂不可用，请稍后重试")
            for control in (self.auto, self.ai, self.connect_button, self.login_button):
                control.setEnabled(False)

    def _account(self):
        item = self.list.currentItem()
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((a for a in self.accounts if self._account_key(a) == key), None)

    def _selected(self, current, previous):
        account = self._account()
        shop = str(account["shop_id"]) if account else ""
        if shop != self.selected_shop:
            self.selected_shop = shop
            self.shop_selected.emit(shop)
        self._update_controls()

    def _update_controls(self):
        account = self._account()
        for control in (self.auto, self.ai, self.connect_button, self.login_button):
            control.setEnabled(bool(account))
        if account:
            self.auto.setChecked(bool(account.get("auto_reply_enabled")))
            self.ai.setChecked(bool(account.get("ai_enabled")))
            self.connect_button.setText("断开会话接入" if account.get("_running") else "接入会话")
            self.state.setText("已连接消息通道" if account.get("_connected") else "平台登录与消息接入分别核验；保存的登录记录不代表当前在线")

    def _save_flags(self):
        from database.db_manager import db_manager
        account = self._account()
        if not account:
            return
        try:
            ok = db_manager.update_account_flags("pinduoduo", account["shop_id"], account["user_id"],
                auto_reply_enabled=self.auto.isChecked(), ai_enabled=self.ai.isChecked())
            if not ok:
                raise ValueError()
            self.refresh()
        except Exception:
            self._update_controls()
            self.state.setText("开关保存失败，请重试")

    def _connect(self):
        from ui.auto_reply.manager import auto_reply_manager
        account = self._account()
        if account:
            ok = (auto_reply_manager.stop_auto_reply(account) if account.get("_running")
                  else auto_reply_manager.start_auto_reply(account))
            self.refresh()
            if not ok:
                self.state.setText("会话接入操作失败，请检查运行日志")

    def _relogin(self):
        self._login(account=self._account())

    def _login(self, checked=False, account=None):
        from ui.shop_login import ShopLoginDialog
        dialog = ShopLoginDialog(self, account=account)
        dialog.verified.connect(self._save_login)
        self._dialogs = getattr(self, "_dialogs", []) + [dialog]
        dialog.show()
        dialog.open_browser()

    def _save_login(self, result):
        # Use the existing account manager for identity deduplication and saving.
        parent = self.parentWidget()
        while parent is not None:
            manager = getattr(parent, "user_manager_view", None)
            if manager is not None:
                manager.onAddAccountLoginFinished(result)
                self.refresh()
                return
            parent = parent.parentWidget()
        self.state.setText("请从主窗口的店铺管理保存账号；独立预览不会修改账号")
