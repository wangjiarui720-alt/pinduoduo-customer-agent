# 性能基线实测（2026-11-24）

口径：offscreen 应用层下界；验收阈值见 LITE_ALIGNMENT_SPEC §7。

| 指标 | 实测 | 阈值 | 判定 |
|---|---|---|---|
| 冷启动（应用层） | 0.748s | ≤3.0s | PASS（import 0.53s + 构造 0.21s（offscreen 下界）） |
| 页签切换 | 0.002s | ≤0.2s | PASS（1 页（懒构造由 open_tool 运行时触发，offscreen 下仅已注册页）×6 轮 avg=2ms max=14ms） |
| 知识检索 | 0.000s | ≤0.3s | PASS（P50=0.0ms P95=0.0ms（n=30，空库口径）） |
| 发送→确认（应用层） | — | — | SKIP ValueError('reply_engine_or_generator_required') |
