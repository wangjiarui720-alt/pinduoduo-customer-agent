# -*- coding: utf-8 -*-
from pathlib import Path

root = Path(r"C:\Users\Administrator\pinduoduo-customer-agent")

# Patch pdd_login.py
p = root / "Channel" / "pinduoduo" / "pdd_login.py"
text = p.read_text(encoding="utf-8")

# 1) Empty password -> QR login
old1 = '''    pdd_login = PDDLogin(name=name, password=password)
    cookies_json = await pdd_login.login()'''
new1 = '''    if not password:
        return await login_pdd_qr(name)

    pdd_login = PDDLogin(name=name, password=password)
    cookies_json = await pdd_login.login()'''
if old1 not in text:
    raise SystemExit("old1 not found in pdd_login.py")
text = text.replace(old1, new1, 1)

# 2) Add login_by_qr method to PDDLogin before refresh_cookies
old2 = '''    async def refresh_cookies(self):'''
new2 = '''    async def login_by_qr(self):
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

    async def refresh_cookies(self):'''
if old2 not in text:
    raise SystemExit("old2 not found in pdd_login.py")
text = text.replace(old2, new2, 1)

# 3) Add login_pdd_qr function before refresh_pdd_cookies
old3 = '''async def refresh_pdd_cookies(name, password=None):'''
new3 = '''async def login_pdd_qr(name):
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


async def refresh_pdd_cookies(name, password=None):'''
if old3 not in text:
    raise SystemExit("old3 not found in pdd_login.py")
text = text.replace(old3, new3, 1)

p.write_text(text, encoding="utf-8")
print("patched pdd_login.py")

# Patch user_ui.py
p2 = root / "ui" / "user_ui.py"
text2 = p2.read_text(encoding="utf-8")

old_pwd_block = '''        if not self.password_edit.text().strip():
            QMessageBox.warning(self, "输入错误", "密码不能为空！")
            return'''
if old_pwd_block in text2:
    text2 = text2.replace(old_pwd_block, '''        # 密码允许为空：留空表示使用扫码登录''', 1)
else:
    # Try with the actual visible encoding/alternative quote chars just in case
    raise SystemExit("password validation block not found in user_ui.py")

old_placeholder = '''self.password_edit.setPlaceholderText("请输入密码")'''
new_placeholder = '''self.password_edit.setPlaceholderText("扫码登录请留空；账号密码登录请输入密码")'''
if old_placeholder not in text2:
    raise SystemExit("password placeholder not found in user_ui.py")
text2 = text2.replace(old_placeholder, new_placeholder, 1)

p2.write_text(text2, encoding="utf-8")
print("patched user_ui.py")