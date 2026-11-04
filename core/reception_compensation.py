"""Reception compensation: promise small payouts in negative scenarios.

赔付是最后手段：先安抚并给软方案（换货/补发/引导订单页申请售后），买家在
会话里坚持或情绪强烈（JVE 判定）时，才在额度内承诺小额赔付。承诺会随发送
确认记入赔付账本并出现在复核入口，等待通过平台官方入口执行（抖店飞鸽小额
打款 / 拼多多后台部分退款）。本模块只做决策、承诺与记账，不执行资金动作。

额度规则（config.json 的 compensation 段）：
- max_percent：订单实付金额的赔付比例上限（默认 30%）
- single_cap_cents：订单金额未知时的单笔绝对上限（分）
- daily_cap_cents：每日承诺总额上限（分）
- min_amount_cents：低于该值不值得提出赔付（分）
抖店平台侧另有单订单累计 500 元、单日 15000 元、单订单 5 次的硬限制，
由平台兜底；本模块的自设额度应更严格。
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "reception_compensation_state.json"
MAX_PAYOUTS = 2000

DEFAULT_CONFIG = {
    "enabled": True,
    "max_percent": 0.30,
    "single_cap_cents": 1000,
    "daily_cap_cents": 10000,
    "min_amount_cents": 100,
    # 阶梯额度（分）：负面轮次/JVE 严重度逐级抬升，一上来只给低档。
    "ladder_cents": [300, 500, 1000],
}

# 负面场景标记：命中其一才进入"先软后赔"的判断流程。
_NEGATIVE_MARKERS = (
    "退款", "退货", "退钱", "换货", "售后", "投诉", "举报", "差评", "一星", "平台介入", "工商",
    "质量", "瑕疵", "破损", "坏", "掉色", "起球", "缩水", "发错", "少件", "漏发", "缺件",
    "垃圾", "骗", "无语", "失望", "气死", "什么破", "太差",
)

_COMP_AFTER_RE = re.compile(
    r"(?:赔付|补偿|补贴|打款|补您|给您补|补偿您|赔您)[^0-9¥￥]{0,8}(\d+(?:\.\d{1,2})?)\s*元")
# 金额在动词前的写法："给您10元平台小额打款补偿，稍后到账"
_COMP_BEFORE_RE = re.compile(
    r"(\d+(?:\.\d{1,2})?)\s*元[^。！？\n，,；;]{0,10}(?:赔付|补偿|打款|补贴)")
# 买家对赔付方案的确认（同意执行）：短句且不含负面标记。
_CONFIRM_RE = re.compile(r"好的|好嘞|可以|行吧|行哟|同意|就这样|确认|麻烦了|谢谢你|谢谢|嗯+|ok", re.I)
# 升级威胁词：抬档但不直接顶格。
_THREAT_MARKERS = ("差评", "投诉", "举报", "平台介入", "12315", "315", "仲裁", "工商")


def load_compensation_config(path=None) -> dict:
    """Read the compensation section from config.json with safe defaults."""
    config = dict(DEFAULT_CONFIG)
    try:
        target = Path(path) if path is not None else Path(__file__).resolve().parents[1] / "config.json"
        with target.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
        section = data.get("compensation") if isinstance(data, dict) else None
        if isinstance(section, dict):
            for key in DEFAULT_CONFIG:
                if key in section:
                    config[key] = section[key]
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)
    config["enabled"] = config["enabled"] is True
    for key in ("single_cap_cents", "daily_cap_cents", "min_amount_cents"):
        try:
            config[key] = max(0, int(config[key] or 0))
        except (TypeError, ValueError):
            config[key] = DEFAULT_CONFIG[key]
    ladder = config.get("ladder_cents")
    if (not isinstance(ladder, list) or not ladder
            or not all(isinstance(step, (int, float)) and step > 0 for step in ladder)):
        ladder = DEFAULT_CONFIG["ladder_cents"]
    config["ladder_cents"] = [int(step) for step in ladder]
    try:
        percent = float(config["max_percent"])
    except (TypeError, ValueError):
        percent = DEFAULT_CONFIG["max_percent"]
    config["max_percent"] = min(1.0, max(0.0, percent))
    return config


def is_negative_message(text) -> bool:
    value = str(text or "")
    return any(marker in value for marker in _NEGATIVE_MARKERS)


def is_confirmation(text) -> bool:
    """A short affirmative answer to an offered payout plan."""
    value = str(text or "").strip()
    if not value or len(value) > 24 or is_negative_message(value):
        return False
    return bool(_CONFIRM_RE.search(value))


def count_negative_turns(source_text, history=()) -> int:
    """Count negative buyer turns including the current message.

    Uses the conversation's own history, so the count survives restarts and
    stays stateless: the same snapshot always yields the same decision.
    """
    turns = 1 if is_negative_message(source_text) else 0
    for item in history if isinstance(history, (list, tuple)) else ():
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        if is_negative_message(item.get("content")):
            turns += 1
    return turns


def extract_promised_amount(reply_text, cap_cents: int) -> int:
    """Pull the promised payout (cents) out of a generated reply.

    Anything the model names beyond the granted cap is clamped to the cap:
    the ledger must never record more than the decision actually allowed.
    """
    text = str(reply_text or "")
    for pattern in (_COMP_AFTER_RE, _COMP_BEFORE_RE):
        match = pattern.search(text)
        if not match:
            continue
        try:
            cents = int(round(float(match.group(1)) * 100))
        except (TypeError, ValueError):
            continue
        if cents > 0:
            return min(cents, max(0, int(cap_cents)))
    return 0


def build_compensation_prompt(decision) -> str:
    tier = (decision or {}).get("tier")
    if tier == "compensation":
        cap = int((decision or {}).get("cap_cents") or 0)
        if cap <= 0:
            return ""
        return (
            "【赔付额度（本轮明确授权，优先于通用禁令）】\n"
            f"- 本轮授权小额赔付上限{cap / 100:g}元，从低档起步，金额取整数元，不要主动报更高\n"
            "- 买家已明确要求赔偿/退钱，或以差评、投诉施压时直接给方案，不绕回售后流程\n"
            "- 提出赔付必须带结案确认：说清金额和到账方式（平台小额打款，稍后到账），"
            "并请买家确认这个方案能解决问题（如“这个问题先这样解决可以吗”），买家同意后才执行\n"
            "- 买家要退全款或退货时：引导订单页申请仅退款/退货退款，打款不能替代或叠加退款\n"
            "- 不以修改评价为条件，不说“改好评/撤差评”之类的话（平台违规）"
        )
    if tier == "confirm":
        amount = int((decision or {}).get("amount_cents") or 0)
        return ("【赔付确认】买家已同意赔付方案：简短确认已登记打款"
                + (f"（{amount / 100:g}元，稍后到账）" if amount > 0 else "")
                + "，并跟进问题是否彻底解决；买家若提出新问题，先解决新问题，不再追加赔付。")
    if tier == "soft":
        return ("【赔付策略】本轮不主动提出赔付或打款：先安抚，再给换货/补发/订单页申请售后的选项；"
                "买家再坚持或情绪升级时，下一轮才考虑额度内的小额赔付。")
    return ""


class ReceptionCompensationEngine:
    """Stateless decisions plus a persisted payout ledger.

    decide() only reads; record_promise() writes. The ledger is written by the
    send layer after the reply is confirmed out, so a cancelled send never
    spends budget.
    """

    def __init__(self, path=None, config_path=None):
        self._path = Path(path) if path is not None else DEFAULT_PATH
        self._config_path = config_path
        self._lock = threading.RLock()

    def _load(self):
        try:
            with self._path.open("r", encoding="utf-8") as stream:
                payload = json.load(stream)
        except (OSError, ValueError):
            return {"payouts": [], "daily": {}}
        if not isinstance(payload, dict):
            return {"payouts": [], "daily": {}}
        payouts = payload.get("payouts") if isinstance(payload.get("payouts"), list) else []
        daily = payload.get("daily") if isinstance(payload.get("daily"), dict) else {}
        return {"payouts": [item for item in payouts if isinstance(item, dict)], "daily": daily}

    def _save(self, state):
        temporary = self._path.with_name(self._path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump({"schema_version": 1,
                           "payouts": state["payouts"][-MAX_PAYOUTS:],
                           "daily": state["daily"]},
                          handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.flush()
            temporary.replace(self._path)
            return True
        except (OSError, UnicodeError):
            try:
                temporary.unlink()
            except OSError:
                pass
            return False

    def _session_payouts(self, *, platform="", shop_id="", session_id=""):
        with self._lock:
            payouts = self._load()["payouts"]
        return [item for item in payouts
                if item.get("platform") == platform and item.get("shop_id") == shop_id
                and item.get("session_id") == session_id]

    def confirm_session_payout(self, *, platform="", shop_id="", session_id=""):
        """Mark the session's promised payout as buyer-confirmed.

        Called after the buyer's affirmative reply is confirmed sent, so the
        review entry can say the payout is safe to execute.
        """
        if not session_id:
            return False
        with self._lock:
            state = self._load()
            changed = False
            for item in state["payouts"]:
                if (item.get("platform") == platform and item.get("shop_id") == shop_id
                        and item.get("session_id") == session_id
                        and item.get("status") == "promised"):
                    item["status"] = "confirmed"
                    changed = True
            return self._save(state) and changed

    def decide(self, *, platform="", shop_id="", session_id="", source_text="", history=(),
               verdict=None, order_amount_cents=0):
        config = load_compensation_config(self._config_path)
        # 1) 买家对本会话既有赔付方案的确认：引导登记执行，不再新开赔付。
        if session_id:
            pending = [item for item in self._session_payouts(
                platform=platform, shop_id=shop_id, session_id=session_id)
                if item.get("status") in ("promised", "confirmed")]
            if pending and is_confirmation(source_text):
                return {"tier": "confirm", "cap_cents": 0,
                        "amount_cents": int(pending[-1].get("amount_cents") or 0),
                        "reason": "买家确认赔付方案"}
        negative = is_negative_message(source_text)
        anger = getattr(verdict, "anger", None)
        refund_risk = getattr(verdict, "refund_risk", None)
        intent = getattr(verdict, "intent", None)
        if not negative:
            if not (isinstance(anger, (int, float)) and anger >= 0.6):
                return {"tier": "none", "cap_cents": 0, "reason": "非负面场景"}
        turns = count_negative_turns(source_text, history)
        threats = any(marker in str(source_text or "") for marker in _THREAT_MARKERS)
        escalated = ((isinstance(anger, (int, float)) and anger >= 1.2)
                     or (isinstance(refund_risk, (int, float)) and refund_risk >= 0.6)
                     or intent in {"refund", "complaint"} or threats)
        if not config["enabled"]:
            return {"tier": "soft", "cap_cents": 0, "reason": "赔付功能未启用", "negative_turns": turns}
        if turns < 2 and not escalated:
            return {"tier": "soft", "cap_cents": 0,
                    "reason": "首轮负面：先软方案", "negative_turns": turns}
        # 2) 本会话已赔付过：不重复赔，避免"赔完还闹"的无底洞，转人工跟进。
        if session_id and self._session_payouts(platform=platform, shop_id=shop_id,
                                                session_id=session_id):
            return {"tier": "soft", "cap_cents": 0,
                    "reason": "本会话已赔付过，不再重复，人工跟进", "negative_turns": turns}
        # 3) 阶梯额度：轮次与 JVE 严重度逐级抬升，起步低档。
        level = 1
        if (turns >= 3 or (isinstance(anger, (int, float)) and anger >= 1.6)
                or (isinstance(refund_risk, (int, float)) and refund_risk >= 0.8) or threats):
            level = 2
        if (turns >= 4 or (isinstance(anger, (int, float)) and anger >= 1.8)
                or (threats and turns >= 3)):
            level = 3
        ladder = config["ladder_cents"]
        cap = ladder[min(level, len(ladder)) - 1]
        # 4) 再叠订单比例、单笔上限与当日剩余额度。
        if isinstance(order_amount_cents, (int, float)) and order_amount_cents > 0:
            cap = min(cap, int(order_amount_cents * config["max_percent"]))
        if config["single_cap_cents"]:
            cap = min(cap, config["single_cap_cents"])
        cap = min(cap, self.daily_remaining_cents(config))
        if cap < config["min_amount_cents"]:
            return {"tier": "soft", "cap_cents": 0,
                    "reason": "今日额度已用尽或低于最小赔付", "negative_turns": turns}
        return {"tier": "compensation", "cap_cents": int(cap), "reason": "负面升级",
                "negative_turns": turns}

    def daily_remaining_cents(self, config=None):
        config = config or load_compensation_config(self._config_path)
        with self._lock:
            state = self._load()
        today = date.today().isoformat()
        spent = int((state["daily"].get(today) or {}).get("total_cents") or 0)
        return max(0, config["daily_cap_cents"] - spent)

    def record_promise(self, *, message_key, platform="", shop_id="", session_id="",
                       customer_uid="", source_text="", reply_text="",
                       amount_cents=0, send_status=""):
        if not isinstance(message_key, str) or not message_key.strip():
            return None
        try:
            amount = int(amount_cents or 0)
        except (TypeError, ValueError):
            return None
        if amount <= 0:
            return None
        with self._lock:
            state = self._load()
            if any(item.get("message_key") == message_key.strip() for item in state["payouts"]):
                return None
            record = {
                "id": uuid.uuid4().hex,
                "message_key": message_key.strip(),
                "platform": str(platform or "")[:40],
                "shop_id": str(shop_id or "")[:256],
                "session_id": str(session_id or "")[:256],
                "customer_uid": str(customer_uid or "")[:256],
                "source_text": str(source_text or "")[:4000],
                "reply_text": str(reply_text or "")[:4000],
                "amount_cents": amount,
                "send_status": str(send_status or "")[:40],
                "status": "promised",
                "promised_at": time.time(),
                "executed_at": None,
            }
            state["payouts"].append(record)
            today = date.today().isoformat()
            daily = state["daily"].setdefault(today, {"count": 0, "total_cents": 0})
            daily["count"] = int(daily.get("count") or 0) + 1
            daily["total_cents"] = int(daily.get("total_cents") or 0) + amount
            self._save(state)
            return record["id"]

    def _update_status(self, message_key, status):
        if not isinstance(message_key, str) or not message_key.strip():
            return False
        with self._lock:
            state = self._load()
            changed = False
            for item in state["payouts"]:
                if (item.get("message_key") == message_key.strip()
                        and item.get("status") in ("promised", "confirmed")):
                    item["status"] = status
                    item["executed_at"] = time.time()
                    changed = True
            return self._save(state) and changed

    def mark_executed(self, message_key):
        return self._update_status(message_key, "executed")

    def mark_failed(self, message_key):
        return self._update_status(message_key, "failed")

    def list_payouts(self, status=None):
        with self._lock:
            payouts = list(self._load()["payouts"])
        if status is None:
            return payouts
        return [item for item in payouts if item.get("status") == status]

    def daily_stats(self):
        config = load_compensation_config(self._config_path)
        with self._lock:
            state = self._load()
        today = date.today().isoformat()
        daily = state["daily"].get(today) or {}
        spent = int(daily.get("total_cents") or 0)
        week_total = 0
        for offset in range(7):
            key = (date.today() - timedelta(days=offset)).isoformat()
            week_total += int((state["daily"].get(key) or {}).get("total_cents") or 0)
        pending_execute = sum(1 for item in state["payouts"]
                              if item.get("status") in ("promised", "confirmed"))
        return {
            "count": int(daily.get("count") or 0),
            "total_cents": spent,
            "cap_cents": config["daily_cap_cents"],
            "remaining_cents": max(0, config["daily_cap_cents"] - spent),
            "week_total_cents": week_total,
            "pending_execute": pending_execute,
        }
