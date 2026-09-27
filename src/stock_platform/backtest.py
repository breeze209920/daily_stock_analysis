"""Single-instrument equity backtesting for platform strategies."""

from __future__ import annotations

import json
import math
import statistics
from typing import Any, Optional

from sqlalchemy import select

from data_provider.equity.base import EquityDataError
from data_provider.equity.service import EquityMarketDataService
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService
from src.stock_platform.models import (
    StockBacktestEquityRecord,
    StockBacktestRunRecord,
    StockBacktestTradeRecord,
    StrategyRecord,
    utcnow_naive,
)
from src.stock_platform.strategy_engine import (
    StrategyEvaluationSession,
    StrategyExecutionError,
    StrategySignal,
)
from src.stock_platform.trading_rules import (
    bar_date_from_epoch,
    block_reason,
    resolve_limits,
)
from src.stock_platform.users import PlatformUser


class BacktestPlatformError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def serialize_backtest_run(row: StockBacktestRunRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "user_id": int(row.user_id),
        "strategy_id": int(row.strategy_id),
        "strategy_version_id": int(row.strategy_version_id) if row.strategy_version_id else None,
        "instrument_id": int(row.instrument_id),
        "timeframe": row.timeframe,
        "start_time": int(row.start_time) if row.start_time else None,
        "end_time": int(row.end_time) if row.end_time else None,
        "initial_capital": float(row.initial_capital or 0.0),
        "fee_rate": float(row.fee_rate or 0.0),
        "slippage_rate": float(row.slippage_rate or 0.0),
        "status": row.status,
        "metrics": _json_object(row.metrics_json),
        "error_message": row.error_message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def serialize_backtest_trade(row: StockBacktestTradeRecord) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "run_id": int(row.run_id),
        "instrument_id": int(row.instrument_id),
        "side": row.side,
        "quantity": float(row.quantity),
        "price": float(row.price),
        "notional": float(row.notional),
        "fee": float(row.fee),
        "realized_pnl": float(row.realized_pnl),
        "timestamp_utc": int(row.timestamp_utc),
        "reason": row.reason,
    }


def serialize_backtest_equity(row: StockBacktestEquityRecord) -> dict[str, Any]:
    return {
        "timestamp_utc": int(row.timestamp_utc),
        "cash": float(row.cash),
        "position_quantity": float(row.position_quantity),
        "close": float(row.close),
        "equity": float(row.equity),
    }


class StockBacktestService:
    def __init__(
        self,
        *,
        database: Optional[StockPlatformDatabase] = None,
        market_data: Optional[EquityMarketDataService] = None,
    ):
        self.db = database or StockPlatformDatabase.get_instance()
        self.market_data = market_data or EquityMarketDataService(database=self.db)
        self.instruments = InstrumentService(self.db)
        self.strategies = StrategyCommandService(self.db)

    def run_backtest(
        self,
        *,
        actor: PlatformUser,
        strategy_id: int,
        timeframe: str = "1D",
        limit: int = 500,
        version_id: Optional[int] = None,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
        initial_capital: float = 100000.0,
        fee_rate: float = 0.0005,
        slippage_rate: float = 0.0005,
        timeout_seconds: float = 5.0,
    ) -> StockBacktestRunRecord:
        if initial_capital <= 0:
            raise BacktestPlatformError("invalid_capital", "Initial capital must be positive")
        if fee_rate < 0 or slippage_rate < 0:
            raise BacktestPlatformError("invalid_cost", "Backtest costs cannot be negative")
        strategy = self.strategies.get_strategy(
            owner_id=int(actor.id),
            strategy_id=int(strategy_id),
        )
        if strategy is None:
            raise BacktestPlatformError(
                "strategy_not_found",
                "Strategy not found",
                status_code=404,
            )
        version = self.strategies.get_version(
            owner_id=int(actor.id),
            strategy_id=int(strategy.id),
            version_id=version_id,
        )
        if version is None:
            raise BacktestPlatformError(
                "strategy_version_missing",
                "Strategy has no runnable version",
            )
        instrument = self.instruments.get_instrument(int(strategy.instrument_id))
        if instrument is None:
            raise BacktestPlatformError(
                "instrument_not_found",
                "Strategy instrument not found",
                status_code=404,
            )
        run = self._create_run(
            actor=actor,
            strategy=strategy,
            version_id=int(version.id),
            instrument_id=int(instrument.id),
            timeframe=timeframe,
            start_time=start_time,
            end_time=end_time,
            initial_capital=initial_capital,
            fee_rate=fee_rate,
            slippage_rate=slippage_rate,
        )
        try:
            bars = self.market_data.get_klines(
                market=instrument.market,
                symbol=instrument.symbol,
                timeframe=timeframe,
                limit=max(2, min(int(limit), 5000)),
                before_time=end_time,
                after_time=start_time,
            )
            if len(bars) < 2:
                raise BacktestPlatformError(
                    "insufficient_bars",
                    "At least two K-line bars are required",
                )
            result = self._simulate(
                run_id=int(run.id),
                code=version.code,
                params=version.parameters_json,
                instrument_id=int(instrument.id),
                market=instrument.market,
                symbol=instrument.symbol,
                bars=bars,
                initial_capital=float(initial_capital),
                fee_rate=float(fee_rate),
                slippage_rate=float(slippage_rate),
                timeout_seconds=float(timeout_seconds),
                name=instrument.name,
            )
            self._complete_run(
                run_id=int(run.id),
                metrics=result["metrics"],
                trades=result["trades"],
                equity=result["equity"],
            )
        except Exception as exc:
            self._fail_run(run_id=int(run.id), error=str(exc))
            if isinstance(exc, (BacktestPlatformError, StrategyExecutionError, EquityDataError)):
                raise
            raise BacktestPlatformError("backtest_failed", str(exc), status_code=500) from exc
        return self.get_run(actor=actor, run_id=int(run.id))

    def get_run(
        self,
        *,
        actor: PlatformUser,
        run_id: int,
    ) -> StockBacktestRunRecord:
        with self.db.session() as session:
            row = session.scalar(
                select(StockBacktestRunRecord).where(
                    StockBacktestRunRecord.id == int(run_id),
                    StockBacktestRunRecord.user_id == int(actor.id),
                )
            )
        if row is None:
            raise BacktestPlatformError(
                "backtest_not_found",
                "Backtest run not found",
                status_code=404,
            )
        return row

    def list_runs(
        self,
        *,
        actor: PlatformUser,
        strategy_id: Optional[int] = None,
        limit: int = 100,
    ) -> list[StockBacktestRunRecord]:
        with self.db.session() as session:
            statement = select(StockBacktestRunRecord).where(
                StockBacktestRunRecord.user_id == int(actor.id)
            )
            if strategy_id is not None:
                statement = statement.where(
                    StockBacktestRunRecord.strategy_id == int(strategy_id)
                )
            statement = statement.order_by(StockBacktestRunRecord.id.desc()).limit(
                max(1, min(int(limit), 500))
            )
            return list(session.scalars(statement).all())

    def get_trades(self, *, run_id: int) -> list[StockBacktestTradeRecord]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(StockBacktestTradeRecord)
                    .where(StockBacktestTradeRecord.run_id == int(run_id))
                    .order_by(StockBacktestTradeRecord.timestamp_utc.asc())
                ).all()
            )

    def get_equity(self, *, run_id: int) -> list[StockBacktestEquityRecord]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    select(StockBacktestEquityRecord)
                    .where(StockBacktestEquityRecord.run_id == int(run_id))
                    .order_by(StockBacktestEquityRecord.timestamp_utc.asc())
                ).all()
            )

    def _create_run(
        self,
        *,
        actor: PlatformUser,
        strategy: StrategyRecord,
        version_id: int,
        instrument_id: int,
        timeframe: str,
        start_time: Optional[int],
        end_time: Optional[int],
        initial_capital: float,
        fee_rate: float,
        slippage_rate: float,
    ) -> StockBacktestRunRecord:
        with self.db.transaction(immediate=True) as session:
            row = StockBacktestRunRecord(
                user_id=int(actor.id),
                strategy_id=int(strategy.id),
                strategy_version_id=int(version_id),
                instrument_id=int(instrument_id),
                timeframe=timeframe,
                start_time=start_time,
                end_time=end_time,
                initial_capital=float(initial_capital),
                fee_rate=float(fee_rate),
                slippage_rate=float(slippage_rate),
                status="running",
                started_at=utcnow_naive(),
            )
            session.add(row)
            session.flush()
            return row

    @staticmethod
    def _tradability_block(
        *,
        market: str,
        symbol: str,
        name: str,
        side: str,
        bar: Any,
        prev_close: Optional[float],
        fill_price: float,
    ) -> Optional[str]:
        """按板块判当日可否成交（涨跌停 / 停牌）；``None`` 表示放行。"""
        up_limit, down_limit = resolve_limits(
            market=market,
            symbol=symbol,
            prev_close=prev_close,
            as_of=bar_date_from_epoch(getattr(bar, "timestamp_utc", None)),
            name=name,
        )
        return block_reason(
            side=side,
            reference_price=fill_price,
            up_limit=up_limit,
            down_limit=down_limit,
            high=getattr(bar, "high", None),
            low=getattr(bar, "low", None),
            volume=getattr(bar, "volume", None),
        )

    def _simulate(
        self,
        *,
        run_id: int,
        code: str,
        params: str,
        instrument_id: int,
        market: str,
        symbol: str,
        bars,
        initial_capital: float,
        fee_rate: float,
        slippage_rate: float,
        timeout_seconds: float,
        name: str = "",
    ) -> dict[str, Any]:
        parameters = _json_object(params)
        cash = float(initial_capital)
        position_quantity = 0.0
        average_entry_price = 0.0
        trades: list[StockBacktestTradeRecord] = []
        equity_rows: list[StockBacktestEquityRecord] = []

        with StrategyEvaluationSession(
            code=code,
            timeout_seconds=timeout_seconds,
        ) as strategy_process:
            for index, bar in enumerate(bars):
                prev_close = float(bars[index - 1].close) if index > 0 else None
                signal = StrategySignal(action="hold")
                if index > 0:
                    signal = strategy_process.evaluate(
                        {
                            "bars": [item.to_dict() for item in bars[max(0, index - 250):index + 1]],
                            "index": index,
                            "position": {
                                "quantity": position_quantity,
                                "average_entry_price": average_entry_price,
                            },
                            "portfolio": {
                                "cash": cash,
                                "equity": cash + position_quantity * bar.close,
                            },
                            "params": parameters,
                        }
                    )

                buy_fill_price = bar.close * (1 + slippage_rate)
                sell_fill_price = bar.close * (1 - slippage_rate)
                if (
                    signal.action == "buy"
                    and cash > 0
                    and self._tradability_block(
                        market=market,
                        symbol=symbol,
                        name=name,
                        side="buy",
                        bar=bar,
                        prev_close=prev_close,
                        fill_price=buy_fill_price,
                    )
                    is None
                ):
                    fill_price = buy_fill_price
                    requested_quantity = signal.quantity
                    if requested_quantity is None and signal.target_percent is not None:
                        requested_quantity = (
                            cash
                            * signal.target_percent
                            * 0.999999
                            / (fill_price * (1 + fee_rate))
                            if fill_price > 0 and 1 + fee_rate > 0
                            else 0.0
                        )
                    quantity = (
                        min(float(requested_quantity), cash / fill_price)
                        if requested_quantity is not None
                        else cash / fill_price
                    )
                    if quantity > 0:
                        notional = quantity * fill_price
                        fee = notional * fee_rate
                        if notional + fee <= cash + 1e-8:
                            cash = max(0.0, cash - notional - fee)
                            total_cost = (
                                average_entry_price * position_quantity + notional
                            )
                            position_quantity += quantity
                            average_entry_price = total_cost / position_quantity
                            trades.append(
                                StockBacktestTradeRecord(
                                    run_id=run_id,
                                    instrument_id=instrument_id,
                                    side="buy",
                                    quantity=quantity,
                                    price=fill_price,
                                    notional=notional,
                                    fee=fee,
                                    timestamp_utc=bar.timestamp_utc,
                                    reason=signal.reason,
                                )
                            )
                elif (
                    signal.action == "sell"
                    and position_quantity > 0
                    and self._tradability_block(
                        market=market,
                        symbol=symbol,
                        name=name,
                        side="sell",
                        bar=bar,
                        prev_close=prev_close,
                        fill_price=sell_fill_price,
                    )
                    is None
                ):
                    fill_price = sell_fill_price
                    quantity = (
                        min(float(signal.quantity), position_quantity)
                        if signal.quantity is not None
                        else position_quantity
                    )
                    notional = quantity * fill_price
                    fee = notional * fee_rate
                    realized = (fill_price - average_entry_price) * quantity - fee
                    cash += notional - fee
                    position_quantity -= quantity
                    if position_quantity <= 1e-12:
                        position_quantity = 0.0
                        average_entry_price = 0.0
                    trades.append(
                        StockBacktestTradeRecord(
                            run_id=run_id,
                            instrument_id=instrument_id,
                            side="sell",
                            quantity=quantity,
                            price=fill_price,
                            notional=notional,
                            fee=fee,
                            realized_pnl=realized,
                            timestamp_utc=bar.timestamp_utc,
                            reason=signal.reason,
                        )
                    )

                equity = cash + position_quantity * bar.close
                equity_rows.append(
                    StockBacktestEquityRecord(
                        run_id=run_id,
                        timestamp_utc=bar.timestamp_utc,
                        cash=cash,
                        position_quantity=position_quantity,
                        close=bar.close,
                        equity=equity,
                    )
                )
        return {
            "trades": trades,
            "equity": equity_rows,
            "metrics": _metrics(
                equity_rows=equity_rows,
                trades=trades,
                initial_capital=initial_capital,
            ),
        }

    def _complete_run(
        self,
        *,
        run_id: int,
        metrics: dict[str, Any],
        trades: list[StockBacktestTradeRecord],
        equity: list[StockBacktestEquityRecord],
    ) -> None:
        with self.db.transaction(immediate=True) as session:
            run = session.get(StockBacktestRunRecord, int(run_id))
            if run is None:
                raise BacktestPlatformError(
                    "backtest_not_found",
                    "Backtest run not found",
                    status_code=404,
                )
            run.status = "completed"
            run.metrics_json = json.dumps(metrics, ensure_ascii=False, sort_keys=True)
            run.finished_at = utcnow_naive()
            session.add_all(trades)
            session.add_all(equity)

    def _fail_run(self, *, run_id: int, error: str) -> None:
        with self.db.transaction(immediate=True) as session:
            run = session.get(StockBacktestRunRecord, int(run_id))
            if run is not None:
                run.status = "failed"
                run.error_message = (error or "Backtest failed")[:4000]
                run.finished_at = utcnow_naive()


def _metrics(
    *,
    equity_rows: list[StockBacktestEquityRecord],
    trades: list[StockBacktestTradeRecord],
    initial_capital: float,
) -> dict[str, Any]:
    equity_values = [row.equity for row in equity_rows]
    final_equity = equity_values[-1] if equity_values else initial_capital
    total_return = final_equity / initial_capital - 1 if initial_capital else 0.0
    returns = [
        equity_values[index] / equity_values[index - 1] - 1
        for index in range(1, len(equity_values))
        if equity_values[index - 1] > 0
    ]
    sharpe = (
        statistics.mean(returns) / statistics.pstdev(returns) * math.sqrt(252)
        if len(returns) > 1 and statistics.pstdev(returns) > 0
        else 0.0
    )
    peak = initial_capital
    max_drawdown = 0.0
    for equity in equity_values:
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = min(max_drawdown, equity / peak - 1)
    sell_trades = [trade for trade in trades if trade.side == "sell"]
    win_count = sum(1 for trade in sell_trades if trade.realized_pnl > 0)
    return {
        "initial_capital": round(initial_capital, 8),
        "final_equity": round(final_equity, 8),
        "total_return": round(total_return, 8),
        "max_drawdown": round(max_drawdown, 8),
        "sharpe_ratio": round(sharpe, 8),
        "trade_count": len(trades),
        "closed_trade_count": len(sell_trades),
        "win_rate": round(win_count / len(sell_trades), 8) if sell_trades else None,
        "total_fee": round(sum(trade.fee for trade in trades), 8),
    }


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
