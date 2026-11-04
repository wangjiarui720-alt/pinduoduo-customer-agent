"""测试 CDP 对账 v2：更准确地读取会话列表和待回复标记。"""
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

    # 更详细的 JS 脚本
    js = """
    (function() {
        const result = {
            conversations: [],
            pending_count: 0,
            debug: []
        };

        // 找所有会话列表项
        const items = document.querySelectorAll('[class*="chat-item"], [class*="session-item"]');
        result.debug.push(`找到 ${items.length} 个会话项`);

        items.forEach((item, i) => {
            if (i >= 20) return;

            // 打印完整的 innerText，看看结构
            const fullText = item.innerText.trim();

            // 找客户名（第一行）
            const lines = fullText.split('\\n').map(l => l.trim()).filter(l => l);
            const customerName = lines[0] || '';

            // 找预览消息（第二行）
            const preview = lines[1] || '';

            // 找时间（第三行？）
            const time = lines[2] || '';

            // 找待回复标记（红色圆点、未读数字）
            const allText = fullText;
            const hasPending = /\\d+/.test(allText.match(/\\d+/)?.[0] || '') && item.querySelector('[class*="badge"], [class*="unread"], [class*="num"]');

            // 更简单的判断：有没有红色的未读标记
            const redBadge = item.querySelector('[style*="color: rgb(255"], [style*="background: rgb(255"], [class*="red"], [class*="unread-count"]');

            if (redBadge) result.pending_count++;

            result.conversations.push({
                customer: customerName,
                preview: preview,
                time: time,
                hasPending: !!redBadge,
                fullText: fullText.substring(0, 200),
                className: item.className.substring(0, 100)
            });
        });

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
            print(f"  [{i}] {pending_mark} {conv.get('customer', '')}")
            print(f"       预览: {conv.get('preview', '')}")
            print(f"       完整: {conv.get('fullText', '')[:100]}")
    except Exception as e:
        print(f"解析失败: {e}")
        print(f"原始数据: {data[:500]}")


if __name__ == "__main__":
    test_read_conversations()
