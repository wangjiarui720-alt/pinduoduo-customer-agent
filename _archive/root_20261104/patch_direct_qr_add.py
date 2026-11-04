# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\user_ui.py")
text = p.read_text(encoding="utf-8")
old = '''    def onAddAccount(self):
        """通过登录添加账号"""
        dialog = AddAccountDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            account_info = dialog.getAccountInfo()
            
            # 禁用添加按钮，防止重复点击
            self.add_btn.setEnabled(False)
            self.add_btn.setText("添加中...")

            # 创建并启动登录线程
            self.add_account_thread = LoginThread(account_info)
            self.add_account_thread.login_finished.connect(self.onAddAccountLoginFinished)
            self.add_account_thread.start()
'''
new = '''    def onAddAccount(self):
        """直接进入扫码登录，不需要先输入用户名和密码。"""
        from datetime import datetime
        username = f"扫码_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        account_info = {
            "username": username,
            "password": "",
        }

        self.add_btn.setEnabled(False)
        self.add_btn.setText("扫码中...")

        self.add_account_thread = LoginThread(account_info)
        self.add_account_thread.login_finished.connect(self.onAddAccountLoginFinished)
        self.add_account_thread.start()
'''
if old not in text:
    raise SystemExit("old onAddAccount block not found")
text = text.replace(old, new, 1)
p.write_text(text, encoding="utf-8")
print("patched onAddAccount")