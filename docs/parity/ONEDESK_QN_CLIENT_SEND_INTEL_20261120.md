# OneDesk qn-client-send 发送桥情报（2026-11-20，静态逆向）

来源：`G:\客服软件\native\qianniu\`（OneDesk AI 安装目录，craft-anything 静态逆向）。
对象是**桌面千牛客户端（AliWorkbench.exe）发送桥**，与既有 `core/reception_qianniu.py`
（网页版千牛 `imsdk.invoke` 只读探测）是两条不同链路。

## 1. 文件结构

| 文件 | 大小 | 类型 | SHA256（manifest 指纹） |
|---|---|---|---|
| `qn-client-send.exe` | 300,544 B | 原生 x64 PE（C++，stripped，1144 函数） | `6948764F805C8481E24D8AC99A4503D8E108CE325333727825897379B8087342` |
| `qn-client-send.dll` | 217,600 B | 原生 x64 PE（QnUiProbe 探针） | `E5F48C752BFF94082DAA7F1E7EA94EC65BCB0CD8C3DD9C346E8BCB831FC78247` |
| `manifest.json` | — | 版本/指纹锁 | — |

`manifest.json`：`schema:1`、`supportedVersions:["9.52.00N","9.97.81N"]`、
`exactVendorFingerprintRequired:true`（强校验 SHA256）。

## 2. CLI 调用协议

```
qn-client-send.exe <command> <pid> <identity> <threadId> [version]
   stdin  ← payload 字节流（v2=0x10c2=4290B / 非v2=0x10a1=4257B）
   stdout → JSON 诊断行（{"stage":"...","bytes":...,"expected":...,"eof":...,...}）
```

- `<command>`（argv[1]，字符串比对分派）：
  - 主发送：`--send`、`--send-v2`、`--prepare`、`--prepare-v2`
  - 状态/巡检：`--state`、`--inspect-v2`
  - 图片：`--image-v2`、`--send-image`
  - 952 系列（千牛 9.52 专用）：`--prepare-send-952`、`--send-state-952`、`--send-self-test-952`、`--inspect-952`、`--lease-952`
  - self-test 系列：`--self-test`、`--describe-self-test`、`--lease-self-test`、`--policy-self-test`、`--confirmed-test-instance`、`--confirmed-self-test-recipient`
- `<pid>`（argv[2]，十进制整数）：千牛主进程 `AliWorkbench.exe` 的 PID
- `<identity>`（argv[3]，整数）：目标进程身份，等于 `sub_140015410(进程句柄)` 返回值（防注入）
- `<threadId>`（argv[4]，整数）：千牛 UI 线程 ID（`SetWindowsHookExW` 注入目标）
- `[version]`（argv[5]，可选）：缺省锁 `9.52.00N`，`argc==6` 时用 argv[5]

参数精确顺序为高置信（`main`=`sub_140006680` 中 argv[3] 与 `sub_140015410` 比对、
argv[2] 用于 `OpenProcess`、argv[4] 传入核心发送函数 `sub_140001710`），实机联调前不锁定。

## 3. 身份校验链（防注入，全绿才发）

1. `OpenProcess(pid)` + `OpenThread(threadId)`
2. `sub_140015410(进程) == identity`（进程身份比对）
3. `GetProcessIdOfThread(线程) == pid`（线程归属校验）
4. `QueryFullProcessImageNameW` → 路径 basename == `AliWorkbench.exe`
5. `LoadLibraryExW(qn-client-send.dll)` + `GetProcAddress` 导出
   `QnUiProbeHook` / `QnUiProbeProtocol` / `QnUiProbeBuildIdentity`
6. `QnUiProbeProtocol() == 0x514e4332`（魔数 "QNC2"）
7. `QnUiProbeBuildIdentity` 校验 transport 标识 `"QnClientSender-operator-transport-v2-20261104"`

## 4. IPC 机制（DLL 注入 + 命名共享内存 + 事件 + 窗口消息）

- `SetWindowsHookExW(WH_GETMESSAGE=3, QnUiProbeHook, qn-client-send.dll, threadId)` 注入千牛 UI 线程
- `RegisterWindowMessageW("OneDesk.QnClientSender.2")` + `PostThreadMessageW` 通知
- 命名共享内存 `CreateFileMappingW`（0x1168=4456B，`MapViewOfFile` 映射）+ 命名事件 `done`/`sent`
- 对象名含 `BCryptGenRandom` 16 字节 nonce：`Local\OneDesk.QnUiProbe.fixture.<nonce>`

共享内存头（offset）：`0x00` 魔数 `0x514e4332`、`0x04` 版本 4、`0x08` 大小 `0x1168`、
`0x0c` 操作码（1–6）、`0x10/0x18` nonce、`0x20/0x24/0x28` 双方 PID/threadId、
`0x2c` 标志、`0x30/0x38` 身份、`0x40` 超时（+4s）、`0x58` payload、`0x7c` payload 长度、
`0xc0/0xe1/0x161` 三个字符串字段。

## 5. 复用策略（路径引用，不复制）

**结论：只做「参考答案级复用」，不复制二进制进仓库。**

1. **不复制**：`qn-client-send.exe`/`.dll` 是 OneDesk 第三方原生二进制（版权风险），
   且内部依赖注入 + 共享内存强耦合其自有的 DLL 探针，独立抽取无收益。
2. **路径引用**：默认定位已安装路径 `G:\客服软件\native\qianniu\qn-client-send.exe`，
   `qn-client-send.dll` 必须与其同目录（`LoadLibraryExW` 同目录加载）。
3. **配置注入**：路径、`supportedVersions` 版本锁、`exactVendorFingerprintRequired`
   SHA256 指纹三项经配置注入，不硬编码（指纹取自 `manifest.json`）。
4. **运行时前置**（未逆向、需自研/实机）：定位千牛 `AliWorkbench.exe` 并提取
   `pid`/`threadId`/`identity` 三项是 OneDesk .NET 侧的枚举逻辑，不在本 exe 内；
   若未来做桌面千牛客户端发送，此桥可作调用协议的 1:1 参考，但进程枚举须自行实现。
5. **不逆向其加密 JS**：本次仅逆向原生 PE 的调用接口，未触碰 OneDesk 加密脚本载荷。

## 6. 采纳清单

| 项 | 动作 | 状态 |
|---|---|---|
| qn-client-send 调用协议 | 已逆向记录（CLI + 防注入链 + 共享内存结构） | 完成 |
| 二进制复制进仓库 | 不复制，路径引用 + 指纹/版本锁 | 关闭 |
| 调用方定位（2026-11-23 补） | OneDesk 主程序为 .NET（`OneDesk AI.dll` 42MB，ConfuserEx 混淆）；DLL 内证实含 `qn-client-send.exe/.dll`、`identityCreationRetries` 等字符串（UTF-8），payload 构造与 identity（sub_140015410）算法在混淆体内，未逆向 | 挂起（深逆向） |
| 桥发送实现（2026-11-23） | `core/reception_qianniu_host.py`：按真实 CLI 协议重写（`--send-v2 <pid> <identity> <threadId> [version]` + stdin 4290B payload），自研进程枚举 `find_bridge_target()`（pid/线程 id 已通，identity 恒 None）；payload 未逆向前 **fail-closed**（`QIANNIU_PAYLOAD_UNAVAILABLE`，绝不谎报成功），测试 20 项锁定 | 完成（fail-closed 形态） |
| 网页版千牛 profile（2026-11-23） | `reception_dom.DEFAULT_PROFILES["taobao"/"tmall"]` 只读识别条目（同小红书口径）：聊天页=客户端内嵌 H5 market.m.taobao.com/app/crs-qn/Intelligent-customer-service/index.html；无网页登录档案未做 DOM 测量，不声明发送选择器 | 完成（待真机测量升级） |
| 网页版千牛（现有 `reception_qianniu.py`） | 与本次链路无关，保持不变 | 关闭 |

**解除 fail-closed 的两个前置**（缺一不发）：
1. 逆向 `OneDesk AI.dll`（ILSpy + 反混淆）中 payload 4290B 序列化格式与 `sub_140015410` identity 哈希；
2. 千牛 9.52.00N 真机端到端验证（桥 0 退出 + 回执 ok=true 才算成功）。
