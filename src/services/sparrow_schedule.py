# -*- coding: utf-8 -*-
"""
===================================
麻雀战法尾盘自动跑池调度
===================================

每日 A 股尾盘（默认 14:45）自动执行确定性筛选：
1. 校验交易日（非交易日跳过）
2. 提交麻雀战法筛选任务（复用 ScreeningService 的确定性流水线）
3. 等待任务完成后读取 final_stocks
4. 推送通知（可选）并落库供个股栏「今日推荐」展示

设计约束：
- 全程在独立事件循环 + 独立 Motor 客户端中执行（与 FastAPI 主 loop 隔离，
  避免 "Future attached to a different loop"）；
- 调度器回调为同步函数，本模块内部用 asyncio.run 包装。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# 等待筛选任务完成的超时与轮询间隔（秒）
SPARROW_SCREEN_WAIT_TIMEOUT_SECONDS = 300
SPARROW_SCREEN_POLL_INTERVAL_SECONDS = 5


def _today_is_trading_day() -> bool:
    """判断今天是否为 A 股交易日；日历异常时 fail-open 按交易日处理。"""
    try:
        from src.core.trading_calendar import is_market_open
        from src.services.pre_market_service import _cn_now

        return bool(is_market_open("cn", _cn_now().date()))
    except Exception as exc:  # noqa: BLE001 - 交易日历不可用时按交易日继续
        logger.warning("[SparrowSchedule] 交易日判断失败，按交易日处理: %s", exc)
        return True


def _build_notification_text(payload: Dict[str, Any]) -> str:
    """把筛选结果转成可推送的 Markdown 文本。"""
    regime = payload.get("market_regime") or {}
    final_stocks = payload.get("final_stocks") or []
    lines = [
        "🐦 **麻雀战法 · 尾盘低吸候选**",
        "",
        f"大盘环境：{regime.get('label', '未知')}（{regime.get('position', '')}）",
        f"精选 {len(final_stocks)} 只候选：",
        "",
    ]
    for idx, stock in enumerate(final_stocks, start=1):
        tc = (stock.get("sparrow") or {}).get("trade_card") or {}
        signal = (stock.get("sparrow") or {}).get("signal", "")
        signal_icon = "🟢" if signal == "buy" else "🔵"
        buy_text = (
            f"买入区间 {tc.get('buy_price_low')}~{tc.get('buy_price_high')}"
            if tc
            else "等待尾盘确认"
        )
        tp_text = (
            f"止盈 {tc.get('take_profit_price')}（+{tc.get('take_profit_pct')}%）"
            if tc
            else ""
        )
        sl_text = f"止损 {tc.get('stop_loss_price')}（破成本离场）" if tc else ""
        lines.append(
            f"{idx}. {signal_icon} {stock.get('name') or stock.get('code')}（{stock.get('code')}）"
            f" | {buy_text}"
            + (f" | {tp_text}" if tp_text else "")
            + (f" | {sl_text}" if sl_text else "")
        )
    if not final_stocks:
        lines.append("本次无符合纪律的候选，保持空仓观望，不强行交易。")
    lines.extend(["", "心法：不贪连板，不恋行情；尾盘低吸，次日套利；小利即走，严止损盈。"])
    return "\n".join(lines)


def _send_notification(payload: Dict[str, Any], today: str) -> bool:
    """推送筛选结果（带按日去重），返回是否至少一个渠道成功。"""
    try:
        from src.notification import get_notification_service

        text = _build_notification_text(payload)
        service = get_notification_service()
        return bool(
            service.send(
                text,
                dedup_key=f"sparrow_screen_{today}",
                cooldown_key=f"sparrow_screen_{today}",
            )
        )
    except Exception as exc:  # noqa: BLE001 - 通知失败不影响筛选落库
        logger.warning("[SparrowSchedule] 通知推送失败: %s", exc)
        return False


async def _run_scheduled_once_async(
    *,
    notify: bool,
    custom_instructions: Optional[str],
) -> Dict[str, Any]:
    """独立事件循环内的完整执行：建任务 → 跑流水线 → 完成/失败。"""
    from motor.motor_asyncio import AsyncIOMotorClient

    from src.agent_core.settings import settings
    from src.services.screening_service import ScreeningService

    client = AsyncIOMotorClient(
        settings.mongo.url,
        serverSelectionTimeoutMS=settings.mongo.server_selection_timeout_ms,
    )
    db = client[settings.mongo.database]
    try:
        service = ScreeningService()
        task_id = uuid.uuid4().hex
        created_at = datetime.utcnow()
        await db.screening_tasks.insert_one({
            "_id": task_id,
            "status": "pending",
            "created_at": created_at,
            "direction": "sparrow",
            "strategy": "sparrow_playbook",
            "strategy_name": "麻雀战法",
            "trigger": "scheduled",
            "custom_instructions": custom_instructions,
            "model_type": None,
            "prompt_ids": [],
            "steps": [],
        })
        logger.info("[SparrowSchedule] 任务 %s 已创建，开始尾盘确定性筛选", task_id)
        payload = await service._run_sparrow_screening_async(
            task_id=task_id,
            db=db,
            loop=asyncio.get_running_loop(),
            custom_instructions=custom_instructions,
        )
        logger.info("[SparrowSchedule] 任务 %s 完成: status=%s", task_id, payload.get("status"))
        return payload
    finally:
        client.close()


def run_sparrow_screen_scheduled(
    *,
    notify: bool = True,
    custom_instructions: Optional[str] = None,
) -> Dict[str, Any]:
    """每日尾盘自动跑麻雀战法（同步入口，供调度器/CLI/脚本调用）。

    Returns:
        dict: 任务状态与结果摘要；非交易日返回 {"status": "skipped_not_trading_day"}。
    """
    try:
        from src.services.pre_market_service import _cn_now

        today = _cn_now().strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001 - 极端情况下回退系统时间
        today = datetime.now().strftime("%Y-%m-%d")
    if not _today_is_trading_day():
        logger.info("[SparrowSchedule] %s 非交易日，跳过麻雀战法尾盘自动跑池", today)
        return {"status": "skipped_not_trading_day", "date": today}

    try:
        payload = asyncio.run(
            _run_scheduled_once_async(
                notify=notify,
                custom_instructions=custom_instructions,
            )
        )
    except Exception as exc:  # noqa: BLE001 - 调度器要求单次失败不拖垮整个循环
        logger.exception("[SparrowSchedule] 尾盘自动跑池失败: %s", exc)
        return {"status": "failed", "error": str(exc), "date": today}

    if payload.get("status") == "completed" and notify:
        _send_notification(payload, today)

    return {
        "status": payload.get("status"),
        "date": today,
        "direction": "sparrow",
        "final_stock_count": len(payload.get("final_stocks") or []),
        "market_regime": payload.get("market_regime"),
    }


if __name__ == "__main__":
    # 手动触发一次：python -m src.services.sparrow_schedule
    logging.basicConfig(level=logging.INFO)
    result = run_sparrow_screen_scheduled(notify=True)
    print(result)
