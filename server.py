# -*- coding: utf-8 -*-
"""
===================================
Daily Stock Analysis - FastAPI 后端服务入口
===================================

职责：
1. 提供 RESTful API 服务
2. 配置 CORS 跨域支持
3. 健康检查接口
4. 托管前端静态文件（生产模式）

启动方式：
    python server.py                 # 生产语义（reload 默认关闭）
    API_PORT=8001 python server.py   # 自定义端口

    本地开发热重载（勿用于生产）：
    SERVER_RELOAD=1 python server.py

    或使用 main.py:
    python main.py --serve-only      # 仅启动 API 服务
    python main.py --serve           # API 服务 + 执行分析
"""

import logging

from src.config import get_config, setup_env
from src.logging_config import setup_logging

# 初始化环境变量与日志
setup_env()

config = get_config()
level_name = (config.log_level or "INFO").upper()
level = getattr(logging, level_name, logging.INFO)

setup_logging(
    log_prefix="api_server",
    console_level=level,
    extra_quiet_loggers=['uvicorn', 'fastapi'],
)

# 从 api.app 导入应用实例
from api.app import app  # noqa: E402

# 导出 app 供 uvicorn 使用
__all__ = ['app']


if __name__ == "__main__":
    import os

    import uvicorn

    # 审计 M15：此前硬编码 host=0.0.0.0、port=8000、reload=True —— 误用
    # `python server.py` 上生产即以 watch 模式运行（文件监听开销 + 代码变更即
    # 重启 + reload 进程模型）。现与 main.py 的启动语义对齐：
    # - host/port 可经 API_HOST/API_PORT 覆盖（默认维持 0.0.0.0:8000 兼容）；
    # - reload **默认关闭**（生产语义，且带上 main.py 同款 keep-alive/优雅关闭
    #   参数）；本地开发需热重载时显式设 SERVER_RELOAD=1 并打提醒日志。
    host = os.getenv("API_HOST", "0.0.0.0")
    port = int(os.getenv("API_PORT", "8000") or 8000)
    reload = os.getenv("SERVER_RELOAD", "").strip().lower() in ("1", "true", "yes")

    if reload:
        logging.getLogger(__name__).warning(
            "[server] SERVER_RELOAD 已开启：watch 模式仅供本地开发，请勿用于生产"
        )

    # 单实例保护：避免与 run_server_guard 托管的实例或手工 --serve-only 实例
    # 同时监听同一端口（Windows 下 0.0.0.0 与 127.0.0.1 可并存），导致两个进程
    # 争用同一批 SQLite 文件（database is locked）与内存翻倍。
    from src.utils.single_instance import acquire_port_lock

    instance_lock = acquire_port_lock(port)
    if instance_lock is None:
        logging.getLogger(__name__).error(
            "[server] 端口 %s 已有另一个 API 服务实例在运行（data/.server_%s.lock 被占用），拒绝重复启动",
            port,
            port,
        )
        raise SystemExit(1)

    uvicorn.run(
        "server:app",
        host=host,
        port=port,
        reload=reload,
        timeout_keep_alive=75,
        timeout_graceful_shutdown=3,
    )
