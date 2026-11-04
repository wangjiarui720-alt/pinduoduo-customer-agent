"""测试 CDP HTTP 接口。"""
import urllib.request
import json

try:
    resp = urllib.request.urlopen('http://localhost:9222/json', timeout=5)
    tabs = json.loads(resp.read())
    print(f'✅ CDP HTTP 接口正常，共 {len(tabs)} 个标签页:')
    for t in tabs:
        title = t.get('title', '')
        url = t.get('url', '')
        print(f'  - {title}')
        print(f'    URL: {url}')
except Exception as e:
    print(f'❌ CDP HTTP 接口失败: {e}')
