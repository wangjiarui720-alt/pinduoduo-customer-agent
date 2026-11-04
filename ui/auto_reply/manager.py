# 自动回复管理器模块
from typing import Dict
import threading
import os
from utils.logger_loguru import get_logger
from .threads import AutoReplyThread


class AutoReplyManager:
    """自动回复管理器 - 管理所有账号的自动回复连接"""

    def __init__(self):
        self.running_accounts: Dict[str, 'AutoReplyThread'] = {}  # 正在运行的账号线程
        self.logger = get_logger("AutoReplyManager")
        self._pilot_lock = threading.RLock()
        self._pilot_guard = None
        # Pin this restriction for the manager lifetime: changing the process
        # environment later must not open the legacy sender in a pilot process.
        try:
            self._pilot_only = os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"
        except Exception:
            self._pilot_only = True

    def acquire_reception_pilot_guard(self, token):
        """Atomically exclude this process's legacy sender for one pilot."""
        if token is None:
            return False
        with self._pilot_lock:
            self._prune_finished_locked()
            if self._pilot_guard is not None or self.running_accounts:
                return False
            self._pilot_guard = token
            return True

    def release_reception_pilot_guard(self, token):
        with self._pilot_lock:
            if token is None or self._pilot_guard is not token:
                return False
            self._pilot_guard = None
            return True

    @staticmethod
    def account_key(account_data):
        """Official account identity; a mutable display name is never a key."""
        return tuple(str(account_data.get(key) or "") for key in ("channel_name", "shop_id", "user_id"))

    def get_thread(self, account_data):
        return self.running_accounts.get(self.account_key(account_data))

    def start_auto_reply(self, account_data: dict, *, channel_factory=None, mode="legacy") -> bool:
        """启动账号自动回复"""
        with self._pilot_lock:
            if getattr(self, "_pilot_only", True) is not False or self._pilot_guard is not None:
                return False
            return self._start_auto_reply_locked(account_data, channel_factory=channel_factory, mode=mode)

    def _start_auto_reply_locked(self, account_data: dict, *, channel_factory=None, mode="legacy") -> bool:
        try:
            account_key = self.account_key(account_data)
            if not all(account_key):
                return False

            # 检查是否已经在运行
            if account_key in self.running_accounts:
                self.logger.warning(f"账号 {account_data['username']} (店铺: {account_data['shop_id']}) 自动回复已在运行")
                return False

            # 创建并启动自动回复线程
            thread = (AutoReplyThread(account_data) if channel_factory is None
                      else AutoReplyThread(account_data, channel_factory=channel_factory))
            thread.reception_mode = mode
            self.running_accounts[account_key] = thread

            # 连接信号
            thread.connection_success.connect(lambda: self._on_connection_success(account_key, thread))
            thread.connection_failed.connect(lambda error: self._on_connection_failed(account_key, error, thread))
            thread.finished.connect(lambda: self._on_thread_finished(account_key, thread))

            # 启动线程
            self.logger.info(f"启动账号 {account_data['username']} (店铺: {account_data['shop_id']}) 自动回复")
            thread.start()
            return True

        except Exception as e:
            self.logger.error(f"启动账号 {account_data.get('username')} (店铺: {account_data.get('shop_id')}) 自动回复失败: {str(e)}")
            return False

    def stop_auto_reply(self, account_data: dict) -> bool:
        with self._pilot_lock:
            return self._stop_auto_reply_locked(account_data)

    def _stop_auto_reply_locked(self, account_data: dict) -> bool:
        """停止账号自动回复"""
        try:
            account_key = self.account_key(account_data)

            if account_key not in self.running_accounts:
                self.logger.warning(f"账号 {account_data['username']} (店铺: {account_data['shop_id']}) 自动回复未在运行")
                return False

            # 停止线程
            thread = self.running_accounts[account_key]
            thread.stop()

            # 等待线程结束后再从列表中移除
            if not self._confirmed_stopped(thread):
                thread.wait(5000)  # 最多等待5秒
            if not self._confirmed_stopped(thread):
                return False

            # 从运行列表中移除
            if account_key in self.running_accounts:
                del self.running_accounts[account_key]

            self.logger.info(f"账号 {account_data['username']} (店铺: {account_data['shop_id']}) 自动回复已停止")
            return True

        except Exception as e:
            self.logger.error(f"停止账号 {account_data.get('username')} (店铺: {account_data.get('shop_id')}) 自动回复失败: {str(e)}")
            return False

    def is_running(self, account_data: dict) -> bool:
        """检查账号是否正在自动回复"""
        try:
            account_key = self.account_key(account_data)

            # 检查是否在运行列表中
            if account_key not in self.running_accounts:
                return False

            thread = self.running_accounts[account_key]

            # 检查线程是否存在且正在运行
            if not thread or not hasattr(thread, 'isRunning'):
                self._cleanup_stale_thread(account_key)
                return False

            # 检查线程是否正在运行
            is_thread_running = thread.isRunning()

            # 如果线程已停止，清理引用
            if not is_thread_running:
                self._cleanup_stale_thread(account_key)
                return False

            return True

        except Exception as e:
            self.logger.error(f"检查账号运行状态失败: {str(e)}")
            return False

    def _cleanup_stale_thread(self, account_key: str):
        """清理已停止的线程引用"""
        try:
            with self._pilot_lock:
                thread = self.running_accounts.get(account_key)
                if thread is not None and self._confirmed_stopped(thread):
                    del self.running_accounts[account_key]
                    self.logger.debug(f"清理已停止的线程引用: {account_key}")
        except Exception as e:
            self.logger.error(f"清理线程引用失败: {account_key}, {e}")

    def _on_connection_success(self, account_key: str, thread=None):
        """连接成功回调"""
        if thread is not None and self.running_accounts.get(account_key) is not thread:
            return
        self.logger.debug(f"账号 {account_key} 自动回复连接成功")

    def _on_connection_failed(self, account_key: str, error: str, thread=None):
        """连接失败回调"""
        if thread is not None and self.running_accounts.get(account_key) is not thread:
            return
        self.logger.error(f"账号 {account_key} 自动回复连接失败: {error}")

    def _on_thread_finished(self, account_key: str, thread=None):
        """线程结束回调"""
        self.logger.debug(f"账号 {account_key} 自动回复线程已结束")
        with self._pilot_lock:
            current = self.running_accounts.get(account_key)
            if current is not None and (thread is None or current is thread) and self._confirmed_stopped(current):
                del self.running_accounts[account_key]

    @staticmethod
    def _confirmed_stopped(thread):
        try:
            # A newly scheduled QThread may not yet report running.  Require
            # positive completion evidence as well, never just a false running bit.
            return (callable(getattr(thread, 'isRunning', None)) and thread.isRunning() is False
                    and callable(getattr(thread, 'isFinished', None)) and thread.isFinished() is True)
        except Exception:
            return False

    def _prune_finished_locked(self):
        for key, thread in list(self.running_accounts.items()):
            if self._confirmed_stopped(thread) and self.running_accounts.get(key) is thread:
                del self.running_accounts[key]

    def get_running_count(self) -> int:
        """获取正在运行的账号数量"""
        with self._pilot_lock:
            return len(self.running_accounts)

    def stop_all(self):
        """停止所有自动回复"""
        with self._pilot_lock:
            threads = list(self.running_accounts.items())
            for account_key, thread in threads:
                try:
                    thread.stop()
                    if not self._confirmed_stopped(thread):
                        thread.wait(5000)
                except Exception as e:
                    self.logger.error(f"停止自动回复失败: {account_key}, {e}")
                if self._confirmed_stopped(thread) and self.running_accounts.get(account_key) is thread:
                    del self.running_accounts[account_key]
            if not self.running_accounts:
                self.logger.info("所有自动回复任务已停止")
            else:
                self.logger.warning("部分自动回复线程尚未确认停止")


# 全局自动回复管理器实例
auto_reply_manager = AutoReplyManager()


__all__ = ['AutoReplyManager', 'auto_reply_manager']
