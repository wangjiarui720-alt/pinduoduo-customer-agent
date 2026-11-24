"""千牛桌面客户端托管层：进程监管 + UIA 读取 + 桥发送。

为什么单独一个模块
------------------
淘宝/天猫的客服工作台跑在千牛桌面客户端里（Qt + CEF），既不是本应用的
QtWebEngine 页面，也没有可直接注入的 reader。因此这条路线需要独立实现
「找到客户端 → 读界面 → 发消息」，再对上 fleet 既有的 adapter 语义。

2026-11-21 PoC 实测结论（千牛 9.52.00N，账号 tb277655325026，全部有日志证据）
--------------------------------------------------------------------------
1. 默认启动时 UIA 完全不可用：接待中心顶层是 Qt 自绘窗口，每个 CEF 子窗口
   只返回 1-2 个 PaneControl、没有任何文本。
2. ``--remote-debugging-port=9224`` **无效**：libcef.dll 虽然含该字符串，但
   客户端不透传命令行开关，900 秒内端口从未监听（CDP 路线不可用，勿再投入）。
3. ``--force-renderer-accessibility`` **有效**：CEF 页面完整映射为 UIA 树，
   可读到 Document/Text/Hyperlink/Group，实测拿到真实业务数据
   （「待付款 订单编号：5127443535119349206」「汐海 2026-4-24 17:28:29」）。
4. 但**只读且残缺**：全程没有 EditControl（无输入框），也没有未读徽标节点；
   接待中心 6 个 CEF 尺寸恒为 480x702 / 524x382，历史形态 524x109 的输入区
   CEF 从未被创建。
5. 本地 HTTP ``127.0.0.1:12366`` 只有 ``/qianniu/diagnostic``（返回 {"ok":true}），
   无消息类 API；客户端 Cookie 用 DPAPI 解不出（0/277、0/75），Web IM 通道不可用。

因此本模块的定位是：**把已经证实可行的那部分做扎实**（带正确启动参数托管
客户端、读取通知/订单与会话文本、桥发送封装），而**不谎报能力**——
``HOSTED_AUTO_REPLY_PLATFORMS`` 保持为空，直到读取（未读/消息流）与发送
在同一次真机验证中同时成立，才会解除「待开发」角标。
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# --------------------------------------------------------------------------
# 平台与能力声明
# --------------------------------------------------------------------------
# 走千牛托管的平台（天猫复用淘宝同一客户端）。
HOSTED_PLATFORMS = frozenset({"taobao", "tmall"})

# 已接入自动回复的托管平台。
# 保持为空是**刻意的**：PoC 证明当前只能读到通知/订单与会话文本，读不到未读
# 数与完整消息流，也没有输入框。按计划「reader 未完成前不注册，防假可用」，
# 这里不声明能力，添加店铺面板会如实显示为待开发。
HOSTED_AUTO_REPLY_PLATFORMS: tuple[str, ...] = ()

# 必须带上的启动参数：只有它能让 CEF 把页面内容暴露给 UIA。
LAUNCH_FLAGS = ("--force-renderer-accessibility",)

# 已知可用的客户端版本目录（阿里会静默升级，版本不在表内时只告警不阻断）。
KNOWN_VERSIONS = frozenset({"9.52.00N", "9.97.81N"})

DEFAULT_ROOTS = (
    Path(r"G:\客服软件\apps\qianniu"),
    Path(r"C:\Program Files (x86)\AliWorkbench"),
    Path(r"C:\Program Files\AliWorkbench"),
)

# 接待中心窗口标题形如 "tb277655325026-接待中心"。
RECEPTION_TITLE_HINTS = ("接待中心",)
NOTICE_TITLE_HINTS = ("消息通知", "消息提醒")

_ENV_HOME = "VUTIDE_QIANNIU_HOME"
_EXE_NAME = "AliWorkbench.exe"


# --------------------------------------------------------------------------
# 安装发现
# --------------------------------------------------------------------------
def discover_root(explicit: str | os.PathLike | None = None) -> Path | None:
    """定位千牛安装根目录。

    优先级：显式参数 > 环境变量 > 默认路径。返回包含 AliWorkbench.exe 的目录。
    """
    # 显式指定即视为权威：路径不对就如实返回 None，绝不静默改用别的安装
    # （否则配置写错时会在用户不知情的情况下操作另一个客户端）。
    if explicit is not None:
        candidate = Path(explicit)
        try:
            return candidate if (candidate / _EXE_NAME).is_file() else None
        except OSError:
            return None

    candidates: list[Path] = []
    env = os.environ.get(_ENV_HOME)
    if env:
        candidates.append(Path(env))
    candidates.extend(DEFAULT_ROOTS)
    for candidate in candidates:
        try:
            if (candidate / _EXE_NAME).is_file():
                return candidate
        except OSError:
            continue
    return None


def installed_versions(root: Path) -> tuple[str, ...]:
    """列出根目录下的版本子目录（形如 9.52.00N）。"""
    try:
        names = [item.name for item in root.iterdir() if item.is_dir()]
    except OSError:
        return ()
    return tuple(sorted(name for name in names
                        if name[:1].isdigit() and any(ch.isdigit() for ch in name)))


def executable_sha256(exe: Path) -> str:
    """计算客户端可执行文件指纹（用于检测阿里静默升级后行为漂移）。"""
    digest = hashlib.sha256()
    with exe.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------
# 进程发现（不依赖 psutil）
# --------------------------------------------------------------------------
def _pid_image_name(pid: int) -> str:
    """取进程映像文件名；失败返回空串。"""
    import ctypes.wintypes as wt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process_query_limited = 0x1000
    handle = kernel32.OpenProcess(process_query_limited, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return Path(buf.value).name
    finally:
        kernel32.CloseHandle(handle)


def running_pids(exe_name: str = _EXE_NAME) -> tuple[int, ...]:
    """枚举所有同名进程的 PID（千牛主进程 + --bc 代理子进程都会命中）。"""
    pids: list[int] = []
    for pid in _all_pids():
        if _pid_image_name(pid).lower() == exe_name.lower():
            pids.append(pid)
    return tuple(sorted(pids))


def _all_pids() -> Iterable[int]:
    import ctypes.wintypes as wt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    th32cs_snappROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260),
        ]

    snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snappROCESS, 0)
    if snapshot in (0, -1):
        return ()
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    result: list[int] = []
    try:
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            result.append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return tuple(result)


# --------------------------------------------------------------------------
# 窗口枚举
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class HostWindow:
    hwnd: int
    pid: int
    title: str
    size: tuple[int, int]
    visible: bool


def windows_for(pids: Iterable[int]) -> tuple[HostWindow, ...]:
    """枚举指定进程的顶层窗口（有标题的才算）。"""
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    wanted = set(int(pid) for pid in pids)
    found: list[HostWindow] = []
    proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def on_window(hwnd, _lparam):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in wanted:
            return True
        buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, buf, 512)
        title = buf.value
        if not title:
            return True
        rect = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append(HostWindow(
            hwnd=int(hwnd), pid=int(pid.value), title=title,
            size=(rect.right - rect.left, rect.bottom - rect.top),
            visible=bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(proc(on_window), 0)
    return tuple(found)


def find_window(windows: Iterable[HostWindow], hints: Iterable[str]) -> HostWindow | None:
    """按标题关键词挑窗口；多个命中时取面积最大的（排除 176x199 之类占位窗）。"""
    hints = tuple(hints)
    hits = [win for win in windows if any(h in win.title for h in hints)]
    if not hits:
        return None
    return max(hits, key=lambda win: win.size[0] * win.size[1])


# --------------------------------------------------------------------------
# UIA 读取
# --------------------------------------------------------------------------
@dataclass
class UiSnapshot:
    """一次读取的结果（字段缺失一律如实为空，不猜）。"""

    window_title: str = ""
    cef_count: int = 0
    texts: list[str] = field(default_factory=list)
    edit_controls: int = 0
    list_items: int = 0
    diagnostics: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "window_title": self.window_title,
            "cef_count": self.cef_count,
            "texts": list(self.texts),
            "edit_controls": self.edit_controls,
            "list_items": self.list_items,
            "diagnostics": list(self.diagnostics),
        }


def _cef_children(hwnd: int) -> list[int]:
    """取窗口下的 CefBrowserWindow / Chrome_WidgetWin_0 句柄。"""
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    out: list[int] = []

    def class_of(handle: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(handle, buf, 256)
        return buf.value

    stack = [hwnd]
    guard = 0
    while stack and guard < 4000:
        guard += 1
        current = stack.pop()
        child = user32.GetWindow(current, 5)  # GW_CHILD
        while child:
            name = class_of(child)
            if name in ("CefBrowserWindow", "Chrome_WidgetWin_0"):
                out.append(int(child))
            stack.append(int(child))
            child = user32.GetWindow(child, 2)  # GW_HWNDNEXT
    return out


def read_window(hwnd: int, *, max_nodes: int = 600) -> UiSnapshot:
    """用 UIA 读取一个窗口的 CEF 内容。

    只有在客户端带 ``--force-renderer-accessibility`` 启动时才有内容；
    否则 CEF 只暴露空 Pane，本函数会如实返回 edit_controls=0 并给出诊断。
    """
    snapshot = UiSnapshot()
    try:
        import uiautomation as auto
    except Exception as error:  # pragma: no cover - 环境缺失
        snapshot.diagnostics.append("QIANNIU_UIA_UNAVAILABLE:%s" % type(error).__name__)
        return snapshot

    auto.SetGlobalSearchTimeout(1.5)
    cefs = _cef_children(hwnd)
    snapshot.cef_count = len(cefs)
    if not cefs:
        snapshot.diagnostics.append("QIANNIU_NO_CEF")
        return snapshot

    budget = max_nodes
    for cef in cefs:
        try:
            root = auto.ControlFromHandle(cef)
        except Exception:
            root = None
        if root is None:
            continue
        queue = [(root, 0)]
        while queue and budget > 0:
            node, level = queue.pop(0)
            if level > 11:
                continue
            budget -= 1
            try:
                role = node.ControlTypeName
                name = (node.Name or "").strip()
            except Exception:
                continue
            if role == "EditControl":
                snapshot.edit_controls += 1
            elif role == "ListItemControl":
                snapshot.list_items += 1
            if name and role in ("TextControl", "GroupControl"):
                snapshot.texts.append(name)
            try:
                children = node.GetChildren()
            except Exception:
                children = []
            for child in children:
                queue.append((child, level + 1))

    if snapshot.edit_controls == 0:
        # 这是 PoC 的核心结论，必须显式暴露给上层，不能静默当成「能发」。
        snapshot.diagnostics.append("QIANNIU_INPUT_NOT_EXPOSED")
    if not snapshot.texts:
        snapshot.diagnostics.append("QIANNIU_NO_TEXT")
    return snapshot


def observe(exe_root: str | os.PathLike | None = None) -> dict[str, Any]:
    """托管前的一次体检：安装、版本、进程、窗口、可读性。"""
    root = discover_root(exe_root)
    result: dict[str, Any] = {
        "installed": root is not None,
        "root": str(root) if root else "",
        "versions": [],
        "version_known": False,
        "pids": [],
        "running": False,
        "reception_window": None,
        "notice_window": None,
        "snapshot": None,
        "diagnostics": [],
    }
    if root is None:
        result["diagnostics"].append("QIANNIU_NOT_INSTALLED")
        return result

    versions = installed_versions(root)
    result["versions"] = list(versions)
    result["version_known"] = any(version in KNOWN_VERSIONS for version in versions)
    if not result["version_known"]:
        result["diagnostics"].append("QIANNIU_VERSION_UNKNOWN")

    pids = running_pids()
    result["pids"] = list(pids)
    result["running"] = bool(pids)
    if not pids:
        result["diagnostics"].append("QIANNIU_NOT_RUNNING")
        return result

    wins = windows_for(pids)
    reception = find_window(wins, RECEPTION_TITLE_HINTS)
    notice = find_window(wins, NOTICE_TITLE_HINTS)
    result["reception_window"] = (reception.title, *reception.size) if reception else None
    result["notice_window"] = (notice.title, *notice.size) if notice else None
    if reception is None:
        result["diagnostics"].append("QIANNIU_RECEPTION_CLOSED")
        return result

    snapshot = read_window(reception.hwnd)
    result["snapshot"] = snapshot.as_dict()
    result["diagnostics"].extend(snapshot.diagnostics)
    return result


# --------------------------------------------------------------------------
# 启动托管
# --------------------------------------------------------------------------
def launch(root: Path, *, extra_flags: Iterable[str] = (), wait: float = 0.0) -> dict[str, Any]:
    """带可访问性参数启动千牛（已运行则直接返回现状，不重复拉起）。"""
    exe = root / _EXE_NAME
    if not exe.is_file():
        return {"started": False, "reason": "QIANNIU_EXE_MISSING"}
    existing = running_pids()
    if existing:
        return {"started": True, "reason": "ALREADY_RUNNING", "pids": list(existing)}

    flags = list(LAUNCH_FLAGS) + [flag for flag in extra_flags if flag not in LAUNCH_FLAGS]
    try:
        creation = 0
        if sys.platform == "win32":
            creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(exe), *flags], cwd=str(root),
                         creationflags=creation, close_fds=True)
    except Exception as error:
        return {"started": False, "reason": "QIANNIU_LAUNCH_FAILED:%s" % type(error).__name__}
    if wait > 0:
        time.sleep(wait)
    return {"started": True, "reason": "LAUNCHED", "flags": flags}


# --------------------------------------------------------------------------
# 桥发送（qn-client-send 按路径引用，不复制进仓库）
# --------------------------------------------------------------------------
# 2026-11-23 依据 docs/parity/ONEDESK_QN_CLIENT_SEND_INTEL_20261120.md 修正：
# 真实 CLI 协议是 ``<command> <pid> <identity> <threadId> [version]`` +
# stdin payload 字节流（v2=0x10c2=4290B），而非任意 --buyer/--text 参数。
# payload 由 OneDesk 混淆主程序（OneDesk AI.dll，ConfuserEx）构造，其序列化
# 格式与 identity 哈希算法（sub_140015410）尚未逆向；在两者落地前这里
# **fail-closed**：绝不以未验证的方式调用桥，也绝不谎报发送成功。
BRIDGE_ENV = "VUTIDE_QIANNIU_SEND_BRIDGE"

PAYLOAD_LENGTH_V2 = 0x10C2  # 4290B（--send-v2 / --prepare-v2）
PAYLOAD_LENGTH_V1 = 0x10A1  # 4257B（--send / --prepare）
SUPPORTED_COMMANDS = frozenset({
    "--send", "--send-v2", "--prepare", "--prepare-v2", "--state", "--inspect-v2"})


def bridge_path(explicit: str | os.PathLike | None = None) -> Path | None:
    """定位 OneDesk 的 qn-client-send 桥（第三方二进制，仅按路径引用）。"""
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(Path(explicit))
    env = os.environ.get(BRIDGE_ENV)
    if env:
        candidates.append(Path(env))
    for root in DEFAULT_ROOTS:
        candidates.append(root / "qn-client-send.exe")
        candidates.append(root.parent / "native" / "qianniu" / "qn-client-send.exe")
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def compute_process_identity(pid: int) -> int | None:
    """计算桥要求的 identity（原版 sub_140015410 算法，2026-11-24 逆向破解）。

    算法（qn-client-send.exe sub_140015410，IDA 反编译确认）：
    ``GetProcessTimes(handle, ...)" 的 CreationTime FILETIME（64 位小端整数）；
    GetProcessTimes 失败时返回 0。identity 本质是进程创建时间的
    FILETIME——每次进程重启都会变化，与防注入校验链一致。
    """
    import ctypes.wintypes as wt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        creation = wt.FILETIME()
        exit_time = wt.FILETIME()
        kernel_time = wt.FILETIME()
        user_time = wt.FILETIME()
        ok = kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation), ctypes.byref(exit_time),
            ctypes.byref(kernel_time), ctypes.byref(user_time),
        )
        if not ok:
            return None
        # FILETIME → 64 位小端整数（与原版 mov rax,[low] | shl 0x20 拼装等价）
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def find_bridge_target() -> dict[str, Any]:
    """自研进程枚举（intel §5：OneDesk 侧枚举逻辑需自行实现）。

    返回 ``{"pid", "thread_id", "identity", "missing": [...]}``：
    pid/thread_id 由窗口枚举得到；identity 按原版算法自算
    （GetProcessTimes CreationTime FILETIME，见 compute_process_identity）。
    算法不可用时 identity 为 None（发送 fail-closed 兜底不变）。
    """
    missing: list[str] = []
    pids = [pid for pid in running_pids()
            if find_window(windows_for([pid]), RECEPTION_TITLE_HINTS)]
    if not pids:
        missing.append("QIANNIU_RECEPTION_WINDOW")
        return {"pid": None, "thread_id": None, "identity": None, "missing": missing}
    pid = pids[0]
    window = find_window(windows_for([pid]), RECEPTION_TITLE_HINTS)
    import ctypes.wintypes as wt
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    thread_id = int(user32.GetWindowThreadProcessId(window.hwnd, None))
    if thread_id <= 0:
        missing.append("QIANNIU_UI_THREAD_UNRESOLVED")
    identity = compute_process_identity(pid) if thread_id > 0 else None
    if identity is None:
        missing.append("QIANNIU_IDENTITY_UNRESOLVED")
    return {"pid": pid, "thread_id": thread_id, "identity": identity,
            "missing": missing}


def send_via_bridge(buyer: str, text: str, *, exe: str | os.PathLike | None = None,
                    timeout: float = 20.0) -> dict[str, Any]:
    """通过桥发送一条消息（真实 CLI 协议，fail-closed）。

    返回 ``verified`` 只有一种情况为真：桥进程 0 退出且 stdout 回执 ok=true。
    identity/payload 算法未逆向，因此当前实现恒以
    ``QIANNIU_PAYLOAD_UNAVAILABLE`` 拒发——发送未经确认就报成功，比报错更危险。
    解除条件：逆向 payload 序列化格式与 identity 算法，并经千牛真机验证。
    """
    if not isinstance(buyer, str) or not buyer.strip():
        return {"sent": False, "reason": "BUYER_UNVERIFIED"}
    if not isinstance(text, str) or not text.strip():
        return {"sent": False, "reason": "TEXT_UNVERIFIED"}
    path = bridge_path(exe)
    if path is None:
        return {"sent": False, "reason": "QIANNIU_BRIDGE_MISSING"}
    target = find_bridge_target()
    if target["pid"] is None or not target["thread_id"]:
        return {"sent": False, "reason": "QIANNIU_TARGET_UNRESOLVED",
                "target": target}
    # identity 缺失（进程创建时间不可得）：防注入校验链无法通过，fail-closed。
    if not target["identity"]:
        return {"sent": False, "verified": False,
                "reason": "QIANNIU_IDENTITY_UNRESOLVED",
                "target": {"pid": target["pid"], "thread_id": target["thread_id"],
                           "identity": None, "missing": target["missing"]}}
    # payload 构造器未实现（OneDesk AI.dll 混淆未逆向），fail-closed。
    return {"sent": False, "verified": False,
            "reason": "QIANNIU_PAYLOAD_UNAVAILABLE",
            "target": {"pid": target["pid"], "thread_id": target["thread_id"],
                       "identity": target["identity"],
                       "missing": target["missing"]}}
