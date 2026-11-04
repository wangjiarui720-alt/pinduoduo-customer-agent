"""
DOM 读取消息自动回复接入
在 DOM 读取到新消息后，调用 AI 生成回复，然后通过 CDP 在浏览器页面里发送。
"""
import asyncio
import threading
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def trigger_ai_reply(shop_id: str, buyer_id: str, buyer_name: str, content: str):
    """
    触发 AI 自动回复。
    在后台线程里运行异步事件循环，调用 AI 回复流程。
    """
    def _run():
        try:
            asyncio.run(_async_reply(shop_id, buyer_id, buyer_name, content))
        except Exception as e:
            logger.error(f"AI回复触发失败: {e}")

    thread = threading.Thread(target=_run, daemon=True, name=f"ai-reply-{buyer_name}")
    thread.start()


async def _async_reply(shop_id: str, buyer_id: str, buyer_name: str, content: str):
    """异步执行 AI 回复：生成内容 + CDP 发送。"""
    try:
        from Message.handlers.ai_handler import AIReplyHandler
        from bridge.context import Context, ContextType
        from core.cdp_message_sender import send_reply_via_browser

        # 构造 context
        context = Context(
            type=ContextType.TEXT,
            content=content
        )
        context.kwargs = {
            'username': buyer_name,
            'from_uid': buyer_id,
            'shop_id': shop_id
        }

        metadata = {
            "shop_id": shop_id,
            "from_uid": buyer_id,
            "user_id": buyer_id,
            "shop_name": buyer_name,
            "customer_question": content,
        }

        # 调用 AI 生成回复（不直接发送）
        handler = AIReplyHandler()
        success = await handler.handle(context, metadata)

        # 如果 AI 回复成功生成，通过 CDP 在浏览器页面里发送
        if success:
            # 从 context 或 metadata 里拿到回复内容
            reply_content = metadata.get("reply_content", "")
            if not reply_content:
                # 备用：用默认回复
                reply_content = "亲，在的哦，有什么可以帮您的？"

            # 通过 CDP 在浏览器页面里发送
            send_success = send_reply_via_browser(buyer_name, reply_content)
            logger.info(f"CDP发送结果: buyer={buyer_name}, success={send_success}")
        else:
            logger.warning(f"AI回复生成失败: buyer={buyer_name}")

    except Exception as e:
        logger.error(f"AI回复异常: {e}")
