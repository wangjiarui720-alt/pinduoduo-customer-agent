import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QUrl
from core.embedded_sessions import PLATFORMS
from core.reception_routes import (ReceptionHandoff, reception_page_kind,
                                   reception_page_message, chat_handoff_url)


class ReceptionRouteTests(unittest.TestCase):
    def session(self, platform):
        return {"platform": platform, **PLATFORMS[platform]}

    def test_background_handoff_shares_once_budget_and_respects_current_navigation(self):
        from ui.platform_browser import PlatformBrowser
        session = self.session("douyin")
        entry = QUrl(session["entry_url"])
        merchant = QUrl("https://fxg.jinritemai.com/ffa/mshop/homepage/index")
        profile = object()
        page = Mock(profile=lambda: profile, requestedUrl=Mock(return_value=entry))
        view = SimpleNamespace(page=lambda: page, url=lambda: merchant, load=Mock())
        browser = SimpleNamespace(session=session, view=view, _page=page, profile=profile,
                                  _disposed=False, _page_loading=True, _handoff=ReceptionHandoff(session))
        self.assertFalse(PlatformBrowser.advance_loading_workbench(browser))
        page.requestedUrl.return_value = QUrl(session["login_url"])
        self.assertFalse(PlatformBrowser.advance_loading_workbench(browser))
        view.load.assert_not_called()

        page.requestedUrl.return_value = merchant
        self.assertTrue(PlatformBrowser.advance_loading_workbench(browser))
        view.load.assert_called_once_with(entry)
        self.assertIsNone(browser._handoff.observe(merchant.toString(), page))
        self.assertFalse(PlatformBrowser.advance_loading_workbench(browser))

    def test_pdd_starts_chat_regardless_of_profile_directory_presence(self):
        from ui.platform_browser import initial_reception_url
        with TemporaryDirectory() as directory:
            for profile in (Path(directory), Path(directory) / "not-created"):
                session = {**self.session("pinduoduo"), "profile_dir": str(profile)}
                self.assertEqual(initial_reception_url(session), session["entry_url"])

    def test_douyin_starts_login_to_avoid_expired_chat_shell(self):
        from ui.platform_browser import initial_reception_url
        session = self.session("douyin")
        self.assertEqual(initial_reception_url(session), session["login_url"])

    def test_custom_platform_uses_configured_login_then_entry_fallback(self):
        from ui.platform_browser import initial_reception_url
        session = {"platform": "web_custom", "entry_url": "https://example.com/chat"}
        self.assertEqual(initial_reception_url(session), session["entry_url"])
        session["login_url"] = "https://example.com/login"
        self.assertEqual(initial_reception_url(session), session["login_url"])

    def test_merchant_dashboard_is_not_a_chat_page(self):
        for platform, url in (("pinduoduo", "https://mms.pinduoduo.com/home/"),
                              ("douyin", "https://fxg.jinritemai.com/ffa/mshop/homepage/index")):
            session = self.session(platform)
            self.assertEqual(reception_page_kind(session, url), "merchant")
            self.assertEqual(chat_handoff_url(session, url), session["entry_url"])

    def test_login_is_not_chat_or_success(self):
        for platform in PLATFORMS:
            if platform == "weixin_store":
                # 视频号例外（用户指定 2026-11-21）：扫码/登录入口就是客服接待页
                # /shop/kf，未登录时微信自行跳登录并回到该页。
                continue
            if platform == "kuaishou":
                # 快手例外（用户指定）：登录页就是快语工作台本身，旧的
                # login.kwaixiaodian.com 打开的是开店/注册页。未登录时服务端
                # 会重定向到登录域，由 test_kuaishou_login_domain_still_reported 覆盖。
                continue
            session = self.session(platform)
            self.assertEqual(reception_page_kind(session, session["login_url"]), "login")
            self.assertFalse(chat_handoff_url(session, session["login_url"]))
            self.assertIn("尚未进入", reception_page_message(session, session["login_url"]))

    def test_kuaishou_login_domain_still_reported(self):
        """快手：登录页=快语工作台；未登录被重定向到登录域时仍要如实报 login。"""
        session = self.session("kuaishou")
        self.assertEqual(session["login_url"], "https://im.kwaixiaodian.com/pc")
        self.assertEqual(
            reception_page_kind(session, "https://login.kwaixiaodian.com/"), "login")
        self.assertEqual(
            reception_page_kind(session, session["login_url"]), "chat_url")

    def test_chat_url_does_not_claim_authenticated_or_ready(self):
        for platform in PLATFORMS:
            if platform in ("taobao", "tmall", "kuaishou"):
                continue  # 千牛/快手入口是工作台（管理页），见各自特例用例
            session = self.session(platform)
            self.assertEqual(reception_page_kind(session, session["entry_url"]), "chat_url")
            self.assertIn("待核验", reception_page_message(session, session["entry_url"]))

    def test_kuaishou_entry_is_kuaiyu_chat_not_onboarding(self):
        """快手（2026-11-21 现场修正）：入口必须是快语聊天页。

        旧入口 `s.kwaixiaodian.com/` 实测是**开店引导页**（入驻流程 + 多弹窗），
        既不是后台也不是接待页，用户必须手点后台→客服才能到快语；等价于
        「扫码登录后停在开店页」。现在入口直指 im.kwaixiaodian.com/pc。
        后台页仍然是 merchant（登录后落回后台时由 chat_handoff 再跳一次）。
        """
        session = self.session("kuaishou")
        self.assertEqual(
            reception_page_kind(session, session["entry_url"]), "chat_url")
        self.assertEqual(
            reception_page_kind(session, "https://s.kwaixiaodian.com/zone/home"), "merchant")
        self.assertEqual(
            reception_page_kind(session, "https://im.kwaixiaodian.com/pc"), "chat_url")
        # 登录后落回后台时，必须还能自动跳回快语（entry_url 为空时的兜底）。
        self.assertEqual(
            chat_handoff_url({**session, "entry_url": ""},
                             "https://s.kwaixiaodian.com/zone/home"),
            "https://im.kwaixiaodian.com/pc")

    def test_kuaishou_backend_subpaths_still_handoff_to_chat(self):
        """快术后台的子路径变体也必须判 merchant，否则不会跳去快语。

        实测：登录后落点是 `s.kwaixiaodian.com/zone/home`（首屏还带弹窗），
        精确表匹配不到 `/zone/home/index` 之类的变体时页面被判 other，
        chat_handoff 不触发 —— 用户就永远停在店铺后台。
        """
        session = {**self.session("kuaishou"), "entry_url": ""}
        for url in ("https://s.kwaixiaodian.com/zone/home",
                    "https://s.kwaixiaodian.com/zone/home/index",
                    "https://s.kwaixiaodian.com/zone/home/index?from=login",
                    "https://s.kwaixiaodian.com/zone-origin/kf"):
            self.assertEqual(reception_page_kind(session, url), "merchant", url)
            self.assertEqual(chat_handoff_url(session, url),
                             "https://im.kwaixiaodian.com/pc", url)

    def test_weixin_store_entry_and_login_pinned_to_kf(self):
        """用户指定：视频号入口与扫码页都固定为客服接待页 /shop/kf。"""
        session = self.session("weixin_store")
        self.assertEqual(session["entry_url"],
                         "https://store.weixin.qq.com/shop/kf")
        self.assertEqual(session["login_url"],
                         "https://store.weixin.qq.com/shop/kf")
        self.assertEqual(
            reception_page_kind(session, session["entry_url"]), "chat_url")
        # 后台子页仍在同一聊天前缀内（宽匹配，避免子页变化卡死预检）。
        self.assertEqual(
            reception_page_kind(session, "https://store.weixin.qq.com/shop/home"),
            "chat_url")

    def test_weixin_store_wide_route_and_kf_page_same_domain(self):
        """微信小店（2026-11-18 实测后回退）：/shop 宽匹配——路由拆分
        （仅 /shop/kf 算聊天页）会让停在 /shop/home 的页面被 fleet 预检
        卡死（"检查店铺/全部接待"点不了）。reader 在后台首页如实
        CONVERSATION_NOT_OPEN，fleet 周期重试至用户进入客服页。"""
        session = self.session("weixin_store")
        self.assertEqual(
            reception_page_kind(session, session["entry_url"]), "chat_url")
        self.assertEqual(
            reception_page_kind(session, "https://store.weixin.qq.com/shop/home"), "chat_url")
        self.assertEqual(
            reception_page_kind(session, "https://store.weixin.qq.com/shop/kf"), "chat_url")
        self.assertIn("待核验", reception_page_message(session, session["entry_url"]))

    def test_qianniu_workbench_is_the_entry_and_chat_is_the_single_buyer_page(self):
        """千牛：入口是能渲染的工作台，聊天页是内嵌 H5 单买家会话页。"""
        for platform in ("taobao", "tmall"):
            session = self.session(platform)
            # 入口是工作台，属于管理后台，不能谎称已进入客服页
            self.assertEqual(
                reception_page_kind(session, session["entry_url"]), "other")
            self.assertIn("尚未确认", reception_page_message(session, session["entry_url"]))
            # 真正的聊天页是千牛内嵌的「智能客服」H5（每个买家一个会话页）
            chat = ("https://market.m.taobao.com/app/crs-qn/"
                    "Intelligent-customer-service/index.html")
            self.assertEqual(reception_page_kind(session, chat), "chat_url")
            self.assertIn("待核验", reception_page_message(session, chat))
            self.assertEqual(reception_page_kind(session, session["login_url"]), "login")
            # 用户记住的页面优先级最高，仍然生效
            session["custom_chat_url"] = chat + "?chatNick=someone"
            self.assertEqual(reception_page_kind(session, session["custom_chat_url"]), "chat_url")
            self.assertIn("待核验", reception_page_message(session, session["custom_chat_url"]))

    def test_forwarding_is_bounded_and_cannot_loop(self):
        session = self.session("douyin")
        self.assertFalse(chat_handoff_url(session, "https://fxg.jinritemai.com/ffa/mshop/homepage/index", True))
        self.assertFalse(chat_handoff_url(session, session["entry_url"]))

    def test_external_pages_other_admin_routes_and_http_are_not_forwarded(self):
        session = self.session("pinduoduo")
        for url in ("https://mms.pinduoduo.com.evil.example/home", "http://mms.pinduoduo.com/home",
                    "https://mms.pinduoduo.com/goods/list", "https://other.example/home",
                    "https://mms.pinduoduo.com:8443/home",
                    "https://name:password@mms.pinduoduo.com/home"):
            self.assertFalse(chat_handoff_url(session, url))

    def test_unverified_custom_platform_is_not_claimed_to_be_chat(self):
        session = {"platform": "web_custom", "entry_url": "https://example.com/admin"}
        self.assertEqual(reception_page_kind(session, session["entry_url"]), "other")
        self.assertFalse(chat_handoff_url(session, session["entry_url"]))

    def test_delayed_navigation_does_not_override_a_new_page(self):
        from ui.platform_browser import PlatformBrowser
        view = Mock()
        view.url.return_value = QUrl("https://mms.pinduoduo.com/goods/list")
        target = self.browser_target(view)
        operation = target._handoff.observe("https://mms.pinduoduo.com/home", target._page)
        PlatformBrowser._finish_chat_handoff(target, operation)
        view.load.assert_not_called()

    def test_disposed_browser_does_not_navigate(self):
        from ui.platform_browser import PlatformBrowser
        target = SimpleNamespace(_disposed=True, view=Mock())
        PlatformBrowser._finish_chat_handoff(target, None)
        target.view.load.assert_not_called()

    def test_login_retry_proof_requires_a_current_main_page_network_failure(self):
        from PyQt6.QtWebEngineCore import QWebEngineLoadingInfo
        from ui.platform_browser import PlatformBrowser

        session = self.session("douyin")
        login = QUrl(session["login_url"])
        page = Mock()
        page.url.return_value = login
        view = Mock()
        view.page.return_value = page
        target = SimpleNamespace(session=session, view=view, _page=page, _disposed=False,
                                 _page_loading=False, current_route_kind="login",
                                 _failed_login_load=None, sender=lambda: page)
        status = QWebEngineLoadingInfo.LoadStatus
        domain = QWebEngineLoadingInfo.ErrorDomain
        event = Mock()
        event.url.return_value = login
        event.status.return_value = status.LoadFailedStatus
        event.errorDomain.return_value = domain.HttpErrorDomain
        event.isErrorPage.return_value = True
        PlatformBrowser._track_login_load(target, event)
        self.assertTrue(PlatformBrowser.login_page_load_failed(target))

        page.url.return_value = QUrl(session["entry_url"])
        self.assertFalse(PlatformBrowser.login_page_load_failed(target))
        page.url.return_value = login
        for result, reason, error_page in (
                (status.LoadStoppedStatus, domain.HttpErrorDomain, True),
                (status.LoadFailedStatus, domain.CertificateErrorDomain, True),
                (status.LoadFailedStatus, domain.HttpErrorDomain, False),
                (status.LoadSucceededStatus, domain.NoErrorDomain, False)):
            with self.subTest(result=result, reason=reason, error_page=error_page):
                event.status.return_value = result
                event.errorDomain.return_value = reason
                event.isErrorPage.return_value = error_page
                PlatformBrowser._track_login_load(target, event)
                self.assertFalse(PlatformBrowser.login_page_load_failed(target))

    def test_repeated_merchant_load_only_schedules_one_attempt(self):
        from ui.platform_browser import PlatformBrowser
        view = Mock()
        view.url.return_value = QUrl("https://mms.pinduoduo.com/home")
        target = self.browser_target(view)
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            PlatformBrowser._load_finished(target, True)
            PlatformBrowser._load_finished(target, True)
            # 头像提取另有一个 1500ms 定时器，这里只统计聊天跳转（1200ms）的排期次数。
            handoff = [call for call in schedule.call_args_list if call.args[0] == 1200]
            self.assertEqual(len(handoff), 1)

    def browser_target(self, view=None):
        from ui.platform_browser import PlatformBrowser
        session = self.session("pinduoduo")
        target = SimpleNamespace(_disposed=False, _page_loading=False, _page=object(),
            view=view or Mock(), session=session, page_state=Mock(), _popup_pages={},
            _popup_loading={}, _popup_login_pages=set(), _handoff=ReceptionHandoff(session),
            _extract_shop_avatar=Mock(), _promote_popup_page=Mock(), _wave_trace=Mock(),
            # 2026-11-22 快手/视频号店铺名同步：_load_finished 新增第二个
            # 1500ms 定时器；隔离 target 只需可被 singleShot 引用。
            _extract_shop_name=Mock())
        for name in ("_observe_main_location", "_finish_chat_handoff"):
            setattr(target, name, MethodType(getattr(PlatformBrowser, name), target))
        return target

    def test_spa_route_change_can_schedule_without_load_finished(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        target.view.url.return_value = QUrl("https://mms.pinduoduo.com/home")
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            PlatformBrowser._url_changed(target, target.view.url())
            schedule.assert_called_once()
            schedule.call_args.args[1]()
        self.assertEqual(target.view.load.call_args.args[0].toString(), target.session["entry_url"])

    def test_route_kind_is_updated_before_status_signal_and_does_not_certify_login(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        observed = []
        target.page_state.emit.side_effect = lambda kind, text: observed.append(
            (target.current_route_kind, kind, text))
        PlatformBrowser._url_changed(target, QUrl(target.session["login_url"]))
        self.assertEqual(observed[-1][0], "login")
        PlatformBrowser._url_changed(target, QUrl(target.session["entry_url"]))
        self.assertEqual(observed[-1][0], "chat_url")
        self.assertIn("待核验", observed[-1][2])
        self.assertEqual(target._wave_trace.call_count, 2)

    def test_open_chat_redirect_login_still_has_one_handoff(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        PlatformBrowser.open_workbench(target)
        target.view.load.reset_mock()
        PlatformBrowser._url_changed(target, QUrl(target.session["login_url"]))
        target.view.url.return_value = QUrl("https://mms.pinduoduo.com/home")
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            PlatformBrowser._url_changed(target, target.view.url())
            schedule.call_args.args[1]()
            PlatformBrowser._url_changed(target, QUrl(target.session["login_url"]))
            PlatformBrowser._url_changed(target, target.view.url())
            schedule.assert_called_once()
        target.view.load.assert_called_once()

    def test_main_page_load_failure_cancels_pending_handoff(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        operation = target._handoff.observe("https://mms.pinduoduo.com/home", target._page)
        PlatformBrowser._load_finished(target, False)
        target.view.url.return_value = QUrl(operation.source_url)
        target._finish_chat_handoff(operation)
        target.view.load.assert_not_called()

    def _failed_douyin_login(self):
        target = self.browser_target()
        target.session = self.session("douyin")
        target._handoff = ReceptionHandoff(target.session)
        target._avatar_page_epoch = 7
        target._failed_login_load = None
        current = QUrl(target.session["login_url"])
        target._page = Mock()
        target._page.url.return_value = current
        target.view.url.return_value = current
        target.view.page.return_value = target._page
        return target

    def test_failed_navigation_retaining_a_rendered_login_form_becomes_ready_for_login(self):
        from ui.platform_browser import PlatformBrowser
        target = self._failed_douyin_login()
        PlatformBrowser._load_finished(target, False)
        target._page.runJavaScript.assert_called_once()
        target._page.runJavaScript.call_args.args[-1](True)
        self.assertEqual(target.page_state.emit.call_args.args,
                         ("ready", "平台登录页 · 尚未进入客服聊天界面"))
        target.view.load.assert_not_called()
        target.view.reload.assert_not_called()

    def test_login_probe_ignores_missing_form_and_late_results_after_navigation(self):
        from ui.platform_browser import PlatformBrowser
        for change in ("missing_form", "changed_generation", "replaced_page", "error_document"):
            with self.subTest(change=change):
                target = self._failed_douyin_login()
                PlatformBrowser._load_finished(target, False)
                callback = target._page.runJavaScript.call_args.args[-1]
                if change == "changed_generation":
                    target._avatar_page_epoch += 1
                elif change == "replaced_page":
                    target.view.page.return_value = Mock()
                elif change == "error_document":
                    target._failed_login_load = (target._page, target._page.url())
                callback(change != "missing_form")
                target.page_state.emit.assert_called_once()
                self.assertEqual(target.page_state.emit.call_args.args[0], "error")
                target.view.reload.assert_not_called()

    def test_real_login_network_error_keeps_the_existing_failure_path(self):
        from ui.platform_browser import PlatformBrowser
        target = self._failed_douyin_login()
        target._failed_login_load = (target._page, target._page.url())
        PlatformBrowser._load_finished(target, False)
        target._page.runJavaScript.assert_not_called()
        self.assertEqual(target.page_state.emit.call_args.args[0], "error")

    def test_order_popup_is_kept_but_chat_popup_is_promoted(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        popup, dialog, view = object(), Mock(), Mock()
        target._popup_pages[popup] = (dialog, view)
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            PlatformBrowser._popup_url_changed(target, popup, QUrl("https://mms.pinduoduo.com/orders/detail"))
            schedule.assert_not_called()
            PlatformBrowser._popup_url_changed(target, popup, QUrl(target.session["entry_url"]))
            self.assertEqual(schedule.call_args.args[0], 0)
            schedule.call_args.args[1]()
        target._promote_popup_page.assert_called_once_with(popup)

    def test_popup_login_can_handoff_spa_but_normal_popup_dashboard_cannot(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        popup, view = object(), Mock()
        target._popup_pages[popup] = (Mock(), view)
        merchant = QUrl("https://mms.pinduoduo.com/home")
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            PlatformBrowser._popup_url_changed(target, popup, merchant)
            schedule.assert_not_called()
            PlatformBrowser._popup_url_changed(target, popup, QUrl(target.session["login_url"]))
            PlatformBrowser._popup_url_changed(target, popup, merchant)
            view.url.return_value = merchant
            schedule.call_args.args[1]()
        self.assertEqual(view.load.call_args.args[0].toString(), target.session["entry_url"])

    def test_login_creator_popup_can_land_directly_on_merchant_then_handoff(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        target.session = self.session("douyin")
        target._handoff = ReceptionHandoff(target.session)
        creator, popup, view = Mock(), object(), Mock()
        creator.url.return_value = QUrl(target.session["login_url"])
        target._popup_pages[popup] = (Mock(), view)
        PlatformBrowser._inherit_popup_login_intent(target, creator, popup)
        self.assertIn(popup, target._popup_login_pages)
        merchant = QUrl("https://fxg.jinritemai.com/ffa/mshop/homepage/index")
        view.url.return_value = merchant
        with patch("ui.platform_browser.QTimer.singleShot") as schedule:
            # SSO has not navigated the popup through our known login URL.
            PlatformBrowser._popup_url_changed(target, popup, merchant)
            schedule.assert_called_once()
            schedule.call_args.args[1]()
        self.assertEqual(view.load.call_args.args[0].toString(), target.session["entry_url"])

    def test_chat_order_and_lookalike_login_creators_do_not_transfer_login_intent(self):
        from ui.platform_browser import PlatformBrowser
        target = self.browser_target()
        for url in (target.session["entry_url"], "https://mms.pinduoduo.com/orders/detail",
                    "https://mms.pinduoduo.com.evil.example/login/",
                    "https://mms.pinduoduo.com/home"):
            with self.subTest(url=url):
                creator, popup = Mock(), object()
                creator.url.return_value = QUrl(url)
                target._popup_pages[popup] = (Mock(), Mock())
                PlatformBrowser._inherit_popup_login_intent(target, creator, popup)
                self.assertNotIn(popup, target._popup_login_pages)
                with patch("ui.platform_browser.QTimer.singleShot") as schedule:
                    PlatformBrowser._popup_url_changed(target, popup, QUrl("https://mms.pinduoduo.com/home"))
                    schedule.assert_not_called()


class ReceptionHandoffTests(unittest.TestCase):
    def setUp(self):
        self.session = {"platform": "pinduoduo", **PLATFORMS["pinduoduo"]}
        self.flow = ReceptionHandoff(self.session)
        self.merchant = "https://mms.pinduoduo.com/home"

    def test_login_chat_merchant_redirect_cycle_is_bounded(self):
        self.assertIsNone(self.flow.observe(self.session["entry_url"]))
        self.assertIsNone(self.flow.observe(self.session["login_url"]))
        operation = self.flow.observe(self.merchant)
        self.assertEqual(self.flow.claim(operation, self.merchant), self.session["entry_url"])
        for _ in range(3):
            self.assertIsNone(self.flow.observe(self.session["entry_url"]))
            self.assertIsNone(self.flow.observe(self.session["login_url"]))
            self.assertIsNone(self.flow.observe(self.merchant))

    def test_only_explicit_new_cycle_rearms_and_invalidates_old_timer(self):
        stale = self.flow.observe(self.merchant)
        self.flow.reset()
        current = self.flow.observe(self.merchant)
        self.assertFalse(self.flow.claim(stale, self.merchant))
        self.assertEqual(self.flow.claim(current, self.merchant), self.session["entry_url"])
        self.flow.reset()
        self.assertIsNotNone(self.flow.observe(self.merchant))

    def test_navigating_away_and_back_does_not_reuse_stale_timer(self):
        stale = self.flow.observe(self.merchant)
        self.flow.observe("https://mms.pinduoduo.com/goods/list")
        current = self.flow.observe(self.merchant)
        self.assertFalse(self.flow.claim(stale, self.merchant))
        self.assertTrue(self.flow.claim(current, self.merchant))

    def test_main_and_popup_share_a_single_navigation_allowance(self):
        main = self.flow.observe(self.merchant, "main")
        popup = self.flow.observe(self.merchant, "popup")
        self.assertTrue(self.flow.claim(popup, self.merchant))
        self.assertFalse(self.flow.claim(main, self.merchant))

    def test_loading_page_can_be_observed_without_consuming_attempt(self):
        self.assertIsNone(self.flow.observe(self.merchant, allow_handoff=False))
        operation = self.flow.observe(self.merchant)
        self.flow.cancel("main")
        self.assertFalse(self.flow.claim(operation, self.merchant))
        self.assertIsNotNone(self.flow.observe(self.merchant))


if __name__ == "__main__":
    unittest.main()
