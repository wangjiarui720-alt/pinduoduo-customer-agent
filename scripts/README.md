# Agent-Customer 构建脚本使用指南

本文档介绍 `scripts/` 目录下各个构建和使用脚本的详细功能和使用方法。

## 📁 目录结构

```
scripts/
├── __pycache__/          # Python 缓存目录
├── build_exe.py          # 完整打包脚本（功能丰富）
├── build_win_exe.py      # 简化打包脚本（快速构建）
├── install_playwright.py # Playwright 浏览器安装脚本
├── version_info.txt      # Windows 可执行文件版本信息
└── README.md             # 本使用说明文档
```

## 🛠️ 脚本详细说明

### 1. build_exe.py - 完整打包脚本

**功能描述：**
使用 PyInstaller 将项目打包成独立的 Windows 可执行文件，支持完整的企业级打包功能。

**主要特性：**
- ✅ 自动设置 Python 虚拟环境
- ✅ 依赖检查和环境验证
- ✅ 支持发布和调试模式
- ✅ 自动创建分发包文件
- ✅ 生成 NSIS 安装包脚本
- ✅ 支持清理构建缓存
- ✅ 详细的错误处理和日志

**使用方法：**

```bash
# 基本用法
python scripts/build_exe.py

# 完整参数列表
python scripts/build_exe.py [选项]
```

**支持的参数：**
```bash
--python VERSION     # Python 版本，默认 3.11
--mode MODE          # 构建模式：release(默认) 或 debug
--clean              # 构建前清理缓存文件
--installer          # 生成 NSIS 安装包脚本
--check-only         # 仅检查依赖，不执行构建
```

**使用示例：**

```bash
# 标准构建
python scripts/build_exe.py

# 调试模式构建
python scripts/build_exe.py --mode debug

# 清理后重新构建
python scripts/build_exe.py --clean

# 生成安装包脚本
python scripts/build_exe.py --installer

# 仅检查依赖
python scripts/build_exe.py --check-only

# 完整构建流程（推荐）
python scripts/build_exe.py --clean --installer
```

**输出文件：**
- `dist/AgentCustomer.exe` - 主程序
- `dist/temp/` - 临时文件目录
- `dist/README.txt` - 用户说明
- `dist/run.bat` - Windows 批处理启动脚本
- `dist/config.json` - 配置文件模板
- `installer.nsi` - NSIS 安装包脚本（如果使用 --installer）

**前置要求：**
- 安装 `uv` 包管理器
- Windows 操作系统
- 项目根目录必须包含：
  - `app.py`
  - `config.json`
  - `icon/icon.ico`
  - `scripts/agent_customer.spec` (当前不存在，需要创建)
  - `requirements.txt`

---

### 2. build_win_exe.py - 简化打包脚本

**功能描述：**
快速构建 Windows 可执行文件的简化版本，适合快速测试和开发。

**主要特性：**
- ⚡ 快速构建，最小化配置
- 🔧 基础环境检查
- 📦 外置浏览器模式（减小包体积）

**使用方法：**

```bash
# 基本构建
python scripts/build_win_exe.py

# 指定 Python 版本
python scripts/build_win_exe.py --python 3.11
```

**输出文件：**
- `dist/AgentCustomer.exe` - 可执行文件

**前置要求：**
- 安装 `uv` 包管理器
- 项目基础依赖文件

---

### 3. install_playwright.py - Playwright 浏览器安装脚本

**功能描述：**
自动安装 Playwright 浏览器二进制文件和系统依赖，支持开发和打包环境。

**主要特性：**
- 🌐 自动安装 Chromium 和 Firefox
- 🔧 安装系统依赖
- ✅ 安装验证和测试
- 📂 智能路径检测

**使用方法：**

```bash
# 安装所有浏览器
python scripts/install_playwright.py
```

**安装内容：**
1. **Chromium 浏览器** - 主要用于 Web 自动化
2. **Firefox 浏览器** - 备用浏览器选择
3. **系统依赖** - 浏览器运行所需的系统库

**安装路径：**
- 开发环境：`.browsers/`
- 打包环境：可执行文件同目录的 `ms-playwright/`

**验证功能：**
脚本会自动测试浏览器是否能正常启动并访问网页。

---

### 4. verify_delivery.py - 交付自检

**功能描述：**
一条命令确认这台机器能不能把应用跑起来。只读检查，不修改任何数据。

**检查项：**
- Python 版本（>= 3.11）与关键第三方依赖可导入
- `config.json` 是否存在、顶层配置是否齐全、`llm.api_key` 是否已填
- 数据库与核心表是否就绪，各店知识规模、人工待办数量
- 商品知识空壳数量（只有名称/价格的条目不会被当作事实注入）
- Playwright chromium 是否可用（登录刷新与商品知识同步依赖它）

**使用方法：**

```bash
python -X utf8 scripts/verify_delivery.py
```

输出形如：

```text
[PASS] Python 版本   3.11.9
[PASS] 依赖导入        10 个关键包可用
[PASS] 配置文件        7 个顶层配置齐全
[PASS] 模型密钥        已配置
[PASS] 数据库         channel_shop.db | 店铺 21 | 启用案例 1423 | 人工待办 0
[PASS] 商品知识        按店: shop10=10, shop15=370
[WARN] 商品知识空壳      250 条只有名称/价格，不会被当作事实注入
[PASS] Playwright  chromium: chrome-win64
```

存在 `FAIL` 时退出码为 1，可直接接入交付验收脚本；`WARN` 不阻断。

---

### 5. extract_product_knowledge.py - 商品知识批量提取

**功能描述：**
从拼多多商家后台（mms）批量抓取商品属性与规格库存，用 LLM 压缩成客服知识（FAQ 结构）写入 `product_knowledge`。用于店铺商品知识为空、或需要刷新时。

**原理：**
- 用 `accounts` 表的 cookies 在独立 Playwright 上下文登录 mms（不碰应用会话）
- 商品列表页提取 goods_id → 详情页读 DOM（页面自己生成 anti-content，无需逆向接口）
- 详情页就绪判定：含「商品属性」或「规格与库存」（卖家常不填属性栏）
- LLM 输出固定的 FAQ 格式（`## 分节` + `问法：/答案：`），与 `KnowledgeService._rank_product_faq_content` 的切片结构对齐

**使用方法：**

```bash
# 列出待处理商品（dry run）
python -X utf8 scripts/extract_product_knowledge.py 21 --dry

# 提取该店最多 20 个商品的知识（跳过已有）
python -X utf8 scripts/extract_product_knowledge.py 21

# 提取 50 个
python -X utf8 scripts/extract_product_knowledge.py 21 50

# 忽略已有知识，全部重抓
python -X utf8 scripts/extract_product_knowledge.py 21 50 --all
```

**参数：**
- `shop_db_id`（必填）：店铺内部 ID（`accounts.shop_id` / `shops` 表的 shop_id 列）
- `max_goods`（可选，默认 20）：本次最多处理多少个商品
- `--dry`：只列出待处理 goods_id，不抓取
- `--all`：忽略已有知识，全部重抓

**输出：**
- 写入 `product_knowledge` 表（`extracted_content` 为 FAQ 结构）
- 运行报告：`runtime/product_knowledge_extract_<店ID>_<时间>.json`
- Playwright 会话目录：`runtime/_pw_kb_profile_<店ID>/`

**注意：**
- cookies 过期时脚本会直接报「会话失效」，需先在应用内重新登录该店铺
- 单个商品约 30~60 秒（含页面加载与 LLM 调用），请勿在应用重启期间运行

---

### 6. version_info.txt - 版本信息配置

**功能描述：**
Windows 可执行文件的版本信息配置文件，用于 PyInstaller 打包。

**包含信息：**
- 公司名称：Agent-Customer
- 文件描述：电商AI客服助手
- 版本号：0.1.0.0
- 版权信息：Copyright (C) 2025 Agent-Customer Team
- 产品名称：Agent-Customer

**修改方法：**
如需修改版本信息，请编辑相应字段：
```python
StringStruct(u'FileVersion', u'0.1.0.0'),  # 修改版本号
StringStruct(u'CompanyName', u'你的公司名'),  # 修改公司名
```

---

## 🔄 构建流程推荐

### 开发阶段
```bash
# 1. 首次设置
python scripts/install_playwright.py

# 2. 快速测试构建
python scripts/build_win_exe.py
```

### 发布阶段
```bash
# 1. 检查依赖
python scripts/build_exe.py --check-only

# 2. 完整构建
python scripts/build_exe.py --clean --installer

# 3. 生成安装包（使用 NSIS）
# 打开 installer.nsi 文件，使用 NSIS 编译器生成安装包
```

### 调试阶段
```bash
# 调试模式构建
python scripts/build_exe.py --mode debug --clean
```

---

## ⚠️ 注意事项

### 依赖问题
- 确保所有必要的文件都存在于项目根目录
- `agent_customer.spec` 文件当前不存在，需要先创建
- 网络连接问题可能影响 Playwright 浏览器下载

### 构建问题
- 构建过程可能需要几分钟时间
- 如果构建失败，尝试使用 `--clean` 参数清理缓存
- 杀毒软件可能误报，需要添加白名单

### 平台支持
- 构建脚本主要针对 Windows 平台设计
- 在其他平台运行可能需要修改路径和命令

### 包大小
- 外置浏览器模式可显著减小可执行文件体积
- 用户需要单独安装浏览器或使用系统浏览器

---

## 🛠️ 故障排除

### 常见错误及解决方案

**1. uv 命令未找到**
```bash
# 解决方案：安装 uv
pip install uv
```

**2. 找不到 agent_customer.spec 文件**
```bash
# 需要先创建 PyInstaller spec 文件
# 可以使用以下命令生成模板：
pyi-makespec app.py --onefile --windowed --name AgentCustomer
```

**3. Playwright 浏览器安装失败**
```bash
# 检查网络连接
# 手动设置代理（如果需要）
set PLAYWRIGHT_DOWNLOAD_HOST=https://playwright.azureedge.net
python scripts/install_playwright.py
```

**4. 构建失败：找不到图标文件**
```bash
# 确保图标文件存在
icon/icon.ico
```

**5. 可执行文件运行报错**
```bash
# 检查依赖是否完整
# 使用调试模式查看详细错误
python scripts/build_exe.py --mode debug
```

---

## 📝 开发者信息

- **项目名称：** Agent-Customer
- **版本：** 0.1.0
- **描述：** 电商AI客服助手
- **主要技术栈：** Python, PyQt6, Playwright, OpenAI, LanceDB

---

## 📞 技术支持

如果遇到问题：
1. 查看本文档的故障排除部分
2. 检查项目的 GitHub Issues
3. 提交新的 Issue 并包含详细错误信息

---

*最后更新：2025年12月*