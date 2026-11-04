# -*- coding: utf-8 -*-
from pathlib import Path
root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")

# Patch ui/auto_reply/ui.py: add silent auto-start methods before __all__
p = root / "ui" / "auto_reply" / "ui.py"
text = p.read_text(encoding="utf-8")
marker = "__all__ = ['AutoReplyUI']"
if marker not in text:
    raise SystemExit("marker not found in ui.py")
methods = '''    def auto_start_all_silent(self):
        """启动后自动将所有账号上线并开启自动回复，不弹窗。"""
        try:
            if not self.accounts_data:
                self.loadAccountsFromDB()
            accounts = list(self.accounts_data)
            if not accounts:
                self.logger.info("没有账号，跳过自动上线/自动回复")
                return
            for account_data in accounts:
                if auto_reply_manager.is_running(account_data):
                    continue
                if account_data.get("status") != 1:
                    thread = SetStatusThread(account_data, 1)
                    thread.status_set_success.connect(
                        lambda acc, new_status, a=account_data: self._on_auto_start_status_success(acc, new_status)
                    )
                    thread.status_set_failed.connect(
                        lambda acc, error, a=account_data: self._on_auto_start_status_failed(acc, error)
                    )
                    thread.start()
                else:
                    self._start_auto_reply_silent(account_data)
        except Exception as e:
            self.logger.error(f"自动上线/自动回复失败: {e}")

    def _on_auto_start_status_success(self, account_data, new_status):
        try:
            self.updateCardStatus(account_data, new_status)
            self._start_auto_reply_silent(account_data)
        except Exception as e:
            self.logger.error(f"自动上线成功后启动自动回复失败: {e}")

    def _on_auto_start_status_failed(self, account_data, error):
        self.logger.error(f"账号 '{account_data.get('username')}' 自动上线失败: {error}")

    def _start_auto_reply_silent(self, account_data):
        try:
            if account_data.get("status") != 1:
                return False
            success = auto_reply_manager.start_auto_reply(account_data)
            if success:
                self._connect_auto_reply_signals(account_data)
            return success
        except Exception as e:
            self.logger.error(f"静默启动自动回复失败: {e}")
            return False


'''
text = text.replace(marker, methods + marker, 1)
p.write_text(text, encoding="utf-8")
print("patched ui.py")

# Patch app.py: schedule auto-start after window is shown and views are loaded
p2 = root / "app.py"
text2 = p2.read_text(encoding="utf-8")
old = "    window.show()\n"
if old not in text2:
    raise SystemExit("window.show marker not found in app.py")
new = "    window.show()\n\n    def auto_start_if_ready():\n        view = getattr(window, 'monitor_view', None)\n        if view is not None:\n            view.auto_start_all_silent()\n\n    QTimer.singleShot(1500, auto_start_if_ready)\n"
text2 = text2.replace(old, new, 1)
p2.write_text(text2, encoding="utf-8")
print("patched app.py")