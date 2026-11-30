"""Membership quota client: local cache + guard decision + usage outbox.

Talks to the Vutide membership server (FastAPI). Design points:
- The guard decision is local-first: a cached snapshot answers instantly in
  the reply worker; the server is authoritative on report.
- Offline tolerance: a snapshot synced within GRACE_SECONDS keeps gating
  (stale-but-trusted); older than that and refresh failures pause generation.
- Usage reports are idempotent by client_message_id; failures queue in an
  outbox file and replay on the next successful sync (server dedupes).
- Every public call is exception-safe: membership problems must never crash
  reception; callers treat None as "not limited" only when the account is
  in local mode (skip login), otherwise stale-expired means blocked.
"""
import json
import os
import threading
import time
from pathlib import Path

try:
    import httpx
except ImportError:  # pragma: no cover - httpx ships with the app
    httpx = None

_DEFAULT_BASE = "https://pdd-appeal.com/vutide-api"
_CREDENTIALS = Path("runtime/membership_credentials.json")
# Display-only cache of the last good snapshot: the title bar can still show
# the plan and membership expiry while the API is unreachable. Never used by
# the generation guard (that only trusts the in-memory snapshot + grace).
_PROFILE_CACHE = Path("runtime/quota_profile_cache.json")
_OUTBOX = Path("runtime/usage_outbox.jsonl")
_GRACE_SECONDS = 2 * 3600.0
_REQUEST_TIMEOUT = 8.0
# After a failed refresh (timeout/TLS/connection error), skip further network
# attempts for this window: the guard decides from the cached snapshot (or
# fails closed) instead of stalling every generation for one request timeout
# while the membership server is unreachable.
_NEGATIVE_CACHE_SECONDS = 60.0


def _base_url():
    return os.environ.get("VUTIDE_API_BASE", _DEFAULT_BASE).rstrip("/")


def _enforce_membership():
    # 0 lets the desktop app run without login during the rollout window;
    # set 1 when the product goes live so skipping login pauses generation.
    return os.environ.get("VUTIDE_MEMBERSHIP_ENFORCE", "0") == "1"


class QuotaClient:
    """Process-wide singleton; thread-safe (reply workers + UI timer)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._token = None
        self._token_expires_at = 0.0
        self._phone = None
        self._snapshot = None
        self._snapshot_at = 0.0
        self._refresh_failed_at = 0.0
        self._profile = {}
        self._listeners = []
        self._load_credentials()
        self._load_profile_cache()

    # ---- persistence -----------------------------------------------------

    def _load_credentials(self):
        try:
            data = json.loads(_CREDENTIALS.read_text(encoding="utf-8"))
            self._token = data.get("token")
            self._phone = data.get("phone")
            self._token_expires_at = float(data.get("expires_at", 0))
        except Exception:
            self._token = None

    def _load_profile_cache(self):
        try:
            self._profile = json.loads(_PROFILE_CACHE.read_text(encoding="utf-8"))
        except Exception:
            self._profile = {}

    def _save_profile_cache(self, data):
        try:
            _PROFILE_CACHE.parent.mkdir(parents=True, exist_ok=True)
            _PROFILE_CACHE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _save_credentials(self):
        try:
            _CREDENTIALS.parent.mkdir(parents=True, exist_ok=True)
            _CREDENTIALS.write_text(json.dumps({
                "token": self._token, "phone": self._phone,
                "expires_at": self._token_expires_at,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ---- auth ------------------------------------------------------------

    def logged_in(self):
        return bool(self._token and self._token_expires_at > time.time())

    def phone(self):
        return self._phone

    def login(self, phone, password):
        if httpx is None:
            raise RuntimeError("httpx_unavailable")
        response = httpx.post(_base_url() + "/api/auth/login",
                              json={"phone": phone, "password": password},
                              timeout=_REQUEST_TIMEOUT)
        if response.status_code != 200:
            detail = response.json().get("detail", "login_failed") if response.headers.get("content-type", "").startswith("application/json") else "login_failed"
            raise ValueError(str(detail))
        data = response.json()
        with self._lock:
            self._token = data["token"]
            self._token_expires_at = float(data.get("expires_at", 0))
            self._phone = phone
            self._save_credentials()
        self.refresh_quota()
        self._notify()
        return True

    def logout(self):
        with self._lock:
            self._token = None
            self._phone = None
            self._snapshot = None
            try:
                _CREDENTIALS.unlink()
            except Exception:
                pass
        self._notify()

    def change_password(self, old_password, new_password):
        """设置页「设置密码卡」：修改账号密码（OneDesk 1:1）。

        服务端语义：旧密码「首次设置可不填」——账号已有密码时必须校验
        旧密码（old_password_required / old_password_unverified）。
        """
        if httpx is None:
            raise RuntimeError("httpx_unavailable")
        response = httpx.post(
            _base_url() + "/api/auth/change_password",
            headers=self._auth_headers(),
            json={"old_password": old_password or "", "new_password": new_password},
            timeout=_REQUEST_TIMEOUT)
        if response.status_code != 200:
            detail = self._detail_text(response, "password_update_failed")
            raise ValueError(str(detail))
        return True

    # ---- registration ----------------------------------------------------

    @staticmethod
    def _detail_text(response, fallback):
        """Human-readable error detail from a JSON or plain-text response."""
        try:
            if response.headers.get("content-type", "").startswith("application/json"):
                detail = response.json().get("detail", fallback)
                if isinstance(detail, list):
                    parts = []
                    for item in detail:
                        msg = item.get("msg", "") if isinstance(item, dict) else str(item)
                        parts.append(str(msg))
                    return "; ".join(parts) or fallback
                return str(detail)
        except Exception:
            pass
        return fallback

    def request_code(self, phone):
        """Ask the server to text a verification code. Raises ValueError."""
        if httpx is None:
            raise RuntimeError("httpx_unavailable")
        response = httpx.post(_base_url() + "/api/auth/request_code",
                              json={"phone": phone},
                              timeout=_REQUEST_TIMEOUT)
        if response.status_code == 200:
            return True
        # Aliyun rate limiting surfaces as 500; never show raw English.
        if response.status_code >= 500:
            raise ValueError("发送过于频繁，请稍后再试")
        raise ValueError(self._detail_text(response, "send_code_failed"))

    def register(self, phone, code, password, invite_code=None):
        """Register with a texted code; on success behave exactly like login.

        invite_code：注册页可选填写的邀请码，原样透传服务端绑定奖励关系。
        """
        if httpx is None:
            raise RuntimeError("httpx_unavailable")
        payload = {"phone": phone, "code": code, "password": password}
        if invite_code:
            payload["invite_code"] = invite_code
        response = httpx.post(_base_url() + "/api/auth/register",
                              json=payload,
                              timeout=_REQUEST_TIMEOUT)
        if response.status_code != 200:
            detail = self._detail_text(response, "register_failed")
            if response.status_code == 409:
                detail = "phone_registered"
            elif response.status_code == 400:
                detail = "code_unverified"
            raise ValueError(detail)
        data = response.json()
        with self._lock:
            self._token = data["token"]
            self._token_expires_at = float(data.get("expires_at", 0))
            self._phone = phone
            self._save_credentials()
        self.refresh_quota()
        self._notify()
        return True

    # ---- snapshot --------------------------------------------------------

    def _request_quota(self):
        # Avoid stale CDN responses before the service-side cache expires.
        return httpx.get(_base_url() + "/api/quota?_=" + str(int(time.time() * 1000)),
                         headers={"Authorization": "Bearer " + self._token},
                         timeout=_REQUEST_TIMEOUT)

    def check_quota_response(self):
        """Check the quota endpoint without refreshing state or replaying usage."""
        if httpx is None or not self.logged_in():
            return False
        try:
            response = self._request_quota()
            if response.status_code != 200:
                return False
            data = response.json()
        except Exception:
            return False
        return isinstance(data, dict) and bool(data)

    def refresh_quota(self):
        """Blocking sync; returns the snapshot dict or None on failure."""
        if httpx is None or not self.logged_in():
            return None
        try:
            response = self._request_quota()
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            with self._lock:
                self._refresh_failed_at = time.time()
            return None
        with self._lock:
            self._snapshot = data
            self._snapshot_at = time.time()
            self._refresh_failed_at = 0.0
            self._profile = {
                "plan": data.get("plan"), "daily_limit": data.get("daily_limit"),
                "used_today": data.get("used_today"),
                "expires_at": data.get("expires_at"),
                "exhausted": data.get("exhausted"),
                "expired": data.get("expired"),
                "phone": self._phone, "updated_at": time.time(),
            }
            self._save_profile_cache(self._profile)
        self._flush_outbox()
        self._notify()
        return data

    def _auth_headers(self):
        headers = {}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        return headers

    def create_order(self, item, price, payload=None):
        """POST /api/orders 提交套餐/额度订单（服务端就绪前返回 None）。

        成功后刷新额度快照并广播（购买额度/套餐即时联动余额卡与徽章）。
        """
        if httpx is None or not self.logged_in():
            return None
        try:
            response = httpx.post(_base_url() + "/api/orders",
                                  json={"item": item, "price": price, **(payload or {})},
                                  headers=self._auth_headers(), timeout=_REQUEST_TIMEOUT)
            if response.status_code not in (200, 201):
                return None
            order = response.json() if response.content else {}
        except Exception:
            return None
        self.refresh_quota()
        return order if isinstance(order, dict) else {}

    def orders(self):
        """GET /api/orders 订单列表；接口未就绪/失败返回 None。"""
        if httpx is None or not self.logged_in():
            return None
        try:
            response = httpx.get(_base_url() + "/api/orders?_=" + str(int(time.time() * 1000)),
                                 headers=self._auth_headers(), timeout=_REQUEST_TIMEOUT)
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            return None
        if isinstance(data, dict):
            return data.get("orders") if isinstance(data.get("orders"), list) else []
        return data if isinstance(data, list) else []

    def usage_detail(self, limit=200, offset=0):
        """GET /api/usage/detail 算力消耗逐条明细；失败返回 None。

        逐条计费由服务端 usage_events 幂等记录，客户端不本地编造。
        """
        if httpx is None or not self.logged_in():
            return None
        try:
            response = httpx.get(
                _base_url() + "/api/usage/detail?limit=%d&offset=%d&_=%s"
                % (limit, offset, int(time.time() * 1000)),
                headers=self._auth_headers(), timeout=_REQUEST_TIMEOUT)
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            return None
        return data if isinstance(data, dict) and isinstance(data.get("events"), list) else None

    def invite_info(self):
        """GET /api/invite 邀请有奖页数据（专属码/邀请记录/奖励汇总）。

        未登录或接口失败返回 None，页面保持空态，不编造数据。
        """
        if httpx is None or not self.logged_in():
            return None
        try:
            response = httpx.get(
                _base_url() + "/api/invite?_=" + str(int(time.time() * 1000)),
                headers=self._auth_headers(), timeout=_REQUEST_TIMEOUT)
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            return None
        return data if isinstance(data, dict) and data.get("invite_code") else None

    def order_status(self, order_id):
        """GET /api/orders/{id} 单订单轮询（微信扫码支付确认）。

        返回订单 dict（含 status/code_url），接口未就绪/失败返回 None。
        """
        if httpx is None or not self.logged_in():
            return None
        try:
            response = httpx.get(
                _base_url() + "/api/orders/%s?_=%s" % (order_id, int(time.time() * 1000)),
                headers=self._auth_headers(), timeout=_REQUEST_TIMEOUT)
            if response.status_code != 200:
                return None
            data = response.json()
        except Exception:
            return None
        if response.status_code == 200 and isinstance(data, dict):
            if data.get("status") == "paid":
                self.refresh_quota()
            return data
        return None

    def snapshot(self):
        with self._lock:
            return dict(self._snapshot) if self._snapshot else None

    def profile_info(self):
        """Display-only plan/expiry: live snapshot first, cache as fallback.

        The returned dict carries cached=True when it came from disk so the UI
        can label offline values instead of pretending they are live.
        """
        try:
            with self._lock:
                if self._snapshot:
                    return dict(self._snapshot, cached=False)
                if self._profile:
                    return dict(self._profile, cached=True)
                return None
        except Exception:
            return None

    # ---- guard -----------------------------------------------------------

    def can_generate(self, sync=False):
        """True when AI generation may proceed. Never raises.

        - Local mode (not enforcing, not logged in): always True.
        - Logged in: cached snapshot decides; refresh when stale; if refresh
          keeps failing past the grace window, fail closed.
        - A recent refresh failure (connection/timeout) opens a short breaker:
          further calls within _NEGATIVE_CACHE_SECONDS decide from cache
          without paying another network timeout.
        """
        try:
            if not self.logged_in():
                return not _enforce_membership()
            now = time.time()
            with self._lock:
                snapshot = self._snapshot
                age = now - self._snapshot_at
                breaker_open = (now - self._refresh_failed_at) < _NEGATIVE_CACHE_SECONDS
            if snapshot is None or age > _GRACE_SECONDS or sync:
                if not (breaker_open and not sync):
                    snapshot = self.refresh_quota() or snapshot
                    with self._lock:
                        age = time.time() - self._snapshot_at
            if snapshot is None:
                return False
            if age > _GRACE_SECONDS:
                return False  # cannot verify entitlement at all
            return snapshot.get("exhausted") is not True and snapshot.get("expired") is not True
        except Exception:
            return False

    def status_text(self):
        """Short label for the title bar panel; safe everywhere."""
        try:
            if not self.logged_in():
                return "本地模式"
            with self._lock:
                snapshot = dict(self._snapshot) if self._snapshot else None
            if snapshot is None:
                return "额度同步中"
            if snapshot.get("expired"):
                return "会员已到期"
            if snapshot.get("exhausted"):
                return "今日额度已用完"
            return "剩余 %s/%s" % (int(snapshot["daily_limit"]) - int(snapshot["used_today"]),
                                   snapshot["daily_limit"])
        except Exception:
            return "额度状态未知"

    # ---- usage -----------------------------------------------------------

    def report_usage(self, client_message_id, count=1):
        """Fire-and-forget with outbox replay; returns the server snapshot or None."""
        if not self.logged_in():
            return None
        with self._lock:
            breaker_open = (time.time() - self._refresh_failed_at) < _NEGATIVE_CACHE_SECONDS
        if breaker_open:
            # Server recently proved unreachable: queue and move on instead of
            # paying another request timeout on every sent message.
            self._enqueue_outbox(client_message_id, count)
            return None
        try:
            response = httpx.post(_base_url() + "/api/usage",
                                  json={"client_msg_id": client_message_id, "count": count},
                                  headers={"Authorization": "Bearer " + self._token},
                                  timeout=_REQUEST_TIMEOUT)
            if response.status_code != 200:
                self._enqueue_outbox(client_message_id, count)
                return None
            data = response.json()
            if data.get("accepted") is True:
                with self._lock:
                    self._snapshot = data
                    self._snapshot_at = time.time()
                self._notify()
                return data
            # rejected (over limit): refresh authoritative state
            self.refresh_quota()
            return data
        except Exception:
            with self._lock:
                self._refresh_failed_at = time.time()
            self._enqueue_outbox(client_message_id, count)
            return None

    def _enqueue_outbox(self, client_message_id, count):
        try:
            _OUTBOX.parent.mkdir(parents=True, exist_ok=True)
            with _OUTBOX.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"id": client_message_id, "count": count, "at": time.time()},
                                    ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _flush_outbox(self):
        """Replay queued reports (server dedupes by client_msg_id)."""
        try:
            if not _OUTBOX.exists():
                return
            with self._lock:
                breaker_open = (time.time() - self._refresh_failed_at) < _NEGATIVE_CACHE_SECONDS
            if breaker_open:
                # Each replay line would otherwise pay a full request timeout
                # while the server is down; wait for the breaker to clear.
                return
            lines = _OUTBOX.read_text(encoding="utf-8").splitlines()
            pending = []
            for line in lines[-500:]:
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                if time.time() - item.get("at", 0) > 7 * 86400:
                    continue
                response = httpx.post(_base_url() + "/api/usage",
                                      json={"client_msg_id": item["id"], "count": item.get("count", 1)},
                                      headers={"Authorization": "Bearer " + self._token},
                                      timeout=_REQUEST_TIMEOUT)
                if response.status_code != 200:
                    pending.append(line)
            if pending:
                _OUTBOX.write_text("\n".join(pending) + ("\n" if pending else ""), encoding="utf-8")
            else:
                _OUTBOX.unlink()
        except Exception:
            pass

    # ---- shop binding ----------------------------------------------------

    def bind_shop(self, platform, shop_id):
        """Register a verified shop with the server. Returns (ok, detail).

        False with "shop_limit_reached" when the plan cap is hit; network
        failures return (False, reason) but never raise — the local shop
        still works and the panel surfaces the state.
        """
        if not self.logged_in():
            return True, "local_mode"
        try:
            response = httpx.post(_base_url() + "/api/shops/bind",
                                  json={"platform": platform, "shop_id": shop_id},
                                  headers={"Authorization": "Bearer " + self._token},
                                  timeout=_REQUEST_TIMEOUT)
            if response.status_code == 200:
                return True, "bound"
            if response.status_code == 402:
                return False, "shop_limit_reached"
            return False, "http_%s" % response.status_code
        except Exception as exc:
            return False, "offline:%s" % exc

    def shop_list(self):
        if not self.logged_in():
            return []
        try:
            response = httpx.get(_base_url() + "/api/shops?_=" + str(int(time.time() * 1000)),
                                 headers={"Authorization": "Bearer " + self._token},
                                 timeout=_REQUEST_TIMEOUT)
            return list(response.json().get("shops", [])) if response.status_code == 200 else []
        except Exception:
            return []

    # ---- listeners -------------------------------------------------------

    def add_listener(self, callback):
        with self._lock:
            self._listeners.append(callback)

    def _notify(self):
        try:
            snapshot = self.snapshot()
            for callback in tuple(self._listeners):
                try:
                    callback(snapshot)
                except Exception:
                    pass
        except Exception:
            pass


_client = None
_client_lock = threading.Lock()


def quota_client():
    global _client
    with _client_lock:
        if _client is None:
            _client = QuotaClient()
        return _client
