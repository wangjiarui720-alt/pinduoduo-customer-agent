"""检查后台连接状态。"""
import json
import urllib.request

# 1. 检查 CDP 连接状态
print('=== 1. CDP 连接状态 ===')
try:
    resp = urllib.request.urlopen('http://localhost:9222/json/version', timeout=3)
    data = json.loads(resp.read())
    print('✅ Chrome CDP 正常')
    browser = data.get('Browser', '')
    print(f'   浏览器版本: {browser}')
except Exception as e:
    print(f'❌ CDP 连接失败: {e}')

# 2. 检查拼多多标签页
print('\n=== 2. 拼多多标签页状态 ===')
try:
    resp = urllib.request.urlopen('http://localhost:9222/json', timeout=3)
    tabs = json.loads(resp.read())
    pdd_tabs = [t for t in tabs if 'pinduoduo.com' in t.get('url', '')]
    if pdd_tabs:
        print(f'✅ 找到 {len(pdd_tabs)} 个拼多多标签页')
        for t in pdd_tabs:
            title = t.get('title', '')
            url = t.get('url', '')
            print(f'   - 标题: {title}')
            print(f'     URL: {url}')
    else:
        print('❌ 没找到拼多多标签页')
except Exception as e:
    print(f'❌ 查询失败: {e}')

# 3. 测试读取会话列表
print('\n=== 3. 会话列表读取测试 ===')
try:
    from core.cdp_dom_reader import CdpDomReader
    reader = CdpDomReader(cdp_port=9222)
    if reader.connect():
        print('✅ CDP WebSocket 连接成功')

        # 读取会话列表
        js = """
        (function() {
            const items = document.querySelectorAll('[class*="chat-item"], [class*="session-item"]');
            return JSON.stringify({count: items.length});
        })()
        """
        data = reader.evaluate_js(js)
        result = json.loads(data)
        print(f'✅ 读取到 {result.get("count", 0)} 个会话')
    else:
        print('❌ CDP WebSocket 连接失败')
except Exception as e:
    print(f'❌ 读取失败: {e}')
