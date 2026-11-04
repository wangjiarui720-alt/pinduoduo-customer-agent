"""
拼多多账号异步登录认证
"""
import os
# 必须在导入 playwright 之前设置浏览器路径
from pathlib import Path
from utils.path_utils import get_app_dir
from utils.logger_loguru import get_logger

# 设置 Playwright 浏览器路径
app_dir = get_app_dir()
browsers_path = app_dir / ".browsers"
if browsers_path.exists():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)
    logger_temp = get_logger("Pdd_login_init")
    logger_temp.info(f"设置 Playwright 浏览器路径: {browsers_path}")
else:
    # 回退到用户目录
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(os.getenv("LOCALAPPDATA", ""), "ms-playwright")

from http import cookies
import requests
import json
import hashlib
import asyncio
import threading
from typing import Optional, Dict, Any, Tuple
import sys
from database import db_manager
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError
from Channel.pinduoduo.utils.API.get_shop_info import GetShopInfo
from Channel.pinduoduo.utils.API.get_user_info import GetUserInfo

# 多店铺巡检可能同时触发持久化浏览器刷新。Playwright driver 在 Windows
# 上不能稳定承受多个 launch_persistent_context 并发启动，因此统一排队。
# 使用线程信号量而不是 asyncio.Semaphore，兼容项目为每次同步请求创建
# 独立事件循环的调用方式。
_PLAYWRIGHT_REFRESH_SEMAPHORE = threading.BoundedSemaphore(value=1)

# These cookies are not sufficient on their own to prove that a profile is
# authenticated, but an authenticated page without any of them is not useful
# to the HTTP/WebSocket layers.  Keep this check deliberately permissive: the
# platform has used different subsets of these names over time.
_SESSION_COOKIE_NAMES = frozenset({
    "PASS_ID", "JSESSIONID", "ru1k", "ru2k", "_a42", "_f77",
    "_nano_fp", "_bee", "rckk",
})
_AUTH_COOKIE_NAMES = frozenset({"PASS_ID", "JSESSIONID"})


def _is_login_url(url: str) -> bool:
    """Return whether *url* is a known login route.

    Refresh used to treat a timeout while waiting for ``/login`` as success.
    Keeping this small helper pure makes the redirect edge cases easy to test
    without starting a browser.
    """
    normalized = str(url or "").lower()
    return "/login" in normalized or "login.html" in normalized


def _has_session_cookie(cookies_list) -> bool:
    """Check for at least one non-empty platform session cookie."""
    for cookie in cookies_list or []:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "")
        value = str(cookie.get("value") or "").strip()
        if name in _SESSION_COOKIE_NAMES and value:
            return True
    return False


def _has_authenticated_cookie(cookies_list) -> bool:
    """Require a cookie that can authenticate merchant HTTP/WS requests.

    Fingerprint/visitor cookies (for example ``_nano_fp`` or ``_bee``) are
    useful to the browser but are not proof that the merchant session is
    still valid.  Refresh must not persist those weak cookies as a successful
    login state.
    """
    for cookie in cookies_list or []:
        if not isinstance(cookie, dict):
            continue
        name = str(cookie.get("name") or "")
        value = str(cookie.get("value") or "").strip()
        if name in _AUTH_COOKIE_NAMES and value:
            return True
    return False

class PDDLogin():
    def __init__(self,name,password):
        self.logger = get_logger("Pdd_login")
        self.channel_name = "pinduoduo"  # 渠道名称固定为"pinduoduo"
        self.base_url = "https://mms.pinduoduo.com/login"
        self.name = name
        self.password = password
        self.last_refresh_error = None
    async def login(self):
        """使用账号密码登录
        
        Args:
            name: 账号名称
            password: 账号密码

        """
        try:
            # 启动Playwright
            playwright = await async_playwright().start()
            
            # 创建独立的用户数据目录，避免多实例冲突
            user_data_dir = str(app_dir / "user_data" / self.name)
            self.logger.debug(f"使用用户数据目录: {user_data_dir}")
            
            # 使用持久化上下文，自动处理用户数据目录
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=False,
                args=[
                    '--disable-gpu',
                    '--no-sandbox',
                    '--disable-dev-shm-usage',
                    '--disable-blink-features=AutomationControlled',
                    '--disable-notifications',  # 禁用通知
                    '--disable-web-security',
                    '--disable-features=VizDisplayCompositor'
                ]
            )
            
            page = await context.new_page()
            
            # 访问登录页面
            await page.goto(self.base_url)
            
            # 点击账号密码登录
            await page.click("div.Common_item__3diIn:has-text('账号登录')")
            
            # 等待页面加载
            await page.wait_for_selector("input[type='text']")
            
            # 输入店铺名
            await page.fill("input[type='text']", self.name)
            
            # 输入密码
            await page.fill("input[type='password']", self.password)
            
            # 点击登录按钮
            await page.click("button:has-text('登录')")
            
            # 等待页面 title等于 拼多多 商家后台，首页或者订单查询
            await page.wait_for_function("() => document.title === '拼多多 商家后台' || document.title === '首页' || document.title === '订单查询'", timeout=30000)
            
            # 获取cookies并转换为字典格式
            cookies_list = await context.cookies()
            # 将playwright格式的cookies列表转换为字典格式，使用安全的get方法
            cookies_dict = {cookie.get('name', ''): cookie.get('value', '') for cookie in cookies_list if cookie.get('name')}
            cookies_json = json.dumps(cookies_dict)
            # 关闭浏览器上下文
            await context.close()
            await playwright.stop()
                
            return cookies_json
            
        except Exception as e:
            self.logger.error(f"登录失败: {str(e)}")
            return False
        
    async def login_by_qr(self):
        """扫码登录：打开登录页，等待用户扫码并跳转到商家后台。"""
        try:
            playwright = await async_playwright().start()
            user_data_dir = str(app_dir / "user_data" / self.name)
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=False,
                args=[
                    '--disable-gpu',
                    '--no-sandbox',
                    '--disable-dev-shm-usage',
                    '--disable-blink-features=AutomationControlled',
                    '--disable-notifications',
                    '--disable-web-security',
                    '--disable-features=VizDisplayCompositor'
                ]
            )
            page = await context.new_page()
            await page.goto(self.base_url)
            await page.wait_for_function(
                "() => document.title === '拼多多 商家后台' || document.title === '首页' || document.title === '订单查询'",
                timeout=180000
            )
            cookies_list = await context.cookies()
            cookies_dict = {cookie.get('name', ''): cookie.get('value', '') for cookie in cookies_list if cookie.get('name')}
            cookies_json = json.dumps(cookies_dict)
            await context.close()
            await playwright.stop()
            return cookies_json
        except Exception as e:
            self.logger.error(f"扫码登录失败: {str(e)}")
            return False

    async def refresh_cookies(self):
        """重新获取cookies，使用已保存的用户数据，无需再次登录

        Returns:
            str: cookies的JSON字符串，如果失败返回False
        """
        playwright = None
        context = None
        try:
            # 启动Playwright
            playwright = await async_playwright().start()

            # 使用相同的用户数据目录（与login保持一致）
            user_data_dir = str(app_dir / "user_data" / self.name)
            self.logger.debug(f"使用用户数据目录刷新cookies: {user_data_dir}")

            # 检查用户数据目录是否存在
            if not os.path.exists(user_data_dir):
                self.last_refresh_error = "NO_USER_DATA"
                self.logger.error(f"用户数据目录不存在: {user_data_dir}，请先登录")
                return False

            # 使用持久化上下文，自动加载用户数据
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir,
                headless=True,  # 刷新cookies时可以使用无头模式
                args=[
                    '--disable-gpu',
                    '--no-sandbox',
                    '--disable-dev-shm-usage',
                    '--disable-blink-features=AutomationControlled',
                    '--disable-notifications',
                    '--disable-web-security',
                    '--disable-features=VizDisplayCompositor'
                ]
            )

            page = await context.new_page()

            # 访问拼多多商家后台首页，验证登录状态。不能把
            # ``wait_for_url(login)`` 超时当成成功：失效 profile 可能在数秒后
            # 才完成重定向，之前的实现会因此把旧 cookies 当成新会话。
            await page.goto("https://mms.pinduoduo.com/home/", wait_until="domcontentloaded")
            if not await self._validate_authenticated_page(page):
                self.last_refresh_error = "AUTH_EXPIRED"
                self.logger.warning("登录状态已失效，需要重新扫码登录")
                return False

            # 获取最新的cookies
            cookies_list = await context.cookies()
            if not _has_authenticated_cookie(cookies_list):
                self.last_refresh_error = "AUTH_EXPIRED"
                self.logger.warning("后台页面未发现强会话cookie，需要重新扫码登录")
                return False
            cookies_dict = {cookie.get('name', ''): cookie.get('value', '') for cookie in cookies_list if cookie.get('name')}
            cookies_json = json.dumps(cookies_dict)

            self.logger.info(f"成功刷新账号 '{self.name}' 的cookies")
            return cookies_json

        except Exception as e:
            error_text = str(e)
            normalized_error = error_text.lower()
            if any(marker in normalized_error for marker in (
                "connection closed while reading from the driver",
                "target page, context or browser has been closed",
                "browser has been closed",
                "playwright connection closed",
            )):
                self.last_refresh_error = "DRIVER_UNAVAILABLE"
            else:
                self.last_refresh_error = "REFRESH_FAILED"
            self.logger.error(f"刷新cookies失败: {error_text}")
            return False
        finally:
            if context:
                await context.close()
            if playwright:
                try:
                    await playwright.stop()
                except Exception:
                    pass

    async def _validate_authenticated_page(self, page, timeout_ms: int = 20000) -> bool:
        """Wait for a stable non-login page before exporting cookies.

        A redirect to the login page may be delayed by the platform.  Poll for
        a bounded period and reject both URL and visible login-form markers.
        Only a known merchant-backend URL is accepted as authenticated; this
        avoids treating an unrelated error/interstitial page as a live session.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(1, timeout_ms) / 1000.0
        stable_url = None
        stable_since = None
        while loop.time() < deadline:
            current_url = str(getattr(page, "url", "") or "")
            if _is_login_url(current_url):
                return False

            try:
                title = str(await page.title() or "").lower()
            except Exception:
                title = ""
            if "登录" in title or "login" in title:
                return False

            # A delayed redirect can leave the URL unchanged briefly.  A
            # password field or login button is a reliable DOM-level marker.
            try:
                password_count = await page.locator("input[type='password']").count()
                login_button_count = await page.locator("button:has-text('登录')").count()
                if password_count or login_button_count:
                    return False
            except Exception:
                # Some lightweight test doubles and transitional documents do
                # not expose locator(); URL/title checks still apply.
                pass

            normalized_url = current_url.lower()
            if ("mms.pinduoduo.com" in normalized_url and
                    any(marker in normalized_url for marker in ("/home", "/chat", "/mall", "/index"))):
                # Do not accept the first home URL immediately.  In practice
                # an expired profile can briefly render /home and redirect to
                # /login on the next navigation tick.  Require a short stable
                # window before exporting cookies.
                if current_url != stable_url:
                    stable_url = current_url
                    stable_since = loop.time()
                elif stable_since is not None and loop.time() - stable_since >= 3.0:
                    return True
            else:
                stable_url = None
                stable_since = None

            try:
                await page.wait_for_timeout(250)
            except Exception:
                await asyncio.sleep(0.25)

        # Final URL check after the timeout catches a redirect that completed
        # on the last polling tick, while still rejecting unknown pages.
        final_url = str(getattr(page, "url", "") or "")
        normalized_final = final_url.lower()
        return (not _is_login_url(final_url)
                and "mms.pinduoduo.com" in normalized_final
                and any(marker in normalized_final for marker in ("/home", "/chat", "/mall", "/index")))

    def Set_user_info(self,cookies_json):
        user_info = GetUserInfo(cookies_json)
        result = user_info.get_user_info()
        if result is False:
            self.logger.error("获取用户信息失败")
            return None, None, None
        user_id, user_name, mall_id = result
        return user_id, user_name, mall_id

    def Set_shop_info(self,cookies_json):
        shop_info = GetShopInfo(cookies_json)
        result = shop_info.get_shop_info()
        if result is False:
            self.logger.error("获取店铺信息失败")
            return None, None, None
        shop_id, shop_name, mallLogo = result
        return shop_id, shop_name, mallLogo
    
async def login_pdd(name, password):
    """
    使用账号密码登录并返回账号、店铺信息，不直接操作数据库。
    如果登录成功，返回包含详细信息的字典。
    如果登录失败，返回 False。

    :param name: 用户名
    :param password: 密码
    :return: dict or bool
    """
    if not password:
        return await login_pdd_qr(name)

    pdd_login = PDDLogin(name=name, password=password)
    cookies_json = await pdd_login.login()
    if not cookies_json:
        pdd_login.logger.error(f"账号 '{name}' 登录失败，未能获取cookies")
        return False

    try:
        # 获取用户信息和店铺信息
        user_id, user_name, mall_id = pdd_login.Set_user_info(cookies_json)
        shop_id, shop_name, mallLogo = pdd_login.Set_shop_info(cookies_json)
        
        # 检查是否成功获取到必要信息
        if user_id is None or shop_id is None:
            pdd_login.logger.error(f"账号 '{name}' 登录成功，但获取用户信息或店铺信息失败")
            return False

        pdd_login.logger.info(f"账号 '{name}' 登录成功，获取到店铺: {shop_name}({shop_id})")

        # 登录成功，返回包含所有信息的字典
        return {
            "channel_name": pdd_login.channel_name,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "shop_logo": mallLogo,
            "user_id": user_id,
            "username": name,  # 使用传入的登录名
            "password": password, # 使用传入的密码
            "cookies": cookies_json,
        }
    except Exception as e:
        pdd_login.logger.error(f"账号 '{name}' 登录成功，但在处理后续信息时出错: {e}")
        return False

async def login_pdd_qr(name):
    """使用拼多多扫码登录并返回账号、店铺信息。"""
    pdd_login = PDDLogin(name=name, password="")
    cookies_json = await pdd_login.login_by_qr()
    if not cookies_json:
        pdd_login.logger.error(f"账号 '{name}' 扫码登录失败，未能获取cookies")
        return False

    try:
        user_id, user_name, mall_id = pdd_login.Set_user_info(cookies_json)
        shop_id, shop_name, mallLogo = pdd_login.Set_shop_info(cookies_json)

        if user_id is None or shop_id is None:
            pdd_login.logger.error(f"账号 '{name}' 扫码登录成功，但获取用户信息或店铺信息失败")
            return False

        pdd_login.logger.info(f"账号 '{name}' 扫码登录成功，获取到店铺: {shop_name}({shop_id})")
        return {
            "channel_name": pdd_login.channel_name,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "shop_logo": mallLogo,
            "user_id": user_id,
            "username": name,
            "password": "",
            "cookies": cookies_json,
        }
    except Exception as e:
        pdd_login.logger.error(f"账号 '{name}' 扫码登录后处理信息时出错: {e}")
        return False


async def refresh_pdd_cookies(name, password=None):
    """
    刷新拼多多账号的cookies，使用已保存的用户数据，无需再次输入账号密码。
    如果刷新成功，返回包含最新cookies的字典。
    如果刷新失败（如登录状态已失效），返回 False。

    :param name: 用户名
    :param password: 密码（可选，仅用于创建PDDLogin实例）
    :return: dict or bool
    """
    # Browser-backed accounts must refresh from their bound profile, rather
    # than launching the unrelated legacy user_data/<username> directory.
    from core.shop_sessions import ShopSessionRegistry, read_browser_identity
    try:
        binding = ShopSessionRegistry().find_username(name)
    except ValueError:
        return {"status": "UNAVAILABLE", "reason": "AMBIGUOUS_ACCOUNT", "username": name}
    if binding:
        try:
            return await asyncio.to_thread(read_browser_identity, binding["cdp_port"],
                                           binding["shop_id"], binding["user_id"])
        except Exception:
            return {"status": "UNAVAILABLE", "reason": "BROWSER_SESSION_REQUIRES_LOGIN", "username": name}
    pdd_login = PDDLogin(name=name, password=password or "")
    # `to_thread` 避免在当前事件循环中阻塞等待全局信号量；每个账号的
    # Playwright 生命周期仍在各自事件循环中执行，但浏览器启动阶段串行。
    await asyncio.to_thread(_PLAYWRIGHT_REFRESH_SEMAPHORE.acquire)
    try:
        cookies_json = await pdd_login.refresh_cookies()
    finally:
        _PLAYWRIGHT_REFRESH_SEMAPHORE.release()
    
    if not cookies_json:
        if pdd_login.last_refresh_error == "DRIVER_UNAVAILABLE":
            pdd_login.logger.warning(
                f"账号 '{name}' Playwright 驱动暂不可用，保留旧会话等待下一轮巡检"
            )
            return {
                "status": "UNAVAILABLE",
                "reason": "PLAYWRIGHT_DRIVER",
                "username": name,
                "password": password or "",
            }
        pdd_login.logger.error(f"账号 '{name}' cookies刷新失败")
        return False

    # 刷新路径只需要 cookies。用户/店铺资料接口可能被限流或返回
    # 43001，放在这里会把有效 cookies 拖过上层 60 秒超时并误判离线。
    # 资料由后续正常请求或登录流程补齐，不阻塞会话恢复。
    pdd_login.logger.info(f"账号 '{name}' cookies刷新成功（资料查询延后）")
    return {
        "channel_name": pdd_login.channel_name,
        "username": name,
        "password": password or "",
        "cookies": cookies_json,
    }

