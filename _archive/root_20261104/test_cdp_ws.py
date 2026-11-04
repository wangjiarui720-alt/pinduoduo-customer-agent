"""测试 CDP websocket 连接。"""
import urllib.request
import json
from websocket import create_connection

# 先获取标签页
resp = urllib.request.urlopen('http://localhost:9222/json', timeout=5)
tabs = json.loads(resp.read())

pdd_tab = None
for t in tabs:
    if 'pinduoduo.com/chat-merchant' in t.get('url', ''):
        pdd_tab = t
        break

if not pdd_tab:
    print('❌ 没找到拼多多标签页')
    exit()

print(f'✅ 找到标签页: {pdd_tab.get("title")}')
ws_url = pdd_tab.get('webSocketDebuggerUrl')
print(f'WebSocket URL: {ws_url}')

# 测试 websocket 连接
try:
    ws = create_connection(ws_url, timeout=10)
    print('✅ WebSocket 连接成功')

    # 测试执行 JS
    ws.send(json.dumps({
        'id': 1,
        'method': 'Runtime.evaluate',
        'params': {
            'expression': 'document.title',
            'returnByValue': True
        }
    }))

    result = json.loads(ws.recv())
    print(f'✅ JS 执行成功: {result.get("result", {}).get("result", {}).get("value", "")}')

    ws.close()
except Exception as e:
    print(f'❌ WebSocket 连接失败: {e}')
