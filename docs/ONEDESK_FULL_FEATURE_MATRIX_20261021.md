# OneDesk 全功能、视觉与多多智能客服对齐矩阵

## 当前验收口径（2026-12-14）

本文件正文保留各阶段的历史结果。当前代码、实机记录和未完成项见 [OneDesk 客服功能与界面对齐验收](ONEDESK_1TO1_ACCEPTANCE.md) 与 [功能差异矩阵](parity/FEATURE_PARITY_MATRIX.md)。

| 验收项 | 当前可核查结果 | 仍待核实 |
| --- | --- | --- |
| 默认及最小窗口 | Vutide 默认 1480×768，最小 880×600 逻辑像素，受屏幕可用尺寸约束。Windows 原生和 150% 离屏预览已验证最小窗口。 | 正式窗口逐页截图及参考软件对应页面的视觉对照。历史正文中的 960×600 对应当时版本。 |
| 通用设置与 AI 配置 | 已通过整窗预览核对 9 个通用设置入口和 15 个 AI 配置入口。AI 配置还在 780×600 测试窗口验证了紧凑导航。 | 页面打开与控件布局已有证据，真实店铺动作仍按各自业务结果验收。 |
| 多店接待 | 曾在同一营业进程确认十店全部监听，后续观察到账号核验超时和就绪数波动。 | 长时恢复、待回复处理及抖音和拼多多分别取得新进线的发送回执。 |
| 模型和商业入口 | 保留现有 DeepSeek 和 JEV 接线，现有主模型最近一次复测返回 HTTP 402。算力和订单页仅完成导航、显示验证。 | 服务商计费恢复后的实际生成和送达；订阅改造按约定后置。 |

## 窗口与界面元素对齐（2026-10-23，本轮 UI）

REA 从当前 OneDesk bcbf 构建的 MainWindow BAML 读出默认 **1480×768 DIP**、最小 **960×600 DIP**、标题承载区 **75 DIP** 和居中配置。多多 Main 已采用这些尺寸，屏幕不足时自动缩小至可用区域；v40 起移除调试启动器的强制最大化。证据在 `temp/onedesk-rea/window-size-audit-20261023/`，只解析资源，没有运行第三方 DLL。

接待页移除三排额外顶栏，真实平台页面紧接主标题栏；店铺栏默认 276，搜索、添加和收起按钮同排，自动接待及 AI 生成开关直接可见。登录、聊天、刷新、缩放和诊断集中到“店铺工具”，原有 15 个功能页保留。JVE 辅助、草稿、原 page/profile、店铺选择及业务信号继续复用。

实际 v40 发现外层宽 1203、内部工作区宽 1280，root/body 未反映内部横向溢出。现只沿唯一、可见、非浮层的整视口容器链最多 8 层读取自身宽度，避免把商品卡片或消息内容当整页。没有新增计时器、发送逻辑或放宽原回调守卫。v41 已复用原登录，真实窗口 **1480×768**、平台区域 **1203×693**，自动适宽 **0.93984375**；截图右栏及输入区完整，客户端保留打开，自动接待仍为启动 Off。原数据库、DeepSeek 和 JVE 链未改，本轮未调用模型或发送消息。

验证为三次不重叠运行：Main/工厂/wiring **25/25（6.567 秒）**、Native **34/34（4.813 秒）**、缩放及真实 Node DOM fixture **21/21（1.438 秒）**，合计覆盖 **5 模块 80 项**，不是全库回归，不与旧阶段累计。最小 Native 960×525 下默认、JVE 展开和工具菜单均可操作。唯一修复确认轮的真实 Qt/WebEngine 本地合成页面在 1480×768、1280×720、960×600 全部显示订单区右边界；退出时临时 profile 清理出现 WinError145，进程退出 1，不写成干净退出。首轮临时清理 WinError32、初次测试模块名拼错导致的 import error 也保留。v40 正常关闭命令的进程退出码为 0，但退出期间记录 COM 0x8001010d，不宣称无原生异常。

最新 UI 现场证据：`reception-semantics-live-20261022/cdp-workbench-v41-ui-acceptance.json` 与 `cdp-workbench-v41-layout.png`；本地确认预览见 `ui-reference-size-20261023-fit-confirmation/`。本节只验收本轮外壳、窗口与适宽，不扩大此前单条抖音送达为全平台、连续跨客或全部 OneDesk 功能已完成。以下保留以前阶段的当时记录，当前 UI 状态以本节为准。

v39 最新实际观察：窗口运行至 **962.063 秒**，原按钮启用后的 runtime 仍为 RUNNING/ready，账号及来源核验通过；累计 **190 帧解码、0 解码故障、0 活动连接退休记录**。本轮合格客户候选、模型生成、官方送达及不明提交均为 0；它验证该时段监听持续运行，不是连续客户回复或全平台验收。证据 `cdp-workbench-v39-final-running-observation.json`，SHA256 `3e2187d76eefda466d95df87e623bfd04a84a8211d5aa9c9ec20b6f1fe587039`。单次空态只读核验时页面已有选中客户和输入框，结果为 NOT_APPLICABLE，未取得空态资格，未据此改动选客守卫。客户端保持运行。

## 外壳对齐与持续接待状态（2026-10-23）

已把接待页重复的 Main 全局侧栏收起，原有 15 个功能入口统一保留在顶栏“更多功能”，管理页恢复原侧栏。真实 Fluent 布局在 1280、1484 两种宽度均回收 120 像素；未更改原平台 page/profile、店铺栏、JVE、适宽、草稿或接待链。Main navigation **7/7（7.803 秒）** 通过，日志 `shell-navigation-20261023/main-navigation-targeted.log`。原本地 HTML 预览首轮退出 0；1484 首帧截图晚于几何，唯一确认轮已呈现完整右边界，但清理临时 WebEngine profile 时出现 WinError32 并退出 1，保留日志，不将确认轮称为干净退出。预览没有连接账号或调用平台、模型、发送。

v38 通过原按钮开启，账号、Network ACK、基线及 RUNNING 曾全部通过；随后 **27 帧全部解码、0 解码故障、0 单帧过期、0 合格候选、0 模型、0 发送**，仍因归属证明变化暂停为 `SOURCE_NOT_READY`。证据 `cdp-workbench-v38-auto-paused-before-ui.json`，SHA256 `a8e6cf63229bbc70a76b445de5e8c0619e93afe40d1aaeb29c9074855c02951a`。后来 observer 恢复连接和账号不能反推退役瞬间同 lease，也未触发自动恢复。未证明具体是哪一归属条件改变，不把账号周期检查 pending 本身定为根因；v38 已正常关闭退出 0。

现为原归属判断添加固定分支诊断，在原判断处冻结 scope/lease/既有归属差异，未取证字段为 null；保留 `last_active_retire` 防止后来的 READY 覆盖首个活动运行失效。原短路调用与 IO/时钟次数、严格停止规则及六参数 MRO 回调保留；没有放宽身份/来源或增加自动重启。bootstrap/controller/CDP transport/binary transport/factory **5 模块 67/67（23.867 秒）** 通过，日志 `reception-semantics-live-20261022/ownership-diagnostics-targeted.log`。与独立 Main 7 项为两次不重叠运行，合计覆盖 **6 模块 74 项**，不是全库回归，不与前一阶段 157、146、131 相加。v39 现场观察待进行，本轮没有新增真实送达。

本机 OneDesk DLL 已变为 SHA256 `bcbf73ea826136d5e527502f270b47e968daa40ea4c43b3bb7c4804a072ae3d7`。新版独立 metadata/CIL 恢复见 `temp/onedesk-rea/first-customer-focus-bcbf-20261023/README.md`，没有执行 DLL；构造绑定 Prepare `00939`、CheckInput `0093b`，Prepare state machine `009e2`、输入检查 `01967`。其入口没有先要求当前客户/输入框；SDK 目标探测失败后有 DOM 准备回退。旧构建的逐字脚本不冒充新版字面量。当前平台已实采 SDK 仍要求目标被选中，不能仅替换 ID 实现后台直发；严格空工作区选客、跨客持续性、其他平台和其余全功能视觉仍待逐项对齐。现有证据未证明启动时有历史未回复预热，不补发旧测试咨询。

以下保留前一阶段的修复与验收记录，均按各自构建、源码和现场范围解释。

## 当前状态：v37 单帧过期修复与稳定入口（2026-10-23）

按用户决定，先对齐已恢复的 OneDesk 接收、排队、选客和发送行为，保留原数据库、DeepSeek 与 JVE，先跑通完整流程，再优化；订阅商业功能最后处理。

v37 的指定咨询未进入 AI。解码器已读到 3356 字节 stdout 和换行，但旧顺序先执行 tick，以 active 已达 8 秒判定 `FRAME_EXPIRED`，终止 Node 并使 source 永久失败、全店 `SOURCE_NOT_READY`。这不能证明 Node 计算超过 8 秒；观测到的 GUI 最大间隔 12.35 秒也不能单独确定根因。该轮发送为 0，窗口已正常退出 0。脱敏证据 `temp/onedesk-rea/reception-semantics-live-20261022/cdp-workbench-v37-source-not-ready-after-specific-question.json`，SHA256 `526c6cef0924a18d02b18f03c8029d893817680f1c0cda40e742701d92ca318b`。

四文件 TTL 逻辑修复已完成：完整且协议有效的过期结果先消费、再丢弃单项并释放 source，后续 fresh 项继续；held、queued、join 阶段过期也逐项释放，回调按 exact item/token 隔离。**8 秒不延长**，malformed、scope 失效及没有完整结果的 active 过期仍停止；不补发历史、不降低 JVE 或发送资格。父接口恢复前的历史专项 **66/66（13.585 秒）** 通过，日志 `reception-semantics-live-20261022/binary-expiry-consume-drop-targeted.log`，SHA256 `466d697da3f15b0149952d2be33a19c5e1b5b7009e00249a9184c908d466a61c`；这 66 项不与最终 134 项相加。

稳定入口 `scripts/run_integrated_reception.py` 已接原 MainWindow 的 V5 工厂；`app.py` 仅透传工厂，`core/application_instance.py` 提供 import app/Qt 前的共享单实例门禁，loopback 配置在 Qt 前完成。`start_local.ps1` 与 `start_local.bat` 均指向此入口，`preload_transport=False`，仍使用原 DB/profile、启动 Off、原 UI 显式启用；直接调用 app.py 的默认工厂保持不变。入口独立 **4 模块 23/23（0.663 秒，无 Qt）** 通过，日志 `reception-semantics-live-20261022/integrated-entry-final-targeted.log`。5 模块、68 项组合首轮出现 5 个 errors：source 新 7 参 `_received` 回调先命中 manager 的 6 参接口，属真实产品 MRO 继承接口回归。现已恢复原 6 参接口，exact ctx/token 匹配后再读取绑定的 `ctx.binary_request_item`，父级 stop/cleanup 不绕过；失败日志 `reception-semantics-live-20261022/binary-expiry-integration-targeted.log` 保留。修后根串行运行 **7 个 Qt 模块 134/134（15.117 秒）** 通过，覆盖 decoder、source、factory、binary transport、CDP transport、runtime、store production，无客户端并行；日志 `reception-semantics-live-20261022/binary-expiry-final-targeted.log`，SHA256 `be601294fed9409621b366e2d922f5a42c624e02c91ae8690b163c296ec8c5ee`。与入口 23 项是两次不重叠的独立运行，合计 **157 项覆盖 11 模块**，不是全库统一回归，不与旧 66/146/131 项累加。v38 实际观察待做，本轮新增真实送达为 0。v34 单条真实 DeepSeek→JVE→官方送达且买家确认的历史证据仍成立，不扩大为持续跨客或重启恢复验收。

| 真实待做项 | 当前边界／生产入口 |
|---|---|
| 稳定启动后的连续接待 | V5 稳定入口已落；TTL 修复后的 v38 实际运行、跨客和重启恢复待验，入口为 integrated launcher、decoder/source/runtime。 |
| 空工作区首次选客 | focus 仍要求既有当前会话及可验证空输入区；`core/reception_douyin_focus.js` 不把缺输入框当空。 |
| OneDesk 对应操作与 UI | 接待、规则、AI 配置、原库知识和聊天学习已有；统一学习任务、质检、业务兜底及实际转接仍未完整对齐。 |
| 商品与富媒体自动链 | 商品限定需要真实 goods_id；自动图文/OCR→发送尚无完整平台闭环，入口为策略、reply engine 与平台发送适配。 |
| 平台覆盖 | 当前 V5 为抖音文本；PDD native 自动适配及其他平台接收、发送和确认仍待接通。 |

## 历史阶段记录

以下保留 v36 及更早阶段的当时结论；当前状态以上节为准。

v36 的第二条指定测试问候已真实形成 **1 个候选、1 次当前 MST 关联**，focus 核验通过且无 focus 失败（idle 检查 4 次、fresh 检查 6 次），随后完成 1 次原 DeepSeek 最终主路由生成和 1 次 JVE 放行：auto=0.93、refund_risk=0.02、gate=ok，原 0.70 门槛、无 override。但官方发送与不明发送仍均为 0，随后出现 ERROR 和 `CONTROLLER_PAUSED`，不能将模型与门禁通过写成已送达。暂停后的只读核对确认第二条测试问候及最新入站匹配，且问候之后已有店铺侧出站；身份、账号与位置核验完整，本软件没有因此补发。证据 `v36-focus-ai-jve-no-send-acceptance.json`、`cdp-workbench-v36-after-new-message-before-send-stopped.json`、`owned-greeting-cache-v36f-result.json`。

原始帧对照的 180 秒观察在第二条实际测试消息之前已经结束，未捕获该消息的 raw，不能说这次采集证明了漏接；第二次 collector 又因生成 in-flight／暂停的初始 ready 守卫而拒绝，没有产生输出。对实际方法的纯离线 AST/fake 复现发现一条取消竞态：已取消票据仍保留 pending，旧回调进入基类动态 snapshot 后可导致 ERROR 并暂停全店；这提供了可修复的具体路径，但仅凭最后 core code 仍不能认定就是 v36 当次 ERROR 的唯一根因。正式修复已完成：draining 期间停止额外读取，取消未提交票据时撤销旧回调及候选，worker 结果按原 ticket/job 对归属；旧任务释放后，下一客户仍可生成并完成合成送达。店铺侧已回复仍取消本轮，未知提交仍不重发。最新 5 模块 102/102（15.205 秒）通过，日志 `store-draining-20261023/store-lifecycle-targeted-fixed.log`；连同未改变 UI 的独立 44/44，当前为两组 146 项、7 模块，不是全库统一回归，也不与此前 131 项相加。初次专项的一项新增 fixture 遗留了 FakeTransport 的旧 before_send FIFO 回调，已模拟其晚返回后再给新客户响应；没有为此修改产品发送资格，初次失败日志保留。不放宽 JVE、发送许可或已有店铺侧出站的抑制条件。v36 已正常退出 0，修后 v37 真实新消息仍待核验。

v36 较早阶段已通过原登录核验并进入 ACTIVE、RUNNING/BASELINE_READY，但用户第一次指定新问候后，合格候选、MST join、LLM、JVE 和发送仍全部为 0；此前 131 项离线通过不等于实时漏接已经修复。较早只读 A/B 当前缓存为 22 组、234 条、精确问候匹配 0，稍后的 reader 与当前缓存为 22 组、244 条、精确匹配 1，role=1、type=1000 以及双 security conversation、model/group conversation、shop 关系均匹配。这是不同时点的已加载状态，只证明后来可读，不能证明来源在到达时实时收到。当前 reader 可见该问候之后已有平台配置欢迎语，本软件未生成该回复。证据为 `owned-selected-marker-v36-redacted-evidence.json`、`owned-greeting-cache-v36b2-result.json` 及 `cdp-workbench-v36-after-confirmed-greeting-no-candidate.json`。REA 复核的 HTTP 分支仅用于账号，差异文本解析与 recursive fallback 尚未实现；现有证据不能将漏接归因于 HTTP、字段缺失或乱码。同一 owned page 的被动诊断已取得 Network ACK，首 180 秒自然流量未出现测试问候且无解析故障，下一条测试仍待核验。当前不宣称稳定送达已修复，也不从缓存补发；历史 v34 单条真实送达及用户收件确认保持原范围。

当前 v35 已完成布局现场查看，但新一轮自动接待在 focus READ 阶段停止：取得 1 个合格候选和 1 次当前 MST 关联，Python 回调守卫返回 false；该轮 LLM、JVE 和发送均为 0。reader 的身份及目标比较随后全部匹配，但结果是在该请求退休后晚到，按原守卫未再采纳。失败记录中的 `ACCOUNT_UNVERIFIED` 是缺少有效 proof 时的占位码，不能解释为实际账号不同；现有证据也不能确定是哪一个 deadline 或 stamp 条件失败。证据 `cdp-workbench-v35-auto-missing-focus-read.json`。

本轮定位到 100 毫秒 idle tick 重复进行全量 capture，registry 读取约 35 万次、累计约 353 秒；另观测到 4.58 秒 GUI gap，但没有与当次失败对应的时间证据，不能据此断言 focus 超时。源码已完成空闲轮询本地轻量检查、真正回调完整新鲜证明核验，以及 IO 后截止时间复核；新增固定 reason 诊断，不输出正文或身份值。原 5 秒期限、账号/页面/资料/目标/输入安全条件不放宽。界面已显示 focus 失败、生成、JVE、已确认和草稿等阶段。离线验证为两个独立组：native 与 wiring 44/44，focus/runtime 87/87（4.784 秒），合计覆盖 6 模块 131 项，不能称为一次统一全库回归；日志分别为 `focus-read-20261023/ui-status-targeted.log` 与 `focus-runtime-targeted-fixed.log`。首轮专项的新增 fixture 曾误用 `ai_enabled=False` 表示撤权，现已改为原合同的 `auto_reply_enabled=False`，没有改变生产资格，失败日志保留。修后真实新消息仍待核验，不据离线通过宣布实时接待完成。

此前 v34 的单条真实动态抖音回复、DeepSeek 最终主路由、JVE 放行、官方出站确认及用户确认收到均继续成立；v35 的布局成功也不等于本次消息生成成功。持续多条、跨客户接待、重启恢复和其他平台自动发送仍未完成验收。

本轮补充接待外壳的布局适宽：店铺栏可收起和展开，原分隔栏可拖动、JVE 区域切换保留；缩放可选“适应宽度”及 75/80/90/100/110/125%。自动适宽只读测量当前 viewport/scrollWidth，120 毫秒防抖；手动选择覆盖自动模式，页面/资料所有权和原路由接口保留，不重载页面，不改来源、模型、JVE 或发送逻辑。

验证分为两次**不重叠的独立进程**：native 布局 32/32（5.225 秒），缩放 15 项与路由 25 项共 40/40（0.032 秒）；合计覆盖 3 个模块的 72 项，不能称为一次统一 72 项运行。日志在 `layout-fit-20261023/native-layout-targeted.log` 与 `browser-zoom-routes-targeted.log`。真实 Main/native/WebEngine 外壳加载的是**本地合成 HTML**，1484×962 和 1280×800 两种尺寸的预览均完整显示订单区右侧蓝线，`order_within_viewport=true`；账户连接、平台动作、模型及发送器调用均为 0。预览为 `reception-layout-preview/reception-layout-preview.json` 及两张对应 PNG，不能代替真实飞鸽页面的视觉验收或发送证明。

本轮没有新增真实发送；此前已确认的单店、单条抖音动态回复证据继续保留。v34 已正常退出 0，后续 v35 仅延续原显式 V5 工厂与 UI 单次启用守卫、使用新的诊断输出和一次布局截图，不将本轮 UI 测试写成新增平台送达、连续跨客接待或重启恢复验收。原应用默认工厂与启动 Off 行为不变。

**单条真实动态抖音 AI 回复已通过送达验收，用户已确认“已收到新回复”。** v34 的本次新入站取得 1 个合格二进制候选、1 次当前 MST 关联、1 次真实 DeepSeek 最终主路由生成；JVE 可用并放行，intent=other、意图置信 1.0、auto=0.92、anger=0、refund_risk=0.02、gate=ok，原 0.70 门槛且没有 override。随后同一处理过程先出现 `SENT_UNVERIFIED`，再取得 `SENT/platform_confirmed` 与 1 条官方出站确认；前者是确认前的中间状态，不是另发一条，也不代表还有一条未解决发送。此次使用真实动态生成、原 JVE 和原 SDK，未使用固定候选或 QA 许可，未放宽任何来源资格。

证据为 `cdp-workbench-v34-dynamic-delivery-confirmed.json` 与 `real-dynamic-douyin-delivery-acceptance-v34.json`，后者明确记录用户的直接收件确认。冻结快照中客户端仍为 RUNNING/已启用；这仅证明该快照状态，登记工具不查询或改变当前客户端。**范围仅为单店、单条抖音回复**，持续多条、跨客户连续接待、重启后的恢复和 PDD 原生自动发送仍未验收，不能写成全平台或完全自动化已完成。原应用默认 SDK 工厂与启动 Off 行为不变。

此前拒绝样本曾缺少 `security_conversation_id`，不能将那些样本认作目标买家问候，也没有据此放宽双会话字段约束；本次新问候在原资格规则下成功。前一阶段 3 模块 60/60、滚动位置阶段 9 模块 154/154，以及更早回归均为各自历史范围；本次仅登记真实证据和更新文档，生产代码与测试没有变更，没有重新运行回归或新增模型/发送调用。

上一阶段为二进制候选拒绝原因的**固定诊断补充**，不是已确认的消息解析修复，也没有改变候选资格、loader/codec、8 秒总期限或 JVE 0.70 门槛。解码器新增 required-metadata 的固定 presence 信息和首 8 条拒绝样本，未知字段不导出，真实值、正文、身份与凭据不落盘；明确 **3 模块 60/60（6.579 秒）** 通过：binary decoder 26、binary source 30、binary factory 4，日志 `cdp-required-metadata-targeted.log`。范围仅 decoder、对应测试和这三份文档，原滚动视口修复的 9 模块 154/154 保留为上一阶段记录，不与本轮相加。

v33 用户报告已看到新问候，但本轮没有形成合格候选。较早快照为 37 帧全部解码、候选 0；随后暂停快照为 71 帧全部解码、71 个 unknown，其中固定原因 `METADATA_UNVERIFIED` 57、`REQUIRED_METADATA_MISSING` 10、`CONTENT_UNVERIFIED` 4，解码故障为 0。候选、MST join、模型生成、JVE 判断、官方送达及不明发送均为 0。上述数字属于各自采样时点，不能相加；unknown 也不表示已经证明这些帧包含目标问候。证据 `cdp-workbench-v33-after-buyer-no-candidate.json` 与 `cdp-workbench-v33-after-buyer-source-paused.json`。

独立的只读问候核对仅检查 reader 返回的 **6 条 rendered 消息**，页面模型计数为 16，底部差值 64 像素、`at_latest=false`，问候匹配 0。`messages_scan_complete=true` 仅表示这 6 条返回记录已检查，不能改写成全部 16 条当前模型没有该消息；该测量没有主动滚动或补拉历史。证据 `owned-greeting-snapshot-v33-result.json`。监听曾重建后运行因 `SOURCE_NOT_READY` 暂停，根因仍待诊断；已有退休计数不能解释为同样次数的重连，也没有证据将其归因于独立工具或 Runtime.evaluate。暂停守卫继续阻止旧 run 自动恢复，窗口随后正常退出 0。另一次独立 collect 工具在 preflight 已见 source Off、未连接、平台动作 0，且没有 result 文件，属于未成功取证，不能列为成功网络采集。

后续 v34 仅延续原显式 Binary V5 工厂、`preload_transport=False`、启动 Off 与原 UI 单次启用守卫，增加固定诊断可见性；不替换解析结果、不加历史补发或自动重试。该诊断阶段尚未完成真实动态送达；随后取得的 v34 单条结果见本文顶部，跨客持续回复仍未验收。

上一阶段已修复正式 reader 的滚动视口定位：此前仅查消息列表后代 `.scroller`，实际唯一可见 `.messageList` 本身却是 `overflow-y: scroll` 的原生视口。现将已证实的列表自身与旧后代候选合并，要求唯一候选、有限且有效的滚动几何、正可见高度、合法滚动范围、候选不含输入区；原 ≤3 像素底部差值、DOM 正式尾 ID 等于当前完整模型尾、无 render-pending 及全部身份/输入守卫保留。没有增加祖先或全局猜选、主动滚动、历史补发或替代发送器。profile 更新为 `douyin-native-mst-20261023-v4-self-scroll`，默认仍只读。正式 **9 模块 154/154（41.162 秒）** 通过，日志 `cdp-scroll-position-targeted.log`；其中 DOM 模块 46 项，含新增 7 项几何行为回归。

本次真实断点已取得固定证据：v32 的新入站完成 1 次候选与当前 MST 关联，但 focus 的 `at_latest=false`、`scroller_count=0` 导致 `FOCUS_CHANGED` 并暂停全店；店铺、客服、客户、会话、消息及文档比较全部通过，输入为空、无附件或 render-pending，模型/JVE/送达均为 0。经操作系统核验当前客户端及其 loopback 调试端口所有权后，仅在既有暂停页面做 DOM 几何与双 reader 只读测量；没有另开资料或平台动作。当前列表本身高度 1680、可见高 413、滚动位置 1267、底部差值 0。新旧 reader 使用同一默认只读 profile，同一次页面执行中由旧 count0/at_latest=false 变为新 count1/at_latest=true；身份、最新正式 ID、正文、两组历史基线及方向/类型均页内比较相等，只返回布尔和几何，未导出其值。全树诊断因有界祖先/后代/行数而标 PARTIAL，不能当全 DOM 覆盖；本身视口字段与双 reader 对比结果完整。证据 `owned-scroll-geometry-v32-result.json`、`owned-reader-position-v33-result.json`。该只读核验不能替代平台实发；v32 随后正常退出 0；该阶段准备的 v33 后续结果见本文顶部。

前一阶段修复自动回复草稿弹窗：全局 QDialog 透明背景使截图中的标签和 JVE 摘要呈黑底，现仅对该弹窗设置不透明白蓝主题；客户问题、候选回复和完整 JVE 判断各为只读纯文本区，长判断可选择、滚动及单独复制。原“复制草稿，由我核对发送”仍只复制候选；新“复制 JVE 判断”只复制摘要，无生成、启用或发送动作。明确 **4 模块 60/60（13.118 秒）** 通过，日志 `cdp-draft-dialog-targeted.log`；640×520 与紧凑尺寸真实 Qt 离线预览可读。前一轮 23 模块 292/292 属同次 scope 优化阶段的历史记录，不与本轮计数相加；原先完整 75 模块回归的原生崩溃未据此宣布解决。

此前客户端现场：v31 取得 5 个二进制买家候选、5 次当前 MST 关联、4 次实际 DeepSeek 主通道生成；4 次 JVE 可用但全部拒绝，官方送达和不明发送均为 0。约 5721 秒快照中已暂停，runtime 原因为 `FOCUS_RECHECK_REJECTED`；原始具体 focus 失败码曾被暂停清理覆盖，不能只凭总码归因。解码器 1219 帧全部完成、故障和 source 总截止失败均为 0；该轮不能将累计 4 次判断逐条归于用户最后一条消息。用户随后提供的草稿是“质量问题怎么办”及退货退款建议；截图没有可读分数，不能据此反推该轮 gate 实值。客户端在约 6344 秒正常关闭退出 0。下一版新增固定 JVE 分数/原因与 focus 复核诊断，原业务决策和 0.70 阈值保持。

另完成 2 次明确的合成输入检查（无真实客户内容、无数据库连接、无平台来源或发送器）：问候由主 DeepSeek 返回，JVE intent=other、auto=0.93、refund_risk=0.04，gate=ok；质量咨询 intent=aftersale、auto=0.92、refund_risk=0.26，gate=risk_intent:aftersale，按原规则拒绝。结果 `synthetic-generation-diagnosis-v32-result.json`。该检查说明普通问候可以通过原门禁，不是平台实发或此前 4 次判断的重建；真实动态送达与跨客持续回复仍待验收。

最新二进制接线：V5 显式可选工厂已实现，沿用原全店队列、DeepSeek/JVE/SDK；默认应用仍 SDK V3、所有构造均 Off。v27 真实只读扫描取得 183/183 条当前消息正式字段，零重复/不可读；独立终审 50/50 与最新 75 模块 918/918（116.335 秒）均为离线验证，真实动态送达与跨客持续回复仍待验收。后文保留各阶段证据，不能将字段可读或旧固定候选送达标作全功能完成。

日期：2026-10-21。用途：确定完整整合范围、真实模块入口和验收缺口。本轮为只读源码/静态证据审查，仅新增本文件；没有登录账户、打开/操作平台、运行 DLL 或恢复模板、调用 OneDesk 服务、消费许可或修改生产代码。

此日期和“仅新增本文件”描述的是原始盘点任务；本矩阵当前状态更新至 2026-10-23。后续已修改产品源码并完成回归，新增内容见末节及 [当前客服整合记录](RECEPTION_INTEGRATION_CURRENT.md)。商业系统由用户明确后置，会员最终改订阅制；先完成客服功能与视觉。

最新入站进展：真实监听已解析 4 个二进制买家候选，尚未取得合格当前 MST 关联，模型/发送仍为 0。只读节点扫描已确认旧读法遗漏尚未物化的消息节点，正在补齐当前 child 字段读取；C01/C05 继续保留“全店现场回复待验收”。详见 [迁移记录](ONEDESK_REPLY_PORT_20261023.md)，不将二进制解析或离线测试升级为自动回复完成。

当前优先级为“复用多多智能客服现有数据库，先运行 AI 自动回复，再逐步学习”。原库通用客服知识已支持显式来源选择，跨店商品/客户/历史限制保留；真实 DeepSeek → JVE 合成测试一次通过，一次固定候选经 SDK 和新官方出站 ID 确认且由用户确认收到。**正式 MainWindow 已安装 V3 source/focus/runtime 全店工厂，启动仅 preflight、默认 Off；真实全店动态生成与跨客户持续回复尚未验收。** 最新状态以 [当前客服整合记录](RECEPTION_INTEGRATION_CURRENT.md) 及本矩阵末节为准。

全店入口已包含有界调度、同客合并及序号高水位、跨目标基线、原生产控制器、精确原生选客和注册切点。V3 接收 SDK 注册后投递，可能离线补投，区别于 cache pull/upsert，不认证创建时间或买家一定为人。此前真实 source 烟测持续 ACTIVE 33.14 秒、同句柄续期并实际确认退订，入站/模型/发送/controller arm 均为 0；因此 C01/C05 仍是“代码已接、全店现场回复待验收”。最新 69 模块 **841/841（203.966 秒）** 通过；680、618 为历史基线，不与当前专项相加。规范账号已统一读取当前 MST 业务店铺 ID，不改保存绑定；会员订阅最后处理。

本轮进一步按当前 DLL 的真实 REA 调用链新增 CDP V4 文本接收适配、MST 唯一关联及真实接收水位切点，并接回原调度/runtime 合同。V4 与 SDK V3 独立，**尚未接入默认工厂或真实发送**。修复了默认账号核验误遍历无关诊断对象的问题；真实原生页面慢启动与入站仍在核对，没有据此将全店接待升级为已完成。证据及验收边界见 [REA 回复流程迁移核对](ONEDESK_REPLY_PORT_20261023.md)。

正常登录路径的物理监听保留、独立 CDP 工厂及 MainWindow 显式注入已通过最新统一回归。业务仍需当前 workspace、账号及真实接收水位，默认不启用。真实正常工作台重开成功与独立只读诊断的空白登录页结果分别保存，下一步在真正主窗口核对可选工厂；平台接待页面、模型生成和真实送达分别验收。

## 证据边界和状态口径

1. **旧构建证据**：REA type-index、真实 CIL 与静态资源池的样本 SHA256 为 `490b6373e9a42cdd59d6df4c781fa47738d480bf1d7046b68a88a75ad04c5d8a`，旧 DLL 29,837,312 bytes；新鲜静态扫描记录12,889个方法、12,790个CIL方法体全部present。以下 type/token 均只对应旧构建。
2. **当前 DLL 已变化**：本轮读取到 `G:/客服软件/OneDesk AI.dll` SHA256 `6432fba0d1aa31072ca08c6b5aea25ab6f4ad6c359b10bed9e140ee7a1598223`，29,859,840 bytes，文件本地修改时间 `2026-10-21 21:17:38`。哈希保护已阻止将旧 RVA 用于新样本。变化原因未核实；不能把旧 token 当新版本行为。记录见 `temp/onedesk-rea/rea-feature-matrix-sample-status.json`。
3. **截图证据**：用户第一张截图是 OneDesk 外壳嵌入飞鸽接待页。顶部 OneDesk 菜单/账户与最左店铺列表属于外壳；右侧飞鸽细侧栏的“会话、智能客服、留言、服务工单、数据、客服管理”和订单/商品/会话搜索等属于**平台原页面**。第二张截图是同一原生接待区域。不能把平台菜单当作 OneDesk 自研业务模块重复建设。
4. `T`：精确类型/属性/Command存在，仅证明声明和入口，不证明功能完整或当下可用。`C`：实际CIL调用/分支或已恢复脚本证据。`R`：静态资源池明文及偏移。`S`：截图可见，不能证明服务端权限/结果。`P`：本项目源码已核对。
5. 项目状态分为“已接入原生页面”“已有代码/页面，验收待补”“部分”“缺口”“专项实现中”。已有类、按钮、测试fake通过或网页路由匹配，都不能直接标为生产闭环。矩阵不把待核验自动发送算作完成。

主要证据文件：`temp/onedesk-rea/type-index.json`、`rea-reply-chain-static.json`、`rea-reply-chain-contract.json/md`、`rea-reply-chain-sdk-evidence.json/md`、`selected-members.json`、`auto-core-members.json`、`auto-state-members.json`、`script-recovery/pool-static-validation.json`及恢复模板。资源偏移均来自静态应用资源，不是账户/客户数据。

## A. 平台、店铺与登录生命周期

| ID | OneDesk功能 | OneDesk精确证据 | 本项目真实模块 | 当前状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| A01 | 多平台店铺列表、平台分组 | T `SessionListViewModel 0x020001fa`；`get_Platforms 0x06000d5b`；`SessionPlatformGroup 0x02000214`；S最左平台分组 | `ui/native_reception.py`、`core/embedded_sessions.py`、`core/platform_catalog.py` | **已接入**PDD/DY原生页；平台筛选/备注/独立资料具备。外壳分组视觉与全部状态口径尚未一一对齐 | 原生registry作为接待店铺主列表，复用现有Qt page；旧账号只做引用映射 |
| A02 | 店铺搜索、值班/已登录/未登录 | T `get_SearchText 0x06000d5c`、`get_DutyCount 0x06000d60`、`get_OnlineCount 0x06000d62`、`get_OfflineCount 0x06000d64`；S三标签 | `EmbeddedSessionRegistry.list_sessions(platform,query)`、NativeUI店铺列表 | **部分**：搜索/平台有代码；没有同等“值班”与真实在线计数，不能用page-ready冒充登录 | 以正式平台身份、会话/接待事件派生计数；未知显示待核验 |
| A03 | 添加店铺、扫码、复用登录 | T `get_ShowPlatformSelectionCommand 0x06000db3`、`get_SelectPlatformCommand 0x06000db5`；`WebBrowserControl 0x020000a6` | `NativeReceptionUI.show_add_dialog`、`PlatformBrowser`、UUID profile/cache | **已接入原生登录页**；历史现场PDD/DY人工扫码/重开证据独立保存。本轮不重验、不暴露资料 | 一个店铺一个持久Qt profile；不搬旧Chrome cookies/profile，不把店名当已核验身份 |
| A04 | 切店不销毁接待上下文 | T `WebViewPool 0x020000fd`；C `WebViewModel.ExecuteScriptWithResultAsync 0x0600110c(shopAccountId,script)` | NativeUI `browsers`/堆叠页、`ui/platform_browser.py` | **已有实现**及独立reuse证据；完整平台后台所有新会话自动接待仍缺口 | 保留每店browser/page/profile，切UI不重载；不能仅因切店取消别店自有页任务 |
| A05 | 店铺管理筛选、批量选择/删除、设置 | T `ShopManageViewModel 0x0200023a`；`get_DeleteSelectedShopsCommand 0x06000f73`、`get_OpenShopSettingsCommand 0x06000f79` | `ui/user_ui.py`旧账号卡片；NativeUI备注/筛选 | **部分**：旧管理和原生店铺并存，批量原生生命周期未统一 | 外壳统一管理视图；区分本地备注、平台身份、原生资料、旧账号引用；删除另作明确流程 |
| A06 | 每店固定策略/AI开关 | T `get_ToggleAutoReplyCommand 0x06000db1`、`get_ToggleAiCommand 0x06000db2`；C Process状态`strategyEnabled/aiEnabled`；R1593188“自动回复已关闭，AI回复和兜底仍按各自设置运行” | registry `set_reply_policy`、NativeUI本店自动回复/AI生成、`ui/user_ui.py` | **部分且语义不同**：本项目native本次arm是总提交许可；旧OneDesk开关更像固定策略/AI/兜底独立配置 | 保留本项目显式arm总保护；产品开关命名需区分“策略回复”“AI生成”“兜底”和“自动提交许可”，不要机械映射 |
| A07 | 登录过期/重复登录/重新加载/关闭 | C 主VM构造器订阅 `add_LoginExpired 0x060010fc`、`add_DuplicateLoginDetected 0x060010fe`；T `get_ReloadSessionCommand 0x06000db0`、`get_CloseSessionCommand 0x06000db6` | `PlatformBrowser`路由/生命周期、NativeUI绑定、controller page epoch/取消 | **部分**：页面失效取消、资料保留、宿主锁有实现；各平台踢出提示/重新绑定需逐平台验收 | 以原页登录状态为准，失效暂停，不清资料冒充恢复 |
| A08 | 店铺后台、AI设置、训练、话术库快捷入口 | T `get_OpenShopBackendCommand 0x06000dbc`、`get_OpenShopAiSetupCommand 0x06000db9`、`get_OpenAiTrainingCommand 0x06000dbd`、`get_OpenScriptLibCommand 0x06000dbe` | NativeUI登录/聊天；KnowledgeUI、ChatLearningUI、KeywordManagerWidget | **部分**：模块存在但未形成同店上下文的统一快捷入口 | 将已选店的官方ID显式传入对应页，不从显示名猜shop映射 |
| A09 | 自动店铺身份/用户归属与配额 | T `ShopIdentityPolicy 0x020005c0`、`ShopQuotaService 0x020005c1`、`PlanEntitlementService 0x02000511`；C owner检查`0x06001920` | `verified_embedded_identity`、`bind_verified_identity`、Qt宿主QLock | **部分**：本地平台身份/宿主隔离已有；OneDesk云用户/套餐配额非本项目能力 | 复用本地身份验证；若将来有本产品账号体系，独立设计owner/权限，不复制OneDesk云端凭据 |

平台覆盖不能按Handler数量算完成：

| 平台 | 旧OneDesk证据 | 本项目接待现状 | 扩展边界 |
|---|---|---|---|
| 拼多多 | T/C `PinduoduoHandler 0x020006e6` | 原生页面已接入；旧PDD消息/知识/工具最完整；native自动消息适配未形成全量平台闭环 | 原页功能直接复用；保持旧引擎与新native明确入口，禁止同时自动接待 |
| 抖音飞鸽 | T/C `DouyinHandler 0x020006cc`；2d11/12/13 DOM模板、2d15/18 SDK模板已静态恢复 | 正式 MainWindow 已接 V3 source/focus/runtime，启动 preflight、默认 Off；此前单次固定候选经真实 JVE、SDK、新官方出站 ID 并由买家确认收到；新源续期/实际退订烟测通过 | SDK 注册后投递可能含离线补投；动态生成、跨客持续发送尚未现场验收，未知结果不重发 |
| 淘宝/天猫 | T `TaobaoHandler 0x020006f1`、`TmallHandler 0x020006f2`、`QianniuMessageBridgeService 0x02000656`、native sender `0x02000697` | 无同等千牛bridge/native sender接入 | 不能只添加网址就宣称已接千牛桌面原生模块；需独立平台适配 |
| 京东 | T `JdHandler 0x020006d2` | 可按用户官方HTTPS地址扩展浏览器承载；无自动事件/发送证据 | 官方页面可嵌入≠AI自动接待已支持 |
| 快手 | T `KuaishouHandler 0x020006d3`、`KuaishouWebRequestService 0x020004cd` | 未预置同等自动适配 | 只读身份、消息模型与回执逐项验证 |
| 微信客服 | T `WeixinHandler 0x020006f3`、`WeixinKfHttpListener 0x020005d0` | 无同等微信事件入口/业务配置 | 不照搬他人监听/云端连接，需本产品正式接入 |
| 闲鱼 | T `XianyuHandler 0x020006f4`、`XianyuReplyScripts 0x020006fe`；R1592596明确“网页人工接待，自动回复暂未接入” | 无同等接入 | **旧构建自身也有能力边界**，不能凭Reply类名标自动回复已用 |
| 小红书 | T `XiaohongshuHandler 0x02000714`、`XiaohongshuClientService 0x020005f1`；R1502618提示安装千帆客户端 | 无千帆客户端集成 | 不是一个通用网页地址可以覆盖的完整客户端能力 |
| 其他官方网页平台 | 无已证全通用自动适配 | `PlatformCatalog.add`允许用户配置HTTPS地址 | 当前只负责真实页面承载，自动监听/生成/发送保持未核验 |

## B. 截图内的真实接待、智能客服、留言、工单与客服管理

| ID | 功能 | 证据及归属 | 本项目对应模块 | 当前状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| B01 | 当前会话/最近联系、会话搜索、人工收发 | S飞鸽原页面；T `WebBrowserControl 0x020000a6` | `PlatformBrowser`真实顶层QWebEngine页面 | **已接入原生页**；是否有会话/权限由平台决定 | 让平台维护消息列表、筛选和路由，不仿造消息气泡替换原页 |
| B02 | 商品卡片、订单、售后、物流、快捷短语 | S右侧订单/商品/快捷短语及卡片；平台归属 | 同上 | **已接入原生页**；本产品自己的订单Agent仅旧PDD独立能力 | 平台人工操作仍在原页；AI引用订单须来自真实已验证上下文 |
| B03 | 历史消息、系统卡、图片/文件、发送工具栏 | S原生中栏；C原脚本只提取/发送特定内容 | PlatformBrowser上传/下载/弹窗，平台原页处理富消息 | **原生承载已有**；自动理解/发送全部富消息不等于完成 | 保留原页渲染与平台上传路径；AI按消息kind显式接入 |
| B04 | “智能客服”管理 | S飞鸽细侧栏，不能据此证明OneDesk独立智能客服后台 | 直接用原页；本产品AI入口NativeUI/JVE/旧AutoReplyUI另列 | **原页入口可达性由平台权限决定** | 平台机器人设置与本产品自动回复开关分别显示，不能擅自切平台bot |
| B05 | 留言 | S飞鸽侧栏；旧type-index无已确认独立留言VM/业务模型 | 原生页 | **平台承载**；没有本产品独立跨平台留言中心 | 先原页复用；若需统一未读聚合，另做已授权事件适配，不把聊天历史当留言 |
| B06 | 服务工单 | S飞鸽侧栏；`TaskProgressViewModel 0x0200025f`是商品学习任务，**不是服务工单** | 原生工单页；`ReviewRecoveryTask`是本产品评价恢复任务，非平台工单 | **平台承载**；没有统一跨平台工单CRUD/同步 | 直接调用平台原页；统一工单需官方来源、状态和权限映射 |
| B07 | 平台“数据”与平台“客服管理” | S飞鸽细侧栏 | 原生页 | **平台承载**；不能宣称有OneDesk自研员工排班/权限管理 | 平台客服账号/转接由平台管理；本产品多店权限另立边界 |
| B08 | 消息提醒、弹窗、未读数 | S原页开启提醒；T `ShopNotificationSetting 0x020002c0`、`MessageNotificationWindow 0x02000064`、Settings.get_ShopNotifications `0x06000e40` | 原页；旧自动回复日志/NativeUI状态已有 | **部分**：未统一原生店铺新消息事件和应用通知权限 | 原页通知与本产品聚合通知区分，未知未读数不补零/不造KPI |

## C. 本产品自动回复、JVE与发送闭环

| ID | OneDesk功能 | 精确证据 | 本项目真实模块 | 当前状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| C01 | 入站消息分流、自动回声抑制 | C `OnChatMessage 0x06001751`读取SenderType/MessageId/SuppressAutoReply/IsAutomatedSenderMessage；本项目 V3 为独立显式合同 | `core/reception_douyin_native_ingress.js`、`OwnedNativeStoreSource`、`StoreReceptionRuntime`、原 native reader | **正式入口已接，现场回复待验收**：SDK 注册后投递与当前 MST 精确关联、已加载 ID 排除；第二轮真实监听 33.14 秒并确认退订，0 入站 | 排除店铺侧回声/系统；允许离线补投语义，不伪造 history/nonbot 强证明，不认证买家为人；缓存读取不直接调度 |
| C02 | 固定规则优先/DirectReply、AI润色与AI直答 | C Process `0x0600196b` IL5735/5903/5919/5964；T ReplyStrategy.DirectReply | `ReceptionReplyEngine`、`ReceptionReplyStrategyStore/Resolver`、真实策略编辑页 | **文本策略已接**；固定直接/生成参考分支均受平台/店铺范围约束，不自动导入所有旧策略表 | 商品限定需真实 goods_id；候选确定后仍走 JVE，AI 关闭不等于固定规则总开关关闭 |
| C03 | 多轮历史、商品知识、店铺提示词 | T `AiChatMessage 0x02000279`、`ShopAiSetting 0x020002be`；C Process history/systemPrompt字段 | `reception_reply_engine.py`、原 `channel_shop.db`、每店 AI 配置、同会话上下文 | **原库共享已接**：允许显式引用原库店铺通用客服知识；来源失效不自动换店 | 默认按 platform/official shop/goods 隔离；跨店或跨平台引用不带目标商品 ID、客户或历史，不放宽商品专属知识 |
| C04 | 人工介入、输入框非空、代际取消 | C `HasPendingManualInput 0x06001961`；owner检查 `0x06001920`；CheckInputContent委托 `0x0600174d` | `core/reception_auto_reply.py`、Qtcontroller、cancellable workers | **已有核心实现与合成回归**；各平台现场守卫仍需分别证明 | pause/manual/page/identity/source/generation一贯取消；提交边界以后诚实unknown |
| C05 | 每店并发、等待/兜底取消 | T `AccountWorkerGroup 0x020002ce`、`ReceptionLease 0x0200057e`；C owner+CancellationToken | `StoreDispatchScheduler`、`StoreProductionNativeAutoReplyController`、`StoreReceptionRuntime`、`OwnedStoreFocusAdapter` | **正式入口已接，跨客持续回复未现场验收**：每店串行、目标公平、同客合并/序号高水位、独立基线与本次注册切点；默认 Off | 继续使用真实 sid、原账本及原生产链，不另建发送队列 DB 或启用旧 monitor/Titan；不明提交保留占用并暂停 |
| C06 | 登录后首次/切客户不扫历史 | 本项目独立基线约束；不据旧 OneDesk 名字断言完全一致 | Snapshot.baseline_complete、page/customer/conversation/target baseline、SQLite 去重、注册切点 | **保护已接并有合成回归**；当前原 reader 及目标票据要求未放宽 | 完整模型排除本票据 ID 后建旧基线；缓存首见/扫描结束不当新入站，不回补历史测试消息 |
| C07 | SDK优先、DOM备用、独立发送委托 | C SDK `0x06002d18`、DOM `0x06002d11`；主VM委托装配 `0x060008dd` IL1418/1429；Sdk bridge已恢复 | `OwnedPageTransport`、`core/reception_douyin_sdk_send.js`、正式 store factory | **一次真实 SDK 送达已确认，正式入口已接**；不扩大为全店动态持续送达 | 仅用已核直接 native context 实例与精确目标；SDK 异常/结果不明不转 DOM 或弱服务二次发，未核验平台无发送许可 |
| C08 | 发送确认、失败原因、不明不重试 | C `0x060009e7`→`0x06000a11`12s等echo/DOM；`ConsumeLastSendFailureReason 0x0600174b` | `SENT_UNVERIFIED`→新增官方 outbound ID→`SENT`，QA 精确传输诊断 | **单次固定候选现场已送达**：真实 JVE 允许、SDK 提交后以新官方出站 ID 确认，买家明确确认收到；原许可消费、自动停用 | SDK 提交不冒充确认；无官方确认保持 unknown/占用，不重试。该一次结果不证明动态生成、全店持续或所有平台送达 |
| C09 | 图片识别、图文策略、图片发送 | T `LearningOcrService 0x020004cf`、`DouyinImageSendService 0x02000459`、`ProductStrategyImageSequence 0x0200056f`；R45770图文自动回复仅抖店 | 本项目知识商品提取/消息媒体渲染；native自动发送以文本为主 | **缺完整原生闭环**：不是已有图片UI就有自动图文发出 | 模态分开；OCR/知识抽取可复用，实际媒体发送独立平台验证 |
| C10 | JVE辅助与发送门禁 | OneDesk未证明自带JVE；此为用户要求保留的本项目能力 | `Agent/CustomerAgent/custom/jev_client.py`、`jev_gate.py`、`core/reception_drafts.py`、`ReceptionReplyEngine` | **已有接入代码**：原生手动草稿+独立候选dialog；自动路径fail-closed | 一次生成→一次JVE评估→may_auto_send，未配置/失败/拒绝只草稿，不用旧fail-open |
| C11 | 低风险自动回复白名单 | 属本项目扩展，不冒称OneDesk现成能力 | `core/auto_reply_policy.py`、`ui/auto_reply_policy_ui.py` | **审查开始时确认缺陷**：保存仅toast/未读配置/goods混入presale；后续修复见末节，保留本行作为原始盘点事实 | 统一配置与决策器；JVE后追加范围限制，高风险与配置异常拒绝auto，不启用店铺 |

## D. 通用设置、每店AI设置、转人工与兜底

| ID | 功能 | 精确证据 | 本项目真实模块 | 状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| D01 | 全局回复延迟/首次接待延迟 | T Settings `0x06000e47/0x06000e49`；GlobalReplyTimingSetting `0x02000298` | SettingUI营业时间/夜间；旧Agent节流；native无统一同等表单 | **部分** | 总时间预算/取消/工作时间独立配置，避免阻塞Qt |
| D02 | 手动接管开关/接管延迟 | T `get_StopAiOnManualAction 0x06000e52`、`get_ManualTakeoverDelaySeconds 0x06000e54`；C人工检测链 | native手动编辑即暂停；core/manual_review、conversation_pause | **核心保护有实现**，无同等延迟表单 | 明确当前是立即停止；不要新增倒计时自动恢复造成误发 |
| D03 | 自动回复标识/前缀 | T `get_ReplyMarkerEnabled 0x06000e4b`、Prefix `0x06000e4d`；ReplyMarkerPolicy `0x02000584` | 通用设置 → AI设置 → 自动回复标识，`ui/setting_ui.py` 的 `_save_auto_reply_marker` 保存开关和文本 | **表单及保存路径已有**。使用 `test_marker_layout_isolated` 和 `test_marker_save_isolated` 验证；实店送达中的标识仍需按最终出站正文核对 | 对照开关两态、保存后重读与两平台出站正文 |
| D04 | 全局与单店兜底、时间段/延迟、固定或AI兜底 | T Settings `0x06000e6c–0x06000e76`；ShopFallbackVM `0x02000236`；R61470已有回复不再发兜底 | 通用设置的全局超时兜底和 `ui/reception_pacing_ui.py` 的单店固定话术、时限及配置来源提示 | **固定话术与全局/单店来源已接入**。生成失败兜底与超时兜底分别配置；生成失败兜底的实店回执不能证明超时路径或参考软件的 AI 兜底选项已一致 | 验证本店优先、全局继承、买家已获答复后取消，以及两平台超时后只发送一次 |
| D05 | AI转人工关键词/指定子账号 | T ShopAiTransferVM `0x02000231`；`get_TransferMode 0x06000ef7`、`get_TransferSubAccount 0x06000efa`；Settings.GlobalTransferKeywords `0x06000e43` | KeywordManagerWidget、manual_review、旧Agent工具 | **部分**：关键词/人工标记有代码，真实平台自动转接未普遍接入 | 区分建议人工与实际平台转接成功，按平台正式事件确认 |
| D06 | 发货地/快递/时效/运费险/退换货/返现/补偿/风格向导 | T ShopAiSetupVM `0x02000254`；Style/Warmth `0x06000fe5/fe9`、Shipping `0x06001000`、Insurance `0x06001003`、Refund `0x0600100d`、CompensationLimit `0x06001019` | SettingUI ShippingPolicyCard、prompt/scene prompt、merchant_policy、compensation_policy | **部分**：已有PDD商家政策分散配置，无完整多店向导 | 复用真实政策服务生成提示词，不把勾选说明写成已经退款/赔付 |
| D07 | 店铺配置复制/重置与完成提醒 | T ShopAiSetup `get_CopyConfigurationCommand 0x0600104d`、Reset `0x0600104e`；SessionList.ShowSetupReminder `0x06000d9f` | `ui/reception_shop_settings.py` 的偏好复制、默认回复配置和草稿重读；`ui/reception_shop_setup.py` 的默认物流售后配置；`ui/reception_shop_copy.py` 的复制审阅 | **复制和分区恢复默认已通过隔离验证**。两处默认值均先填入草稿，保存后才写入所选店铺。完成提醒仍待实机对照 | 设置冲突测试验证默认回复配置保留原政策及其他店铺。向导草稿测试验证物流、发货、售后和回复长度回到未配置，同时保留客服风格 |
| D08 | 订单备注辅助、各平台独立开关/自动提交 | T Global/ShopOrderRemarkSetting；Settings PDD/微信/DY `0x06000e5a/5e/62`；多个OrderRemarkAssistantService | 旧PDD订单工具、评价恢复订单同步；native无统一备注服务 | **缺完整原生接入** | 原页订单功能先复用；AI建议与真实提交分别核验，不自动承诺已备注 |
| D09 | 缓存诊断/清理/目录 | T Settings CacheDirectory `0x06000e66`、RunDiagnostics `0x06000eb8`、ClearCache `0x06000eb9`；R51900“更改缓存目录功能开发中...” | `ui/onedesk_settings_cards.py` 缓存管理、`ui/shop_http_cache.py` 用量及清理、`ui/main_ui.py` 绑定运行时维护服务 | **隔离验收通过，实店待验**。可打开运行数据目录，分别查看数据库、店铺资料和网页缓存用量。支持选店清理网页缓存、活动店铺延后清理及失败反馈 | `tests.test_shop_http_cache` 和三项设置离屏模块共 19 个用例通过。实际部署仍需核对客户端重启后，延后清理已执行且登录可恢复 |

## E. 策略、知识库、商品学习和质检

| ID | 功能 | 精确证据 | 本项目真实模块 | 状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| E01 | 全局回复策略增删改/启停/导入导出 | T ReplyStrategyVM `0x020001f0`；Command `0x06000d2e/2f/30/33/34`；ReplyStrategyCsvHelper `0x02000732`；R1590806/1590932 | `ui/keyword_ui.py`、数据库关键词、native strategy_resolver | **部分**：旧关键词管理≠完整同等策略模型，native默认未接旧库 | 明确固定回复、关键词、平台/店铺范围、优先级，再接统一resolver |
| E02 | 每店策略、商品绑定、排除词/优先级/DirectReply | T ShopReplyStrategy `0x020002c7`、ProductStrategyVM `0x020001c2`；get_ProductIds `0x06000bfa`、ExcludedKeywords `0x06000bfe`、Priority `0x06000c02` | KnowledgeService精确商品知识、关键词、Agentknowledge router | **部分**：知识与动作路由存在，完整图文策略编辑/调度缺口 | 可复用本项目知识检索，不把知识命中直接当发图/资金动作授权 |
| E03 | 商品抓取/导入/详情学习/批量学习/学习状态 | T ProductLearnVM `0x020001ae`；BatchLearn `0x06000b78`；ProductFetchService `0x02000524`、ProductLearnService `0x02000533` | `ui/Knowledge_ui.py`产品知识页、`database/product_sync.py`、knowledge_service | **已有代码/页面，跨平台待补** | 保留PDD真实同步路径；其他平台仅接其已验证商品来源，不复制签名/认证细节 |
| E04 | OCR图片识别、卖点/规格/详情知识 | T LearningOcrService/Worker `0x020004cf/d2`、OcrEngineService `0x020004e5`、ProductSellingPointService `0x02000566`；ShopProductOcr `0x020002c5` | 商品提取/知识服务、图片消息展示 | **部分**：现有文本/商品知识不等于同等批量OCR流水线 | 以商品知识结构接OCR产物，保留来源与人工修订 |
| E05 | 学习任务进度/抽屉、按平台/店铺/状态筛选 | T TaskProgressVM `0x0200025f`；`get_Tasks 0x06001095`、LoadAsync `0x0600109a`；ProductImportProgressVM `0x0200019f` | KnowledgeUI SyncWorker/现有同步提示 | **部分**：有同步worker，无同等统一任务中心 | 任务中心只展示本产品真实任务，不把评价恢复任务或工单混作学习进度 |
| E06 | 自动学习、聊天问答沉淀 | T AutomaticProductLearningService `0x020002f0`；R47966“边回复边搭建知识库”仅宣传文本 | `ui/chat_learning_ui.py`、`ChatRecordService.get_learnable_pairs`、KnowledgeService | **已有代码/页面**：5分钟自动学习可配置；不是已证明等同OneDesk商品自动学习 | 保留客户/店铺隔离；问答需可学来源，不学习未确认发出的候选为已回复事实 |
| E07 | 场景知识、人工编辑/检索、订单物流售后知识 | 本项目增强；OneDesk对应ShopAiSetting/商品学习，未证同构schema | KnowledgeUI“产品知识/场景知识库”、`search_knowledge/search_scene_knowledge` | **已有代码/页面**；只渲染已挂载的两个tab，不能把未挂载CS/meta方法当现成入口 | 保留当前产品/场景结构，适配OneDesk风格入口而非覆盖知识模型 |
| E08 | 回复质量记录、平台/店铺/买家搜索、分页与修正 | T ReplyQualityVM `0x020001e8`；Records `0x06000cdc`、Search `0x06000cff`、Edit `0x06000d03` | `CustomerWorkspaceUI`、MessageInbox/ChatRecord、JVE候选 | **部分**：记录/草稿/风险判断存在；无同等统一质检标注/修正流水线 | 质检关联真实source/outboundID/JVE结果，不把本地候选算平台已回复 |

## F. 运营数据、账户与商业功能

| ID | 功能 | 精确证据 | 本项目真实模块 | 状态与缺口 | 可接入路径 |
|---|---|---|---|---|---|
| F01 | OneDesk自有接待看板/店铺客服筛选/月度趋势/排名 | T DashboardVM `0x02000139`；SelectedCustomerService `0x0600078d`、SessionCount `0x06000793`、AiReplyCount `0x06000795`、Series `0x0600079c`、MessageRankList `0x060007a4` | `ui/auto_reply/ui.py`统计、日志；旧MessageInbox/ChatRecord | **部分**：已有PDD业务统计，不是完整跨平台/客服维度看板 | 统计只取真实记录/确认结果；平台内“数据”不重复造一套 |
| F02 | 算力余额、使用明细、预留/返还/扣减 | T AiPowerVM `0x02000122`；UsageVM `0x0200011c`；C TryReserve/Release/TryDeduct `0x060006fc/fd/fe` | 本项目LLM配置/日志，无OneDesk商业算力账本 | **缺口**，不能显示虚拟99%余额或预估次数冒充真实 | 若本产品确需计费，再自建账本/预算；保留自有模型/JVE配置 |
| F03 | 套餐/会员权益、店铺数/商品学习配额 | T RechargeVM `0x020001df`、PlanEntitlements `0x0200028c`、MembershipApiService `0x020004d8`、ShopQuotaService | 无完整会员/权益服务 | **缺口** | 菜单/页面可预留真实空态；不连接OneDesk后台或复制有效期/套餐价格 |
| F04 | 支付二维码、算力包、订单记录 | T PaymentDialogVM `0x02000195`、AiPowerPackage `0x02000132`、MyOrdersVM `0x02000193`、BillingApiService `0x0200034e` | 无同等本产品支付/订单后台 | **缺口**；原页电商买家订单不是这里的充值订单 | 单独本产品商业系统；未接入前不展示可付款假二维码 |
| F05 | OneDesk账户登录、密码/验证、退出/切账号 | T LoginVM `0x0200014e`、AuthApiClient `0x020002d7`、Settings password/verifyCode；TopBar logout/switch `0x060010e8/e9` | 本地应用/平台账号管理；无同等云账户体系 | **缺口**且不应混同“店铺扫码登录” | 平台身份、本产品账户、LLM服务配置分层；不迁移他人凭据 |
| F06 | 邀请奖励/返佣 | T InviteRewardVM `0x02000148`、ReferralApiService `0x02000580`；R36524/36760/36846 | 无 | **缺口** | 只有真实本产品邀请/结算服务后可开放，不从静态宣传词造收益 |
| F07 | 帮助/联系/更新/版本/账户有效期 | T HelpCenterControl `0x0200008d`、ContactUsVM `0x02000133`、UpdateService `0x020005f9`；TopBar Version `0x060010cb` | main_ui联系我们二维码、现有本地启动/日志/版本信息 | **部分**：联系入口有；完整文档/安全更新/账户有效期缺口 | 展示自身项目版本/说明/真实更新，不复刻OneDesk账户信息和活动链接 |
| F08 | 客服团队/员工权限、排班、绩效 | S平台“客服管理”；Dashboard有客服筛选；未找到独立员工RBAC/排班模块证据 | 无统一团队/员工权限服务 | **未证OneDesk独立实现/本项目缺口** | 先复用各平台后台；若统一团队管理是新产品需求，另写权限模型与验收 |

## G. 完整视觉与外壳整合范围

| 视觉区域 | 截图事实 | 当前可复用入口 | 差距与实施边界 |
|---|---|---|---|
| 顶栏 | 白底品牌/版本、算力入口、通用设置、AI配置、帮助/联系、账户 | `MainWindow`、`ui/theme.py`、SettingUI、联系入口 | 当前是Vutide/多多分组侧栏；可建设同层级白蓝顶栏，但账户/算力只能展示真实功能或明确未配置 |
| 最左店铺列 | 搜索、添加、状态tab、平台组、店铺卡、独立开关/兜底标记 | NativeUI店铺控件、registry、旧user cards | 统一原生接待列表和管理视图；不根据URL/昵称填“已登录”、不造在线人数 |
| 中右完整接待页 | 飞鸽小导航、会话列、消息区、订单/商品侧栏 | `PlatformBrowser`现成真实页面 | 保持整页/当前选择/滚动/输入；禁止在网页上重复覆盖一套“仿飞鸽”气泡、工单、商品卡 |
| 应用管理页 | 旧类型有Manage/Settings/ShopAiSetup/Strategy/Learn/Quality/Dashboard | 当前MainWindow挂载的真实子页 | 新外壳route映射已有页面，先处理状态一致/懒加载，不以新菜单替代功能实现 |
| JVE侧栏与候选 | 用户截图中的AI辅助悬浮组件并非证明OneDesk有本项目JVE | NativeUI JVE辅助面板、自动候选独立dialog | 保留现有JVE编辑区；候选与手动草稿分缓存，切店不串、编辑暂停自动 |
| 颜色/字体/间距 | 截图白底、浅蓝/蓝色选中、细分隔、紧凑操作栏 | `ui/theme.py`、main/native stylesheet、SVG nav icons | 统一本项目视觉token；不能改网页原生CSS冒充全平台同样布局 |
| 空态/加载/错误/只读 | 截图无会话时有平台空态 | NativeUI page_states/capability/status、InfoBar | 状态必须带真实能力；不以“界面像了”替代可用，不吞后台任务/保存失败 |

## H. 本项目应保留的真实增强能力

| 能力 | 真实代码入口 | 与OneDesk整合方式 | 完成边界 |
|---|---|---|---|
| 评价恢复 | `ui/review_recovery_ui.py`、`core/review_recovery.py`、Decision模型 | 外壳运营工具保留；订单状态同步与人工建议沿原模型 | 已有页面/服务，非平台工单；不自动诱导改评或虚构操作结果 |
| 补偿建议和商家政策 | `ui/compensation_policy_ui.py`、`core/merchant_policy.py`、`core/compensation_policy.py` | 店铺AI政策向导可复用，保留人工资金批准 | 建议/审计不是资金支付能力 |
| 本地知识、聊天学习、关键词 | KnowledgeUI、KnowledgeService、ChatLearningUI、KeywordManagerWidget | 成为OneDesk式“AI配置/训练/策略”下的真实内容页 | Native多平台必须精确映射平台/店铺，禁止串店 |
| 决策记录、恢复流程、消息可靠性 | Decision、MessageInbox、reply_workflow/manual_review及现有UI | 作为JVE/自动回复可追溯底座 | `SENT_UNVERIFIED`与平台确认SENT必须保持区分 |

## I. root 可直接复用的当前入口清单

以下为本轮审查开始时 `ui/main_ui.py` 的真实挂载对象，默认 `switchTo(self.native_reception_view)`；不是只存在未接入类。root正在并行整合外壳，行号与导航分组可能变化，稳定复用点是对象/类及业务接口。

| 外壳目标 | 已挂载对象/类 | 真实入口 | 备注 |
|---|---|---|---|
| 客户接待 | `self.native_reception_view / NativeReceptionUI` | `ui/native_reception.py:31` | 原生平台页面/JVE/能力状态；默认首页 |
| 旧自动回复与统计 | `self.monitor_view / AutoReplyUI` | `ui/auto_reply/ui.py:332` | 构造`automatic_restore=False`；不得跟native同时启动旧引擎 |
| AI辅助记录 | `self.customer_workspace_view / CustomerWorkspaceUI` | `ui/customer_workspace.py:219` | 本地消息/草稿/上下文页，不替代官方接待 |
| 店铺管理 | `self.user_manager_view / UserManagerWidget` | `ui/user_ui.py:306` | 旧账号管理；与原生registry需明确映射 |
| 产品/场景知识 | `self.knowledge_view / KnowledgeUI` | `ui/Knowledge_ui.py:480` | `_init_ui`实际挂产品知识、场景知识两tab |
| 聊天学习 | `self.chat_learning_view / ChatLearningUI` | `ui/chat_learning_ui.py` | 本地记录→知识沉淀 |
| 关键词/规则 | `self.keyword_manager_view / KeywordManagerWidget` | `ui/keyword_ui.py:86` | native需接resolver而非另启handler |
| 低风险白名单 | `self.auto_reply_policy_view / AutoReplyPolicyUI` | `ui/auto_reply_policy_ui.py` | 原缺陷与后续修复分开记录，见C11及末节 |
| 商家补偿政策 | `self.compensation_policy_view / CompensationPolicyUI` | `ui/compensation_policy_ui.py:6` | 实际merchant_policy读写 |
| 评价恢复 | `self.review_recovery_view / ReviewRecoveryUI` | `ui/review_recovery_ui.py:31` | 独立任务，不标成平台服务工单 |
| 模型/提示词/时段/发货设置 | `self.settingInterface / SettingUI` | `ui/setting_ui.py:442` | 实际挂LLM主备、prompt、scene、营业/夜间、shipping卡片 |
| 联系我们 | `navigationInterface.addItem('contact_us', onClick=self.showQRCode)` | `ui/main_ui.py:302` | 独立辅助入口 |
| 平台承载与资料 | `PlatformBrowser`、EmbeddedSessionRegistry、PlatformCatalog | `ui/platform_browser.py:25`、`core/embedded_sessions.py:89`、`core/platform_catalog.py:68` | 所有店铺入口复用，不新造第二宿主 |
| 原生候选/审核 | `ReceptionReplyEngine`、`generate_reception_draft`、JEV gate | `core/reception_reply_engine.py:166`、`core/reception_drafts.py:31` | 只生成审核不直接持有发送器 |

## 原始接入顺序建议及持续有效的验收口径

以下实施顺序及后续追加数字保留为历史盘点与阶段快照；最新正式 V3 接线、监听结果和统一回归以本文件开头及末节为准。历史“等待授权/未接正式入口”不再代表当前状态。

1. **先外壳映射已有真实模块**：统一顶栏、平台店铺列表、设置/策略/知识/学习/记录入口，保留Vutide/多多品牌与JVE。截图内平台业务整页直接承载。
2. **修真实断点**：低风险策略持久化；原生registry与旧账号管理映射；同店策略resolver/知识上下文；当前自动发送回执断点。保存失败必须提示失败，不能只有toast。
3. **再补独立缺口**：统一学习任务、质检、接待统计、每店向导、配置复制/提醒/人工转接。每项验收要证明数据库/配置落盘、入口可达、事件/结果真实，不能仅创建类或按钮。
4. **商业/团队单列**：本产品账户、套餐、支付、算力、邀请与团队权限需要自己的后端/账本/权限，不复用OneDesk云API、token或静态宣传值。
5. **平台逐个验收**：官方页面展示、身份、入站事件、目标会话、生成/JVE、提交、官方回执分别记录。当前未闭环不能写“全部完成”或“所有平台自动接待”。

本矩阵是旧构建静态证据与当前项目源码的功能盘点，不是完整OneDesk克隆已交付声明；也不包含新的现场发送授权。

历史现场结果（2026-10-22，单次送达结论仍有效）：原生飞鸽在用户自己的锁定测试会话中，已完成一次指定新入站 → 固定候选 → 真实 JVE → 原生 SDK 提交 → 新增官方出站 ID 的闭环，用户明确确认买家端收到“在的，有什么问题直接说。”。原单次许可已消费、验收自动停用，窗口正常退出 0；不再重发。源码定向回归 219/219 通过。该现场结论仅覆盖这次固定候选，不覆盖 DeepSeek 实时生成、全店入站或其他平台。具体源码接线、旧拒绝/退出原因仍未确认等边界，以 [当前整合进度](RECEPTION_INTEGRATION_CURRENT.md) 和 `temp/onedesk-rea/sdk-resume-4-passed-20261022.json` 为准；下文早期“待验收”记录保留为阶段快照。

在当时的当前会话阶段，正式工作台已接入 SDK 能力与默认暂停保护，并新增独立的当前模型缓存观察层。第二轮只读采样证明4个未选中组16条模型可读，但消息缓存键不等于模型serverId，后续不混用。该阶段真实 MainWindow 已显示21/21已加载缓存组、只读、部分读取，值班中0；新层无正文、生成、JVE或发送接口，不是全店实时接待。新观察整合定向139/139、独立子集48/48通过；此前343项为生产接线阶段的另一组范围，不相加。会员订阅仍最后实施。详见当前整合进度末节。

后续缓存观察阶段改为 v2 有界续读，正式观察不再每次从同一前32组/前32条开始；支持初始quota、预算中断续读、active chunk轮转及exact-token清理，保持只读不可调度。定向174/174、独立子集82/82通过，正式窗口已显示21/21缓存扫描本轮结束、部分读取，值班中0。该轮不等于业务历史基线，客户/方向/bot/实时与跨会话自动发送仍未核验，不把C01/C05改为全部完成。

## 历史后续整合（2026-10-22，保留阶段快照）

- **全局低风险范围已局部修复**：`core/auto_reply_policy.py` / `ui/auto_reply_policy_ui.py`将logistics/presale/goods三个严格bool保存在现有Config路径；高风险不可配置放行，读取/格式异常阻断。页面说明不会启用店铺。
- `check_configured_reply_scope(text)`供JVE后追加限制：未显式保存时维持JVE判断；保存后只拦关闭的已识别分类，unknown问题仍由JVE及其他守卫判断。混合问题命中任一关闭分类即拦。`decide_auto_reply(text)`读取相同配置，保留严格unknown不放行语义。
- **保存事务已补强**：在共享Config锁内以新鲜、隔离的writer读现有磁盘配置，验证后原子写入；成功才reload共享store。失败不污染共享内存，后续其他设置保存不会意外激活失败的范围变更；磁盘新增的其他字段保留。坏JSON或ConfigModel不合法时不覆盖。
- 局部验证为 **17/17**（core范围与真实offscreen表单，均临时配置）。此前导航/core/controller/engine组合136/136是修事务前的共享源码快照验证，不代替最终统一回归或真实发送验收。
- root已在`ReceptionReplyEngine`源码增加DY按`Channel.channel_name + Shop.shop_id`精确读取本店知识；旧人工学习记录仅限唯一原PDD绑定。生成后经JVE，再追加scope限制。controller在预留后、实际transport提交前、延迟commit授权时重读相同scope。此为源码审查结论，未进行现场发送。
- 当时另在并行整合顶栏/外壳导航、原生店铺管理等，后续已接入。矩阵的缺口行不自动升级为“全部完成”；各专项应以最终测试和实际接入证据更新。
- **外壳和店铺管理已接入**：白蓝顶栏、原生店铺管理及真实全部/值班中/已核验/待接入计数；原生 manager 与接待复用同一 registry/browser，旧账号另列入口。状态不以仅保存绑定冒充当前在线，切店保留原网页和输入。
- **每店配置已接入**：`ReceptionShopSettingsStore/UI` 按平台和官方店铺 ID 保存商家指令、事实、风格、前缀；复制只复制偏好，保留目标事实。变更暂停对应店铺；前缀进入 JVE 的是最终实际候选，不在放行后追加。
- **文本策略已接入**：`ReceptionReplyStrategyStore/Resolver` 和真实编辑页支持启停、范围、关键词、排除词、优先级、固定直接/生成参考分支。默认新规则关闭；商品限定仅真实 goods_id 匹配，当前原生快照尚未接商品 ID，不宣称已实现商品绑定自动命中。
- **统一局部回归 300/300 及独立 JEV 36/36 通过**，日志与视觉预览边界见当前整合记录。该结果不代替各平台真实发送和所有业务模块全量验收。
- 后续已接入 JSON 策略导入/导出、切换与刷新草稿保留；完整校验后原子追加，导入全部关闭，UUID 冲突不覆盖。最终统一局部回归更新为 **313/313**（65.049 秒），独立 JEV 仍为 **36/36**；最新日志保存在同一验收路径。
- SDK 后续恢复当前真实服务的直接原生上下文路径，完整方法形状只读验证通过；仅该实例可提交，缺失/变更不转弱兼容服务。加上单次验收的显式会话锁定后，最新统一局部回归为 **362/362**（64.933 秒），独立 JEV **36/36**；真实发送仍等待新的一次明确测试授权。细节见当前整合记录。
- 末次修复单次验收绑定撤销守卫及“AI 关但固定规则仍运行”的值班显示后，最终统一回归为 **369/369**（63.235 秒）；JEV 独立组仍为 **36/36**。SDK 新测试授权已提出，答复前未启动、未发消息，旧许可不复用。


## 当前正式全店入口与验收边界（2026-10-23）

正式 `MainWindow` 显式使用 `ui/reception_store_factory.py`，唯一组合 SDK V3 source、精确原生 focus、调度器、原生产控制器和 runtime。启动只 preflight、默认 Off；Source 构造不订阅，运行失败不另开当前会话发送器或旧 consumer。开关依据 runtime.enabled，值班计数依据完成 startAck、baseline 及 READY 的 runtime.ready；启动中、暂停或不明提交都不冒充正常值班。不明结果明确显示可能已完成、不能保证撤回，禁止重发。

V3 合同 `owned_store_sdk_delivery_v3` 表示 SDK 注册后投递（`sdk_message_receive`），不同于 cache pull/upsert；可能包含离线补投。它只排除店铺侧回声/系统，不认证买家是人，也不伪填旧 `realtime_verified/history/automated_source` 强证明。逐消息仍核官方 ID、当前 MST 买家/会话关联、账号/文档/监听代际、已加载 ID 排除和注册后序号；聚焦后使用原 reader 复核目标、最新未回复和空输入，再走原生成/JVE/SDK/官方回执链。空工作区首客选择仍拒绝。

现场源烟测记录保留两轮：首轮 startAck/V3 baseline 为 true，ACTIVE 3.45 秒后 `SOURCE_UNVERIFIED`，真实退订已确认；缺少足够失败 header，根因未定。第二轮 `temp/onedesk-rea/reception-semantics-live-20261022/v2-native-store-source-smoke.json` 的 preflight/startAck/V3 baseline 均 true，同一句柄 ACTIVE **33.14 秒**，跨过初始 30 秒 lease 并续期，实际 cleanupDone/cleanupConfirmed 为 true，正常退出 0、宿主锁释放。第二轮入站事件、模型、sender、controller arm 均为 0，不能据此称全店回复成功。

最新统一结果为 **51 模块 680/680（110.633 秒）**；**618/618** 是上一版基线。Source JS/Qt actor **44/44**、工厂/接线 **8/8**、导航/关闭 **4/4** 为独立专项范围，可能与统一结果重叠，不相加。早期 613、565、526 等均为历史源码快照。

C01/C05 已从“未接正式入口”推进为“正式入口已接、监听续期及清理已验证”，C07/C08 保留一次固定候选真实送达事实；**真实全店动态生成和跨客户持续自动回复仍待验收**。拼多多原生自动回复未适配，其他平台各自核验；会员、计费、返佣等商业模块后接，订阅制最后实施。

最新正式启动已复现并修复二次缓存同步导致误暂停：暂忙保留同句柄续期、暂停关联/投递，原资格及期限不放宽。修复后真实 MainWindow 已显式开启，source ACTIVE、runtime RUNNING/READY；新买家消息的动态生成与实际送达仍待验收。33.14 秒只读烟测是修复前版本的独立生命周期证据。
