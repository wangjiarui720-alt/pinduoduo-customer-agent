"""Read-only customer context, scoped to an exact selected conversation."""
import json
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton, QListWidget, QTabWidget, QLineEdit


class OrdersWorker(QThread):
    ready = pyqtSignal(object, object, str)

    def __init__(self, key, parent=None):
        super().__init__(parent)
        self.key = key

    def run(self):
        try:
            from core.manual_review import find_shop_user_id
            from Channel.pinduoduo.utils.API.order_manager import OrderManager, _normalize_order_summary
            user = find_shop_user_id(self.key[0])
            if not user:
                raise ValueError("无法唯一确认店铺客服账号，请先在店铺管理中核对")
            orders = OrderManager(shop_id=self.key[0], user_id=user).get_user_orders(self.key[1], strict=True)
            self.ready.emit(self.key, [_normalize_order_summary(order) for order in orders], "")
        except Exception:
            self.ready.emit(self.key, [], "订单读取失败，请核对店铺登录和客服身份后重试")


def conversation_goods(records):
    """Extract declared product facts only; never infer from names or prices."""
    found = {}
    for record in (records or [])[:100]:
        content = getattr(record, "content", "")
        try:
            value = json.loads(content) if isinstance(content, str) else content
        except (ValueError, TypeError):
            continue
        pending = [value]
        visited = 0
        while pending and visited < 200:
            node = pending.pop()
            visited += 1
            if isinstance(node, dict):
                goods_id = node.get("goods_id") or node.get("goodsId")
                if goods_id:
                    found[str(goods_id)] = {"id": str(goods_id), "name": str(node.get("goods_name") or node.get("goodsName") or "商品名称未提供")}
                pending.extend(v for v in node.values() if isinstance(v, (list, dict)))
            elif isinstance(node, list):
                pending.extend(node[:100])
    return list(found.values())


class ConversationContextTabs(QTabWidget):
    def __init__(self, workspace, profile):
        super().__init__(workspace)
        self.workspace = workspace
        self.key = None
        self.workers = []
        self.addTab(profile, "客户 / JVE")
        orders = QWidget()
        layout = QVBoxLayout(orders)
        self.order_status = QLabel("选择客户后读取平台订单")
        self.order_status.setWordWrap(True)
        layout.addWidget(self.order_status)
        self.order_button = QPushButton("读取当前客户订单")
        self.order_button.setEnabled(False)
        self.order_button.clicked.connect(self.read_orders)
        layout.addWidget(self.order_button)
        self.orders = QListWidget()
        layout.addWidget(self.orders, 1)
        self.addTab(orders, "订单")
        self.goods = QListWidget()
        self.addTab(self.goods, "商品")
        phrases = QWidget()
        phrase_layout = QVBoxLayout(phrases)
        phrase_layout.addWidget(QLabel("点击插入编辑框，核对后发送"))
        for text in ("您好，请问有什么可以帮助您？", "我先帮您核实，请稍等。", "请提供您需要咨询的订单号，方便核实。"):
            button = QPushButton(text)
            button.setToolTip(text)
            button.clicked.connect(lambda checked=False, value=text: workspace.reply_input.setText(value))
            phrase_layout.addWidget(button)
        phrase_layout.addStretch(1)
        self.addTab(phrases, "短语")
        search = QWidget()
        search_layout = QVBoxLayout(search)
        query = QLineEdit()
        query.setPlaceholderText("搜索当前店铺客户、会话或消息")
        query.textChanged.connect(workspace._on_conversation_search_changed)
        search_layout.addWidget(query)
        hint = QLabel("结果显示在会话列表中；按已保存的客户 ID、会话 ID、店铺名和消息检索。")
        hint.setWordWrap(True)
        search_layout.addWidget(hint)
        search_layout.addStretch(1)
        self.addTab(search, "搜索")
        self.setStyleSheet("QTabBar::tab {padding:8px 5px;} QTabWidget::pane {border:0;}")

    def select_conversation(self, key, records):
        if key != self.key:
            self.key = key
            self.orders.clear()
            self.order_status.setText("订单尚未读取；仅按当前店铺与客户身份查询")
        self.order_button.setEnabled(isinstance(key, tuple) and len(key) >= 2 and bool(key[0] and key[1])
                                     and not any(w.isRunning() and w.key == key for w in self.workers))
        self.goods.clear()
        for goods in conversation_goods(records):
            self.goods.addItem(f"{goods['name']}\n商品 ID：{goods['id']}\n来源：当前会话商品卡片")
        if not self.goods.count():
            self.goods.addItem("当前会话暂无可核验商品卡片")

    def read_orders(self):
        if not self.key or not self.order_button.isEnabled():
            return
        self.order_button.setEnabled(False)
        self.order_status.setText("正在读取平台订单…")
        worker = OrdersWorker(self.key, self)
        self.workers.append(worker)
        worker.ready.connect(self.apply_orders)
        worker.finished.connect(lambda w=worker: self._finished(w))
        worker.start()

    def _finished(self, worker):
        if worker in self.workers:
            self.workers.remove(worker)
        self.order_button.setEnabled(bool(self.key) and not any(w.isRunning() and w.key == self.key for w in self.workers))
        worker.deleteLater()

    def apply_orders(self, key, orders, error):
        if key != self.key:
            return
        self.orders.clear()
        if error:
            self.order_status.setText(error)
            return
        self.order_status.setText(f"平台返回 {len(orders)} 笔近期订单" if orders else "平台本次未返回近期订单")
        for order in orders:
            self.orders.addItem("\n".join((f"订单：{order.get('order_id') or '未提供'}",
                f"状态：{order.get('business_status') or '未知'}", f"商品：{order.get('goods_text') or '未提供'}",
                f"售后：{order.get('aftersale_status') or '未提供'}", f"物流：{order.get('latest_trace') or '未提供'}")))
