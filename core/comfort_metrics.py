# -*- coding: utf-8 -*-
"""人工介入率量化统计（安抚效果度量）。

数据源：
- runtime/platform_comfort_log.jsonl：自动安抚命中账本
- temp/channel_shop.db 的 message_inbox：平台事件（SKIPPED）与自动回复（REPLIED）

用法：
    from core.comfort_metrics import daily_stats, render_report
    print(render_report(days=7))
    # 命令行：python scripts/comfort_report.py --days 7
"""
import json
import re
import sqlite3
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from core.platform_notice import PLATFORM_NOTICE_PHRASES

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COMFORT_LOG = PROJECT_ROOT / "runtime" / "platform_comfort_log.jsonl"
INBOX_DB = PROJECT_ROOT / "temp" / "channel_shop.db"

COMFORTABLE_CATEGORIES = (
    "refund_done", "return_signed", "ticket_created",
    "dispute_warning", "after_sales_urge", "after_sales_sorted",
)


def _day_str(value):
    """把时间戳/ISO 字符串统一成 YYYY-MM-DD。"""
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value).strftime("%Y-%m-%d")
        text = str(value or "").strip()
        return datetime.fromisoformat(text[:19]).strftime("%Y-%m-%d") if text else ""
    except Exception:
        return ""


def _event_category(text):
    """按共享词表给事件文本归类（统计口径，不用于发送）。"""
    text = str(text or "")
    if "退款成功通知" in text:
        return "refund_done"
    if "退货商品已签收" in text or "请您尽快处理售后" in text:
        return "return_signed"
    if "已为您创建为工单" in text or "请处理消费者服务工单" in text:
        return "ticket_created"
    if "纠纷预警" in text:
        return "dispute_warning"
    if "避免平台介入退款" in text:
        return "after_sales_urge"
    if "平台已帮您梳理售后" in text:
        return "after_sales_sorted"
    if ("机器人未找到对应的回复" in text or "该问题机器人没有答案" in text
            or "机器人回复可能不充分" in text):
        return "no_answer_signal"
    if any(p in text for p in PLATFORM_NOTICE_PHRASES):
        return "other_notice"
    return "unclassified"


def comfort_hits_by_day(days):
    """安抚命中：{日期: {类别: 次数}}。"""
    result = defaultdict(Counter)
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    try:
        with COMFORT_LOG.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                day = str(row.get("date") or "")
                if day >= start:
                    result[day][str(row.get("category") or "unknown")] += 1
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return result


def inbox_stats_by_day(days):
    """inbox 统计：{日期: {"events": Counter, "auto_replies": n}}。"""
    result = defaultdict(lambda: {"events": Counter(), "auto_replies": 0})
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    try:
        con = sqlite3.connect(str(INBOX_DB))
        rows = con.execute(
            "SELECT message_content, status, created_at FROM message_inbox "
            "WHERE status IN ('SKIPPED', 'REPLIED')").fetchall()
        con.close()
    except Exception:
        return result
    for content, status, created in rows:
        day = _day_str(created)
        if not day or day < start:
            continue
        if status == "REPLIED":
            result[day]["auto_replies"] += 1
        else:
            result[day]["events"][_event_category(content)] += 1
    return result

def daily_stats(days=7):
    """合并口径：按日列表，含安抚命中/事件分布/覆盖率/自动回复量。"""
    comfort = comfort_hits_by_day(days)
    inbox = inbox_stats_by_day(days)
    report = []
    for i in range(days - 1, -1, -1):
        day = (date.today() - timedelta(days=i)).isoformat()
        hits = comfort.get(day, Counter())
        events = inbox.get(day, {"events": Counter(), "auto_replies": 0})
        total_events = sum(events["events"].values())
        covered = sum(events["events"].get(c, 0) for c in COMFORTABLE_CATEGORIES)
        report.append({
            "date": day,
            "comfort_hits": sum(hits.values()),
            "comfort_by_category": dict(hits),
            "platform_events": total_events,
            "events_by_category": dict(events["events"]),
            "auto_replies": events["auto_replies"],
            # 安抚能力覆盖的事件占比（入口侧口径）。
            "coverage": round(covered / total_events, 3) if total_events else None,
        })
    return report


def render_report(days=7):
    """渲染文本日报：按日汇总 + 事件类别 TOP（指导白名单扩充）。"""
    stats = daily_stats(days)
    lines = [f"人工介入率日报（近 {days} 天）", "-" * 52]
    lines.append(f"{'日期':<12}{'安抚':>4}{'事件':>5}{'覆盖':>6}{'自动回复':>7}")
    total_hits = total_events = 0
    cat = Counter()
    for row in stats:
        cov = f"{row['coverage']:.0%}" if row["coverage"] is not None else "-"
        lines.append(f"{row['date']:<12}{row['comfort_hits']:>4}"
                     f"{row['platform_events']:>5}{cov:>6}{row['auto_replies']:>7}")
        total_hits += row["comfort_hits"]
        total_events += row["platform_events"]
        for key, value in row["events_by_category"].items():
            cat[key] += value
    lines.append("-" * 52)
    lines.append(f"合计：安抚命中 {total_hits}，平台事件 {total_events}")
    if cat:
        top = ", ".join(f"{k}={v}" for k, v in cat.most_common(6))
        lines.append(f"事件类别 TOP：{top}")
    return "\n".join(lines)

def _sent_by_day(days):
    """durable 发送账本：{日期: SENT/BASELINE 次数}（message_inbox 已废弃）。"""
    result = Counter()
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    db_path = PROJECT_ROOT / "runtime" / "reception_auto_reply.sqlite3"
    if not db_path.exists():
        return result
    con = None
    try:
        con = sqlite3.connect(str(db_path))
        for status, updated in con.execute(
                "SELECT status, updated_at FROM reception_messages "
                "WHERE status IN ('SENT', 'BASELINE')"):
            day = _day_str(updated)
            if day and day >= start and status == "SENT":
                result[day] += 1
    except Exception:
        pass
    finally:
        if con is not None:
            con.close()
    return result


def _events_by_day(days):
    """事件观察账本：{日期: {类别: {"actions": Counter}}}。"""
    result = defaultdict(lambda: defaultdict(Counter))
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    try:
        with (PROJECT_ROOT / "runtime" / "platform_event_log.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                day = str(row.get("date") or "")
                if day >= start:
                    result[day][str(row.get("category") or "unknown")][
                        str(row.get("action") or "unknown")] += 1
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return result


def daily_stats(days=7):
    """合并口径：按日列表，含安抚命中/事件分布/覆盖率/自动发送量。"""
    events = _events_by_day(days)
    sent = _sent_by_day(days)
    report = []
    for i in range(days - 1, -1, -1):
        day = (date.today() - timedelta(days=i)).isoformat()
        by_cat = events.get(day, {})
        flat = Counter()
        for cat, actions in by_cat.items():
            for action, n in actions.items():
                flat[(cat, action)] += n
        total_events = sum(flat.values())
        sent_hits = sum(n for (c, a), n in flat.items() if a == "sent")
        comforted = sum(n for (c, a), n in flat.items() if a == "sent")
        never = sum(n for (c, a), n in flat.items() if a == "never")
        invalid = sum(n for (c, a), n in flat.items() if a == "invalid_uid")
        deduped = sum(n for (c, a), n in flat.items() if a == "deduped")
        # 覆盖率 = 安抚发送 / 可安抚事件（sent+deduped，即排除接管类与广播类）。
        comfort_pool = sent_hits + deduped
        report.append({
            "date": day,
            "comfort_hits": sent_hits,
            "platform_events": total_events,
            "never": never,
            "invalid_uid": invalid,
            "deduped": deduped,
            "coverage": round(comforted / comfort_pool, 3) if comfort_pool else None,
            "events_by_category": {c: sum(actions.values()) for c, actions in by_cat.items()},
            "auto_replies": sent.get(day, 0),
        })
    return report


def render_report(days=7):
    """渲染文本日报：按日汇总 + 事件类别 TOP（指导白名单扩充）。"""
    stats = daily_stats(days)
    lines = [f"人工介入率日报（近 {days} 天）", "-" * 56]
    lines.append(f"{'日期':<12}{'安抚':>4}{'事件':>5}{'接管':>4}{'覆盖':>6}{'自动发送':>7}")
    total = Counter()
    cat = Counter()
    for row in stats:
        cov = f"{row['coverage']:.0%}" if row["coverage"] is not None else "-"
        lines.append(f"{row['date']:<12}{row['comfort_hits']:>4}{row['platform_events']:>5}"
                     f"{row['never']:>4}{cov:>6}{row['auto_replies']:>7}")
        for key in ("comfort_hits", "platform_events", "never"):
            total[key] += row[key]
        for key, value in row["events_by_category"].items():
            cat[key] += value
    lines.append("-" * 56)
    lines.append(f"合计：安抚 {total['comfort_hits']}，事件 {total['platform_events']}，"
                 f"接管类 {total['never']}")
    if cat:
        top = ", ".join(f"{k}={v}" for k, v in cat.most_common(6))
        lines.append(f"事件类别 TOP：{top}")
    latest = latest_pending_snapshots()
    if latest:
        lines.append("")
        lines.append(f"平台侧积压快照（{latest[0].get('ts', '')}）：")
        for snap in latest:
            lines.append(f"  待复核 {snap.get('auto_replied_review')}"
                         f"  待回复 {snap.get('pending_items')}"
                         f"  | {snap.get('page_title', '')}")
            for title in (snap.get("pending_titles") or [])[:3]:
                lines.append(f"    · {title}")
    return "\n".join(lines)


def latest_pending_snapshots():
    """最新一轮平台侧积压快照列表（同一 ts 为一轮；无则空列表）。"""
    try:
        rows = [json.loads(x) for x in
                PENDING_SNAPSHOTS.read_text(encoding="utf-8").splitlines() if x.strip()]
    except Exception:
        return []
    if not rows:
        return []
    ts = rows[-1].get("ts")
    return [r for r in rows if r.get("ts") == ts]

# ---------------------------------------------------------------------------
# 平台侧待回复积压采集（CDP 只读页面文本）
# ---------------------------------------------------------------------------

PENDING_SNAPSHOTS = PROJECT_ROOT / "runtime" / "pending_snapshots.jsonl"

# 面板内固定 UI 词与时间词，不构成待回复项。
_PANEL_UI_WORDS = (
    "待回复", "转移会话", "加载更多会话", "昨天", "前天", "今天", "刚刚",
    "分钟前", "小时前",
)
_TIME_RE = re.compile(r"^\d{1,2}:\d{2}$")
_REVIEW_RE = re.compile(r"已被自动回复\s*(\d+)\s*个对话待复核")


def parse_pending_panel(text):
    """从工作台页面文本解析 (auto_replied_review, pending_items)。

    auto_replied_review：「已被自动回复 N 个对话待复核」的 N（AI 已回、
    等人工复核的量）；pending_items：待回复面板里的可见会话数（去 UI 词）。
    """
    text = str(text or "")
    review = None
    m = _REVIEW_RE.search(text)
    if m:
        review = int(m.group(1))
    # 待回复面板位于「待回复」标题与「3分钟人工回复率」之间。
    items = []
    start = text.find("待回复")
    end = text.find("3分钟人工回复率")
    if 0 <= start < end or (0 <= start and end == -1):
        seg = text[start + len("待回复"):end] if end > start else text[start + 3:start + 600]
        for raw in seg.splitlines():
            line = raw.strip()
            if not line or line in _PANEL_UI_WORDS or _TIME_RE.match(line):
                continue
            # 「待回复」面板的计数占位符（**）、纯数字行与复核提示行不是会话。
            if set(line) <= {"*"} or line.isdigit() or "已被自动回复" in line:
                continue
            for w in _PANEL_UI_WORDS:
                if w in line and len(line) <= len(w) + 2:
                    break
            else:
                items.append(line)
    return review, items


def collect_pending_snapshot(*, port=None, timeout=15):
    """通过 CDP 读取各拼多多店页面待回复面板，快照落盘。返回快照列表。

    只读操作（Runtime.evaluate 读 innerText），不点击不发送。
    """
    import urllib.request
    import websocket

    if port is None:
        try:
            port = json.loads((PROJECT_ROOT / "runtime" / "reception_fleet_status.json")
                              .read_text(encoding="utf-8")).get("owned_debugging_port")
        except Exception:
            port = None
    if not port:
        return []
    try:
        targets = json.loads(urllib.request.urlopen(
            "http://127.0.0.1:%s/json/list" % port, timeout=5).read())
    except Exception:
        return []
    pages = [t for t in targets
             if t.get("type") == "page" and "pinduoduo" in (t.get("url") or "")]
    now = datetime.now().isoformat(timespec="seconds")
    snaps = []
    for t in pages:
        snap = {"ts": now, "page_title": (t.get("title") or "")[:40],
                "auto_replied_review": None, "pending_items": None,
                "pending_titles": []}
        ws = None
        try:
            ws = websocket.create_connection(t["webSocketDebuggerUrl"], timeout=timeout)
            ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
                "expression": "document.body.innerText.slice(0,4000)",
                "returnByValue": True}}))
            deadline = __import__("time").time() + timeout
            while __import__("time").time() < deadline:
                msg = json.loads(ws.recv())
                if msg.get("id") == 1:
                    text = msg.get("result", {}).get("result", {}).get("value") or ""
                    review, items = parse_pending_panel(text)
                    snap["auto_replied_review"] = review
                    snap["pending_items"] = len(items)
                    snap["pending_titles"] = items[:5]
                    break
        except Exception:
            pass
        finally:
            try:
                if ws is not None:
                    ws.close()
            except Exception:
                pass
        snaps.append(snap)
    try:
        PENDING_SNAPSHOTS.parent.mkdir(parents=True, exist_ok=True)
        with PENDING_SNAPSHOTS.open("a", encoding="utf-8") as fh:
            for snap in snaps:
                fh.write(json.dumps(snap, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return snaps

# ---------------------------------------------------------------------------
# 周期采集（daemon 线程，随 app 启动；低频只读，不干扰主线程）
# ---------------------------------------------------------------------------

def start_periodic_collector(interval_minutes=30, *, first_delay_seconds=120):
    """启动积压快照周期采集线程。

    每隔 interval_minutes 采集一次平台侧待回复快照；首次延迟
    first_delay_seconds（等店铺页面就绪）。daemon 线程，随主进程退出。
    返回线程对象（便于测试注入）；已有采集线程在跑则直接返回 None。
    """
    global _collector_thread

    def _loop():
        import time as _time
        _time.sleep(first_delay_seconds)
        while True:
            try:
                collect_pending_snapshot()
            except Exception:
                pass
            _time.sleep(interval_minutes * 60)

    with _collector_lock:
        if _collector_thread is not None and _collector_thread.is_alive():
            return None
        _collector_thread = threading.Thread(target=_loop, daemon=True,
                                             name="pending-snapshot-collector")
        _collector_thread.start()
        return _collector_thread


def stop_periodic_collector():
    """标记采集线程退出（daemon 线程不强制杀，仅置位）。"""
    global _collector_thread
    with _collector_lock:
        _collector_thread = None


_collector_thread = None
_collector_lock = threading.Lock()
