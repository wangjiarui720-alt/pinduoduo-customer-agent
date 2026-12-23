"""Actual Chromium keyboard events and local, network-isolated merchant records."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FollowupBrowserTest(unittest.TestCase):
    def test_staff_gesture_and_new_official_row_in_the_selected_conversation(self):
        result = subprocess.run([sys.executable, "-X", "utf8", str(Path(__file__)), "--chromium"], cwd=ROOT,
            capture_output=True, text=True, encoding="utf-8", timeout=50)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("verified-local-chromium", result.stdout)


def chromium():
    sys.path.insert(0, str(ROOT))
    os.environ["QT_QPA_PLATFORM"] = "windows" if os.name == "nt" else "offscreen"
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu --disable-logging --log-level=3"
    os.environ.pop("QTWEBENGINE_REMOTE_DEBUGGING", None)
    from PyQt6.QtCore import Qt, QUrl
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
    from core.reception_dom import build_staff_followup_snapshot

    class BlockRequests(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if info.requestUrl().scheme() not in ("data", "about"):
                info.block(True)

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0]])
    profile = QWebEngineProfile()
    block = BlockRequests(profile)
    profile.setUrlRequestInterceptor(block)
    view = QWebEngineView()
    view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    page = QWebEnginePage(profile, view)
    view.setPage(page)
    view.resize(640, 480)
    view.show()

    def wait(predicate):
        until = time.monotonic() + 7
        while time.monotonic() < until:
            app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        raise AssertionError("local Chromium timeout")

    def js(source):
        result = []
        page.runJavaScript(source, result.append)
        wait(lambda: bool(result))
        return result[0]

    html = """<div id="app"></div><div class="chat-item-box active" data-random="30-0-all">Buyer</div>
        <textarea id="replyTextarea"></textarea><div class="send-btn">发送</div><script>
        window.uid='20';window.cs_id='40';window.global_mall_id='10';
        const buyer={uid:'30',role:'user'},shop={uid:'10',mall_id:'10',csid:'夜班客服',role:'mall_cs'};
        const orig={msg_id:'100',type:14,from:buyer,to:shop,content:'clip'};
        const rec={userInfo:{uid:'30'},lastMessage:orig,messageList:[orig]};
        window.me={id:'20',uid:'10',cs_id:'40',mall_id:'10',mall:{mall_id:'10'},username:'夜班客服'};
        document.querySelector('#app').__vue__={$store:{state:{userInfo:me,chatList:[rec]}}};
        let seq=100;window.sparse=false;window.historyVisible=false;window.historyReads=0;const official=[orig];
        window.out=(content,bot=false)=>{const m={msg_id:String(++seq),type:0,content,from:shop,to:buyer,
            ts:Math.floor(Date.now()/1000),pre_msg_id:rec.lastMessage.msg_id,manual_reply:1,is_aut:bot?1:0};
            official.push(m);const echo=window.sparse?{...m,from:{role:'mall_cs',csid:shop.csid}}:m;
            rec.messageList.push(echo);rec.lastMessage=echo;};out('old fallback');
        window.fetch=async(url,options)=>{const q=JSON.parse(options.body).data;
            if(url!=='/plateau/chat/list'||q.cmd!=='list'||q.list.with.id!=='30'||q.notUpdateUnreplyTs!==true)throw Error('unexpected request');
            window.historyReads++;
            const rows=official.slice().reverse().map(r=>!window.historyVisible&&r.from.role==='mall_cs'?{...r,from:{...r.from,mall_id:'foreign'}}:r);
            return {status:200,text:async()=>JSON.stringify({success:true,result:{response:'list',result:'ok',request_id:q.request_id,messages:rows}})};
        };
        let intent='';replyTextarea.onkeydown=e=>{if(e.key==='Enter'&&e.isTrusted){e.preventDefault();intent=replyTextarea.value;replyTextarea.value='';}};
        window.ack=()=>{if(intent){out(intent);if(window.sparse){out(intent);out(intent);}intent='';}};
        </script>"""
    loaded = []
    page.loadFinished.connect(loaded.append)
    page.setHtml(html, QUrl("https://mms.pinduoduo.com/chat-merchant/index.html"))
    wait(lambda: bool(loaded))
    reader = build_staff_followup_snapshot("pinduoduo", None)
    baseline = js(reader)
    assert baseline["baseline"]["latest_inbound_id"] == "100", baseline.get("diagnostics")
    assert any(m["message_id"] == "101" for m in baseline["messages"]), "current staff alias was lost"
    for field, previous in (("id", "20"), ("mall_id", "10"), ("cs_id", "40"), ("username", "夜班客服")):
        js("me[" + json.dumps(field) + "]='unrelated';true")
        assert not any(m["direction"] == "outbound" for m in js(reader)["messages"]), field
        js("me[" + json.dumps(field) + "]=" + json.dumps(previous) + ";true")
    js("me.mall.mall_id='other-shop';true")
    assert not any(m["direction"] == "outbound" for m in js(reader)["messages"])
    js("me.mall.mall_id='10';true")
    config = dict(platform="pinduoduo",shop_id="10",operator_id="20",buyer_id="30",conversation_id="30",
                  token="fixture",epoch=baseline["baseline"]["document_epoch"])
    watcher = (ROOT / "core/reception_followup_watch.js").read_text(encoding="utf-8")
    assert js("(" + watcher + ")(" + json.dumps(config) + ",function(){return " + reader + ";})")
    poll = "window.__vutide_selected_staff_followup.poll()"
    js("out('platform bot',true);out('another staff');")
    assert not js(poll)
    proxy = view.focusProxy() or view
    proxy.setFocus()
    js("replyTextarea.focus();true")
    QTest.keyClicks(proxy, "manual answer")
    wait(lambda: js("replyTextarea.value") == "manual answer")
    assert not js(poll), "draft became training data"
    QTest.keyClick(proxy, Qt.Key.Key_Return)
    wait(lambda: js("replyTextarea.value") == "")
    assert not js(poll), "unacknowledged send became training data"
    js("ack();window.uid='other';true")
    assert not js(poll), "wrong shop operator consumed the case"
    js("window.uid='20';true")
    assert js(poll) == {"outgoing_id":"104", "text":"manual answer", "latest_buyer":"100"}
    js("window.__vutide_selected_staff_followup.stop()")
    assert js("typeof window.__vutide_selected_staff_followup") == "undefined"
    # Use the same selection and watcher as a real popup opened on another buyer.
    from types import SimpleNamespace
    from core.reception_dom import DEFAULT_PROFILES
    from ui.reception_human_followup import HumanFollowup
    js("""const other=document.createElement('div');other.className='chat-item-box active';
       other.setAttribute('data-random','31-0-all');other.textContent='other';document.body.appendChild(other);
       let origin=document.querySelector('[data-random="30-0-all"]');origin.classList.remove('active');
       origin.onclick=()=>{other.classList.remove('active');origin.classList.add('active')};
       document.querySelector('#app').__vue__.$store.state.chatList.push({userInfo:{uid:'31'},messageList:[],lastMessage:null});true""")
    session = {"platform":"pinduoduo","shop_id":"10","user_id":"20","identity_verified":True}
    host = SimpleNamespace(_shop_navigation_epoch=1, _disposed=False, _deleting_sessions=set(),
        current_session_id="s1", registry=SimpleNamespace(get=lambda _:session), browsers={"s1":view},
        account_states={"s1":"verified"}, page_states={"s1":("ready","")},
        auto_controller=SimpleNamespace(_profile=lambda _:DEFAULT_PROFILES["pinduoduo"],_page=lambda _:page),
        status=SimpleNamespace(setText=lambda text:None), _refresh_human_intervention=lambda:None)
    saved = []
    def finish(case, **fields):
        saved.append((case["source_id"],fields))
        return True
    descriptions = []
    host._human_popup = SimpleNamespace(edit_staff_question=lambda case,save=None:descriptions.append(case),
                                        staff_question=lambda key:"")
    case = dict(config,source_id="100",case_key="local",source_kind="video",reason="generation_unavailable")
    follow = HumanFollowup(host,"s1",case,SimpleNamespace(finish=finish,describe=lambda *_:True))
    host._active_staff_followup = follow
    follow.start()
    wait(lambda: js("typeof window.__vutide_selected_staff_followup") == "object")
    assert js("document.querySelector('.chat-item-box.active').getAttribute('data-random')") == "30-0-all"
    js("replyTextarea.focus();true")
    js("window.sparse=true;true")
    QTest.keyClicks(proxy,"operator detail")
    wait(lambda: js("replyTextarea.value") == "operator detail")
    QTest.keyClick(proxy,Qt.Key.Key_Return)
    wait(lambda: js("replyTextarea.value") == "")
    js("ack();true")
    wait(lambda: js("window.historyReads") > 0)
    assert not saved, "another mall supplied a staff answer"
    js("window.historyVisible=true;true")
    wait(lambda: bool(saved))
    assert descriptions and descriptions[0] == case, "media with unavailable generation lost the question editor"
    assert saved == [("100", {"outgoing_id":"105","reply":"operator detail","question":"","use_original_question":True})],saved
    from ui.reception_ledger_navigation import open_ledger_conversation
    from ui.reply_quality_history import ReconciliationConversation, ReconciliationTarget

    js("origin.classList.remove('active');other.classList.add('active');replyTextarea.value='held draft';true")
    session["session_id"] = "s1"
    host.registry.list_sessions = lambda: [session]
    host._identity_epochs = {"s1": 1}
    host._shop_card_binding = lambda record: tuple(sorted(record.items()))
    host.pages = SimpleNamespace(currentWidget=lambda: view)
    host.auto_controller.dispatch_pending = lambda _: False
    messages = []
    notices = []
    host.status.setText = messages.append

    def open_shop(sid, guard):
        assert sid == "s1" and guard()
        host._shop_navigation_epoch += 1
        return True

    host.open_session = open_shop
    link = ReconciliationConversation(ReconciliationTarget("1" * 64, "pinduoduo", "10", "30"), "20", "30", "100")
    open_ledger_conversation(host, link, lambda: True, report=notices.append)
    wait(lambda: any("草稿或附件" in message for message in messages))
    assert any("草稿或附件" in message for message in notices)
    assert js("replyTextarea.value") == "held draft"
    assert js("other.classList.contains('active')") is True

    js("replyTextarea.value='';true")
    current = True
    hidden_notice_count = len(notices)
    open_ledger_conversation(host, link, lambda: current, report=notices.append)
    current = False
    app.processEvents()
    assert len(notices) == hidden_notice_count + 1
    assert js("other.classList.contains('active')") is True, "stale navigation switched the platform conversation"

    open_ledger_conversation(host, link, lambda: True, report=notices.append)
    host._shop_navigation_epoch += 1
    wait(lambda: any("定位已停止" in message for message in notices))
    assert not any("定位已停止" in message for message in messages)
    assert js("other.classList.contains('active')") is True

    reads_before = js("window.historyReads")
    outgoing_before = js("seq")
    open_ledger_conversation(host, link, lambda: True, report=notices.append)
    wait(lambda: any("已打开平台原会话" in message for message in messages))
    assert any("已打开平台原会话" in message for message in notices)
    assert js("document.querySelector('.chat-item-box.active').getAttribute('data-random')") == "30-0-all"
    assert js("typeof window.__vutide_selected_staff_followup") == "undefined"
    assert js("window.historyReads") == reads_before
    assert len(saved) == 1 and js("seq") == outgoing_before
    print("verified-local-chromium", flush=True)
    page.deleteLater()
    view.close()
    app.processEvents()


if __name__ == "__main__" and "--chromium" in sys.argv:
    chromium()
