"""只读客服页面诊断；手动运行，不接入定时任务和发送链路。

用法: python tools/pdd_browser_probe.py <已有登录账号目录名>
输出仅含页面标题、可见待回复人数和请求方法/路径；不记录 Cookie、查询参数或响应正文。
请在该账号的登录/刷新浏览器已关闭后运行，避免持久化 profile 锁冲突。
"""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse


STATUS_URL = "https://mms.pinduoduo.com/chat-service/status"


def configure_playwright_browser_path(app_dir: Path | None = None) -> str | None:
    """Use the bundled Playwright browsers when running the read-only probe."""
    if app_dir is None:
        from utils.path_utils import get_app_dir
        app_dir = Path(get_app_dir())
    bundled = (Path(app_dir) / ".browsers").resolve()
    if bundled.is_dir():
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(bundled))
        return str(bundled)
    return None


def request_descriptor(method: str, url: str) -> dict | None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "mms.pinduoduo.com":
        return None
    return {"method": method.upper(), "path": parsed.path}


def pending_count_from_text(text: str) -> int | None:
    match = re.search(r"当前待回复人数\s*[:：]?\s*(\d+)", text)
    return int(match.group(1)) if match else None


async def probe(account_name: str) -> dict:
    from utils.path_utils import get_app_dir

    app_dir = Path(get_app_dir())
    configure_playwright_browser_path(app_dir)
    from playwright.async_api import async_playwright

    profile = (app_dir / "user_data" / account_name).resolve()
    if profile.parent != (app_dir / "user_data").resolve() or not profile.is_dir():
        raise ValueError("账号浏览器资料目录不存在或不在本项目 user_data 内")
    requests_seen = []
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            str(profile), headless=True, args=["--disable-notifications"]
        )
        try:
            page = await context.new_page()

            def on_request(request):
                item = request_descriptor(request.method, request.url)
                if item and item not in requests_seen:
                    requests_seen.append(item)

            page.on("request", on_request)
            await page.goto(STATUS_URL, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(1500)  # 单次页面自然加载；不刷新、不轮询
            title = await page.title()
            body_text = await page.locator("body").inner_text(timeout=10000)
            return {
                "page_title": title,
                "final_path": urlparse(page.url).path,
                "login_required": "/login" in urlparse(page.url).path,
                "pending_count": pending_count_from_text(body_text),
                "conversation_count": None,  # 尚无已验证的会话列表 DOM 标识
                "requests": requests_seen,
                # 当前探针只观察页面目标；Worker/OOPIF 未覆盖时保持未知。
                "capture_scope": "PAGE_TARGET_ONLY",
                "worker_coverage": "UNKNOWN",
                "platform_sync_status": "UNKNOWN",
            }
        finally:
            await context.close()


def main():
    parser = argparse.ArgumentParser(description="拼多多客服页只读诊断")
    parser.add_argument("account_name", help="本项目 user_data 下已有登录账号目录名")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(probe(args.account_name)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
