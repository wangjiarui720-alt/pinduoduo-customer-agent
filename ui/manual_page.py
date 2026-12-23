# -*- coding: utf-8 -*-
"""使用说明书页（参考 OneDesk helpcentercontrol 的章节结构）。

左栏快速目录（00-11 章）+ 右侧章节详情（章标题/面包屑/步骤/完成标志/
注意）。部分章节参考原程序说明，实际入口和可用功能以本软件为准。
"""
from __future__ import annotations

from qfluentwidgets import (BodyLabel, CaptionLabel, FlowLayout, ScrollArea,
                            StrongBodyLabel, PushButton)
from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout,
                             QPushButton, QScrollArea, QStackedWidget,
                             QVBoxLayout, QWidget)

# 章节目录（短名）与内容（长标题/面包屑/描述/步骤/完成标志/注意）。
_CHAPTERS = (
    ("00  开始接待", "先进入接待工作台", "客户接待",
     "在接待工作台管理店铺授权，并阅读平台原有的会话、商品和订单信息。",
     ["首次使用时，从左侧店铺列表添加店铺，再在对应平台完成登录。",
      "已添加的店铺可从列表切换。打开相应接待页后，核对店铺与客服身份。"],
     "完成标志：选中的店铺已通过账号核验，平台接待页面可用。", None),
    ("01  添加店铺", "1  添加店铺并完成平台登录", "左侧店铺区 → ＋",
     "添加后在对应平台完成店铺授权。",
     ["点击店铺搜索框右侧“＋”，选择店铺所属平台。",
      "在平台页面完成扫码或账号登录，按要求处理安全验证。",
      "返回店铺列表，核对店铺名称、客服身份和在线状态。",
      "已有店铺等待登录时，可点顶栏「未值班」进入「接待待核对」，选中原店铺后点击「打开登录」，在平台完成核验。"],
     "完成标志：目标店铺显示已登录，客服工作台正常加载。",
     "原店铺绑定会保留。完成登录后，请在店铺管理确认接待是否恢复。"),
    ("02  店铺右键菜单", "2  右键店铺，快速进入单店功能", "左侧店铺卡片 → 鼠标右键",
     "单店操作集中在右键菜单，不必反复寻找入口。菜单项会随登录状态与平台能力变化。",
     ["基础设置：进入店铺信息助手，设置客服风格、物流、发货与售后规则。",
      "AI设置：打开当前店铺的 AI 与人工转接配置；与通用设置中的全局设置区分。",
      "重新加载当前接待页：页面卡住时可尝试，重新加载后核对接待状态；非当前店铺请先选店。",
      "回复策略：打开策略配置入口，检查适用店铺、匹配条件和启用状态。",
      "单店兜底回复：为当前店铺单独设置兜底；启用单店兜底后优先使用本店配置。",
      "暂停接待并打开登录页：先选中目标店铺，软件请求暂停后打开平台登录页；是否需要扫码以平台页面为准。",
      "删除店铺：核对目标店铺并阅读确认提示；软件请求停止接待、清理本机登录绑定，保留知识库和 AI 配置。"],
     "完成标志：打开目标店铺对应的设置或接待页面。",
     "注意：菜单可用性取决于当前店铺和页面状态。删除可能因接待停止或发送结果未确认而无法完成；"
     "如显示删除结果待核验，请先检查店铺列表和接待状态，再决定是否重新提交。"),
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
     ["在「通用设置」用「保存营业时间」设置接待时段。基础发货规则可单独保存，商品页标注及订单物流优先。",
      "点击「保存标识」单独保存自动回复标识。启用并填写内容后，候选自动回复会加上已保存的前缀。是否展示给买家尚未验证，请以平台会话为准。",
      "点击「保存全局回复节奏」提交回复时间与人机协作设置。未启用单店节奏的抖音和拼多多店铺会采用全局值，实际发送时点请以平台会话为准。",
      "添加关键词后点击「保存转人工关键词」。买家文字命中已生效的关键词时进入人工复核。",
      "在「消息提醒」设置新消息提示音、提醒频率和店铺静音，然后点击「保存消息提醒」。",
      "在「AI设置」的转人工弹窗提示区试听并保存复核提示音。新增兜底复核待办时可触发已启用的声音。",
      "底部「保存全部设置」会一起校验并提交各分区的修改。只需修改一项时，使用对应卡片的保存按钮。"],
     "完成标志：设置已保存；使用测试会话核对人工处理、提醒及平台实际结果。",
     "有复核提醒时，从提醒入口进入原会话核对并接待。"),
    ("05  全局与单店兜底", "5  设置无人及时回复时的兜底", "通用设置 → 全局兜底设置",
     "为抖音和拼多多的未答咨询配置默认固定回复。已配置单店兜底的店铺优先使用本店文案。",
     ["打开“启用全局兜底”，设置未答等待秒数并填写固定回复内容。",
      "点击“保存全局兜底”，核对页面显示的已保存设置。",
      "有独立规则的店铺，从右键进入“单店兜底回复”配置。"],
     "通过测试会话核对等待时长和实际回复，以平台回执确认送达。",
     "当前超时兜底使用开关、等待时长和固定文案。时段和 AI 选项用于兼容已有配置。"),
    ("06  商品导入与学习", "6  同步商品并检查学习状态", "AI配置 → AI产品学习 → 产品知识",
     "商品列表和任务进度用于查看资料与处理状态。",
     ["选择店铺后，可按商品 ID、名称或学习状态筛选。",
      "从店铺 AI 配置进入时，先选中已核验的店铺，再点击「打开本店产品知识」。若页面显示「创建本店知识库」，先核对店铺后完成创建。",
      "点击“录入商品”，可按官方商品 ID 逐件填写，也可导入 CSV。CSV 需要商品ID和商品名称，可附商品知识。",
      "确认列表显示录入结果。原库已有的同店同编号商品会跳过，可在详情中修改。",
      "拼多多店铺可用“同步产品知识”同步，并在商品操作列发起在线学习。",
      "增量同步只处理本地缺少的商品。全量同步会覆盖已提取的知识。",
      "打开“任务进度”，可按平台、店铺名或知识库店铺编号筛选；商品学习只显示本次运行的任务。",
      "需要平台验证时先完成验证。“清空本店商品”作用于当前店铺全部商品知识，不限于筛选结果。",
      "在商品操作列查看详情，核对已录入或学习所得的商品知识。",
      "录入客服案例时，打开知识库页顶部的“内容导入”。核对文件、目标店铺和问答预览，再点击“写入知识库”。"],
     "完成标志：核对商品归属、学习状态和详情内容。",
     "注意：同步完成不等于商品学习完成；任务报告完成也需核对所属店铺和商品知识内容。"),
    ("07  商品知识详情", "7  查看并编辑商品知识",
     "产品知识 → 商品详情",
     "详情中可查看商品名称、已有学习卖点和商品知识。",
     ["在商品列表选中一行后按 Enter，或点击该行的「查看学习信息」。打开后核对商品名称和商品 ID。",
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
      "批量导入前点击「Excel 模板」，按填写说明保留八列表头及顺序。需要规则示例时，点击「JSON 模板」。",
      "一行一条策略，按模板填写平台、官方店铺 ID、商品 ID 和直接回复等范围；支持导入 XLSX 或同格式 UTF-8 CSV。",
      "商品与店铺范围要核对平台身份；未填写范围的规则需在软件内检查适用店铺。",
      "点击“导出”可用 Excel 清单核对已保存策略。备份或重新导入时选择 JSON。",
      "导入后检查内容并启用，再到店铺管理选择策略、开启自动回复并验证关键词。"],
     "完成标志：策略已启用并分配给目标店铺，实际提问能命中。",
     "注意：图片里的策略内容不是统一承诺。请按店铺事实填写发货、快递、发票和售后规则。"),
    ("10  数据概览与质检", "10  查看接待趋势，复核回复内容",
     "AI配置 → 数据概览 / 回复质检",
     "概览用于看趋势，回复质检用于核对买家问题与 AI 回复。",
     ["在数据概览选择店铺、客服和日期，查看回复统计、会话趋势和消息排行。",
      "在回复质检按平台、店铺、状态或关键词筛选。关键词可匹配店铺标识、买家标识和对话内容。选中记录后按 Enter 查看详情。",
      "选择「已确认发送」，查看本机有平台回执且能核对原回复的自动回复。可按买家标识或对话内容搜索。",
      "原回复有同一条待复核记录时，可以从详情点「进入复核」。保存修正时可选择加入本店客服知识库。",
      "发送结果待核验时，打开「待对账」并选中记录，结合时间线和平台回执核对。",
      "已处理的复核可查看人工修正和原发送记录。核实商品知识、店铺规则或策略后再采用修正口径。"],
     "完成标志：能找到对应店铺与买家记录，定位需要修正的知识或配置。",
     "注意：质检记录与生成数量不能单独证明消息已成功发送；请同时核对平台会话和发送结果。"),
    ("11  接待问题排查", "11  核对连接与接待状态", "通用设置 → 网络诊断",
     "接待启动较慢、店铺正在重连，或模型暂时无法生成时，可从网络诊断查看当前状态。",
     ["点击「刷新接待状态」查看有时间标记的本机快照。启动超时的店铺可在「查看待核对店铺」中单独检查。需要重新登录时，点击「查看待登录店铺」，按该行提示打开平台登录页或扫码。返回网络诊断可继续查看原诊断结果。",
      "接待页面或消息源未就绪时，先核对该店页面和当前账号。若显示接收结果待核验，请先查看该店平台待回复列表。",
      "若快照显示回复任务需人工核对，点击「查看人工跟进」打开接待工作台的队列。若队列中找不到对应会话，请到该店的平台待回复列表核对。处理后可点「返回网络诊断」。",
      "点击「查看抖音待核验回执」或「查看拼多多待核验回执」，打开对应平台的发送待核验列表。选中记录查看时间线，先在平台会话核对是否已有回复，再决定是否补发。点击「返回网络诊断」可回到原入口。",
      "点击「开始检测」检查平台站点和模型地址的响应。",
      "在「已保存模型生成测试」点击「测试主模型」，核对当前已保存的模型配置。若返回 HTTP 402，请在模型服务商恢复计费后再测。",
      "需要核对或修改模型参数时，点击「主模型设置」。",
      "进入「缓存管理」查看知识库、浏览器资料及网页缓存用量。清理前核对店铺与按钮显示的数量，网页缓存清理会保留登录资料。"],
     "完成标志：定位当前异常的店铺或服务。回复结果可在质检与平台回执中核对。", None),
)

_RECEPTION_LINKS = (("打开客户接待", "reception", ""),)
_PRODUCT_LINKS = (("打开产品知识", "product_knowledge", ""),)
_CHAPTER_LINKS = {
    "客户接待": _RECEPTION_LINKS,
    "左侧店铺区 → ＋": _RECEPTION_LINKS,
    "左侧店铺卡片 → 鼠标右键": _RECEPTION_LINKS,
    "店铺右键 → 基础设置": _RECEPTION_LINKS,
    "通用设置 → AI设置": (("打开 AI 设置", "settings", "AI设置"), ("打开消息提醒", "settings", "消息提醒")),
    "通用设置 → 全局兜底设置": (("打开全局兜底设置", "settings", "全局兜底设置"),),
    "AI配置 → AI产品学习 → 产品知识": _PRODUCT_LINKS + (("打开内容导入", "content_import", ""),),
    "产品知识 → 商品详情": _PRODUCT_LINKS,
    "AI配置 → 店铺管理": (("打开店铺管理", "shop_manager", ""),),
    "AI配置 → 回复策略": (("打开回复策略", "strategy", ""),),
    "AI配置 → 数据概览 / 回复质检": (("打开数据概览", "dashboard", ""),
                                ("打开回复质检", "reply_quality", ""),
                                ("打开待对账", "pending_reviews", "")),
    "通用设置 → 网络诊断": (("打开网络诊断", "settings", "网络诊断"),
                           ("打开主模型配置", "model_settings", "")),
}


class ManualPage(QFrame):
    """使用说明书（独立页面，左目录 + 右章节详情）。"""

    navigate_requested = pyqtSignal(str, str)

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

        title = StrongBodyLabel("使用说明书 · 从店铺登录到日常接待")
        title.setStyleSheet("font-size:18px;font-weight:600;color:#142235;")
        title.setWordWrap(True)
        root.addWidget(title)

        self.compact_directory = QComboBox()
        self.compact_directory.setAccessibleName("使用说明章节目录")
        self.compact_directory.setMinimumHeight(34)
        self.compact_directory.addItems([chapter[0] for chapter in _CHAPTERS])
        self.compact_directory.currentIndexChanged.connect(self._select_chapter)
        root.addWidget(self.compact_directory)

        body = QHBoxLayout()
        body.setSpacing(12)

        # 左栏目录
        nav_panel = QWidget()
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
            btn.clicked.connect(lambda _=False, idx=i: self._select_chapter(idx))
        nav_layout.addStretch(1)

        self.directory_scroll = QScrollArea()
        self.directory_scroll.setWidgetResizable(True)
        self.directory_scroll.setFixedWidth(210)
        self.directory_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.directory_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.directory_scroll.setAccessibleName("使用说明章节目录")
        self.directory_scroll.setWidget(nav_panel)
        body.addWidget(self.directory_scroll)

        # 右栏章节详情（滚动）
        scroll = self.chapter_scroll = ScrollArea()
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
            "添加店铺 → 完成平台登录 → 配置 AI 与兜底 → 核对商品知识和接待结果")
        flow_desc.setStyleSheet("color:#66758A;")
        flow_desc.setWordWrap(True)
        content_layout.addWidget(flow_desc)
        credit = CaptionLabel("部分章节参考 OneDesk 的说明结构，入口连接本客户端的功能。")
        credit.setStyleSheet("color:#66758A;")
        credit.setWordWrap(True)
        content_layout.addWidget(credit)

        # 逐章渲染
        for short, title, bread, desc, steps, done, note in _CHAPTERS:
            page = QWidget()
            page.setObjectName("manualChapterPage")
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(10)

            ch_title = StrongBodyLabel(title)
            ch_title.setStyleSheet("font-size:14px;font-weight:600;color:#142235;")
            ch_title.setWordWrap(True)
            page_layout.addWidget(ch_title)
            if bread:
                bread_label = CaptionLabel(bread)
                bread_label.setWordWrap(True)
                page_layout.addWidget(bread_label)
                actions = FlowLayout(needAni=False)
                actions.setContentsMargins(0, 0, 0, 0)
                actions.setHorizontalSpacing(8)
                actions.setVerticalSpacing(8)
                for label, route, section in _CHAPTER_LINKS.get(bread, ()):
                    button = PushButton(label)
                    button.setObjectName("manualBreadcrumbLink")
                    button.clicked.connect(lambda _=False, r=route, s=section: self.navigate_requested.emit(r, s))
                    actions.addWidget(button)
                page_layout.addLayout(actions)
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
        self._select_chapter(0)
        self._update_directory_layout()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_directory_layout()

    def _update_directory_layout(self):
        compact = self.width() < 640
        self.directory_scroll.setVisible(not compact)
        self.compact_directory.setVisible(compact)
        if not compact:
            self.directory_scroll.ensureWidgetVisible(self._nav_buttons[self._chapter_stack.currentIndex()])

    def _select_chapter(self, index):
        if not 0 <= index < len(self._nav_buttons):
            return
        if index != self._chapter_stack.currentIndex():
            self._chapter_stack.setCurrentIndex(index)
            self.chapter_scroll.verticalScrollBar().setValue(0)
        self._nav_buttons[index].setChecked(True)
        with QSignalBlocker(self.compact_directory):
            self.compact_directory.setCurrentIndex(index)
