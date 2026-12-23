# -*- coding: utf-8 -*-
"""
OneDesk 视觉令牌（OneDesk 1:1 设计系统）
==========================================

令牌从原程序样式资源 BAML 证据提取（temp/_style_tokens.txt，八套
resources__styles__*.baml.json）：

- colorresources：20 个颜色资源键（BrandBrush/BgPrimaryBrush/TextPrimaryBrush
  等），值按语义映射（Ant Design 功能色 #52C41A/#FAAD14/#F5222D、灰阶
  #2C3E50/#7F8C8D/#B0B8C1 与键名一一对应，映射为推断 derived）
- textstyles：TitleText 16 SemiBold / SubtitleText 14 / BodyText 13 /
  CaptionText 12，颜色分别用 TextPrimary/Secondary/Muted
- shellstyles/formstyles/sessiontemplates：控件高 34-42、圆角 3-6、
  侧栏宽 190、顶栏高 48、弹层宽 230

用法：
    from ui.onedesk_theme import apply_onedesk_theme
    apply_onedesk_theme(app)            # 启动时全局应用一次
    from ui.onedesk_theme import COLORS # 页面级样式引用令牌常量

回复策略链路（DeepSeek+JVE）与本模块无关；这里只管视觉。
"""
from __future__ import annotations

# ---------------------------------------------------------------- 色板
# colorresources.baml：键→值按 BAML 序对应；带 (inferred) 的为语义映射推断。
BRAND = "#4E6EF2"            # BrandColor
BRAND_LIGHT = "#7B93F5"      # BrandLightColor
BRAND_DARK = "#3A54CC"       # BrandDarkColor
BG_PRIMARY = "#F5F7FA"       # BgPrimary 页面底
BG_SECONDARY = "#FFFFFF"     # BgSecondary 卡片
BG_SIDEBAR = "#ECF5FF"       # BgSidebar 侧栏
BG_TOPBAR = "#D6E4FF"        # BgTopBar 顶栏
BG_HOVER = "#F0F0F0"         # BgHover (inferred)
BG_SELECTED = "#EBF8F2"      # BgSelected (inferred)
BG_PLATFORM_HOVER = "#D6E4FF"  # BgPlatformHover (inferred: 复用 TopBar 蓝)
TEXT_PLATFORM_HOVER = "#4E6EF2"  # TextPlatformHover (inferred: 复用品牌蓝)
BORDER_DIVIDER = "#E4E7ED"   # BorderDivider
BORDER = "#F0F0F0"           # BorderColor (inferred)
TEXT_PRIMARY = "#2C3E50"     # TextPrimary
TEXT_SECONDARY = "#7F8C8D"   # TextSecondary
TEXT_MUTED = "#B0B8C1"       # TextMuted
STATUS_ONLINE = "#52C41A"    # StatusOnline
STATUS_DUTY = "#FAAD14"      # StatusDuty
STATUS_OFFLINE = "#BFBFBF"   # StatusOffline
STATUS_ERROR = "#F5222D"     # StatusError

COLORS = {
    "brand": BRAND, "brand_light": BRAND_LIGHT, "brand_dark": BRAND_DARK,
    "bg_primary": BG_PRIMARY, "bg_secondary": BG_SECONDARY,
    "bg_sidebar": BG_SIDEBAR, "bg_topbar": BG_TOPBAR,
    "bg_hover": BG_HOVER, "bg_selected": BG_SELECTED,
    "border_divider": BORDER_DIVIDER, "border": BORDER,
    "text_primary": TEXT_PRIMARY, "text_secondary": TEXT_SECONDARY,
    "text_muted": TEXT_MUTED,
    "status_online": STATUS_ONLINE, "status_duty": STATUS_DUTY,
    "status_offline": STATUS_OFFLINE, "status_error": STATUS_ERROR,
}

# ---------------------------------------------------------------- 文本
# textstyles.baml：Title 16 SemiBold / Subtitle 14 / Body 13 / Caption 12。
FONT_FAMILY = '"Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif'
SIZE_TITLE = 16       # TitleText
SIZE_SUBTITLE = 14    # SubtitleText
SIZE_BODY = 13        # BodyText
SIZE_CAPTION = 12     # CaptionText
WEIGHT_SEMIBOLD = 600

# ---------------------------------------------------------------- 尺寸
# shellstyles/formstyles/sessiontemplates 证据。
SIDEBAR_WIDTH = 190   # 侧栏
TOPBAR_HEIGHT = 48    # 顶栏
CONTROL_HEIGHT = 34   # 表单控件
BUTTON_HEIGHT = 38    # 主按钮
POPOVER_WIDTH = 230   # 下拉弹层
RADIUS_SM, RADIUS_MD, RADIUS_LG = 3, 6, 8   # 圆角三档（3/4/6 证据归并为三档）


def build_qss() -> str:
    """全局 QSS：QMessageBox 白底（既有约定）+ 基础控件 OneDesk 化。

    刻意保守——QFluentWidgets 组件有自己的样式体系，这里只覆盖原生
    控件与弹窗基调，避免覆盖 Fluent 组件样式导致视觉割裂。页面级
    1:1 样式由各页面引用 COLORS/SIZE_* 令牌自绘。
    """
    return f"""
QMessageBox {{ background-color: {BG_SECONDARY}; color: {TEXT_PRIMARY}; }}
QMessageBox QLabel {{ color: {TEXT_PRIMARY}; background: transparent; }}
QMessageBox QPushButton {{
    background: {BRAND}; color: #FFFFFF; border: none;
    padding: 6px 16px; border-radius: {RADIUS_MD}px; min-width: 60px;
}}
QMessageBox QPushButton:hover {{ background: {BRAND_DARK}; }}

QWidget {{ font-family: {FONT_FAMILY}; }}

QToolTip {{
    background: {TEXT_PRIMARY}; color: #FFFFFF; border: none;
    padding: 4px 8px; border-radius: {RADIUS_MD}px; font-size: {SIZE_CAPTION}px;
}}

QScrollBar:vertical {{
    background: transparent; width: 8px; margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {BORDER_DIVIDER}; border-radius: 4px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: {TEXT_MUTED}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{
    background: transparent; height: 8px; margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER_DIVIDER}; border-radius: 4px; min-width: 32px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
"""


def apply_onedesk_theme(app) -> None:
    """启动时全局应用一次（app.py 的 setStyleSheet 替换点）。"""
    from ui.theme import preferred_font

    app.setFont(preferred_font())
    app.setStyleSheet(build_qss())
