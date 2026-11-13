"""
商品学习服务（OneDesk 1:1 E03）
=================

对应原 OneDesk「AI产品学习」页的 Learn/BatchLearn 动作（ProductLearnVM /
ProductLearnService）：显式触发单个或批量商品学习，AI 基于商品详情生成
结构化学习结果与卖点，落库 product_knowledge 的 learn_status /
learning_result / selling_points / extracted_content。

与商品同步（product_sync）的分工：同步只负责把商品基础信息抓到本地；
学习是显式动作（用户点击按钮），逐商品调用 LLM 生成知识。
"""
import asyncio
import json
import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from Channel.pinduoduo.utils.API.product_manager import ProductManager
from config import get_config
from database.knowledge_service import KnowledgeService
from database.models import ProductKnowledge
from utils.logger_loguru import get_logger

logger = get_logger("ProductLearning")

LEARN_STATUS_PENDING = "pending"
LEARN_STATUS_LEARNING = "learning"
LEARN_STATUS_LEARNED = "learned"
LEARN_STATUS_FAILED = "failed"

_LEARN_STATUSES = (LEARN_STATUS_PENDING, LEARN_STATUS_LEARNING,
                   LEARN_STATUS_LEARNED, LEARN_STATUS_FAILED)

# 与 product_sync._extract_product_knowledge 的提取口径一致；此处保留
# 结构化 JSON（learning_result/selling_points），并另行生成 markdown 文本。
_SYSTEM_PROMPT = """你是一个电商产品信息提取助手。请根据提供的商品标题、规格、详情文本，提取详细的产品知识，方便客服回答顾客问题。

请务必先从商品名称和描述中提取以下独立字段，然后再生成其他内容：

请输出 JSON 格式，包含以下字段：
{
  "brand": "品牌（从商品名称或描述中提取，如"葵花"、"同仁堂"等）",
  "origin": "产地（从描述中提取，如"中国广东"、"日本"等）",
  "ingredients": "产品成分/材料/主要原料（从描述中提取，如"草本成分"、"植物精油"等）",
  "spec_quantity": "规格/数量/包装规格（从描述中提取，如"1盒8贴"、"50g/瓶"等）",
  "suitable_age": "适用年龄（从描述中提取，如"儿童成人通用"、"3岁以上"等）",
  "shelf_life": "保质期/有效期（从描述中提取，如"24个月"、"3年"等）",
  "description": "商品整体描述，包含卖点、特点、材质、用途等信息",
  "key_points": ["卖点1", "卖点2", ...],
  "usage": "使用方法或注意事项（如果有）",
  "faq": [{"question": "常见问题", "answer": "答案"}, ...]
}

重要提示：
1. 请优先从商品名称和描述文本中提取品牌、成分、规格、适用年龄等信息
2. 如果某个信息已经在描述中提到，请务必提取到对应的独立字段中
3. 只能基于文本信息提取，不要要求图片，也不要假设图片内容
4. 如果某个信息确实无法提取，对应字段留空字符串"""


def is_valid_learn_status(status: Any) -> bool:
    return status in _LEARN_STATUSES


def format_learning_markdown(goods_name: str, data: Dict[str, Any]) -> str:
    """把结构化学习结果格式化为知识文本（与同步链路的格式一致，
    保证 reply engine 的既有检索口径不变）。"""
    parts = [f"# {goods_name}", ""]
    spec_labels = (
        ("brand", "品牌"), ("origin", "产地"), ("ingredients", "产品成分"),
        ("spec_quantity", "规格/数量"), ("suitable_age", "适用年龄"),
        ("shelf_life", "保质期"),
    )
    spec_info = []
    for field, label in spec_labels:
        value = (data.get(field) or "").strip() if isinstance(data.get(field), str) else ""
        if value:
            spec_info.append(f"- **{label}**: {value}")
    if spec_info:
        parts.append("## 产品规格")
        parts.extend(spec_info)
        parts.append("")
    if data.get("description"):
        parts.append("## 产品描述")
        parts.append(str(data["description"]))
        parts.append("")
    points = data.get("key_points")
    if isinstance(points, list) and points:
        parts.append("## 产品卖点")
        parts.extend(f"{i}. {point}" for i, point in enumerate(points, 1))
        parts.append("")
    if data.get("usage"):
        parts.append("## 使用说明")
        parts.append(str(data["usage"]))
        parts.append("")
    faq = data.get("faq")
    if isinstance(faq, list) and faq:
        parts.append("## 常见问题")
        for item in faq:
            if isinstance(item, dict):
                parts.append(f"**Q:** {item.get('question')}")
                parts.append(f"**A:** {item.get('answer')}")
        parts.append("")
    return "\n".join(parts).strip()


class ProductLearningService:
    """商品学习服务：显式触发、逐商品 LLM 提取、状态机落库。"""

    def __init__(self):
        self.knowledge_service = KnowledgeService()

    # ---------- 数据库 ----------

    def set_learn_status(self, shop_db_id: int, goods_id: int, status: str) -> bool:
        """更新商品学习状态（UI 在发起学习/失败重置时调用）。"""
        if not is_valid_learn_status(status):
            return False
        try:
            with self.knowledge_service.get_session() as session:
                record = session.query(ProductKnowledge).filter_by(
                    shop_id=shop_db_id, goods_id=goods_id).first()
                if record is None:
                    return False
                record.learn_status = status
                session.commit()
                return True
        except Exception as exc:
            logger.error(f"更新学习状态失败 shop={shop_db_id} goods={goods_id}: {exc}")
            return False

    def _save_result(self, shop_db_id: int, goods_id: int, *,
                     specifications: Optional[str], learning_result: str,
                     selling_points: str, extracted_content: str) -> bool:
        try:
            with self.knowledge_service.get_session() as session:
                record = session.query(ProductKnowledge).filter_by(
                    shop_id=shop_db_id, goods_id=goods_id).first()
                if record is None:
                    return False
                if specifications:
                    record.specifications = specifications
                record.learning_result = learning_result
                record.selling_points = selling_points
                record.extracted_content = extracted_content
                record.learn_status = LEARN_STATUS_LEARNED
                record.last_extracted_at = datetime.now()
                session.commit()
                return True
        except Exception as exc:
            logger.error(f"保存学习结果失败 shop={shop_db_id} goods={goods_id}: {exc}")
            return False

    # ---------- LLM 学习 ----------

    async def _learn_async(self, shop_id: str, user_id: str, goods_id: int,
                           goods_name: str) -> Dict[str, Any]:
        config = get_config()
        api_key = getattr(config, "deepseek_api_key", None) or getattr(config, "api_key", None)
        api_base = getattr(config, "deepseek_base_url", None) or getattr(config, "api_base", None)
        model_name = getattr(config, "deepseek_model", None) or "deepseek-chat"
        if not api_key:
            return {"success": False, "error": "LLM API key 未配置"}

        pm = ProductManager(shop_id=str(shop_id), user_id=user_id)
        detail = pm.get_product_detail(int(goods_id))
        if not detail.get("success"):
            return {"success": False, "error": f"获取商品详情失败: {detail.get('error_msg')}"}
        product_info = detail.get("product_info") or {}
        specifications = product_info.get("specifications", [])

        client = AsyncOpenAI(api_key=api_key, base_url=api_base, timeout=120.0)
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": [{
                "type": "text",
                "text": (f"商品名称: {goods_name}\n"
                         f"商品价格: {product_info.get('price', '')}\n"
                         f"规格: {json.dumps(specifications, ensure_ascii=False)}\n"
                         f"详情文本: {str(product_info.get('description', ''))[:6000]}"),
            }]},
        ]
        try:
            response = await client.chat.completions.create(
                model=model_name, messages=messages,
                temperature=0.3, response_format={"type": "json_object"},
            )
            data = json.loads(response.choices[0].message.content.strip())
        except Exception as exc:
            return {"success": False, "error": f"LLM 学习失败: {exc}"}

        markdown = format_learning_markdown(goods_name, data)
        return {
            "success": True,
            "learning_result": json.dumps(data, ensure_ascii=False),
            "selling_points": json.dumps(
                [str(p) for p in data.get("key_points", []) if str(p).strip()],
                ensure_ascii=False),
            "extracted_content": markdown,
            "specifications": json.dumps(specifications, ensure_ascii=False),
        }

    def learn_product(self, shop_db_id: int, shop_id: str, user_id: str,
                      goods_id: int, goods_name: str = "") -> Dict[str, Any]:
        """学习单个商品（阻塞调用，内部在新事件循环中执行；UI 用线程包一层）。"""
        self.set_learn_status(shop_db_id, goods_id, LEARN_STATUS_LEARNING)
        try:
            result = asyncio.run(self._learn_async(
                str(shop_id), user_id, goods_id, goods_name))
        except Exception as exc:
            logger.error(f"商品学习异常 shop={shop_db_id} goods={goods_id}: {exc}")
            result = {"success": False, "error": str(exc)}
        if result.get("success"):
            saved = self._save_result(
                shop_db_id, goods_id,
                specifications=result.get("specifications"),
                learning_result=result["learning_result"],
                selling_points=result["selling_points"],
                extracted_content=result["extracted_content"])
            if not saved:
                self.set_learn_status(shop_db_id, goods_id, LEARN_STATUS_FAILED)
                return {"success": False, "error": "商品记录不存在，学习结果未保存"}
            return {"success": True, "goods_id": goods_id}
        self.set_learn_status(shop_db_id, goods_id, LEARN_STATUS_FAILED)
        return {"success": False, "error": result.get("error", "学习失败")}

    def learn_batch(self, shop_db_id: int, shop_id: str, user_id: str,
                    items: List[Dict[str, Any]],
                    progress_cb: Optional[Callable[[int, int, str], None]] = None,
                    should_continue: Optional[Callable[[], bool]] = None) -> Dict[str, Any]:
        """批量学习：items=[{goods_id, goods_name}]，顺序执行（LLM 限流友好）。

        progress_cb(done, total, goods_name)；should_continue()=False 时中止，
        已 learning 状态的商品保持原状以便续学。"""
        total = len(items)
        done = 0
        success = 0
        failed = 0
        for item in items:
            if should_continue is not None and not should_continue():
                break
            goods_id = item.get("goods_id")
            goods_name = str(item.get("goods_name") or f"goods_{goods_id}")
            if progress_cb is not None:
                progress_cb(done, total, goods_name)
            result = self.learn_product(shop_db_id, shop_id, user_id,
                                        int(goods_id), goods_name)
            done += 1
            if result.get("success"):
                success += 1
            else:
                failed += 1
            if progress_cb is not None:
                progress_cb(done, total, goods_name)
        return {"total": total, "done": done, "success": success, "failed": failed}
