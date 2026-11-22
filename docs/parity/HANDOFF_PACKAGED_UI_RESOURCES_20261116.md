# 打包版界面素材缺失风险（2026-11-16）

## 证据

`scripts/agent_customer.spec` 的 `Analysis.datas` 当前只列出 `icon/icon.ico` 和 `assets/`。而源码中：

- `ui/reception_shop_setup.py` 通过 `get_resource_path` 加载 `resources/onedesk_ref/images_bg.png`；`ui/native_reception.py` 和 `ui/reception_shop_manager.py` 也使用该目录下的图片。
- `ui/main_ui.py` 和 `ui/Knowledge_ui.py` 从 `icon/onedesk_icons/` 加载导航及删除图标。
- `utils/runtime_path.py` 在冻结环境中先查 `_MEIPASS`，找不到时回退到可执行文件所在目录；这两个目录均未被上述 `datas` 显式加入。

在只含虚构空目录的离屏 Qt 进程中模拟冻结路径，`images_bg.png` 与 `back.png` 两个路径均不存在，`QPixmap` / `QIcon` 均为空。此实验验证缺少资源时的表现，不证明当前真实发行包必然缺失这些文件：构建后复制或安装器另行提供资源的情况尚未核对。

## 交付侧处理建议

检查实际构建及安装产物中两处资源目录、大小写和冻结路径；对照许可后，将运行时确需的资源明确纳入构建或安装步骤。分别以干净虚构配置核验导航、店铺设置背景和图标，避免复制真实配置、数据库及账号资料。重新构建与安装属于构建侧范围，本次没有修改构建脚本、运行打包或替换客户端。
