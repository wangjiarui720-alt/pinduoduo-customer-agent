# 自动回复主界面模块
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QWidget, QMessageBox
from PyQt6.QtGui import QFont
from qfluentwidgets import (SubtitleLabel, CaptionLabel, PushButton, PrimaryPushButton,
                            ScrollArea, FluentIcon as FIF)
from utils.logger_loguru import get_logger
from utils.transfer_target import build_transfer_candidates, normalize_cs_uid
from database.db_manager import db_manager
from .card import AutoReplyCard
from .manager import auto_reply_manager
from .threads import SetStatusThread
from Channel.pinduoduo.core.pdd_utils import get_pdd_heartbeat_status_all


class AutoReplyUI(QFrame):
    """自动回复主界面"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.logger = get_logger()
        self.accounts_data = []
        self._loaded_once = False
        self._auto_reply_starting = False
        self.setupUI()
        QTimer.singleShot(300, self._maybeLoadOnShow)

        self.stats_timer = QTimer()
        self.stats_timer.timeout.connect(self.updateStats)
        self.stats_timer.start(5000)

        self.sync_timer = QTimer()
        self.sync_timer.timeout.connect(self._sync_auto_reply_status)
        self.sync_timer.start(10000)

        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.timeout.connect(self._refresh_heartbeat_summary)
        self.heartbeat_timer.start(5000)
        QTimer.singleShot(1200, self._refresh_heartbeat_summary)

        # 自动回复巡检：启动后定期补启动意外停止、但仍处于在线状态的账号。
        self.auto_reply_watchdog = QTimer(self)
        self.auto_reply_watchdog.timeout.connect(self.start_all_silent)
        self.auto_reply_watchdog.start(180000)

    def closeEvent(self, event):
        """窗口关闭时清理定时器"""
        try:
            if hasattr(self, 'stats_timer'):
                self.stats_timer.stop()
            if hasattr(self, 'sync_timer'):
                self.sync_timer.stop()
            if hasattr(self, 'heartbeat_timer'):
                self.heartbeat_timer.stop()
            event.accept()
        except Exception as e:
            self.logger.error(f"清理定时器失败: {e}")
            event.accept()

    def showEvent(self, event):
        super().showEvent(event)
        self._maybeLoadOnShow()

    def _maybeLoadOnShow(self):
        if not self._loaded_once and self.isVisible():
            self._loaded_once = True
            self.loadAccountsFromDB()

    def setupUI(self):
        """设置主界面UI"""
        from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout
        main_layout = QVBoxLayout(self)
        self.main_layout = main_layout
        main_layout.setContentsMargins(28, 24, 28, 24)
        main_layout.setSpacing(16)
        self.setStyleSheet("QFrame#自动回复 { background-color: #F5F7FA; }")

        header_widget = self.createHeaderWidget()
        content_widget = self.createContentWidget()

        self.refresh_btn.clicked.connect(self.reloadAccounts)
        self.start_all_btn.clicked.connect(self.onStartAllAutoReply)
        self.stop_all_btn.clicked.connect(self.stopAllAutoReply)

        main_layout.addWidget(header_widget)
        main_layout.addWidget(content_widget, 1)
        self.setObjectName("自动回复")

    def createHeaderWidget(self):
        """创建头部区域"""
        from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout
        header_widget = QWidget()
        header_layout = QHBoxLayout(header_widget)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(20)

        title_label = SubtitleLabel("客服工作台")
        title_label.setStyleSheet("color: #1B2938; font-size: 22px; font-weight: 600;")
        self.stats_label = CaptionLabel("共 0 个账号")
        self.running_stats_label = CaptionLabel("运行中: 0 个")
        self.running_stats_label.setStyleSheet("color: #4D6A59; font-weight: 600;")
        self.heartbeat_label = CaptionLabel("连接状态：检查中")
        self.heartbeat_label.setStyleSheet("color: #687789;")

        title_area = QWidget()
        title_layout = QVBoxLayout(title_area)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(5)
        title_layout.addWidget(title_label)
        title_layout.addWidget(self.stats_label)
        title_layout.addWidget(self.running_stats_label)
        title_layout.addWidget(self.heartbeat_label)

        self.log_toggle_btn = PushButton("收起日志")
        self.log_toggle_btn.setIcon(FIF.HISTORY)
        self.log_toggle_btn.setFixedSize(104, 40)
        self.log_toggle_btn.clicked.connect(self._toggle_log_panel)

        self.refresh_btn = PushButton("刷新")
        self.refresh_btn.setIcon(FIF.UPDATE)
        self.refresh_btn.setFixedSize(80, 40)

        self.start_all_btn = PrimaryPushButton("开始所有")
        self.start_all_btn.setIcon(FIF.PLAY_SOLID)
        self.start_all_btn.setFixedSize(120, 40)

        self.stop_all_btn = PushButton("停止所有")
        self.stop_all_btn.setIcon(FIF.CANCEL)
        self.stop_all_btn.setFixedSize(120, 40)

        buttons_widget = QWidget()
        buttons_layout = QHBoxLayout(buttons_widget)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.setSpacing(10)
        buttons_layout.addWidget(self.refresh_btn)
        buttons_layout.addWidget(self.log_toggle_btn)
        buttons_layout.addWidget(self.start_all_btn)
        buttons_layout.addWidget(self.stop_all_btn)

        header_layout.addWidget(title_area)
        header_layout.addStretch()
        header_layout.addWidget(buttons_widget)

        return header_widget

    def _refresh_heartbeat_summary(self):
        """将后台心跳汇总为低频、可读的连接状态提示。"""
        try:
            statuses = get_pdd_heartbeat_status_all()
            if not statuses:
                self.heartbeat_label.setText("连接状态：暂无连接")
                self.heartbeat_label.setStyleSheet("color: #687789;")
                return
            total = len(statuses)
            connected = sum(1 for item in statuses.values() if item.get("connection_state") == "connected")
            errors = sum(1 for item in statuses.values() if item.get("connection_state") == "error")
            if errors:
                text, color = f"连接状态：{connected}/{total} 在线 · {errors} 个异常", "#B63343"
            elif connected == total:
                text, color = f"连接状态：{connected}/{total} 在线 · 心跳正常", "#4D6A59"
            else:
                text, color = f"连接状态：{connected}/{total} 在线 · 正在连接", "#A16A19"
            self.heartbeat_label.setText(text)
            self.heartbeat_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        except Exception as exc:
            self.logger.debug(f"刷新心跳状态失败: {exc}")

    def set_log_panel(self, log_panel):
        """Keep the single runtime log viewer inside the primary workbench."""
        self.log_panel = log_panel
        log_panel.setParent(self)
        log_panel.setMinimumHeight(190)
        log_panel.setMaximumHeight(300)
        self.main_layout.addWidget(log_panel, 0)

    def _toggle_log_panel(self):
        panel = getattr(self, "log_panel", None)
        if panel is None:
            return
        panel.setVisible(not panel.isVisible())
        self.log_toggle_btn.setText("收起日志" if panel.isVisible() else "展开日志")

    def createContentWidget(self):
        """创建内容区域"""
        from PyQt6.QtWidgets import QVBoxLayout
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.scroll_area = ScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setStyleSheet("""
            ScrollArea {
                border: none;
                background-color: transparent;
            }
        """)

        self.accounts_container = QWidget()
        self.accounts_layout = QVBoxLayout(self.accounts_container)
        self.accounts_layout.setSpacing(12)
        self.accounts_layout.setContentsMargins(4, 4, 4, 4)
        self.accounts_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.accounts_container.setStyleSheet("""
            QWidget {
                background-color: transparent;
                border: none;
            }
        """)

        self.scroll_area.setWidget(self.accounts_container)
        content_layout.addWidget(self.scroll_area)

        return content_widget

    def loadAccountsFromDB(self):
        """从数据库加载账号数据"""
        try:
            # 使用批量查询一次性获取所有账号数据，减少N+1查询
            all_accounts = db_manager.get_all_accounts_with_details()
            # 临时数据库异常/空结果不能覆盖内存中的有效账号，否则巡检会误报
            # 0/0 并且停止尝试恢复自动回复。
            if not all_accounts:
                if self.accounts_data:
                    self.logger.warning("账号查询返回空结果，保留当前账号快照，不刷新账号列表")
                    return False
                self.logger.warning("账号查询返回空结果，暂不启动自动回复巡检")
                return False

            self.accounts_data[:] = list(all_accounts)

            self.refreshAccountList()
            self.logger.info(f"账号快照已加载：{len(self.accounts_data)} 个账号")
            return True

        except Exception as e:
            self.logger.error(f"加载账号数据失败: {e}")
            return False

    def refreshAccountList(self):
        """刷新账号列表"""
        self.clearAccountList()

        for account_data in self.accounts_data:
            account_card = AutoReplyCard(account_data)

            account_card.online_clicked.connect(self.onAccountOnline)
            account_card.offline_clicked.connect(self.onAccountOffline)
            account_card.auto_reply_clicked.connect(self.onAutoReplyToggle)
            account_card.transfer_target_changed.connect(self.onTransferTargetChanged)

            is_running = auto_reply_manager.is_running(account_data)
            self.logger.debug(f"账号 {account_data['username']} 状态检查: running={is_running}")
            account_card.setAutoReplyStatus(is_running)
            self._apply_transfer_target_options(account_card)

            self.accounts_layout.addWidget(account_card)

        self.accounts_layout.addStretch()
        self.updateStats()
        QTimer.singleShot(2000, self._sync_auto_reply_status)

    def clearAccountList(self):
        """清空账号列表"""
        while self.accounts_layout.count():
            child = self.accounts_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def updateStats(self):
        """更新统计信息"""
        count = len(self.accounts_data)
        running_count = auto_reply_manager.get_running_count()
        self.stats_label.setText(f"共 {count} 个账号")
        self.running_stats_label.setText(f"运行中: {running_count} 个")

    @staticmethod
    def _status_text(status_value) -> str:
        status_map = {
            0: "休息",
            1: "在线",
            3: "离线",
            None: "未验证"
        }
        return status_map.get(status_value, "未知")

    def _get_transfer_candidates_for_account(self, account_data: dict) -> list:
        """优先从平台后台获取当前在线客服列表。"""
        online_candidates = []
        shop_id = str(account_data.get("shop_id", ""))
        user_id = str(account_data.get("user_id", ""))
        channel_name = account_data.get("channel_name", "pinduoduo")

        try:
            from Channel.pinduoduo.utils.API.send_message import SendMessage

            sender = SendMessage(shop_id, user_id, channel_name)
            cs_list = sender.getAssignCsList()
            if cs_list and isinstance(cs_list, dict):
                for candidate in build_transfer_candidates(shop_id, user_id, cs_list):
                    online_candidates.append(
                        {
                            "cs_uid": candidate["cs_uid"],
                            "username": candidate["username"],
                            "status_text": "在线",
                        }
                    )
        except Exception as e:
            self.logger.warning(f"获取平台在线客服列表失败，回退本地账号: {e}")

        if not online_candidates:
            same_shop_accounts = [
                item for item in self.accounts_data
                if item.get("channel_name") == channel_name
                and str(item.get("shop_id")) == shop_id
                and str(item.get("user_id")) != user_id
                and item.get("status") == 1
            ]
            for item in same_shop_accounts:
                online_candidates.append(
                    {
                        "cs_uid": f"cs_{shop_id}_{item.get('user_id')}",
                        "username": item.get("username"),
                        "status_text": "本地在线",
                    }
                )

        configured = db_manager.get_transfer_target(
            channel_name,
            shop_id,
            user_id,
        )
        configured_cs_uid = (
            normalize_cs_uid(shop_id, configured.get("target_user_id"))
            if configured else None
        )

        if configured and configured_cs_uid and not any(
            str(item.get("cs_uid")) == str(configured_cs_uid) for item in online_candidates
        ):
            online_candidates.append(
                {
                    "cs_uid": configured_cs_uid,
                    "username": configured.get("target_username") or str(configured_cs_uid),
                    "status_text": "当前不可选",
                }
            )

        return online_candidates

    def _apply_transfer_target_options(self, account_card: AutoReplyCard):
        """将转人工账号选项应用到卡片。"""
        account_data = account_card.account_data
        configured = db_manager.get_transfer_target(
            account_data.get("channel_name", "pinduoduo"),
            str(account_data.get("shop_id", "")),
            str(account_data.get("user_id", "")),
        )
        selected_cs_uid = (
            normalize_cs_uid(str(account_data.get("shop_id", "")), configured.get("target_user_id"))
            if configured else None
        )
        options = self._get_transfer_candidates_for_account(account_data)
        account_card.setTransferOptions(options, selected_cs_uid)

    def _sync_auto_reply_status(self):
        """同步自动回复状态"""
        try:
            updated_count = 0
            persisted_accounts = {
                (str(item.get("shop_id")), str(item.get("user_id"))): item
                for item in db_manager.get_all_accounts_with_details()
            }

            for i in range(self.accounts_layout.count() - 1):
                widget = self.accounts_layout.itemAt(i).widget()
                if isinstance(widget, AutoReplyCard):
                    persisted = persisted_accounts.get((
                        str(widget.account_data.get("shop_id")),
                        str(widget.account_data.get("user_id")),
                    ))
                    if persisted and persisted.get("status") != widget.account_data.get("status"):
                        widget.updateStatus(persisted.get("status"))
                        updated_count += 1

                    is_running = auto_reply_manager.is_running(widget.account_data)
                    current_status = widget.auto_reply_status

                    if is_running != current_status:
                        if current_status and not is_running:
                            account_key = f"{widget.account_data['channel_name']}_{widget.account_data['shop_id']}_{widget.account_data['username']}"
                            if account_key in auto_reply_manager.running_accounts:
                                thread = auto_reply_manager.running_accounts[account_key]
                                if hasattr(thread, 'isRunning') and thread.isRunning():
                                    continue

                        self.logger.info(f"同步状态: {widget.account_data['username']} 从 {current_status} 更新为 {is_running}")
                        widget.setAutoReplyStatus(is_running)
                        self._apply_transfer_target_options(widget)
                        updated_count += 1

            if updated_count > 0:
                self.logger.info(f"状态同步完成，更新了 {updated_count} 个账号的状态")
                self.updateStats()

        except Exception as e:
            self.logger.error(f"同步自动回复状态失败: {str(e)}")

    def reloadAccounts(self):
        """重新加载账号"""
        self.loadAccountsFromDB()

    def onTransferTargetChanged(self, account_data: dict, target_cs_uid, target_username: str):
        """保存转人工目标配置。"""
        try:
            shop_id = str(account_data.get("shop_id", ""))
            normalized_target_cs_uid = normalize_cs_uid(shop_id, target_cs_uid) if target_cs_uid else None
            success = db_manager.set_transfer_target(
                account_data.get("channel_name", "pinduoduo"),
                shop_id,
                str(account_data.get("user_id", "")),
                normalized_target_cs_uid,
                target_username,
            )
            if success:
                if normalized_target_cs_uid:
                    self.logger.info(
                        f"账号 '{account_data['username']}' 已设置优先转人工到 '{target_username}' ({normalized_target_cs_uid})"
                    )
                else:
                    self.logger.info(f"账号 '{account_data['username']}' 已清除优先转人工账号，恢复自动选择")
        except Exception as e:
            self.logger.error(f"保存转人工目标配置失败: {e}")

    def onStartAllAutoReply(self):
        """开始所有符合条件的账号的自动回复"""
        try:
            eligible_accounts = [
                acc_data for acc_data in self.accounts_data
                if acc_data.get("status") == 1 and not auto_reply_manager.is_running(acc_data)
            ]

            if not eligible_accounts:
                QMessageBox.information(self, "提示", "没有符合条件的账号可以启动自动回复。\n\n(需要账号状态为'在线'且当前未在回复中)")
                return

            reply = QMessageBox.question(
                self,
                "确认开始",
                f"找到 {len(eligible_accounts)} 个可启动的账号。确定要全部开始自动回复吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )

            if reply == QMessageBox.StandardButton.No:
                return

            started_count = 0
            for account_data in eligible_accounts:
                success = auto_reply_manager.start_auto_reply(account_data)
                if success:
                    started_count += 1
                    self._connect_auto_reply_signals(account_data)

            self._update_all_cards_auto_reply_status()
            self.updateStats()

            QMessageBox.information(self, "操作完成", f"已成功为 {started_count} / {len(eligible_accounts)} 个账号启动自动回复。")

        except Exception as e:
            self.logger.error(f"开始所有自动回复失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"开始所有自动回复失败：{str(e)}")

    def start_all_silent(self):
        """启动所有已在线且未运行的账号，不弹窗。

        用于应用启动恢复：启动过程不能阻塞主界面，也不能打断用户操作。
        """
        if self._auto_reply_starting:
            self.logger.debug("自动回复巡检正在执行，跳过本次重复触发")
            return 0
        self._auto_reply_starting = True
        try:
            # 每次巡检都读取最新状态；空结果或临时异常不能覆盖有效快照。
            persisted = db_manager.get_all_accounts_with_details()
            if persisted:
                persisted_by_key = {
                    (str(item.get("shop_id", "")), str(item.get("user_id", ""))): item
                    for item in persisted
                }
                if not self.accounts_data:
                    self.accounts_data[:] = list(persisted)
                    self.refreshAccountList()
                else:
                    for account_data in self.accounts_data:
                        latest = persisted_by_key.get(
                            (str(account_data.get("shop_id", "")), str(account_data.get("user_id", "")))
                        )
                        if latest:
                            account_data.update(latest)
            elif not self.accounts_data:
                self.logger.warning("自动回复巡检：数据库未返回账号，跳过本轮，不视为恢复成功")
                return 0
            else:
                self.logger.warning(
                    f"自动回复巡检：数据库暂时无账号结果，继续使用现有 {len(self.accounts_data)} 个账号快照"
                )
            eligible_accounts = [
                acc_data for acc_data in self.accounts_data
                if acc_data.get("status") == 1 and not auto_reply_manager.is_running(acc_data)
            ]
            started_count = 0
            for account_data in eligible_accounts:
                try:
                    if auto_reply_manager.start_auto_reply(account_data):
                        started_count += 1
                        self._connect_auto_reply_signals(account_data)
                except Exception as exc:
                    self.logger.warning(
                        f"启动账号自动回复失败（启动恢复继续处理其他账号）: "
                        f"{account_data.get('username', '')}, {exc}"
                    )
            self._update_all_cards_auto_reply_status()
            self.updateStats()
            self.logger.info(
                f"启动恢复完成：已启动 {started_count}/{len(eligible_accounts)} 个账号的自动回复（账号总数 {len(self.accounts_data)}）"
            )
            return started_count
        except Exception as exc:
            self.logger.error(f"启动恢复失败: {exc}")
            return 0
        finally:
            self._auto_reply_starting = False

    def stopAllAutoReply(self):
        """停止所有自动回复"""
        try:
            running_count = auto_reply_manager.get_running_count()

            if running_count == 0:
                QMessageBox.information(self, "提示", "当前没有正在运行的自动回复")
                return

            reply = QMessageBox.question(
                self,
                "确认停止",
                f"确定要停止所有 {running_count} 个正在运行的自动回复吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )

            if reply == QMessageBox.StandardButton.Yes:
                auto_reply_manager.stop_all()
                self._update_all_cards_auto_reply_status()
                self.updateStats()
                QMessageBox.information(self, "成功", "已停止所有自动回复")

        except Exception as e:
            self.logger.error(f"停止所有自动回复失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"停止所有自动回复失败：{str(e)}")

    def _update_all_cards_auto_reply_status(self):
        """更新所有卡片的自动回复状态"""
        try:
            for i in range(self.accounts_layout.count() - 1):
                widget = self.accounts_layout.itemAt(i).widget()
                if isinstance(widget, AutoReplyCard):
                    is_running = auto_reply_manager.is_running(widget.account_data)
                    widget.setAutoReplyStatus(is_running)
                    self._apply_transfer_target_options(widget)

        except Exception as e:
            self.logger.error(f"更新卡片状态失败: {str(e)}")

    def onAccountOnline(self, account_data: dict):
        """账号上线回调：扫码成功后才尝试设置平台在线。"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", True)

            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                3,
            )
            if account_card:
                account_card.updateStatus(3)

            from ui.user_ui import LoginThread
            self.qr_thread = LoginThread({**account_data, "password": ""})
            self.qr_thread.login_finished.connect(
                lambda result, current=account_data: self.onQRReloginFinished(current, result)
            )
            self.qr_thread.start()

        except Exception as e:
            self.logger.error(f"启动上线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动上线操作失败：{str(e)}")

    def onQRReloginFinished(self, account_data: dict, result):
        """扫码登录完成后更新 cookies，再请求平台上线。"""
        if not result or not result.get("cookies"):
            self.onQRReloginFailed(account_data, "扫码登录未成功")
            return

        try:
            cookies_updated = db_manager.update_account_cookies(
                channel_name=account_data["channel_name"],
                shop_id=account_data["shop_id"],
                user_id=account_data["user_id"],
                cookies=result["cookies"],
            )
            if not cookies_updated:
                self.onQRReloginFailed(account_data, "cookies 保存失败")
                return

            account_data["cookies"] = result["cookies"]
            self.status_thread = SetStatusThread(account_data, 1)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()
        except Exception as e:
            self.onQRReloginFailed(account_data, str(e))

    def onQRReloginFailed(self, account_data: dict, error_message: str):
        """扫码失败时保持离线。"""
        db_manager.update_account_status(
            account_data["channel_name"],
            account_data["shop_id"],
            account_data["user_id"],
            3,
        )
        account_card = self.findAccountCard(account_data)
        if account_card:
            account_card.setButtonLoading("online", False)
            account_card.updateStatus(3)
        self.logger.warning(f"账号 '{account_data.get('username')}' 扫码登录失败，已保持离线: {error_message}")
        QMessageBox.warning(self, "登录失败", f"扫码登录失败，账号保持离线：{error_message}")

    def onAccountOffline(self, account_data: dict):
        """账号离线回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("offline", True)

            self.status_thread = SetStatusThread(account_data, 3)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()

        except Exception as e:
            self.logger.error(f"启动离线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动离线操作失败：{str(e)}")

    def findAccountCard(self, account_data: dict):
        """查找对应的账号卡片"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard) and widget.account_data == account_data:
                return widget
        return None

    def onStatusSetSuccess(self, account_data: dict, new_status: int):
        """状态设置成功回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.setButtonLoading("offline", False)

            self.updateCardStatus(account_data, new_status)
            self._refresh_transfer_options_for_all_cards()

            status_text = "在线" if new_status == 1 else "离线"
            self.logger.info(f"账号 '{account_data['username']}' 已成功设置为{status_text}状态")

        except Exception as e:
            self.logger.error(f"处理状态设置成功回调失败: {str(e)}")

    def onStatusSetFailed(self, account_data: dict, error_message: str):
        """状态设置失败回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.setButtonLoading("offline", False)
                account_card.updateStatus(3)

            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                3,
            )

            self.logger.error(f"设置账号 '{account_data['username']}' 状态失败：{error_message}")
            QMessageBox.warning(self, "失败", f"设置账号 '{account_data['username']}' 状态失败：{error_message}")

        except Exception as e:
            self.logger.error(f"处理状态设置失败回调失败: {str(e)}")

    def _refresh_transfer_options_for_all_cards(self):
        """刷新所有卡片的转人工账号选项。"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard):
                self._apply_transfer_target_options(widget)

    def onAutoReplyToggle(self, account_data: dict):
        """自动回复开关回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if not account_card:
                self.logger.error("找不到对应的账号卡片")
                return

            current_status = auto_reply_manager.is_running(account_data)

            if current_status:
                self._stop_auto_reply(account_data, account_card)
            else:
                self._start_auto_reply(account_data, account_card)

        except Exception as e:
            self.logger.error(f"自动回复开关操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"自动回复操作失败：{str(e)}")

    def _start_auto_reply(self, account_data: dict, account_card):
        """启动自动回复"""
        try:
            if account_data.get("status") != 1:
                QMessageBox.warning(self, "提示", "账号必须先上线才能开始自动回复！")
                return

            account_card.auto_reply_btn.setText("启动中...")
            account_card.auto_reply_btn.setEnabled(False)

            success = auto_reply_manager.start_auto_reply(account_data)

            if success:
                account_card.setAutoReplyStatus(True)
                self.logger.info(f"账号 '{account_data['username']}' 自动回复启动成功")
                self._connect_auto_reply_signals(account_data)
            else:
                account_card.auto_reply_btn.setText("开始回复")
                account_card.auto_reply_btn.setEnabled(True)
                QMessageBox.warning(self, "失败", f"启动账号 '{account_data['username']}' 自动回复失败！")

        except Exception as e:
            self.logger.error(f"启动自动回复失败: {str(e)}")
            account_card.auto_reply_btn.setText("开始回复")
            account_card.auto_reply_btn.setEnabled(True)
            QMessageBox.critical(self, "错误", f"启动自动回复失败：{str(e)}")

    def _stop_auto_reply(self, account_data: dict, account_card):
        """停止自动回复"""
        try:
            account_card.auto_reply_btn.setText("停止中...")
            account_card.auto_reply_btn.setEnabled(False)

            success = auto_reply_manager.stop_auto_reply(account_data)
            account_card.setAutoReplyStatus(False)

            if success:
                self.logger.info(f"账号 '{account_data['username']}' 自动回复停止成功")
            else:
                self.logger.warning(f"账号 '{account_data['username']}' 自动回复停止可能未完全成功")

            self.updateStats()

        except Exception as e:
            self.logger.error(f"停止自动回复失败: {str(e)}")
            account_card.setAutoReplyStatus(False)
            QMessageBox.critical(self, "错误", f"停止自动回复失败：{str(e)}")
            self.updateStats()

    def _connect_auto_reply_signals(self, account_data: dict):
        """连接自动回复相关信号"""
        try:
            account_key = f"{account_data['channel_name']}_{account_data['shop_id']}_{account_data['username']}"

            if account_key in auto_reply_manager.running_accounts:
                thread = auto_reply_manager.running_accounts[account_key]

                thread.connection_success.connect(
                    lambda: self._on_auto_reply_success(account_data)
                )
                thread.connection_failed.connect(
                    lambda error: self._on_auto_reply_failed(account_data, error)
                )

        except Exception as e:
            self.logger.error(f"连接自动回复信号失败: {str(e)}")

    def _on_auto_reply_success(self, account_data: dict):
        """自动回复连接成功回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.auto_reply_btn.setText("停止回复")
                account_card.auto_reply_btn.setEnabled(True)

            self.logger.info(f"账号 '{account_data['username']}' 自动回复连接成功")
            self.updateStats()

        except Exception as e:
            self.logger.error(f"处理自动回复成功回调失败: {str(e)}")

    def _on_auto_reply_failed(self, account_data: dict, error: str):
        """自动回复连接失败回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setAutoReplyStatus(False)
                account_card.auto_reply_btn.setText("开始回复")
                account_card.auto_reply_btn.setEnabled(True)

            self.logger.error(f"账号 '{account_data['username']}' 自动回复连接失败: {error}")
            QMessageBox.warning(self, "连接失败", f"账号 '{account_data['username']}' 自动回复连接失败：{error}")
            self.updateStats()

        except Exception as e:
            self.logger.error(f"处理自动回复失败回调失败: {str(e)}")

    def updateCardStatus(self, account_data: dict, new_status: int):
        """更新卡片状态"""
        for i in range(self.accounts_layout.count() - 1):
            widget = self.accounts_layout.itemAt(i).widget()
            if isinstance(widget, AutoReplyCard) and widget.account_data == account_data:
                widget.updateStatus(new_status)
                break


__all__ = ['AutoReplyUI']
