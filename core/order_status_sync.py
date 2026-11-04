"""只读订单状态同步工具。只匹配和标准化，不执行订单变更。"""
from dataclasses import dataclass
from typing import Any, Iterable, Optional


@dataclass(frozen=True)
class OrderStatusSnapshot:
    order_id: str
    business_status: str
    order_status: str = ""
    shipping_status: str = ""
    aftersale_status: str = ""
    latest_trace: str = ""


def match_order_status(order_id: str, orders: Iterable[dict[str, Any]]) -> Optional[OrderStatusSnapshot]:
    wanted = str(order_id or "").strip()
    if not wanted:
        return None
    from Channel.pinduoduo.utils.API.order_manager import _normalize_order_summary
    for raw in orders or ():
        if not isinstance(raw, dict):
            continue
        item = _normalize_order_summary(raw)
        if str(item.get("order_id") or "").strip() == wanted:
            return OrderStatusSnapshot(
                order_id=wanted,
                business_status=str(item.get("business_status") or "未知"),
                order_status=str(item.get("order_status") or ""),
                shipping_status=str(item.get("shipping_status") or ""),
                aftersale_status=str(item.get("aftersale_status") or ""),
                latest_trace=str(item.get("latest_trace") or ""),
            )
    return None


def fetch_order_status(*, shop_id: str, account_user_id: str, customer_uid: str,
                       order_id: str, cookies: Optional[dict] = None) -> Optional[OrderStatusSnapshot]:
    """通过指定店铺账号只读查询并匹配订单；缺少身份时不发起请求。"""
    if not all(str(value or "").strip() for value in (shop_id, account_user_id, customer_uid, order_id)):
        return None
    from Channel.pinduoduo.utils.API.order_manager import OrderManager
    manager = OrderManager(shop_id=str(shop_id), user_id=str(account_user_id), cookies=cookies)
    orders = manager.get_user_orders(str(customer_uid), page_size=10)
    return match_order_status(str(order_id), orders)


def resolve_unique_account(accounts: Iterable[dict[str, Any]]) -> str:
    """Return a single online account ID; never guess between multiple accounts."""
    ids = {str(account.get("user_id") or "").strip() for account in accounts or ()
           if account.get("status") == 1 and str(account.get("user_id") or "").strip()}
    if not ids:
        raise ValueError("该店铺没有在线客服账号，请先登录并上线")
    if len(ids) != 1:
        raise ValueError("该店铺有多个在线客服账号，暂不能自动选择，请人工核对")
    return ids.pop()
