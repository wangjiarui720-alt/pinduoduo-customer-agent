"""Owned Qt-controller callbacks with fake sockets/pages only; no real connection."""
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QObject, pyqtSignal

from ui import reception_cdp_ingress as cdp


SID="12345678123442348234123456789abc"
WORKSPACE="https://im.jinritemai.com/pc_seller_v2/main/workspace"
OK={"account_identity_verified":True,"binding_matches":True}


class FakeRegistry:
    def __init__(self):
        self.session={"session_id":SID,"platform":"douyin","identity_verified":True,
            "shop_id":"PRIVATE_SHOP","user_id":"PRIVATE_OPERATOR",
            "profile_dir":"C:/synthetic-reception-cdp-profile"}
        self.fail=False

    def get(self,sid):
        if self.fail:raise RuntimeError("PRIVATE_REGISTRY_ERROR_TOKEN")
        return dict(self.session) if sid==SID else None


class FakePage:
    def __init__(self,profile):
        self._profile=profile
        self.address=WORKSPACE
        self.target_id="PRIVATE_TARGET_ID"
        self.requests=[]
        self.fail=False

    def profile(self):return self._profile
    def url(self):return SimpleNamespace(toString=lambda:self.address)
    def devToolsId(self):return self.target_id
    def runJavaScript(self,script,callback):
        if self.fail:raise RuntimeError("PRIVATE_JS_ERROR_TOKEN")
        self.requests.append((script,callback))


class FakeView(QObject):
    loadStarted=pyqtSignal()
    def __init__(self,page):
        super().__init__()
        self.current_page=page
    def page(self):return self.current_page


class FakeHost(QObject):
    def __init__(self):
        super().__init__()
        self.registry=FakeRegistry()
        self._disposed=self._host_lock_failed=False
        self._identity_epochs={SID:0}
        profile=SimpleNamespace(persistentStoragePath=lambda:self.registry.session["profile_dir"])
        self.page=FakePage(profile)
        self.browser=SimpleNamespace(profile=profile,view=FakeView(self.page),_disposed=False,current_route_kind="chat_url",
            session=dict(self.registry.session))
        self.browsers={SID:self.browser}
        self.page_states={SID:("ready","")}
        self.account_states={SID:"verified"}
        self.sender,self.engine,self.auto_controller=Mock(),Mock(),Mock()


class FakeConfig:
    origin="http://127.0.0.1:23456"
    def __init__(self):self.targets=[]
    def exact_endpoint(self,target):
        self.targets.append(target)
        return "ws://127.0.0.1:23456/devtools/page/"+target


class FakeSocket(QObject):
    connected=pyqtSignal()
    disconnected=pyqtSignal()
    errorOccurred=pyqtSignal(object)
    textMessageReceived=pyqtSignal(str)
    binaryMessageReceived=pyqtSignal(object)
    def __init__(self,parent,open_behavior="normal",send_behavior="normal"):
        super().__init__(parent)
        self.open_behavior,self.send_behavior=open_behavior,send_behavior
        self.opened,self.sent=[],[]
        self.closed=self.deleted=0
        self.frame_limit=self.message_limit=None
    def setMaxAllowedIncomingFrameSize(self,n):self.frame_limit=n
    def setMaxAllowedIncomingMessageSize(self,n):self.message_limit=n
    def open(self,url):
        self.opened.append(url.toString())
        if self.open_behavior=="raise":raise RuntimeError("PRIVATE_OPEN_EXCEPTION_TOKEN")
        if self.open_behavior=="error":self.errorOccurred.emit("PRIVATE_SYNC_OPEN_ERROR")
        if self.open_behavior=="connected":self.connected.emit()
    def sendTextMessage(self,text):
        self.sent.append(json.loads(text))
        if self.send_behavior=="raise":raise RuntimeError("PRIVATE_SEND_EXCEPTION_TOKEN")
        if self.send_behavior=="error":self.errorOccurred.emit("PRIVATE_SYNC_SEND_ERROR")
        return 0 if self.send_behavior=="zero" else len(text)
    def close(self):
        self.closed+=1
        self.disconnected.emit()
    def deleteLater(self):self.deleted+=1


class FakeFactory:
    def __init__(self):
        self.sockets=[]
        self.open_behavior=self.send_behavior="normal"
    def __call__(self,origin,parent):
        socket=FakeSocket(parent,self.open_behavior,self.send_behavior)
        self.sockets.append(socket)
        return socket


def wire(server="PRIVATE_SERVER_ID"):
    body={"type":"Pigeon.Msg","payload":{"serverId":server,"conversationId":"PRIVATE_CONVERSATION",
        "sender":"PRIVATE_BUYER","senderRole":"buyer","content":"PRIVATE_CUSTOMER_BODY",
        "ext":{"shop_id":"PRIVATE_SHOP"}}}
    return json.dumps({"method":"Network.webSocketFrameReceived","params":{"response":{
        "opcode":1,"payloadData":json.dumps(body)}}})


class OwnedCdpControllerTests(unittest.TestCase):
    def setUp(self):
        self.fixtures=[]
        self.check_patch=patch.object(cdp,"account_check_script",return_value="/* account-only fixed projection */")
        self.check_patch.start()
        self.addCleanup(self.check_patch.stop)
        self.f=self.fixture()

    def fixture(self):
        host,config,factory=FakeHost(),FakeConfig(),FakeFactory()
        f=SimpleNamespace(host=host,config=config,factory=factory,now=100.0,statuses=[],observations=[])
        f.observer=cdp.OwnedPageCdpObserver(host,SID,config,socket_factory=factory,clock=lambda:f.now,timeout=5)
        f.observer.status_changed.connect(lambda metadata:f.statuses.append(copy.deepcopy(metadata)))
        f.observer.observation.connect(f.observations.append)
        self.fixtures.append(f)
        return f

    def tearDown(self):
        for f in self.fixtures:
            f.observer.dispose()
            self.assertEqual(f.host.sender.mock_calls,[])
            self.assertEqual(f.host.engine.mock_calls,[])
            self.assertEqual(f.host.auto_controller.mock_calls,[])
            safe=json.dumps(f.statuses+[f.observer.metadata()])
            self.assertNotIn("PRIVATE_",safe)
            self.assertNotIn("ws://",safe)
            self.assertNotIn("http://",safe)
            self.assertTrue(all(item["can_schedule"] is False for item in f.statuses))

    def request(self,f=None):
        f=f or self.f
        page=f.host.browser.view.page()
        before=len(page.requests)
        f.observer.tick()
        self.assertEqual(len(page.requests),before+1)
        return page.requests[-1][1]

    def opened(self,f=None):
        f=f or self.f
        self.request(f)(OK)
        self.assertEqual(len(f.factory.sockets),1)
        socket=f.factory.sockets[-1]
        socket.connected.emit()
        self.assertEqual(socket.sent,[{"id":1,"method":"Network.enable","params":{}}])
        socket.textMessageReceived.emit(json.dumps({"id":1,"result":{}}))
        self.assertTrue(f.observer.metadata()["protocol"]["network_enabled"])
        return socket

    def test_default_is_idle_and_has_no_real_socket_or_reply_consumer(self):
        before=copy.deepcopy(self.f.host.registry.session)
        self.assertFalse(self.f.observer.timer.isActive())
        self.assertEqual(self.f.factory.sockets,[])
        self.assertEqual(self.f.host.page.requests,[])
        self.assertEqual(self.f.observer.metadata()["observations"],0)
        self.assertEqual(self.f.host.registry.session,before)
        self.assertNotIn("sender",self.f.observer.__dict__)
        self.assertNotIn("engine",self.f.observer.__dict__)

    def test_exact_owned_target_is_opened_only_after_strict_account_and_binding_success(self):
        for raw in ({"account_identity_verified":False,"binding_matches":True},
                    {"account_identity_verified":True,"binding_matches":False},
                    {"account_identity_verified":1,"binding_matches":True},None):
            f=self.fixture()
            self.request(f)(raw)
            self.assertEqual(f.factory.sockets,[])
            self.assertEqual(f.observer.metadata()["reason"],"ACCOUNT_UNVERIFIED")
        socket=self.opened()
        self.assertEqual(socket.opened,["ws://127.0.0.1:23456/devtools/page/PRIVATE_TARGET_ID"])
        self.assertEqual((socket.frame_limit,socket.message_limit),(cdp.MAX_WIRE_BYTES,cdp.MAX_WIRE_BYTES))

    def test_empty_periodic_check_cannot_certify_a_frame_received_after_it_started(self):
        socket=self.opened()
        prior_check=self.request()
        socket.textMessageReceived.emit(wire())
        prior_check(OK)
        self.assertEqual(self.f.observations,[])
        self.assertTrue(self.f.observer.metadata()["account_check_pending"])
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual(len(self.f.observations),1)
        self.assertFalse(self.f.observations[0].can_schedule)
        self.assertFalse(self.f.observations[0].association_verified)
        self.assertIsNone(self.f.observations[0].automation)
        self.assertIsNone(self.f.observations[0].history)

    def test_fresh_check_emits_only_its_detached_batch_and_new_frames_wait_another_check(self):
        socket=self.opened()
        socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        first=self.f.host.page.requests[-1][1]
        socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        first(OK)
        self.assertEqual([o.platform_message_id for o in self.f.observations],["PRIVATE_FIRST"])
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual([o.platform_message_id for o in self.f.observations],["PRIVATE_FIRST","PRIVATE_SECOND"])

    def test_ownership_change_from_an_observation_slot_stops_the_remaining_batch(self):
        socket=self.opened()
        prior=self.request()
        socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        prior(OK)
        self.f.observer.observation.connect(lambda _:self.f.host.registry.session.update(shop_id="PRIVATE_OTHER_SHOP"))
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual([o.platform_message_id for o in self.f.observations],["PRIVATE_FIRST"])
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observer.metadata()["reason"],"OWNERSHIP_CHANGED")

    def test_account_failure_discards_the_whole_detached_batch_and_late_callback_cannot_reopen(self):
        socket=self.opened()
        socket.textMessageReceived.emit(wire())
        callback=self.f.host.page.requests[-1][1]
        callback({"account_identity_verified":True,"binding_matches":False})
        self.assertEqual(self.f.observations,[])
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(socket.closed,1)
        callback(OK)
        self.assertEqual(len(self.f.factory.sockets),1)
        self.assertIsNone(self.f.observer._context)

    def test_expired_account_callbacks_fail_even_without_a_timer_tick(self):
        socket=self.opened()
        socket.textMessageReceived.emit(wire())
        callback=self.f.host.page.requests[-1][1]
        self.f.now+=5
        callback(OK)
        self.assertEqual(self.f.observer.metadata()["reason"],"ACCOUNT_CHECK_TIMEOUT")
        self.assertEqual(self.f.observations,[])
        self.assertEqual(socket.closed,1)

    def test_identity_page_profile_registry_and_route_changes_reject_pending_callbacks(self):
        changes=(lambda f:setattr(f.host.browser.view,"current_page",FakePage(f.host.browser.profile)),
            lambda f:setattr(f.host.page,"_profile",object()),
            lambda f:f.host.registry.session.update(shop_id="PRIVATE_OTHER_SHOP"),
            lambda f:f.host.registry.session.update(user_id="PRIVATE_OTHER_OPERATOR"),
            lambda f:f.host.registry.session.update(identity_verified=False),
            lambda f:f.host._identity_epochs.update({SID:1}),
            lambda f:f.host.page_states.update({SID:("loading","")}),
            lambda f:setattr(f.host.page,"address","https://im.jinritemai.com/pc_seller_v2/login"))
        for change in changes:
            f=self.fixture()
            callback=self.request(f)
            change(f)
            callback(OK)
            self.assertEqual(f.factory.sockets,[])
            self.assertIsNone(f.observer._context)
            self.assertEqual(f.observations,[])

    def test_socket_events_after_ownership_loss_retire_and_cannot_emit(self):
        for change in (lambda f:f.host._identity_epochs.update({SID:1}),
                       lambda f:f.host.registry.session.update(shop_id="PRIVATE_OTHER_SHOP"),
                       lambda f:setattr(f.host.browser,"profile",object())):
            f=self.fixture()
            socket=self.opened(f)
            change(f)
            socket.textMessageReceived.emit(wire())
            self.assertIsNone(f.observer._context)
            self.assertEqual(f.observations,[])
            self.assertEqual(socket.closed,1)

    def test_load_and_reconnect_generation_reject_all_old_socket_signals(self):
        old=self.opened()
        old_context=self.f.observer._context
        self.f.host.browser.view.loadStarted.emit()
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observer.metadata()["reason"],"DOCUMENT_CHANGED")
        self.request()(OK)
        new=self.f.factory.sockets[-1]
        new.connected.emit()
        context=self.f.observer._context
        self.assertNotEqual(old_context["lease"].document_epoch,context["lease"].document_epoch)
        old.connected.emit()
        old.errorOccurred.emit("PRIVATE_OLD_ERROR")
        old.textMessageReceived.emit(wire())
        self.assertIs(self.f.observer._context,context)
        self.assertEqual(new.closed,0)
        self.assertEqual(self.f.observations,[])

    def test_socket_account_and_command_timeouts_close_without_unbounded_retries(self):
        self.request()(OK)
        socket=self.f.factory.sockets[-1]
        self.f.now+=5
        self.f.observer.tick()
        self.assertEqual(self.f.observer.metadata()["reason"],"SOCKET_TIMEOUT")
        self.assertEqual(socket.closed,1)
        for _ in range(2):
            self.f.now+=30
            self.request()(OK)
            self.f.now+=5
            self.f.observer.tick()
        before=len(self.f.host.page.requests)
        self.f.now+=30
        self.f.observer.tick()
        self.assertEqual(len(self.f.host.page.requests),before)
        self.assertEqual(self.f.observer.metadata()["attempts"],3)
        f=self.fixture()
        self.request(f)(OK)
        f.factory.sockets[-1].connected.emit()
        f.now+=5
        f.observer.tick()
        self.assertEqual(f.observer.metadata()["reason"],"COMMAND_TIMEOUT")
        f=self.fixture()
        callback=self.request(f)
        f.now+=5
        f.observer.tick()
        callback(OK)
        self.assertEqual(f.observer.metadata()["reason"],"ACCOUNT_CHECK_TIMEOUT")
        self.assertEqual(f.factory.sockets,[])

    def test_fake_async_error_and_binary_retire_and_never_export_exception_details(self):
        for signal in ("error","binary","disconnected"):
            f=self.fixture()
            socket=self.opened(f)
            if signal=="error":socket.errorOccurred.emit("PRIVATE_ASYNC_ERROR_TOKEN")
            elif signal=="binary":socket.binaryMessageReceived.emit(b"PRIVATE_BINARY")
            else:socket.disconnected.emit()
            self.assertIsNone(f.observer._context)
            self.assertEqual(f.observations,[])
            self.assertEqual(socket.closed,1)

    def test_network_enable_error_retires_before_accepting_any_frame(self):
        self.request()(OK)
        socket=self.f.factory.sockets[-1]
        socket.connected.emit()
        socket.textMessageReceived.emit(json.dumps({"id":1,"error":{"code":-32000,"message":"PRIVATE_PROTOCOL_ERROR_TOKEN"}}))
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observer.metadata()["reason"],"COMMAND_ERROR")
        socket.textMessageReceived.emit(wire())
        self.assertEqual(self.f.observations,[])

    def test_sync_open_and_send_errors_cannot_restore_an_active_status_after_retirement(self):
        f=self.fixture()
        f.factory.open_behavior="error"
        self.request(f)(OK)
        self.assertIsNone(f.observer._context)
        self.assertEqual(f.observer.metadata()["reason"],"SOCKET_ERROR")
        f=self.fixture()
        f.factory.open_behavior="connected"
        f.factory.send_behavior="error"
        self.request(f)(OK)
        self.assertIsNone(f.observer._context)
        self.assertEqual(f.observer.metadata()["reason"],"SOCKET_ERROR")

    def test_observation_slot_dispose_cannot_be_followed_by_an_observing_status(self):
        socket=self.opened()
        self.f.observer.observation.connect(lambda _:self.f.observer.dispose())
        socket.textMessageReceived.emit(wire())
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual(len(self.f.observations),1)
        self.assertEqual(self.f.observer.metadata()["reason"],"DISPOSED")
        self.assertTrue(self.f.observer.metadata()["disposed"])

    def test_dispose_drops_pending_and_prevents_load_socket_callbacks_or_retry(self):
        socket=self.opened()
        socket.textMessageReceived.emit(wire())
        callback=self.f.host.page.requests[-1][1]
        self.f.observer.dispose()
        self.f.observer.dispose()
        callback(OK)
        socket.connected.emit()
        socket.textMessageReceived.emit(wire())
        self.f.host.browser.view.loadStarted.emit()
        self.f.observer.tick()
        self.assertEqual(self.f.observer.metadata()["reason"],"DISPOSED")
        self.assertEqual(socket.closed,1)
        self.assertEqual(self.f.observations,[])

    def test_local_page_registry_and_js_exceptions_fail_closed_without_private_text(self):
        self.f.host.registry.fail=True
        self.f.observer.tick()
        self.assertEqual(self.f.factory.sockets,[])
        self.f.host.registry.fail=False
        self.f.host.page.fail=True
        self.f.observer.tick()
        self.assertEqual(self.f.observer.metadata()["reason"],"ACCOUNT_CHECK_FAILED")
        f=self.fixture()
        f.factory.open_behavior="raise"
        self.request(f)(OK)
        self.assertEqual(f.observer.metadata()["reason"],"SOCKET_OPEN_FAILED")
        self.assertIsNone(f.observer._context)


if __name__=="__main__":
    unittest.main()
