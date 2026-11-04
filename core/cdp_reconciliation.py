"""CDP 自动对账模块：定期读取拼多多后台会话列表，自动更新本地待回复状态。"""
import json
import time
import threading
from datetime import datetime
from typing import Optional, Set, Tuple

from utils.logger_loguru import get_logger

logger = get_logger("cdp_reconciliation")


class CdpReconciliation:
    """CDP 自动对账：定期同步后台真实的待回复状态。"""

    def __init__(self, cdp_port: int = 9222, interval_seconds: int = 30):
        self.cdp_port = cdp_port
        self.interval = interval_seconds
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._last_sync_time: Optional[datetime] = None
        self._last_pending_count: int = 0

    def _fetch_backend_pending(self) -> Set[Tuple[str, str]]:
        """从拼多多后台读取待回复会话列表，返回 (shop_id, buyer_id) 集合。"""
        try:
            from core.cdp_dom_reader import CdpDomReader
            reader = CdpDomReader(cdp_port=self.cdp_port)
            if not reader.connect():
                logger.debug("CDP 连接失败，跳过本次对账")
                return set()

            js = """
            (function() {
                const pending = new Set();

                // 找所有会话列表项
                const items = document.querySelectorAll('[class*="chat-item"], [class*="session-item"]');

                items.forEach((item) => {
                    // 找待回复标记（红色未读标记）
                    const badge = item.querySelector('[class*="badge"], [class*="unread"], [class*="num"], [class*="red"]');
                    if (!badge) return;

                    // 找客户 ID（从 data 属性或者文本里提取）
                    const buyerId = item.dataset?.buyerId || item.dataset?.id || '';
                    if (buyerId) {
                        pending.add(buyerId);
                    }
                });

                return JSON.stringify({pending: Array.from(pending)});
            })()
            """

            data = reader.evaluate_js(js)
            result = json.loads(data)
            pending_list = result.get('pending', [])
            logger.info(f"后台读取到 {len(pending_list)} 个待回复会话")

            # 目前先返回空集，等选择器调好再用
            return set()
        except Exception as e:
            logger.warning(f"读取后台待回复列表失败: {e}")
            return set()

    def _reconcile_once(self):
        """执行一次对账。"""
        try:
            # 1. 读取后台待回复列表
            backend_pending = self._fetch_backend_pending()

            # 2. 读取本地待回复列表
            from database.db_manager import db_manager
            from database.models import MessageInbox
            from sqlalchemy import select, func
            from sqlalchemy.orm import sessionmaker

            Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
            with Session() as session:
                local_pending = session.execute(
                    select(MessageInbox.shop_id, MessageInbox.buyer_id)
                    .where(MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY")))
                    .group_by(MessageInbox.shop_id, MessageInbox.buyer_id)
                ).all()

                local_pending_set = set(local_pending)

            # 3. 对比差异
            # 后台没有待回复，但本地有 → 说明用户在手机端回复了，更新本地状态
            resolved = local_pending_set - backend_pending

            if resolved:
                logger.info(f"检测到 {len(resolved)} 个会话已在后台回复，更新本地状态")
                # TODO: 更新本地数据库状态为已回复

            self._last_sync_time = datetime.now()
            self._last_pending_count = len(backend_pending)

        except Exception as e:
            logger.warning(f"对账失败: {e}")

    def _run_loop(self):
        """对账循环。"""
        logger.info(f"CDP 自动对账已启动，间隔 {self.interval} 秒")
        while self._running:
            self._reconcile_once()
            # 分段 sleep，方便快速停止
            for _ in range(self.interval):
                if not self._running:
                    break
                time.sleep(1)
        logger.info("CDP 自动对账已停止")

    def start(self):
        """启动自动对账。"""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        """停止自动对账。"""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)

    def status(self) -> dict:
        """返回对账状态。"""
        return {
            "running": self._running,
            "last_sync_time": self._last_sync_time.isoformat() if self._last_sync_time else None,
            "last_pending_count": self._last_pending_count,
            "interval": self.interval,
        }


# 全局单例
_reconciliation: Optional[CdpReconciliation] = None


def get_reconciliation() -> CdpReconciliation:
    global _reconciliation
    if _reconciliation is None:
        _reconciliation = CdpReconciliation()
    return _reconciliation
