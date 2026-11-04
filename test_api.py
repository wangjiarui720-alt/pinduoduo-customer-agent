"""测试 DeepSeek API key 是否有效。"""
import requests
import json

api_key = "sk-360c70ce54e64ed4bc2b48c9ad9e61ec"
api_base = "https://api.deepseek.com/v1"

print("测试 DeepSeek API...")
print(f"API 地址: {api_base}")

try:
    # 测试模型列表
    resp = requests.get(
        f"{api_base}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=15
    )
    print(f"\n模型列表状态码: {resp.status_code}")
    if resp.status_code == 200:
        print("✅ API Key 有效！")
        data = resp.json()
        models = data.get("data", [])
        print(f"可用模型: {len(models)} 个")
        for m in models[:5]:
            print(f"  - {m.get('id')}")
    else:
        print(f"❌ 错误: {resp.text[:500]}")

    # 测试对话
    print("\n测试对话请求...")
    resp = requests.post(
        f"{api_base}/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        },
        json={
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": "你好，测试一下"}],
            "max_tokens": 20
        },
        timeout=20
    )
    print(f"对话状态码: {resp.status_code}")
    if resp.status_code == 200:
        data = resp.json()
        print("✅ 对话成功！")
        print(f"回复: {data['choices'][0]['message']['content']}")
    else:
        print(f"❌ 错误: {resp.text[:500]}")

except Exception as e:
    print(f"请求失败: {e}")
