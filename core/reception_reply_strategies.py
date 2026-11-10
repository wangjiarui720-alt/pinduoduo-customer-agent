"""Local native-reception reply rules; no browser, network, or send actions."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path


DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "reception_reply_strategies.json"
PLATFORMS = {"all", "pinduoduo", "douyin"}
# How a keyword is compared against the buyer's message. "contains" is the
# historical behavior and stays the default so saved rules keep matching.
MATCH_MODES = ("contains", "regex", "whole")
# Which conversation turn a rule may fire on. "first" is the buyer's opening
# message; "followup" requires a previous buyer message in the same snapshot.
TURN_SCOPES = ("any", "first", "followup")
_LOCK = threading.RLock()
_FIELDS = {"id", "name", "enabled", "platform", "shop_id", "keywords", "excluded_keywords",
           "priority", "reply", "direct_reply", "goods_ids",
           "match_mode", "turn_scope", "handoff"}
# Rules saved before match_mode/turn_scope/handoff existed. They are read with
# the historical defaults instead of being rejected as an incomplete record.
_LEGACY_FIELDS = _FIELDS - {"match_mode", "turn_scope", "handoff"}
EXCHANGE_FORMAT = "native-reception-reply-rules"
MAX_EXCHANGE_BYTES = 64 * 1024 * 1024
_EXCHANGE_FIELDS = _FIELDS - {"enabled"}
_PUNCTUATION = "[\u3002\uff0c\uff01\uff1f\u3001\uff1b\uff1a,.;:!?\\s]+"


class ReceptionReplyStrategyError(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReceptionReplyStrategyError("回复规则文件含重复字段，请保留原文件后修复")
        result[key] = value
    return result


def _text(value, label, limit, *, empty=False):
    if not isinstance(value, str):
        raise ReceptionReplyStrategyError(f"{label}必须是文本")
    value = value.strip()
    if (not value and not empty) or len(value) > limit or "\x00" in value:
        raise ReceptionReplyStrategyError(f"{label}为空或超过长度限制（{limit}字）")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ReceptionReplyStrategyError(f"{label}包含无效Unicode文本") from None
    return value


def official_id_present(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()
            and value.casefold() not in {"0", "-1", "unknown", "none", "null"}
            and not value.startswith("shop_")
            and not any(char.isspace() or ord(char) < 32 for char in value))


def _terms(value, label, *, required=False, identifiers=False):
    if not isinstance(value, list) or len(value) > 100:
        raise ReceptionReplyStrategyError(f"{label}必须是最多100项的列表")
    result = []
    for item in value:
        item = _text(item, label, 256 if identifiers else 200)
        if identifiers and not official_id_present(item):
            raise ReceptionReplyStrategyError(f"{label}包含无效官方ID")
        if item not in result:
            result.append(item)
    if required and not result:
        raise ReceptionReplyStrategyError("至少填写一个触发关键词")
    return result


def validate_rule(rule, *, stored=False):
    if not isinstance(rule, Mapping) or set(rule) - _FIELDS:
        raise ReceptionReplyStrategyError("回复规则字段格式错误")
    if stored and set(rule) != _FIELDS and set(rule) != _LEGACY_FIELDS:
        raise ReceptionReplyStrategyError("已存回复规则字段不完整，请保留原文件后修复")
    result = dict(rule)
    result.setdefault("id", uuid.uuid4().hex)
    result.setdefault("enabled", False)
    result.setdefault("platform", "all")
    result.setdefault("shop_id", "")
    result.setdefault("excluded_keywords", [])
    result.setdefault("priority", 0)
    result.setdefault("direct_reply", False)
    result.setdefault("goods_ids", [])
    result.setdefault("match_mode", "contains")
    result.setdefault("turn_scope", "any")
    result.setdefault("handoff", False)
    try:
        if not isinstance(result["id"], str) or uuid.UUID(result["id"]).hex != result["id"]:
            raise ValueError()
    except (ValueError, AttributeError):
        raise ReceptionReplyStrategyError("规则ID必须是规范UUID") from None
    result["name"] = _text(result.get("name"), "规则名称", 80)
    result["reply"] = _text(result.get("reply"), "回复内容", 2000)
    for field in ("enabled", "direct_reply", "handoff"):
        if type(result[field]) is not bool:
            raise ReceptionReplyStrategyError("启用、直接回复和转人工开关必须是布尔值")
    if not isinstance(result["match_mode"], str) or result["match_mode"] not in MATCH_MODES:
        raise ReceptionReplyStrategyError("关键词匹配方式不受支持")
    if not isinstance(result["turn_scope"], str) or result["turn_scope"] not in TURN_SCOPES:
        raise ReceptionReplyStrategyError("生效轮次不受支持")
    if not isinstance(result["platform"], str) or result["platform"] not in PLATFORMS:
        raise ReceptionReplyStrategyError("规则平台不受支持")
    result["shop_id"] = _text(result["shop_id"], "官方店铺ID", 256, empty=True)
    if result["shop_id"] and (not official_id_present(result["shop_id"]) or result["platform"] == "all"):
        raise ReceptionReplyStrategyError("指定官方店铺时必须指定其平台")
    if type(result["priority"]) is not int or not -1_000_000 <= result["priority"] <= 1_000_000:
        raise ReceptionReplyStrategyError("优先级必须是-1000000到1000000的整数")
    result["keywords"] = _terms(result.get("keywords"), "触发关键词", required=True)
    result["excluded_keywords"] = _terms(result["excluded_keywords"], "排除关键词")
    result["goods_ids"] = _terms(result["goods_ids"], "官方商品ID", identifiers=True)
    if result["match_mode"] == "regex" and not compile_keywords(result["keywords"]):
        raise ReceptionReplyStrategyError("触发关键词不是可用的正则表达式")
    return result


def compile_keywords(keywords):
    """Compile regex keywords once. Invalid patterns make the rule unusable.

    A rule that cannot be compiled must never silently match nothing: returning
    None lets the resolver skip it, so a typo cannot disable a handoff rule
    while appearing to be enabled.
    """
    compiled = []
    for pattern in keywords:
        try:
            compiled.append(re.compile(pattern))
        except (re.error, RecursionError, ValueError, OverflowError, TypeError):
            return None
    return compiled


def _normalized_segments(text):
    """Split buyer text into punctuation-delimited, case-folded segments."""
    return [segment for segment in re.split(_PUNCTUATION, text.casefold()) if segment]


def keyword_hits(text, keyword, mode):
    """Return True when one keyword matches the buyer text under ``mode``."""
    if mode == "regex":
        try:
            return re.search(keyword, text) is not None
        except (re.error, RecursionError, ValueError, OverflowError, TypeError):
            return False
    if mode == "whole":
        # A whole-message match also accepts one complete sentence inside a
        # longer message, so "什么时候发货？" matches a rule for "什么时候发货".
        target = re.sub(_PUNCTUATION, "", keyword.casefold())
        return bool(target) and target in _normalized_segments(text)
    return keyword.casefold() in text


def _atomic_json_write(path, payload):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except (OSError, UnicodeError) as exc:
        raise ReceptionReplyStrategyError("回复规则保存失败，未确认写入；请检查文件权限或磁盘") from exc
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _read_exchange(path):
    try:
        with Path(path).open("rb") as handle:
            content = handle.read(MAX_EXCHANGE_BYTES + 1)
        if len(content) > MAX_EXCHANGE_BYTES:
            raise ReceptionReplyStrategyError("导入文件超过64MB，整批未导入")
        payload = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except ReceptionReplyStrategyError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise ReceptionReplyStrategyError("导入文件不是可读取的UTF-8 JSON，整批未导入") from exc
    if (not isinstance(payload, dict) or set(payload) != {"format", "schema_version", "rules"}
            or payload["format"] != EXCHANGE_FORMAT or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1 or not isinstance(payload["rules"], list)
            or not 1 <= len(payload["rules"]) <= 10000):
        raise ReceptionReplyStrategyError("请选择本页导出的v1规则JSON（1至10000条），整批未导入")
    legacy_exchange = _LEGACY_FIELDS - {"enabled"}
    rules = []
    for rule in payload["rules"]:
        if not isinstance(rule, dict) or (set(rule) != _EXCHANGE_FIELDS
                                          and set(rule) != legacy_exchange):
            raise ReceptionReplyStrategyError("导入规则字段不完整或含额外字段；格式不含enabled、账号或凭据")
        rules.append(validate_rule({**rule, "enabled": False}, stored=True))
    if len({rule["id"] for rule in rules}) != len(rules):
        raise ReceptionReplyStrategyError("导入文件内UUID重复，整批未导入；请为新增规则使用不同UUID")
    return rules


# Merchant-facing tabular import, aligned with OneDesk's reply-strategy
# template UX. The 8-column layout adds 平台 because rules here scope by
# official platform shop IDs (OneDesk uses client-local IDs and needs no
# platform column). The exact 7-column OneDesk CSV is still accepted: rows
# with a 店铺ID but no way to know the platform are rejected with a hint
# instead of being guessed.
ONEDESK_HEADERS = ("策略名称", "是否启用", "匹配条件", "回复内容", "店铺ID", "商品ID", "直接回复")
TABULAR_HEADERS = ("策略名称", "是否启用", "匹配条件", "回复内容", "平台", "店铺ID", "商品ID", "直接回复")
_PLATFORM_ALIASES = {"拼多多": "pinduoduo", "抖音": "douyin", "全部": "all"}
_BOOL_ALIASES = {"true": True, "false": False, "是": True, "否": False,
                 "启用": True, "停用": False, "直接回复": True, "润色": False}
_TABULAR_COMMENT = "#"


def _tabular_cell(value, row_number, column):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, str):
        value = str(value)
    if "\x00" in value:
        raise ReceptionReplyStrategyError(f"第{row_number}行「{column}」包含无效字符，整批未导入")
    return value.strip()


def _tabular_bool(value, row_number, column, default):
    if value == "":
        return default
    parsed = _BOOL_ALIASES.get(value.casefold()) or _BOOL_ALIASES.get(value)
    if parsed is None:
        raise ReceptionReplyStrategyError(
            f"第{row_number}行「{column}」只能是 true/false（或 是/否），整批未导入")
    return parsed


def parse_tabular_rules(rows):
    """Parse merchant table rows into validated rules. All-or-nothing.

    Accepts the 8-column template (with 平台) or OneDesk's 7-column CSV.
    Comment lines (leading #) and blank rows are skipped; the header row is
    required. Names are never used to overwrite or dedupe: like OneDesk,
    importing appends new rules every time.
    """
    materialized = [list(row) if isinstance(row, (list, tuple)) else row for row in rows]
    rows = []
    for index, row in enumerate(materialized):
        cells = [_tabular_cell(cell, index + 1, "?") for cell in row]
        if cells and cells[0].startswith(_TABULAR_COMMENT):
            continue
        if not any(cell for cell in cells):
            continue
        rows.append((index + 1, cells))
    if not rows:
        raise ReceptionReplyStrategyError("表格没有可导入的内容行，整批未导入")
    header_number, header = rows[0]
    if tuple(header[:8]) == TABULAR_HEADERS:
        platform_column = 4
        width = 8
    elif tuple(header[:7]) == ONEDESK_HEADERS:
        platform_column = None
        width = 7
    else:
        raise ReceptionReplyStrategyError(
            "表头不符合模板（应为「策略名称/是否启用/匹配条件/回复内容/平台/店铺ID/商品ID/直接回复」），整批未导入")
    parsed = []
    for row_number, cells in rows[1:]:
        def cell(column):
            return cells[column] if column < len(cells) else ""
        name = cell(0)
        if not name:
            raise ReceptionReplyStrategyError(f"第{row_number}行缺少策略名称，整批未导入")
        keywords = cell(2).split()
        if not keywords:
            raise ReceptionReplyStrategyError(
                f"第{row_number}行「{name}」缺少匹配条件，整批未导入")
        reply = cell(3)
        if not reply:
            raise ReceptionReplyStrategyError(
                f"第{row_number}行「{name}」缺少回复内容，整批未导入")
        if platform_column is not None:
            platform = cell(platform_column)
            platform = _PLATFORM_ALIASES.get(platform, platform.casefold() if platform else "")
            if platform and platform not in PLATFORMS:
                raise ReceptionReplyStrategyError(
                    f"第{row_number}行「{name}」平台只能是 all/pinduoduo/douyin（或 拼多多/抖音/全部），整批未导入")
        else:
            platform = ""
        shop_ids = cell(platform_column + 1 if platform_column is not None else 4).split()
        goods_ids = cell(platform_column + 2 if platform_column is not None else 5).split()
        if goods_ids and not shop_ids:
            raise ReceptionReplyStrategyError(
                f"第{row_number}行「{name}」限定了商品但未填店铺ID，整批未导入")
        if len(shop_ids) > 1 or (shop_ids and not platform):
            # Multi-shop rows explode into one rule per shop; a single shop
            # still needs its platform, which only the 平台 column provides.
            if platform_column is None and shop_ids:
                raise ReceptionReplyStrategyError(
                    f"第{row_number}行「{name}」填写了店铺ID，但 OneDesk 7 列模板不含平台列；请改用带「平台」列的模板，整批未导入")
        direct = _tabular_bool(cell(width - 1), row_number, "直接回复", default=False)
        enabled = _tabular_bool(cell(1), row_number, "是否启用", default=False)
        shop_targets = shop_ids if shop_ids else [""]
        for shop_id in shop_targets:
            parsed.append(validate_rule({
                "name": name[:80],
                "enabled": enabled,
                "platform": platform or "all",
                "shop_id": shop_id,
                "keywords": keywords,
                "reply": reply,
                "direct_reply": direct,
                "goods_ids": goods_ids,
            }))
    if not parsed:
        raise ReceptionReplyStrategyError("表格没有可导入的策略行，整批未导入")
    return parsed


def read_tabular_rows(path):
    """Read CSV (UTF-8/BOM) or XLSX into cell grids. XLSX reads cells as text
    so long numeric IDs survive Excel's float display."""
    source = Path(path)
    suffix = source.suffix.casefold()
    if suffix == ".csv":
        try:
            import csv as _csv
            with source.open("r", encoding="utf-8-sig", newline="") as handle:
                return [list(row) for row in _csv.reader(handle)]
        except OSError as exc:
            raise ReceptionReplyStrategyError("无法读取CSV文件，整批未导入") from exc
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise ReceptionReplyStrategyError("本机缺少 openpyxl，无法导入Excel模板") from exc
        try:
            workbook = load_workbook(source, data_only=True, read_only=True)
        except Exception as exc:
            raise ReceptionReplyStrategyError("无法读取Excel文件，整批未导入") from exc
        try:
            sheet = workbook.worksheets[0]
            return [[cell for cell in row] for row in sheet.iter_rows(values_only=True)]
        finally:
            workbook.close()
    raise ReceptionReplyStrategyError("仅支持 .csv / .xlsx 模板文件，整批未导入")


# The shipped merchant template content: one strategy sheet (header + disabled
# examples) and a how-to sheet. Living next to the parser keeps header order,
# examples and import validation in a single source of truth.
TABULAR_TEMPLATE_EXAMPLES = (
    ("示例_问候接待", "false", "你好 您好 在吗", "您好，请问您想了解哪款商品？", "全部", "", "", "false"),
    ("示例_物流咨询", "false", "物流 快递到哪", "您好，麻烦提供订单编号，我帮您核实物流进度。", "拼多多", "348438542", "", "false"),
    ("示例_商品尺码", "false", "尺码 多大码 穿多大", "120斤左右建议拍L码，具体可以看详情页尺码表哦。", "拼多多", "348438542", "958097618843", "true"),
)
TEMPLATE_NOTES = (
    ("回复策略批量导入填写说明", ""),
    ("", ""),
    ("1. 导入方式", "策略管理页选择本文件导入；也支持同格式的 CSV 文件（UTF-8）。"),
    ("2. 表头", "必须保留第一行的 8 个表头和列顺序；以 # 开头的说明行不会导入。"),
    ("3. 是否启用", "true 启用、false 停用（也可填 是/否）；留空按停用处理。策略启用且店铺开启自动回复后才生效。"),
    ("4. 匹配条件", "买家消息包含其中任意一个关键词即命中；多个关键词用空格分隔。正则/整词匹配与排除关键词请在软件内编辑。"),
    ("5. 回复内容", "命中后使用的话术，最长 2000 字。"),
    ("6. 平台", "全部 / 拼多多 / 抖音（也可填 all / pinduoduo / douyin）；留空=全部平台。"),
    ("7. 店铺ID", "填写官方店铺ID（平台店铺ID，不是本地编号），必须与平台列匹配。多个店铺ID以空格分隔，导入时会自动拆成多条策略。留空=不限定店铺，需在软件内手动绑定。"),
    ("8. 商品ID", "留空=不限定商品；填写商品ID（可含数字、字母、下划线或短横线，不要用链接或科学计数法）时必须同时填写唯一的所属店铺ID。多个商品ID以空格分隔。"),
    ("9. 直接回复", "true=命中后直接发送回复内容；false 或留空=回复内容仅作为参考话术，由 AI 结合买家问题润色后发送。"),
    ("10. 导入规则", "仅新增不覆盖：同名策略不会覆盖已有策略，重复导入会重复新增。任何一行校验失败整批不导入。单库最多 10000 条。"),
    ("11. 查看店铺ID", "在店铺管理的店铺名称下方复制官方店铺ID。"),
)


def write_template_xlsx(path):
    """Generate the merchant Excel template with an exclusive-create guarantee.

    Never overwrites an existing file. The workbook is built in a unique
    temporary file first, so a failure either leaves no target at all or is
    reported as uncertain (the caller must fail visibly, not retry blindly).
    """
    target = Path(path)
    temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Alignment, Font, PatternFill
            from openpyxl.utils import get_column_letter
        except ImportError as exc:
            raise ReceptionReplyStrategyError("本机缺少 openpyxl，无法生成Excel模板") from exc
        try:
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "回复策略"
            header_fill = PatternFill("solid", fgColor="E8F0FE")
            for col, title in enumerate(TABULAR_HEADERS, start=1):
                cell = sheet.cell(row=1, column=col, value=title)
                cell.font = Font(bold=True)
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center")
                sheet.column_dimensions[get_column_letter(col)].width = 16
            for row, values in enumerate(TABULAR_TEMPLATE_EXAMPLES, start=2):
                for col, value in enumerate(values, start=1):
                    sheet.cell(row=row, column=col, value=value)
            sheet.freeze_panes = "A2"
            notes = workbook.create_sheet("填写说明")
            notes.column_dimensions["A"].width = 18
            notes.column_dimensions["B"].width = 100
            for row, (key, text) in enumerate(TEMPLATE_NOTES, start=1):
                left = notes.cell(row=row, column=1, value=key)
                right = notes.cell(row=row, column=2, value=text)
                if row == 1:
                    left.font = Font(bold=True, size=13)
                left.alignment = Alignment(vertical="top")
                right.alignment = Alignment(vertical="top", wrap_text=True)
            workbook.save(temporary)
            workbook.close()
        except ReceptionReplyStrategyError:
            raise
        except Exception as exc:
            raise ReceptionReplyStrategyError("Excel 模板生成失败，未写入目标文件；请重试。") from exc
        try:
            handle = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(handle)
        except FileExistsError:
            raise ReceptionReplyStrategyError("模板目标文件已存在，未覆盖；请选择新的文件名。") from None
        except OSError as exc:
            raise ReceptionReplyStrategyError("无法创建模板文件，请检查路径与权限后重试。") from exc
        try:
            os.replace(temporary, target)
        except OSError as exc:
            # The empty target may exist now; treat the result as uncertain.
            raise ReceptionReplyStrategyError(
                "模板写入结果待核验，目标文件可能已创建但为空；请检查所选文件。") from exc
        return target
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


class ReceptionReplyStrategyStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH

    def _read(self):
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        except ReceptionReplyStrategyError:
            raise
        except (OSError, UnicodeError, ValueError, RecursionError) as exc:
            raise ReceptionReplyStrategyError("回复规则读取失败，请保留原文件并检查") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "rules"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or not isinstance(payload["rules"], list) or len(payload["rules"]) > 10000):
            raise ReceptionReplyStrategyError("回复规则文件版本或格式不受支持，请保留原文件")
        rules = [validate_rule(rule, stored=True) for rule in payload["rules"]]
        if len({rule["id"] for rule in rules}) != len(rules):
            raise ReceptionReplyStrategyError("回复规则ID重复，请保留原文件后修复")
        return rules

    def list_rules(self):
        with _LOCK:
            return copy.deepcopy(self._read())

    load = list_rules

    def _write(self, rules):
        _atomic_json_write(self.path, {"schema_version": 1, "rules": rules})

    def export_rules(self, path):
        """Export all persisted rules and scopes, without activation or host data."""
        destination = Path(path)
        if destination.resolve() == self.path.resolve():
            raise ReceptionReplyStrategyError("导出文件不能覆盖正在使用的本地规则库，请另选JSON文件")
        with _LOCK:
            rules = [{key: value for key, value in rule.items() if key in _EXCHANGE_FIELDS}
                     for rule in self._read()]
            payload = {"format": EXCHANGE_FORMAT, "schema_version": 1, "rules": rules}
            if len(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")) > MAX_EXCHANGE_BYTES:
                raise ReceptionReplyStrategyError("导出内容超过64MB，未修改目标文件")
            _atomic_json_write(destination, payload)
        return len(rules)

    def import_rules(self, path):
        """Validate the whole batch, reject UUID collisions, then append disabled."""
        incoming = _read_exchange(path)
        with _LOCK:
            existing = self._read()
            ids = {rule["id"] for rule in existing}
            if any(rule["id"] in ids for rule in incoming):
                raise ReceptionReplyStrategyError("UUID与现有规则冲突，整批未导入；不会覆盖，请为新增规则使用不同UUID")
            if len(existing) + len(incoming) > 10000:
                raise ReceptionReplyStrategyError("导入后规则数量超过10000条，整批未导入")
            self._write(existing + incoming)
        return copy.deepcopy(incoming)

    def import_tabular(self, path):
        """Merchant CSV/XLSX import, OneDesk-template style: whole-batch
        validation, append-only (names never overwrite existing rules), new
        rules keep the enabled flag from the sheet."""
        incoming = parse_tabular_rules(read_tabular_rows(path))
        with _LOCK:
            existing = self._read()
            if len(existing) + len(incoming) > 10000:
                raise ReceptionReplyStrategyError("导入后规则数量超过10000条，整批未导入")
            self._write(existing + incoming)
        return copy.deepcopy(incoming)

    def save_rule(self, rule):
        validated = validate_rule(rule)
        with _LOCK:
            rules = self._read()  # Never replace a corrupt file with an empty list.
            for index, existing in enumerate(rules):
                if existing["id"] == validated["id"]:
                    rules[index] = validated
                    break
            else:
                if len(rules) >= 10000:
                    raise ReceptionReplyStrategyError("规则数量已达上限")
                rules.append(validated)
            self._write(rules)
        return copy.deepcopy(validated)

    def delete_rule(self, rule_id):
        with _LOCK:
            rules = self._read()
            remaining = [rule for rule in rules if rule["id"] != rule_id]
            if len(remaining) == len(rules):
                raise ReceptionReplyStrategyError("规则不存在，请刷新后重试")
            self._write(remaining)

    def set_enabled(self, rule_id, enabled):
        if type(enabled) is not bool:
            raise ReceptionReplyStrategyError("启用状态必须是布尔值")
        with _LOCK:
            for rule in self._read():
                if rule["id"] == rule_id:
                    rule["enabled"] = enabled
                    return self.save_rule(rule)
        raise ReceptionReplyStrategyError("规则不存在，请刷新后重试")


def buyer_turn_count(snapshot):
    """Count buyer messages already present in the snapshot's own history.

    An empty history is not proof of a first question: the current page readers
    do not always carry prior turns. Callers must treat 0 as "unknown, at least
    no earlier buyer message is visible" rather than a proven opening message.
    """
    history = getattr(snapshot, "history", None)
    if not isinstance(history, (list, tuple)):
        return 0
    count = 0
    for item in history:
        if isinstance(item, Mapping) and item.get("role") == "user":
            content = item.get("content")
            if isinstance(content, str) and content.strip():
                count += 1
    return count


class ReceptionReplyStrategyResolver:
    def __init__(self, store=None):
        self.store = store if store is not None else ReceptionReplyStrategyStore()

    def resolve(self, job):
        snapshot = getattr(job, "snapshot", None)
        if (snapshot is None or getattr(snapshot, "identity_verified", False) is not True
                or getattr(snapshot, "platform", None) not in {"pinduoduo", "douyin"}
                or not official_id_present(getattr(snapshot, "shop_id", None))):
            return None
        text = getattr(snapshot, "source_text", None)
        if not isinstance(text, str) or not text.strip():
            return None
        text = text.casefold()
        turns = buyer_turn_count(snapshot)
        for rule in sorted(self.store.list_rules(), key=lambda item: (-item["priority"], item["id"])):
            if not rule["enabled"] or rule["platform"] not in {"all", snapshot.platform}:
                continue
            if rule["shop_id"] and rule["shop_id"] != snapshot.shop_id:
                continue
            if rule["goods_ids"]:
                goods_id = getattr(snapshot, "goods_id", "")
                if not official_id_present(goods_id) or goods_id not in rule["goods_ids"]:
                    continue
            scope = rule.get("turn_scope", "any")
            if scope == "first" and turns > 0:
                continue
            # Without a visible earlier buyer message, "followup" cannot be
            # established; do not let it fire on an unproven later turn.
            if scope == "followup" and turns < 1:
                continue
            mode = rule.get("match_mode", "contains")
            if mode == "regex" and compile_keywords(rule["keywords"]) is None:
                continue
            if (not any(keyword_hits(text, word, mode) for word in rule["keywords"])
                    or any(word.casefold() in text for word in rule["excluded_keywords"])):
                continue
            key = "direct_reply" if rule["direct_reply"] else "reference_reply"
            return {"matched": True, "rule_id": rule["id"], "rule_name": rule["name"],
                    "match_mode": mode, "handoff": rule.get("handoff") is True, key: rule["reply"]}
        return None

    __call__ = resolve
