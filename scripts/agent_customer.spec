# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for Agent-Customer
生成命令: pyinstaller scripts/agent_customer.spec
"""

from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent
CORE = PROJECT_ROOT / "core"
# Runtime readers resolve their companion files next to the Python modules.
reception_files = sorted(CORE.glob("reception_*.js")) + sorted(CORE.glob("reception_binary_*.cjs"))

# ================================
# 基础配置
# ================================
a = Analysis(
    [str(PROJECT_ROOT / "app.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=[
        # 图标文件
        (str(PROJECT_ROOT / "icon" / "icon.ico"), "icon"),
        (str(PROJECT_ROOT / "icon" / "vutide_customer_service.ico"), "icon"),
        (str(PROJECT_ROOT / "icon" / "vutide_customer_service.png"), "icon"),
        (str(PROJECT_ROOT / "icon" / "vutide_brand_long.png"), "icon"),
        (str(PROJECT_ROOT / "icon" / "avatars"), "icon/avatars"),
        # 观潮 UI 素材（品牌、英雄横幅、工作台装饰）
        (str(PROJECT_ROOT / "assets"), "assets"),
    ] + [(str(resource), "core") for resource in reception_files],
    hiddenimports=[
        # === PyQt6 & Fluent Widgets ===
        "PyQt6",
        "PyQt6.QtCore",
        "PyQt6.QtGui",
        "PyQt6.QtWidgets",
        "PyQt6.QtWebEngineCore",
        "PyQt6.QtWebEngineWidgets",
        "PyQt6.QtWebChannel",
        "PyQt6.sip",
        "qfluentwidgets",
        "qfluentwidgets.common",
        "qfluentwidgets.components",
        "qfluentwidgets.navigation",
        "qfluentwidgets.window",
        # === AI / Agent ===
        "agno",
        "agno.agent",
        "agno.models",
        "agno.models.openai",
        "agno.knowledge",
        "agno.knowledge.embedder",
        "agno.db",
        "agno.db.sqlite",
        "agno.tools",
        "agno.team",
        "agno.run",
        "agno.team.agent",
        # === 嵌入器 ===
        "openai",
        "openai._base",
        "openai._models",
        "openai._client",
        "tiktoken",
        "tiktoken_ext",
        "tiktoken_ext.openai_public",
        # === 数据库 ===
        "sqlalchemy",
        "sqlalchemy.orm",
        "sqlalchemy.sql",
        "sqlalchemy.dialects.sqlite",
        "lancedb",
        "lancedb.embeddings",
        "lancedb.vector",
        # === 搜索 ===
        "tantivy",
        # === 日志 ===
        "loguru",
        "loguru._logger",
        # === Web / 网络 ===
        "websockets",
        "websockets.client",
        "websockets.server",
        "aiohttp",
        "aiohttp.client",
        "aiohttp.web",
        "aiohttp.websocket",
        "requests",
        "urllib3",
        "charset_normalizer",
        # === 浏览器自动化 ===
        "playwright",
        "playwright._impl",
        "playwright.async_api",
        # === 数据处理 ===
        "pandas",
        "pandas._libs",
        "numpy",
        "numpy.core",
        "numpy._core",
        "openpyxl",
        "openpyxl.cell",
        "openpyxl.workbook",
        "pypdf",
        "docx",
        "docx.document",
        "docx.oxml",
        # === 图像 ===
        "PIL",
        "PIL._imaging",
        "cv2",
        "cv2.cv2",
        # === 异步 ===
        "asyncio",
        "aiofiles",
        # === 工具类 ===
        "pydantic",
        "pydantic.base",
        "pydantic.fields",
        "pydantic.dataclasses",
        "pydantic.v1",
        "pydantic.v1.error_messages",
        "pydantic.v1.fields",
        "volcengine",
        "volcengine.base",
        "volcengine.viking_knowledgebase",
        "volcengine.viking_knowledgebase.Collection",
        "volcengine.viking_knowledgebase.Doc",
        # === 项目内部模块 ===
        "config",
        "core.di_container",
        "core.connection_status",
        "core.cache",
        "core.base_service",
        "database.db_manager",
        "database.models",
        "database.connection_pool",
        "bridge.context",
        "bridge.reply",
        "Message.message",
        "Message.core.queue",
        "Message.core.consumer",
        "Message.core.handlers",
        "Message.handlers.base",
        "Message.handlers.ai_handler",
        "Message.handlers.keyword_handler",
        "Message.handlers.preprocessor",
        "Agent.bot",
        "Agent.CustomerAgent.custom.customer_agent",
        "Agent.CustomerAgent.custom.tool_decorator",
        "Agent.CustomerAgent.custom.session_manager",
        "Agent.CustomerAgent.tools",
        "Channel.channel",
        "Channel.pinduoduo.pdd_channel",
        "Channel.pinduoduo.pdd_message",
        "Channel.pinduoduo.pdd_login",
        "Channel.pinduoduo.utils.base_request",
        "Channel.pinduoduo.utils.API.get_token",
        "Channel.pinduoduo.utils.API.send_message",
        "Channel.pinduoduo.utils.API.get_shop_info",
        "Channel.pinduoduo.utils.API.Set_up_online",
        "Channel.pinduoduo.utils.API.product_manager",
        "Channel.pinduoduo.utils.API.get_user_info",
        "utils.logger_loguru",
        "utils.logger_config",
        "utils.resource_manager",
        "utils.path_utils",
        "utils.runtime_path",
        # === 避免 pydantic v1/v2 冲突 ===
        "pydantic.errors",
        "pydantic.fields",
        "pydantic.main",
        "pydantic.schema",
        "pydantic.types",
        "pydantic.validators",
        "pydantic.class_validators",
        "pydantic.config",
        "pydantic.parse",
        "pydantic.tools",
        "pydantic.utils",
        "pydantic.validators",
        # === rich (for volcengine) ===
        "rich",
        "rich.console",
        "rich.table",
        "rich.progress",
        # === 避免 importlib 静默失败 ===
        "importlib",
        "importlib.util",
        "importlib.abc",
        # === jsonschema (for openapi) ===
        "jsonschema",
        "jsonschema_specifications",
        # === certifi / charset ===
        "certifi",
        "charset_normalizer",
        # === httpx (for openai) ===
        "httpx",
        "httpcore",
    ],
    hookspath=[],
    hooksconfig={},
)

# ================================
# 生成 PYZ（Python 库）
# ================================
pyz = PYZ(a.pure)

# ================================
# 生成 EXE
# ================================
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AgentCustomer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(PROJECT_ROOT / "icon" / "vutide_customer_service.ico"),
    uac_admin=False,
)

# ================================
# 收集所有文件到 dist 目录
# ================================
ocr = Analysis(
    [str(PROJECT_ROOT / "scripts" / "reception_windows_ocr.py")],
    pathex=[str(PROJECT_ROOT)],
)
ocr_worker = EXE(
    PYZ(ocr.pure),
    ocr.scripts,
    ocr.binaries,
    ocr.datas,
    name="VutideOcrWorker",
    console=True,
    upx=False,
)

coll = COLLECT(
    exe,
    ocr_worker,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="AgentCustomer",
)
