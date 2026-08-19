import os

from celery import Celery

# 默认使用本地 Redis，实际生产环境应通过 .env 配置
redis_url = os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
result_backend = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")

celery_app = Celery(
    "quant_tasks",
    broker=redis_url,
    backend=result_backend,
    include=["src.core.backtest.tasks"]
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=3600, # 限制每个回测任务最多执行 1 小时
)
