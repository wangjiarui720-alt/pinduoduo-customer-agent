# 多多智能客服｜F 盘运行说明

当前正式运行目录：

`F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent`

## 启动

双击目录内的 `start_all.bat`，或运行 `start_local.bat`。

这两个启动脚本都会使用当前目录的 `.venv`，并以相对路径读取配置、SQLite、日志、浏览器运行环境和登录数据。

## 已迁移内容

- 全部源代码、测试和 UI 文件
- `config.json` 与知识库
- SQLite 数据库、客户聊天记录和 Inbox
- `logs`、`runtime`、`temp`
- `.browsers` Playwright 浏览器运行环境
- `user_data` 浏览器登录数据
- `.venv` Python 虚拟环境
- Git 历史和未提交改动

## 注意

启动后如显示 `AUTH_EXPIRED`，表示平台登录会话本身已过期，需要在 F 盘运行的程序中重新扫码；这不代表迁移丢失聊天记录。

C 盘原目录的项目内容已保留在 `C:\Users\Administrator\pinduoduo-customer-agent.C_BACKUP_20261011` 作为回滚备份；原路径仅保留 Git 元数据，避免影响当前工作区。不要再从 C 盘旧路径启动。
