"""测试读取完整的 userinfo 和 mall 信息。"""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(__file__))

from core.cdp_dom_reader import CdpDomReader


def test():
    reader = CdpDomReader(cdp_port=9222)
    if not reader.connect():
        print("❌ CDP 连接失败")
        return

    print("✅ CDP 连接成功")

    # 读取完整的 userinfo 和 mall 相关信息
    js = """
    (function() {
        const result = {
            userinfo: localStorage.getItem('userinfo'),
            new_userinfo: localStorage.getItem('new_userinfo'),
            currentMallId: localStorage.getItem('currentMallId'),
            allMallKeys: []
        };

        // 找所有 mall 相关的键
        for (let i = 0; i < localStorage.length; i++) {
            const key = localStorage.key(i);
            if (key.toLowerCase().includes('mall') || key.toLowerCase().includes('merchant')) {
                result.allMallKeys.push({
                    key: key,
                    value: localStorage.getItem(key).substring(0, 500)
                });
            }
        }

        return JSON.stringify(result);
    })()
    """

    data = reader.evaluate_js(js)
    try:
        result = json.loads(data)
        print(f"currentMallId: {result.get('currentMallId')}")
        print(f"\nuserinfo:")
        userinfo = json.loads(result.get('userinfo', '{}'))
        print(json.dumps(userinfo, indent=2, ensure_ascii=False))

        print(f"\n所有 mall 相关的键：")
        for item in result.get('allMallKeys', []):
            print(f"  {item['key']}:")
            print(f"    {item['value'][:200]}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:1000]}")


if __name__ == "__main__":
    test()
