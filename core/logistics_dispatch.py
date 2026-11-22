"""物流工单 P2 核心：群配置匹配 + 话术模板渲染。

对应 docs/logistics_ticket_design.md §2.2 / §2.3 / §3.4：

- 群配置 runtime/logistics_groups.json（用户可改，热生效——每次读取），
  缺省时无群可用，调用方按"请手动选择群"降级；
- 匹配优先级：快递公司字段 → match_express；单号前缀 → match_prefix；
  都失败返回 None；
- 话术模板 runtime/logistics_templates.json，缺省用设计稿默认模板；
  渲染时缺失槽位填【待补充】（tracking_no 等），绝不编造事实。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("LogisticsDispatch")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GROUPS_PATH = PROJECT_ROOT / "runtime" / "logistics_groups.json"
TEMPLATES_PATH = PROJECT_ROOT / "runtime" / "logistics_templates.json"

PLACEHOLDER = "【待补充】"

DEFAULT_TEMPLATES: Dict[str, str] = {
    "intercept": "【拦截】快递单号：{tracking_no}\n原因：买家申请拦截，请核实处理，谢谢！",
    "change_address": "【改地址】快递单号：{tracking_no}\n新地址：{new_address}\n麻烦帮忙改一下，谢谢！",
    "urge_dispatch": "【催派】快递单号：{tracking_no}\n买家着急，麻烦安排优先派送，谢谢！",
    "return": "【退回】快递单号：{tracking_no}\n原因：{reason}\n麻烦安排退回，谢谢！",
}


def load_groups(path: Path | str = GROUPS_PATH) -> List[Dict[str, Any]]:
    """读取群配置；文件缺失/损坏返回 []（工单面板降级为手动选群）。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        return [group for group in data if isinstance(group, dict) and group.get("name")]
    except FileNotFoundError:
        return []
    except Exception as exc:
        logger.warning(f"群配置读取失败（按无群处理）: {type(exc).__name__}: {exc}")
        return []


def match_group(groups: List[Dict[str, Any]], *, express_company: str = "",
                tracking_no: str = "") -> Optional[Dict[str, Any]]:
    """按快递公司名优先、单号前缀兜底匹配目标群。"""
    company = str(express_company or "").strip()
    number = str(tracking_no or "").strip()
    if company:
        for group in groups:
            for alias in group.get("match_express") or []:
                if alias and str(alias).lower() in company.lower():
                    return group
    if number:
        for group in groups:
            for prefix in group.get("match_prefix") or []:
                if prefix and number.startswith(str(prefix)):
                    return group
    return None


def load_templates(path: Path | str = TEMPLATES_PATH) -> Dict[str, str]:
    """读取话术模板；缺省返回设计稿默认模板（用户文件可覆盖单条）。"""
    templates = dict(DEFAULT_TEMPLATES)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key, value in data.items():
                if str(key).startswith("_"):
                    continue
                if isinstance(value, str) and value.strip():
                    templates[str(key)] = value
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.warning(f"话术模板读取失败（用默认模板）: {type(exc).__name__}: {exc}")
    return templates


def render_message(ticket_type: str, fields: Optional[Dict[str, Any]] = None, *,
                   templates: Optional[Dict[str, str]] = None) -> Optional[str]:
    """渲染群话术；未知类型或模板为空返回 None。

    缺失槽位一律填【待补充】——员工粘贴前自行补全，系统不编造单号/地址。
    """
    templates = templates if templates is not None else load_templates()
    template = templates.get(str(ticket_type))
    if not template:
        return None
    values = {key: ("" if value is None else str(value)) for key, value in (fields or {}).items()}
    message = template
    import re
    for slot in set(re.findall(r"\{(\w+)\}", template)):
        message = message.replace("{" + slot + "}", values.get(slot) or PLACEHOLDER)
    return message


def prepare_dispatch(ticket: Dict[str, Any], *, groups: Optional[List[Dict[str, Any]]] = None,
                     templates: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """为一张工单准备派单：目标群 + 群话术。

    返回 {group, group_name, message, matched_by}；无匹配群时 group=None，
    话术仍生成（员工手动选群后粘贴）。
    """
    groups = groups if groups is not None else load_groups()
    group = match_group(groups, express_company=ticket.get("express_company", ""),
                        tracking_no=ticket.get("tracking_no", ""))
    message = render_message(ticket.get("ticket_type", ""), {
        "tracking_no": ticket.get("tracking_no", ""),
        "new_address": (ticket.get("payload") or ""),
        "reason": ticket.get("reason_text", ""),
    }, templates=templates)
    return {
        "group": group,
        "group_name": (group or {}).get("name", ""),
        "search_keyword": (group or {}).get("search_keyword", ""),
        "matched_by": ("express" if group and group.get("match_express") and
                       str(ticket.get("express_company") or "") else
                       "prefix" if group else "none"),
        "message": message or "",
    }
