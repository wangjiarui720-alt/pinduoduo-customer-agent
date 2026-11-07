# 商品同步账号绑定：业务侧交接（2026-11-07）

## 当前代码证据

- `ui/Knowledge_ui.py::SyncWorker` 保存了启动前的 `pdd_shop_id` 和 `user_id`，但调用 `ProductSyncService.sync_shop_via_browser` 时传入的是本地 `shop_db_id`、同步模式和回调，并未将预期平台店铺及账号绑定传给服务。
- `scripts/extract_product_knowledge.py::load_account` 通过 `SELECT shop_id, user_id, cookies FROM accounts WHERE shop_id=?` 的 `fetchone()` 重新选取账号，没有按预期账号筛选，也没有排序。`database/models.py` 显示一个店铺可以拥有多个账号；该查询返回的 `accounts.shop_id` 是本地外键，不应直接当作平台官方店铺 ID。
- 上述为代码路径审查，没有读取真实账号、cookie 或触发平台同步，也未证明发生过错店操作。UI 在弹窗确认前核验店铺及首账号，可阻止部分过期确认，但不能证明后续子进程实际采用相同账号，亦不能消除检查后的跨进程绑定变更。

## 建议验收契约

由业务侧定义预期平台、官方店铺、账号及绑定版本如何传入并核实，明确多账号选择规则；在启动后台提取及写入前验证实际身份，身份变化、读取失败和结果未知时保持可核验状态。使用隔离数据库覆盖多账号、无账号、账号替换、后台启动前后变更、增量/全量及中断恢复，再在授权测试店铺验收。不要用账号表本地外键推断官方店铺 ID，也不要把任务结束等同于平台同步成功。
