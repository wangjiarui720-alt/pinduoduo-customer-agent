"""会话过期处理的安全回归测试。"""

import asyncio
from unittest import TestCase
from unittest.mock import Mock, patch

from Channel.pinduoduo.utils.base_request import BaseRequest


class SessionRefreshBehaviorTests(TestCase):
    def test_refresh_helpers_reject_login_and_require_session_cookie(self):
        """失效 profile 不应凭空被当成有效会话。"""
        from Channel.pinduoduo import pdd_login

        self.assertTrue(pdd_login._is_login_url("https://mms.pinduoduo.com/login?redirect=/home"))
        self.assertFalse(pdd_login._is_login_url("https://mms.pinduoduo.com/home/"))
        self.assertFalse(pdd_login._has_session_cookie([{"name": "foo", "value": "bar"}]))
        self.assertTrue(pdd_login._has_session_cookie([{"name": "JSESSIONID", "value": "session"}]))
        self.assertFalse(pdd_login._has_authenticated_cookie([{"name": "_nano_fp", "value": "visitor"}]))
        self.assertTrue(pdd_login._has_authenticated_cookie([{"name": "PASS_ID", "value": "session"}]))

    def test_refresh_page_rejects_delayed_login_redirect(self):
        """页面先短暂显示 /home、随后跳 /login 时必须判定失效。"""
        from Channel.pinduoduo import pdd_login

        class Locator:
            async def count(self):
                return 0

        class DelayedRedirectPage:
            def __init__(self):
                self.url = "https://mms.pinduoduo.com/home/"
                self.ticks = 0

            async def title(self):
                return "拼多多 商家后台"

            def locator(self, _selector):
                return Locator()

            async def wait_for_timeout(self, _ms):
                self.ticks += 1
                # Give the validator one stable tick, then emulate a delayed
                # platform redirect to the login page.
                if self.ticks == 2:
                    self.url = "https://mms.pinduoduo.com/login?redirect=/home/"
                await asyncio.sleep(0.01)

        login = pdd_login.PDDLogin("demo", "")
        page = DelayedRedirectPage()
        result = asyncio.run(login._validate_authenticated_page(page, timeout_ms=2500))
        self.assertFalse(result)

    def test_refresh_success_does_not_mark_online_before_ws_auth(self):
        """刷新 cookies 后，在线状态必须等待 WebSocket AUTH_OK。"""
        with patch.object(BaseRequest, "_init_account_info"):
            request = BaseRequest(shop_id="shop-refresh-online", user_id="buyer-refresh-online")
        request.account_name = "测试店铺"

        fake_db = Mock()
        fake_module = Mock()

        async def refresh_ok(*_args):
            return {"cookies": '{"session":"new"}'}

        fake_module.refresh_pdd_cookies = refresh_ok
        with patch("Channel.pinduoduo.utils.base_request.db_manager", fake_db), \
             patch.object(request, "_get_account_credentials", return_value=("店铺", "")), \
             patch("Channel.pinduoduo.utils.base_request.importlib.import_module", return_value=fake_module), \
             patch.object(request, "_apply_new_cookies"):
            result = request._relogin_and_update_cookies()

        self.assertTrue(result)
        online_calls = [
            call for call in fake_db.update_account_status.call_args_list
            if call.args[-1] == 1
        ]
        self.assertEqual(online_calls, [])

    def test_refresh_driver_is_serialized_across_accounts(self):
        """多店铺同时巡检时，不应并发启动持久化 Playwright 驱动。"""
        from Channel.pinduoduo import pdd_login

        class FakeLogin:
            active = 0
            max_active = 0

            def __init__(self, name, password):
                self.name = name
                self.password = password
                self.channel_name = "pinduoduo"
                self.last_refresh_error = None
                self.logger = Mock()

            async def refresh_cookies(self):
                type(self).active += 1
                type(self).max_active = max(type(self).max_active, type(self).active)
                try:
                    await asyncio.sleep(0.01)
                    return '{"session":"ok"}'
                finally:
                    type(self).active -= 1

            def Set_user_info(self, _cookies):
                return "user", self.name, "mall"

            def Set_shop_info(self, _cookies):
                return "shop", "店铺", "logo"

        async def run_refreshes():
            return await asyncio.gather(
                *(pdd_login.refresh_pdd_cookies(name) for name in ("a", "b", "c"))
            )

        with patch.object(pdd_login, "PDDLogin", FakeLogin):
            results = asyncio.run(run_refreshes())

        self.assertEqual(FakeLogin.max_active, 1)
        self.assertTrue(all(isinstance(result, dict) for result in results))

    def test_refresh_does_not_block_on_profile_lookup(self):
        """会话刷新只返回 cookies，不把资料接口放进恢复关键路径。"""
        from Channel.pinduoduo import pdd_login

        class CookiesOnlyLogin:
            channel_name = "pinduoduo"
            last_refresh_error = None

            def __init__(self, name, password):
                self.name = name
                self.password = password
                self.logger = Mock()

            async def refresh_cookies(self):
                return '{"session":"ok"}'

            def Set_user_info(self, _cookies):  # pragma: no cover - should not run
                raise AssertionError("资料查询不应阻塞 cookies 刷新")

            def Set_shop_info(self, _cookies):  # pragma: no cover - should not run
                raise AssertionError("资料查询不应阻塞 cookies 刷新")

        async def run_refresh():
            return await pdd_login.refresh_pdd_cookies("a")

        with patch.object(pdd_login, "PDDLogin", CookiesOnlyLogin):
            result = asyncio.run(run_refresh())

        self.assertEqual(result["cookies"], '{"session":"ok"}')

    def test_driver_unavailable_does_not_force_offline(self):
        """临时 Playwright 驱动故障应保留旧会话，等待下一轮恢复。"""
        with patch.object(BaseRequest, "_init_account_info"):
            request = BaseRequest(shop_id="shop-1", user_id="buyer-1")
        request.account_name = "测试店铺"

        async def unavailable_refresh(*_args):
            return {
            "status": "UNAVAILABLE",
            "reason": "PLAYWRIGHT_DRIVER",
            }

        fake_module = Mock(refresh_pdd_cookies=unavailable_refresh)
        with patch.object(request, "_get_account_credentials", return_value=("店铺", "")), \
             patch("Channel.pinduoduo.utils.base_request.importlib.import_module", return_value=fake_module), \
             patch.object(request, "_mark_account_offline") as mark_offline:
            result = request._relogin_and_update_cookies()

        self.assertIsNone(result)
        mark_offline.assert_not_called()

    def test_websocket_connection_restores_online_status(self):
        """成功建立 WebSocket 后，旧的临时离线标记应被清除。"""
        from Channel.pinduoduo.core import pdd_lifecycle

        lifecycle = object.__new__(pdd_lifecycle.LifecycleMixin)
        lifecycle.channel_name = "pinduoduo"
        lifecycle.logger = Mock()
        fake_db = Mock()
        fake_db.update_account_status.return_value = True

        with patch.object(pdd_lifecycle, "db_manager", fake_db):
            lifecycle._sync_account_online("shop-1", "buyer-1", "测试店铺")

        fake_db.update_account_status.assert_called_once_with(
            "pinduoduo", "shop-1", "buyer-1", 1
        )
    def test_expired_response_waits_for_refresh_before_offline(self):
        with patch.object(BaseRequest, "_init_account_info"):
            request = BaseRequest(shop_id="shop-1", user_id="buyer-1")
        request.account_name = "测试店铺"
        expired = {"error_code": 43001, "error_msg": "会话已过期"}

        fake_db = Mock()
        with patch("Channel.pinduoduo.utils.base_request.db_manager", fake_db):
            self.assertTrue(request._is_session_expired(expired))

        fake_db.update_account_status.assert_not_called()

    def test_refresh_cooldown_does_not_mark_account_offline(self):
        with patch.object(BaseRequest, "_init_account_info"):
            request = BaseRequest(
                shop_id="shop-1", user_id="buyer-1", max_retries=0
            )
        request.account_name = "测试店铺"
        expired = {"error_code": 43001, "error_msg": "会话已过期"}

        response = Mock(status_code=200)
        response.json.return_value = expired
        with patch.object(request, "_relogin_and_update_cookies", return_value=None), \
             patch.object(request, "_mark_account_offline") as mark_offline:
            result = request._execute_with_retry(lambda: response)

        self.assertEqual(result, expired)
        mark_offline.assert_not_called()


if __name__ == "__main__":
    import unittest

    unittest.main()
