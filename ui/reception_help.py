"""Local help for implemented reception features; no network or account access."""
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QTextBrowser, QComboBox, QScrollArea, QWidget
from ui.reception_visual import PALETTE


SECTIONS = (
    ("添加店铺", "在客户接待页点击＋，选择抖音或拼多多，填写可选备注后进入平台页面，由账号本人完成扫码。每个店铺独立保存登录资料；平台页面已加载不等于账号核验通过。"),
    ("店铺管理", "从顶栏 AI配置进入管理区域。可按平台、店名和状态筛选；点击店铺卡片的状态标签可定位对应店铺。设置按目标店铺保存，不替换其他店铺的配置。"),
    ("自动回复与 AI", "店铺管理分别提供自动回复和 AI自动回复开关。AI开关表示生成偏好；是否正在接待还要看真实运行状态。买家消息经现有回复流程调用 DeepSeek，JVE 提供建议，发送和回执沿用平台接入链路。"),
    ("知识库与回复策略", "在管理导航中进入知识库、聊天学习或回复规则。店铺 AI配置可选择共享原数据库知识来源，填写已核实事实和回复要求。保存设置不会自动开启接待，修改规则后请核对对应店铺状态。"),
    ("JVE 与人工协作", "客户接待页的 JVE辅助可查看问题和草稿；复制草稿后由你核对发送。切换店铺或筛选列表不会把其他店铺草稿覆盖到当前会话。JVE为建议模式，不作为发送评分门禁。"),
    ("回执与重新登录", "显示「接收结果待核验」时，请打开对应店铺的接待页，核对平台待回复列表。在「通用设置 → 网络诊断」打开抖音或拼多多的待核验回执列表。请先核对平台会话是否已有回复，再决定是否补发。已有店铺等待登录时，从顶栏「未值班」进入「接待待核对」，选中原店铺并点击「打开登录」。完成平台核验后，查看其接待是否恢复。"),
)


class ReceptionHelpUI(QFrame):
    return_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("接待使用说明书")
        self.setStyleSheet(f"QFrame#接待使用说明书 {{ background:{PALETTE['BgPrimary']}; }}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        header = QHBoxLayout()
        title = QLabel("使用说明书 · 从店铺登录到日常接待")
        title.setWordWrap(True)
        title.setStyleSheet("font-size:16px;font-weight:600;color:#142235")
        header.addWidget(title, 1)
        self.back_button = QPushButton("返回聊天")
        self.back_button.clicked.connect(self.return_requested.emit)
        header.addWidget(self.back_button)
        root.addLayout(header)
        self.compact_directory = QComboBox()
        self.compact_directory.setAccessibleName("使用说明快速目录")
        self.compact_directory.addItems([f"{i + 1:02d}  {name}" for i, (name, _) in enumerate(SECTIONS)])
        self.compact_directory.activated.connect(lambda index: self.document.scrollToAnchor(f"chapter-{index}"))
        root.addWidget(self.compact_directory)
        body = QHBoxLayout()
        self.directory_scroll = QScrollArea()
        self.directory_scroll.setWidgetResizable(True)
        self.directory_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.directory_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.directory_scroll.setMaximumWidth(200)
        directory_widget = QWidget()
        self.directory_scroll.setWidget(directory_widget)
        directory = QVBoxLayout(directory_widget)
        directory.setContentsMargins(0, 0, 0, 0)
        directory.addWidget(QLabel("快速目录"))
        self.document = QTextBrowser()
        self.document.setOpenExternalLinks(False)
        self.document.setStyleSheet("background:white;border:1px solid #D7E3F0;padding:20px;color:#142235;font-size:14px")
        content = []
        for index, (name, text) in enumerate(SECTIONS):
            key = f"chapter-{index}"
            button = QPushButton(f"{index + 1:02d}  {name}")
            button.setMinimumHeight(36)
            button.clicked.connect(lambda _=False, key=key: self.document.scrollToAnchor(key))
            directory.addWidget(button)
            content.append(f'<h2 id="{key}" style="font-size:16px">{index + 1:02d} {name}</h2><p>{text}</p><br>')
        directory.addStretch(1)
        body.addWidget(self.directory_scroll)
        body.addWidget(self.document, 1)
        root.addLayout(body, 1)
        self.document.setHtml("".join(content))
        self._update_directory_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_directory_layout()

    def _update_directory_layout(self):
        compact = self.width() < 640
        self.directory_scroll.setVisible(not compact)
        self.compact_directory.setVisible(compact)
