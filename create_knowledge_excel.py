# -*- coding: utf-8 -*-
"""生成商用交付的案例导入模板 docs/templates/案例导入模板.xlsx。

列顺序与 ui/Knowledge_ui._parse_excel 约定一致：
    0=一级分类(必填) 1=二级分类 2=话术标题 3=话术内容(必填)
"""
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

out_dir = Path(__file__).resolve().parent / "docs" / "templates"
out_dir.mkdir(parents=True, exist_ok=True)
path = out_dir / "案例导入模板.xlsx"

wb = Workbook()

# --- Sheet1: 模板与示例 ---
ws = wb.active
ws.title = "案例模板"
ws.append(["一级分类", "二级分类", "话术标题", "话术内容"])
rows = [
    ["售前", "尺码推荐", "尺码怎么选", "建议参考商品详情页的尺码表，报身高体重可以帮您推荐；接近边界建议拍大一码"],
    ["售前", "面料咨询", "面料是什么材质", "以商品详情页标注的材质为准，亲肤透气，具体手感可以参考买家评价"],
    ["售前", "优惠活动", "有优惠吗", "以商品页面展示的活动价为准，店铺暂无额外优惠券活动"],
    ["发货", "发货时效", "什么时候发货", "现货下单后按页面承诺时效发出，预售商品按商品页标注时间发货"],
    ["发货", "发货地", "从哪里发货", "发货地和默认快递以店铺后台设置为准，发货后订单页可查看物流信息"],
    ["物流", "物流查询", "物流怎么不动", "物流状态有时更新延迟，请耐心等待，我会帮您留意，超过时效可以帮您催促"],
    ["物流", "在途退款", "货在途中要退款", "在途订单建议先等待或到时拒收，等物流退回后再处理退款"],
    ["售后", "未发货退款", "未发货怎么退款", "未发货订单可以引导买家在订单页申请仅退款"],
    ["售后", "退货退款", "已签收怎么退货", "已签收订单可以引导买家申请退货退款，按平台售后流程提交"],
    ["售后", "运费规则", "退货运费谁承担", "运费由平台系统审核责任后判定，不要自行承诺商家承担运费"],
    ["售后", "人工兜底", "复杂售后怎么处理", "复杂售后、退款金额争议、投诉、平台介入等，转人工处理"],
]
for row in rows:
    ws.append(row)
for cell in ws[1]:
    cell.font = Font(bold=True)
widths = [14, 14, 20, 70]
for index, width in enumerate(widths, 1):
    ws.column_dimensions[chr(64 + index)].width = width
for row in ws.iter_rows(min_row=2):
    for cell in row:
        cell.alignment = Alignment(wrap_text=True, vertical="top")

# --- Sheet2: 填写说明 ---
guide = wb.create_sheet("填写说明")
guide_lines = [
    ["填写说明"],
    [""],
    ["1. 列顺序不可调整：一级分类(必填)、二级分类、话术标题、话术内容(必填)。"],
    ["2. 话术内容写客服应如何回复，不要写内部操作指令（如：查后台、问主管），"],
    ["   导入门禁会拦截含内部指导语的答案。"],
    ["3. 不要在话术里写具体日期或时段承诺（如：今天发出、3号前到）——内容会过期，"],
    ["   系统会按模板改写为通用口径。"],
    ["4. 发货地/快递/发货时效不要写在本表，请在软件的基础设置中填写，"],
    ["   基础规则会自动引用，改配置即全店生效。"],
    ["5. 同店内标题+内容完全相同的行会被跳过（防重复）。"],
    ["6. 导入后在知识库页面核对，之后系统会从真实聊天中自动学习新问答。"],
    [""],
    ["敏感信息提醒：示例中的退货地址、联系电话请替换为自己的真实信息后再使用。"],
]
for line in guide_lines:
    guide.append(line)
guide.column_dimensions["A"].width = 100
guide["A1"].font = Font(bold=True, size=13)

wb.save(path)
print("saved", path, f"{len(rows)} rows")