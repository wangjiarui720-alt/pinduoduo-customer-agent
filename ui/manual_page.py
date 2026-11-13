# -*- coding: utf-8 -*-
"""使用说明书页（OneDesk helpcentercontrol 1:1）。

左栏快速目录（00-11 章）+ 右侧章节详情（章标题/面包屑/步骤/完成标志/
注意）。文案逐字来自原程序 helpcentercontrol BAML 提取；配图（每章
说明截图 + 点击查看大图）为后续增强项，当前以文字结构完整呈现。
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
     "完成标志：进入主工作台。OneDesk 账号登录不等于店铺已授权，下一步还需添加平台店铺。",
     "试用时长、店铺数及算力以账号实际分配为准。活动赠送需按活动规则联系客户服务核实，"
     "不代表注册即自动到账。"),
    ("01  添加店铺", "1  添加店铺并完成平台登录", "左侧店铺区 → ＋",
     "OneDesk 账号登录与店铺平台登录是两件事。添加后还需完成对应平台授权。",
     ["点击店铺搜索框右侧“＋”，选择店铺所属平台。",
      "在平台页面完成扫码或账号登录，按要求处理安全验证。",
      "返回店铺列表，核对店铺名称、客服身份和在线状态。"],
     "完成标志：目标店铺显示已登录，客服工作台正常加载。",
     "注意：不要重复添加同一店铺；可接入平台及数量受当前版本、授权和套餐限制。"),
    ("02  店铺右键菜单", "2  右键店铺，快速进入单店功能", "左侧店铺卡片 → 鼠标右键",
     "单店操作集中在右键菜单，不必反复寻找入口。菜单项会随登录状态与平台能力变化。",
     ["基础设置：进入店铺信息助手，设置客服风格、物流、发货与售后规则。",
      "AI设置：打开当前店铺的 AI 与人工转接配置；与通用设置中的全局设置区分。",
      "重新加载：刷新当前店铺页面；页面卡住时可尝试，授权失效仍需重新登录。",
      "店铺后台：打开当前店铺的商家后台；是否需要再次验证取决于平台授权状态。",
      "回复策略：打开策略配置入口，检查适用店铺、匹配条件和启用状态。",
      "单店兜底回复：为当前店铺单独设置兜底；启用单店兜底后优先使用本店配置。",
      "退出店铺登录：退出平台登录，保留店铺、商品和学习资料；后续可重新登录。",
      "删除会话：永久移除关联店铺的商品、学习资料及任务，解除策略关联但保留策略内容；"
      "操作不可恢复。"],
     "完成标志：打开目标店铺对应的设置或后台页面。",
     "注意：离线店铺会隐藏部分菜单；不支持的功能不可用。删除会话会删除关联业务资料，"
     "确认前请仔细阅读提示。"),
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
     ["自动回复标识开启后会展示给买家，按需设置并保存；人工回复不添加该标识。",
      "设置普通回复和首次问候延迟，开启人机协作并设置人工优先等待时间。",
      "维护转人工关键词，核对转人工方式及单店配置。",
      "如需播报，进入“消息提醒”配置语音提示，再做一次触发验证。"],
     "完成标志：人工处理时不会立即抢答，触发提醒后可以及时找到对应店铺。",
     "注意：转人工弹窗提示、左侧颜色提醒和语音提醒不等于平台已自动转接客服；"
     "自动转接取决于平台能力及套餐权限。"),
    ("05  全局与单店兜底", "5  设置无人及时回复时的兜底", "通用设置 → 全局兜底设置",
     "设置生效时间段、等待秒数、AI 兜底和固定回复；特殊店铺可单独覆盖。",
     ["启用全局兜底回复，设置起止时间及收到消息后等待时间。",
      "按需开启 AI 兜底，并填写固定回复内容，点击“保存并生效”。",
      "有独立规则的店铺，从右键进入“单店兜底回复”配置。"],
     "完成标志：保存后配置仍然保留，目标店铺在符合条件时触发兜底。",
     "注意：全局兜底只对当前账号下已开启自动回复、且未单独启用单店兜底的店铺生效。"
     "关闭店铺 AI 不代表固定兜底一定关闭，应同时检查自动回复及兜底开关。"),
    ("06  商品导入与学习", "6  导入商品，再确认知识学习结果", "AI配置 → AI产品学习",
     "商品列表、学习状态与任务进度分别用于查看资料、知识是否就绪和任务执行结果。",
     ["按平台、产品ID、商品名或学习状态筛选，点击“导入商品”选择对应店铺和导入方式。",
      "打开“任务进度”，查看等待、进行中或失败原因；需要平台验证时先完成验证。",
      "勾选商品执行“批量学习”，已有任务时先检查进度，不要反复提交。",
      "看到“已学习”后打开详情检查规格、物流与售后资料；有误先修正再使用。"],
     "完成标志：商品有标题和图片、归属店铺正确，并显示已学习。",
     "注意：导入成功不等于学习成功。先用少量商品验证；资料缺失时应完善店铺基础配置，"
     "不能把其他商品的特殊承诺当成本商品事实。"),
    ("07  学习结果与卖点提取", "7  查看学习文本，体验 AI 卖点提取",
     "AI产品学习 → 商品学习结果",
     "学习文本与商品卖点分开显示。先核对原始商品知识，再按需提取结构化卖点。",
     ["在商品列表打开学习结果，先核对商品标题、平台与归属店铺。",
      "查看学习文本中的规格、商品详情、物流和售后内容；可使用“复制”，资料更新后按需“重新学习”。",
      "点击“AI 卖点提取 · 免费体验”，等待结果生成，查看商品卖点与服务信息。",
      "确认出现“卖点已自动保存”提示；重新打开时可查看已保存结果。"],
     "完成标志：学习文本可查看，提取的卖点已显示并提示保存成功。",
     "注意：卖点提取当前为免费体验，不扣除算力（Token），暂不计入商品学习，"
     "也不用于 AI 回复内容比对或回复生成；已保存不等于已用于接待，后续能力以版本更新为准。"),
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
      "批量导入前点击“下载模板”，保留策略名称、是否启用、匹配条件、回复内容四列表头及顺序。",
      "一行一条策略，是否启用填写true/false，保存为CSV UTF-8后导入，不是XLSX。",
      "模板只覆盖通用文字；图片、商品绑定与店铺分配需另外设置。",
      "导入后检查内容并启用，再到店铺管理选择策略、开启自动回复并验证关键词。"],
     "完成标志：策略已启用并分配给目标店铺，实际提问能命中。",
     "注意：图片里的策略内容不是统一承诺。请按店铺事实填写发货、快递、发票和售后规则。"),
    ("10  数据概览与质检", "10  查看接待趋势，复核回复内容",
     "AI配置 → 数据概览 / 回复质检",
     "概览用于看趋势，回复质检用于核对买家问题与 AI 回复。",
     ["在数据概览选择店铺、客服和日期，查看算力卡片、会话趋势和消息排行。",
      "在回复质检按平台、店铺、买家昵称或对话内容筛选记录。",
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
        subtitle = CaptionLabel("注册登录 + 11 个功能章节；点击配图可放大查看。")
        subtitle.setStyleSheet("color:#66758A;")
        root.addWidget(subtitle)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左栏目录
        nav_panel = QWidget()
        nav_panel.setFixedWidth(210)
        nav_panel.setStyleSheet("background:#FFFFFF;border-right:1px solid #EDF0F4;")
        nav_layout = QVBoxLayout(nav_panel)
        nav_layout.setContentsMargins(8, 8, 8, 8)
        nav_layout.setSpacing(3)
        nav_title = StrongBodyLabel("快速目录")
        nav_title.setStyleSheet("color:#1F2D3D;padding:6px 12px;")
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
            btn.setStyleSheet("""
                QPushButton#manualNavButton { text-align:left; padding:0 12px; color:#42536C;
                    background:transparent; border:1px solid transparent; border-radius:8px; }
                QPushButton#manualNavButton:hover { background:#EDF3FF; color:#2864E8; }
                QPushButton#manualNavButton:checked { color:#205BFF; background:#E7F0FF; font-weight:600; }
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
            "配图中的账号、店铺、客服及业务数据均为虚构示例，用于说明操作，不代表客户业绩；"
            "界面与权益以当前客户端为准。")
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
            ch_title.setStyleSheet("font-size:15px;font-weight:600;color:#142235;")
            page_layout.addWidget(ch_title)
            if bread:
                bread_label = BodyLabel(bread)
                bread_label.setStyleSheet("color:#4265F5;")
                page_layout.addWidget(bread_label)
            if desc:
                d = BodyLabel(desc)
                d.setWordWrap(True)
                d.setStyleSheet("color:#42536C;")
                page_layout.addWidget(d)
            if steps:
                page_layout.addWidget(StrongBodyLabel("操作步骤"))
                for s in steps:
                    step = BodyLabel(s)
                    step.setWordWrap(True)
                    step.setStyleSheet("color:#42536C;")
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
