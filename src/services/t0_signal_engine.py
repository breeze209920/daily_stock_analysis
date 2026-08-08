# -*- coding: utf-8 -*-
"""Intelligent T0 Signal Engine for Locked Stocks.

Analyzes active locked stocks to generate T0 support/resistance levels and actions.
"""

import json
import logging
from typing import Dict, Any

from src.agent_core.managers.llm_manager import LLMManager
from src.agent_core.managers.data_source_manager import DataSourceManager
from src.repositories.locked_stock_repo import LockedStockRepository
from src.services.decision_signal_service import DecisionSignalService
from src.storage import DatabaseManager, AlertNotificationRecord

logger = logging.getLogger(__name__)

class T0SignalEngine:
    def __init__(
        self,
        locked_stock_repo: LockedStockRepository = None,
        data_manager: DataSourceManager = None,
        llm_manager: LLMManager = None,
        db_manager: DatabaseManager = None,
        signal_service: DecisionSignalService = None,
    ):
        self.db = db_manager or DatabaseManager.get_instance()
        self.locked_stock_repo = locked_stock_repo or LockedStockRepository(self.db)
        self.data_manager = data_manager or DataSourceManager()
        self.llm_manager = llm_manager or LLMManager()
        self.signal_service = signal_service or DecisionSignalService(db_manager=self.db)

    async def generate_signals_for_locked_stocks(self) -> int:
        """Scan all active locked stocks and generate T0 signals."""
        active_stocks = self.locked_stock_repo.list_locked_stocks(status='active')
        if not active_stocks:
            logger.info("No active locked stocks to generate signals for.")
            return 0

        await self.llm_manager.initialize()

        ts_codes = [ls.code for ls in active_stocks]
        realtime_data, _ = await self.data_manager.get_realtime_quotes(ts_codes=ts_codes)

        count = 0
        for ls in active_stocks:
            quote = realtime_data.get(ls.code) if realtime_data else None
            if not quote:
                continue

            try:
                await self._process_stock(ls, quote)
                count += 1
            except Exception as e:
                logger.error(f"Failed to generate T0 signal for {ls.code}: {e}")

        return count

    async def _process_stock(self, locked_stock, quote: Dict[str, Any]):
        prompt = f"""
请作为专业量化分析师，对股票 {locked_stock.code} 进行盘中 T0 机会分析。
当前价格: {quote.get('price')}
今日涨跌幅: {quote.get('change_percent')}%
开盘价: {quote.get('open')}
最高价: {quote.get('high')}
最低价: {quote.get('low')}
成交量: {quote.get('volume')}

基于上述日内数据，请输出 JSON 格式的做T建议。必须包含以下字段：
{{
  "action": "buy" | "sell" | "reduce" | "hold" | "add",
  "action_label": "中文操作标签(如：逢低吸纳, 高抛做T, 观望)",
  "entry_low": 第一支撑位(浮点数),
  "entry_high": 第一压力位(浮点数),
  "target_price": T0目标平仓价(浮点数),
  "stop_loss": 日内止损价(浮点数),
  "confidence": 0-1之间的置信度(浮点数),
  "reason": "判断依据说明"
}}
仅输出合法的 JSON 字符串，不要有 markdown 标记。
"""
        messages = [{"role": "user", "content": prompt}]
        response = await self.llm_manager.chat(messages=messages, temperature=0.1)
        content = response["choices"][0]["message"]["content"]

        try:
            if content.startswith("```json"):
                content = content[7:]
            if content.endswith("```"):
                content = content[:-3]

            result = json.loads(content.strip())
        except Exception as e:
            logger.error(f"Failed to parse LLM JSON for {locked_stock.code}: {e}")
            return

        signal_payload = {
            "stock_code": locked_stock.code,
            "market": locked_stock.market,
            "source_type": "agent",
            "trigger_source": "intelligent_t0",
            "action": result.get("action", "hold"),
            "action_label": result.get("action_label", "观望"),
            "entry_low": float(result.get("entry_low", 0)),
            "entry_high": float(result.get("entry_high", 0)),
            "target_price": float(result.get("target_price", 0)),
            "stop_loss": float(result.get("stop_loss", 0)),
            "confidence": float(result.get("confidence", 0.5)),
            "reason": result.get("reason", ""),
            "horizon": "intraday",
            "market_phase": "intraday",
            "status": "active"
        }

        self.signal_service.create_signal(signal_payload)

        # If actionable, create a notification
        action = result.get("action", "hold")
        if action in ["buy", "sell", "reduce", "add"]:
            with self.db.get_session() as session:
                notif = AlertNotificationRecord(
                    trigger_id=0,
                    channel="web",
                    diagnostics=json.dumps({
                        "title": f"{locked_stock.code} T0 {result.get('action_label')}",
                        "content": result.get("reason"),
                        "level": 2 if action in ["buy", "add"] else 1
                    }, ensure_ascii=False),
                    success=False
                )
                session.add(notif)
                session.commit()
