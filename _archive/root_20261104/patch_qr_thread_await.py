# -*- coding: utf-8 -*-
from pathlib import Path
p = Path(r"C:\Users\Administrator\pinduoduo-customer-agent\ui\auto_reply\threads.py")
text = p.read_text(encoding="utf-8")
old = '''    def run(self):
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
new = '''    def run(self):
        try:
            import asyncio
            from Channel.pinduoduo.pdd_login import login_pdd_qr
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(login_pdd_qr(self.account_data.get("username", "")))
            loop.close()
            if result:
                self.success.emit(self.account_data, result)
            else:
                self.failed.emit(self.account_data, "扫码验证失败")
        except Exception as e:
            self.logger.error(f"扫码重新验证失败: {e}")
            self.failed.emit(self.account_data, str(e))
'''
if old not in text:
    raise SystemExit("QRReloginThread.run block not found")
text = text.replace(old, new, 1)
p.write_text(text, encoding="utf-8")
print("patched QR thread await")