"""测试从拼多多后台读取店铺名称 v2。"""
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

    # 尝试读取页面上的更多信息
    js = """
    (function() {
        const result = {
            found: []
        };

        // 1. 找所有包含"服饰"、"女装"、"店"等关键词的元素
        const allEls = document.querySelectorAll('*');
        const keywords = ['服饰', '女装', '男装', '店', '商行', '商贸'];

        for (const el of allEls) {
            // 只看直接文本，不要子元素的
            const directText = Array.from(el.childNodes)
                .filter(n => n.nodeType === 3)
                .map(n => n.textContent.trim())
                .join('');

            if (directText && directText.length < 30 && directText.length > 2) {
                for (const kw of keywords) {
                    if (directText.includes(kw)) {
                        result.found.push({
                            tag: el.tagName,
                            className: el.className.substring(0, 100),
                            text: directText
                        });
                        break;
                    }
                }
            }
        }

        // 2. 看看侧边栏/顶部的用户信息
        const infoEls = document.querySelectorAll('[class*="user"], [class*="account"], [class*="shop"], [class*="store"]');
        infoEls.forEach((el, i) => {
            if (i < 20) {
                const text = el.innerText.trim().substring(0, 100);
                if (text && text.length < 80) {
                    result.found.push({
                        tag: el.tagName,
                        className: 'info-' + el.className.substring(0, 80),
                        text: text.replace(/\\n/g, ' | ')
                    });
                }
            }
        });

        return JSON.stringify(result);
    })()
    """

    data = reader.evaluate_js(js)
    try:
        result = json.loads(data)
        found = result.get('found', [])
        print(f"\n找到 {len(found)} 个候选：")
        for i, item in enumerate(found[:30]):
            print(f"  [{i}] {item['text']}")
            print(f"       {item['className']}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:500]}")


if __name__ == "__main__":
    test_read_shop_name()
