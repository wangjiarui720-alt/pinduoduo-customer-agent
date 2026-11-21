"""Distinguish login, merchant administration and the chat workspace URL.

A route match describes a destination, never authentication or chat readiness.
"""
from dataclasses import dataclass
from urllib.parse import urlsplit

_CHAT = {
    "pinduoduo": ("mms.pinduoduo.com", "/chat-merchant/index.html"),
    "douyin": ("im.jinritemai.com", "/pc_seller_v2/main/workspace"),
    # 淘宝/天猫：聊天面板不是 qn.taobao.com/home.htm（那是管理后台），
    # 而是千牛客户端内嵌的 H5「智能客服」页，地址从客户端日志实测得到。
    # 工作台首页仍然判为 other，只有这一页才算聊天页。
    "taobao": ("market.m.taobao.com", "/app/crs-qn/Intelligent-customer-service/index.html"),
    "tmall": ("market.m.taobao.com", "/app/crs-qn/Intelligent-customer-service/index.html"),
    # 京东京麦、小红书千帆、微店商家工作台
    "jd": ("kf.jd.com", "/"),
    "xiaohongshu": ("ark.xiaohongshu.com", "/app-im"),
    "weidian": ("d.weidian.com", "/"),
    # 快手小店客服系统网页版、微信小店（视频号）后台、有赞商家后台
    # 2026-11-18 快手实测：s.kwaixiaidian.com 是商家后台（无聊天 DOM），
    # 实际聊天工作台 = 快语 im.kwaixiaodian.com/pc（独立页面，从后台
    # zone-origin/kf 外壳跳转/内嵌）。
    "kuaishou": ("im.kwaixiaodian.com", "/pc"),
    # 2026-11-18 微信小店回退：路由拆分（/shop/kf 才算聊天页）会让停在
    # /shop/home 的页面被 fleet 预检卡死（用户实测"检查店铺/全部接待"
    # 点不了）。恢复宽容匹配：/shop 整域视为聊天页，reader 在后台首页
    # 如实返回 CONVERSATION_NOT_OPEN，由 fleet 周期重试直至用户进入
    # /shop/kf 客服页。
    "weixin_store": ("store.weixin.qq.com", "/shop"),
    "youzan": ("www.youzan.com", "/"),
}
_CHAT_PREFIX = {
    # 微信小店（2026-11-18）：/shop 及全部子页判聊天页（reader 在后台
    # 首页如实 CONVERSATION_NOT_OPEN，fleet 周期重试）。
    "weixin_store": ("store.weixin.qq.com", "/shop"),
}
# 独立登录域：login_url 被指定为工作台地址后，仍要能认出服务端重定向到的
# 登录域名（否则未登录状态会被误判成 other）。
_LOGIN_HOSTS = {
    "kuaishou": ("login.kwaixiaodian.com",),
}
# 需要「整段前缀」判后台的平台：后台首屏有多个子路径变体（/zone/home、
# /zone/home/index、/zone-origin/...），精确表覆盖不全就会漏判。
_MERCHANT_PREFIX = {
    "kuaishou": (("s.kwaixiaodian.com", "/zone"),),
}
_MERCHANT = {
    "pinduoduo": {("mms.pinduoduo.com", "/home"), ("mms.pinduoduo.com", "/home/index.html")},
    "douyin": {("fxg.jinritemai.com", "/ffa/mshop/homepage/index")},
    # 快手商家后台（登录后先落在 s.kwaixiaidian.com/zone/home，由外壳页
    # 进入快语聊天）。
    "kuaishou": {("s.kwaixiaodian.com", "/zone/home"), ("s.kwaixiaodian.com", "/zone-origin/kf")},
}


def reception_page_kind(session, url):
    try:
        current = urlsplit(str(url))
        if (current.scheme != "https" or current.username or current.password
                or current.port not in (None, 443)):
            return "other"
        host, path = (current.hostname or "").lower(), current.path.rstrip("/") or "/"
        platform = session.get("platform")
        # 用户在页面里记住的客服面板（千牛/视频号这类隐藏式工作台）优先。
        custom = urlsplit(session.get("custom_chat_url") or "")
        if custom.hostname and (host, path) == (custom.hostname.lower(),
                                                custom.path.rstrip("/") or "/"):
            return "chat_url"
        if (host, path) == _CHAT.get(platform):
            return "chat_url"
        # 2026-11-18 微信小店：/shop 及其子页（/shop/home 后台、/shop/kf
        # 客服）同域同源——前缀匹配（精确表不覆盖子页会让 fleet 卡死）。
        prefix = _CHAT_PREFIX.get(platform)
        if prefix and host == prefix[0] and (path == prefix[1]
                                             or path.startswith(prefix[1] + "/")):
            return "chat_url"
        if (host, path) in _MERCHANT.get(platform, set()):
            return "merchant"
        # 2026-11-21 快手实测：登录后落点不止 /zone/home，还存在
        # /zone/home/index、/zone/home?xx 等变体（后台首屏带弹窗）。精确匹配
        # 漏掉这些变体时页面被判成 other，chat_handoff 就不触发，用户永远停在
        # 店铺后台。这里对 s.kwaixiaodian.com/zone* 整段做前缀匹配。
        for host_prefix, path_prefix in _MERCHANT_PREFIX.get(platform, ()):
            if host == host_prefix and (path == path_prefix
                                        or path.startswith(path_prefix + "/")):
                return "merchant"
        # 登录页判定不依赖 _CHAT：淘宝/天猫没有固定聊天页，但仍要认出登录页。
        # 只有明确配置了 login_url 才算，否则入口页会被误判成登录页。
        # 平台的独立登录域：登录页被指定成工作台地址时（快手 login_url 已改为
        # im.kwaixiaodian.com/pc），服务端仍会把未登录访问重定向到登录域，
        # 这里补一张域名表，保证「未登录」这一状态如实上报而不是当成 other。
        for login_host in _LOGIN_HOSTS.get(platform, ()):
            if host == login_host:
                return "login"
        login_url = session.get("login_url")
        if login_url:
            login = urlsplit(login_url)
            login_path = login.path.rstrip("/") or "/"
            if host == login.hostname and (path == login_path or path.startswith(login_path + "/")):
                return "login"
        if platform not in _CHAT:
            return "other"
    except (ValueError, TypeError, KeyError):
        pass
    return "other"


def chat_handoff_url(session, url, already_forwarded=False):
    if already_forwarded or reception_page_kind(session, url) != "merchant":
        return ""
    target = session.get("entry_url", "")
    if not target:
        # 实测：快手/微信小店等会话在注册表里 entry_url 为空（添加店铺时没有
        # 写入入口地址），于是停在商家后台页后 chat_handoff_url 恒返回 ""，
        # 永远不会有一次自动跳转到客服接待页——用户看到的就是「扫码登录后
        # 停在店铺后台，没进入客服接待页」。
        # _CHAT 里已有该平台的聊天页 (host, path)，用它合成跳转目标。
        pair = _CHAT.get(session.get("platform"))
        if pair:
            target = "https://%s%s" % pair
    return target if reception_page_kind(session, target) == "chat_url" else ""


def reception_page_message(session, url):
    kind = reception_page_kind(session, url)
    return {
        "login": "平台登录页 · 尚未进入客服聊天界面",
        "merchant": "店铺管理后台 · 尚未进入客服聊天页",
        "chat_url": "已打开客服聊天页面地址 · 登录与接待状态待核验",
        "other": "平台网页已打开 · 尚未确认进入客服聊天页",
    }[kind]


@dataclass(frozen=True)
class ChatHandoff:
    epoch: int
    serial: int
    source: object
    source_url: str
    target_url: str


class ReceptionHandoff:
    """One automatic chat navigation per user-started login/open cycle.

    Observing login or chat URLs never resets the allowance: a platform can
    redirect chat back to login without creating a navigation loop. Pending
    operations carry an epoch and source so stale timers cannot navigate a
    different page, a replacement popup, or a new user-started cycle.
    """

    def __init__(self, session):
        self.session = dict(session)
        self.epoch = 0
        self.serial = 0
        self.attempted = False
        self.pending = {}

    def reset(self):
        self.epoch += 1
        self.attempted = False
        self.pending.clear()

    def cancel(self, source=None):
        if source is None:
            self.pending.clear()
        else:
            self.pending.pop(source, None)

    def observe(self, url, source="main", *, allow_handoff=True):
        current = str(url)
        pending = self.pending.get(source)
        if pending and pending.source_url != current:
            self.cancel(source)
            pending = None
        if not allow_handoff or pending:
            return None
        target = chat_handoff_url(self.session, current, self.attempted)
        if not target:
            return None
        self.serial += 1
        operation = ChatHandoff(self.epoch, self.serial, source, current, target)
        self.pending[source] = operation
        return operation

    def claim(self, operation, current_url):
        if (self.attempted or operation.epoch != self.epoch
                or self.pending.get(operation.source) != operation
                or operation.source_url != str(current_url)):
            return ""
        self.attempted = True
        self.pending.clear()
        return operation.target_url
