"""Spreadsheet view of saved reply strategies."""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.reception_reply_strategies import ReceptionReplyStrategyError


_SUMMARY_COLUMNS = (
    ("策略名称", 28), ("启用状态", 12), ("优先级", 12), ("平台", 15),
    ("官方店铺 ID", 25), ("匹配方式", 13), ("生效轮次", 13),
    ("触发词数", 12), ("排除词数", 12), ("限定商品数", 14),
    ("直接回复", 12), ("命中转人工", 13), ("回复内容", 64), ("规则编号", 36),
)
_DETAIL_SHEETS = (
    ("触发关键词", "keywords"), ("排除关键词", "excluded_keywords"), ("限定商品", "goods_ids"),
)
_PLATFORMS = {"all": "全部平台", "pinduoduo": "拼多多", "douyin": "抖音"}
_MATCH = {"contains": "包含", "whole": "整句", "regex": "正则"}
_TURN = {"any": "不限轮次", "first": "首问", "followup": "追问"}


def _summary_row(rule):
    return (
        rule["name"], "启用" if rule["enabled"] else "停用", rule["priority"],
        _PLATFORMS[rule["platform"]], rule["shop_id"], _MATCH[rule["match_mode"]],
        _TURN[rule["turn_scope"]], len(rule["keywords"]), len(rule["excluded_keywords"]),
        len(rule["goods_ids"]), "是" if rule["direct_reply"] else "否",
        "是" if rule["handoff"] else "否", rule["reply"], rule["id"],
    )


def _detail_rows(rules, field):
    for rule in rules:
        for position, value in enumerate(rule[field], start=1):
            yield rule["name"], rule["id"], position, value


def _append_sheet(book, name, columns, rows):
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheet = book.create_sheet(name)
    sheet.freeze_panes = "A2"
    header = []
    for index, (label, width) in enumerate(columns, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
        cell = WriteOnlyCell(sheet, value=label)
        cell.font = Font(bold=True, color="142235")
        cell.fill = PatternFill("solid", fgColor="E8F1FB")
        header.append(cell)
    sheet.append(header)

    text_alignment = Alignment(vertical="top", wrap_text=True)
    last_row = 1
    for row in rows:
        cells = []
        for value in row:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                # IDs and rule text must survive Excel's numeric and formula inference.
                cell.data_type = "s"
                cell.alignment = text_alignment
            cells.append(cell)
        sheet.append(cells)
        last_row += 1
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{last_row}"


def _safe_destination(destination, live_path):
    try:
        same_file = (destination.resolve() == live_path.resolve()
                     or (destination.exists() and live_path.exists() and destination.samefile(live_path)))
        directory = destination.is_dir()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ReceptionReplyStrategyError("无法核对 Excel 导出目标，请另选文件。") from exc
    if same_file or directory:
        raise ReceptionReplyStrategyError("导出不能覆盖正在使用的规则库或文件夹，请另选 Excel 文件。")


def export_strategy_workbook(store, path):
    """Read the saved rules once and publish a complete XLSX file atomically."""
    from openpyxl import Workbook

    destination = Path(path)
    live_path = Path(store.path)
    _safe_destination(destination, live_path)
    rules = store.list_rules()
    book = Workbook(write_only=True)
    temporary_path = None
    try:
        try:
            _append_sheet(book, "策略清单", _SUMMARY_COLUMNS, map(_summary_row, rules))
            for label, field in _DETAIL_SHEETS:
                columns = (("策略名称", 28), ("规则编号", 36), ("顺序", 11), (label, 48))
                _append_sheet(book, label, columns, _detail_rows(rules, field))
            with NamedTemporaryFile(mode="w+b", dir=destination.parent, prefix=".reply-rules-",
                                    suffix=".tmp", delete=False) as temporary:
                temporary_path = Path(temporary.name)
                book.save(temporary)
                temporary.flush()
                os.fsync(temporary.fileno())
        except Exception as exc:
            raise ReceptionReplyStrategyError("Excel 清单生成失败，请核对文件权限或选择 JSON 备份。") from exc
        _safe_destination(destination, live_path)
        try:
            os.replace(temporary_path, destination)
        except OSError as exc:
            raise ReceptionReplyStrategyError("Excel 导出结果未确认。") from exc
        return len(rules)
    finally:
        book.close()
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
