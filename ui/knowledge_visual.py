"""Knowledge-page presentation only; no services, queries or send-state changes.

Palette: docs/ONEDESK_UI_RESOURCE_CONTRACT_20261026.json.
Reference: resources/onedesk_ref/images_guide_current_products.png.
"""
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from qfluentwidgets import PrimaryPushButton


KNOWLEDGE_QSS = """
QWidget#KnowledgeUI { background: #FFFFFF; color: #2C3E50; }
QWidget#KnowledgeUI QLabel { color: #2C3E50; background: transparent; }
QWidget#KnowledgeUI QLabel#knowledge-title { font-size: 16px; font-weight: 600; }
QWidget#KnowledgeUI QLabel#knowledge-count { color: #7F8C8D; font-size: 12px; }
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
    background: #F5F7FA; color: #2C3E50; border: 0;
    padding: 8px; font-size: 14px; font-weight: 400;
}
"""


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
        table.horizontalHeader().setMinimumHeight(38)
    page.cs_hint_label.setObjectName("knowledge-count")
    page.cs_hint_label.setStyleSheet("")
    page.cs_hint_label.setWordWrap(True)
