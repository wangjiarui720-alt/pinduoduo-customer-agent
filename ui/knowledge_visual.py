"""Knowledge-page presentation only; no services, queries or send-state changes.

Palette: docs/ONEDESK_UI_RESOURCE_CONTRACT_20261026.json.
Reference: resources/onedesk_ref/images_guide_current_products.png.
"""
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QFont
from qfluentwidgets import PrimaryPushButton
from PyQt6.QtWidgets import QDialogButtonBox, QLabel, QTextEdit, QAbstractItemView


KNOWLEDGE_QSS = """
QWidget#KnowledgeUI { background: #FFFFFF; color: #2C3E50; }
QWidget#KnowledgeUI QLabel { color: #2C3E50; background: transparent; }
QWidget#KnowledgeUI QLabel#knowledge-title { font-size: 16px; font-weight: 600; }
QWidget#KnowledgeUI QLabel#knowledge-count { color: #7F8C8D; font-size: 12px; }
QWidget#KnowledgeUI QLabel#product-sync-scope { color: #64748B; font-size: 12px; }
QWidget#KnowledgeUI QLineEdit, QWidget#KnowledgeUI ComboBox {
    background: #FFFFFF; color: #2C3E50; border: 1px solid #E4E7ED;
    border-radius: 4px; padding: 6px 10px; font-size: 14px;
}
QWidget#KnowledgeUI QLineEdit:focus { border-color: #4E6EF2; }
QWidget#KnowledgeUI PushButton {
    background: #FFFFFF; color: #4E6EF2; border: 1px solid #E4E7ED;
    border-radius: 4px; padding: 6px 12px; font-size: 14px;
}
QWidget#KnowledgeUI PushButton:hover { background: #ECF5FF; border-color: #4E6EF2; }
QWidget#KnowledgeUI PrimaryPushButton {
    background: #4E6EF2; color: #FFFFFF; border: 1px solid #4E6EF2;
    border-radius: 4px; padding: 6px 12px; font-size: 14px;
}
QWidget#KnowledgeUI PrimaryPushButton:hover { background: #3A54CC; }
QWidget#KnowledgeUI QPushButton:disabled {
    color: #B0B8C1; background: #F5F7FA; border-color: #E4E7ED;
}
QWidget#KnowledgeUI QTableView {
    background: #FFFFFF; alternate-background-color: #FFFFFF; color: #2C3E50;
    border: 0; border-radius: 0; selection-background-color: #D6E4FF;
    selection-color: #2C3E50; gridline-color: #F0F0F0; font-size: 14px;
}
QWidget#KnowledgeUI QHeaderView::section {
    background: #ECF4FF; color: #2C3E50; border: 0;
    padding: 8px; font-size: 14px; font-weight: 400;
}
"""


def apply_knowledge_dialog(dialog):
    """Apply the reference palette to existing editors, preserving save handlers."""
    dialog.setObjectName("knowledge-editor-dialog")
    dialog.setMinimumSize(440, 400)
    font = QFont(dialog.font())
    font.setPixelSize(14)
    dialog.setFont(font)
    dialog.layout().setContentsMargins(20, 16, 20, 16)
    dialog.layout().setSpacing(10)
    dialog.setStyleSheet("""
        QDialog#knowledge-editor-dialog { background:#FFFFFF; color:#2C3E50; }
        QLabel, QCheckBox { color:#2C3E50; background:transparent; font-size:14px; }
        QCheckBox::indicator { width:14px; height:14px; border:1px solid #7F8C8D;
            border-radius:3px; background:#FFFFFF; }
        QCheckBox::indicator:checked { background:#4E6EF2; border-color:#4E6EF2; }
        QLineEdit, QTextEdit, QSpinBox {
            background:#F5F7FA; color:#2C3E50; border:1px solid #E4E7ED;
            border-radius:4px; padding:6px; font-size:14px;
            selection-background-color:#D6E4FF; selection-color:#2C3E50;
        }
        QLineEdit:focus, QTextEdit:focus, QSpinBox:focus { border-color:#4E6EF2; }
        QPushButton { background:#FFFFFF; color:#2C3E50; border:1px solid #E4E7ED;
            border-radius:4px; padding:6px 18px; min-width:60px; font-size:14px; }
        QPushButton:hover { background:#ECF5FF; }
        QPushButton#knowledge-save { background:#4E6EF2; color:#FFFFFF; border-color:#4E6EF2; }
        QPushButton#knowledge-save:hover { background:#3A54CC; }
        QPushButton:focus { border:1px solid #3A54CC; }
        QPushButton:disabled { background:#F5F7FA; color:#B0B8C1; }
    """)
    for label in dialog.findChildren(QLabel):
        label.setWordWrap(True)
    for editor in dialog.findChildren(QTextEdit):
        editor.setAcceptRichText(False)
    for box in dialog.findChildren(QDialogButtonBox):
        save = box.button(QDialogButtonBox.StandardButton.Ok)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        if save is not None:
            save.setObjectName("knowledge-save")
            save.setText("保存")
            save.style().unpolish(save)
            save.style().polish(save)
        if cancel is not None:
            cancel.setText("取消")


class KnowledgeEmptyHint(QLabel):
    """Presentation driven only by the existing table model; no extra query."""
    def __init__(self, table, text):
        super().__init__(text, table.viewport())
        self.table = table
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("color:#7F8C8D; background:transparent; font-size:14px;")
        table.viewport().installEventFilter(self)
        model = table.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
            signal.connect(self.update_hint)
        self.update_hint()

    def update_hint(self, *_args):
        self.setGeometry(self.table.viewport().rect().adjusted(16, 8, -16, -8))
        self.setVisible(self.table.rowCount() == 0)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.update_hint()
        return super().eventFilter(watched, event)


def apply_knowledge_visual(page):
    """Style the existing controls without replacing their signals or models."""
    page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    font = QFont(page.font())
    font.setPixelSize(14)  # WPF resource sizes are logical pixels, not Qt points.
    page.setFont(font)
    page.setStyleSheet(KNOWLEDGE_QSS)
    # Fluent buttons own a local style sheet, which wins over the page QSS.
    for button in page.findChildren(PrimaryPushButton):
        button.setStyleSheet("""
            QPushButton { background: #4E6EF2; color: #FFFFFF;
                border: 1px solid #4E6EF2; border-radius: 4px;
                padding: 6px 12px; font-size: 14px; }
            QPushButton:hover { background: #3A54CC; }
            QPushButton:disabled { background: #F5F7FA;
                color: #B0B8C1; border-color: #E4E7ED; }
        """)
    for table in (page.product_table, page.cs_table,
                  page.scene_product_table, page.base_rules_table):
        table.setStyleSheet("")
        table.setShowGrid(False)
        table.setAlternatingRowColors(False)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        table.horizontalHeader().setMinimumHeight(38)
        table.horizontalHeader().setMinimumSectionSize(80)
        # Edits must use the existing dialogs/services, never transient cell text.
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    for table, message in (
        (page.product_table, "暂无可显示的产品知识\n可调整筛选条件，或选择店铺后同步"),
        (page.cs_table, "暂无可显示的案例\n可调整搜索或标签筛选，也可添加、导入案例"),
        (page.scene_product_table, "暂无可显示的商品\n请先选择店铺，或调整商品搜索条件"),
        (page.base_rules_table, "暂无可显示的通用规则\n可点击刷新重新读取"),
    ):
        table.empty_hint = KnowledgeEmptyHint(table, message)
    page.cs_hint_label.setObjectName("knowledge-count")
    page.cs_hint_label.setStyleSheet("")
    page.cs_hint_label.setWordWrap(True)
