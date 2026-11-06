# 店铺配置成功写入后的通知生命周期待核查

## 当前契约

`ui/main_ui.py` 将 `ReceptionShopSettingsUI.changed(platform, shop_id)` 连接到原生接待的 `pause_native_scope`。该方法请求暂停对应官方店铺的接待；发出通知或请求不等于平台已确认停止。

## 临时 store 隔离复现

使用 `tests.test_reception_shop_settings_ui.ReceptionShopSettingsUiTests` 的假店铺和临时配置文件，模拟 store 方法完成实际本地写入后，在返回前同步销毁设置页并处理 Qt `DeferredDelete`。三条路径都在隔离进程中正常退出，观察到本地写入已发生、调用返回 `True`，但测试连接的 `changed` 信号计数为 0：

1. `save_settings()`：假源店的商家指令已写入。
2. `copy_preferences()`：假目标店的偏好已写入。
3. `ReceptionShopCopyDialog.copy()` 经 `copy_basic_configuration()`：假目标店已取得基础配置。

对应 `ui/reception_shop_settings.py` 的 `_save_values_once`、`_copy_preferences_once` 和 `build_basic_copy_dialog` 内 `commit_once`：服务返回后若 `sip.isdeleted(self)` 为真，直接返回，未进入正常的界面后处理或 `changed` 发射。该检查避免访问已经销毁的 Qt 对象；不能简单在已销毁对象上发信号。

## 需要业务侧确认

- 确认真实主窗口/设置页销毁时原生接待 host 的生命周期，以及上述同步销毁重入在实际客户端是否可达；本次测试不证明生产频率，也不证明任何真实店铺的接待状态。
- 如 host 可能继续运行，明确由谁负责配置写入与接待暂停请求的可靠对账或生命周期更长的通知；同时处理多目标复制，避免只通知部分店铺。配置写入、通知请求与平台停止结果需分别验证。
- 保留用户草稿、店铺绑定和既有服务接口；不要把本地文件写入成功或 UI 调用返回值视为接待已暂停。未确认写入异常原本不发 `changed` 的语义也应单独明确。

本记录未修改接待服务、数据库或真实账号。
