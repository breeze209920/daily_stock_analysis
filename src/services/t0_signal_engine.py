# -*- coding: utf-8 -*-
"""Intelligent T0 Signal Engine for Locked Stocks.

Analyzes active locked stocks to generate T0 support/resistance levels and actions.
"""

import json
import logging
from typing import TYPE_CHECKING, Any, Dict

from data_provider.base import DataFetcherManager
from src.repositories.locked_stock_repo import LockedStockRepository
from src.services.decision_signal_service import DecisionSignalService
from src.services.t0_engine import (
    DEFAULT_SIGNAL_CONFIDENCE,
    ENTRY_BAND_PCT,
    STOP_LOSS_PRICE_PCT,
    TARGET_PRICE_PCT,
    T0Engine,
)
from src.storage import AlertNotificationRecord, DatabaseManager

if TYPE_CHECKING:
    from src.agent_core.managers.data_source_manager import DataSourceManager

logger = logging.getLogger(__name__)

class T0SignalEngine:
    def __init__(
        self,
        locked_stock_repo: LockedStockRepository = None,
        data_manager: "DataSourceManager" = None,
        db_manager: DatabaseManager = None,
        signal_service: DecisionSignalService = None,
    ):
        self.db = db_manager or DatabaseManager.get_instance()
        self.locked_stock_repo = locked_stock_repo or LockedStockRepository(self.db)
        if data_manager is None:
            # 延迟导入：DataSourceManager 会连带拉起整条 src.agent_core 链（约 2s），
            # 本引擎只在真正生成 T0 信号时才需要它。
            from src.agent_core.managers.data_source_manager import DataSourceManager

            data_manager = DataSourceManager()
        self.data_manager = data_manager
        self.signal_service = signal_service or DecisionSignalService(db_manager=self.db)

        self.t0_engine = T0Engine()
        self._fetcher = None  # lazy init to avoid import-time side effects

    async def generate_signals_for_locked_stocks(self) -> int:
        """Scan all active locked stocks and generate T0 signals."""
        active_stocks = self.locked_stock_repo.list_locked_stocks(status='active')
        if not active_stocks:
            logger.info("No active locked stocks to generate signals for.")
            return 0

        # LLM initialization removed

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
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.error(f"Failed to generate T0 signal for {ls.code}: {e}")

        return count

    async def _process_stock(self, locked_stock, quote: Dict[str, Any]):
        try:
            if self._fetcher is None:
                self._fetcher = DataFetcherManager()
            # 同步调用，可以使用 asyncio.to_thread 如果阻塞过长
            df_1m = self._fetcher.get_minute_data(locked_stock.code, days=2, interval='1m')
            df_daily = self._fetcher.get_daily_data(locked_stock.code, days=30)
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"T0Engine: failed to fetch data for {locked_stock.code}: {e}")
            return
            
        if df_1m is None or df_1m.empty:
            logger.warning(f"T0Engine: no minute data for {locked_stock.code}")
            return
            
        daily_support = None
        daily_resistance = None
        if df_daily is not None and not df_daily.empty:
            from src.core.kline_predictor import KLinePredictor
            predictor = KLinePredictor()
            signal_res = predictor.evaluate_signal(df_daily)
            support_levels = signal_res.get("support_levels", [])
            resistance_levels = signal_res.get("resistance_levels", [])
            if support_levels:
                daily_support = support_levels[-1]  # closest support
            if resistance_levels:
                daily_resistance = resistance_levels[0] # closest resistance
            
        signal, details = self.t0_engine.analyze_t0_signal(
            df_1m, 
            current_position_price=locked_stock.locked_price,
            daily_support=daily_support,
            daily_resistance=daily_resistance
        )

        # ── 融合早盘集合竞价量能五大形态与入场权重 ──
        from src.services.call_auction_service import CallAuctionService
        auction_service = CallAuctionService()
        auction_eval = auction_service.evaluate_auction(locked_stock.code, quote_data=quote)

        # 若竞价出现卖单暴增或高位诱多，对早盘做多信号触发一票否决风控
        if signal == "T0_BUY" and auction_eval.get("pattern_code") in ["sell_dump_auction", "bull_trap_auction"]:
            logger.info(f"T0Engine: {locked_stock.code} 命中竞价防守形态【{auction_eval.get('pattern_label')}】，触发早盘入场一票否决")
            signal = "HOLD"
            details["reason"] = f"竞价风控拦截：{auction_eval.get('pattern_label')}（{auction_eval.get('reason')}）"

        if signal == "HOLD":
            return
            
        # Map signal to action
        action_map = {
            "T0_BUY": "buy",
            "T0_SELL": "sell",
            "T0_STOP": "sell"
        }
        
        action_label_map = {
            "T0_BUY": "逢低吸纳",
            "T0_SELL": "高抛做T",
            "T0_STOP": "止损出局"
        }
        
        # vwap 可能为 None（如数据不足），需安全回退
        fallback_price = float(quote.get("price") or 0)
        vwap_price = float(details.get("vwap") or fallback_price or 1)

        # 融合竞价加权置信度与理由
        base_confidence = DEFAULT_SIGNAL_CONFIDENCE
        if signal == "T0_BUY" and auction_eval.get("pattern_code") in ["limit_up_auction", "steady_growth_auction"]:
            base_confidence = min(0.98, base_confidence + 0.1)

        final_reason = details.get("reason", "")
        if auction_eval.get("pattern_label"):
            final_reason = f"【竞价态势: {auction_eval.get('pattern_label')}】{final_reason}"

        result = {
            "action": action_map.get(signal, "hold"),
            "action_label": action_label_map.get(signal, "观望"),
            "entry_low": vwap_price * (1 - ENTRY_BAND_PCT),
            "entry_high": vwap_price * (1 + ENTRY_BAND_PCT),
            "target_price": vwap_price * (1 + TARGET_PRICE_PCT),
            "stop_loss": vwap_price * (1 - STOP_LOSS_PRICE_PCT),
            "confidence": base_confidence,
            "reason": final_reason,
        }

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
