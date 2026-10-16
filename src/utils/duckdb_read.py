"""``data/warehouse.duckdb`` 只读打开的共享入口（锁争用重试 + 可 grep 的降级告警）。

为什么需要它
    全仓有 20+ 处直接以只读方式打开仓库。DuckDB 是「单写多读」的文件级锁：只要有写方
    （盘后刷新在未设 ``DSA_WAREHOUSE_DB_PATH`` 时直接写线上库，或手工补数脚本），
    只读打开就会抛 ``Could not set lock`` / ``Conflicting lock``。各处原本一律
    ``except Exception`` 静默降级成 ``None`` / ``{}``，使「被写锁挡住」与「本股无数据」
    无法区分——2026-10-07 的 180 只里 156 只静默失败、残缺结果仍被判 active，就是这么来的。

本模块只做两件事，且**不改变调用方语义**
    1. 锁争用时按 ``WAREHOUSE_LOCK_RETRY_ATTEMPTS``（默认 8）与
       ``WAREHOUSE_LOCK_RETRY_BASE_DELAY``（默认 0.5s，指数退避）有界重试；
       **非锁类错误立即抛出**（不掩盖真实故障）。
    2. 放弃时打一条可 grep 的 ``[仓库读取降级]`` 警告，然后**原样抛出**——调用方现有的
       except / fallback 行为完全不变，只是不再无声无息。

    环境变量与 ``scripts/build_daily_warehouse.py`` 的写连接重试**同名同义**，
    一个旋钮同时管住读侧与写侧。
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

LOCK_RETRY_ATTEMPTS = int(os.getenv("WAREHOUSE_LOCK_RETRY_ATTEMPTS", "8") or 8)
LOCK_RETRY_BASE_DELAY = float(os.getenv("WAREHOUSE_LOCK_RETRY_BASE_DELAY", "0.5") or 0.5)


def is_duck_lock_conflict(exc: BaseException) -> bool:
    """是否 DuckDB 文件锁冲突（单写多读：有写方持锁时会挡住只读打开）。

    判定口径与 ``scripts/build_daily_warehouse.py`` 的写侧重试保持一致。
    """
    text = str(exc)
    return "Conflicting lock" in text or "Could not set lock" in text


def open_duckdb_readonly(path: Any) -> Any:
    """以只读方式打开 DuckDB 库文件；锁争用时按指数退避有界重试。

    返回 duckdb 连接，等价于直接以 ``read_only=True`` 建连；非锁类错误立即抛出；
    锁类错误重试耗尽后打降级告警并抛出原始异常。
    """
    import duckdb

    target = str(path)
    name = Path(target).name
    attempts = max(1, LOCK_RETRY_ATTEMPTS)
    last_exc: BaseException | None = None

    for attempt in range(attempts):
        try:
            return duckdb.connect(target, read_only=True)
        except Exception as exc:  # noqa: BLE001 - 先分类，非锁类立刻原样抛出
            if not is_duck_lock_conflict(exc):
                raise
            last_exc = exc
            if attempt == attempts - 1:
                break
            delay = LOCK_RETRY_BASE_DELAY * (2 ** attempt)
            logger.warning(
                "[仓库读取重试] %s 被写连接占用，%.1fs 后重试（第 %d/%d 次）: %s",
                name,
                delay,
                attempt + 1,
                attempts,
                exc,
            )
            time.sleep(delay)

    logger.warning(
        "[仓库读取降级] %s 重试 %d 次仍被写连接占用，本次只读打开失败（调用方将走降级分支）: %s",
        name,
        attempts,
        last_exc,
    )
    raise last_exc  # type: ignore[misc]
