"""
AI回复处理器
专注的AI处理，移除复杂预处理和发送逻辑
"""

import asyncio
from collections.abc import Mapping
from typing import Dict, Any, Optional
from bridge.context import Context, ContextType
from .base import BaseHandler
from .preprocessor import MessagePreprocessor
from Agent.bot import Bot
from Agent.CustomerAgent.custom.knowledge_action_router import sanitize_final_reply


class AIReplyHandler(BaseHandler):
    """专注的AI回复处理器"""

    def __init__(self, bot: Bot = None, auto_reply_types: set = None):
        super().__init__("AIReplyHandler")
        # 从 DI 容器获取 CustomerAgent（如果未传入）
        if bot is None:
            try:
                from core.di_container import container
                from Agent.CustomerAgent.custom.customer_agent import CustomerAgent
                bot = container.get(CustomerAgent)
            except Exception as e:
                from utils.logger_loguru import get_logger
                get_logger("AIReplyHandler").warning(f"从DI容器获取CustomerAgent失败: {e}, 将使用无Bot模式")
        self.bot = bot
        self.preprocessor = MessagePreprocessor()
        self.auto_reply_types = auto_reply_types or {
            ContextType.TEXT,
            ContextType.GOODS_INQUIRY,
            ContextType.GOODS_SPEC,
            ContextType.ORDER_INFO,
            ContextType.IMAGE,
            ContextType.VIDEO,
            ContextType.EMOTION
        }

    def can_handle(self, context: Context) -> bool:
        """检查是否可以处理该消息"""
        # 支持多种消息类型
        return context.type in self.auto_reply_types

    async def handle(self, context: Context, metadata: Dict[str, Any]) -> bool:
        """处理AI回复"""
        # The account switch is authoritative even for messages queued before
        # it changed. Manual draft generation uses ReplyWorkflow separately.
        kwargs = getattr(context, "kwargs", None)
        policy_shop = str(metadata.get("shop_id") or getattr(kwargs, "shop_id", "") or "")
        policy_user = str(metadata.get("user_id") or getattr(kwargs, "user_id", "") or "")
        if policy_shop:
            try:
                from core.shop_reply_policy import automatic_reply_allowed
                if not automatic_reply_allowed(policy_shop, policy_user):
                    self.logger.info("店铺自动回复已暂停，保留消息供人工处理")
                    return True
            except Exception:
                self.logger.warning("店铺回复开关读取失败，暂停本条自动处理")
                return True
        shadow_event_id = None
        inbox_shop_id = str(metadata.get("shop_id") or "")
        try:
            if inbox_shop_id:
                from core.inbox_status import update_context_status
                update_context_status(context, inbox_shop_id, "PROCESSING")
        except Exception as inbox_error:
            self.logger.warning(f"P0 Inbox 状态更新失败: {inbox_error}")
        try:
            # 1. 预处理消息
            processed_content = self.preprocessor.process(context.content, context.type)
            # A debounced queue item may contain both the buyer's short text
            # and a product-card summary.  Card fields (price/goods_id) are
            # context, not intent; sending them to policy/JEV makes a
            # material question look like a price/shipping request and can
            # replace a good answer with the wrong fallback.  Keep the full
            # value for CustomerAgent, but classify only the explicit text.
            from core.customer_query import extract_customer_question, has_goods_context, is_probe_message
            customer_question = extract_customer_question(processed_content)
            card_present = has_goods_context(processed_content)
            probe_message = is_probe_message(customer_question)
            try:
                from core.auto_reply_policy import decide_auto_reply
                auto_policy = decide_auto_reply(customer_question)
                if not auto_policy.allowed:
                    self.logger.info(f"自动回复策略提示: {auto_policy.reason}")
            except Exception as policy_error:
                self.logger.warning(f"自动回复白名单判断失败，继续原流程: {policy_error}")

            # 售后 Agent 优先接管风险消息：中高风险均使用安全安抚话术自动处理
            # （不承诺退款/赔付金额），仅保留后台审计任务，不阻塞自动回复。
            after_sales = None
            try:
                from core.after_sales_agent import assess_after_sales
                from core.review_recovery import create_review_task
                after_sales = assess_after_sales(customer_question)
                if after_sales:
                    kwargs = getattr(context, "kwargs", None)
                    task = await asyncio.to_thread(
                        create_review_task,
                        shop_id=str(getattr(kwargs, "shop_id", None) or metadata.get("shop_id") or ""),
                        customer_uid=str(getattr(kwargs, "from_uid", None) or metadata.get("from_uid") or ""),
                        source="chat",
                        text=customer_question,
                    )
                    self.logger.warning(
                        f"售后Agent已接管: type={after_sales.problem_type}, "
                        f"risk={after_sales.risk_level}, task={getattr(task, 'task_id', '')}"
                    )
            except Exception as after_sales_error:
                self.logger.warning(f"售后Agent接管失败，继续原客服流程: {after_sales_error}")

            # V2.0.1 shadow mode only: classification cannot change customer-facing behavior.
            try:
                from Decision.service import observe_shadow
                kwargs = getattr(context, "kwargs", None)
                shadow_event_id = await asyncio.to_thread(
                    observe_shadow,
                    channel=str(getattr(getattr(context, "channel_type", None), "value", "pinduoduo")),
                    shop_id=str(getattr(kwargs, "shop_id", None) or metadata.get("shop_id") or ""),
                    buyer_id=str(getattr(kwargs, "from_uid", None) or metadata.get("from_uid") or ""),
                    text=customer_question,
                    message_id=getattr(kwargs, "msg_id", None),
                    message_type=str(getattr(getattr(context, "type", None), "value", "text")),
                    nickname=getattr(kwargs, "nickname", None),
                )
            except Exception as shadow_error:
                self.logger.warning(f"决策影子记录失败，继续原客服流程: {shadow_error}")

            # 人工接管：该会话被暂停接待时，不生成、不发送自动回复。
            # 状态退回 RECEIVED，使其在待回复列表中保持可见，由人工处理。
            try:
                from core import conversation_pause
                kwargs = getattr(context, "kwargs", None)
                buyer_uid = str(
                    getattr(kwargs, "from_uid", None) or metadata.get("from_uid") or ""
                )
                conversation_id = str(
                    getattr(kwargs, "conversation_id", None)
                    or metadata.get("conversation_id") or ""
                )
                if buyer_uid and conversation_pause.is_paused(
                    inbox_shop_id, buyer_uid, conversation_id
                ):
                    self.logger.info(
                        f"会话已人工接管，跳过自动回复: shop={inbox_shop_id} buyer={buyer_uid}"
                    )
                    if inbox_shop_id:
                        from core.inbox_status import update_context_status
                        update_context_status(context, inbox_shop_id, "RECEIVED")
                    return True
            except Exception as pause_error:
                self.logger.warning(f"人工接管状态检查失败，继续原流程: {pause_error}")

            # 2. 调用AI生成回复
            if probe_message:
                # Connectivity probes are not buyer intent. Keep the response
                # explicit so the sender can verify the full ingress path.
                reply = "收到啦，测试消息已进来。"
                self.logger.info(f"P0_PROBE_REPLY shop_id={metadata.get('shop_id')}")
            else:
                reply = after_sales.reply_draft if after_sales else await self._get_ai_reply(processed_content, context)
            if not reply:
                self.logger.warning("AI回复生成失败，使用备用回复")
                return await self._handle_fallback(context, metadata, shadow_event_id, "empty_ai_reply")
            reply = sanitize_final_reply(reply)

            # JEV 决策门禁（默认关闭；不可用不影响发送，故障不阻塞业务）。
            # 仅对 LLM 自由生成的回复做质量闸门：JEV 判定为风险/低置信时，
            # 自动改发安全话术（不承诺退款/赔付），不进入人工等待。
            try:
                from Agent.CustomerAgent.custom.jev_gate import JevGate
                gate = JevGate()
                if gate.enabled and not probe_message:
                    verdict = await gate.evaluate(
                        source_text=customer_question,
                        candidate_reply=reply,
                        policy=str(metadata.get("order_context_text") or ""),
                        shop_name=str(metadata.get("shop_name") or ""),
                    )
                    may_send, gate_reason = gate.may_auto_send(verdict, auto_send=True)
                    self.logger.info(
                        f"JEV门禁结果: available={verdict.available} "
                        f"allow={may_send} reason={gate_reason}"
                    )
                    if not may_send and verdict.available:
                        self.logger.warning(
                            f"JEV门禁拦截AI回复: reason={gate_reason}, "
                            f"verdict={verdict.summary}; 尝试带安全约束二次生成"
                        )
                        reply = await self._regenerate_with_jev(
                            processed_content, customer_question, context,
                            verdict, gate_reason,
                        )
                        if reply:
                            self.logger.info("JEV拦截后二次生成成功，改发自然回复")
                        else:
                            self.logger.warning("JEV拦截后二次生成失败，改用安全话术")
                            reply = self._contextual_safe_reply(
                                processed_content, context, metadata, card_present
                            )
                    elif not verdict.available:
                        self.logger.warning(
                            f"JEV门禁不可用，沿用本轮回复: reason={gate_reason}"
                        )
            except Exception as gate_error:
                self.logger.warning(f"JEV门禁异常，维持原回复: {gate_error}")

            # 3. 发送回复
            primary_reply_reserved = False
            try:
                from core.reply_guard import reply_frequency_guard
                if not reply_frequency_guard.allow(
                    metadata.get("shop_id"), metadata.get("from_uid"), reply
                ):
                    self.logger.warning("频率保护拦截重复自动回复")
                    try:
                        from core.inbox_status import update_context_status
                        update_context_status(context, inbox_shop_id, "SKIPPED",
                                              last_error="reply_frequency_limited")
                    except Exception as inbox_error:
                        self.logger.warning(f"P0 Inbox 限频状态更新失败: {inbox_error}")
                    await self._record_shadow_result(shadow_event_id, False, fallback=True,
                                                     fallback_reason="reply_frequency_limited")
                    return True
                primary_reply_reserved = True
            except Exception as guard_error:
                self.logger.warning(f"回复频率保护异常，继续原流程: {guard_error}")
            send_result = await self._send_reply(context, reply, metadata)
            success, reply_message_id = self._coerce_send_result(send_result)
            await self._record_shadow_result(shadow_event_id, success)
            if success:
                try:
                    # 含糊/无法直接回答检测：入队提示人工（尽力而为，不阻塞发送）。
                    # 人工处理后该条成为学习案例，后续相似问题会自动参考人工回复。
                    from core.manual_review import detect_vague_reply, enqueue_review
                    is_vague, vague_reason = detect_vague_reply(customer_question, reply)
                    if is_vague:
                        review_id = enqueue_review(
                            shop_id=str(metadata.get("shop_id") or ""),
                            buyer_uid=str(metadata.get("from_uid") or ""),
                            question=customer_question,
                            ai_reply=reply,
                            reason=vague_reason,
                            shop_name=str(metadata.get("shop_name") or ""),
                        )
                        self.logger.warning(
                            f"MANUAL_REVIEW_REQUIRED reason={vague_reason} review_id={review_id} "
                            f"shop={metadata.get('shop_id')} buyer={metadata.get('from_uid')} "
                            f"question={str(customer_question)[:60]!r}"
                        )
                except Exception as vague_error:
                    self.logger.debug(f"含糊回复检测失败（不影响发送）: {vague_error}")
                try:
                    from core.inbox_status import update_context_status
                    status_fields = {"reply_status": "SENT_UNVERIFIED"}
                    # The send endpoint may return a platform message ID.  It
                    # is an observation only: the reply remains
                    # SENT_UNVERIFIED until a later platform read confirms it.
                    if reply_message_id:
                        status_fields["reply_message_id"] = reply_message_id
                    updated_count = update_context_status(
                        context, inbox_shop_id, "REPLIED", **status_fields
                    )
                    if inbox_shop_id and not updated_count:
                        # Sending already happened; never turn a missing local
                        # row into an automatic retry (which could duplicate
                        # the buyer-facing message).  Keep the platform result
                        # unverified and make the local write gap observable.
                        self.logger.warning(
                            f"P0_INBOX_REPLY_STATUS_WRITE_MISSED shop_id={inbox_shop_id} "
                            "status=REPLIED reply_status=SENT_UNVERIFIED"
                        )
                except Exception as inbox_error:
                    self.logger.warning(f"P0 Inbox 回复状态更新失败: {inbox_error}")
                try:
                    # 同一轮里随文本/卡片一起到达的图片、视频等“不支持”消息
                    # 不会单独触发 AI 回复；买家这一轮已经得到回复，把这些
                    # 同窗口消息一并标记为已回复，避免一直挂在待回复里。
                    from core.inbox_status import mark_same_burst_sibling_replied
                    mark_same_burst_sibling_replied(
                        context, inbox_shop_id, window_seconds=120,
                        reply_status="SENT_UNVERIFIED",
                    )
                except Exception as sibling_error:
                    self.logger.warning(f"同窗口消息回写失败: {sibling_error}")
                try:
                    # Buyer-visible delivery is already committed.  Logging is
                    # best-effort and must never fall through to the outer
                    # exception handler, which would otherwise send a second
                    # fallback reply after a successful primary send.
                    await self.log_message(context, "AI回复发送成功", f"回复: {reply}...")
                except Exception as log_error:
                    self.logger.warning(f"AI回复成功日志记录失败（不重发）: {log_error}")
                try:
                    from database.chat_record_service import ChatRecordService
                    kwargs = getattr(context, "kwargs", None)
                    ChatRecordService().add_record(
                        shop_key=str(metadata.get("shop_id") or ""),
                        shop_name=str(metadata.get("shop_name") or ""),
                        customer_uid=str(metadata.get("from_uid") or ""),
                        role="assistant",
                        content=reply,
                    )
                except Exception as chat_record_error:
                    self.logger.warning(f"自动收集AI回复失败: {chat_record_error}")
            else:
                self.logger.warning("AI回复发送失败")
                try:
                    # ``allow`` reserves the primary reply before the network
                    # call.  The attempt did not commit, so release that
                    # reservation before sending a fallback.  Keeping it
                    # would suppress an explicit retry of the same reply for
                    # the guard interval even though the buyer saw nothing.
                    if primary_reply_reserved:
                        from core.reply_guard import reply_frequency_guard
                        reply_frequency_guard.forget(
                            metadata.get("shop_id"), metadata.get("from_uid"), reply
                        )
                except Exception as guard_error:
                    self.logger.warning(f"主回复失败后释放限频占位失败: {guard_error}")
                try:
                    from core.inbox_status import update_context_status
                    update_context_status(context, inbox_shop_id, "RETRY", reply_status="FAILED",
                                          last_error="primary_send_failed")
                except Exception as inbox_error:
                    self.logger.warning(f"P0 Inbox 失败状态更新失败: {inbox_error}")
                return await self._handle_fallback(context, metadata, shadow_event_id, "primary_send_failed")

            return True

        except Exception as e:
            self.logger.error(f"AI回复处理失败: {e}")
            return await self._handle_fallback(context, metadata, shadow_event_id, "handler_exception")

    async def _record_shadow_result(self, event_id: Optional[str], sent: bool,
                                    fallback: bool = False, fallback_reason: Optional[str] = None) -> None:
        if not event_id:
            return
        try:
            from Decision.service import record_shadow_result
            await asyncio.to_thread(record_shadow_result, event_id, sent=sent,
                                    fallback=fallback, fallback_reason=fallback_reason)
        except Exception as shadow_error:
            self.logger.warning(f"决策影子执行结果记录失败: {shadow_error}")

    async def _regenerate_with_jev(
        self,
        raw_query: str,
        customer_question: str,
        context: Context,
        verdict: Any,
        gate_reason: str,
    ) -> Optional[str]:
        """JEV 拦截后：带安全约束让 DeepSeek 重新生成一条更稳的自然回复。

        二次生成不写会话历史（record_turn=False），避免被拦截的回复入史。
        生成失败、为空或仍不安全时返回 None，由上层回退到模板话术。
        """
        if not self.bot or not hasattr(self.bot, "async_reply"):
            return None
        anger = getattr(verdict, "anger", None)
        refund_risk = getattr(verdict, "refund_risk", None)
        intent = getattr(verdict, "intent", None)
        constraints = (
            "【重写约束】你刚才的回复被质量门禁判定为不宜直接发送"
            "（原因：{reason}；意图={intent}；情绪指数={anger}；退款风险={refund_risk}）。\n"
            "请重新生成一条更稳妥、自然的回复，必须做到：\n"
            "1. 像真人客服一样先回应客户这句话，不要用“收到/请稍等”等空话开头；\n"
            "2. 不承诺任何退款、赔付、赔偿金额、具体到货时限或未核实的事实；\n"
            "3. 绝对禁止承诺“稍后回复您、帮您问下、帮您核实后再联系您”等无法兑现的跟进"
            "（本店全自动客服，无人跟进、无自动回访）；\n"
            "4. 信息不足、问题模糊或存在多个可能意图时，列出 2-3 个具体选项让客户确认"
            "（例如：亲，您是想了解 ①面料材质 ②尺码建议 ③发货时间 中的哪一项呢？）；"
            "问到材质/面料/成分时按本店默认面料答复“涤纶（聚酯纤维）”，不要再说页面未标注，"
            "也不要编造成分比例；问到衣长/长度时按本店默认衣长口径答复"
            "（短款约52-56cm、常规款约58-60cm、裙子约75cm，以详情页尺码表为准），不要编造具体数值；"
            "问到袖长/袖子/袖型时按标题里的袖型答复（长袖/短袖/中袖/无袖），"
            "标题未标明袖型或问具体厘米数时，如实说明页面未标注并引导看详情页尺码表，不要编造数值；"
            "其他缺失参数如实说明并给出可执行下一步；\n"
            "5. 售后/质量/投诉类问题：回复简单直白，不要分点编号罗列步骤（不要出现 1. 2. 3. 或 ①②③ 这类清单）；"
            "统一引导买家在订单页点“申请售后”提交退货退款，店铺会按平台流程处理；"
            "不主动教买家选“质量问题”，不主动提出换货、补发或补偿方案，不承诺具体赔偿金额或处理时限；\n"
            "6. 只使用系统已提供的商品事实回答，不知道的部分如实说明，不编造；\n"
            "7. 语气简短自然，像真人聊天，不要输出过程或内部信息。"
        ).format(
            reason=str(gate_reason or ""),
            intent=str(intent or "?"),
            anger="?" if anger is None else f"{float(anger):.2f}",
            refund_risk="?" if refund_risk is None else f"{float(refund_risk):.2f}",
        )
        try:
            res = await self.bot.async_reply(
                customer_question or raw_query,
                context,
                extra_prompt=constraints,
                record_turn=False,
            )
            content = str(getattr(res, "content", str(res)) or "").strip()
            if not content:
                return None
            return sanitize_final_reply(content)
        except Exception as exc:
            self.logger.warning(f"JEV拦截后二次生成失败: {exc}")
            return None

    async def _get_ai_reply(self, query: str, context: Context) -> Optional[str]:
        """获取AI回复"""
        if not self.bot:
            return None

        try:
            # 优先使用异步接口，其次回退到同步接口
            if hasattr(self.bot, 'async_reply'):
                res = await self.bot.async_reply(query, context)
                return getattr(res, 'content', str(res))
            elif hasattr(self.bot, 'reply'):
                res = self.bot.reply(query, context)
                return getattr(res, 'content', str(res))
            else:
                self.logger.warning("Bot不支持reply或async_reply方法")
                return None

        except Exception as e:
            self.logger.error(f"AI Bot调用失败: {e}")
            return None

    def _contextual_safe_reply(
        self,
        query: str,
        context: Context,
        metadata: Dict[str, Any],
        card_present: bool = False,
    ) -> str:
        """Use the active CustomerAgent session when JEV replaces a reply.

        The JEV gate runs outside ``CustomerAgent.async_reply``.  Calling the
        agent's local helper here preserves a recent product card while still
        keeping the final response deterministic and fact-safe.
        """
        if self.bot is not None and hasattr(self.bot, "contextual_safe_reply"):
            try:
                value = self.bot.contextual_safe_reply(query, context)
                if value:
                    return str(value)
            except Exception as exc:
                self.logger.debug(f"上下文兜底不可用，使用本轮安全话术: {exc}")
        # 单店兜底回复优先（OneDesk「店铺专属兜底」口径）：仅当本店配置启用
        # 且话术非空时使用；否则回退既有全局链路。
        shop_text = self._shop_fallback_text(context)
        if shop_text:
            return shop_text
        from core.after_sales_agent import build_safe_reply
        from config import get_config
        return build_safe_reply(
            query,
            get_config("shipping_policy", metadata.get("shipping_policy", {})),
            goods_context=card_present,
        )

    def _shop_fallback_text(self, context) -> Optional[str]:
        try:
            shop_id = getattr(context, "shop_id", None)
            if not isinstance(shop_id, str) or not shop_id.strip():
                return None
            from core.shop_fallback_config import get_fallback
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            entry = get_fallback(root, shop_id)
            if entry and entry.get("enabled") and (entry.get("text") or "").strip():
                return entry["text"].strip()
        except Exception as exc:
            self.logger.debug(f"单店兜底配置不可用: {exc}")
        return None

    @staticmethod
    def _extract_reply_message_id(value: Any) -> Optional[str]:
        """Extract a platform reply ID without treating request IDs as replies.

        The send endpoint has returned a few compatible envelopes over time
        (for example ``result.msg_id`` and ``result.message.msg_id``).  Keep
        this parser deliberately allow-listed and bounded: unknown response
        shapes remain ``SENT_UNVERIFIED`` without inventing an ID.
        """
        id_keys = {"reply_message_id", "message_id", "msg_id"}
        pending = [value]
        visited = set()
        while pending and len(visited) < 64:
            current = pending.pop(0)
            if isinstance(current, Mapping):
                marker = id(current)
                if marker in visited:
                    continue
                visited.add(marker)
                for key in id_keys:
                    candidate = current.get(key)
                    if candidate is not None and str(candidate).strip():
                        return str(candidate).strip()
                for key, child in current.items():
                    # Never recurse into request/trace metadata that can
                    # contain IDs unrelated to the outbound message.
                    if str(key).lower() in {"request_id", "trace_id", "anti_content"}:
                        continue
                    if isinstance(child, Mapping):
                        pending.append(child)
                    elif isinstance(child, (list, tuple)):
                        pending.extend(item for item in child if isinstance(item, Mapping))
            elif isinstance(current, (list, tuple)):
                pending.extend(item for item in current if isinstance(item, Mapping))
        return None

    @classmethod
    def _coerce_send_result(cls, result: Any) -> tuple[bool, Optional[str]]:
        """Normalize current bool test seams and real sender response envelopes."""
        if isinstance(result, bool):
            return result, None
        if isinstance(result, Mapping):
            return result.get("success") is True, cls._extract_reply_message_id(result)
        return False, None

    async def _send_reply(self, context: Context, reply: str, metadata: Dict[str, Any]) -> dict:
        """发送回复并保留平台返回的消息 ID（不代表平台已核验）。"""
        try:
            # 从metadata中提取必要信息
            shop_id = metadata.get('shop_id')
            user_id = metadata.get('user_id')
            from_uid = metadata.get('from_uid')

            if not all([shop_id, user_id, from_uid]):
                self.logger.warning(f"缺少发送信息: shop_id={shop_id}, user_id={user_id}, from_uid={from_uid}")
                return {"success": False, "reply_message_id": None}

            from core.shop_reply_policy import automatic_reply_allowed
            if not automatic_reply_allowed(shop_id, user_id):
                return {"success": False, "reply_message_id": None, "reason": "shop_reply_paused"}

            # 尝试发送消息
            from Channel.pinduoduo.utils.API.send_message import SendMessage
            sender = SendMessage(shop_id, user_id)
            result = sender.send_text(from_uid, reply)
            if isinstance(result, dict) and result.get("success"):
                return {
                    "success": True,
                    "reply_message_id": self._extract_reply_message_id(result),
                }
            return {"success": False, "reply_message_id": None}

        except Exception as e:
            self.logger.error(f"发送回复失败: {e}")
            return {"success": False, "reply_message_id": None}

    async def _handle_fallback(self, context: Context, metadata: Dict[str, Any],
                               shadow_event_id: Optional[str] = None,
                               fallback_reason: Optional[str] = None) -> bool:
        """备用回复处理"""
        # Keep the fallback to one send attempt.  A failed fallback must remain
        # unhandled so the inbox can surface it for an explicit retry/review;
        # returning True here used to silently acknowledge failed messages and
        # made the consumer believe the customer had been answered.
        from core.after_sales_agent import build_safe_reply
        from core.customer_query import has_goods_context
        raw_content = str(getattr(context, "content", "") or "")
        reply_text = self._contextual_safe_reply(
            raw_content,
            context,
            metadata,
            has_goods_context(raw_content),
        )
        reason = fallback_reason or "unspecified"
        self.logger.info("使用备用回复")

        try:
            # Fallbacks used to bypass the normal frequency guard.  When a
            # provider repeatedly returns an empty/blocked result that could
            # send the same safe sentence over and over to one buyer.  Apply
            # the same per-shop/per-buyer/content idempotency boundary here;
            # a denied fallback is intentionally acknowledged as skipped and
            # is not retried by the consumer.
            from core.reply_guard import reply_frequency_guard
            if not reply_frequency_guard.allow(
                metadata.get("shop_id"), metadata.get("from_uid"), reply_text
            ):
                self.logger.warning("频率保护拦截重复备用回复")
                try:
                    from core.inbox_status import update_context_status
                    update_context_status(
                        context, str(metadata.get("shop_id") or ""), "SKIPPED",
                        last_error="fallback_reply_frequency_limited",
                    )
                except Exception as inbox_error:
                    self.logger.warning(f"P0 Inbox 备用回复限频状态更新失败: {inbox_error}")
                await self._record_shadow_result(
                    shadow_event_id, False, fallback=True,
                    fallback_reason="fallback_reply_frequency_limited",
                )
                return True
            send_result = await self._send_reply(context, reply_text, metadata)
            success, reply_message_id = self._coerce_send_result(send_result)
        except Exception as send_error:
            success = False
            self.logger.error(f"备用回复发送异常（不重试）: {send_error}")

        await self._record_shadow_result(
            shadow_event_id, success, fallback=True, fallback_reason=reason
        )

        if not success:
            try:
                # The guard reserves before the network call.  Release it on
                # a failed attempt so an explicit retry is not suppressed.
                from core.reply_guard import reply_frequency_guard
                reply_frequency_guard.forget(
                    metadata.get("shop_id"), metadata.get("from_uid"), reply_text
                )
            except Exception as guard_error:
                self.logger.warning(f"备用回复失败后释放限频占位失败: {guard_error}")
            try:
                from core.inbox_status import update_context_status
                update_context_status(
                    context, str(metadata.get("shop_id") or ""), "RETRY",
                    reply_status="FAILED", last_error="fallback_send_failed"
                )
            except Exception as inbox_error:
                self.logger.warning(f"P0 Inbox 备用回复失败状态更新失败: {inbox_error}")
            try:
                await self.log_message(context, "备用回复发送失败", f"内容: {reply_text}")
            except Exception as log_error:
                self.logger.warning(f"备用回复失败日志记录失败: {log_error}")
            return False

        try:
            from core.inbox_status import update_context_status
            status_fields = {"reply_status": "SENT_UNVERIFIED"}
            if reply_message_id:
                status_fields["reply_message_id"] = reply_message_id
            updated_count = update_context_status(
                context, str(metadata.get("shop_id") or ""), "REPLIED",
                **status_fields
            )
            if metadata.get("shop_id") and not updated_count:
                self.logger.warning(
                    f"P0_INBOX_REPLY_STATUS_WRITE_MISSED shop_id={metadata.get('shop_id')} "
                    "status=REPLIED reply_status=SENT_UNVERIFIED"
                )
        except Exception as inbox_error:
            self.logger.warning(f"P0 Inbox 备用回复状态更新失败: {inbox_error}")
        try:
            # 兜底回复说明 AI 未能正常回答：入队提示人工（尽力而为）。
            from core.manual_review import enqueue_review
            review_id = enqueue_review(
                shop_id=str(metadata.get("shop_id") or ""),
                buyer_uid=str(metadata.get("from_uid") or ""),
                question=raw_content,
                ai_reply=reply_text,
                reason=f"fallback:{reason}",
                shop_name=str(metadata.get("shop_name") or ""),
            )
            self.logger.warning(
                f"MANUAL_REVIEW_REQUIRED reason=fallback:{reason} review_id={review_id} "
                f"shop={metadata.get('shop_id')} buyer={metadata.get('from_uid')} "
                f"question={str(raw_content)[:60]!r}"
            )
        except Exception as vague_error:
            self.logger.debug(f"兜底回复入队失败（不影响发送）: {vague_error}")
        try:
            await self.log_message(context, "备用回复发送成功", f"内容: {reply_text}")
        except Exception as log_error:
            # The message was already sent; logging must not turn a successful
            # send into a false failure that could cause a duplicate retry.
            self.logger.warning(f"备用回复成功日志记录失败: {log_error}")
        return True
