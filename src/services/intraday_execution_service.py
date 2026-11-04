# -*- coding: utf-8 -*-
"""
分钟级动态预测执行服务 (Intraday Execution Service) v1.0
========================================================

将 IntradayQuantEngine 的分钟级方向预测落地为「可执行信号 + 盘中监控」：

1. 交易日盘中窗口内（默认 09:30-11:30 / 13:00-15:00）按固定间隔轮询盯盘池；
2. 盯盘池 = 锁仓（locked_stocks, active）+ INTRADAY_WATCH_CODES 环境变量扩展；
3. 对每只标的拉取 1m/5m K线 + 实时行情，运行引擎预测，按执行纪律生成信号：
   - entry_buy       引擎 strong_buy/buy 且未持仓、RR≥门槛、窗口≤14:50
   - exit_stop       持仓且现价触及止损位
   - exit_take_profit 持仓且现价触及目标位
   - exit_signal     引擎转空（sell/strong_sell）且持仓
   - reduce          引擎偏空（watch）且持仓 → 减仓提示
4. 信号落库（intraday_execution_signals，按 code+signal_type+trade_date 去重）
   并推送通知（route_type=intraday，进程内指纹冷却避免刷屏）。

设计约束：
- 执行纪律 > 信号强度：止损/止盈/冷却优先；
- 全部使用确定性规则，无 LLM 依赖，毫秒级计算，轮询间隔可配置；
- 交易日/时段判断失败时 fail-open 为可执行，由数据可用性兜底。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

from src.data.stock_mapping import STOCK_NAME_MAP
from src.repositories.strategy_params_repo import StrategyParamsRepo
from src.services.t0_engine import SETTLEMENT_START_HHMM
from src.utils.data_processing import env_int, safe_json_loads

logger = logging.getLogger(__name__)

# ── 默认执行参数（环境变量可覆盖）────────────────────────────────────────
DEFAULT_POLL_INTERVAL_SECONDS = 60        # 盘中轮询间隔（秒）
DEFAULT_KLINE_INTERVAL = "1m"             # 盯盘K线粒度（支持 1m/5m；秒级需接入 tick 推送源）
DEFAULT_HORIZON_BARS = 5                  # 预测未来K线根数（1m 即约5分钟）
DEFAULT_STOP_PCT = 1.5                    # 持仓止损百分比（跌破买入价 N% 触发离场）
DEFAULT_TAKE_PROFIT_PCT = 1.5             # 持仓止盈百分比
DEFAULT_ENTRY_SLIP_PCT = 0.3              # 入场滑点区间上限（%）
DEFAULT_ENTRY_MIN_SCORE = 70.0           # 入场最低评分（阶段二归因：60-70 档 5m 实际上涨率仅 37.7%，负期望）
DEFAULT_ENTRY_VOL_RATIO = 1.2            # 入场量比门槛（末根量/前5根均量，追涨需放量确认）
DEFAULT_EXIT_VOL_RATIO = 2.0             # 放量离场阈值（放量下跌触发减仓警报）
DEFAULT_SIGNAL_COOLDOWN_SECONDS = 300     # 同标的同类型信号最小间隔（秒）
DEFAULT_MAX_SIGNALS_PER_DAY = 8           # 单标的单日最大信号数
DEFAULT_ENTRY_DEADLINE = SETTLEMENT_START_HHMM  # 新开仓截止时间（A股尾盘纪律，与前端 t0Shared 14:40 对齐）
DEFAULT_MONITOR_DEADLINE = "14:59"        # 盯盘截止时间（止损/止盈仍可触发）
# 只读快照的进程内缓存 TTL：盘中短、非交易时段长，避免面板轮询重复抓分钟K与实时行情
DEFAULT_SNAPSHOT_TTL_SECONDS = 15
DEFAULT_SNAPSHOT_TTL_CLOSED_SECONDS = 300
# 引擎圈（run_once）留下的个股观测可直接喂给快照的时效（秒）
DEFAULT_OBSERVATION_TTL_SECONDS = 180

MORNING_SESSION = ("09:30", "11:30")
AFTERNOON_SESSION = ("13:00", "15:00")

BUY_ACTIONS = frozenset({"strong_buy", "buy"})
SELL_ACTIONS = frozenset({"sell", "strong_sell"})

#: 首轮「翻转」提示：与盘前/午间快照相比，评分变动达到该阈值、或买卖方向桶反转即提示。
#: 场景：11:30 休市快照给 600036 86 分「强烈买入/建议 25%」，13:00 首轮实盘变成 19 分
#: 「强烈卖出」——若照着休市快照下单就会直接吃亏。
PRE_OPEN_FLIP_SCORE = 20.0
PRE_OPEN_MIN_AGE_SECONDS = 30 * 60.0    # 至少隔了半小时（午休/隔夜）才算「盘前快照」
PRE_OPEN_MAX_AGE_SECONDS = 6 * 3600.0   # 超过 6 小时视为隔夜陈旧数据，不参与对比
PRE_OPEN_CAPTURE_WINDOW_MINUTES = 20    # 仅在开盘后 20 分钟内把旧观测当基线，避免盘中停更被误认成盘前
_ACTION_CN = {
    "strong_buy": "强烈买入", "buy": "买入", "watch": "观察",
    "hold": "持有", "sell": "卖出", "strong_sell": "强烈卖出",
}
EXIT_SIGNAL_TYPES = frozenset({"exit_stop", "exit_take_profit", "exit_signal", "reduce"})

_DEFAULT_WATCH_CODES_ENV = "INTRADAY_WATCH_CODES"  # 逗号分隔附加盯盘池


def _parse_hhmm(value: str) -> dtime:
    hour, minute = value.strip().split(":")
    return dtime(int(hour), int(minute))


def _cn_now() -> datetime:
    """返回东八区当前时间（naive，用于 A 股时段判断）。"""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - 时区库不可用时退化为本地时间
        return datetime.now()


class IntradayExecutionService:
    """分钟级动态预测执行服务。"""

    def __init__(
        self,
        engine: Any = None,
        db_manager: Any = None,
        notifier: Any = None,
        locked_stock_repo: Any = None,
        fetcher: Any = None,
    ) -> None:
        from src.services.quant.intraday_quant_engine import IntradayQuantEngine

        self.engine = engine or IntradayQuantEngine(
            horizon_bars=env_int("INTRADAY_HORIZON_BARS", DEFAULT_HORIZON_BARS))
        self.db = db_manager or self._get_db_manager()
        self.notifier = notifier
        self._locked_stock_repo = locked_stock_repo
        self._fetcher = fetcher
        self._history_engine = None
        self._regime_service = None
        self._sentiment_service = None
        self._last_signals: Dict[str, Dict[str, Any]] = {}
        self._last_emit_ts: Dict[str, float] = {}
        self._daily_emits: Dict[str, int] = {}

        self.poll_interval_seconds = env_int(
            "INTRADAY_POLL_INTERVAL_SECONDS", DEFAULT_POLL_INTERVAL_SECONDS)
        self.kline_interval = os.environ.get("INTRADAY_KLINE_INTERVAL", DEFAULT_KLINE_INTERVAL) or DEFAULT_KLINE_INTERVAL
        self.stop_pct = StrategyParamsRepo.get_param("intraday", "stop_pct", DEFAULT_STOP_PCT)
        self.take_profit_pct = StrategyParamsRepo.get_param("intraday", "take_profit_pct", DEFAULT_TAKE_PROFIT_PCT)
        self.entry_slip_pct = StrategyParamsRepo.get_param("intraday", "entry_slip_pct", DEFAULT_ENTRY_SLIP_PCT)
        self.entry_min_score = StrategyParamsRepo.get_param("intraday", "entry_min_score", DEFAULT_ENTRY_MIN_SCORE)
        self.entry_vol_ratio = StrategyParamsRepo.get_param("intraday", "entry_vol_ratio", DEFAULT_ENTRY_VOL_RATIO)
        self.exit_vol_ratio = StrategyParamsRepo.get_param("intraday", "exit_vol_ratio", DEFAULT_EXIT_VOL_RATIO)
        self.signal_cooldown_seconds = env_int(
            "INTRADAY_SIGNAL_COOLDOWN_SECONDS", DEFAULT_SIGNAL_COOLDOWN_SECONDS)
        self.max_signals_per_day = env_int(
            "INTRADAY_MAX_SIGNALS_PER_DAY", DEFAULT_MAX_SIGNALS_PER_DAY)
        self.entry_deadline = _parse_hhmm(os.environ.get("INTRADAY_ENTRY_DEADLINE", DEFAULT_ENTRY_DEADLINE))
        self.monitor_deadline = _parse_hhmm(os.environ.get("INTRADAY_MONITOR_DEADLINE", DEFAULT_MONITOR_DEADLINE))
        self.snapshot_ttl_seconds = env_int(
            "INTRADAY_SNAPSHOT_TTL_SECONDS", DEFAULT_SNAPSHOT_TTL_SECONDS)
        self.snapshot_ttl_closed_seconds = env_int(
            "INTRADAY_SNAPSHOT_TTL_CLOSED_SECONDS", DEFAULT_SNAPSHOT_TTL_CLOSED_SECONDS)
        self.observation_ttl_seconds = env_int(
            "INTRADAY_OBSERVATION_TTL_SECONDS", DEFAULT_OBSERVATION_TTL_SECONDS)
        # 引擎圈写下的个股观测（只读快照复用；不落库、不参与信号判定）
        self._observations: Dict[str, Dict[str, Any]] = {}
        #: 盘前/午间（非交易时段）快照基线：用于开盘首轮「评分/方向翻转」提示
        self._pre_open_rows: Dict[str, Dict[str, Any]] = {}
        self._pre_open_at: Optional[float] = None
        self._pre_open_label: Optional[str] = None
        # 只读快照：TTL 缓存 + 按 key 的单飞锁（并发的面板轮询只算一次）
        self._snapshot_cache: Dict[str, Dict[str, Any]] = {}
        self._snapshot_locks: Dict[str, threading.Lock] = {}
        self._snapshot_locks_guard = threading.Lock()
        # 运行状态（供面板/运维确认这条线真的在跑，纯内存，不触发取数）
        self._run_stats: Dict[str, Any] = {
            "cycles": 0,
            "last_run_at": None,
            "last_duration_ms": None,
            "last_watched": None,
            "last_signals": None,
            "last_error": None,
            "last_error_at": None,
            "skipped_outside_session": 0,
        }

    # ------------------------------------------------------------------
    # 基础设施
    # ------------------------------------------------------------------
    @staticmethod
    def _get_db_manager():
        from src.storage import DatabaseManager

        return DatabaseManager.get_instance()

    @staticmethod
    def is_enabled() -> bool:
        return os.environ.get("INTRADAY_EXECUTION_ENABLED", "false").lower() == "true"

    def _get_fetcher(self):
        if self._fetcher is None:
            from data_provider.base import DataFetcherManager
            self._fetcher = DataFetcherManager()
        return self._fetcher

    def _get_history_engine(self):
        if self._history_engine is None:
            from src.services.quant.stock_history_pattern_engine import StockHistoryPatternEngine
            self._history_engine = StockHistoryPatternEngine()
        return self._history_engine

    def _get_regime_service(self):
        if self._regime_service is None:
            from src.services.quant.market_regime import MarketRegimeService

            self._regime_service = MarketRegimeService()
        return self._regime_service

    def _get_sentiment_service(self):
        if self._sentiment_service is None:
            from src.services.quant.market_sentiment import MarketSentimentService

            self._sentiment_service = MarketSentimentService()
        return self._sentiment_service

    def _get_locked_stock_repo(self):
        if self._locked_stock_repo is None:
            from src.repositories.locked_stock_repo import LockedStockRepository
            self._locked_stock_repo = LockedStockRepository(self.db)
        return self._locked_stock_repo

    def _get_notifier(self):
        if self.notifier is None:
            from src.notification import NotificationService
            self.notifier = NotificationService()
        return self.notifier

    # ------------------------------------------------------------------
    # 时段与交易日判断
    # ------------------------------------------------------------------
    def _in_session(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        now = now or _cn_now()
        t = now.time()
        in_morning = dtime(9, 30) <= t <= dtime(11, 30)
        in_afternoon = dtime(13, 0) <= t <= dtime(15, 0)
        if in_morning:
            return True, "morning"
        if in_afternoon:
            return True, "afternoon"
        return False, "closed"

    def _today_is_trading_day(self, day: Optional[date] = None) -> bool:
        try:
            from src.core.trading_calendar import is_market_open
            return bool(is_market_open("cn", day or _cn_now().date()))
        except Exception as exc:  # noqa: BLE001 - 日历不可用时按交易日处理
            logger.warning("[IntradayExec] 交易日判断失败，按交易日处理: %s", exc)
            return True

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        now = now or _cn_now()
        if not self._today_is_trading_day(now.date()):
            return False, "not_trading_day"
        in_session, session = self._in_session(now)
        if not in_session:
            return False, "outside_session"
        return True, session

    # ------------------------------------------------------------------
    # 盯盘池
    # ------------------------------------------------------------------
    def _resolve_watch_codes(self) -> List[Dict[str, Any]]:
        """盯盘池 = 锁仓(active) + 环境变量扩展，带名称与持仓成本。"""
        watch: Dict[str, Dict[str, Any]] = {}
        try:
            for ls in self._get_locked_stock_repo().list_locked_stocks(status="active"):
                watch[ls.code] = {
                    "code": ls.code,
                    "name": ls.name,
                    "lock_price": ls.lock_price,
                    "buy_price": ls.buy_price,
                    "holding": True,
                    "custom_stop_pct": ls.custom_stop_pct,
                    "custom_take_profit_pct": ls.custom_take_profit_pct,
                }
        except Exception as exc:  # noqa: BLE001 - 锁仓读取失败不阻断扩展池
            logger.warning("[IntradayExec] 读取锁仓失败: %s", exc)
        extra = os.environ.get(_DEFAULT_WATCH_CODES_ENV, "")
        for raw in [c.strip() for c in extra.split(",") if c.strip()]:
            code = raw.split(":")[0].strip()
            name = raw.split(":")[1].strip() if ":" in raw else STOCK_NAME_MAP.get(code, "")
            if code not in watch:
                watch[code] = {"code": code, "name": name, "lock_price": None, "buy_price": None, "holding": False, "custom_stop_pct": None, "custom_take_profit_pct": None}
        return list(watch.values())

    # ------------------------------------------------------------------
    # 信号生成
    # ------------------------------------------------------------------
    def _fetch_minute_df(self, code: str) -> Any:
        try:
            df, _ = self._get_fetcher().get_minute_data(code, days=1, interval=self.kline_interval)
            return df
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻断整轮
            logger.warning("[IntradayExec] %s 分钟数据拉取失败: %s", code, exc)
            return None

    def _fetch_quote(self, code: str) -> Optional[Dict[str, Any]]:
        try:
            quote = self._get_fetcher().get_realtime_quote(code)
            if quote is not None:
                return quote.to_dict() if hasattr(quote, "to_dict") else dict(quote)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IntradayExec] %s 实时行情失败: %s", code, exc)
        return None

    def _process_stock(self, watch: Dict[str, Any], now: datetime, session: str) -> Optional[Dict[str, Any]]:
        code = watch["code"]
        holding = bool(watch.get("holding"))
        buy_price = watch.get("buy_price")

        df = self._fetch_minute_df(code)
        quote = self._fetch_quote(code)
        current = None
        if quote and quote.get("price"):
            current = float(quote["price"])
        elif df is not None and not df.empty:
            current = float(df["close"].iloc[-1])
        if not current or current <= 0:
            return None

        # 市场 regime（单一来源）：预测概率分层校准 + 信号附注当前市场环境
        regime = self._get_regime_service().get_regime(now.date())
        sentiment = self._get_sentiment_service().get_sentiment()
        vol_ratio = self._volume_ratio(df)
        # 换手×量比交叉判定（日线口径：实时行情换手率 × 当日量比）
        cross_scenario, _cross_advice = self._turnover_volume_cross(quote, df, current)

        pred = self.engine.predict(
            df,
            regime=regime.get("regime") if regime else None,
            regime_score=regime.get("score") if regime else None,
        ) if df is not None and not df.empty else None
        if not pred or not pred.get("ok"):
            return None

        # ── 个股历史K线模式画像：分钟级 + 日线级双证据，规则分兜底融合 ──
        history_evidence = self._apply_history_evidence(code, pred, df)

        # 观测留痕（不参与信号判定）：只读快照直接复用引擎刚算完的这一份，
        # 面板因此不必为了展示再抓一轮分钟K/行情，看到的也是信号所依据的同一份数据。
        self._remember_observation(
            watch, pred, current, vol_ratio, cross_scenario, history_evidence,
            regime, sentiment, now)

        action = pred["action"]
        now_time = now.time()
        signals: List[Dict[str, Any]] = []

        # 开盘后偏差校验结果：critical → 当日禁止新开仓；warn → 入场理由附注提醒
        guard_alert = None
        try:
            from src.services.prediction_deviation_guard import active_alert_for

            guard_alert = active_alert_for(code, now)
        except Exception as exc:  # noqa: BLE001 - 校验模块故障不得阻断原有盯盘逻辑
            logger.debug("[IntradayExec] %s 偏差告警读取失败: %s", code, exc)
        guard_note = ""
        if guard_alert:
            guard_note = "；预测偏差预警(%s)：%s" % (
                guard_alert.get("severity"),
                "；".join(guard_alert.get("reasons") or [])[:160])

        # ── 1) 离场逻辑（持仓优先）──────────────────────────────────────
        if holding and buy_price:
            effective_stop_pct = watch.get("custom_stop_pct") or self.stop_pct
            effective_tp_pct = watch.get("custom_take_profit_pct") or self.take_profit_pct
            
            stop_price = round(buy_price * (1 - effective_stop_pct / 100.0), 3)
            target_price = round(buy_price * (1 + effective_tp_pct / 100.0), 3)
            
            if pred.get("stop_loss"):
                structural_stop = float(pred["stop_loss"])
                # 结构止损仅在「低于成本、且比固定止损更近」时采用（更好的保护），
                # 杜绝结构止损高于成本价导致「一入场就触发离场」的荒谬情形。
                if 0 < structural_stop < buy_price and structural_stop > stop_price:
                    stop_price = round(structural_stop, 3)
                    
            if current <= stop_price:
                reason = f"触发用户设定的 {-effective_stop_pct}% 预警离场保护" if watch.get("custom_stop_pct") else f"现价 {current:.3f} ≤ 止损位 {stop_price}（成本{buy_price:.3f}，-{self.stop_pct}%）"
                signals.append(self._build_signal(
                    watch, "exit_stop", pred, current, session,
                    reason=reason,
                    stop_loss=stop_price, target_price=target_price,
                    history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                    turnover_cross=cross_scenario))
            elif current >= target_price:
                reason = f"触发用户设定的 {effective_tp_pct}% 止盈保护" if watch.get("custom_take_profit_pct") else f"现价 {current:.3f} ≥ 目标位 {target_price}（成本{buy_price:.3f}，+{self.take_profit_pct}%）"
                signals.append(self._build_signal(
                    watch, "exit_take_profit", pred, current, session,
                    reason=reason,
                    stop_loss=stop_price, target_price=target_price,
                    history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                    turnover_cross=cross_scenario))
            elif action in SELL_ACTIONS:
                signals.append(self._build_signal(
                    watch, "exit_signal", pred, current, session,
                    reason=f"引擎转空({action}，分{round(pred['score'], 1)})，趋势恶化离场",
                    stop_loss=stop_price, target_price=target_price,
                    history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                    turnover_cross=cross_scenario))
            elif action == "watch":
                signals.append(self._build_signal(
                    watch, "reduce", pred, current, session,
                    reason=f"引擎偏空({action}，分{round(pred['score'], 1)})，减仓控制风险",
                    stop_loss=stop_price, target_price=target_price,
                    history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                    position_pct=50.0, turnover_cross=cross_scenario))
            elif (
                vol_ratio is not None
                and vol_ratio >= self.exit_vol_ratio
                and df is not None and len(df) >= 2
                and float(df["close"].iloc[-1]) < float(df["close"].iloc[-2])
            ):
                # 放量下跌（量比≥2 且当前bar收跌）→ 减仓警报（独立于引擎方向）
                signals.append(self._build_signal(
                    watch, "reduce", pred, current, session,
                    reason=f"放量下跌（量比{vol_ratio}）减仓控制风险",
                    stop_loss=stop_price, target_price=target_price,
                    history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                    position_pct=50.0, turnover_cross=cross_scenario))

        # ── 2) 入场逻辑（未持仓 + 窗口纪律 + 市场环境约束）──────────────
        elif (
            action in BUY_ACTIONS
            and now_time <= self.entry_deadline
            and not (guard_alert and guard_alert.get("severity") == "critical")
        ):
            score = float(pred.get("score", 0) or 0)
            env_floor, env_note = self._entry_env_floor(regime)
            if sentiment.get("block"):
                env_floor = float("inf")
                env_note = (f"{env_note}；" if env_note else "") + \
                    "市场情绪恐慌普跌禁止新开仓"
            sent_extra = float(sentiment.get("entry_extra") or 0.0)
            if sent_extra > 0:
                env_floor += sent_extra
                env_note = (f"{env_note}；" if env_note else "") + \
                    f"市场情绪{sentiment.get('label')}(涨跌比{sentiment.get('advance_ratio'):.0%}，门槛+{sent_extra:.0f})"
            if score < env_floor:
                # 市场环境/分数门槛不满足 → 不产生入场信号（与 score 不足同口径，静默拦截）
                return None
            vol_floor = self._entry_vol_floor(regime)
            if vol_ratio is not None and vol_ratio < vol_floor:
                # 量能不足拦截：追涨/突破需放量确认（无 volume 数据时放行，保持容错）
                return None
            if cross_scenario and ("资金撤退" in cross_scenario or "出货风险" in cross_scenario):
                # 换手×量比交叉拦截：高换手低量比（资金撤退）/ 高位高换手大放量（出货风险）禁止新开仓
                logger.info("[IntradayExec] %s 换手×量比交叉拦截入场（%s）", code, cross_scenario)
                return None
            rr = pred.get("rr_ratio") or 0.0
            entry_low = round(current, 3)
            entry_high = round(current * (1 + self.entry_slip_pct / 100.0), 3)
            stop_price = round(current * (1 - self.stop_pct / 100.0), 3)
            target_price = round(current * (1 + self.take_profit_pct / 100.0), 3)
            signals.append(self._build_signal(
                watch, "entry_buy", pred, current, session,
                reason=(f"引擎{action}(分{round(score, 1)}/{pred['bias']}≥{env_floor:.0f}，RR={rr:.2f}) "
                        f"→ 建议买入区间 {entry_low}~{entry_high}（量比{vol_ratio if vol_ratio is not None else '—'}≥{vol_floor:.1f}）"
                        + (f"（{env_note}）" if env_note else "") + guard_note),
                entry_low=entry_low, entry_high=entry_high,
                stop_loss=stop_price, target_price=target_price,
                history_evidence=history_evidence, regime=regime, sentiment=sentiment,
                vol_ratio=vol_ratio,
                position_pct=self._position_pct(score, regime, sentiment),
                turnover_cross=cross_scenario))

        if not signals:
            return None

        # 冷却 + 单日上限去重
        today = now.date()
        emitted = []
        for sig in signals:
            if not self._passes_throttle(code, sig["signal_type"], now):
                continue
            if self._daily_emits.get(f"{code}:{today}", 0) >= self.max_signals_per_day:
                logger.info("[IntradayExec] %s 当日信号数已达上限，跳过 %s", code, sig["signal_type"])
                break
            self._record_signal(sig, now)
            self._last_signals[code] = sig
            self._last_emit_ts[f"{code}:{sig['signal_type']}"] = time.time()
            self._daily_emits[f"{code}:{today}"] = self._daily_emits.get(f"{code}:{today}", 0) + 1
            emitted.append(sig)
        return emitted[0] if emitted else None

    def _remember_observation(
        self,
        watch: Dict[str, Any],
        pred: Dict[str, Any],
        current: float,
        vol_ratio: Optional[float],
        cross_scenario: Optional[str],
        history_evidence: Any,
        regime: Optional[Dict[str, Any]],
        sentiment: Dict[str, Any],
        now: datetime,
    ) -> None:
        """记录本轮个股观测（引擎刚算完的那一份，只读、不落库、不影响信号判定）。

        与 ``watch_snapshot()`` 的实时计算行保持同构，另带引擎给出的止损/目标/RR，
        因此面板行既能免掉重复取数，也能显示「信号当时依据的价格」。
        """
        try:
            score = float(pred.get("score") or 0.0)
            env_floor, env_note = self._entry_env_floor(regime)
            notes = [env_note] if env_note else []
            if sentiment.get("block"):
                env_floor = float("inf")
                notes.append("市场情绪恐慌普跌禁止新开仓")
            elif float(sentiment.get("entry_extra") or 0.0) > 0:
                env_floor += float(sentiment["entry_extra"])
                notes.append(
                    f"市场情绪{sentiment.get('label')}(门槛+{sentiment['entry_extra']:.0f})")
            vol_floor = self._entry_vol_floor(regime)
            eligible = bool(
                pred.get("action") in BUY_ACTIONS
                and now.time() <= self.entry_deadline
                and score >= env_floor
                and (vol_ratio is None or vol_ratio >= vol_floor)
            )
            self._observations[watch["code"]] = {
                "at": time.time(),
                "observed_at": now.isoformat(),
                "price": current,
                "score": score,
                "bias": pred.get("bias"),
                "action": pred.get("action"),
                "probability_up": pred.get("probability_up"),
                "pattern": pred.get("pattern"),
                "vol_ratio": vol_ratio,
                "stop_loss": pred.get("stop_loss"),
                "target_price": pred.get("target_price"),
                "rr_ratio": pred.get("rr_ratio"),
                "expected_move_pct": pred.get("expected_move_pct"),
                "turnover_cross": cross_scenario,
                "history": history_evidence if isinstance(history_evidence, dict) else None,
                "holding": bool(watch.get("holding")),
                "entry": {
                    "env_floor": None if env_floor == float("inf") else round(env_floor, 1),
                    "vol_floor": vol_floor,
                    "eligible": eligible,
                    "position_pct": self._position_pct(score, regime, sentiment) if eligible else None,
                    "notes": notes,
                },
            }
        except Exception as exc:  # noqa: BLE001 - 观测留痕失败绝不影响信号链路
            logger.debug("[IntradayExec] %s 观测留痕失败: %s", watch.get("code"), exc)

    def _entry_env_floor(self, regime: Optional[Dict[str, Any]]) -> tuple:
        """市场环境入场门槛（阶段四）：下行趋势禁止新开仓；震荡偏弱 +5 分。

        分层校准已证明不同市场环境下概率口径不同（§10.16），执行层同步收紧：
        - trend_down：概率层 Brier 0.2651 不达标 → 禁止新开仓（分数门槛 = +∞）；
        - range_weak（regime_score < -10）：偏弱层 Brier 0.2518 略超 → 门槛 +5；
        - 其余环境（中性/偏强/未标注）：保持 INTRADAY_ENTRY_MIN_SCORE。
        """
        base = self.entry_min_score
        if not regime:
            return base, ""
        rg = regime.get("regime")
        score = regime.get("score")
        if rg == "trend_down":
            return float("inf"), "下行趋势环境禁止新开仓"
        if rg == "range" and score is not None and score < -10.0:
            return base + 5.0, f"震荡偏弱环境门槛+5（{base:.0f}→{base + 5.0:.0f}）"
        return base, ""

    def _entry_vol_floor(self, regime: Optional[Dict[str, Any]]) -> float:
        """市场环境量能门槛（阶段五）：弱环境只做放量强票，强趋势允许温和量。

        - trend_up / range_strong：1.0（趋势延续允许缩量回踩追涨）；
        - range_weak：1.5（弱市追涨必须显著放量确认）；
        - 其余（中性/未标注）：INTRADAY_ENTRY_VOL_RATIO（默认 1.2）。
        """
        base = float(self.entry_vol_ratio)
        if not regime:
            return base
        rg = regime.get("regime")
        score = regime.get("score")
        if rg == "trend_up":
            return 1.0
        if rg == "range" and score is not None and score >= 10.0:
            return 1.0
        if rg == "range" and score is not None and score < -10.0:
            return 1.5
        return base

    def _position_pct(self, score: float, regime: Optional[Dict[str, Any]],
                      sentiment: Optional[Dict[str, Any]]) -> Optional[float]:
        """建议建仓比例（%）：分数档 × 环境/情绪修正（阶段五，仅附注不强制）。

        - 基础档：70-80 分 30%、80-90 分 50%、90+ 分 70%；
        - range_weak 环境 ×0.7；cautious 情绪 ×0.7（可叠加，向下取整到 5% 倍数）。
        """
        base = 30.0 if score < 80 else 50.0 if score < 90 else 70.0
        factor = 1.0
        rg = (regime or {}).get("regime")
        sc = (regime or {}).get("score")
        if rg == "range" and sc is not None and sc < -10.0:
            factor *= 0.7
        if sentiment and sentiment.get("level") == "cautious":
            factor *= 0.7
        pct = base * factor
        return round(pct / 5.0) * 5.0

    @staticmethod
    def _volume_ratio(df) -> Optional[float]:
        """末根成交量 / 前5根均量（与引擎 vol_ma5_prev 口径一致）。"""
        if df is None or df.empty or "volume" not in df.columns:
            return None
        import pandas as pd

        vol = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
        if len(vol) < 6:
            return None
        last = float(vol.iloc[-1])
        base = float(vol.iloc[-6:-1].mean())
        if base <= 0:
            return None
        return round(last / base, 2)

    def _turnover_volume_cross(
        self, quote: Optional[Dict[str, Any]], df: Any, current: float
    ) -> Tuple[str, str]:
        """实时换手率×量比交叉判定（日线口径，四条铁律）。

        输入为实时行情的当日累计换手率与当日量比（与用户四条铁律同口径），
        位置用盘中高低区间代理。返回 (scenario, advice)，不命中返回 ("", "")。
        """
        if not quote:
            return "", ""
        turnover = quote.get("turnover_rate")
        vol_ratio = quote.get("volume_ratio")
        if turnover is None or vol_ratio is None:
            return "", ""
        from src.services.quant.turnover_volume_rules import judge_turnover_volume_cross
        return judge_turnover_volume_cross(turnover, vol_ratio, self._intraday_price_position(df, current))

    @staticmethod
    def _intraday_price_position(df: Any, current: float) -> float:
        """盘中价格位置代理：现价在当日高低区间的位置（0-1）。"""
        try:
            if df is None or df.empty or current is None:
                return 0.5
            hi = float(df["high"].max())
            lo = float(df["low"].min())
            if hi <= lo:
                return 0.5
            return float((float(current) - lo) / (hi - lo))
        except Exception:  # noqa: BLE001 - 位置计算失败按中性处理
            return 0.5

    def _apply_history_evidence(
        self, code: str, pred: Dict[str, Any], minute_df: Any
    ) -> Dict[str, Any]:
        """融合个股自身历史K线证据：分钟画像（主） + 日线画像（辅）。

        规则分始终作为基线；历史证据样本充足且方向明确时做有界调整（±10），
        否则兜底保持规则分（由台账回放验证真实命中）。
        """
        evidence_out: Dict[str, Any] = {"minute": None, "daily": None, "score_delta": 0.0}
        try:
            engine = self._get_history_engine()
            horizon = int(pred.get("horizon_bars") or 5)
            minute_ev = engine.query(minute_df, horizon=horizon) if minute_df is not None else {}
            evidence_out["minute"] = minute_ev
            score, applied, detail = engine.blend(float(pred.get("score", 50.0)), minute_ev)
            if applied:
                pred["score"] = round(score, 1)
                pred["action"] = self.engine._action_for_score(score)
                pred["bias"] = self.engine.bias_for_score(score)
                pred["features"] = list(pred.get("features", [])) + [
                    f"历史相似形态{detail['n']}次：上涨概率{detail['prob_up']:.0%}，"
                    f"规则分调整{detail['delta']:+.1f}"]
                pred["probability_up"] = float(np.clip(
                    (pred.get("probability_up") or 0.5) * 0.5 + detail["prob_up"] * 0.5, 0.05, 0.95))
                evidence_out["score_delta"] = detail["delta"]
        except Exception as exc:  # noqa: BLE001 - 历史画像失败兜底规则分
            logger.warning("[IntradayExec] %s 分钟历史画像失败: %s", code, exc)
            evidence_out["minute"] = {"ok": False, "fallback": True, "reason": str(exc)[:80]}

        # 日线级画像（3 日 horizon，作为大周期背景；失败不阻断）
        try:
            fetcher = self._get_fetcher()
            df_daily, _ = fetcher.get_daily_data(code, days=120)
            if df_daily is not None and not df_daily.empty:
                engine = self._get_history_engine()
                daily_ev = engine.query(df_daily, horizon=3)
                evidence_out["daily"] = daily_ev
                score, applied, detail = engine.blend(float(pred.get("score", 50.0)), daily_ev)
                if applied:
                    pred["score"] = round(score, 1)
                    pred["action"] = self.engine._action_for_score(score)
                    pred["bias"] = self.engine.bias_for_score(score)
                    evidence_out["score_delta"] += detail["delta"]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IntradayExec] %s 日线历史画像失败: %s", code, exc)
            evidence_out["daily"] = {"ok": False, "fallback": True, "reason": str(exc)[:80]}
        return evidence_out

    def _build_signal(
        self,
        watch: Dict[str, Any],
        signal_type: str,
        pred: Dict[str, Any],
        current: float,
        session: str,
        reason: str,
        entry_low: Optional[float] = None,
        entry_high: Optional[float] = None,
        stop_loss: Optional[float] = None,
        target_price: Optional[float] = None,
        history_evidence: Optional[Dict[str, Any]] = None,
        regime: Optional[Dict[str, Any]] = None,
        sentiment: Optional[Dict[str, Any]] = None,
        vol_ratio: Optional[float] = None,
        position_pct: Optional[float] = None,
        turnover_cross: Optional[str] = None,
    ) -> Dict[str, Any]:
        regime = regime or {}
        sentiment = sentiment or {}
        if turnover_cross:
            reason = f"{reason}（换手×量比：{turnover_cross}）"
        return {
            "code": watch["code"],
            "name": watch.get("name") or "",
            "market": "cn",
            "signal_type": signal_type,
            "action": pred.get("action", "hold"),
            "score": pred.get("score"),
            "bias": pred.get("bias"),
            "confidence": pred.get("confidence"),
            "probability_up": pred.get("probability_up"),
            "current_price": current,
            "entry_low": entry_low,
            "entry_high": entry_high,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "rr_ratio": pred.get("rr_ratio"),
            "expected_move_pct": pred.get("expected_move_pct"),
            "horizon_bars": pred.get("horizon_bars"),
            "kline_interval": self.kline_interval,
            "pattern": pred.get("pattern"),
            "reason": reason,
            "features": json.dumps(pred.get("features", []), ensure_ascii=False),
            "history_evidence": json.dumps(history_evidence, ensure_ascii=False),
            "session": session,
            "regime": regime.get("regime"),
            "regime_label": regime.get("label"),
            "regime_score": regime.get("score"),
            "sentiment_level": sentiment.get("level"),
            "sentiment_label": sentiment.get("label"),
            "advance_ratio": sentiment.get("advance_ratio"),
            "vol_ratio": vol_ratio,
            "position_pct": position_pct,
            "turnover_cross": turnover_cross,
        }

    def _passes_throttle(self, code: str, signal_type: str, now: datetime) -> bool:
        key = f"{code}:{signal_type}"
        last = self._last_emit_ts.get(key, 0.0)
        if time.time() - last < self.signal_cooldown_seconds:
            return False
        # 状态变化去重：同类型信号与上一轮完全同因不重复推送
        return True

    # ------------------------------------------------------------------
    # 落库与通知
    # ------------------------------------------------------------------
    @staticmethod
    def _ensure_signal_columns() -> None:
        """轻量迁移：intraday_execution_signals 缺列时 ALTER 补齐（regime/regime_score/vol_ratio）。"""
        try:
            from src.storage import DatabaseManager

            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                from sqlalchemy import text

                cols = [r[1] for r in session.execute(
                    text("PRAGMA table_info(intraday_execution_signals)")).fetchall()]
                for col, ddl in (("regime", "VARCHAR(16)"),
                                 ("regime_score", "FLOAT"),
                                 ("sentiment_level", "VARCHAR(16)"),
                                 ("vol_ratio", "FLOAT"),
                                 ("position_pct", "FLOAT"),
                                 ("turnover_cross", "VARCHAR(64)")):
                    if col not in cols:
                        session.execute(text(
                            f"ALTER TABLE intraday_execution_signals ADD COLUMN {col} {ddl}"))
                        logger.info("[IntradayExec] intraday_execution_signals 已补充 %s 列", col)
                session.commit()
        except Exception as exc:  # noqa: BLE001 - 表不存在等场景不阻断
            logger.debug("[IntradayExec] 信号列迁移跳过: %s", exc)

    def _record_signal(self, sig: Dict[str, Any], now: datetime) -> Optional[int]:
        from src.storage import IntradayExecutionSignalRecord

        trade_date = now.date()
        try:
            self._ensure_signal_columns()
            with self.db.get_session() as session:
                from sqlalchemy import select

                exists = session.execute(
                    select(IntradayExecutionSignalRecord).where(
                        IntradayExecutionSignalRecord.code == sig["code"],
                        IntradayExecutionSignalRecord.signal_type == sig["signal_type"],
                        IntradayExecutionSignalRecord.trade_date == trade_date,
                    )
                ).scalar_one_or_none()
                if exists:
                    return exists.id
                row = IntradayExecutionSignalRecord(
                    code=sig["code"],
                    name=sig["name"],
                    market=sig["market"],
                    signal_type=sig["signal_type"],
                    action=sig["action"],
                    score=sig["score"],
                    bias=sig["bias"],
                    confidence=sig["confidence"],
                    probability_up=sig["probability_up"],
                    current_price=sig["current_price"],
                    entry_low=sig["entry_low"],
                    entry_high=sig["entry_high"],
                    stop_loss=sig["stop_loss"],
                    target_price=sig["target_price"],
                    rr_ratio=sig["rr_ratio"],
                    expected_move_pct=sig["expected_move_pct"],
                    horizon_bars=sig["horizon_bars"],
                    kline_interval=sig["kline_interval"],
                    pattern=sig["pattern"],
                    reason=sig["reason"],
                    features=sig["features"],
                    session=sig["session"],
                    regime=sig.get("regime"),
                    regime_score=sig.get("regime_score"),
                    sentiment_level=sig.get("sentiment_level"),
                    vol_ratio=sig.get("vol_ratio"),
                    position_pct=sig.get("position_pct"),
                    turnover_cross=sig.get("turnover_cross"),
                    trade_date=trade_date,
                )
                session.add(row)
                session.commit()
                return row.id
        except Exception as exc:  # noqa: BLE001 - 落库失败不应中断监控循环
            logger.warning("[IntradayExec] 信号落库失败 %s/%s: %s", sig["code"], sig["signal_type"], exc)
            return None

    def _build_notification_text(self, sig: Dict[str, Any]) -> str:
        icon = {
            "entry_buy": "🟢", "exit_signal": "🔴", "exit_stop": "⛔",
            "exit_take_profit": "💰", "reduce": "🟠",
        }.get(sig["signal_type"], "🔵")
        label = {
            "entry_buy": "买入信号", "exit_signal": "卖出信号", "exit_stop": "止损离场",
            "exit_take_profit": "止盈离场", "reduce": "减仓提示",
        }.get(sig["signal_type"], sig["signal_type"])
        lines = [
            f"{icon} **分钟级盯盘 · {label}**",
            "",
            f"标的：{sig.get('name') or sig.get('code')}（{sig.get('code')}）",
            f"现价：{sig.get('current_price')} | 引擎分：{sig.get('score')}（{sig.get('bias')}）",
            f"置信度：{sig.get('confidence')}% | 未来{sig.get('horizon_bars') or 5}根K线方向概率：{sig.get('probability_up')}",
        ]
        if sig.get("regime"):
            lines.append(f"市场环境：{sig.get('regime_label')}（regime={sig.get('regime')}，评分{sig.get('regime_score')}）")
        if sig.get("sentiment_level") and sig.get("sentiment_level") != "neutral":
            adv = sig.get("advance_ratio")
            lines.append(f"市场情绪：{sig.get('sentiment_label')}"
                         + (f"（涨跌比{adv:.0%}）" if adv is not None else ""))
        if sig.get("vol_ratio") is not None:
            lines.append(f"量比：{sig.get('vol_ratio')}（末根量/前5根均量）")
        if sig.get("turnover_cross"):
            lines.append(f"换手×量比：{sig['turnover_cross']}")
        if sig.get("position_pct") is not None:
            if sig["signal_type"] == "entry_buy":
                lines.append(f"建议仓位：{sig['position_pct']:.0f}%（分数档×环境修正）")
            elif sig["signal_type"] == "reduce":
                lines.append(f"建议仓位：降至{sig['position_pct']:.0f}%（减半控制风险）")
        if sig.get("entry_low") is not None:
            lines.append(f"买入区间：{sig.get('entry_low')} ~ {sig.get('entry_high')}")
        if sig.get("stop_loss"):
            lines.append(f"止损：{sig.get('stop_loss')}")
        if sig.get("target_price"):
            lines.append(f"目标：{sig.get('target_price')}")
        lines.append(f"形态：{sig.get('pattern')} | 理由：{sig.get('reason')}")
        history_text = self._format_history_evidence(sig.get("history_evidence"))
        if history_text:
            lines.extend(["", history_text])
        lines.append("")
        lines.append("> 纪律：入场≤14:50；止损/止盈优先；T仓当日了结；本信号为量化参考，不构成投资建议。")
        return "\n".join(lines)

    def _format_history_evidence(self, raw: Any) -> str:
        from src.services.quant.stock_history_pattern_engine import summarize_evidence

        evidence = safe_json_loads(raw, "") if isinstance(raw, str) else (raw or {})
        lines = []
        if isinstance(evidence, dict):
            minute = evidence.get("minute") or {}
            daily = evidence.get("daily") or {}
            if minute:
                lines.append(summarize_evidence(minute, "分钟画像（未来5根K线）"))
            if daily:
                lines.append(summarize_evidence(daily, "日线画像（未来3日）"))
        return "\n".join(lines)

    def _send_notification(self, sig: Dict[str, Any]) -> None:
        try:
            from src.notification import NotificationBuilder
            content = NotificationBuilder.build_simple_alert(
                title=f"Intraday {sig['signal_type']} | {sig['code']}",
                content=self._build_notification_text(sig),
                alert_type="warning",
            )
            self._get_notifier().send_with_results(
                content,
                email_stock_codes=[sig["code"]] if sig["code"] else None,
                route_type="intraday",
            )
        except Exception as exc:  # noqa: BLE001 - 通知失败不阻断监控循环
            logger.warning("[IntradayExec] 通知失败 %s: %s", sig["code"], exc)

    # ------------------------------------------------------------------
    # 单轮执行与调度
    # ------------------------------------------------------------------
    def run_once(self, codes: Optional[List[str]] = None) -> Dict[str, Any]:
        """执行一轮盯盘：返回本轮统计。"""
        started = time.time()
        now = _cn_now()
        in_session, session = self._in_session(now)
        if not in_session:
            self._run_stats["skipped_outside_session"] = int(
                self._run_stats.get("skipped_outside_session") or 0) + 1
            return {"run": True, "skipped": "outside_session", "signals": 0}
        # 跨休市段的第一轮：此时 _observations 里还是上一段收盘那一轮的结果，
        # 在写新观测之前先记成基线，供「开盘翻转」提示对比。
        self._capture_pre_open_from_observations(now, started)
        watch = self._resolve_watch_codes()
        if codes:
            watch = [w for w in watch if w["code"] in codes] or [{"code": c, "name": "", "lock_price": None, "buy_price": None, "holding": False} for c in codes]

        signals = []
        round_error: Optional[str] = None
        try:
            for item in watch:
                try:
                    sig = self._process_stock(item, now, session)
                    if sig:
                        signals.append(sig)
                        self._send_notification(sig)
                except Exception as exc:  # noqa: BLE001 - 单标的异常不阻断整轮
                    logger.warning("[IntradayExec] %s 处理异常: %s", item.get("code"), exc)
        except Exception as exc:  # noqa: BLE001 - 整轮异常也要记账（面板可见），不让状态悄悄停在旧值
            round_error = str(exc)
            logger.exception("[IntradayExec] 本轮盯盘异常: %s", exc)
        finally:
            self._run_stats.update({
                "cycles": int(self._run_stats.get("cycles") or 0) + 1,
                "last_run_at": now.isoformat(),
                "last_duration_ms": int((time.time() - started) * 1000),
                "last_watched": len(watch),
                "last_signals": len(signals),
            })
            if round_error:
                self._run_stats["last_error"] = round_error
                self._run_stats["last_error_at"] = _cn_now().isoformat()
        return {"run": True, "session": session, "watched": len(watch), "signals": len(signals)}

    def watch_snapshot(self, codes: Optional[List[str]] = None) -> Dict[str, Any]:
        """盯盘状态快照（只读，不产生信号/不落库）：市场环境 + 个股预测/门槛/建议仓位。

        个股行优先复用引擎圈（``run_once``）刚写下的观测（默认 180s 内），
        既省掉一轮分钟K/行情抓取，也让面板看到的与信号所依据的是同一份数据；
        观测过期或缺失时才回落到实时计算。HTTP 侧请走 ``cached_watch_snapshot()``。
        """
        now = _cn_now()
        now_ts = time.time()
        in_session, _session = self._in_session(now)
        regime = self._get_regime_service().get_regime(now.date())
        sentiment = self._get_sentiment_service().get_sentiment()
        watch = self._resolve_watch_codes()
        if codes:
            # 显式 codes 为准：按传入顺序补全（池内优先带名称/持仓，池外补占位），
            # 避免「池内含部分标的时其余 codes 被过滤」导致面板缺行。
            by_code = {w["code"]: w for w in watch}
            seen = set()
            expanded = []
            for c in codes:
                c = str(c).strip()
                if not c or c in seen:
                    continue
                seen.add(c)
                expanded.append(by_code.get(c, {
                    "code": c, "name": STOCK_NAME_MAP.get(c, ""), "lock_price": None,
                    "buy_price": None, "holding": False,
                }))
            watch = expanded
        stocks: List[Dict[str, Any]] = []
        for item in watch:
            try:
                code = item["code"]
                obs = self._observations.get(code)
                if obs and (now_ts - float(obs.get("at") or 0)) <= self.observation_ttl_seconds:
                    stocks.append(self._row_from_observation(item, obs))
                    continue
                df = self._fetch_minute_df(code)
                quote = self._fetch_quote(code)
                current = None
                if quote and quote.get("price"):
                    current = float(quote["price"])
                elif df is not None and not df.empty:
                    current = float(df["close"].iloc[-1])
                # 空 df 也走 predict：引擎返回 ok=False 且 pattern=数据不足/action=hold，
                # 避免分钟数据源全挂时面板行留白（此前置 None 造成 pattern/action 空白）
                pred = self.engine.predict(
                    df,
                    regime=regime.get("regime"),
                    regime_score=regime.get("score"),
                )
                score = float(pred.get("score") or 0.0) if pred and pred.get("ok") else None
                vol_ratio = self._volume_ratio(df)

                env_floor, env_note = self._entry_env_floor(regime)
                notes = [env_note] if env_note else []
                if sentiment.get("block"):
                    env_floor = float("inf")
                    notes.append("市场情绪恐慌普跌禁止新开仓")
                elif float(sentiment.get("entry_extra") or 0.0) > 0:
                    env_floor += float(sentiment["entry_extra"])
                    notes.append(f"市场情绪{sentiment.get('label')}(门槛+{sentiment['entry_extra']:.0f})")
                vol_floor = self._entry_vol_floor(regime)
                eligible = bool(
                    pred and pred.get("ok")
                    and pred.get("action") in BUY_ACTIONS
                    and now.time() <= self.entry_deadline
                    and score is not None and score >= env_floor
                    and (vol_ratio is None or vol_ratio >= vol_floor)
                )
                stocks.append({
                    "code": code,
                    "name": item.get("name") or "",
                    "price": current,
                    "score": score,
                    "bias": pred.get("bias") if pred else None,
                    "action": pred.get("action") if pred else None,
                    "probability_up": pred.get("probability_up") if pred else None,
                    "pattern": pred.get("pattern") if pred else None,
                    "vol_ratio": vol_ratio,
                    "source": "realtime",
                    "entry": {
                        "env_floor": None if env_floor == float("inf") else round(env_floor, 1),
                        "vol_floor": vol_floor,
                        "eligible": eligible,
                        "position_pct": self._position_pct(score, regime, sentiment) if eligible else None,
                        "notes": notes,
                    },
                })
            except Exception as exc:  # noqa: BLE001 - 单标的异常不阻断快照
                stocks.append({"code": item.get("code"), "error": str(exc)[:120]})
        if in_session:
            # 开盘首轮可能早于调度线程：先把上一休市段的观测当基线，再对当前行做翻转提示
            self._capture_pre_open_from_observations(now, now_ts)
            self._annotate_pre_open_flip(stocks, now_ts)
        else:
            self._remember_pre_open_rows(stocks, now, now_ts)
        return {
            "generated_at": now.isoformat(),
            "market": {
                "regime": {k: regime.get(k) for k in ("regime", "label", "score", "confidence")},
                "sentiment": {k: sentiment.get(k) for k in ("level", "label", "advance_ratio", "block", "stats_source")},
            },
            "stocks": stocks,
        }

    @staticmethod
    def _row_from_observation(item: Dict[str, Any], obs: Dict[str, Any]) -> Dict[str, Any]:
        """把引擎圈观测转成面板行（与实时计算行同构，另带引擎的止损/目标/RR）。"""
        return {
            "code": item.get("code"),
            "name": item.get("name") or "",
            "price": obs.get("price"),
            "score": obs.get("score"),
            "bias": obs.get("bias"),
            "action": obs.get("action"),
            "probability_up": obs.get("probability_up"),
            "pattern": obs.get("pattern"),
            "vol_ratio": obs.get("vol_ratio"),
            "stop_loss": obs.get("stop_loss"),
            "target_price": obs.get("target_price"),
            "rr_ratio": obs.get("rr_ratio"),
            "expected_move_pct": obs.get("expected_move_pct"),
            "turnover_cross": obs.get("turnover_cross"),
            "history": obs.get("history"),
            "holding": bool(obs.get("holding") or item.get("holding")),
            "source": "engine_cycle",
            "observed_at": obs.get("observed_at"),
            "entry": obs.get("entry") or {},
        }

    # ------------------------------------------------------------------
    # 盘前/午间快照 → 开盘首轮翻转提示
    # ------------------------------------------------------------------
    def _remember_pre_open_rows(self, stocks: List[Dict[str, Any]],
                                now: datetime, now_ts: float) -> None:
        """非交易时段：把当前快照记成基线，供下一段开盘首轮比对。"""
        rows: Dict[str, Dict[str, Any]] = {}
        for row in stocks:
            code = row.get("code")
            if not code or row.get("score") is None or not row.get("action"):
                continue
            rows[str(code)] = {
                "score": float(row["score"]),
                "action": row["action"],
                "price": row.get("price"),
            }
        if not rows:
            return
        self._pre_open_rows = rows
        self._pre_open_at = now_ts
        self._pre_open_label = now.strftime("%H:%M")

    def _capture_pre_open_from_observations(self, now: datetime, now_ts: float) -> None:
        """交易时段：把上一休市段的引擎观测记成基线（仅在它比现有基线更新时）。"""
        if not self._observations:
            return
        in_session, session = self._in_session(now)
        if not in_session:
            return
        boundary = dtime(9, 30) if session == "morning" else dtime(13, 0)
        minutes_after = now.hour * 60 + now.minute - (boundary.hour * 60 + boundary.minute)
        if minutes_after > PRE_OPEN_CAPTURE_WINDOW_MINUTES:
            return
        latest = max(float(obs.get("at") or 0.0) for obs in self._observations.values())
        age = now_ts - latest
        if not (PRE_OPEN_MIN_AGE_SECONDS <= age <= PRE_OPEN_MAX_AGE_SECONDS):
            return
        if self._pre_open_at and latest < float(self._pre_open_at):
            return
        latest_obs = max(self._observations.values(), key=lambda o: float(o.get("at") or 0.0))
        label = str(latest_obs.get("observed_at") or "")[11:16] or None
        rows: Dict[str, Dict[str, Any]] = {}
        for code, obs in self._observations.items():
            score = obs.get("score")
            action = obs.get("action")
            if score is None or not action:
                continue
            rows[str(code)] = {"score": float(score), "action": action, "price": obs.get("price")}
        if not rows:
            return
        self._pre_open_rows = rows
        self._pre_open_at = latest
        self._pre_open_label = label

    def _annotate_pre_open_flip(self, stocks: List[Dict[str, Any]], now_ts: float) -> None:
        """交易时段：与上一休市段快照相比，评分大幅变动或买卖方向反转 → 行内提示。"""
        if not self._pre_open_rows or not self._pre_open_at:
            return
        if now_ts - float(self._pre_open_at) > PRE_OPEN_MAX_AGE_SECONDS:
            # 隔夜或基线停更太久：旧快照已无参考价值，弃用
            self._pre_open_rows = {}
            self._pre_open_at = None
            self._pre_open_label = None
            return
        label = self._pre_open_label or "盘前"
        for row in stocks:
            code = row.get("code")
            base = self._pre_open_rows.get(str(code)) if code else None
            if not base or row.get("score") is None or not row.get("action"):
                continue
            try:
                prev_score = float(base["score"])
                cur_score = float(row["score"])
            except (TypeError, ValueError):
                continue
            prev_action = base.get("action")
            cur_action = row.get("action")
            flipped = abs(cur_score - prev_score) >= PRE_OPEN_FLIP_SCORE or (
                (prev_action in BUY_ACTIONS and cur_action in SELL_ACTIONS)
                or (prev_action in SELL_ACTIONS and cur_action in BUY_ACTIONS)
            )
            if not flipped:
                continue
            # 引擎观测行与快照行共用同一份 entry 字典：先复制再追加，
            # 避免提示被写回观测、在后续快照里反复累积。
            entry = dict(row.get("entry") or {})
            entry["notes"] = [n for n in (entry.get("notes") or []) if n]
            entry["notes"].append(
                f"⚠ 较盘前/午间快照（{label}）翻转：评分 {prev_score:.0f}→{cur_score:.0f}"
                f"（{_ACTION_CN.get(prev_action, prev_action)}→{_ACTION_CN.get(cur_action, cur_action)}），"
                "请勿按旧快照执行")
            entry["pre_open_flip"] = {
                "from_score": round(prev_score, 1),
                "to_score": round(cur_score, 1),
                "from_action": prev_action,
                "to_action": cur_action,
                "captured_at": label,
            }
            row["entry"] = entry

    def cached_watch_snapshot(self, codes: Optional[List[str]] = None, *,
                              force: bool = False) -> Dict[str, Any]:
        """带 TTL 与单飞的只读快照：面板高频轮询不会重复打数据源。

        - TTL：盘中 ``INTRADAY_SNAPSHOT_TTL_SECONDS``（默认 15s），非交易时段
          ``INTRADAY_SNAPSHOT_TTL_CLOSED_SECONDS``（默认 300s）；
        - 单飞：同 key 的并发请求在锁上排队，第二个拿到的是刚填好的同一份结果；
        - ``force=True``（面板点刷新）绕过 TTL，但仍走单飞锁。
        返回值在 ``watch_snapshot()`` 之上多一个 ``cache`` 字段（命中与否/年龄/TTL），
        便于面板显示「这是几秒前的数据」。
        """
        key = ",".join([str(c) for c in (codes or []) if c]) or "*"
        now = _cn_now()
        in_session, session = self._in_session(now)
        ttl = self.snapshot_ttl_seconds if in_session else self.snapshot_ttl_closed_seconds
        with self._snapshot_locks_guard:
            lock = self._snapshot_locks.setdefault(key, threading.Lock())
        with lock:
            cached = self._snapshot_cache.get(key)
            age = (time.time() - float(cached.get("at") or 0)) if cached else None
            if not force and cached is not None and age is not None and age < ttl:
                payload = dict(cached["payload"])
                payload["cache"] = {"hit": True, "age_seconds": round(age, 1), "ttl_seconds": ttl}
            else:
                payload = dict(self.watch_snapshot(codes=codes))
                self._snapshot_cache[key] = {"at": time.time(), "payload": payload}
                payload["cache"] = {"hit": False, "age_seconds": 0.0, "ttl_seconds": ttl}
        payload["session"] = session
        payload["in_session"] = in_session
        return payload

    def status(self) -> Dict[str, Any]:
        """运行状态（纯内存：不取数、不查库）：供面板与运维确认这条线真的在跑。"""
        now = _cn_now()
        in_session, session = self._in_session(now)
        now_ts = time.time()
        fresh = sum(
            1 for obs in self._observations.values()
            if (now_ts - float(obs.get("at") or 0)) <= self.observation_ttl_seconds)
        return {
            "enabled": self.is_enabled(),
            "in_session": in_session,
            "session": session,
            "poll_interval_seconds": self.poll_interval_seconds,
            "kline_interval": self.kline_interval,
            "snapshot_ttl_seconds": self.snapshot_ttl_seconds,
            "snapshot_ttl_closed_seconds": self.snapshot_ttl_closed_seconds,
            "observation_ttl_seconds": self.observation_ttl_seconds,
            "observed_stocks": fresh,
            **self._run_stats,
        }

    def recent_signals(self, days: int = 1, limit: int = 50) -> List[Dict[str, Any]]:
        """最近若干个自然日的执行信号（只读台账，按时间倒序）。"""
        from datetime import timedelta

        from sqlalchemy import desc, select

        from src.storage import IntradayExecutionSignalRecord

        span = max(1, min(30, int(days or 1)))
        size = max(1, min(200, int(limit or 50)))
        since = _cn_now().date() - timedelta(days=span - 1)
        with self.db.get_session() as session:
            rows = session.execute(
                select(IntradayExecutionSignalRecord)
                .where(IntradayExecutionSignalRecord.trade_date >= since)
                .order_by(desc(IntradayExecutionSignalRecord.id))
                .limit(size)
            ).scalars().all()
        out: List[Dict[str, Any]] = []
        for row in rows:
            out.append({
                "id": row.id,
                "code": row.code,
                "name": row.name,
                "signal_type": row.signal_type,
                "action": row.action,
                "score": row.score,
                "bias": row.bias,
                "confidence": row.confidence,
                "probability_up": row.probability_up,
                "current_price": row.current_price,
                "entry_low": row.entry_low,
                "entry_high": row.entry_high,
                "stop_loss": row.stop_loss,
                "target_price": row.target_price,
                "rr_ratio": row.rr_ratio,
                "expected_move_pct": row.expected_move_pct,
                "pattern": row.pattern,
                "reason": row.reason,
                "session": row.session,
                "regime": row.regime,
                "vol_ratio": row.vol_ratio,
                "position_pct": row.position_pct,
                "turnover_cross": row.turnover_cross,
                "trade_date": row.trade_date.isoformat() if row.trade_date else None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            })
        return out

    def save_watch_snapshot(self, out_dir: Union[str, Path],
                            codes: Optional[List[str]] = None) -> Dict[str, Any]:
        """生成盯盘快照并落盘（只读）：latest.json（滚动覆盖）+ snapshots/<时间戳>.json。"""
        snapshot = self.watch_snapshot(codes=codes)
        out_dir = Path(out_dir)
        snap_dir = out_dir / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        ts = snapshot["generated_at"].replace("T", "_").replace(":", "").split(".")[0]
        payload = json.dumps(snapshot, ensure_ascii=False, indent=2, default=str)
        latest_path = out_dir / "latest.json"
        ts_path = snap_dir / f"snapshot_{ts}.json"
        latest_path.write_text(payload, encoding="utf-8")
        ts_path.write_text(payload, encoding="utf-8")
        return {
            "latest": str(latest_path),
            "snapshot": str(ts_path),
            "generated_at": snapshot["generated_at"],
        }

    def start_background_scheduler(self, interval_seconds: Optional[int] = None) -> threading.Thread:
        """启动盘中守护线程：窗口内按固定间隔轮询执行。"""
        interval = interval_seconds or self.poll_interval_seconds

        def _loop() -> None:
            logger.info("[IntradayExec] 盘中盯盘线程已启动（间隔 %ds，K线粒度 %s）", interval, self.kline_interval)
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        try:
                            stats = self.run_once()
                            logger.info(
                                "[IntradayExec] 本轮盯盘完成 session=%s watched=%d signals=%d",
                                stats.get("session"), stats.get("watched"), stats.get("signals"))
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[IntradayExec] 本轮盯盘失败: %s", exc)
                    elif reason != "outside_session":
                        logger.debug("[IntradayExec] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[IntradayExec] 调度检查异常")
                time.sleep(max(10, interval))

        thread = threading.Thread(target=_loop, daemon=True, name="intraday-exec-scheduler")
        thread.start()
        return thread


#: 进程内共享实例：盘中调度线程与 /api/v1/intraday/watch 端点必须用**同一个对象**。
#: 分成两个实例时，面板读到的 ``status.cycles`` 永远是 0、``_observations`` 永远是空的
#: （调度线程刚算完的观测看不见），于是每次轮询都对整池重抓分钟K+行情。
_SHARED_SERVICE: Optional["IntradayExecutionService"] = None
_SHARED_SERVICE_LOCK = threading.Lock()


def get_shared_service() -> "IntradayExecutionService":
    """返回进程内共享的盯盘服务单例（调度与只读快照共用观测/缓存/运行状态）。"""
    global _SHARED_SERVICE
    if _SHARED_SERVICE is None:
        with _SHARED_SERVICE_LOCK:
            if _SHARED_SERVICE is None:
                _SHARED_SERVICE = IntradayExecutionService()
    return _SHARED_SERVICE


def run_intraday_execution_once() -> Dict[str, Any]:
    """CLI/定时任务入口：执行一轮盘中盯盘（供 main.py / 脚本调用）。"""
    return IntradayExecutionService().run_once()
