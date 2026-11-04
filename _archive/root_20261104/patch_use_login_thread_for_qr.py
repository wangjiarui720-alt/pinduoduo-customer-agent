# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\auto_reply\ui.py")
text = p.read_text(encoding="utf-8")

old_import = "from .threads import SetStatusThread, QRReloginThread\n"
new_import = "from .threads import SetStatusThread\n"
if old_import in text:
    text = text.replace(old_import, new_import, 1)
elif "from .threads import SetStatusThread\n" not in text:
    raise SystemExit("threads import not found")

old_branch = '''            if not account_data.get("password"):
                self.qr_thread = QRReloginThread(account_data)
                self.qr_thread.success.connect(self.onQRReloginSuccess)
                self.qr_thread.failed.connect(self.onQRReloginFailed)
                self.qr_thread.start()
                return
'''
new_branch = '''            if not account_data.get("password"):
                from ui.user_ui import LoginThread
                self.qr_thread = LoginThread(account_data)
                self.qr_thread.login_finished.connect(
                    lambda result, a=account_data: self.onQRReloginFinished(a, result)
                )
                self.qr_thread.start()
                return
'''
if old_branch not in text:
    raise SystemExit("QR branch not found")
text = text.replace(old_branch, new_branch, 1)

# Add handler before onQRReloginSuccess if not present
marker = "    def onQRReloginSuccess(self, account_data: dict, result: dict):\n"
handler = '''    def onQRReloginFinished(self, account_data: dict, result):
        """处理登录线程返回的扫码验证结果。"""
        if result:
            self.onQRReloginSuccess(account_data, result)
        else:
            self.onQRReloginFailed(account_data, "扫码验证失败")

'''
if marker in text and "def onQRReloginFinished" not in text:
    text = text.replace(marker, handler + marker, 1)

p.write_text(text, encoding="utf-8")
print("patched ui.py to use LoginThread")