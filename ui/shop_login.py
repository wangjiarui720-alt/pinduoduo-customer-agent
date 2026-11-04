"""User-driven platform login with background identity checks."""
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton
from core.shop_sessions import read_browser_identity, ShopSessionRegistry


class IdentityWorker(QThread):
    verified = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, binding, parent=None, expected_shop_id="", expected_user_id=""):
        super().__init__(parent)
        self.binding = binding
        self.expected_shop_id = expected_shop_id
        self.expected_user_id = expected_user_id

    def run(self):
        try:
            identity = read_browser_identity(self.binding["cdp_port"], self.expected_shop_id, self.expected_user_id)
            identity["browser_session_id"] = self.binding["session_id"]
            self.verified.emit(identity)
        except Exception as error:
            self.failed.emit(str(error))


class ShopLoginDialog(QDialog):
    verified = pyqtSignal(dict)

    def __init__(self, parent=None, account=None):
        super().__init__(parent)
        self.setWindowTitle("登录店铺")
        self.setMinimumWidth(440)
        self.account = account or {}
        registry = ShopSessionRegistry()
        self.binding = (registry.find(self.account["shop_id"], self.account["user_id"])
                        if self.account else None) or registry.create()
        layout = QVBoxLayout(self)
        self.status = QLabel("请在打开的平台页面中自行登录，然后点击核验店铺。\n身份核验成功后才会保存账号；不会自动开启 AI 接待。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.open_button = QPushButton("打开平台登录页")
        self.open_button.clicked.connect(self.open_browser)
        layout.addWidget(self.open_button)
        self.verify_button = QPushButton("已完成登录，核验店铺")
        self.verify_button.clicked.connect(self.verify)
        layout.addWidget(self.verify_button)
        self.worker = None

    def open_browser(self):
        from core.chrome_manager import ChromeManager
        # start() waits for CDP readiness; run it outside the Qt UI thread.
        binding = self.binding
        class BrowserWorker(QThread):
            result = pyqtSignal(bool)
            def run(inner):
                manager = ChromeManager(shop_id=binding["session_id"], cdp_port=binding["cdp_port"],
                                        profile_dir=binding["profile_dir"])
                ok = manager.start()
                if ok:
                    manager.show_window()
                inner.result.emit(ok)
        if self.worker and self.worker.isRunning():
            return
        self.worker = BrowserWorker(self)
        self._busy(True)
        self.worker.result.connect(lambda ok: self.status.setText(
            "平台页面已打开，请完成登录后核验店铺。" if ok else "浏览器打开失败，请确认已安装 Chrome 后重试。"))
        self.worker.finished.connect(lambda: self._busy(False))
        self.worker.start()

    def _busy(self, busy):
        self.open_button.setEnabled(not busy)
        self.verify_button.setEnabled(not busy)

    def verify(self):
        if self.worker and self.worker.isRunning():
            return
        self.worker = IdentityWorker(self.binding, self, self.account.get("shop_id", ""), self.account.get("user_id", ""))
        self._busy(True)
        self.status.setText("正在核验平台店铺和客服身份…")
        self.worker.verified.connect(self._verified)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(lambda: self._busy(False))
        self.worker.start()

    def _verified(self, identity):
        self.verified.emit(identity)
        self.accept()

    def reject(self):
        # Keep the worker owned and alive until bounded browser I/O completes.
        if self.worker and self.worker.isRunning():
            self.status.setText("正在完成本次检查，请稍后关闭。")
            return
        super().reject()
