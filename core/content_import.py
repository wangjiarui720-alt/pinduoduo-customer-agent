# -*- coding: utf-8 -*-
"""文件导入与内容提取（三模块精简版 · 模块二）。

把用户导入的聊天记录导出文件或任意文本文件整理成「AI 可即时接管」的
形式：逐条提取问答对 → 过与自动学习同源的六重质量门禁 → 走既有
``KnowledgeService.batch_import_customer_service`` 入库（该接口内置买家
单号掩码与同店去重）。入库后的案例由检索链直接注入回复，无需二次加工。

支持的输入：
- 聊天记录导出：``买家：…`` / ``客服：…``（兼容 客户/顾客/用户/商家/
  卖家/店主/我 等别名，全角半角冒号、方括号前缀均可）
- 问答脚本：``Q：…`` / ``A：…``、``问：…`` / ``答：…``
- CSV/TSV：两列即「问,答」；有表头行时自动识别跳过

零新增依赖：解析与门禁都在本模块完成，入库复用既有知识服务。
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple

from core.customer_query import (
    is_learnable_answer,
    is_learnable_question,
    is_topic_matched,
)

# 单文件与单次导入上限：防止整段日志把库撑爆、界面卡死。
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAIRS = 2000
# 问句标题长度与自动学习保持一致（聊天学习同样截 120）。
MAX_TITLE_CHARS = 120

_BUYER_ALIASES = ("买家", "客户", "顾客", "用户", "对方")
_SELLER_ALIASES = ("客服", "商家", "卖家", "店主", "我")
_ROLE_ALIASES = {alias: "buyer" for alias in _BUYER_ALIASES}
_ROLE_ALIASES.update({alias: "seller" for alias in _SELLER_ALIASES})

_ROLE_LINE_RE = re.compile(
    r"^\s*[\[\(（【]?\s*(" + "|".join(_ROLE_ALIASES) + r")\s*[\]\)）】]?\s*[:：]\s*(.*)$")
_QA_LINE_RE = re.compile(r"^\s*[\*\-\s]*([QqAa]|问|答)\s*[:：]\s*(.*)$")
_HEADER_WORDS = {"title", "content", "question", "answer", "问题", "答案",
                 "话术标题", "话术内容", "问", "答"}

# 场景标签：检索排序按「售前/售中/售后」主场景加权（缺场景标签的行会被
# 场景惩罚扣分导致检索不到），导入内容必须带场景标签才可被 AI 命中。
_AFTERSALE_HINT_RE = re.compile(
    r"退|换|售后|退款|退货|质量|破损|色差|少发|发错|漏发|赔偿|补偿|投诉|差评|维修")
_INSALE_HINT_RE = re.compile(
    r"发货|物流|快递|运费|订单|签收|派送|打包|催单|发什么|几时发|多久发")


def scene_label(question: str, answer: str) -> str:
    """按问答文本推断场景（售后 > 售中 > 售前，与检索场景口径一致）。"""
    text = f"{question} {answer}"
    if _AFTERSALE_HINT_RE.search(text):
        return "售后"
    if _INSALE_HINT_RE.search(text):
        return "售中"
    return "售前"


__all__ = [
    "ImportReport",
    "ParsedFile",
    "extract_pairs_from_csv",
    "extract_pairs_from_text",
    "import_file",
    "read_text_file",
    "scene_label",
]


@dataclass
class ParsedFile:
    """一次解析的中间结果。"""

    source: str
    pairs: List[dict] = field(default_factory=list)
    # 被门禁拦截的计数：question/answer/topic/format
    rejected: dict = field(default_factory=dict)
    dialogue: bool = True

    def reject(self, reason: str) -> None:
        self.rejected[reason] = self.rejected.get(reason, 0) + 1


@dataclass
class ImportReport:
    """一次导入的可展示结果。"""

    source: str
    parsed_pairs: int = 0
    rejected: dict = field(default_factory=dict)
    success: int = 0
    skipped: int = 0

    @property
    def rejected_total(self) -> int:
        return sum(self.rejected.values())

    def summary(self) -> str:
        parts = [f"解析出 {self.parsed_pairs} 组问答",
                 f"写入 {self.success} 条",
                 f"重复跳过 {self.skipped} 条"]
        if self.rejected_total:
            detail = "、".join(f"{k} {v}" for k, v in sorted(self.rejected.items()))
            parts.append(f"质量拦截 {self.rejected_total} 条（{detail}）")
        return "；".join(parts) + "。"


def read_text_file(path: str | Path) -> str:
    """按常见中文导出编码依次尝试解码（UTF-8 BOM / UTF-8 / GBK / UTF-16）。"""
    path = Path(path)
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ValueError(f"文件过大（{size / 1024 / 1024:.1f} MB），上限 10 MB")
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文件编码，请另存为 UTF-8 或 GBK 后重试")


def _trim(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _append_pair(parsed: ParsedFile, question: str, answer: str) -> None:
    question, answer = _trim(question), str(answer or "").strip()
    if not question or not answer:
        parsed.reject("format")
        return
    if len(parsed.pairs) >= MAX_PAIRS:
        return
    # 聊天记录的问句是买家原话，按学习口径过滤无信息量/承接型问句；
    # CSV/脚本的标题可能是名词短语（"发货时间说明"），不做问句侧门禁。
    if parsed.dialogue and not is_learnable_question(question):
        parsed.reject("question")
        return
    if not is_learnable_answer(answer):
        parsed.reject("answer")
        return
    if parsed.dialogue and not is_topic_matched(question, answer):
        parsed.reject("topic")
        return
    parsed.pairs.append({
        "title": question[:MAX_TITLE_CHARS],
        "content": answer,
        "tags": f"{scene_label(question, answer)},内容导入",
    })


def extract_pairs_from_text(text: str, source: str = "") -> ParsedFile:
    """从聊天记录/问答脚本纯文本里提取问答对。

    识别 ``买家：/客服：`` 角色行（连续同角色行合并成一句）与
    ``Q：/A：``、``问：/答：`` 问答行；两者混排时按出现顺序配对。
    """
    parsed = ParsedFile(source=source or "文本")
    pending_question: List[str] = []
    pending_answer: List[str] = []
    mode: Optional[str] = None  # buyer / seller
    saw_role = False

    def flush() -> None:
        nonlocal pending_question, pending_answer, mode
        if pending_question and pending_answer:
            _append_pair(parsed, " ".join(pending_question), "\n".join(pending_answer))
        pending_question, pending_answer = [], []
        mode = None

    def extend_last_answer(line: str) -> bool:
        """同一轮客服的补充话术并入上一组回答（避免被格式拦截）。"""
        if not parsed.pairs:
            return False
        parsed.pairs[-1]["content"] += "\n" + line
        return True

    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        role_match = _ROLE_LINE_RE.match(line)
        qa_match = None if role_match else _QA_LINE_RE.match(line)
        if role_match:
            saw_role = True
            role = _ROLE_ALIASES[role_match.group(1)]
            content = role_match.group(2).strip()
            if role == "buyer":
                if pending_question and pending_answer:
                    flush()
                if content:
                    pending_question.append(content)
                mode = "buyer"
            else:
                if content and (pending_question or pending_answer):
                    pending_answer.append(content)
                if pending_question and pending_answer:
                    flush()
                elif content and not extend_last_answer(content):
                    # 没有对应问句的客服话术无法成对，按格式拦截计数。
                    parsed.reject("format")
                mode = "seller"
            continue
        if qa_match:
            kind = "buyer" if qa_match.group(1) in ("Q", "q", "问") else "seller"
            content = qa_match.group(2).strip()
            if kind == "buyer":
                if pending_question and pending_answer:
                    flush()
                if content:
                    pending_question.append(content)
            else:
                if content:
                    pending_answer.append(content)
                if pending_question and pending_answer:
                    flush()
            continue
        # 无角色前缀的续行：并入当前角色缓冲。
        if mode == "buyer" and pending_question:
            pending_question.append(line)
        elif mode == "seller" and pending_answer:
            pending_answer.append(line)
    if pending_question and pending_answer:
        _append_pair(parsed, " ".join(pending_question), "\n".join(pending_answer))
    if not saw_role and not parsed.pairs:
        # 没有角色行、没有问答行、也没解析出内容：整体按「问题|答案」脚本再试。
        parsed.dialogue = False
        for line in str(text or "").splitlines():
            if "|" in line:
                question, _, answer = line.partition("|")
                _append_pair(parsed, question, answer)
    return parsed


def extract_pairs_from_csv(text: str, source: str = "", delimiter: str = ",") -> ParsedFile:
    """CSV/TSV：两列即「问,答」，首行是表头时自动跳过。"""
    parsed = ParsedFile(source=source or "表格", dialogue=False)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    first = True
    for row in reader:
        if not any(str(cell).strip() for cell in row):
            continue
        if len(row) < 2:
            parsed.reject("format")
            continue
        question, answer = row[0], row[1]
        if first:
            first = False
            if _trim(question).lower() in _HEADER_WORDS and _trim(answer).lower() in _HEADER_WORDS:
                continue
        _append_pair(parsed, question, answer)
    return parsed


def _parse_file(path: str | Path) -> ParsedFile:
    path = Path(path)
    text = read_text_file(path)
    if path.suffix.lower() in (".csv", ".tsv"):
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
        return extract_pairs_from_csv(text, source=path.name, delimiter=delimiter)
    return extract_pairs_from_text(text, source=path.name)


def import_file(path: str | Path, shop_id: int, knowledge_service: Any = None) -> ImportReport:
    """解析文件并入库，返回可展示的导入结果。

    ``shop_id`` 是店铺数据库主键（与自动学习入库同一口径）；门禁与去重
    全部复用既有服务，导入失败不会留下半条脏数据。
    """
    parsed = _parse_file(path)
    report = ImportReport(source=parsed.source, parsed_pairs=len(parsed.pairs),
                          rejected=dict(parsed.rejected))
    if not parsed.pairs:
        return report
    if knowledge_service is None:
        from database.knowledge_service import KnowledgeService
        knowledge_service = KnowledgeService()
    success, skipped = knowledge_service.batch_import_customer_service(
        shop_id, list(parsed.pairs))
    report.success, report.skipped = int(success), int(skipped)
    return report
