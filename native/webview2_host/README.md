# WebView2 Host（抖店扫码登录宿主）

原生 .NET 8 WinForms 宿主，用 Edge Chromium（WebView2）内核渲染抖店登录页，
解决 QtWebEngine 在 `--disable-gpu` + WebGL 禁用下无法生成扫码二维码的问题。
Python 侧（`ui/webview2_host_client.py` / `ui/webview2_browser.py`）经 JSON-lines
stdio 驱动它，同时它暴露 CDP 端口供消息扫描/回执对账复用。

## 构建

```bat
native\webview2_host\build.bat
```

- 需要 **.NET 8 SDK**（`dotnet` 在 PATH，或 `%USERPROFILE%\.dotnet\dotnet.exe`）。
- 产出 **自包含**（`--self-contained`）版本到 `bin\publish\WebView2Host.exe`，
  运行时不依赖目标机安装 .NET 运行时。

## 运行依赖（交付到别的机器必须满足）

1. **WebView2 Runtime**（Edge Chromium 内核）。Win10/11 大多已预装；未装时
   请安装：https://developer.microsoft.com/microsoft-edge/webview2/
   Python 侧会在启动时检测注册表并给出明确报错。
2. Python 侧已内置对宿主 exe 的查找顺序：
   `native/webview2_host/bin/publish/` → `.../bin/Release/net8.0-windows/` →
   `temp/webview2_host/...`（兜底）。也可用环境变量
   `VUTIDE_WEBVIEW2_HOST_EXE` 显式指定。

## 目录结构

```
native/webview2_host/
├── Program.cs              # WinForms 宿主 + JSON-lines stdio 协议 + CDP
├── WebView2Host.csproj     # net8.0-windows + UseWindowsForms，引用 webview2_lib
├── build.bat               # 自包含发布脚本
└── webview2_lib/           # Microsoft.Web.WebView2 SDK（1.0.2903.40）三 DLL
```

## 协议速览（与 Python 端对齐）

- host → python：`{"type":"ready",...}` / `{"type":"event","evt":"navigation",...}` / `{"type":"fatal",...}`
- python → host：`{"id":N,"cmd":"navigate|eval|screenshot|target|health|get_hwnd|get_cookies|set_cookies|shutdown"}`
