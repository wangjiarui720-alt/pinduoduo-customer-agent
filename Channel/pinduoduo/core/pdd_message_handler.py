# 娑堟伅澶勭悊妯″潡
import asyncio
import json
import os
import time

from websockets import exceptions as ws_exceptions

from bridge.context import ChannelType, Context, ContextType
from Channel.pinduoduo.pdd_message import PDDChatMessage
from database import db_manager
from database.chat_record_service import ChatRecordService
from utils.logger_loguru import get_logger


class MessageHandlerMixin:
    """娑堟伅澶勭悊 Mixin"""

    # 仅用于合并同一瞬间到达的连续消息，不是“等待回复”的时间。
    # 设为很短，确保消息尽快进入已有消费者；可通过环境变量微调。
    QUEUE_DEBOUNCE_SECONDS = max(0.0, float(os.getenv("PDD_QUEUE_DEBOUNCE_SECONDS", "0.1")))
    # 商品卡片常在买家文本前后各推送一次。卡片本身不是一个完整问题，
    # 给它一个短暂等待窗口，优先和紧随其后的文本合并，避免卡片单独触发
    # 一次 AI 回复；可通过环境变量按平台版本微调。
    CARD_ONLY_DEBOUNCE_SECONDS = max(
        QUEUE_DEBOUNCE_SECONDS,
        float(os.getenv("PDD_CARD_ONLY_DEBOUNCE_SECONDS", "3.0")),
    )
    # 回复警戒线：超过后只记录告警，不阻塞、不延迟消息处理。
    REPLY_WARNING_SECONDS = max(1.0, float(os.getenv("PDD_REPLY_WARNING_SECONDS", "20")))
    RECENT_TEXT_TTL_SECONDS = 90.0
    CARD_ECHO_WINDOW_SECONDS = 3.0
    # 商品卡片作为"当前正在咨询的商品"在会话内保留：买家发卡片后可能
    # 停顿（浏览/思考）才发文字，文本到达时需自动带上该商品，即使卡片
    # 已被单独 flush / 跳过。窗口内有效；新卡片会覆盖旧卡片。
    RECENT_GOODS_CARD_TTL_SECONDS = max(
        10.0, float(os.getenv("PDD_RECENT_GOODS_CARD_TTL_SECONDS", "1800"))
    )
    CARD_CONTEXT_TYPES = {
        ContextType.GOODS_INQUIRY,
        ContextType.GOODS_SPEC,
        ContextType.ORDER_INFO,
        ContextType.GOODS_CARD,
    }
    CARD_ONLY_CONTEXT_TYPES = {
        ContextType.GOODS_INQUIRY,
        ContextType.GOODS_SPEC,
        ContextType.GOODS_CARD,
    }

    @staticmethod
    def _safe_json_dumps(data):
        """Safely serialize websocket data for trace logs."""
        try:
            return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            return str(data)

    @staticmethod
    def _extract_ws_meta(message_data):
        """Build a compact summary for websocket packets."""
        if not isinstance(message_data, dict):
            return {"response": None, "type": None, "sub_type": None}

        message = message_data.get("message", {})
        if not isinstance(message, dict):
            message = {}

        from_info = message.get("from", {})
        if not isinstance(from_info, dict):
            from_info = {}

        to_info = message.get("to", {})
        if not isinstance(to_info, dict):
            to_info = {}

        return {
            "response": message_data.get("response"),
            "type": message.get("type"),
            "sub_type": message.get("sub_type"),
            "msg_id": message.get("msg_id"),
            "from_uid": from_info.get("uid"),
            "from_role": from_info.get("role"),
            "to_uid": to_info.get("uid"),
            "to_role": to_info.get("role"),
            "nickname": message.get("nickname"),
            "time": message.get("time"),
        }

    def _log_websocket_raw(self, message_data, shop_id: str, user_id: str, username: str):
        """Log raw websocket payload for later field-path analysis."""
        meta = self._extract_ws_meta(message_data)
        self.logger.info(
            "PDD_WS_RAW shop_id=%s user_id=%s username=%s meta=%s payload=%s"
            % (
                shop_id,
                user_id,
                username,
                self._safe_json_dumps(meta),
                self._safe_json_dumps(message_data),
            )
        )

    def _log_websocket_parsed(self, pdd_message: PDDChatMessage, context: Context, queue_name: str):
        """Log parsed result to compare against the raw websocket payload."""
        kwargs = getattr(context, "kwargs", None)
        parsed_snapshot = {
            "queue_name": queue_name,
            "context_type": str(context.type) if context and context.type else "",
            "msg_id": getattr(kwargs, "msg_id", ""),
            "from_uid": getattr(kwargs, "from_uid", ""),
            "to_uid": getattr(kwargs, "to_uid", ""),
            "nickname": getattr(kwargs, "nickname", ""),
            "content": context.content if context else "",
            "pdd_user_msg_type": str(pdd_message.user_msg_type) if pdd_message.user_msg_type else "",
        }
        self.logger.info(f"PDD_WS_PARSED {self._safe_json_dumps(parsed_snapshot)}")

    async def _setup_message_consumer(self, queue_name: str):
        """璁剧疆娑堟伅娑堣垂鑰呭拰澶勭悊鍣ㄩ摼"""
        from Agent.CustomerAgent.custom.customer_agent import CustomerAgent
        from Message import handler_chain, message_consumer_manager, queue_manager

        try:
            existing_consumer = message_consumer_manager.get_consumer(queue_name)
            if existing_consumer:
                self.logger.info(f"娑堣垂鑰?{queue_name} 宸插瓨鍦紝鍏堝仠姝㈠苟閲嶆柊鍒涘缓")
                try:
                    await message_consumer_manager.stop_consumer(queue_name)
                except Exception as e:
                    self.logger.warning(f"鍋滄鏃ф秷璐硅€呭け璐? {queue_name}, {e}")
                try:
                    queue_manager.recreate_queue(queue_name)
                except Exception as e:
                    self.logger.warning(f"閲嶆柊鍒涘缓闃熷垪澶辫触: {queue_name}, {e}")

            consumer = message_consumer_manager.create_consumer(queue_name, max_concurrent=10)

            try:
                from core.di_container import container

                bot = container.get(CustomerAgent)
            except Exception:
                bot = CustomerAgent()
            handlers = handler_chain(use_ai=True, businessHours=self.businessHours, bot=bot)
            for handler in handlers:
                consumer.add_handler(handler)

            await message_consumer_manager.start_consumer(queue_name)
            self.logger.debug(f"娑堟伅娑堣垂鑰呭凡鍚姩: {queue_name}")

        except Exception as e:
            self.logger.error(f"璁剧疆娑堟伅娑堣垂鑰呭け璐? {e}")
            raise

    @staticmethod
    def _conversation_key(queue_name: str, context: Context) -> tuple:
        kwargs = getattr(context, "kwargs", None)
        return (
            queue_name,
            str(getattr(kwargs, "shop_id", "") or ""),
            str(getattr(kwargs, "user_id", "") or ""),
            str(getattr(kwargs, "from_uid", "") or ""),
        )

    @staticmethod
    def _copy_context(context: Context, *, content: str, context_type: ContextType, msg_id: str,
                      inbox_message_ids: list[str] | None = None) -> Context:
        kwargs = getattr(context, "kwargs", None)
        changes = {"msg_id": msg_id, "user_msg_type": context_type}
        if inbox_message_ids is not None:
            changes["inbox_message_ids"] = inbox_message_ids
        if hasattr(kwargs, "model_copy"):
            new_kwargs = kwargs.model_copy(update=changes)
        elif hasattr(kwargs, "copy"):
            new_kwargs = kwargs.copy(update=changes)
        else:
            new_kwargs = kwargs

        if hasattr(context, "model_copy"):
            return context.model_copy(update={"content": content, "type": context_type, "kwargs": new_kwargs})
        return context.copy(update={"content": content, "type": context_type, "kwargs": new_kwargs})

    @staticmethod
    def _parse_context_json(content: str) -> dict:
        try:
            parsed = json.loads(content)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def _summarize_context_for_agent(self, context: Context) -> str:
        content = str(context.content or "").strip()
        if context.type == ContextType.TEXT:
            return f"客户消息：{content}" if content else ""
        if context.type in {ContextType.IMAGE, ContextType.VIDEO}:
            return f"客户发送了{'图片' if context.type == ContextType.IMAGE else '视频'}：{content}"
        if context.type in self.CARD_CONTEXT_TYPES:
            data = self._parse_context_json(content)
            if context.type == ContextType.ORDER_INFO:
                parts = [
                    f"订单号：{data.get('order_id') or ''}",
                    f"商品：{data.get('goods_name') or ''}",
                    f"商品ID：{data.get('goods_id') or ''}",
                    f"规格：{data.get('spec') or ''}",
                    f"订单主状态码：{data.get('order_status') if data.get('order_status') is not None else ''}",
                    f"物流状态码：{data.get('shipping_status') if data.get('shipping_status') is not None else ''}",
                    f"订单状态码：{data.get('status') if data.get('status') is not None else ''}",
                ]
                return "订单卡片：" + "，".join(part for part in parts if not part.endswith("："))

            parts = [
                f"商品：{data.get('goods_name') or ''}",
                f"商品ID：{data.get('goods_id') or ''}",
                f"价格：{data.get('goods_price') or ''}",
                f"规格：{data.get('goods_spec') or data.get('spec') or ''}",
                f"链接：{data.get('link_url') or ''}",
            ]
            return "商品卡片：" + "，".join(part for part in parts if not part.endswith("："))
        return content

    def _get_recent_text_for_context(self, key: tuple, *, max_age: float | None = None) -> str:
        recent = getattr(self, "_pdd_recent_customer_text", {}).get(key)
        if not recent:
            return ""
        text, created_at = recent
        ttl = self.RECENT_TEXT_TTL_SECONDS if max_age is None else max_age
        if time.monotonic() - created_at > ttl:
            return ""
        return text

    def _get_recent_card_summary_for_context(self, key: tuple, *, max_age: float | None = None) -> str:
        """Return the buyer's most recent product-card summary (current item).

        A product card pins the item the buyer is asking about; when a later
        text arrives after the card was already flushed/skipped, this lets the
        merge step re-attach that item so the AI does not ask "which item?".
        """
        recent = getattr(self, "_pdd_recent_goods_context", {}).get(key)
        if not recent:
            return ""
        try:
            _goods_key, card_summary, created_at = recent
        except ValueError:
            return ""
        ttl = self.RECENT_GOODS_CARD_TTL_SECONDS if max_age is None else max_age
        if time.monotonic() - created_at > ttl:
            return ""
        return str(card_summary or "").strip()

    @staticmethod
    def _context_goods_key(context: Context) -> str:
        """Identify a product AND its selected variant, never by name/price.

        Only bounded, known field paths are inspected. A missing/invalid stable
        goods ID is UNKNOWN and cannot justify dropping a card event.
        """
        if not context:
            return ""

        def from_mapping(value) -> str:
            if not isinstance(value, dict):
                return ""
            for name in ("goods_id", "goodsID", "goodsId"):
                candidate = value.get(name)
                if isinstance(candidate, bool) or not isinstance(candidate, (str, int)):
                    continue
                text = str(candidate).strip()
                if not text.isascii() or not text.isdecimal() or len(text) > 30 or int(text) <= 0:
                    continue
                variants = {
                    field: value[field] for field in ("goods_spec", "spec", "sku_id", "skuId", "sku_data")
                    if value.get(field) not in (None, "", [], {})
                }
                try:
                    variant = json.dumps(variants, ensure_ascii=False, sort_keys=True,
                                         separators=(",", ":"), allow_nan=False) if variants else ""
                except (TypeError, ValueError, RecursionError):
                    return ""
                if len(variant) > 2000:
                    return ""
                return f"id:{int(text)}" + (f"|variant:{variant}" if variant else "")
            return ""

        content = str(getattr(context, "content", "") or "").strip()
        if content:
            try:
                result = from_mapping(json.loads(content))
            except (TypeError, ValueError, json.JSONDecodeError):
                result = ""
            if result:
                return result

        raw_data = getattr(getattr(context, "kwargs", None), "raw_data", None)
        paths = (
            (), ("message",), ("message", "info"), ("message", "info", "data"),
            ("message", "info", "goods_info"), ("message", "info", "data", "goods_info"),
            ("message", "biz_context"),
        )
        for path in paths:
            value = raw_data
            for field in path:
                value = value.get(field) if isinstance(value, dict) else None
            result = from_mapping(value)
            if result:
                return result
        return ""

    def _same_recent_product_card(self, key: tuple, context: Context) -> bool:
        recent = getattr(self, "_pdd_recent_goods_context", {}).get(key)
        if not recent:
            return False
        recent_key, _card_summary, created_at = recent
        if time.monotonic() - created_at > self.CARD_ECHO_WINDOW_SECONDS:
            return False
        current_key = self._context_goods_key(context)
        return bool(recent_key and current_key and recent_key == current_key)

    def _mark_card_echo_skipped(self, context: Context) -> bool:
        """Remove a confirmed platform card echo from the pending queue.

        The card remains in ChatRecord/Inbox for conversation rendering, but it
        must not stay in ``RECEIVED`` and inflate the unanswered count.
        """
        try:
            from core.inbox_status import update_context_status
            kwargs = getattr(context, "kwargs", None)
            shop_id = str(getattr(kwargs, "shop_id", "") or "")
            updated = update_context_status(
                context, shop_id, "SKIPPED",
                last_error="duplicate_product_card_echo",
            )
            self.logger.info(
                f"P0_INBOX_CARD_ECHO_SKIPPED shop_id={shop_id} "
                f"msg_id={getattr(kwargs, 'msg_id', '')} updated={updated}"
            )
            return bool(updated)
        except Exception as exc:
            self.logger.warning(f"重复商品卡片状态更新失败，保留队列处理: {exc}")
            return False

    @classmethod
    def _is_card_only_context(cls, context: Context) -> bool:
        """Return whether a context is a product-card event without a question.

        ``ORDER_INFO`` deliberately does not belong here: an order card is a
        concrete customer request that may need an immediate status reply.
        """
        return bool(context and context.type in cls.CARD_ONLY_CONTEXT_TYPES)

    def _merge_contexts_for_queue(self, key: tuple, contexts: list[Context]) -> Context:
        base = contexts[-1]
        msg_ids = []
        summaries = []
        has_text = False
        latest_cards = {}
        for index, item in enumerate(contexts):
            if self._is_card_only_context(item):
                goods_key = self._context_goods_key(item)
                if goods_key:
                    latest_cards[goods_key] = index

        for index, item in enumerate(contexts):
            kwargs = getattr(item, "kwargs", None)
            msg_id = str(getattr(kwargs, "msg_id", "") or "").strip()
            if msg_id:
                msg_ids.append(msg_id)
            if item.type == ContextType.TEXT:
                has_text = True
            goods_key = self._context_goods_key(item) if self._is_card_only_context(item) else ""
            if goods_key and latest_cards.get(goods_key) != index:
                # Keep every original message ID for status write-back, but
                # use only the latest snapshot of an echoed product card.
                continue
            summary = self._summarize_context_for_agent(item)
            if summary and summary not in summaries:
                summaries.append(summary)

        if not has_text and base.type in self.CARD_CONTEXT_TYPES:
            recent_text = self._get_recent_text_for_context(key, max_age=self.CARD_ECHO_WINDOW_SECONDS)
            if recent_text:
                summaries.insert(0, f"上一条客户问题：{recent_text}")
                has_text = True

        # Text arrived after the product card was already flushed/skipped:
        # re-attach the item the buyer is currently asking about, so the AI
        # answers about that product instead of asking "which item?".
        if has_text and not latest_cards:
            recent_card = self._get_recent_card_summary_for_context(key)
            self.logger.info(
                f"PDD_DIAG_TEXT_MERGE has_text={has_text} batch_cards={len(latest_cards)} "
                f"recent_card_len={len(recent_card)}"
            )
            if recent_card and recent_card not in summaries:
                summaries.insert(0, f"客户当前正在咨询的商品：\n{recent_card}")

        if len(summaries) <= 1 and not has_text and len(contexts) == 1:
            return base

        merged_type = ContextType.TEXT if has_text else base.type
        merged_content = "\n".join(summaries).strip()
        merged_msg_id = "+".join(msg_ids[-4:]) if msg_ids else str(getattr(base.kwargs, "msg_id", "") or "")
        return self._copy_context(base, content=merged_content, context_type=merged_type,
                                  msg_id=merged_msg_id, inbox_message_ids=list(dict.fromkeys(msg_ids)))

    def _persist_unsupported_titan_events(self, events: list[dict], shop_id: str, user_id: str,
                                           username: str) -> None:
        """把无法安全交给 AI 的结构化消息留在 Inbox，禁止静默丢弃或触发回复。"""
        if not events:
            return
        from core.message_source import WebSocketSource
        from core.message_ingress import persist_message_event

        for item in events:
            if item.get("supported"):
                continue
            message_id = str(item.get("message_id") or "").strip()
            buyer_id = str(item.get("buyer_id") or "").strip()
            if not message_id or not buyer_id:
                self.logger.warning(
                    "P0_TITAN_UNSUPPORTED_SKIPPED shop_id=%s user_id=%s username=%s "
                    "reason=MISSING_STABLE_ID meta=%s" % (
                        shop_id, user_id, username, self._safe_json_dumps(item)
                    )
                )
                continue
            try:
                stored_content = "UNSUPPORTED_CONTENT"
                display_payload = item.get("display_payload")
                if display_payload is not None:
                    try:
                        # Store only a bounded display envelope.  AI never
                        # consumes this row; the workspace uses it to render
                        # images/cards without exposing the raw protocol blob.
                        stored_content = json.dumps(
                            {"type": item.get("raw_type"), "content": display_payload},
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        if len(stored_content) > 50000:
                            stored_content = "UNSUPPORTED_CONTENT"
                    except (TypeError, ValueError, RecursionError):
                        stored_content = "UNSUPPORTED_CONTENT"
                event = WebSocketSource().to_event(
                    source="websocket_structured",
                    shop_id=shop_id,
                    buyer_id=buyer_id,
                    conversation_id=item.get("conversation_id"),
                    message_id=message_id,
                    content=stored_content,
                    timestamp=item.get("timestamp"),
                    sender="buyer",
                )
                _, created = persist_message_event(event)
                self.logger.info(
                    "P0_TITAN_UNSUPPORTED shop_id=%s buyer_id=%s msg_id=%s created=%s "
                    "type=%s reason=%s action=INBOX_ONLY" % (
                        shop_id, buyer_id, message_id, created,
                        item.get("raw_type"), item.get("degraded_reason") or "UNSUPPORTED_CONTENT",
                    )
                )
                # 图片类消息同步记录到聊天记录库：人工审核弹窗的对话上下文
                # 需要看到买家发的图（AI 无法直接回答图片内容时由人工接手）。
                try:
                    from core.manual_review import extract_image_urls
                    img_urls = extract_image_urls(display_payload)
                    if img_urls:
                        import json as _json
                        from database.chat_record_service import ChatRecordService
                        ChatRecordService().add_record(
                            shop_key=str(shop_id),
                            shop_name=username,
                            customer_uid=buyer_id,
                            role="customer",
                            content=_json.dumps(
                                {"type": "image", "urls": img_urls},
                                ensure_ascii=False, separators=(",", ":"),
                            ),
                        )
                        self.logger.info(
                            "P0_IMAGE_CHAT_RECORD shop_id=%s buyer_id=%s urls=%d" % (
                                shop_id, buyer_id, len(img_urls)
                            )
                        )
                except Exception as img_record_error:
                    self.logger.debug(
                        f"图片消息聊天记录写入失败（尽力而为）: {img_record_error}"
                    )
            except ValueError as exc:
                self.logger.warning(
                    "P0_TITAN_UNSUPPORTED_SKIPPED shop_id=%s buyer_id=%s msg_id=%s reason=%s" % (
                        shop_id, buyer_id, message_id, exc
                    )
                )
            except Exception as exc:
                self.logger.error(
                    "P0_TITAN_UNSUPPORTED_INBOX_ERROR shop_id=%s buyer_id=%s msg_id=%s error=%s" % (
                        shop_id, buyer_id, message_id, exc
                    )
                )

    async def _flush_debounced_context(self, queue_name: str, key: tuple, *, delay: float | None = None):
        try:
            wait_seconds = self.QUEUE_DEBOUNCE_SECONDS if delay is None else max(0.0, float(delay))
            if wait_seconds:
                await asyncio.sleep(wait_seconds)
            buffers = getattr(self, "_pdd_reply_buffers", {})
            buffer = buffers.pop(key, None)
            if not buffer:
                return

            contexts = buffer.get("contexts") or []
            if not contexts:
                return

            merged_context = self._merge_contexts_for_queue(key, contexts)
            from Message import put_message

            msg_id = await put_message(queue_name, merged_context)
            received_at = float(buffer.get("received_at") or time.monotonic())
            elapsed = max(0.0, time.monotonic() - received_at)
            if elapsed > self.REPLY_WARNING_SECONDS:
                self.logger.warning(
                    f"回复处理超过警戒线（不影响继续处理）: queue={queue_name}, "
                    f"elapsed={elapsed:.2f}s, warning_line={self.REPLY_WARNING_SECONDS:.2f}s, msg_id={msg_id}"
                )
            self.logger.debug(
                f"合并入队: queue={queue_name}, merged_msg_id={msg_id}, "
                f"source_count={len(contexts)}, type={merged_context.type}, elapsed={elapsed:.2f}s"
            )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            self.logger.error(f"合并消息入队失败: queue={queue_name}, key={key}, error={exc}")

    async def _queue_message_with_debounce(self, queue_name: str, context: Context):
        if not hasattr(self, "_pdd_reply_buffers"):
            self._pdd_reply_buffers = {}
        if not hasattr(self, "_pdd_recent_customer_text"):
            self._pdd_recent_customer_text = {}

        key = self._conversation_key(queue_name, context)
        card_only = self._is_card_only_context(context)

        if not hasattr(self, "_pdd_recent_goods_context"):
            self._pdd_recent_goods_context = {}

        # PDD often echoes the same product card again immediately after the
        # buyer's text. Suppress only when the product identity matches; a new
        # product card must remain visible and must not be dropped.
        if card_only and self._get_recent_text_for_context(key) and self._same_recent_product_card(key, context):
            if self._mark_card_echo_skipped(context):
                self.logger.debug(
                    f"商品卡片跟随文本到达，跳过单独回复: queue={queue_name}, key={key}"
                )
                return

        goods_key = self._context_goods_key(context)
        if goods_key:
            card_summary = self._summarize_context_for_agent(context) if card_only else ""
            self._pdd_recent_goods_context[key] = (goods_key, card_summary, time.monotonic())
            self.logger.info(
                f"PDD_DIAG_CARD_RECORDED type={context.type} card_only={card_only} "
                f"summary_len={len(card_summary)} goods={goods_key}"
            )

        if context.type == ContextType.TEXT and str(context.content or "").strip():
            self._pdd_recent_customer_text[key] = (str(context.content).strip(), time.monotonic())

        buffer = self._pdd_reply_buffers.setdefault(
            key, {"contexts": [], "task": None, "received_at": time.monotonic()}
        )
        buffer["contexts"].append(context)

        old_task = buffer.get("task")
        if old_task and not old_task.done():
            old_task.cancel()

        # Card-only events wait longer so an adjacent buyer text can cancel the
        # pending flush and be merged into the same AI turn.
        delay = self.CARD_ONLY_DEBOUNCE_SECONDS if card_only else self.QUEUE_DEBOUNCE_SECONDS
        buffer["task"] = asyncio.create_task(
            self._flush_debounced_context(queue_name, key, delay=delay)
        )

    async def _process_websocket_message(self, message: str, shop_id: str, user_id: str, username: str, queue_name: str):
        """澶勭悊鍗曟潯WebSocket娑堟伅"""
        try:
            if not message or (isinstance(message, str) and not message.strip()):
                self.logger.debug(f"鏀跺埌绌烘秷鎭紝璺宠繃澶勭悊: {shop_id}-{username}")
                return

            if isinstance(message, (bytes, bytearray, memoryview)):
                from core.titan_ws_parser import decode_titan_frame, extract_message_metadata, normalize_push
                decoded = decode_titan_frame(message)
                observe_seller = getattr(self, "_reception_observe_seller", None)
                if callable(observe_seller):
                    observe_seller(decoded, shop_id, user_id)
                persist_unsupported = getattr(self, "_persist_unsupported_titan_events", None)
                if callable(persist_unsupported):
                    persist_unsupported(
                        extract_message_metadata(decoded or {}, shop_id, user_id),
                        shop_id, user_id, username,
                    )
                normalized, rejected = normalize_push(decoded or {}, shop_id, user_id)
                if rejected:
                    self.logger.debug(
                        f"P0_TITAN_REJECTED shop_id={shop_id} user_id={user_id} "
                        f"reasons={rejected} decoded={bool(decoded)}"
                    )
                if not normalized:
                    self.logger.debug(
                        f"P0_TITAN_IGNORED shop_id={shop_id} user_id={user_id} "
                        f"decoded={bool(decoded)}"
                    )
                    return
                for envelope in normalized:
                    await self._process_websocket_message(
                        json.dumps(envelope, ensure_ascii=False),
                        shop_id, user_id, username, queue_name,
                    )
                return
            else:
                message_data = json.loads(message)
                observe_seller = getattr(self, "_reception_observe_seller", None)
                if callable(observe_seller):
                    observe_seller(message_data, shop_id, user_id)
            # self._log_websocket_raw(message_data, shop_id, user_id, username)  # 已关闭原始数据日志
            msg_type = message_data.get("message", {}).get("type", "unknown")
            from_uid_log = message_data.get("message", {}).get("from_uid", "unknown")
            self.logger.debug(f"鏀跺埌娑堟伅: type={msg_type}, from_uid={from_uid_log}, shop_id={shop_id}")

            try:
                pdd_message = PDDChatMessage(message_data)
            except Exception as pdd_error:
                self.logger.error(f"鍒涘缓PDD娑堟伅瀵硅薄澶辫触: {shop_id}-{username}, 閿欒: {pdd_error}")
                return

            try:
                context = self._convert_to_context(pdd_message, shop_id, user_id, username)
                if not context:
                    self.logger.debug(f"娑堟伅杞崲澶辫触锛岃烦杩囧鐞? {shop_id}-{username}")
                    return
                # self._log_websocket_parsed(pdd_message, context, queue_name)  # 已关闭解析数据日志
            except Exception as ctx_error:
                self.logger.error(f"杞崲Context澶辫触: {shop_id}-{username}, 閿欒: {ctx_error}")
                return

            if context:
                duplicate_customer_message = False
                inbox_persisted = True
                try:
                    kwargs = getattr(context, "kwargs", None)
                    from_uid = str(getattr(kwargs, "from_uid", "") or "")
                    customer_content = str(context.content or "").strip()
                    from core.customer_query import is_system_receipt_payload
                    is_system_identity = is_system_receipt_payload(customer_content)
                    is_system_push = customer_content.lower().startswith("不支持的消息类型: system_push")
                    if customer_content and not is_system_identity and not is_system_push and from_uid not in {"", "-1", "4", str(user_id)}:
                        # 平台事件安抚：退款成功/退货签收/工单创建/纠纷预警等安全事件
                        # 自动回一条中性话术，让平台侧会话转"已回复"，降低人工介入率。
                        # 模块内部做白名单、买家 uid 校验与当日频控，失败不影响主链路。
                        try:
                            from core.platform_event_comfort import comfort_if_platform_event
                            comfort_reply = comfort_if_platform_event(customer_content, str(shop_id), from_uid)
                            if comfort_reply:
                                from Channel.pinduoduo.utils.API.send_message import SendMessage
                                await asyncio.to_thread(
                                    SendMessage(shop_id, user_id).send_text, from_uid, comfort_reply)
                                self.logger.info(
                                    f"P0_COMFORT_SENT shop_id={shop_id} buyer_id={from_uid} msg_id={pdd_message.msg_id}"
                                )
                        except Exception as comfort_error:
                            self.logger.warning(
                                f"P0_COMFORT_ERROR shop_id={shop_id} buyer_id={from_uid}: {comfort_error}"
                            )
                        # 物流工单意图旁路（P1）：催派/拦截/改地址落工单供人工跟进，
                        # 只记录不发送，不改消息主链路；同单同类型 24h 去重在存储层。
                        try:
                            from core.logistics_tickets import LogisticsTicketStore, detect_ticket_intent
                            logistics_intent = detect_ticket_intent(customer_content)
                            if logistics_intent is not None:
                                LogisticsTicketStore().create_ticket(
                                    platform="pinduoduo", shop_id=str(shop_id),
                                    ticket_type=logistics_intent["type"],
                                    customer_uid=from_uid,
                                    reason_text=customer_content[:200])
                                self.logger.info(
                                    f"P0_LOGISTICS_TICKET shop_id={shop_id} buyer_id={from_uid} "
                                    f"type={logistics_intent['type']}"
                                )
                        except Exception as logistics_error:
                            self.logger.warning(
                                f"P0_LOGISTICS_TICKET_ERROR shop_id={shop_id} buyer_id={from_uid}: {logistics_error}"
                            )
                        # 先写入统一 Inbox，再进入现有记录和 AI 链路；重复 WebSocket 包不会重复入库。
                        try:
                            from core.message_source import WebSocketSource
                            from core.message_ingress import persist_message_event
                            event = WebSocketSource().to_event(
                                shop_id=shop_id, buyer_id=from_uid,
                                conversation_id=(
                                    message_data.get("conversation_id")
                                    or message_data.get("message", {}).get("conversation_id")
                                    or ""
                                ),
                                message_id=getattr(kwargs, "msg_id", "") or pdd_message.msg_id,
                                content=customer_content,
                                timestamp=message_data.get("message", {}).get("time"),
                                sender="buyer",
                            )
                            ingress = getattr(self, "_reception_insert_event", None)
                            if callable(ingress):
                                admission = ingress(event, context)
                                if admission is NotImplemented:
                                    _, created = persist_message_event(event)
                                else:
                                    created = admission is True
                            else:
                                _, created = persist_message_event(event)
                            duplicate_customer_message = not created
                        except ValueError:
                            inbox_persisted = False
                            self.logger.warning(
                                f"P0_INBOX_SKIP shop_id={shop_id} buyer_id={from_uid}: 平台消息缺少稳定 msg_id"
                            )
                        except Exception as inbox_error:
                            inbox_persisted = False
                            self.logger.error(f"P0_INBOX_ERROR shop_id={shop_id} buyer_id={from_uid}: {inbox_error}")
                        if duplicate_customer_message:
                            self.logger.info(
                                f"P0_INBOX_DUPLICATE shop_id={shop_id} buyer_id={from_uid} msg_id={pdd_message.msg_id}; 跳过重复回复"
                            )
                            return
                        if not inbox_persisted:
                            self.logger.error(
                                f"P0_INBOX_UNPERSISTED shop_id={shop_id} buyer_id={from_uid} msg_id={pdd_message.msg_id}; 暂停本条自动处理"
                            )
                            return
                        ChatRecordService().add_record(
                            shop_key=str(shop_id),
                            shop_name=username,
                            customer_uid=from_uid,
                            role="customer",
                            content=customer_content,
                        )
                        try:
                            from core.after_sales_agent import assess_after_sales
                            from core.review_recovery import create_review_task
                            assessment = assess_after_sales(customer_content)
                            if assessment:
                                self.logger.warning(
                                    f"售后Agent识别风险: type={assessment.problem_type}, risk={assessment.risk_level}, human={assessment.requires_human}"
                                )
                            task = create_review_task(
                                shop_id=str(shop_id), customer_uid=from_uid, source="chat",
                                text=customer_content,
                            )
                            if task:
                                self.logger.warning(
                                    f"检测到评价风险，已创建人工处理任务: task_id={task.task_id}, shop_id={shop_id}, customer={from_uid}"
                                )
                        except Exception as recovery_error:
                            self.logger.warning(f"评价风险任务创建失败: {recovery_error}")
                except Exception as chat_record_error:
                    self.logger.warning(f"自动收集买家消息失败: {chat_record_error}")

                if self._should_process_immediately(context):
                    await self._handle_immediate_message(context, shop_id, user_id)
                    self.logger.debug(f"绔嬪嵆澶勭悊娑堟伅: {context.type}, ID: {pdd_message.msg_id}")
                elif self._should_queue_message(context):
                    await self._queue_message_with_debounce(queue_name, context)
                    self.logger.debug(f"消息等待合并入队: {queue_name}, 类型: {context.type}, ID: {pdd_message.msg_id}")
                else:
                    self.logger.debug(f"蹇界暐娑堟伅: {context.type}, ID: {pdd_message.msg_id}")
            else:
                self.logger.warning("娑堟伅杞崲澶辫触锛岃烦杩囧鐞?")

        except json.JSONDecodeError:
            self.logger.error(f"JSON瑙ｆ瀽澶辫触: {message}")
        except Exception as e:
            self.logger.error(f"澶勭悊WebSocket娑堟伅澶辫触: {e}")

    def _should_process_immediately(self, context: Context) -> bool:
        """鍒ゆ柇娑堟伅鏄惁闇€瑕佺珛鍗冲鐞?"""
        immediate_types = {
            ContextType.SYSTEM_STATUS,
            ContextType.AUTH,
            ContextType.WITHDRAW,
            ContextType.SYSTEM_HINT,
            ContextType.MALL_CS,
            ContextType.TRANSFER,
        }
        return context.type in immediate_types

    def _should_queue_message(self, context: Context) -> bool:
        """鍒ゆ柇娑堟伅鏄惁闇€瑕佹斁鍏ラ槦鍒楀鐞?"""
        queue_types = {
            ContextType.TEXT,
            ContextType.IMAGE,
            ContextType.VIDEO,
            ContextType.EMOTION,
            ContextType.GOODS_INQUIRY,
            ContextType.ORDER_INFO,
            ContextType.GOODS_CARD,
            ContextType.GOODS_SPEC,
        }
        return context.type in queue_types

    async def _handle_immediate_message(self, context: Context, shop_id: str, user_id: str):
        """绔嬪嵆澶勭悊娑堟伅"""
        username = context.kwargs.username
        recipient_uid = context.kwargs.from_uid
        try:
            from Channel.pinduoduo.utils.API.send_message import SendMessage

            send_message = SendMessage(shop_id, user_id)
            if context.type == ContextType.AUTH:
                auth_info = context.content
                if isinstance(auth_info, str):
                    try:
                        auth_info = json.loads(auth_info)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        auth_info = {}
                if isinstance(auth_info, dict):
                    result = auth_info.get("result")
                    if result == "ok":
                        self.logger.info(f"{username} 认证成功")
                    else:
                        self.logger.warning(f"{username} 认证失败")

            elif context.type == ContextType.WITHDRAW:
                self.logger.info(f"鏀跺埌鎾ゅ洖娑堟伅: {context.content}")
                await asyncio.to_thread(send_message.send_text, recipient_uid, "[玫瑰]")

            elif context.type == ContextType.SYSTEM_STATUS:
                self.logger.debug(f"绯荤粺鐘舵€佹秷鎭? {context.content}")

            elif context.type == ContextType.SYSTEM_HINT:
                self.logger.info(f"绯荤粺鎻愮ず: {context.content}")
                await asyncio.to_thread(send_message.send_text, recipient_uid, "[玫瑰]")

            elif context.type == ContextType.MALL_CS:
                self.logger.debug(f"鏀跺埌瀹㈡湇娑堟伅: {context.content}")

            elif context.type == ContextType.SYSTEM_BIZ:
                self.logger.info(f"绯荤粺涓氬姟娑堟伅: {context.content}")

            elif context.type == ContextType.MALL_SYSTEM_MSG:
                self.logger.info(f"鍟嗗煄绯荤粺娑堟伅: {context.content}")

            elif context.type == ContextType.TRANSFER:
                self.logger.info(f"杞帴娑堟伅: {context.content}")
                await asyncio.to_thread(send_message.send_text, recipient_uid, "[玫瑰]")

        except Exception as e:
            self.logger.error(f"绔嬪嵆澶勭悊娑堟伅澶辫触: {e}")

    def _convert_to_context(self, pdd_message: PDDChatMessage, shop_id: str, user_id: str, username: str) -> Context:
        """灏嗘嫾澶氬娑堟伅杞崲涓篊ontext鏍煎紡"""
        shop_info = db_manager.get_shop(self.channel_name, shop_id)
        shop_name = shop_info.get("shop_name", "")

        content = pdd_message.content
        if isinstance(content, dict):
            content = json.dumps(content, ensure_ascii=False)
        elif content is None:
            content = ""
        else:
            content = str(content)

        context = Context.create_pinduoduo_context(
            content=content,
            msg_id=str(pdd_message.msg_id) if pdd_message.msg_id is not None else "",
            from_user=str(pdd_message.from_user) if pdd_message.from_user is not None else "",
            from_uid=str(pdd_message.from_uid) if pdd_message.from_uid is not None else "",
            to_user=str(pdd_message.to_user) if pdd_message.to_user is not None else "",
            to_uid=str(pdd_message.to_uid) if pdd_message.to_uid is not None else "",
            nickname=str(pdd_message.nickname) if pdd_message.nickname is not None else "",
            timestamp=pdd_message.timestamp,
            user_msg_type=pdd_message.user_msg_type,
            shop_id=str(shop_id),
            user_id=str(user_id),
            username=str(username),
            shop_name=str(shop_name),
            raw_data=pdd_message.raw_data,
            channel_type=ChannelType.PINDUODUO,
        )
        return context


__all__ = ["MessageHandlerMixin"]
