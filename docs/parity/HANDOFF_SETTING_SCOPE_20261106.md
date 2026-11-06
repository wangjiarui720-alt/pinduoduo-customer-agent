# 设置项与原生接待链路的适用范围

本记录供业务侧检查接线，未修改接待引擎或配置存储。下述结论来自当前代码静态核查，不代表已完成平台业务验收，也不推断 OneDesk 服务端实现。

## 场景 Prompt

设置页面将售前、售中、售后内容保存到 `runtime/scene_prompts_review/`；旧版 `Agent/CustomerAgent/custom/customer_agent.py` 中有读取和实例缓存。当前 `core/reception_reply_engine.py` 中的原生接待链路未发现读取这些文件；它读取的是全局 `prompt.instructions` 等配置。界面现说明适用范围，不承诺已运行的旧实例立即更新。若需要接入原生接待，由业务侧确认场景判断、缓存刷新与配置优先级后实现并验收。

## 夜间不转人工

旧版 `Agent/CustomerAgent/tools/move_conversation.py` 和 `Message/handlers/keyword_handler.py` 调用夜间时间判断；当前原生接待链路未发现读取该设置。原界面关于该时段必定回复和不转人工的表述没有足够依据，已改为说明适用范围。是否接入、如何和人工接待协作，应由业务侧确认及实测；本轮未更改设置读写。

## 发货规则

当前原生引擎会在相关咨询中将全局发货规则作为默认参考，并优先商品页面专门标注和实际订单物流信息；界面已避免承诺直接采用该规则。真实平台数据和最终模型回答仍需分别验收。
