"""交付自检：一条命令确认这台机器能不能把应用跑起来。

    python -X utf8 scripts/verify_delivery.py

检查项（只读，不修改任何数据）：
1. Python 版本与关键第三方依赖是否可导入
2. config.json 是否存在、字段是否齐全（缺省时对 config.example.json 提示）
3. 数据库文件与核心表是否就绪
4. 各店知识规模（商品知识 / 启用案例）
5. Playwright chromium 是否可用（商品知识同步与登录刷新依赖它）
6. LLM 配置是否已填（api_key 不能为空）

退出码 0 表示阻断性问题为 0；存在 FAIL 时返回 1，便于交付验收脚本调用。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, str, str]] = []  # (级别, 项目, 说明)


def record(level: str, name: str, detail: str) -> None:
    RESULTS.append((level, name, detail))


def check_python() -> None:
    if sys.version_info >= (3, 11):
        record("PASS", "Python 版本", f"{sys.version.split()[0]}")
    else:
        record("FAIL", "Python 版本", f"{sys.version.split()[0]} < 3.11")


def check_imports() -> None:
    modules = ("PyQt6.QtCore", "qfluentwidgets", "sqlalchemy", "openai", "jieba",
               "playwright", "websocket", "httpx", "loguru", "pandas")
    missing = []
    for name in modules:
        try:
            __import__(name)
        except Exception:
            missing.append(name)
    if missing:
        record("FAIL", "依赖导入", "缺少: " + ", ".join(missing))
    else:
        record("PASS", "依赖导入", f"{len(modules)} 个关键包可用")


def _flat(data: dict, prefix: str = "") -> set[str]:
    keys = set()
    for key, value in data.items():
        full = f"{prefix}{key}"
        keys.add(full)
        if isinstance(value, dict):
            keys |= _flat(value, full + ".")
    return keys


def check_config() -> None:
    path = ROOT / "config.json"
    example_path = ROOT / "config.example.json"
    if not path.exists():
        record("FAIL", "配置文件", "缺少 config.json（可复制 config.example.json）")
        return
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        record("FAIL", "配置文件", f"config.json 无法解析: {type(exc).__name__}")
        return
    if not isinstance(config, dict):
        record("FAIL", "配置文件", "config.json 顶层必须是对象")
        return
    if example_path.exists():
        example = json.loads(example_path.read_text(encoding="utf-8"))
        missing = sorted(top for top in example if top not in config)
        if missing:
            detail = "缺少顶层配置: " + ", ".join(missing)
            if "notifications" in missing:
                detail += "。新消息提示音默认关闭，可在通用设置的消息提醒中开启并保存"
            record("WARN", "配置文件", detail)
        else:
            record("PASS", "配置文件", f"{len(example)} 个顶层配置齐全")
    llm = config.get("llm")
    api_key = llm.get("api_key") if isinstance(llm, dict) else None
    if isinstance(api_key, str) and api_key.strip():
        record("PASS", "模型密钥", "配置字段已填写，生成可用性待测试")
    else:
        record("FAIL", "模型密钥", "llm.api_key 缺失或格式不正确")


def _db_path() -> Path | None:
    try:
        from config import get_config
        raw = str(get_config("db_path", "") or "")
    except Exception:
        raw = ""
    candidates = [Path(raw)] if raw else []
    candidates += [ROOT / "temp/channel_shop.db", ROOT / "channel_shop.db"]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def check_knowledge_bindings(conn: sqlite3.Connection, sessions_path: Path) -> None:
    """Count exact platform/shop matches without displaying account identifiers."""
    name = "本店知识库关联"
    try:
        saved = json.loads(sessions_path.read_text(encoding="utf-8-sig"))
        sessions = saved["sessions"]
        if saved.get("schema_version") != 1 or not isinstance(sessions, dict):
            raise ValueError("unsupported sessions document")
        platform_labels = {"douyin": "抖音", "pinduoduo": "拼多多"}
        bindings = {(row["platform"], row["shop_id"]) for row in sessions.values()
                    if isinstance(row, dict) and row.get("identity_verified") is True
                    and isinstance(row.get("platform"), str) and row["platform"] in platform_labels
                    and isinstance(row.get("shop_id"), str) and row["shop_id"].strip()}
        if not bindings:
            record("WARN", name, "尚无保存了已核验店铺身份的抖音或拼多多接待记录。")
            return
        sources = Counter(conn.execute("SELECT c.channel_name, s.shop_id FROM shops s "
                                       "JOIN channels c ON c.id = s.channel_id"))
    except (OSError, KeyError, TypeError, ValueError, sqlite3.Error):
        record("WARN", name, "无法读取已保存的店铺身份或原库关联。")
        return
    summaries = []
    incomplete = False
    has_missing = False
    for platform, label in platform_labels.items():
        matches = [sources[binding] for binding in bindings if binding[0] == platform]
        if matches:
            unique = matches.count(1)
            missing = matches.count(0)
            has_missing = has_missing or missing > 0
            duplicates = len(matches) - unique - missing
            incomplete = incomplete or missing > 0 or duplicates > 0
            summaries.append(f"{label}已关联 {unique}/{len(matches)} 家，缺少 {missing} 家，多条记录 {duplicates} 家")
    detail = "。".join(summaries)
    if has_missing:
        detail += "。选中已核验的店铺，在店铺 AI 配置中点击「创建本店知识库」。"
    record("WARN" if incomplete else "PASS", name, detail)


def check_database() -> None:
    path = _db_path()
    if path is None:
        record("WARN", "数据库", "尚未创建（首次启动 app.py 会自动建库）")
        return
    conn = None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"shops", "accounts", "product_knowledge",
                    "customer_service_knowledge", "manual_review_records"}
        missing = sorted(required - tables)
        if missing:
            record("FAIL", "数据库", "缺表: " + ", ".join(missing))
            return
        else:
            shops = conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0]
            products = dict(conn.execute(
                "SELECT shop_id, COUNT(*) FROM product_knowledge GROUP BY shop_id").fetchall())
            cases = conn.execute(
                "SELECT COUNT(*) FROM customer_service_knowledge WHERE enabled = 1").fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM manual_review_records WHERE status = 'pending'").fetchone()[0]
            followups = (conn.execute(
                "SELECT COUNT(*) FROM reception_followup_v1 WHERE handled IS NULL").fetchone()[0]
                if "reception_followup_v1" in tables else 0)
            record("PASS", "数据库", f"{path.name} | 旧版店铺记录 {shops} | "
                                     f"启用案例 {cases} | 待人工复核 {pending} | 待人工跟进 {followups}")
            record("PASS" if products else "WARN", "商品知识",
                   "按店: " + (", ".join(f"shop{k}={v}" for k, v in sorted(products.items()))
                                if products else "尚无商品知识。在店铺 AI 配置中点击「打开本店产品知识」后录入。"))
            check_knowledge_bindings(conn, ROOT / "runtime" / "embedded_sessions.json")
            empty = conn.execute(
                "SELECT COUNT(*) FROM product_knowledge "
                "WHERE extracted_content IS NULL OR TRIM(extracted_content) = ''").fetchone()[0]
            if empty:
                record("WARN", "商品知识空壳",
                       f"{empty} 条只有名称/价格，不会被当作事实注入")
            if "knowledge_meta_entries" in tables:
                enabled_rules = conn.execute(
                    "SELECT COUNT(*) FROM knowledge_meta_entries "
                    "WHERE shop_id = 0 AND enabled = 1").fetchone()[0]
                blank_alias = conn.execute(
                    "SELECT COUNT(*) FROM knowledge_meta_entries "
                    "WHERE shop_id = 0 AND enabled = 1 "
                    "AND (aliases IS NULL OR TRIM(aliases) = '')").fetchone()[0]
                if not enabled_rules:
                    record("WARN", "通用基础规则",
                           "无全平台规则（shop_id=0），所有店只能靠本店案例作答")
                else:
                    record("PASS", "通用基础规则",
                           f"{enabled_rules} 条启用（shop_id=0，全平台生效）")
                if blank_alias:
                    record("WARN", "通用基础规则别名",
                           f"{blank_alias} 条没有 aliases，永远不会被命中")
        # 案例池质量：复用自动学习的门禁标准复查全部启用案例。
        # 记 WARN 不记 FAIL——门禁是保守的，个别可疑条目人工确认后可能合理
        # （如「质量问题 -> 引导申诉售后」按主题词算跑题但实际合格），
        # 明细用 python -X utf8 scripts/check_knowledge_pool.py 看。
        try:
            from scripts.check_knowledge_pool import evaluate_pool

            pool = evaluate_pool(conn.execute(
                "SELECT id, shop_id, title, content FROM customer_service_knowledge WHERE enabled = 1"
            ))
            suspicious = sum(pool["breakdown"].values())
            detail = "、".join(f"{name} {count}" for name, count
                               in pool["breakdown"].items() if count)
            if suspicious:
                record("WARN", "案例池质量",
                       f"{pool['total']} 条启用中 {suspicious} 条过不了学习门禁"
                       f"（{detail}），需人工核实")
            else:
                record("PASS", "案例池质量", f"{pool['total']} 条启用案例全部通过学习门禁")
        except Exception as exc:
            record("WARN", "案例池质量", f"巡检未执行: {type(exc).__name__}: {exc}")
    except Exception as exc:
        record("FAIL", "数据库", f"读取失败: {type(exc).__name__}: {exc}")
    finally:
        if conn is not None:
            conn.close()


def check_playwright() -> None:
    candidates = list((Path.home() / "AppData/Local/ms-playwright").glob("chromium-*/chrome-win64/chrome.exe"))
    if not candidates:
        record("WARN", "Playwright", "未找到 chromium（登录刷新与商品知识同步会不可用）")
        return
    record("PASS", "Playwright", f"chromium: {candidates[-1].parent.name}")


def check_platform_receipts(path: Path, since: float) -> None:
    name = "平台发送确认"
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            douyin, douyin_shops = conn.execute("""SELECT COUNT(DISTINCT a.message_key),
                COUNT(DISTINCT NULLIF(TRIM(CASE WHEN json_valid(a.context_json)
                    THEN json_extract(a.context_json, '$.shop_id') END), ''))
                FROM douyin_attempt_evidence_v1 a JOIN reception_messages m USING(message_key)
                WHERE a.state='SENT' AND m.status='SENT' AND a.created_at>=?
                  AND TRIM(a.outgoing_message_id)<>''""", (since,)).fetchone()
            pinduoduo, pinduoduo_shops = conn.execute("""SELECT COUNT(DISTINCT r.message_key),
                COUNT(DISTINCT NULLIF(TRIM(r.shop_id), ''))
                FROM reception_receipts_v1 r JOIN reception_messages m USING(message_key)
                WHERE r.platform='pinduoduo' AND r.state='SETTLED_SENT' AND m.status='SENT'
                  AND r.created_at>=? AND TRIM(r.outgoing_message_id)<>''""", (since,)).fetchone()
            pdd_answers = conn.execute("""SELECT COUNT(DISTINCT r.message_key)
                FROM reception_receipts_v1 r JOIN reception_messages m USING(message_key)
                WHERE r.platform='pinduoduo' AND r.state IN ('CONFIRMED','SETTLED_ANSWER_PRESENT')
                  AND (m.status='ANSWER_PRESENT' OR (m.status='SENT' AND r.state='CONFIRMED'
                    AND NOT EXISTS (SELECT 1 FROM reception_receipts_v1 AS local_send
                        WHERE local_send.message_key=r.message_key AND local_send.platform='pinduoduo'
                          AND local_send.state='SETTLED_SENT')))
                  AND r.created_at>=? AND TRIM(r.outgoing_message_id)<>''""",
                (since,)).fetchone()[0]
    except sqlite3.Error:
        record("WARN", name, "无法读取平台发送确认账本。")
        return
    record("PASS" if douyin and pinduoduo else "WARN", name,
           f"指定时间后发起且能归属本机自动发送的确认，抖音 {douyin} 条，拼多多 {pinduoduo} 条。"
           f"有店铺归属的发送确认覆盖抖音 {douyin_shops} 家、拼多多 {pinduoduo_shops} 家。"
           f"拼多多另有 {pdd_answers} 条仅确认平台已有答复。买家收件另行核对。")


def main(*, receipts_since: float | None = None) -> int:
    check_python()
    check_imports()
    check_config()
    check_database()
    check_playwright()
    if receipts_since is not None:
        check_platform_receipts(ROOT / "runtime" / "reception_auto_reply.sqlite3", receipts_since)

    width = max(len(name) for _, name, _ in RESULTS)
    for level, name, detail in RESULTS:
        print(f"[{level:<4}] {name.ljust(width)}  {detail}")
    failures = [item for item in RESULTS if item[0] == "FAIL"]
    print(f"\n合计 {len(RESULTS)} 项 | FAIL {len(failures)} | "
          f"WARN {sum(1 for item in RESULTS if item[0] == 'WARN')}")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="多多客服交付自检")
    parser.add_argument("--receipts-since", help="附带检查此时间起发起的平台回执，ISO 8601 格式并带时区")
    args = parser.parse_args()
    since = None
    if args.receipts_since is not None:
        try:
            cutoff = datetime.fromisoformat(args.receipts_since)
            if cutoff.utcoffset() is None:
                raise ValueError
            since = cutoff.timestamp()
        except (ValueError, OverflowError, OSError):
            parser.error("--receipts-since 需要带时区的 ISO 8601 时间")
    raise SystemExit(main(receipts_since=since))
