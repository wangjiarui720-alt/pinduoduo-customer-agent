"""测试从拼多多后台读取店铺名称 v3 - 从 localStorage 和页面数据中找。"""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(__file__))

from core.cdp_dom_reader import CdpDomReader


def test_read_shop_name():
    reader = CdpDomReader(cdp_port=9222)
    if not reader.connect():
        print("❌ CDP 连接失败")
        return

    print("✅ CDP 连接成功")

    # 从 localStorage、URL、页面数据中找店铺信息
    js = """
    (function() {
        const result = {
            url: window.location.href,
            localStorage: {},
            cookies: document.cookie
        };

        // 遍历 localStorage，找包含 mall、shop、store、name 的键
        for (let i = 0; i < localStorage.length; i++) {
            const key = localStorage.key(i);
            const value = localStorage.getItem(key);
            if (key && value &&
                (key.toLowerCase().includes('mall') ||
                 key.toLowerCase().includes('shop') ||
                 key.toLowerCase().includes('store') ||
                 key.toLowerCase().includes('name') ||
                 key.toLowerCase().includes('user') ||
                 key.toLowerCase().includes('account'))) {
                result.localStorage[key] = value.substring(0, 300);
            }
        }

        // 再找一下页面左上角的 logo/名称区域
        const logoEls = document.querySelectorAll('[class*="logo"], [class*="brand"]');
        result.logoAreas = [];
        logoEls.forEach((el, i) => {
            if (i < 10) {
                const parent = el.parentElement;
                if (parent) {
                    result.logoAreas.push(parent.innerText.trim().substring(0, 200));
                }
            }
        });

        // 看看页面顶部的文字
        const headerEls = document.querySelectorAll('[class*="header"], [class*="top"], [class*="nav"]');
        result.headerTexts = [];
        headerEls.forEach((el, i) => {
            if (i < 10) {
                const text = el.innerText.trim().substring(0, 150);
                if (text && text.length < 150) {
                    result.headerTexts.push(text.replace(/\\n/g, ' | '));
                }
            }
        });

        return JSON.stringify(result);
    })()
    """

    data = reader.evaluate_js(js)
    try:
        result = json.loads(data)
        print(f"URL: {result.get('url')}")
        print(f"\nlocalStorage 中的店铺相关数据：")
        for k, v in result.get('localStorage', {}).items():
            print(f"  {k} = {v[:150]}")

        print(f"\nLogo 区域：")
        for t in result.get('logoAreas', []):
            print(f"  {t[:150]}")

        print(f"\n顶部区域：")
        for t in result.get('headerTexts', []):
            print(f"  {t[:150]}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:800]}")


if __name__ == "__main__":
    test_read_shop_name()
