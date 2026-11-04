"""测试 CDP 对账：读取拼多多后台会话列表和待回复标记。"""
import json
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from core.cdp_dom_reader import CdpDomReader


def test_read_conversations():
    reader = CdpDomReader(cdp_port=9222)
    if not reader.connect():
        print("❌ CDP 连接失败")
        return

    print("✅ CDP 连接成功")

    # 尝试读取会话列表
    js = """
    (function() {
        const result = {
            conversations: [],
            pending_count: 0,
            debug: []
        };

        // 尝试多种选择器找会话列表项
        const selectors = [
            '[class*="session-item"]',
            '[class*="conversation-item"]',
            '[class*="chat-item"]',
            '[class*="session-list"] > div',
            '[class*="chat-list"] > div',
            '.session-item',
            '.conversation-item',
        ];

        for (const sel of selectors) {
            const items = document.querySelectorAll(sel);
            if (items.length > 0) {
                result.debug.push(`${sel}: ${items.length} 个`);

                items.forEach((item, i) => {
                    if (i >= 20) return;

                    // 找客户名
                    const nameEl = item.querySelector('[class*="name"], [class*="title"], [class*="nickname"]');
                    const name = nameEl ? nameEl.innerText.trim() : '';

                    // 找预览消息
                    const previewEl = item.querySelector('[class*="preview"], [class*="last-msg"], [class*="content"]');
                    const preview = previewEl ? previewEl.innerText.trim().substring(0, 50) : '';

                    // 找待回复标记
                    const badgeEl = item.querySelector('[class*="badge"], [class*="unread"], [class*="pending"], [class*="wait-reply"]');
                    const hasPending = !!badgeEl;
                    const badgeText = badgeEl ? badgeEl.innerText.trim() : '';

                    if (hasPending) result.pending_count++;

                    result.conversations.push({
                        name: name,
                        preview: preview,
                        hasPending: hasPending,
                        badgeText: badgeText,
                        className: item.className.substring(0, 100)
                    });
                });
                break;
            }
        }

        return JSON.stringify(result);
    })()
    """

    data = reader.evaluate_js(js)
    print(f"\n📊 读取结果:")
    try:
        result = json.loads(data)
        print(f"调试信息: {result.get('debug', [])}")
        print(f"待回复总数: {result.get('pending_count', 0)}")
        print(f"\n会话列表:")
        for i, conv in enumerate(result.get('conversations', [])):
            pending_mark = "🔴待回复" if conv.get('hasPending') else "✅已回复"
            print(f"  [{i}] {pending_mark} {conv.get('name', '')} - {conv.get('preview', '')}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:500]}")


if __name__ == "__main__":
    test_read_conversations()
