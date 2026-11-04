"""测试从拼多多后台读取店铺名称。"""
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

    # 尝试多种方式读取店铺名称
    js = """
    (function() {
        const result = {
            title: document.title,
            candidates: []
        };

        // 1. 页面标题
        result.candidates.push({source: 'document.title', value: document.title});

        // 2. 尝试找页面上的店铺名称元素
        const selectors = [
            '[class*="shop-name"]',
            '[class*="store-name"]',
            '[class*="merchant-name"]',
            '[class*="user-name"]',
            '[class*="account-name"]',
            '[class*="header"] [class*="name"]',
            '[class*="sidebar"] [class*="name"]',
            '[class*="topbar"] [class*="name"]',
        ];

        for (const sel of selectors) {
            const els = document.querySelectorAll(sel);
            for (const el of els) {
                const text = el.innerText.trim();
                if (text && text.length < 30) {
                    result.candidates.push({source: sel, value: text});
                }
            }
        }

        return JSON.stringify(result);
    })()
    """

    data = reader.evaluate_js(js)
    try:
        result = json.loads(data)
        print(f"\n页面标题: {result.get('title')}")
        print(f"\n找到的候选店铺名：")
        for c in result.get('candidates', []):
            print(f"  [{c['source']}] {c['value']}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:500]}")


if __name__ == "__main__":
    test_read_shop_name()
