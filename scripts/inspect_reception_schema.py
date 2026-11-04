"""One-shot read-only native-page schema inspection, with no customer values.

The root operator launches this script after closing the ordinary reception
host. It reuses its production lock/registry and never starts the old engine,
selects a platform conversation, fills a field, clicks, or sends a message.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_native_reception import choose_session, configure_environment, _session_reference

ALLOWED_HOSTS = {"mms.pinduoduo.com", "im.jinritemai.com", "fxg.jinritemai.com"}

# No property values are serialized. Descriptor-based traversal avoids invoking
# store/Fiber getters; strings/numbers produce type/length metadata only.
SCHEMA_SCRIPT = r"""(() => {
 'use strict';
 const semanticKeys = new Set(('id uid uuid key ref type name value current data state props children className style role disabled '+
   'readOnly contentEditable placeholder onClick onChange onInput onFocus onBlur onKeyDown onKeyUp onSubmit '+
   'shopId shop_id mallId mall_id shop shopInfo shop_info mallInfo user userId user_id userInfo user_info '+
   'operator operatorId operator_id staffId staff_id accountId account_id sellerId seller_id merchantId merchant_id '+
   'customer customerId customer_id buyer buyerId buyer_id openId open_id secUid sec_uid '+
   'conversation conversationId conversation_id conversations currentConversation selectedConversation conversationInfo '+
   'session sessionId session_id sessions currentSession selectedSession sessionInfo sessionMap conversationMap '+
   'message messageId message_id msgId msg_id messages messageList msgList msg_list latestMessage latest_message '+
   'sender senderId sender_id receiver receiverId receiver_id from fromUid from_uid to toUid to_uid direction '+
   'content text status sendStatus send_status sending sent ack timestamp time createdAt create_time unread unreadCount '+
   'store globalStore appStore reduxStore __STORE__ __INITIAL_STATE__ __INITIAL_DATA__ initialState initial_state '+
   'currentTarget target payload result code success error loading active selected list map info detail items '+
   'memoizedProps memoizedState next baseState baseQueue queue deps dispatch pending elementType tag index '+
   'values_ value_ name_ target_ proxy_ keysAtom_ defaultAnnotation_ appliedAnnotations_ observers_ '+
   'lowestObserverState_ isBeingObserved_ isPendingUnobservation_ diffValue_ lastAccessedBy_ '+
   'serverId clientId conversationShortId fromUserId toUserId imUserId buyerUid sellerUid').split(/\s+/));
 const safeKey = key => semanticKeys.has(key) ||
   (/^[A-Za-z_$][A-Za-z_$]{0,60}(Id|ID|Uid|UID)$/.test(key)) ? key : '<dynamic-or-unclassified-key>';
 const cssName = value => String(value||'').split(/\s+/).slice(0,10).map(key =>
   /^[A-Za-z_$][A-Za-z0-9_$-]{0,79}$/.test(key) && !/\d{5,}/.test(key) &&
   /input|editor|text|send|reply|button|btn|message|conversation|session|chat|content|panel|item|wrap|container|active|selected|user|avatar/i.test(key)
     ? key : '<class-or-id-redacted>');
 const cssClasses = value => String(value||'').split(/\s+/).slice(0,12).filter(Boolean).map(key =>
   /^[A-Za-z_$][A-Za-z0-9_$-]{0,99}$/.test(key) && !/\d{7,}|[0-9a-fA-F]{24,}/.test(key)
     ? key : '<class-redacted>');
 const shape = (value, depth=2, seen=new Set()) => {
   if(value===null) return {type:'null'};
   const type=typeof value;
   if(type==='string') return {type,length:value.length};
   if(type!=='object') return {type};
   if(seen.has(value)) return {type:'circular'};
   seen.add(value);
   if(value instanceof Map) {
     const entries=Array.from(Map.prototype.entries.call(value)).slice(0,12);
     return {type:'map',size:value.size,entries:depth>0?entries.map(([key,item])=>({
       key:typeof key==='string'?safeKey(key):'<non-string-key>',value:shape(item,depth-1,new Set(seen))})):[]};
   }
   if(Array.isArray(value)) return {type:'array',length:value.length,
     items:depth>0 ? value.slice(0,3).map(item=>shape(item,depth-1,new Set(seen))) : []};
   let descriptors;
   try {descriptors=Object.getOwnPropertyDescriptors(value);} catch(_) {return {type:'opaque'};}
   const keys=Object.keys(descriptors).slice(0,40);
   return {type:'object',key_count:Object.keys(descriptors).length,fields:keys.map(key=>{
     const descriptor=descriptors[key];
     return {key:safeKey(key),value:('value' in descriptor)
       ? (depth>0 ? shape(descriptor.value,depth-1,new Set(seen)) : {type:typeof descriptor.value})
       : {type:'accessor-not-read'}};
   })};
 };
 const visible = node => { try {return node.getClientRects().length>0 &&
   getComputedStyle(node).display!=='none' && getComputedStyle(node).visibility!=='hidden';} catch(_){return false;} };
 const domMeta = node => ({tag:node.tagName,id:cssName(node.id),classes:cssClasses(node.className),
   role:node.getAttribute('role')||'',disabled:!!node.disabled,
   contenteditable:node.getAttribute('contenteditable')||'',
   data_attributes:Array.from(node.attributes||[]).filter(attr=>attr.name.startsWith('data-')).slice(0,25)
     .map(attr=>({key:safeKey(attr.name),value:{type:'string',length:attr.value.length}}))});
 const reactMeta = node => {
   const results=[];
   const symbolShapes = value => {if(!value||typeof value!=='object')return[];
     return Object.getOwnPropertySymbols(value).slice(0,8).map(symbol=>{
       const descriptor=Object.getOwnPropertyDescriptor(value,symbol);
       return {kind:/mobx/i.test(String(symbol))?'mobx':'other-symbol',shape:
         descriptor&&'value' in descriptor?shape(descriptor.value,3):{type:'accessor-not-read'}};
     });};
   const modelShapes = props => {
     if(!props||typeof props!=='object')return[];
     const records=[];
     for(const key of ['data','message','conversation','session','userInfo','shopInfo']) {
       const descriptor=Object.getOwnPropertyDescriptor(props,key);
       if(!descriptor||!('value' in descriptor))continue;
       const values=Array.isArray(descriptor.value)?descriptor.value.slice(0,2):[descriptor.value];
       for(const value of values) if(value&&typeof value==='object')records.push({key,
         own_keys:Object.getOwnPropertyNames(value).slice(0,60).map(safeKey),symbols:symbolShapes(value)});
     }
     return records;
   };
   for(const key of Object.getOwnPropertyNames(node).slice(0,400)) {
     const descriptor=Object.getOwnPropertyDescriptor(node,key);
     if(!descriptor || !('value' in descriptor)) continue;
     if(/^__reactProps\$/.test(key)) results.push({kind:'reactProps',shape:shape(descriptor.value),models:modelShapes(descriptor.value)});
     if(/^__reactFiber\$|^__reactInternalInstance\$/.test(key)) {
       let fiber=descriptor.value;
       for(let ancestor=0;fiber && ancestor<6;ancestor++) {
         const descriptors=Object.getOwnPropertyDescriptors(fiber);
         results.push({kind:'reactFiber',ancestor,
           props:shape(descriptors.memoizedProps?.value),state:shape(descriptors.memoizedState?.value),
           models:modelShapes(descriptors.memoizedProps?.value)});
         fiber=descriptors.return?.value;
       }
     }
     if(key==='__vueParentComponent' || key==='__vue__') results.push({kind:'vueComponent',shape:shape(descriptor.value)});
   }
   return results.slice(0,15);
 };
 const controls=Array.from(document.querySelectorAll('input,textarea,[contenteditable="true"],[role="textbox"],button,[role="button"]'))
   .filter(node=>visible(node) && (node.tagName!=='BUTTON' && node.getAttribute('role')!=='button' ||
      /^\s*发送\s*$/.test(node.textContent||'') || /send|reply|compose/i.test(String(node.className||'')+' '+node.id)))
   .slice(0,40).map(node=>({...domMeta(node),framework:reactMeta(node)}));
 const candidates=Array.from(document.querySelectorAll('[data-message-id],[data-msg-id],[data-conversation-id],'+
   '[class*="message"],[class*="Message"],[class*="conversation"],[class*="Conversation"],[class*="session"],[class*="Session"]'))
   .filter(visible).slice(0,70).map(node=>({...domMeta(node),framework:reactMeta(node),
      ancestors:Array.from((function*(){let parent=node.parentElement;for(let i=0;parent&&i<3;i++,parent=parent.parentElement)yield parent;})())
        .map(parent=>({...domMeta(parent),framework:reactMeta(parent)}))}));
 const stores=[];
 for(const key of Object.getOwnPropertyNames(window).filter(key=>/store|initial.?state|redux|zustand|pinia|^__.*state/i.test(key)).slice(0,20)) {
   if(/token|cookie|secret|password/i.test(key))continue;
   const descriptor=Object.getOwnPropertyDescriptor(window,key);
   if(descriptor && 'value' in descriptor) stores.push({key:safeKey(key),shape:shape(descriptor.value)});
 }
 const send_candidates=Array.from(document.querySelectorAll('*')).slice(0,10000)
   .filter(node=>visible(node)&&node.children.length===0&&/^\s*发送\s*$/.test(node.textContent||''))
   .slice(0,12).map(node=>({...domMeta(node),framework:reactMeta(node),
     ancestors:Array.from((function*(){let parent=node.parentElement;for(let i=0;parent&&i<3;i++,parent=parent.parentElement)yield parent;})())
       .map(parent=>({...domMeta(parent),framework:reactMeta(parent)}))}));
 return {schema_version:1,readonly:true,values_redacted:true,
   element_count:Math.min(document.querySelectorAll('*').length,100000),controls,candidates,send_candidates,stores};
})()"""


def frame_reference(url):
    try:
        parsed = urlsplit(url)
        allowed = parsed.scheme == "https" and parsed.hostname in ALLOWED_HOSTS and parsed.port in (None, 443)
        if not allowed:
            return {"host": "other", "path": "", "allowed": False}
        import re
        segments = parsed.path.split("/")
        path = "/".join(":dynamic" if re.search(r"\d{5,}|[0-9a-fA-F]{24,}", item) else item for item in segments)
        return {"host": parsed.hostname, "path": path[:256], "allowed": True}
    except (ValueError, TypeError):
        return {"host": "other", "path": "", "allowed": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description="只读检查原生接待页结构，不保存客户内容或真实ID值")
    parser.add_argument("--platform", required=True, choices=("pinduoduo", "douyin"))
    parser.add_argument("--session-id", type=_session_reference)
    parser.add_argument("--timeout", type=int, help="等待上限秒数；即时默认90，trigger模式默认600")
    parser.add_argument("--wait-for-trigger", type=Path,
                        help="先保持接待窗口；仅在此本地文件出现后采集，最长等待10分钟")
    parser.add_argument("--manual-window", action="store_true",
                        help="人工联调窗口由操作人关闭；空闲时只等本地触发文件，不自动关闭")
    parser.add_argument("--hold-after-capture", action="store_true", help="采集后保留窗口供只读profile验证，最长10分钟")
    parser.add_argument("--snapshot-profile", type=Path, help="后置写入的只读DOM profile JSON；修改后重新验证一次")
    parser.add_argument("--snapshot-output", type=Path, help="snapshot只输出脱敏验证摘要")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    for name in ("wait_for_trigger", "output", "snapshot_profile", "snapshot_output"):
        path = getattr(args, name)
        if path is not None and not path.is_absolute():
            setattr(args, name, PROJECT_ROOT / path)
    configure_environment()
    from PyQt6.QtCore import Qt, QTimer, QCoreApplication, QEvent, qInstallMessageHandler
    from PyQt6.QtGui import QFont
    from PyQt6.QtWidgets import QApplication
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    qInstallMessageHandler(lambda *_: None)
    app = QApplication([str(Path(__file__).resolve())])
    app.setFont(QFont("Microsoft YaHei" if os.name == "nt" else "sans-serif", 9))
    from ui.native_reception import NativeReceptionUI
    ui = NativeReceptionUI(import_legacy=False, enable_auto_reply=False, enable_identity_probe=False)
    output = args.output or PROJECT_ROOT / "temp" / "onedesk-rea" / "live-schema" / (args.platform + ".json")
    result = {"schema_version": 1, "platform": args.platform, "readonly": True, "values_redacted": True,
              "status": "waiting", "frames": []}
    started = time.monotonic()
    timeout = min(max(10, args.timeout if args.timeout is not None else
                      (600 if args.wait_for_trigger or args.hold_after_capture else 90)),
                  600 if args.wait_for_trigger or args.hold_after_capture else 300)
    stable_since = None
    capturing = False
    held_frames = []
    pending = set()
    snapshot_pending = False
    snapshot_version = None

    def finish_capture():
        if result["status"] != "captured":
            save("captured")
        if not args.hold_after_capture:
            app.quit()

    def save(status):
        result["status"] = status
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"event": "schema_probe", "platform": args.platform, "status": status,
                          "frames": len(result["frames"])}), flush=True)

    def done(index, value):
        if index not in pending:
            return
        pending.remove(index)
        if isinstance(value, dict) and value.get("readonly") is True and value.get("values_redacted") is True:
            result["frames"][index]["structure"] = value
        else:
            result["frames"][index]["error"] = "frame_evaluation_unavailable"
        if not pending:
            finish_capture()

    def capture(browser):
        nonlocal capturing
        capturing = True
        queue = [(browser.view.page().mainFrame(), 0)]
        while queue and len(held_frames) < 24:
            frame, depth = queue.pop(0)
            if not frame.isValid():
                continue
            ref = frame_reference(frame.url().toString())
            index = len(result["frames"])
            result["frames"].append({"index": index, "depth": depth, **ref})
            held_frames.append(frame)
            if ref["allowed"]:
                pending.add(index)
            if depth < 4:
                queue.extend((child, depth + 1) for child in frame.children())
        # Build every pending entry before any callback can complete.
        for index in list(pending):
            try:
                held_frames[index].runJavaScript(SCHEMA_SCRIPT, lambda value, i=index: done(i, value))
            except (RuntimeError, AttributeError):
                done(index, None)
        if not pending:
            finish_capture()

    def verify_snapshot(browser):
        nonlocal snapshot_pending, snapshot_version
        if snapshot_pending or args.snapshot_profile is None or not args.snapshot_profile.is_file():
            return
        version = args.snapshot_profile.stat().st_mtime_ns
        if version == snapshot_version:
            return
        snapshot_version = version
        target = args.snapshot_output or output.with_name(output.stem + "-snapshot.json")
        try:
            from core.reception_dom import build_snapshot_script, normalize_snapshot
            if args.snapshot_profile.stat().st_size > 1024 * 1024:
                raise ValueError("profile_too_large")
            request = json.loads(args.snapshot_profile.read_text(encoding="utf-8"))
            profile = request.get("profile", request)
            frame_index = request.get("frame_index", 0)
            if not isinstance(frame_index, int) or not 0 <= frame_index < len(held_frames):
                raise ValueError("invalid_frame")
            script = build_snapshot_script(args.platform, profile)
            snapshot_pending = True

            def received(raw):
                nonlocal snapshot_pending
                snapshot_pending = False
                try:
                    snapshot = normalize_snapshot(raw, args.platform)
                    summary = {"schema_version": 1, "readonly": True, "values_redacted": True,
                        "platform": args.platform, "replyable": snapshot["replyable"],
                        "diagnostics": snapshot["diagnostics"], "message_count": len(snapshot["messages"]),
                        "identity": {key: {"present": bool(value), "length": len(value)}
                                     for key, value in snapshot["identity"].items()},
                        "message_shapes": [{"id_present": bool(message.get("message_id")),
                            "id_length": len(message.get("message_id", "")), "direction": message.get("direction"),
                            "kind": message.get("kind"), "text_length": len(message.get("text", ""))}
                            for message in snapshot["messages"] if isinstance(message, dict)],
                        "at_latest": snapshot.get("at_latest", False), "composer_empty": snapshot.get("composer_empty", False),
                        "send_enabled": snapshot.get("send_enabled", False)}
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
                    print(json.dumps({"event": "readonly_snapshot", "status": "captured", "platform": args.platform}), flush=True)
                except Exception:
                    print('{"event":"readonly_snapshot","status":"failed"}', flush=True)

            held_frames[frame_index].runJavaScript(script, received)
        except Exception:
            snapshot_pending = False
            print('{"event":"readonly_snapshot","status":"profile_unavailable"}', flush=True)

    def poll():
        nonlocal stable_since
        if not args.manual_window and time.monotonic() - started >= timeout:
            if result["status"] != "captured":
                save("timeout" if not capturing else "partial_timeout")
            app.quit()
            return
        if capturing:
            if result["status"] == "captured":
                browser = ui.browsers.get(ui.current_session_id)
                if browser is not None:
                    verify_snapshot(browser)
            return
        if args.wait_for_trigger is not None and not args.wait_for_trigger.is_file():
            stable_since = None
            return
        browser = ui.browsers.get(ui.current_session_id)
        state = ui.page_states.get(ui.current_session_id, ("", ""))[0]
        if (not browser or state != "ready" or getattr(browser, "current_route_kind", "") != "chat_url"
                or not frame_reference(browser.view.url().toString())["allowed"]):
            stable_since = None
            return
        if stable_since is None:
            stable_since = time.monotonic()
        if time.monotonic() - stable_since >= 3:
            capture(browser)

    timer = QTimer(app)
    try:
        if ui._host_lock_failed:
            save("host_already_running")
            return 3
        if getattr(ui, "_registry_error", False) or ui._catalog_error:
            save("registry_unavailable")
            return 2
        if args.wait_for_trigger is not None and args.wait_for_trigger.exists():
            save("trigger_already_exists")
            return 2
        session = choose_session(ui.registry, args.platform, session_id=args.session_id, create_if_missing=False)
        if session is None:
            save("existing_session_required")
            return 2
        # Disable host AI controls. No auto service is constructed by this script.
        for name in ("ai_button", "auto_reply_button", "auto_send_button", "auto_button"):
            control = getattr(ui, name, None)
            if control is not None:
                if control.isCheckable():
                    control.setChecked(False)
                control.setEnabled(False)
        ui._restored = True
        ui.setWindowTitle("会话只读核验 · 保持窗口" if args.hold_after_capture else "接待页结构只读检查 · 不发送消息")
        ui.resize(1400, 850)
        ui.show()
        QTimer.singleShot(0, lambda: ui.open_session(session["session_id"]))
        timer.setInterval(250)
        timer.timeout.connect(poll)
        timer.start()
        if args.wait_for_trigger is not None:
            print(json.dumps({"event": "schema_probe", "platform": args.platform,
                              "status": "waiting_for_trigger"}), flush=True)
        app.exec()
        if result["status"] == "waiting":
            save("cancelled")
        return 0 if result["status"] == "captured" else 1
    except Exception:
        save("probe_failed")
        return 2
    finally:
        timer.stop()
        ui.dispose()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


if __name__ == "__main__":
    raise SystemExit(main())
