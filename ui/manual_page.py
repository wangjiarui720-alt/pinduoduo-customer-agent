# -*- coding: utf-8 -*-
"""使用说明书页（参考 OneDesk helpcentercontrol 的章节结构）。

左栏快速目录（00-11 章）+ 右侧章节详情（章标题/面包屑/步骤/完成标志/
注意）。部分章节参考原程序说明，实际入口和可用功能以本软件为准。
"""
from __future__ import annotations

from qfluentwidgets import (BodyLabel, CaptionLabel, ScrollArea,
                            StrongBodyLabel, PushButton)
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel,
                             QPushButton, QScrollArea, QStackedWidget,
                             QVBoxLayout, QWidget)

# 章节目录（短名）与内容（长标题/面包屑/描述/步骤/完成标志/注意）。
_CHAPTERS = (
    ("00  注册与登录", "00  先注册账号，再登录客户端", None,
     None,
     ["注册：点击“立即注册”，填写手机号、图形验证码、8–128位密码和确认密码，"
      "阅读并同意服务条款与隐私政策后点击“注册”。验证码不清楚时点击图片刷新。",
      "登录：切换“立即登录”，输入已注册账号和密码，阅读并同意协议后点击“登录”。"
      "忘记密码时使用“修改密码”入口。"],
     "完成标志：进入主工作台。客户端账号登录不等于店铺已授权，下一步还需添加平台店铺。",
     "试用时长、店铺数及算力以账号实际分配为准。活动赠送需按活动规则联系客户服务核实，"
     "不代表注册即自动到账。"),
    ("01  添加店铺", "1  添加店铺并完成平台登录", "左侧店铺区 → ＋",
     "客户端账号登录与店铺平台登录是两件事。添加后还需完成对应平台授权。",
     ["点击店铺搜索框右侧“＋”，选择店铺所属平台。",
      "在平台页面完成扫码或账号登录，按要求处理安全验证。",
      "返回店铺列表，核对店铺名称、客服身份和在线状态。"],
     "完成标志：目标店铺显示已登录，客服工作台正常加载。",
     "注意：不要重复添加同一店铺；可接入平台及数量受当前版本、授权和套餐限制。"),
    ("02  店铺右键菜单", "2  右键店铺，快速进入单店功能", "左侧店铺卡片 → 鼠标右键",
     "单店操作集中在右键菜单，不必反复寻找入口。菜单项会随登录状态与平台能力变化。",
     ["基础设置：进入店铺信息助手，设置客服风格、物流、发货与售后规则。",
      "AI设置：打开当前店铺的 AI 与人工转接配置；与通用设置中的全局设置区分。",
      "重新加载当前接待页：页面卡住时可尝试，重新加载后核对接待状态；非当前店铺请先选店。",
      "回复策略：打开策略配置入口，检查适用店铺、匹配条件和启用状态。",
      "单店兜底回复：为当前店铺单独设置兜底；启用单店兜底后优先使用本店配置。",
      "暂停接待并打开登录页：先选中目标店铺，软件请求暂停后打开平台登录页；是否需要扫码以平台页面为准。",
      "删除店铺：先选中目标店铺并阅读确认提示；软件请求停止接待、清理本机登录绑定，保留知识库和 AI 配置。"],
     "完成标志：打开目标店铺对应的设置或后台页面。",
     "注意：菜单可用性取决于当前店铺和页面状态。删除可能因接待停止或发送结果未确认而无法完成；"
     "请先核对平台状态和确认提示。"),
    ("03  基础配置", "3  六步完成店铺信息设置", "店铺右键 → 基础设置",
     "引导界面、客服风格、物流设置、发货政策、售后政策、完成设置，按顺序完善本店事实。",
     ["进入店铺信息助手，点击“开始设置”。商品导入进度与基础配置是不同环节。",
      "选择客服风格并查看对话预览，再填写真实发货地、常用快递及是否支持指定快递。",
      "按实际经营情况填写发货时效、运费险、换货和退货退款规则。",
      "最后检查店铺信息摘要，点击“完成设置”。"],
     "完成标志：基础设置已完成，重新打开仍能看到保存内容。",
     "注意：图片中的48小时、发货地及售后条件只是填写示例，不是所有店铺的服务承诺，"
     "请按本店实际情况配置。"),
    ("04  AI 与人工协作", "4  设置回复标识、延迟与人工协作", "通用设置 → AI设置",
     "区分全局 AI 设置与店铺右键 AI设置，检查回复节奏与人工处理方式。",
     ["按需保存自动回复标识；当前接待链路是否展示给买家尚未验证，请以平台会话为准。",
      "可保存回复时间和人机协作设置；当前全店接待是否读取这些设置尚未确认，请核对实际回复节奏。",
      "维护转人工关键词；当前接待的人工等待和风险词还使用独立的回复节奏及规则配置，请分别核对。",
      "如需播报，进入“消息提醒”配置语音提示，再做一次触发验证。"],
     "完成标志：设置已保存；使用测试会话核对人工处理、提醒及平台实际结果。",
     "注意：转人工弹窗提示、左侧颜色提醒和语音提醒不等于平台已自动转接客服；"
     "自动转接取决于平台能力及套餐权限。"),
    ("05  全局与单店兜底", "5  设置无人及时回复时的兜底", "通用设置 → 全局兜底设置",
     "设置生效时间段、等待秒数、AI 兜底和固定回复；特殊店铺可单独覆盖。",
     ["启用全局兜底回复，设置起止时间及收到消息后等待时间。",
      "按需开启 AI 兜底，并填写固定回复内容，点击“保存并生效”。",
      "有独立规则的店铺，从右键进入“单店兜底回复”配置。"],
     "完成标志：保存后重新打开确认配置；通过测试会话核对是否触发及平台实际回复。",
     "注意：当前全店接待是否读取并执行全局兜底设置尚未确认；"
     "全局与单店规则的优先级及适用范围也需实际验证，不能仅凭保存状态判断已生效。"),
    ("06  商品导入与学习", "6  同步商品并检查学习状态", "AI配置 → 产品知识",
     "商品列表和任务进度用于查看资料与处理状态。",
     ["选择店铺后，可按商品 ID、名称或学习状态筛选。",
      "点击“同步产品知识”；当前同步流程面向拼多多，其他平台尚未验证。",
      "打开“任务进度”检查任务状态；需要平台验证时先完成验证。",
      "在商品操作列查看详情或发起单商品学习，随后检查商品知识内容。"],
     "完成标志：核对商品归属、学习状态和详情内容。",
     "注意：同步完成不等于商品学习完成；任务报告完成也需核对所属店铺和商品知识内容。"),
    ("07  商品知识详情", "7  查看并编辑商品知识",
     "产品知识 → 商品详情",
     "详情中可查看商品名称、已有学习卖点和商品知识。",
     ["在商品列表打开详情，核对商品名称和商品 ID。",
      "查看商品知识；需要修改时编辑内容并确认保存。",
      "使用“复制内容”可复制当前编辑框，未保存的修改仍需另行保存。"],
     "完成标志：商品知识已核对，修改后重新打开确认内容。",
     "注意：只有存在可读取的学习卖点时才显示该区域；当前详情没有独立的 AI 卖点提取入口。"),
    ("08  店铺管理", "8  逐店检查接待开关与在线状态", "AI配置 → 店铺管理",
     "集中核对平台、店铺、客服、自动回复、策略、AI 自动回复和在线状态。",
     ["按平台、店铺名称和状态筛选，核对客服身份。",
      "需要使用策略的店铺，选择对应策略并检查“自动回复”开关。",
      "需要 AI 接待的店铺，核对 AI 自动回复开关、商品知识和店铺配置。",
      "发现未登录时先恢复平台登录，再检查接待结果。"],
     "完成标志：目标店铺在线，需要的回复方式与策略均已配置。",
     "注意：“已登录”只代表平台会话状态，不代表所有接待方式都已开启。"),
    ("09  回复策略与模板", "9  用策略统一高频问题的回复", "AI配置 → 回复策略",
     "维护关键词与回复内容，按需要关联商品或店铺；批量维护可先下载模板。",
     ["点击“新增策略”，填写名称、匹配条件与回复内容，检查适用范围并保存。",
      "批量导入前点击“下载模板”，按 Excel 模板中的填写说明保留八列表头及顺序。",
      "一行一条策略，按模板填写平台、官方店铺 ID、商品 ID 和直接回复等范围；支持导入 XLSX 或同格式 UTF-8 CSV。",
      "商品与店铺范围要核对平台身份；未填写范围的规则需在软件内检查适用店铺。",
      "导入后检查内容并启用，再到店铺管理选择策略、开启自动回复并验证关键词。"],
     "完成标志：策略已启用并分配给目标店铺，实际提问能命中。",
     "注意：图片里的策略内容不是统一承诺。请按店铺事实填写发货、快递、发票和售后规则。"),
    ("10  数据概览与质检", "10  查看接待趋势，复核回复内容",
     "AI配置 → 数据概览 / 回复质检",
     "概览用于看趋势，回复质检用于核对买家问题与 AI 回复。",
     ["在数据概览选择店铺、客服和日期，查看算力卡片、会话趋势和消息排行。",
      "在回复质检按平台、店铺、状态或关键词筛选；关键词可匹配店铺标识、买家标识和对话内容。",
      "对照买家提问检查答案；需要调整时进入“修改”，并同步核实商品知识、店铺规则或策略来源。"],
     "完成标志：能找到对应店铺与买家记录，定位需要修正的知识或配置。",
     "注意：质检记录与生成数量不能单独证明消息已成功发送；请同时核对平台会话和发送结果。"),
    ("11  算力与套餐", "11  核对算力消耗，再选择适合的套餐",
     "AI配置 → 算力消耗明细；顶部套餐入口",
     "区分剩余算力、今日消耗、回复成功、发送失败与累计消耗；套餐与算力包也不是同一项。",
     ["查看顶部算力状态，需要逐条核对时进入“算力消耗明细”。",
      "按用途筛选，核对时间、结果、来源店铺、变动和结余；本页主要展示当前电脑记录。",
      "从顶部套餐入口查看轻享版、专业版及其他套餐的价格、期限和权益，再查看订单。",
      "试用权益以账号实际分配为准；活动赠送请联系客户服务核实领取方式。"],
     "完成标志：清楚所选套餐的店铺数、商品学习及人工转接等权益，并能查看相关订单与消耗。",
     "注意：价格、折扣与赠送以购买时页面和活动规则为准；宣传图不等于已经到账，"
     "也不应将本地明细当作跨设备完整账单。"),
)

# 面包屑 → 设置分区名的映射（「通用设置 → X」可点击跳转到对应分区）。
_BREADCRUMB_SECTIONS = {
    "通用设置 → AI设置": "AI设置",
    "通用设置 → 全局兜底设置": "全局兜底设置",
    "通用设置 → 消息提醒": "消息提醒",
}


class ManualPage(QFrame):
    """使用说明书（独立页面，左目录 + 右章节详情）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("manualPage")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # 页头
        header = QHBoxLayout()
        self.back_btn = PushButton("返回聊天")
        header.addWidget(self.back_btn)
        header.addStretch(1)
        root.addLayout(header)

        title = StrongBodyLabel("使用说明书 · 从注册到日常接待")
        title.setStyleSheet("font-size:18px;font-weight:600;color:#142235;")
        root.addWidget(title)
        subtitle = CaptionLabel("按左侧目录查看操作说明；功能入口以当前客户端为准。")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color:#66758A;")
        root.addWidget(subtitle)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左栏目录
        nav_panel = QWidget()
        nav_panel.setFixedWidth(210)
        # 2026-11-18 侧栏视觉统一：底色/边框/标题与「通用设置」壳导航一致。
        nav_panel.setStyleSheet("background:#F4F7FC;border-right:1px solid #D7E3F0;")
        nav_layout = QVBoxLayout(nav_panel)
        nav_layout.setContentsMargins(8, 8, 8, 8)
        nav_layout.setSpacing(3)
        nav_title = StrongBodyLabel("快速目录")
        nav_title.setStyleSheet("font-size:18px;font-weight:600;color:#142235;padding:4px 0 12px 8px;")
        nav_layout.addWidget(nav_title)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons = []
        self._chapter_stack = QStackedWidget()
        for i, (short, _title, _bread, _desc, _steps, _done, _note) in enumerate(_CHAPTERS):
            btn = QPushButton(short)
            btn.setObjectName("manualNavButton")
            btn.setCheckable(True)
            btn.setMinimumHeight(36)
            # 2026-11-18 与「通用设置」壳导航按钮逐项一致：圆角 4、hover
            # 只变底色、选中不加粗（纯字色 #205BFF + 底色 #E7F0FF）。
            btn.setStyleSheet("""
                QPushButton#manualNavButton { text-align:left; padding:0 12px; color:#66758A;
                    background:transparent; border:1px solid transparent; border-radius:4px; }
                QPushButton#manualNavButton:hover { background:#EDF3FF; }
                QPushButton#manualNavButton:checked { color:#205BFF; background:#E7F0FF; }
            """)
            self._nav_group.addButton(btn, i)
            self._nav_buttons.append(btn)
            nav_layout.addWidget(btn)
            btn.clicked.connect(lambda _=False, idx=i: self._chapter_stack.setCurrentIndex(idx))
        nav_layout.addStretch(1)

        body.addWidget(nav_panel)

        # 右栏章节详情（滚动）
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("ScrollArea{border:none;background:transparent;}")
        container = QWidget()
        container.setObjectName("manualContentContainer")
        container.setStyleSheet(
            "QWidget#manualContentContainer{background:transparent;border:none;}")
        content_layout = QVBoxLayout(container)
        content_layout.setContentsMargins(8, 8, 8, 8)
        content_layout.setSpacing(16)
        content_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 顶部导读
        flow_title = StrongBodyLabel("先接入，再配置，最后验证")
        flow_title.setStyleSheet("font-size:16px;font-weight:600;color:#142235;")
        content_layout.addWidget(flow_title)
        flow_desc = CaptionLabel(
            "注册登录 → 添加店铺 → 右键基础设置 → AI 与兜底 → 商品导入学习 → "
            "检查店铺开关与策略 → 查看质检与算力")
        flow_desc.setStyleSheet("color:#66758A;")
        flow_desc.setWordWrap(True)
        content_layout.addWidget(flow_desc)
        disclaimer = CaptionLabel(
            "部分章节参考 OneDesk，操作步骤和功能可能与当前客户端不同；"
            "请以本软件实际显示和平台结果为准。")
        disclaimer.setStyleSheet("color:#9AA5B1;")
        disclaimer.setWordWrap(True)
        content_layout.addWidget(disclaimer)

        # 逐章渲染
        for short, title, bread, desc, steps, done, note in _CHAPTERS:
            page = QWidget()
            page.setObjectName("manualChapterPage")
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(10)

            ch_title = StrongBodyLabel(title)
            ch_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
            page_layout.addWidget(ch_title)
            if bread:
                section = _BREADCRUMB_SECTIONS.get(bread)
                if section:
                    bread_btn = QPushButton(bread)
                    bread_btn.setObjectName("manualBreadcrumbLink")
                    bread_btn.setStyleSheet(
                        "QPushButton#manualBreadcrumbLink { color:#4265F5; background:transparent;"
                        " border:none; text-align:left; padding:0; }")
                    bread_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                    bread_btn.clicked.connect(
                        lambda _=False, s=section: self._jump_to_settings_section(s))
                    page_layout.addWidget(bread_btn)
                else:
                    bread_label = BodyLabel(bread)
                    bread_label.setStyleSheet("color:#4265F5;")
                    page_layout.addWidget(bread_label)
            if desc:
                d = BodyLabel(desc)
                d.setWordWrap(True)
                d.setStyleSheet("color:#66758A;")
                page_layout.addWidget(d)
            if steps:
                page_layout.addWidget(StrongBodyLabel("操作步骤"))
                for s in steps:
                    step = BodyLabel(s)
                    step.setWordWrap(True)
                    step.setStyleSheet("color:#66758A;")
                    page_layout.addWidget(step)
            if done:
                done_label = BodyLabel(done)
                done_label.setWordWrap(True)
                done_label.setStyleSheet("color:#197A67;")
                page_layout.addWidget(done_label)
            if note:
                note_label = BodyLabel(note)
                note_label.setWordWrap(True)
                note_label.setStyleSheet("color:#9A6414;")
                page_layout.addWidget(note_label)
            page_layout.addStretch(1)
            self._chapter_stack.addWidget(page)

        content_layout.addWidget(self._chapter_stack)
        scroll.setWidget(container)
        body.addWidget(scroll, 1)
        root.addLayout(body, 1)
        self._nav_buttons[0].setChecked(True)

    def _jump_to_settings_section(self, section):
        """说明书面包屑「通用设置 → X」跳转到设置页对应分区。"""
        window = self.window()
        open_tool = getattr(window, "open_tool", None)
        if callable(open_tool):
            open_tool("settings")
        setting = getattr(window, "settingInterface", None)
        jump = getattr(setting, "open_settings_section", None)
        if callable(jump):
            jump(section)
