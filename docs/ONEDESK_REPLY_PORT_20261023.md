# OneDesk 回复流程迁移核对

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

用户目标：按 OneDesk 的实际接收、排队、切客和发送流程工作，保留多多智能客服现有数据库、DeepSeek 和 JVE。订阅商业系统最后实施。

最新进展：v23 的 4 个真实二进制候选未通过旧 MST 关联。v24/v26 定位惰性节点漏读后，v27 只读扫描实际取得 21 组、183 条当前记录（166 条当前 children、17 条已物化模型），ID/serverId/conversation/ext.client 均 183/183 有效，零重复、零不可读；没有初始快照回退。已实现显式可选 V5 二进制工厂，接回原队列、DeepSeek、JVE 和 SDK，启动 Off。独立终审 50/50 离线通过、75 模块统一回归 918/918（116.335 秒）通过；真实动态客户送达尚未验收。

## 已由当前软件样本确认的流程

当前 DLL SHA256：`6432fba0d1aa31072ca08c6b5aea25ab6f4ad6c359b10bed9e140ee7a1598223`。以下为读取元数据和 CIL 的静态恢复，没有执行 DLL。

| OneDesk 流程 | 实际证据 | 本项目接入位置 |
|---|---|---|
| 页面网络监听 | `019e3` 启用 Network；`019c9` 处理 WebSocket 文本和二进制帧 | `core/reception_cdp_ingress.py`、`ui/reception_cdp_ingress.py`；当前只读观察，不冒充 SDK 回调 |
| 消息解析 | `2d37/2d38` 解析文本；`2d49/2d53` 处理二进制和压缩 | `core/reception_ingress.py` 及独立 CDP→当前 MST 关联适配草稿 |
| 登录资料 | `004bc→005c0` 读取 `backstage/currentuser`，经 `2d2a` 解析店铺和客服资料 | 继续复用原平台身份核验；该 HTTP 分支不是买家新消息源 |
| 入队和回复入口 | Main 同时调用 Enqueue 和 OnChatMessage，属于两个分支 | 复用本项目 `StoreDispatchScheduler` 和原生产控制器；不虚构 OneDesk 出队 worker 调用链 |
| 发送准备 | `00927` 的 PrepareReplyTargetAsync；`00929` 的 CheckInputContent | 原生切客、当前会话和输入区重新核验 |
| 发送 | `00900` 的 SendReplyAsync，SDK 脚本调用 sendText | 复用本项目已真实送达过的 SDK 发送器；提交与官方出站 ID 确认分开 |

迁移后的目标链：**真实入站 → 官方消息 ID 与当前店铺/客户/会话关联 → 原队列 → DeepSeek（原库知识）→ JVE 0.70 → 原生 SDK → 官方出站 ID → 原数据库账本**。

## 不能直接照搬的字段

- OneDesk 二进制分支的通用 MessageId 使用 client ID 或 GUID，当前静态方法没有给 PlatformMessageId 赋值。不得把它作为官方 serverId 写入本项目发送账本。
- 没有消息角色、历史或自动化标记时，原实现的默认值不能变成已核验事实。
- 注册后的 CDP 文本帧投递需要单独合同，不能标成现有 SDK V3 来源，也不代表消息创建于启用后。

## 本轮现场边界

正式 SDK V3 工作台收到用户重发提示后仍没有产生合格入站序号；模型调用、回复草稿和实际发送均为 0。随后只读重开页面，在当前 MST 缓存找到问候消息，官方 ID、买家和会话关联匹配。这证明消息存在，不能代替对上一监听周期真实帧的证明。

CDP v5 在页面约 45 秒完成账号核验前，三个连接已因初始超时退出；v6 保留了后续连接，但该轮页面未在 90 秒内完成账号核验。v7 的 related-target 包装发现与“初始超时保留连接”规则的组合缺口，保留原诊断，不将其作为后台任务无消息的结论。后续只读诊断使用新文件，不覆盖这些历史产物。

**仍未通过：真实 DeepSeek 生成并持续送达、全店跨客户连续接待。已有的一次固定候选真实送达和 680 项原生产回归不覆盖上述缺口。**

## 本轮落地与验证

- 新增 `core/reception_douyin_cdp_join.js` 和 `ui/reception_store_cdp_source.py`：启动完整扫描已加载 ID，按官方 serverId 唯一关联当前 MST；完成扫描后读取实际 CDP core 的 lease 和接收序号建立切点，拒绝异步账号批次迟到的注册前帧。文本只用于内存精确比较；原控制器仍从当前会话快照取得模型输入。
- `core/reception_store_dispatch.py` 和 `ui/reception_store_runtime.py` 接纳独立 V4 合同，拒绝把 CDP 帧冒充 SDK V3。沿用原控制器、JVE、数据库去重和 SDK 发送器；默认工厂继续 V3/Off，没有现场启用 V4。
- `core/reception_cdp_ingress.py` 提供只读真实接收水位；`ui/reception_cdp_ingress.py` 保留原帧、连接与序号，旧观察者撤销归属后不再发新的私有帧信号。
- 默认账号核验不再执行关闭状态下的无关诊断对象遍历。已复现并关闭“无关对象异常导致有效账号核验失败”的问题，但未把它认定为现场慢启动的唯一原因。
- 接待相关 **56 模块、728/728（121.522 秒）** 通过，日志为 `reception-semantics-live-20261022/cdp-v4-integration-regression.log`。这是接待范围回归，不是整个仓库或线上验收；临时诊断辅助测试没有加总进 728。

v8/v9 的 180 秒真实只读诊断正常退出并释放锁，但未取得稳定账号核验和消息帧。v10 未发现 Qt 模态框或本页另开的平台窗口。诊断未产生任何模型调用或发送；后续独立核对 Qt JavaScript 回调与 CDP 主页面执行结果，不用历史缓存伪造入站。

## 正常登录路径对齐

前述 v5–v11 诊断直接打开保存的客服入口，和正式 `PlatformBrowser` 的抖音登录路径不一致。正式浏览器先进入官方登录页，再由平台恢复会话并进入飞鸽。正常路径重开后，账号与绑定核验通过、当前 MST 可完整读取，聊天区和输入框也通过核验；正式 SDK V3 开启后状态为 `RUNNING`。保存于 `v4-workbench-normal-login-enabled.json` 和 `v4-workbench-sdk-before-v12-close.json`。该轮入站事件、模型 worker 和发送数仍为 0，不能据此宣称持续自动接待通过，也不能把此前失败全部归因于登录入口。

新增显式的正常登录监听模式：精确自有页面在官方登录、商家和聊天路由间跳转时保留物理连接；登录和未核验阶段不产生业务观察。进入客服页后，还需新的账号、文档及绑定核验，才提供原连接 lease 与实际接收水位。默认诊断行为保持原样。正常登录初次账号等待延长至 30 秒，但丢弃等待期间的旧帧；曾经绑定后的核验仍沿用 5 秒期限。该补丁专项 15/15，相关 10 模块 106/106 通过，日志 `normal-login-cdp-regression.log`。

新增 `ui/reception_store_cdp_transport.py` 与显式 `create_cdp_store_reception_bundle(host, config)`，以同一个自有页面 observer、真实 lease/HWM 驱动 V4 来源，并复用原 focus/controller/runtime。暂停业务可保留只读连接；切换页面、账号或连接撤销旧业务资格，不自动恢复。该可选工厂不会替换 SDK 默认入口，构造不启用接待。新增 transport/factory 15/15，由独立复核再次通过。`MainWindow` 支持显式注入这一工厂，默认仍使用原工厂，新增注入专项 5/5。

包含正常登录、可选工厂和 MainWindow 注入后的最新统一回归为 **60 模块 763/763（143.462 秒）**，日志 `cdp-v4-normal-main-regression.log`。此前 728 是上一阶段基线，不与本轮专项相加；临时 launcher/诊断测试独立记录。

v12 改用正常官方登录路径，90 秒正常退出并释放锁。物理连接和 Network ACK 保持，但本轮页面一直处于登录路由/loading，60 秒自有页面截图为空白，未进入 workspace，没有业务账号核验或 WebSocket 消息帧。该诊断没有模型及发送器，不能把连接保持成功算作自动接待成功；下一步在实际 MainWindow 的同一组合中核对。

## 主窗口控制组与登录后附加

v13 的真正 MainWindow 使用导航前 CDP 工厂，也停留在空白登录页；runtime 保持 Off、生成和发送均为 0，正常关闭退出 0。v14 保留同样的 loopback 调试配置和主窗口，但使用原 SDK 工厂、不附 CDP 客户端；账号、绑定、文档和聊天区核验通过，仍未启用接待或发送。对照保存于 `cdp-login-control-comparison-20261023.json`。这说明该配置下原正常登录可用，尚不足以把原因唯一归到某一 CDP 命令。

再次核对当前 OneDesk CIL：`005ac` 先 await `EnsureCoreWebView2Async`，在显式登录/客服 `Navigate` 前调用 `004be→005d6→019c6→019e3`；`019e3` await `Network.enable`。这是 WebView2 原生 Core 接口，不能据此假定 Qt 的 loopback、预置空白页和附加时序完全等价。可定位方法见 `ingress-recovery/host-contract.json.current_host_methods`。

可选 CDP 工厂新增 `preload_transport=False`：使用原浏览器正常导航，首次附加前要求当前自有 page/profile/保存路径、官方聊天路由、已核验账号及 ready 状态；新页面重新取得首次附加资格。默认值保持 True，默认应用仍为 SDK 工厂。新增 5 项回归，包含原 15 项的 bundle 定向 20/20；最新统一接待回归为 **60 模块 768/768（151.377 秒）**，日志 `cdp-v4-post-login-regression.log`，不与前面的阶段计数相加。

v15 控制组先取得正常 SDK 账号与 workspace 资格，再附一个没有业务消费者的只读 observer。该连接收到 HTTP 回调，但没有记录到 Network 已启用，随后因 scope 变化退休；模型与发送数为 0。现有计数没有保存回执时刻，不能由一条 command reply 推算实际 ACK 耗时或断言其成功。

另以假时钟独立复现并修复了中央协议问题：`receive()` 原先忽略本次 `expire_commands()` 结果，过期命令的迟到 ACK 会把 `COMMAND_TIMEOUT` 覆盖成 `COMMAND_UNMATCHED`，使宿主可能卡在启动中。现在发现本次命令过期就立即返回超时并丢弃该帧，宿主正常退休连接；默认 5 秒期限不变。新增 7/7、相关 8 模块 105/105 通过。v15 的现有计数与该缺陷相容，但不作为唯一现场根因证明。

静态提取与独立校验见 `temp/onedesk-rea/ingress-recovery/host-contract.md`、`current-http-entry/README.md`、`current-binary-layout/README.md`。只读诊断见 `temp/onedesk-rea/reception-semantics-live-20261022/`。

本次超时修复后的最新统一回归为 **61 模块 775/775（141.102 秒）**，日志 `cdp-v4-expiry-final-regression.log`。此前 768、763、728 均为各自阶段基线，不相加、不代表真实自动回复送达。

v16 使用登录后附加模式，曾获得 Network ACK、canonical 账号核验和 V4 `PREFLIGHT_READY`；第一连接的账号已核验区间约 28.6 秒，后续三次连接最终因 `ACCOUNT_CHECK_TIMEOUT` 耗尽。第三连接实际收到 2 条 opcode 2 二进制帧（大小桶 65–1024 字节），文本帧为 0；当前 V4 仅文本，不能据此产生业务消息。始终 Off、生成/发送均为 0。现场元数据保存在 `cdp-workbench-v16-binary-observed-unavailable.json` 和 `cdp-workbench-v16-before-close.json`。

本轮新增临时异步二进制格式诊断：Node 常驻 worker 仅输出已恢复协议的固定结构元数据，经 Qt QProcess 异步收发，最多 4 帧排队，不在 GUI 等待进程或同步截图。该诊断不输出正文、买家或消息标识，也不建立 V4/V5 业务来源资格。后续 v18 限时只读核对帧结构与账号回调耗时；生产代码及上述 775 项回归保持不变。

v18 已在 180.219 秒正常退出，runtime 全程 Off、模型及发送为 0。本轮没有二进制格式样本；账号回调共 4 次，其中 1 次当前 token 的耗时落在 5–30 秒桶，其他 3 次已过期 token 无请求时刻，不能推算完整耗时。首次 observer 退休后诊断 worker 已关闭并确认退出，后续没有样本不能解释成“平台无二进制”。下一轮仅拆分账号脚本实际执行时间、Qt 回调壁钟和自有页面可见性/生命周期，不改变账号或发送守卫。

v19 在 120.296 秒正常退出。共 10 次请求、10 次可关联回调，其中当前 token 8 次、过期 token 2 次；7 次回调小于 5 秒，3 次为 5–30 秒。10 次脚本自身执行均小于 1 毫秒，页面 visibility 均为 visible；采样时 Qt page/recommended lifecycle 为 Active，page/view 可见、窗口未最小化且 Active。`document.hasFocus()` 均为 false，这不等于页面隐藏。该结果说明本轮账号计算本身不是耗时来源，但不能单独区分 renderer 排队、IPC 和 Qt 回调调度。最后仍因 `ACCOUNT_CHECK_TIMEOUT` 耗尽三次连接，实际帧为 0，始终 Off、生成及发送为 0。证据为 `cdp-workbench-v19.json`，不把短暂 preflight 就绪当稳定接待。

当前样本的浏览器设置已单独核对：`current-browser-settings/README.md`。实际设置包含 `--disable-background-networking`，没有发现关闭后台 JS 计时器节流的参数；两者不能混同。WebView2 依赖存在也不表示本项目已迁移浏览器内核。

为减少可证的重复工作，可选 post-login CDP 模式现仅在已绑定、ACK、同一 page/profile/文档/连接、无在途请求或帧时，跳过 5 秒内的空闲账号轮询。新帧与在途新帧的后续批次直接取得新的账号证明，不经过空闲限频；原初次 30 秒、后续 5 秒及命令期限不变。隐藏的 AutoReplyUI 与 CustomerWorkspaceUI 只跳过周期界面刷新，显示时即时补刷，后台 worker、消息监听和健康巡检继续。新增 9 项和 6 项验证已纳入统一 **63 模块 790/790（145.605 秒）**，日志 `cdp-idle-hidden-ui-regression.log`。这只证明代码行为和兼容性，后续 v20 用 Qt 心跳超额延迟桶与真实账号回调检验效果，不预先认定根因已解决。

v20 在 180.031 秒正常退出，仍未达到持续接待：账号 4 次回调均落在 5–30 秒，执行均小于 1 毫秒；Qt 心跳共 779 次，有 3 次超出额定周期至少 5 秒。取得 3 个实际二进制格式样本，大小为 3663、3788、664 字节，两条已知完整路径未匹配；不能把它们当买家消息，也不能据此猜新业务字段。worker 正常退出，生成与发送为 0。后续复核发现旧 metadata parser 的 fail() 会清空路径进度，因此 components_found=0 不能定位为首层缺失。

v21 增加固定方法耗时计数，没有记录参数、返回内容或异常文本。80.547 秒快照中，registry `_read` 1963 次共 37.088 秒，包含其中的 `_validate_session` 17668 次共 35.662 秒；嵌套时长不能相加。`get` 1898 次共 35.980 秒，transport tick 单次最高 1.348 秒，实际 source 曾 READY。随后保存 `cdp-workbench-v21-method-profile-before-close.json` 并正常关闭，未启用接待或发送。单独 5 次只读测量的 registry.get 为 20.247–27.323 毫秒。

对应窄修只处理 registry 自身 `_paths` 生成的相同规范路径字符串：内置 str 与 expected 完全相等时，不再将同一路径 resolve 两遍；非完全相等的大小写、相对、别名及其他路径仍走原 fresh resolve 比较。没有加入缓存，仍每次读取完整 JSON 并校验全部记录、账号和字段。稳定文件系统下比较同一表达式没有额外作用；它并非 symlink/junction 根目录 containment 或 TOCTOU 防护，解析错误/竞争下不宣称逐操作等价，真实 held page/profile 的独立核验保留。修后同一注册资料 5 次只读测量为 0.679–1.620 毫秒；新增 6 项与原 registry 测试合计 26/26 通过，实际 UI/消息改善仍需后续现场验证。

上述 registry 窄修后的最新统一接待回归为 **64 模块 796/796（94.216 秒）**，日志 `cdp-registry-read-regression.log`；原 registry 的 20 项另在 26/26 专项中覆盖，未混入 796。默认应用仍为 SDK V3/Off，可选 CDP 现场验证与二进制当前 MST 关联尚未计为自动接待完成。

v22 使用修复后的正式 MainWindow 和同一账号，175.188 秒正常退出；174.188 秒关闭前快照保存于 `cdp-workbench-v22-before-close.json`。只有 1 次物理连接，Network ACK 及当前账号持续保持，36/36 次账号回调均在 5 秒内、没有过期 token，Qt 心跳没有超过额定周期 5 秒的停顿。实际收到 16 帧（13 binary、3 个短 text）；短 text 归一化为 PAYLOAD_INVALID，13 个二进制候选均未建立，独立诊断没有发起当前 MST 关联脚本。二进制原始根 TLV 可读且 field8/wire2 确实存在；已知完整路径不匹配、进度被旧 parser 清空的事实不能被解释成 field8 缺失。它们没有被认证为买家消息。runtime 全程 Off，模型、发送及不明发送数均为 0。这一轮证明监听稳定性改善，仍不证明动态自动回复或跨客户接待。

## 有界二进制接收基础（本轮正式源码）

已新增固定同级的 binary metadata/codec/worker 与显式 Node 资源命令；资源命令核验三个脚本哈希，不查找 PATH、不下载或启动进程。原 CDP core 新增严格布尔 `retain_binary_payload=False`，显式开启时才为 opcode2 保留有界私有 bytes，沿用原 lease、接收序号和时刻；默认模式保持旧行为。Qt observer 新增只在当前账号核验批次投递的私有 binary 信号，guard IO 后重新核对原绝对截止；撤销、过期、子 target、队列溢出拒绝后续投递。完整 post-login observer 路径也已测试。

新增 codec/worker/resources 25 项与接收/信号 20 项均已纳入统一接待回归：**69 模块 841/841（203.966 秒）**，日志 `reception-semantics-live-20261022/cdp-binary-transport-regression.log`。这是接待范围离线回归，不是全仓库或现场回复验收。binary 私有候选仍没有正式业务事件资格，当前工厂尚不启用 binary 保留；未更换原 SDK 发送器、JVE、数据库或默认 Off 行为。下一步是当前 child 字段的真实完整覆盖及独立 binary 来源接线。


## V5 当前节点关联与正式接线（最新阶段）

`core/reception_douyin_binary_join.js` 只读当前节点的 own-data 字段和已物化当前模型；全量有界扫描排除重复 client/server ID，再将 wire client ID、当前模型、分组、会话实体和买家严格关联。正式消息 ID 独立读取当前模型 `serverId`，不使用 wire ID 代替。当前模型的两种 secure 会话字段按实际存在形态核验，任一已存在但无效或冲突均拒绝；原始 wire 仍要求双会话一致。

`ui/reception_binary_decoder.py` 持有单一 QProcess Node worker，队列含活动项最多 4；`ui/reception_store_binary_source.py` 持有原帧总队列 32/1MiB并按容量续送。原始接收时刻至解码、JS 关联、回调总计仍为 8 秒。未知二进制只释放候选，不形成业务事件；账号/代际变化、异常或超时停止来源，不自动降级为文本或当前会话发送。

`ui/reception_store_binary_transport.py` 仅接持有 observer 经独立新鲜账号核验交付的原始二进制帧；公开外部注入和文本帧不成为 V5。`create_binary_store_reception_bundle` 组合原 scheduler/controller/focus/runtime，独立合同为 `owned_store_cdp_binary_delivery_v5`。原生 UI 关闭等待 JS 停止确认及 Node 进程结束后才释放登录资料。默认应用 SDK V3 与独立 V4 文本工厂保持原行为。

`launch_binary_store_workbench_v28.py` 为真实 MainWindow 的本地观测入口，使用正式 V5 工厂，初始 Off，只能通过原 UI 守卫点击一次启用；无固定回复、QA 许可或临时 raw-frame 旁路。DeepSeek/JVE 观测代理只累计固定计数并原样转发调用，不能单凭主客户端入口计数排除模型自身 fallback。此阶段尚未运行现场 V5，不把离线合成结果或 v27 字段诊断当作实发证明。


V5 冻结后的统一接待回归：**75 模块 918/918（116.335 秒）**，`cdp-binary-v5-regression.log`，未包含临时观测工具测试，也不是全仓或真实平台送达证明。原 69 模块 841 项为上一阶段快照。
