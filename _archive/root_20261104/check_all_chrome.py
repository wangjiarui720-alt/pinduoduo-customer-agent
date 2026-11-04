"""检查所有 Chrome 实例的店铺信息。"""
import json
import urllib.request

ports = [9222, 9227, 9231, 9235, 9255, 9297]

for port in ports:
    print(f"\n{'='*50}")
    print(f"端口 {port}:")
    try:
        resp = urllib.request.urlopen(f"http://localhost:{port}/json", timeout=2)
        tabs = json.loads(resp.read())
        for t in tabs:
            url = t.get('url', '')
            title = t.get('title', '')
            if 'pinduoduo' in url:
                print(f"  ✅ 拼多多标签页: {title}")
                print(f"     URL: {url}")
    except Exception as e:
        print(f"  ❌ 连接失败: {e}")
