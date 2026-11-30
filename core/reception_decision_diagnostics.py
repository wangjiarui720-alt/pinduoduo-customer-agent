"""Fixed, content-free projection of existing decisions; never send permission."""
import math
import re

from core.reception_auto_reply import ReplyOutcome, _ENGINE_REASONS

_STATUSES = frozenset("ARMED BASELINE PAUSED GENERATING SENT SENT_UNVERIFIED DRAFT_REVIEW NOT_SENT CANCELLED ERROR UNAVAILABLE SKIPPED".split())
_REASONS = frozenset(_ENGINE_REASONS) | frozenset("""new_incoming_message new_page_baseline new_target_baseline
    duplicate_message paused manual_takeover shop_worker_busy message_not_eligible baseline_incomplete
    target_baseline_unverified target_state_limit invalid_route_mode target_proof_unverified invalid_target_identity
    snapshot_stale identity_unverified invalid_identity invalid_page_epoch page_not_ready manual_takeover
    draft_nonempty invalid_draft invalid_policy generation_cancelled reply_engine_unavailable empty_or_invalid_candidate
    platform_confirmed adapter_cancelled_before_side_effect buyer_delivery_held delivery_unverified_no_retry send_reserved_not_confirmed""".split())
_INTENTS = frozenset("inventory shipping price aftersale refund complaint other".split())
_GATES = frozenset("""ok auto_send_disabled risk_intent high_refund_risk low_auto_reply angry_customer low_intent_conf
    configured_auto_reply_scope_blocked unverified_platform_action_claim unknown_intent missing_intent
    missing_intent_conf invalid_intent_conf missing_can_auto_reply invalid_can_auto_reply
    missing_refund_risk invalid_refund_risk missing_anger invalid_anger jev_unavailable""".split())
_NUMBER = r"(?:\d{1,3}(?:\.\d{1,6})?|\?)"
_SUMMARY = re.compile(r"intent=(?P<intent>[a-z_]{1,32})\((?P<intent_conf>" + _NUMBER + r")\) "
    r"auto=(?P<auto>" + _NUMBER + r") anger=(?P<anger>" + _NUMBER + r") "
    r"refund_risk=(?P<refund_risk>" + _NUMBER + r")(?:; gate=(?P<gate>[a-z_]{1,64})(?::(?P<argument>[a-z_]{1,32}|None|" + _NUMBER + r"))?)?")


def project_reply_decision(outcome, candidate_summary=None):
    """Last outcome and last cached verdict are separate observations.

    No job, account or customer identifier, question, candidate or free-form
    exception is returned. The projection does not query a page or change state.
    """
    result = {"can_send": False}
    if type(outcome) is ReplyOutcome:
        result["last_status"] = outcome.status if type(outcome.status) is str and outcome.status in _STATUSES else "UNREPORTED"
        result["last_reason"] = outcome.reason if type(outcome.reason) is str and outcome.reason in _REASONS else "UNREPORTED"
    if type(candidate_summary) is str and 0 < len(candidate_summary) <= 1000:
        # Parse only our fixed advisory marker; never export arbitrary model
        # prose. The diagnostic projection itself remains non-authoritative.
        for availability in ("available", "unavailable"):
            suffix = f"; jve_advisory={availability}; send_gate=not_used"
            if candidate_summary.endswith(suffix):
                candidate_summary = candidate_summary[:-len(suffix)]
                result["jve_mode"] = "advisory"
                result["jve_blocks_send"] = False
                result["last_candidate_verdict"] = {"available": availability == "available"}
                break
        if candidate_summary.startswith("jev_unavailable(") and candidate_summary.endswith(")"):
            result["last_candidate_verdict"] = {"available": False}
        else:
            match = _SUMMARY.fullmatch(candidate_summary)
            if match and match["intent"] in _INTENTS and (match["gate"] is None or match["gate"] in _GATES):
                verdict, valid = {"available": True, "intent": match["intent"]}, True
                for field, upper in (("intent_conf", 1), ("auto", 1), ("anger", 2), ("refund_risk", 1)):
                    if match[field] == "?":
                        continue
                    number = float(match[field])
                    if not math.isfinite(number) or not 0 <= number <= upper:
                        valid = False
                        break
                    verdict[field] = number
                if match["gate"]:
                    argument = match["argument"]
                    if match["gate"] == "risk_intent" and argument not in _INTENTS:
                        valid = False
                    elif argument and match["gate"] != "risk_intent" and argument not in {"None", "?"}:
                        try:
                            number = float(argument)
                            valid = valid and math.isfinite(number) and 0 <= number <= (2 if match["gate"] == "angry_customer" else 1)
                        except ValueError:
                            valid = False
                    verdict["gate"] = match["gate"]
                if valid:
                    result["last_candidate_verdict"] = verdict
    return result if len(result) > 1 else None
