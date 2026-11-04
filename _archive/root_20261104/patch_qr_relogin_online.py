# -*- coding: utf-8 -*-
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")

# Patch threads.py: add QRReloginThread and set offline on API failure
p = root / "ui" / "auto_reply" / "threads.py"
text = p.read_text(encoding="utf-8")
# set offline on api failure
old_fail = '''            if not api_success:
                # API调用失败
                self.status_set_failed.emit(self.account_data, "平台状态设置失败")
                return
'''
new_fail = '''            if not api_success:
                # API调用失败：自动改为离线状态
                try:
                    db_manager.update_account_status(
                        channel_name=self.account_data["channel_name"],
                        shop_id=self.account_data["shop_id"],
                        user_id=self.account_data["user_id"],
                        status=3,
                    )
                except Exception:
                    pass
                self.status_set_failed.emit(self.account_data, "平台状态设置失败")
                return
'''
if old_fail not in text:
    raise SystemExit("api failure block not found")
text = text.replace(old_fail, new_fail, 1)

# Add QRReloginThread before __all__
marker = "__all__ = ['LogoLoaderThread', 'AutoReplyThread', 'SetStatusThread']"
if marker not in text:
    raise SystemExit("threads __all__ marker not found")
qr_class = '''class QRReloginThread(QThread):
    """扫码重新验证线程，成功后自动把账号设为在线。"""
    success = pyqtSignal(dict, dict)
    failed = pyqtSignal(dict, str)

    def __init__(self, account_data: dict):
        super().__init__()
        self.account_data = account_data
        self.logger = get_logger("QRReloginThread")

    def run(self):
        try:
            from Channel.pinduoduo.pdd_login import login_pdd_qr
            result = login_pdd_qr(self.account_data.get("username", ""))
            if result:
                self.success.emit(self.account_data, result)
            else:
                self.failed.emit(self.account_data, "扫码验证失败")
        except Exception as e:
            self.logger.error(f"扫码重新验证失败: {e}")
            self.failed.emit(self.account_data, str(e))


'''
text = text.replace(marker, qr_class + marker, 1)
p.write_text(text, encoding="utf-8")
print("patched threads.py")

# Patch ui.py: import QRReloginThread and change onAccountOnline for empty password
p2 = root / "ui" / "auto_reply" / "ui.py"
text2 = p2.read_text(encoding="utf-8")
old_import = "from .threads import SetStatusThread\n"
new_import = "from .threads import SetStatusThread, QRReloginThread\n"
if old_import not in text2:
    raise SystemExit("SetStatusThread import not found")
text2 = text2.replace(old_import, new_import, 1)

old_online = '''    def onAccountOnline(self, account_data: dict):
        """账号上线回调"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", True)

            self.status_thread = SetStatusThread(account_data, 1)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()

        except Exception as e:
            self.logger.error(f"启动上线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动上线操作失败：{str(e)}")
'''
new_online = '''    def onAccountOnline(self, account_data: dict):
        """账号上线回调。无密码扫码账号先弹二维码重新验证。"""
        try:
            account_card = self.findAccountCard(account_data)
            if account_card:
                account_card.setButtonLoading("online", True)

            if not account_data.get("password"):
                self.qr_thread = QRReloginThread(account_data)
                self.qr_thread.success.connect(self.onQRReloginSuccess)
                self.qr_thread.failed.connect(self.onQRReloginFailed)
                self.qr_thread.start()
                return

            self.status_thread = SetStatusThread(account_data, 1)
            self.status_thread.status_set_success.connect(self.onStatusSetSuccess)
            self.status_thread.status_set_failed.connect(self.onStatusSetFailed)
            self.status_thread.start()

        except Exception as e:
            self.logger.error(f"启动上线操作失败: {str(e)}")
            QMessageBox.critical(self, "错误", f"启动上线操作失败：{str(e)}")

    def onQRReloginSuccess(self, account_data: dict, result: dict):
        """扫码重新验证成功：更新 cookies 并设为在线。"""
        try:
            account_card = self.findAccountCard(account_data)
            account_data["cookies"] = result.get("cookies")
            db_manager.update_account_cookies(
                channel_name=account_data["channel_name"],
                shop_id=account_data["shop_id"],
                user_id=account_data["user_id"],
                cookies=result.get("cookies"),
            )
            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                1,
            )
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.updateStatus(1)
            self.logger.info(f"账号 '{account_data.get('username')}' 扫码验证成功，已设为在线")
            self.reloadAccounts()
        except Exception as e:
            self.logger.error(f"处理扫码验证成功失败: {e}")
            if account_data:
                self.onQRReloginFailed(account_data, str(e))

    def onQRReloginFailed(self, account_data: dict, error: str):
        """扫码重新验证失败：保持离线。"""
        try:
            account_card = self.findAccountCard(account_data)
            db_manager.update_account_status(
                account_data["channel_name"],
                account_data["shop_id"],
                account_data["user_id"],
                3,
            )
            if account_card:
                account_card.setButtonLoading("online", False)
                account_card.updateStatus(3)
            QMessageBox.warning(self, "验证失败", f"扫码验证失败，账号已保持离线：{error}")
        except Exception as e:
            self.logger.error(f"处理扫码验证失败失败: {e}")
'''
if old_online not in text2:
    raise SystemExit("onAccountOnline block not found")
text2 = text2.replace(old_online, new_online, 1)
p2.write_text(text2, encoding="utf-8")
print("patched ui.py")