"""Strict DOM-only adapters evaluated on an already-owned QWebEnginePage.

There are deliberately no guessed production selectors. A host supplies an
evidence-backed profile after checking the native platform DOM. Local names,
timestamps, profile directories and URL matches are never platform identities.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import time
import uuid
from typing import Any

SCHEMA_VERSION = 1


def dispatch_lease_ms() -> int:
    """抖音 SDK 发送脚本的租约时长（毫秒）。

    租约约束「脚本生成后多久内必须执行」，防旧脚本在页面上下文变化后
    仍被注入。默认 5 秒；但页面冷启动慢（大量积压会话）时，脚本从生成到
    被 Qt 队列真正执行常超过 5 秒，导致第一次发送就被 SDK_SEND_LEASE_EXPIRED
    拦下、店铺进入 STOP_UNVERIFIED 锁死。可经 PDD_DISPATCH_LEASE_MS 延长；
    脚本内还有 same(snapshot) 内容校验兜底，延长租约不降低安全性。
    """
    try:
        return max(5000, int(os.environ.get("PDD_DISPATCH_LEASE_MS", "60000")))
    except ValueError:
        return 60000
IDENTITY_FIELDS = ("shop_id", "operator_id", "customer_id", "conversation_id")
PLATFORM_ROUTES = {
    "pinduoduo": {"host": "mms.pinduoduo.com", "path": "/chat-merchant/index.html"},
    "douyin": {"host": "im.jinritemai.com", "path": "/pc_seller_v2/main/workspace"},
    # 2026-11-18 快手（快语客服工作台）：聊天页独立于 s.kwaixiaodian.com
    # 商家后台（后者仅外壳/管理页），实际收发在 im.kwaixiaodian.com/pc。
    "kuaishou": {"host": "im.kwaixiaodian.com", "path": "/pc"},
    # 2026-11-18 微信小店：/shop 宽匹配（后台壳与 /shop/kf 客服页同域），
    # reader 在后台首页如实 CONVERSATION_NOT_OPEN，fleet 周期重试。
    "weixin_store": {"host": "store.weixin.qq.com", "path": "/shop"},
    # 2026-11-20 小红书：真实工作台在千帆客服工作台客户端内
    # （walle.xiaohongshu.com/cstools/seller/...），页面由 CDP 托管通道接管，
    # 此路由仅用于平台识别与诊断展示。
    "xiaohongshu": {"host": "walle.xiaohongshu.com", "path": "/cstools"},
}
DEFAULT_PROFILES = {
    "pinduoduo": {"verified": True, "read_only": False, "reader": "pdd_native_delivery",
        "allow_send": True, "send_protocol": "single",
        "revision": "pdd-native-20261025-v1-embedded-page",
        "evidence": "Embedded mms.pinduoduo.com/chat-merchant/index.html page DOM measured live (temp/cdp_pdd_probe*.py): account identity from window.global_mall_id (shop) and window.uid (operator); target conversation from the active .chat-item-box data-random prefix and #app.__vue__.$store.state.chatList record (userInfo.uid == conv, lastMessage.msg_id); composer textarea#replyTextarea; send control DIV.send-btn or BUTTON.el-button carrying the text 发送. This is a send-type profile: page-internal delivery only, never auto-clicked against a real buyer without explicit per-operation authorization."},
    "douyin": {"verified": True, "read_only": True, "reader": "douyin_native_mst_v1",
        "revision": "douyin-native-mst-20261023-v4-self-scroll",
        "evidence": "temp/onedesk-rea/live-schema/douyin-deep.json, douyin-live-account-acceptance.json; temp/onedesk-rea/fiber-current-diagnosis/observation.json; temp/onedesk-rea/reception-semantics-live-20261022/owned-scroll-geometry-v32-result.json and owned-reader-position-v33-result.json; independent account identity and committed current-root/MST sources; native message list itself is a verified scroll viewport; geometry, official model tail and render-pending guards remain independent; default remains read-only (production_profile upgrades to send-capable only after live identity_verified=True)"},
    # 2026-11-18 快手快语：与 pinduoduo 同款 send-type profile（内嵌页
    # 单段发送）。DOM 实测证据（temp/_ks_deep.py/_ks_dir.py/_ks_ids.py，
    # 2026-11-18 CDP 实测 im.kwaixiaodian.com/pc）：消息根 div id=
    # "0_<buyerUid>_<sellerUid>_<seq>" 且 lrWrapper 携带 __isMine/__notMe
    # 方向类；正文在 [class*=messageFromText]；会话卡 SessionBaseCard-
    # Static（头像 URL 内嵌买家 uid）；composer .ql-editor（Quill）+
    # button.ant-btn-primary"发送"；身份接口 /gateway/business/cs/
    # solution/login/user/info/get 返回 {userId,shopId,shopName,role}
    # （实测 shopId=4610051369）。单段发送含 baseline 漂移守卫。
    "kuaishou": {"verified": True, "read_only": False, "reader": "pdd_native_delivery",
        "allow_send": True, "send_protocol": "single",
        "revision": "kuaishou-native-20261118-v1-embedded-page",
        "evidence": "Embedded im.kwaixiaodian.com/pc (快语客服工作台) page DOM measured live (temp/_ks_*.py): account identity from same-origin /gateway/business/cs/solution/login/user/info/get (userId/shopId); message roots div[id='0_<buyer>_<seller>_<seq>'] with direction classes __isMine/__notMe; composer .ql-editor + button.ant-btn-primary; send-type profile, page-internal delivery only."},
    # 2026-11-18 微信小店：与 pinduoduo 同款 send-type profile（内嵌页单段
    # 发送）。DOM 实测证据（temp/_wx_dom.py/_wx_deep.py/_wx_msgs.py，
    # 2026-11-18 CDP 实测 store.weixin.qq.com/shop/kf）：消息根 div.msg
    # [id=雪花ID][data-type=1]（24=系统提示不进事件）；方向由内层
    # .message-item 的 justify-end（卖家）与默认（买家）区分；正文在气泡
    # [id^=msg_]；会话卡 li.session-item-container[data-room-id]（打开的
    # 会话 = .session-list-card.current）；composer 原生 textarea#
    # input-textarea + button.weui-desktop-btn"发送"；身份 = window.
    # __INITIAL_STATE__（acctInfo.appId = 店铺 APPID、kfInfo.openid =
    # 客服）同步可读。单段发送含 baseline 漂移守卫。
    "weixin_store": {"verified": True, "read_only": False, "reader": "pdd_native_delivery",
        "allow_send": True, "send_protocol": "single",
        "revision": "weixin-store-native-20261118-v1-embedded-page",
        "evidence": "Embedded store.weixin.qq.com/shop/kf page DOM measured live (temp/_wx_*.py): account identity from window.__INITIAL_STATE__ (acctInfo.appId, kfInfo.openid); message roots div.msg[id=<snowflake>][data-type=1] with direction via .message-item justify-end; session cards li.session-item-container[data-room-id]; composer textarea#input-textarea + button.weui-desktop-btn; send-type profile, page-internal delivery only."},
    # 2026-11-21 小红书（千帆客服工作台，外部 Electron 客户端 + CDP 托管）：
    # 该工作台**没有 QtWebEngine 页面**（walle/cstools 在普通浏览器里渲染空白，
    # 依赖 Electron preload），因此没有可声明的 DOM 选择器契约；读取由
    # core/reception_xiaohongshu_native_ingress.js 经 CDP evaluate 完成。
    # 发送脚本（snapshot/send 的页面内实现）尚未接入 store 管道，所以这里只声明
    # **只读观察**：controller._capture_scope 需要一份可校验 profile 才允许接管，
    # 而 allow_send=True 会把通用 DOM 脚本交给页面执行 —— 那既错又不安全。
    # 实测证据（2026-11-20/21 CDP，scripts/xhs_live_check.py）：工作台
    # walle.xiaohongshu.com/cstools/seller/dashboard；会话项 .chat-item[data-key]；
    # 消息 .message-bubble-carrier[id^=jarvis-msg-]（data-self / data-sender-type
    # 判方向）；输入框 textarea#jarvis-reply-textarea；发送按钮文本「发送」。
    "xiaohongshu": {"verified": True, "read_only": True, "allow_send": False,
        "reader": "xhs_cdp_dispatch_v1", "send_protocol": "cdp_script_v1",
        "revision": "xiaohongshu-cdp-20261121-v1-read-only",
        "evidence": "CDP-managed Electron client (千帆客服工作台 v1.2.6, Chrome/128): workspace walle.xiaohongshu.com/cstools/seller/dashboard measured live; session items .chat-item[data-key]; messages .message-bubble-carrier[id^=jarvis-msg-] with data-self/data-sender-type direction; composer textarea#jarvis-reply-textarea and 发送 button. No QtWebEngine page exists (SPA depends on Electron preload), so no DOM selector contract is claimed; reading uses core/reception_xiaohongshu_native_ingress.js over CDP. Read-only until a snapshot/send script is wired and verified."},
    # 2026-11-23 淘宝/天猫（千牛）：聊天工作台是千牛客户端内嵌 H5
    # market.m.taobao.com/app/crs-qn/Intelligent-customer-service/index.html
    # （客户端日志实测）；网页版可在本应用浏览器打开，但当前无登录档案，
    # 未做实机 DOM 测量，故只声明只读识别（同小红书 fail-closed 口径）。
    # 桌面桥路线（qn-client-send，docs/parity/ONEDESK_QN_CLIENT_SEND_INTEL_20261120.md）：
    # CLI 协议已逆向，payload 序列化与 identity 算法（OneDesk AI.dll 混淆）
    # 未逆向，发送 fail-closed（core/reception_qianniu_host.py）。
    "taobao": {"verified": True, "read_only": True, "allow_send": False,
        "reader": "qianniu_imsdk_probe_v1", "send_protocol": "pending_measurement",
        "revision": "qianniu-web-20261123-v1-read-only",
        "evidence": "Chat page URL measured from AliWorkbench 9.52.00N client logs; core/reception_qianniu.py imsdk.invoke read-only probe validated the web page loads; no live DOM contract (no logged-in web session at audit time), so no send selectors claimed. Desktop bridge path documented but fail-closed pending payload/identity RE."},
}
DEFAULT_PROFILES["tmall"] = dict(DEFAULT_PROFILES["taobao"], revision="qianniu-web-20261123-v1-read-only-tmall")

_SOURCE = Path(__file__).with_suffix(".js")

# Embedded Pinduoduo merchant page identity probe. The live merchant/operator
# ids are exposed as window globals (window.global_mall_id is the shop,
# window.uid is the operator; window.global_uid is NOT the operator id). This
# IIFE is a self-contained expression the native_reception probe wrapper can
# evaluate; it stringifies the ids so normalize_account_identity can bind them.
# Missing globals become empty strings and fail closed in normalization.
_PDD_ACCOUNT_IDENTITY_SCRIPT = (
    "(()=>{"
    "const w=(typeof window!=='undefined'&&window)?window:{};"
    "const g=(w.global_mall_id!==undefined&&w.global_mall_id!==null)?String(w.global_mall_id):'';"
    "const u=(w.uid!==undefined&&w.uid!==null)?String(w.uid):'';"
    "return{schema_version:1,platform:'pinduoduo',account_identity_verified:true,"
    "identity:{shop_id:g,operator_id:u},"
    "identity_sources:{shop_id:{kind:'window_descriptor',path:['global_mall_id'],"
    "global_key:'global_mall_id',evidence:'live window.global_mall_id merchant id'},"
    "operator_id:{kind:'window_descriptor',path:['uid'],"
    "global_key:'uid',evidence:'live window.uid operator id'}},"
    "account_state:{login_expired:false,network_error:false},account_diagnostics:[]};"
    "})()"
)

# 2026-11-18 快语身份：快语页面无身份 window 全局（实测 temp/_ks_identity.py
# cookie/localStorage/DOM 均无显式 shopId），同源接口
# /gateway/business/cs/solution/login/user/info/get 返回 {userId,shopId,
# shopName,role}。该接口是异步 fetch——身份表达式必须同步返回，因此走
# 同步 XHR（QtWebEngine 主线程 evaluate 可用，仅首次调用阻塞一次；结果
# 缓存 window.__vutide_ks_identity__ 供后续同步读取）。
_KS_ACCOUNT_IDENTITY_SCRIPT = (
    "(()=>{"
    "const w=(typeof window!=='undefined'&&window)?window:{};"
    "const TTL=600000,now=Date.now();"
    "const cached=w.__vutide_ks_identity__;"
    "if(cached&&cached.userId&&cached.shopId&&cached.checkedAt&&(now-cached.checkedAt)<=TTL){"
    "return{schema_version:1,platform:'kuaishou',account_identity_verified:true,"
    "identity:{shop_id:String(cached.shopId),operator_id:String(cached.userId)},"
    "identity_sources:{shop_id:{kind:'window_descriptor',path:['__vutide_ks_identity__'],"
    "global_key:'__vutide_ks_identity__',evidence:'cached kuaishou login user info'},"
    "operator_id:{kind:'window_descriptor',path:['__vutide_ks_identity__'],"
    "global_key:'__vutide_ks_identity__',evidence:'cached kuaishou login user info'}},"
    "account_state:{login_expired:false,network_error:false},account_diagnostics:[]};}"
    "try{"
    "const xhr=new XMLHttpRequest();"
    "xhr.open('GET','/gateway/business/cs/solution/login/user/info/get',false);"
    "xhr.withCredentials=true;xhr.send(null);"
    "if(xhr.status!==200){return{schema_version:1,platform:'kuaishou',"
    "account_identity_verified:false,identity:{},identity_sources:{},"
    "account_state:{login_expired:false,network_error:true},"
    "account_diagnostics:['KS_IDENTITY_HTTP_'+xhr.status]};}"
    "const payload=JSON.parse(xhr.responseText);"
    "const data=payload&&payload.data;"
    "if(!data||!data.userId||!data.shopId){return{schema_version:1,platform:'kuaishou',"
    "account_identity_verified:false,identity:{},identity_sources:{},"
    "account_state:{login_expired:true,network_error:false},"
    "account_diagnostics:['KS_IDENTITY_PAYLOAD_INVALID']};}"
    "data.checkedAt=now;w.__vutide_ks_identity__=data;"
    "return{schema_version:1,platform:'kuaishou',account_identity_verified:true,"
    "identity:{shop_id:String(data.shopId),operator_id:String(data.userId)},"
    "identity_sources:{shop_id:{kind:'window_descriptor',path:['__vutide_ks_identity__'],"
    "global_key:'__vutide_ks_identity__',evidence:'live kuaishou login user info'},"
    "operator_id:{kind:'window_descriptor',path:['__vutide_ks_identity__'],"
    "global_key:'__vutide_ks_identity__',evidence:'live kuaishou login user info'}},"
    "account_state:{login_expired:false,network_error:false},account_diagnostics:[]};"
    "}catch(err){"
    "return{schema_version:1,platform:'kuaishou',account_identity_verified:false,"
    "identity:{},identity_sources:{},account_state:{login_expired:false,network_error:true},"
    "account_diagnostics:['KS_IDENTITY_REQUEST_FAILED']};}"
    "})()"
)

# 2026-11-18 微信小店身份：聊天页 window.__INITIAL_STATE__ 同步可读——
# acctInfo.appId 是店铺 APPID（稳定店铺标识），kfInfo.openid 是客服身份
# （实测 temp/_wx_deep.py：appId=wxb8204c7572671fd9、nickName="Geiry"）。
# 缓存 window.__vutide_wx_identity__ 供后续同步读取（TTL 10 分钟）。
_WX_ACCOUNT_IDENTITY_SCRIPT = (
    "(()=>{"
    "const w=(typeof window!=='undefined'&&window)?window:{};"
    "const TTL=600000,now=Date.now();"
    "const cached=w.__vutide_wx_identity__;"
    "if(cached&&cached.shopId&&cached.operatorId&&(now-cached.checkedAt)<=TTL){"
    "return{schema_version:1,platform:'weixin_store',account_identity_verified:true,"
    "identity:{shop_id:String(cached.shopId),operator_id:String(cached.operatorId)},"
    "identity_sources:{shop_id:{kind:'window_descriptor',path:['__vutide_wx_identity__'],"
    "global_key:'__vutide_wx_identity__',evidence:'cached weixin store acctInfo.appId'},"
    "operator_id:{kind:'window_descriptor',path:['__vutide_wx_identity__'],"
    "global_key:'__vutide_wx_identity__',evidence:'cached weixin store kfInfo.openid'}},"
    "account_state:{login_expired:false,network_error:false},account_diagnostics:[]};}"
    "try{"
    "const st=w.__INITIAL_STATE__;"
    "const appId=st&&st.acctInfo&&st.acctInfo.appId;"
    "const openid=st&&st.kfInfo&&st.kfInfo.openid;"
    "if(!appId||!openid){return{schema_version:1,platform:'weixin_store',"
    "account_identity_verified:false,identity:{},identity_sources:{},"
    "account_state:{login_expired:true,network_error:false},"
    "account_diagnostics:['WX_IDENTITY_STATE_MISSING']};}"
    "w.__vutide_wx_identity__={shopId:appId,operatorId:openid,checkedAt:now};"
    "return{schema_version:1,platform:'weixin_store',account_identity_verified:true,"
    "identity:{shop_id:String(appId),operator_id:String(openid)},"
    "identity_sources:{shop_id:{kind:'window_descriptor',path:['__INITIAL_STATE__','acctInfo','appId'],"
    "global_key:'__INITIAL_STATE__',evidence:'live weixin store acctInfo.appId'},"
    "operator_id:{kind:'window_descriptor',path:['__INITIAL_STATE__','kfInfo','openid'],"
    "global_key:'__INITIAL_STATE__',evidence:'live weixin store kfInfo.openid'}},"
    "account_state:{login_expired:false,network_error:false},account_diagnostics:[]};"
    "}catch(err){"
    "return{schema_version:1,platform:'weixin_store',account_identity_verified:false,"
    "identity:{},identity_sources:{},account_state:{login_expired:false,network_error:true},"
    "account_diagnostics:['WX_IDENTITY_STATE_UNREADABLE']};}"
    "})()"
)


def _text(value: Any, limit=512) -> str:
    return value.strip() if isinstance(value, str) and 0 < len(value.strip()) <= limit else ""


def _id(value: Any) -> str:
    value = _text(value, 256)
    if not value or value.lower() in {"0", "null", "undefined", "unknown", "none"}:
        return ""
    return value if not any(ord(char) < 32 for char in value) else ""


def _attribute(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"(?:data-[A-Za-z0-9_-]+|id)", value))


def _identity_source(spec: Any) -> bool:
    if not isinstance(spec, dict):
        return False
    kind = spec.get("kind", "dom_attribute")
    if kind == "dom_attribute":
        return bool(_text(spec.get("selector")) and _attribute(spec.get("attribute")))
    path = spec.get("path")
    if (not isinstance(path, list) or not 1 <= len(path) <= 12
            or not all((isinstance(key, str) and _text(key, 128)
                        and key not in {"__proto__", "prototype", "constructor"})
                       or (isinstance(key, int) and not isinstance(key, bool) and 0 <= key < 10000) for key in path)):
        return False
    if kind == "window_descriptor":
        return bool(_text(spec.get("global_key"), 128))
    if kind == "window_mobx_mst":
        fields = spec.get("mobx_fields")
        return bool(_text(spec.get("global_key"), 128) and isinstance(fields, list) and fields
                    and all(_text(field, 128) for field in fields) and len(fields) <= 6)
    if kind == "react_mobx_mst" and _text(spec.get("selector")):
        return (type(spec.get("ancestor", 0)) is int and 0 <= spec.get("ancestor", 0) <= 12
                and bool(_text(spec.get("mobx_field"), 128)))
    if kind in {"react_props", "react_fiber"} and _text(spec.get("selector")):
        return kind == "react_props" or (type(spec.get("ancestor", 0)) is int and 0 <= spec.get("ancestor", 0) <= 12)
    return False


def validate_profile(profile: Any) -> tuple[dict | None, list[str]]:
    """Validate the host's selector contract; this does not verify a live page."""
    if not isinstance(profile, dict) or profile.get("verified") is not True:
        return None, ["ADAPTER_UNVERIFIED"]
    errors = []
    if not _text(profile.get("evidence"), 2048) or not _text(profile.get("revision"), 128):
        errors.append("PROFILE_EVIDENCE_MISSING")
    if profile.get("reader") in {"douyin_mobx_backing_schema_v1", "douyin_native_mst_v1"}:
        native_send = (profile.get("reader") == "douyin_native_mst_v1" and profile.get("allow_send") is True
                       and (profile.get("send_protocol") == "two_phase_react"
                            or (profile.get("send_protocol") == "native_sdk_v1" and profile.get("read_only") is False)))
        if profile.get("read_only") is not True and not native_send:
            errors.append("NATIVE_READER_SEND_NOT_APPROVED")
        return (None, errors) if errors else (copy.deepcopy(profile), [])
    if profile.get("reader") == "xhs_cdp_dispatch_v1":
        # 2026-11-21 小红书 CDP 托管通道：页面由外部 Electron 客户端持有，没有
        # DOM 选择器契约可校验，读取走 CDP ingress JS。发送脚本尚未接入 store
        # 管道，因此只批准「只读观察」；allow_send 只有在
        # reception_xiaohongshu_snapshot.js 落地并真机验证后才允许为 True。
        if profile.get("read_only") is not True or profile.get("allow_send") is not False:
            errors.append("XHS_CDP_SEND_NOT_VERIFIED")
        return (None, errors) if errors else (copy.deepcopy(profile), [])
    if profile.get("reader") == "pdd_native_delivery":
        # Mirror the douyin native_send approval semantics for the embedded
        # Pinduoduo delivery reader: only an explicit send profile (read_only
        # off, allow_send on, single-phase delivery) is approved. A read-only
        # pdd reader must not exist.
        approved = (profile.get("read_only") is False and profile.get("allow_send") is True
                    and profile.get("send_protocol") == "single")
        if not approved:
            errors.append("PDD_NATIVE_SEND_NOT_APPROVED")
        return (None, errors) if errors else (copy.deepcopy(profile), [])
    if profile.get("read_only") is True:
        if profile.get("reader") not in {"douyin_mobx_backing_schema_v1", "douyin_native_mst_v1"}:
            errors.append("READ_ONLY_READER_UNSUPPORTED")
        return (None, errors) if errors else (copy.deepcopy(profile), [])
    identity = profile.get("identity", {})
    for key in IDENTITY_FIELDS:
        spec = identity.get(key, {}) if isinstance(identity, dict) else {}
        if not _identity_source(spec):
            errors.append("IDENTITY_SELECTOR_MISSING:" + key)
    messages = profile.get("messages", {})
    if not isinstance(messages, dict):
        messages = {}
    if (not _text(messages.get("scope_selector")) or not _text(messages.get("selector"))
            or not _text(messages.get("text_selector"))
            or not all(_attribute(messages.get(key)) for key in ("id_attribute", "direction_attribute", "type_attribute"))
            or messages.get("order") != "oldest_first" or messages.get("id_kind") != "platform"):
        errors.append("MESSAGE_SELECTOR_OR_PROVENANCE_MISSING")
    for key in ("inbound_values", "outbound_values", "text_values"):
        values = messages.get(key)
        if not isinstance(values, list) or not values or not all(_text(value, 128) for value in values):
            errors.append("MESSAGE_VALUES_MISSING:" + key)
    inbound_values, outbound_values = messages.get("inbound_values", ()), messages.get("outbound_values", ())
    if (isinstance(inbound_values, list) and isinstance(outbound_values, list)
            and all(isinstance(value, str) for value in inbound_values + outbound_values)
            and set(inbound_values) & set(outbound_values)):
        errors.append("MESSAGE_DIRECTIONS_OVERLAP")
    latest = profile.get("latest", {})
    if (not isinstance(latest, dict) or not _text(latest.get("selector"))
            or not _attribute(latest.get("attribute")) or not isinstance(latest.get("values"), list)
            or not latest.get("values") or not all(_text(value, 128) for value in latest.get("values", []))):
        errors.append("LATEST_POSITION_PROOF_MISSING")
    for key in ("composer", "send"):
        spec = profile.get(key, {})
        if not isinstance(spec, dict) or not _text(spec.get("selector")):
            errors.append("CONTROL_SELECTOR_MISSING:" + key)
    composer = profile.get("composer", {})
    if not isinstance(composer, dict) or not _text(composer.get("attachments_selector")):
        errors.append("ATTACHMENT_GUARD_MISSING")
    return (None, errors) if errors else (copy.deepcopy(profile), [])


def _script(platform: str, profile: dict | None, mode: str, expected=None, text="", *, focus_only=False, direct_read=False) -> str:
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, diagnostics = validate_profile(selected)
    if mode not in {"snapshot", "account_identity", "staff_followup"} and verified and verified.get("read_only") is True:
        verified, diagnostics = None, ["READ_ONLY_PROFILE_CANNOT_SEND"]
    if platform not in PLATFORM_ROUTES:
        verified, diagnostics = None, ["PLATFORM_UNSUPPORTED"]
    config = {"platform": platform, "route": PLATFORM_ROUTES.get(platform),
              "profile": verified, "diagnostics": diagnostics, "schema_version": SCHEMA_VERSION}
    if platform == "pinduoduo":
        config["pdd_repeat_answer_review"] = True
    if focus_only and platform == "pinduoduo":
        config["skip_remote_goods_history"] = True
    if direct_read:
        config["direct_read"] = True
    arguments = ",".join(json.dumps(value, ensure_ascii=True, allow_nan=False)
                         for value in (config, mode, expected, text))
    readers = {"douyin_mobx_backing_schema_v1": "reception_douyin_probe.js",
               "douyin_native_mst_v1": "reception_douyin_reader.js",
               "pdd_native_delivery": "reception_pinduoduo_snapshot.js"}
    # 2026-11-18 快语复用 pdd_native_delivery 契约名，但 snapshot 实现是
    # 快语自己的文件（Quill 编辑器/快语 DOM）。微信小店同批（原生 textarea
    # + __INITIAL_STATE__ 身份）。
    if platform == "kuaishou" and verified and verified.get("reader") == "pdd_native_delivery":
        readers = dict(readers, pdd_native_delivery="reception_kuaishou_snapshot.js")
    if platform == "weixin_store" and verified and verified.get("reader") == "pdd_native_delivery":
        readers = dict(readers, pdd_native_delivery="reception_weixin_store_snapshot.js")
    source = (_SOURCE.with_name(readers[verified["reader"]]) if verified and verified.get("reader") in readers else _SOURCE)
    if mode == "snapshot" and platform == "douyin" and verified and "sdk_target" in verified:
        return "(" + _target_reader_source() + ")(" + json.dumps(config, ensure_ascii=True, allow_nan=False) + ',"snapshot")'
    script = source.read_text(encoding="utf-8")
    if platform == "pinduoduo":
        from core.reception_media import bind_pdd_video_reader
        script = bind_pdd_video_reader(script)
    return "(" + script + ")(" + arguments + ")"


def sdk_target_profile(profile, scope, message, controller_epoch):
    """Bind an owned dispatch target without changing the selected UI customer."""
    selected, _ = validate_profile(profile)
    if (not selected or selected.get("reader") != "douyin_native_mst_v1"
            or selected.get("send_protocol") != "native_sdk_v1" or scope.platform != "douyin"):
        raise ValueError("native_sdk_target_profile_required")
    prefix = str(controller_epoch) + ":"
    if not scope.document_epoch.startswith(prefix):
        raise ValueError("native_sdk_target_document_required")
    selected["sdk_target"] = {"shop_id": scope.shop_id, "operator_id": scope.operator_id,
        "buyer_id": message.buyer_id, "conversation_id": message.conversation_id,
        "document_epoch": scope.document_epoch[len(prefix):], "source_message_id": message.message_id}
    return selected


def _target_reader_source():
    target = _SOURCE.with_name("reception_douyin_target.js").read_text(encoding="utf-8")
    account = _SOURCE.with_name("reception_douyin_reader.js").read_text(encoding="utf-8")
    return "function(cfg,mode){return (" + target + ")(cfg,mode,function(){return (" + account + ")(cfg,'account_identity');});}"


def build_snapshot_script(platform: str, profile: dict | None = None) -> str:
    """Read only the held page's current native conversation; never select one."""
    return _script(platform, profile, "snapshot")


def build_staff_followup_watch(target, reader):
    """Bind the operator gesture to the read-only platform evidence for the current page."""
    arguments = [json.dumps(target, ensure_ascii=True), "function(){return " + reader + ";}"]
    if target["platform"] == "pinduoduo":
        for filename in ("reception_pdd_receipt_reconcile.js", "reception_pdd_staff_history.js"):
            arguments.append("(" + _SOURCE.with_name(filename).read_text(encoding="utf-8").strip() + ")")
    watcher = _SOURCE.with_name("reception_followup_watch.js").read_text(encoding="utf-8")
    return "(" + watcher + ")(" + ",".join(arguments) + ")"


def build_staff_followup_snapshot(platform, profile):
    if platform == "pinduoduo":
        return _script(platform, profile, "staff_followup", focus_only=True)
    return build_focus_snapshot_script(platform, profile)


def build_focus_snapshot_script(platform: str, profile: dict | None = None, *, pdd_panel_source=None, direct_read=None) -> str:
    """Verify selection without fetching product history inside the focus lease.

    direct_read（拼多多不聚焦直读）：传 {buyer_id, conversation_id, message_id}，
    让 snapshot 脚本在目标会话不在 chatList 时用 ingress 的 held（/plateau/chat/list
    直读 + historyTailMatches 校验）替代 record，避免聚焦点击。
    """
    expected = None
    if platform == "pinduoduo" and _id(pdd_panel_source):
        expected = {"pdd_panel_source": pdd_panel_source}
    if direct_read is not None:
        expected = dict(expected or {}, **direct_read)
    return _script(platform, profile, "snapshot", expected=expected, focus_only=True, direct_read=direct_read is not None)


def build_douyin_attempt_read_script(profile, context, *, refresh_missing_history=False):
    """Read one recorded conversation from the held page without selecting it."""
    verified, _ = validate_profile(profile)
    if (not verified or verified.get("reader") != "douyin_native_mst_v1"
            or verified.get("send_protocol") != "native_sdk_v1" or context.get("platform") != "douyin"):
        raise ValueError("douyin_attempt_read_profile_required")
    target = {"shop_id": context.get("shop_id"), "operator_id": context.get("operator_id"),
              "buyer_id": context.get("customer_id"), "conversation_id": context.get("conversation_id"),
              "source_message_id": context.get("source_message_id")}
    if not all(_id(value) for value in target.values()):
        raise ValueError("douyin_attempt_read_target_required")
    config = {"platform": "douyin", "schema_version": SCHEMA_VERSION,
              "profile": dict(verified, sdk_target=target, read_only=True, allow_send=False,
                              receipt_history=True, refresh_missing_history=refresh_missing_history is True)}
    account = build_account_identity_script("douyin", verified)
    dispatch_nonce = context.get("dispatch_nonce")
    sdk_receipt = "null"
    if dispatch_nonce is not None:
        document_epoch = context.get("document_epoch")
        if type(dispatch_nonce) is not str or not re.fullmatch(r"[0-9a-f]{32}", dispatch_nonce) or not _id(document_epoch):
            raise ValueError("douyin_attempt_sdk_binding_invalid")
        sdk_receipt = """((nonce,epoch)=>{
          if(before.document_epoch!==epoch)return null;
          const data=(o,k)=>o&&Object.getOwnPropertyDescriptor(o,k)?.value;
          const state=data(window,'__jveNativeSdkSendV1'), records=data(state,'records');
          if(data(state,'version')!==1||!(records instanceof Map))return null;
          const record=Map.prototype.get.call(records,nonce), id=data(record,'sdk_receipt_id');
          if(data(record,'status')!=='SENT_UNVERIFIED'||data(record,'sdk_outcome')!=='fulfilled'||
              typeof id!=='string'||id.length===0||id.length>256)return null;
          return {dispatch_nonce:nonce,outgoing_message_id:id};
        })(%s,%s)""" % (json.dumps(dispatch_nonce), json.dumps(document_epoch))
    return ("/* readonly_douyin_attempt */(()=>{const cfg="
            + json.dumps(config, ensure_ascii=True, allow_nan=False)
            + ";const identity=()=>({account:(" + account + "),document_epoch:String(performance.timeOrigin)});"
            + "const before=identity();cfg.profile.sdk_target.document_epoch=before.document_epoch;"
            + "const snapshot=(" + _target_reader_source() + ")(cfg,'snapshot');"
            + "const sdk_receipt=" + sdk_receipt + ";"
            + "return {before,snapshot,sdk_receipt,after:identity()};})()")


def build_pdd_confirmation_script(expected_snapshot: dict, text: str, profile: dict | None = None) -> str:
    """Poll fresh same-origin history for the page's existing PDD send attempt."""
    selected, _ = validate_profile(DEFAULT_PROFILES["pinduoduo"] if profile is None else profile)
    expected = normalize_snapshot(expected_snapshot, "pinduoduo")
    if (not selected or selected.get("reader") != "pdd_native_delivery" or not expected["replyable"]
            or not isinstance(text, str) or not text.strip() or len(text) > 800):
        return _blocked_script("PDD_CONFIRMATION_CONTEXT_INVALID")
    from core.reception_media import bind_pdd_video_reader
    source = bind_pdd_video_reader(_SOURCE.with_name("reception_pinduoduo_confirmation.js").read_text("utf-8"))
    return "(" + source + ")(" + json.dumps(expected, ensure_ascii=True, allow_nan=False) + "," + json.dumps(text, ensure_ascii=True) + ",()=>" + build_account_identity_script("pinduoduo", selected) + ")"


# 2026-11-20 小红书（千帆客服工作台 walle.xiaohongshu.com/cstools）账号身份。
# 该页面没有稳定的 window 全局账号对象（实测：无 __INITIAL_STATE__ 可读店铺
# ID），店铺名是客户端唯一稳定标识：document.title 形如 "Cat World-工作台"。
# 读不到名字时如实返回 account_identity_verified=false，由调用方判定未登录。
_XHS_ACCOUNT_IDENTITY_SCRIPT = (
    "(()=>{"
    "try{"
    "const name=(()=>{"
    "const el=document.querySelector('.farmer-chat__left [class*=shop-name]')"
    "||document.querySelector('.chat-box-top-bar [class*=name]');"
    "if(el){const t=(el.textContent||'').trim();if(t)return t;}"
    "const title=(document.title||'');"
    "return (title.split('-')[0]||'').trim();"
    "})();"
    "if(!name){return{schema_version:1,platform:'xiaohongshu',"
    "account_identity_verified:false,identity:{},identity_sources:{},"
    "account_state:{login_expired:true,network_error:false},"
    "account_diagnostics:['XHS_IDENTITY_NAME_MISSING']};}"
    "return{schema_version:1,platform:'xiaohongshu',"
    "account_identity_verified:true,"
    "identity:{shop_id:name,operator_id:'xhs:'+name},"
    "identity_sources:{shop_id:{kind:'dom_text',path:['document.title'],"
    "evidence:'千帆客服工作台店铺名'},"
    "operator_id:{kind:'derived',path:[],evidence:'xhs:<shop>'}},"
    "account_state:{login_expired:false,network_error:false},"
    "account_diagnostics:[]};"
    "}catch(e){return{schema_version:1,platform:'xiaohongshu',"
    "account_identity_verified:false,identity:{},identity_sources:{},"
    "account_state:{login_expired:false,network_error:true},"
    "account_diagnostics:['XHS_IDENTITY_ERROR']};}"
    "})()"
)


def build_account_identity_script(platform: str, profile: dict | None = None) -> str:
    """Current account only. No conversation lookup or customer content read."""
    if platform == "pinduoduo":
        # The embedded merchant page itself is the identity source: read the
        # live window globals directly instead of returning an unverified stub.
        return _PDD_ACCOUNT_IDENTITY_SCRIPT
    if platform == "kuaishou":
        # 2026-11-18 快语身份：同源 login/user/info/get（同步 XHR + 缓存，
        # 见 _KS_ACCOUNT_IDENTITY_SCRIPT 注释）。
        return _KS_ACCOUNT_IDENTITY_SCRIPT
    if platform == "weixin_store":
        # 2026-11-18 微信小店身份：__INITIAL_STATE__（acctInfo.appId +
        # kfInfo.openid，同步可读，见 _WX_ACCOUNT_IDENTITY_SCRIPT 注释）。
        return _WX_ACCOUNT_IDENTITY_SCRIPT
    if platform == "xiaohongshu":
        # 2026-11-20 小红书（千帆客服工作台 Electron 页面）：该页面没有稳定的
        # window 账号全局对象，店铺名是客户端唯一稳定标识（实测 title 形如
        # "Cat World-工作台"，左侧亦渲染店铺名节点）。
        return _XHS_ACCOUNT_IDENTITY_SCRIPT
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, _ = validate_profile(selected)
    if platform == "douyin" and verified and verified.get("reader") == "douyin_native_mst_v1":
        return _script(platform, profile, "account_identity")
    return "(" + json.dumps({"schema_version": SCHEMA_VERSION, "platform": platform,
        "account_identity_verified": False, "identity": {}, "identity_sources": {}, "account_state": {},
        "account_diagnostics": ["ACCOUNT_ADAPTER_UNVERIFIED"]}) + ")"


def normalize_account_identity(raw: Any, platform: str) -> dict:
    data = raw if isinstance(raw, dict) else {}
    errors = list(data.get("account_diagnostics", [])) if isinstance(data.get("account_diagnostics"), list) else []
    if data.get("schema_version") != SCHEMA_VERSION or data.get("platform") != platform:
        errors.append("ACCOUNT_SCHEMA_OR_PLATFORM_MISMATCH")
    identity = data.get("identity", {}) if isinstance(data.get("identity"), dict) else {}
    sources = data.get("identity_sources", {}) if isinstance(data.get("identity_sources"), dict) else {}
    shop_id, user_id = _id(identity.get("shop_id")), _id(identity.get("operator_id"))
    for key, value in (("shop_id", shop_id), ("operator_id", user_id)):
        source = sources.get(key, {})
        if not value or not _identity_source(source) or not _text(source.get("evidence"), 2048):
            errors.append("ACCOUNT_IDENTITY_SOURCE_UNVERIFIED:" + key)
    state = data.get("account_state", {}) if isinstance(data.get("account_state"), dict) else {}
    if state.get("login_expired") is not False:
        errors.append("ACCOUNT_LOGIN_STATE_UNVERIFIED")
    if state.get("network_error") is not False:
        errors.append("ACCOUNT_NETWORK_STATE_UNVERIFIED")
    return {"verified": bool(data.get("account_identity_verified") is True and not errors),
            "shop_id": shop_id, "user_id": user_id, "diagnostics": sorted(set(str(error) for error in errors))}


def _normalize_history(rows: Any, conversation_id: str, inbound_id: str) -> list[dict]:
    """Keep optional context separate from the verified send/receipt frame."""
    if not isinstance(rows, list) or len(rows) > 1000 or not conversation_id:
        return []
    by_id, conflicts = {}, set()
    for row in rows:
        if (not isinstance(row, dict) or row.get("conversation_id") != conversation_id
                or row.get("id_kind", "platform") != "platform" or row.get("kind") != "text"
                or row.get("direction") not in ("inbound", "outbound")):
            continue
        message_id = _id(row.get("message_id"))
        text = _text(row.get("text"), 20000)
        if not message_id or message_id != row.get("message_id") or message_id == inbound_id or not text:
            continue
        entry = {"message_id": message_id, "conversation_id": conversation_id,
                 "direction": row["direction"], "text": text, "kind": "text"}
        if by_id.setdefault(message_id, entry) != entry:
            conflicts.add(message_id)
    return [entry for message_id, entry in by_id.items() if message_id not in conflicts][-12:]


def normalize_snapshot(raw: Any, platform: str) -> dict:
    """Fail closed on incomplete/ambiguous IDs, baselines or source metadata."""
    data = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    errors = list(data.get("diagnostics", [])) if isinstance(data.get("diagnostics"), list) else []
    if data.get("schema_version") != SCHEMA_VERSION or data.get("platform") != platform:
        errors.append("SNAPSHOT_SCHEMA_OR_PLATFORM_MISMATCH")
    if data.get("adapter_verified") is not True:
        errors.append("ADAPTER_UNVERIFIED")
    identity = data.get("identity") if isinstance(data.get("identity"), dict) else {}
    sources = data.get("identity_sources") if isinstance(data.get("identity_sources"), dict) else {}
    for key in IDENTITY_FIELDS:
        value = _id(identity.get(key))
        source = sources.get(key, {})
        if (not value or not _identity_source(source)
                or not _text(source.get("evidence"), 2048)):
            errors.append("IDENTITY_UNVERIFIED:" + key)
        identity[key] = value
        data[key] = value
    messages = data.get("messages", [])
    if not isinstance(messages, list) or len(messages) > 1000:
        messages = []
        errors.append("MESSAGES_INVALID")
    seen = set()
    for message in messages:
        if not isinstance(message, dict):
            errors.append("MESSAGE_INVALID")
            continue
        message_id = _id(message.get("message_id"))
        if (not message_id or message_id in seen or message.get("id_kind") != "platform"
                or message.get("direction") not in {"inbound", "outbound", "system"}
                or message.get("conversation_id") != identity.get("conversation_id")):
            errors.append("MESSAGE_ID_DIRECTION_OR_CONTEXT_UNVERIFIED")
        seen.add(message_id)
        if not isinstance(message.get("text"), str) or len(message.get("text", "")) > 20000:
            errors.append("MESSAGE_TEXT_INVALID")
        if message.get("kind") == "video" and (platform != "pinduoduo" or message.get("text") != "[视频]"
                or message.get("direction") != "inbound" or message.get("image_url")):
            errors.append("MESSAGE_VIDEO_SOURCE_UNVERIFIED")
        if message.get("kind") == "image":
            from core.reception_media import observed_image_url
            if (message.get("direction") != "inbound" or not observed_image_url(
                    platform, "image", message.get("text"), message.get("image_url"))):
                errors.append("MESSAGE_IMAGE_REFERENCE_UNVERIFIED")
    baseline = data.get("baseline") if isinstance(data.get("baseline"), dict) else {}
    ids = [message.get("message_id") for message in messages if isinstance(message, dict)]
    inbound = next((message for message in reversed(messages)
                    if isinstance(message, dict) and message.get("direction") == "inbound"), None)
    latest = messages[-1] if messages and isinstance(messages[-1], dict) else None
    if (not _text(baseline.get("document_epoch"), 128) or baseline.get("message_ids") != ids
            or baseline.get("latest_message_id") != (latest or {}).get("message_id", "")
            or baseline.get("latest_inbound_id") != (inbound or {}).get("message_id", "")
            or baseline.get("latest_inbound_text") != (inbound or {}).get("text", "")
            or baseline.get("latest_inbound_kind") != (inbound or {}).get("kind", "")):
        errors.append("BASELINE_INVALID")
    if (inbound or {}).get("kind") == "image" and baseline.get("latest_inbound_image_url") != inbound.get("image_url"):
        errors.append("BASELINE_IMAGE_REFERENCE_INVALID")
    if data.get("latest_inbound") != inbound:
        errors.append("LATEST_INBOUND_MISMATCH")
    if "model_message_ids" in baseline:
        model_ids = baseline.get("model_message_ids")
        if (not isinstance(model_ids, list) or len(model_ids) > 1000
                or any(not isinstance(value, str) or (value and _id(value) != value) for value in model_ids)
                or type(baseline.get("model_count")) is not int or baseline["model_count"] != len(model_ids)
                or baseline.get("tail_server_id") != (model_ids[-1] if model_ids else "")
                or any(value not in model_ids for value in ids)):
            errors.append("MODEL_BASELINE_INVALID")
    data.update(identity=identity, identity_sources=sources, messages=messages, baseline=baseline,
                latest_inbound=inbound, latest_message=latest)
    if "history" in data:
        data["history"] = _normalize_history(data["history"], identity["conversation_id"],
                                             (inbound or {}).get("message_id", ""))
    account_errors = list(data.get("account_diagnostics", [])) if isinstance(data.get("account_diagnostics"), list) else []
    for key in ("shop_id", "operator_id"):
        if not _id(identity.get(key)) or not _identity_source(sources.get(key)):
            account_errors.append("ACCOUNT_IDENTITY_UNVERIFIED:" + key)
    account_state = data.get("account_state", {}) if isinstance(data.get("account_state"), dict) else {}
    if account_state.get("login_expired") is not False:
        account_errors.append("ACCOUNT_LOGIN_STATE_UNVERIFIED")
    if account_state.get("network_error") is not False:
        account_errors.append("ACCOUNT_NETWORK_STATE_UNVERIFIED")
    data["account_diagnostics"] = sorted(set(str(error) for error in account_errors))
    data["account_identity_verified"] = bool(data.get("account_identity_verified") is True and not account_errors)
    data["diagnostics"] = sorted(set(str(error) for error in errors))
    # card_reply 是「系统卡尾收尾」的显式标记（由 store 控制器按 kind 注入）。
    # 收尾放行与「回复买家消息」不同：尾部是平台系统卡时，JS 层 replyable 与
    # inbound==latest 天然为 False，故收尾只用「会话打开 + 可发送 + 尾部确为
    # 系统卡 + 有买家消息」判定，不污染普通回复（伪造/变体卡仍是 blocked）。
    # pending_reply_signoff 是「官方预警权威收尾」的显式授权标记（由 store
    # 控制器按 pending ticket 注入）。官方预警候选的消息尾通常是商家配置的
    # 平台自动回复/机器人代答（不构成人工回复，平台仍要求回复），且最后
    # 买家消息可能是 [图片] 占位等 unverified 形态。收尾判定只要求「会话
    # 打开 + 可发送 + at_latest + 最后买家消息有文本」；live 与 expected 的
    # 页面一致性由 SDK 脚本 same() baseline 钉死，普通回复不受影响。
    if data.get("pending_reply_signoff") is True:
        data["replyable"] = bool(not data["diagnostics"]
            and data.get("at_latest") is True and data.get("composer_empty") is True
            and data.get("send_enabled") is True and latest is not None and inbound is not None
            and _text(inbound.get("text"), 20000))
    elif data.get("card_reply") is True:
        data["replyable"] = bool(not data["diagnostics"]
            and data.get("composer_empty") is True and data.get("send_enabled") is True
            and latest is not None and latest.get("direction") == "system"
            and inbound is not None and inbound.get("kind") in {"text", "image"}
            and _text(inbound.get("text"), 20000))
    else:
        data["replyable"] = bool(not data["diagnostics"] and data.get("replyable") is True
            and data.get("at_latest") is True and data.get("composer_empty") is True
            and data.get("send_enabled") is True and latest and inbound == latest
            and latest.get("kind") in {"text", "image", "video"} and _text(latest.get("text"), 20000))
    return data


def _build_send_script(platform: str, expected_snapshot: dict, text: str,
                       profile: dict | None, dispatch_nonce: str | None, mode: str) -> str:
    if send_protocol(platform, profile) == "native_sdk_v1":
        return build_sdk_send_script(platform, expected_snapshot, text, profile, dispatch_nonce=dispatch_nonce)
    if send_protocol(platform, profile) == "two_phase_react":
        return _blocked_script("TWO_PHASE_REACT_REQUIRED")
    expected = normalize_snapshot(expected_snapshot, platform)
    # Only this native reader declares the additional account-state contract.
    # Generic selector profiles predate it and must retain their own contract.
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, _ = validate_profile(selected)
    if (platform in {"pinduoduo", "kuaishou", "weixin_store"}
            and verified and verified.get("reader") == "pdd_native_delivery"
            and expected["account_identity_verified"] is not True):
        return _blocked_script("EXPECTED_SNAPSHOT_OR_TEXT_INVALID")
    if not expected["replyable"] or not isinstance(text, str) or not text.strip() or len(text) > 2000 or "\x00" in text:
        return "(" + json.dumps({"status": "BLOCKED", "submitted": False, "confirmed": False,
                           "diagnostics": ["EXPECTED_SNAPSHOT_OR_TEXT_INVALID"]}) + ")"
    # Dispatch is the cross-process commit boundary. UI pause cannot retract an
    # already queued renderer command. Bound its lifetime and make the command
    # single use in the current document; callers retain SENT_UNVERIFIED once
    # they hand it to the renderer, including cancellation/timeout afterward.
    issued_ms = int(time.time() * 1000)
    nonce = dispatch_nonce if dispatch_nonce is not None else uuid.uuid4().hex
    if not isinstance(nonce, str) or re.fullmatch(r"[0-9a-f]{32}", nonce) is None:
        raise ValueError("invalid_dispatch_nonce")
    expected["dispatch_lease"] = {"nonce": nonce,
                                 "issued_ms": issued_ms, "expires_ms": issued_ms + 5000}
    return _script(platform, profile, mode, expected, text)


def build_send_script(platform: str, expected_snapshot: dict, text: str,
                      profile: dict | None = None, *, dispatch_nonce: str | None = None) -> str:
    return _build_send_script(platform, expected_snapshot, text, profile, dispatch_nonce, "send")


def build_kuaishou_send_prepare_script(platform: str, expected_snapshot: dict, text: str,
                                       profile: dict | None = None, *, dispatch_nonce: str | None = None) -> str:
    # 2026-11-22 快语两步发送第一步：前置校验 + 填入编辑器，返回 PREPARED。
    # 注意：不能复用抖音 native_sdk_v1 的 build_send_prepare_script（同名），
    # 否则 Python 后定义覆盖先定义、快语会拿到抖音的 _native_phase_script 而
    # 返回 NATIVE_SEND_PLATFORM_UNSUPPORTED。
    return _build_send_script(platform, expected_snapshot, text, profile, dispatch_nonce, "send_prepare")


def build_kuaishou_send_commit_script(platform: str, expected_snapshot: dict, text: str,
                                      profile: dict | None = None, *, dispatch_nonce: str | None = None) -> str:
    # 2026-11-22 快语两步发送第二步：组合点击发送按钮，返回 SENT_UNVERIFIED。
    return _build_send_script(platform, expected_snapshot, text, profile, dispatch_nonce, "send_commit")


def send_protocol(platform: str, profile: dict | None = None) -> str:
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, _ = validate_profile(selected)
    if (platform == "douyin" and verified and verified.get("reader") == "douyin_native_mst_v1"
            and verified.get("read_only") is False and verified.get("allow_send") is True
            and verified.get("send_protocol") == "native_sdk_v1"):
        return "native_sdk_v1"
    return "two_phase_react" if platform == "douyin" and isinstance(selected, dict) and selected.get("reader") == "douyin_native_mst_v1" else "single"


def build_pdd_native_input_result_script(nonce: str, *, abort: bool = False) -> str:
    """Read the held document's exact native-input transaction; never send."""
    if not isinstance(nonce, str) or re.fullmatch(r"[0-9a-f]{32}", nonce) is None:
        raise ValueError("invalid_dispatch_nonce")
    return """(()=>{
      const nonce=%s, attempts=window.__duoduo_pdd_send_attempts_v1__;
      const attempt=attempts instanceof Map?attempts.get(nonce):null;
      if(!attempt||attempt.input_method!=='owned_qt_enter_v1')return null;
      if(%s&&attempt.status==='prepared')attempt.cancel('SEND_NATIVE_CANCELLED');
      if(attempt.status==='submitted')return {status:'SENT_UNVERIFIED',submitted:true,
        confirmed:false,dispatch_nonce:nonce,input_method:'owned_qt_enter_v1',diagnostics:[]};
      if(attempt.status==='blocked')return {status:'BLOCKED',submitted:false,confirmed:false,
        side_effect_started:false,dispatch_nonce:nonce,diagnostics:[attempt.reason]};
      return {status:'PREPARED_NATIVE_INPUT',submitted:false,confirmed:false,
        dispatch_nonce:nonce,side_effect_started:false,diagnostics:[]};
    })()""" % (json.dumps(nonce), "true" if abort else "false")


def _blocked_script(reason: str) -> str:
    return "(" + json.dumps({"status": "BLOCKED", "submitted": False, "confirmed": False,
                              "diagnostics": [reason]}) + ")"


def _sdk_script(platform: str, mode: str, payload: Any, text: str, profile: dict | None) -> str:
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, _ = validate_profile(selected)
    if platform != "douyin" or not verified or verified.get("reader") != "douyin_native_mst_v1":
        return _blocked_script("SDK_PROFILE_UNVERIFIED")
    if mode in {"send", "preflight"} and send_protocol(platform, verified) != "native_sdk_v1":
        return _blocked_script("SDK_SEND_NOT_APPROVED")
    now_ms = int(time.time() * 1000)
    lease_ms = dispatch_lease_ms()
    config = {"platform": platform, "profile": verified, "schema_version": SCHEMA_VERSION,
              "issued_ms": now_ms, "expires_ms": now_ms + lease_ms, "lease_ms": lease_ms}
    arguments = ",".join(json.dumps(value, ensure_ascii=True, allow_nan=False)
                         for value in (config, mode, payload, text))
    source = _SOURCE.with_name("reception_douyin_sdk_send.js").read_text(encoding="utf-8")
    reader = (_target_reader_source() if "sdk_target" in verified else
              _SOURCE.with_name("reception_douyin_reader.js").read_text(encoding="utf-8"))
    return "(" + source + ")(" + arguments + ",(" + reader + "))"


def build_sdk_send_probe_script(platform: str, profile: dict | None = None) -> str:
    """Discover loaded services without invoking service methods or sending."""
    return _sdk_script(platform, "probe", None, "", profile)


def build_sdk_send_outcome_script(nonce: str, *, document_epoch: str | None = None) -> str:
    """Read a consumed nonce in its own page without issuing a send lease."""
    if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        return _blocked_script("SDK_SEND_OUTCOME_NOT_FOUND")
    config = {"platform": "douyin", "schema_version": SCHEMA_VERSION}
    arguments = ",".join(json.dumps(value, ensure_ascii=True)
                         for value in (config, "outcome", {"nonce": nonce}))
    source = _SOURCE.with_name("reception_douyin_sdk_send.js").read_text(encoding="utf-8")
    expression = "(" + source + ")(" + arguments + ",null,null)"
    if document_epoch is None:
        return expression
    if not _id(document_epoch):
        return _blocked_script("SDK_SEND_OUTCOME_NOT_FOUND")
    return ("(()=>{if(String(performance.timeOrigin)!==" + json.dumps(document_epoch, ensure_ascii=True)
            + ")return " + _blocked_script("SDK_SEND_OUTCOME_NOT_FOUND") + ";return " + expression + ";})()")


def _sdk_text_within_limit(text: Any) -> bool:
    """Match JavaScript String.length; reject malformed Unicode locally."""
    if not isinstance(text, str) or not text.strip() or len(text) > 800 or "\x00" in text:
        return False
    try:
        # Python len counts Unicode code points, whereas JS counts UTF-16
        # code units; each supplementary-plane character occupies two units.
        return len(str.encode(text, "utf-16-le", errors="strict")) <= 1600
    except UnicodeError:
        return False


def build_sdk_send_script(platform: str, expected_snapshot: dict, text: str,
                          profile: dict | None = None, *, dispatch_nonce: str | None = None) -> str:
    """One modern SDK invocation, requiring explicit permission and a fresh lease.

    A discovered service and passing synthetic tests do not verify a production
    route. The renderer returns only an attempt; native outbound ID confirmation
    remains the caller's separate responsibility.
    """
    return _build_sdk_dispatch_script("send", platform, expected_snapshot, text, profile, dispatch_nonce)


def build_sdk_send_preflight_script(platform: str, expected_snapshot: dict, text: str,
                                    profile: dict | None = None, *, dispatch_nonce: str) -> str:
    """Compare the latest page state without calling a platform service."""
    return _build_sdk_dispatch_script("preflight", platform, expected_snapshot, text, profile, dispatch_nonce)


def _build_sdk_dispatch_script(mode, platform, expected_snapshot, text, profile, dispatch_nonce):
    nonce = dispatch_nonce if dispatch_nonce is not None else uuid.uuid4().hex
    if not isinstance(nonce, str) or re.fullmatch(r"[0-9a-f]{32}", nonce) is None:
        raise ValueError("invalid_dispatch_nonce")
    expected = normalize_snapshot(expected_snapshot, platform)
    baseline = expected["baseline"]
    model_ids = baseline.get("model_message_ids")
    if (not expected["replyable"] or not expected["account_identity_verified"]
            or expected.get("attachments_present") is not False or expected.get("render_pending") is not False
            or not isinstance(model_ids, list) or not model_ids or len(model_ids) != len(set(model_ids))
            or any(not _id(value) for value in model_ids)
            or not _sdk_text_within_limit(text)):
        return _blocked_script("EXPECTED_SNAPSHOT_OR_TEXT_INVALID")
    return _sdk_script(platform, mode, {"nonce": nonce, "expected": expected}, text if mode == "send" else "", profile)


def _native_phase_script(platform: str, mode: str, payload: Any, text: str,
                         profile: dict | None) -> str:
    if platform != "douyin":
        return _blocked_script("NATIVE_SEND_PLATFORM_UNSUPPORTED")
    selected = DEFAULT_PROFILES.get(platform) if profile is None else profile
    verified, _ = validate_profile(selected)
    if mode == "abort":
        # Revoking send permission must still allow clearing our exact draft.
        verified = copy.deepcopy(DEFAULT_PROFILES["douyin"])
    elif (not verified or verified.get("reader") != "douyin_native_mst_v1"
          or verified.get("read_only") is True or verified.get("allow_send") is not True
          or verified.get("send_protocol") != "two_phase_react"):
        return _blocked_script("NATIVE_SEND_NOT_APPROVED")
    now_ms = int(time.time() * 1000)
    config = {"platform": platform, "profile": verified,
              "schema_version": SCHEMA_VERSION, "route": PLATFORM_ROUTES[platform],
              "issued_ms": now_ms, "expires_ms": now_ms + 5000}
    arguments = ",".join(json.dumps(value, ensure_ascii=True, allow_nan=False)
                         for value in (config, mode, payload, text))
    reader = _SOURCE.with_name("reception_douyin_reader.js").read_text(encoding="utf-8")
    sender = _SOURCE.with_name("reception_douyin_send.js").read_text(encoding="utf-8")
    return "(" + sender + ")(" + arguments + ",(" + reader + "))"


def build_send_prepare_script(platform: str, expected_snapshot: dict, text: str,
                              profile: dict | None = None) -> str:
    expected = normalize_snapshot(expected_snapshot, platform)
    if (not expected["replyable"] or not expected["account_identity_verified"]
            or not isinstance(text, str) or not text.strip() or len(text) > 800 or "\x00" in text):
        return _blocked_script("EXPECTED_SNAPSHOT_OR_TEXT_INVALID")
    payload = {"operation_id": uuid.uuid4().hex, "expected": expected}
    return _native_phase_script(platform, "prepare", payload, text, profile)


def build_send_commit_script(platform: str, operation_id: str, profile: dict | None = None) -> str:
    if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        return _blocked_script("OPERATION_ID_INVALID")
    return _native_phase_script(platform, "commit", operation_id, "", profile)


def build_send_abort_script(platform: str, operation_id: str, profile: dict | None = None) -> str:
    if not isinstance(operation_id, str) or not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        return _blocked_script("OPERATION_ID_INVALID")
    return _native_phase_script(platform, "abort", operation_id, "", profile)


def normalize_send_result(raw: Any) -> dict:
    """A click is an attempt, including exceptions after click dispatch began."""
    result = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    submitted = result.get("submitted") is True
    result.update(status="SENT_UNVERIFIED" if submitted else "BLOCKED",
                  submitted=submitted, confirmed=False)
    if not isinstance(result.get("diagnostics"), list):
        result["diagnostics"] = ["SEND_RESULT_INVALID"]
    return result


def confirm_outbound(after: Any, expected_snapshot: dict, text: str) -> dict:
    """Confirm only a unique new real outbound ID in the same page/context.

    The caller must have recorded a submitted attempt before using this
    confirmation; it is never a reason to click/send again.
    """
    platform = expected_snapshot.get("platform", "")
    expected = normalize_snapshot(expected_snapshot, platform)
    current = normalize_snapshot(after, platform)
    invalid = {error for error in current["diagnostics"] if error != "MANUAL_INPUT_PRESENT"}
    # 2026-11-19 拼多多官方历史确认的 pending（接口节流/匹配中）不是上下文变化。
    # 此前 PDD_OFFICIAL_HISTORY_PENDING 被吞成 CONFIRMATION_CONTEXT_CHANGED，
    # 45 秒核验失败无从定位卡点。pending 连同原因码原样透传，confirm 轮询继续。
    if (platform == "pinduoduo" and invalid
            and all(error == "PDD_OFFICIAL_HISTORY_PENDING"
                    or error.startswith("PDD_OFFICIAL_HISTORY_PENDING:")
                    for error in invalid)):
        return {"confirmed": False, "status": "SENT_UNVERIFIED", "diagnostics": sorted(invalid)}
    # 会话一致性由 identity（含 conversation_id）保证；document_epoch 变化
    # 才是真正的上下文失效（页面刷新/重载）。latest_inbound_id 变化只表示
    # 买家又发了新消息（追问），我方消息早已发出，不应据此判为上下文变化
    # ——否则积压会话里买家持续追问会让确认永远失败，店铺反复 STOP_UNVERIFIED。
    if (not expected["replyable"] or invalid or current["identity"] != expected["identity"]
            or current["baseline"].get("document_epoch") != expected["baseline"].get("document_epoch")):
        return {"confirmed": False, "status": "SENT_UNVERIFIED", "diagnostics": ["CONFIRMATION_CONTEXT_CHANGED"]}
    baseline_ids = set(expected["baseline"].get("message_ids", []))
    # A recycled historical bubble can appear after dispatch without being new.
    # Exclude all preexisting native model server IDs, not only rendered ones.
    baseline_ids.update(value for value in expected["baseline"].get("model_message_ids", []) if value)
    candidates = [message for message in current["messages"] if isinstance(message, dict)
                  and message.get("message_id") not in baseline_ids and message.get("id_kind") == "platform"
                  and message.get("direction") == "outbound" and message.get("kind") == "text"
                  and message.get("text") == text]
    # 唯一性（len==1）已足够：message_id 不在发送前 baseline、方向 outbound、
    # 文本精确匹配。我方消息发出后买家可能已追问（latest_message 变成买家
    # 消息），这正是送达的强证据，不该判 OUTBOUND_ECHO_UNVERIFIED。
    if len(candidates) != 1:
        return {"confirmed": False, "status": "SENT_UNVERIFIED", "diagnostics": ["OUTBOUND_ECHO_UNVERIFIED"]}
    if platform == "pinduoduo":
        proof = current.get("delivery_evidence")
        if (current.get("observation_source") != "official_pdd_history" or not isinstance(proof, dict)
                or proof.get("source") != "same_origin_fresh_history"
                or any(proof.get(key) is not True for key in ("account_verified", "request_correlated", "submitted_attempt_matched"))
                or proof.get("outbound_id") != candidates[0]["message_id"]
                or proof.get("inbound_id") != expected["baseline"].get("latest_inbound_id")
                or (expected["baseline"].get("latest_inbound_kind") == "image"
                    and current["latest_inbound"] != expected["latest_inbound"])):
            return {"confirmed": False, "status": "SENT_UNVERIFIED", "diagnostics": ["PDD_OFFICIAL_HISTORY_UNVERIFIED"]}
    return {"confirmed": True, "status": "CONFIRMED", "platform_message_id": candidates[0]["message_id"],
            "direction": "outbound", "diagnostics": []}
