# -*- coding: utf-8 -*-
"""交易数据监控服务：后台轮询 → 评测 → 留痕 → 强信号通知。

线程模型沿用 ``src/services/alert_worker.py``：API 进程内单实例守护线程，交易时段内按
配置间隔跑一轮，异常自愈不退出。监控只读（预测文件 + 行情接口），不写业务库；
提醒统一追加到 JSONL，强信号才复用现有通知渠道。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Deque, Dict, List, Optional

from src.services.trading_monitor import journal
from src.services.trading_monitor.config import MonitorConfig, load_config
from src.services.trading_monitor.engine import (
    ACTION_ENTRY,
    ACTION_EXIT,
    LEVEL_DEVIATION_WARN,
    LEVEL_KEY_CONFIRM,
    LEVEL_STRONG_SIGNAL,
    evaluate,
)
from src.services.trading_monitor.predictions import load_predictions
from src.services.trading_monitor.snapshot import MarketSnapshot, TencentSnapshotProvider
from src.services.trading_monitor.universe import UniverseProvider, WatchUniverse

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))

_SERVICE: Optional["TradingMonitorService"] = None
_SERVICE_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_STOP = threading.Event()
_THREAD_LOCK = threading.Lock()


def _iso(ts: Optional[float]) -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def is_trading_session(now: Optional[datetime] = None) -> bool:
    """北京时间周一至周五 09:15–15:05（含集合竞价与收盘）视为交易时段。"""
    from data_provider.base import cn_is_trading_session

    return cn_is_trading_session(now)


class TradingMonitorService:
    def __init__(
        self,
        config: Optional[MonitorConfig] = None,
        *,
        provider: Optional[Any] = None,
        now_provider: Callable[[], float] = time.time,
        notifier: Optional[Any] = None,
        predictions_loader: Optional[Callable[[], Any]] = None,
        universe_provider: Optional[UniverseProvider] = None,
        session_checker: Optional[Callable[[], bool]] = None,
    ) -> None:
        self.config = config or load_config()
        self.predictions_loader = predictions_loader or load_predictions
        self.provider = provider or TencentSnapshotProvider(
            chunk_size=self.config.snapshot_chunk_size,
            max_workers=self.config.snapshot_workers,
            timeout_s=self.config.request_timeout_s,
        )
        self.now_provider = now_provider
        self.notifier = notifier
        self.universe_provider = universe_provider or UniverseProvider(self.config)
        # 可注入以便测试固定交易时段；生产默认按北京时间判断。
        self.session_checker = session_checker or is_trading_session
        self._lock = threading.RLock()
        self._last_level: Dict[str, int] = {}
        self._last_emit_at: Dict[tuple, float] = {}
        self._recent: Deque[Dict[str, Any]] = deque(maxlen=300)
        #: 留痕幂等去重的当日已写键（仅 config.journal_dedupe 开启时生效），跨交易日清空。
        self._journal_seen: Dict[tuple, str] = {}
        self._journal_day: str = ""
        self._session_active = False
        self._last_snapshot: Optional[MarketSnapshot] = None
        self._latest: Dict[str, Any] = self._empty_state()
        # 全市场强信号独立缓存：与 focused 后台线程的 _latest 完全隔离，
        # 只服务只读按需接口，不写 journal、不推送、不改变告警去重状态。
        self._all_strong_cache: Optional[Dict[str, Any]] = None
        self._all_strong_cache_at: float = 0.0
        # 全市场专用回退快照（P-11）：与 run_once 写入的 _last_snapshot 彻底分离。
        # run_once 在 focused 模式下只抓关注池并写 _last_snapshot；若全市场接口失败时
        # 沿用它，就会用关注池行情冒充全市场结果，而 universe 仍按全市场统计。
        # 该字段只由 all_market_strong_signals 的全市场抓取写入，杜绝口径串味。
        self._last_all_market_snapshot: Optional[MarketSnapshot] = None

    # ── 对外读取 ────────────────────────────────────────────────────────
    def _empty_state(self) -> Dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "session_active": False,
            "target_date": "",
            "prediction_stale": False,
            "predictions_generated_at": "",
            "snapshot_at": None,
            "data_age_ms": None,
            "snapshot_elapsed_ms": None,
            "universe": 0,
            "universe_total": 0,
            "watch_universe": None,
            "quoted": 0,
            "evaluated": 0,
            "counts": {
                LEVEL_DEVIATION_WARN: 0,
                LEVEL_KEY_CONFIRM: 0,
                LEVEL_STRONG_SIGNAL: 0,
                ACTION_ENTRY: 0,
                ACTION_EXIT: 0,
            },
            "stats": {"avg_match": None, "median_lc_pct": None},
            "signals": [],
            "last_run_at": None,
            "interval_ms": self.config.interval_ms,
            "thresholds": self._thresholds(),
            "error": None,
            "note": "监控默认关闭；设置 DSA_TRADING_MONITOR_ENABLED=true 后交易时段自动运行",
        }

    def _thresholds(self) -> Dict[str, Any]:
        cfg = self.config
        return {
            "lc_warn_pct": cfg.lc_warn_pct,
            "lc_confirm_pct": cfg.lc_confirm_pct,
            "lc_strong_pct": cfg.lc_strong_pct,
            "dev_warn_pct": cfg.dev_warn_pct,
            "match_confirm_min": cfg.match_confirm_min,
            "match_strong_min": cfg.match_strong_min,
            "entry_lc_pct": cfg.entry_lc_pct,
            "exit_break_pct": cfg.exit_break_pct,
        }

    @property
    def session_active(self) -> bool:
        return self._session_active

    def set_session_active(self, active: bool) -> None:
        with self._lock:
            self._session_active = active

    def latest(self) -> Dict[str, Any]:
        with self._lock:
            payload = dict(self._latest)
            payload["signals"] = list(self._latest.get("signals") or [])
            payload["counts"] = dict(self._latest.get("counts") or {})
            payload["stats"] = dict(self._latest.get("stats") or {})
            payload["session_active"] = self._session_active
            # 以当前配置为准：运行期改开关（测试/热更新）后不要继续报旧的 enabled
            payload["enabled"] = self.config.enabled
            if not payload["enabled"]:
                payload["note"] = (
                    "监控默认关闭；设置 DSA_TRADING_MONITOR_ENABLED=true 后交易时段自动运行"
                )
            elif self._session_active:
                payload["note"] = "监控运行中；data_age_ms 为快照取到 → 本次评测的真实间隔"
            else:
                payload["note"] = (
                    "非交易时段（周一至周五 09:15–15:05）监控休眠，开盘后自动运行"
                )
            return payload

    def recent_alerts(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._recent)[-limit:]

    def journal_alerts(self, limit: int = 50) -> List[Dict[str, Any]]:
        return journal.tail(self.config.alert_log_path, limit)

    # ── 全市场强信号（只读按需接口，独立于 focused 后台线程） ─────────────
    def all_market_strong_signals(
        self,
        *,
        top_n: Optional[int] = None,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        """扫描全市场当日预测 ∩ 实时行情，仅返回 ``strong_signal`` 强交易信号。

        设计要点：
        - 后台线程在 focused 模式下只评测关注池，本接口是并行的只读通路，
          **不写 journal、不推送、不改 _latest / 告警去重状态**，避免污染现有语义；
        - 全市场取数较贵，按 ``all_strong_cache_s`` 做短 TTL 缓存，供前端秒级轮询复用；
          ``refresh=true`` 可强制跳过缓存立即重扫；
        - ``top_n`` 在返回侧截断（5/10/全部），缓存始终保存完整排序结果，
          切换数量开关不会再触发全市场重扫。
        """
        # 非交易时段行情里的 price 只是上一交易日收盘价，不能当「实时价」评测
        # 下一交易日预测，更不能据此生成强信号/入场提示。优先于缓存判断，
        # 收盘后即使 TTL 未到也必须作废盘中缓存。
        if not self.session_checker():
            with self._lock:
                self._all_strong_cache = None
                self._all_strong_cache_at = 0.0
                self._last_all_market_snapshot = None
            target_date, all_predictions, stale, generated_at = self.predictions_loader()
            data = {
                "enabled": self.config.enabled,
                "session_active": False,
                "target_date": target_date,
                "prediction_stale": stale,
                "predictions_generated_at": generated_at,
                "scope": "all",
                "universe_total": len(all_predictions),
                "universe": len(all_predictions),
                "quoted": 0,
                "evaluated": 0,
                "strong_total": 0,
                "signals": [],
                "data_age_ms": None,
                "snapshot_at": None,
                "last_run_at": _iso(self.now_provider()),
                "interval_ms": self.config.interval_ms,
                "cache_ttl_s": self.config.all_strong_cache_s,
                "fallback_scope": None,
                "error": None,
                "note": "非交易时段无实时现价，已跳过强信号评测；行情价仅为上一交易日收盘",
            }
            return self._truncate_strong(data, top_n, cache_hit=False)

        now_ts = self.now_provider()
        with self._lock:
            cached = self._all_strong_cache
            cache_age = (
                now_ts - self._all_strong_cache_at if self._all_strong_cache_at else None
            )
            cache_valid = (
                cached is not None
                and not refresh
                and cache_age is not None
                and cache_age <= self.config.all_strong_cache_s
            )
        if cache_valid and cached is not None:
            return self._truncate_strong(cached, top_n, cache_hit=True)

        target_date, all_predictions, stale, generated_at = self.predictions_loader()
        base: Dict[str, Any] = {
            "enabled": self.config.enabled,
            "session_active": True,
            "target_date": target_date,
            "prediction_stale": stale,
            "predictions_generated_at": generated_at,
            "scope": "all",
            "universe_total": len(all_predictions),
            "data_age_ms": None,
            "snapshot_at": None,
            "last_run_at": _iso(now_ts),
            "interval_ms": self.config.interval_ms,
            "cache_ttl_s": self.config.all_strong_cache_s,
            "fallback_scope": None,
            "error": None,
        }
        if not all_predictions:
            # 预测源已不可用：必须作废旧缓存。否则用户点「重扫」后虽然本次返回
            # prediction_unavailable，但下一次普通轮询仍在 TTL 内命中旧缓存，
            # 继续展示基于陈旧/失效预测的强信号，与「预测不可用」状态自相矛盾。
            with self._lock:
                self._all_strong_cache = None
                self._all_strong_cache_at = 0.0
            base.update({
                "universe": 0,
                "quoted": 0,
                "evaluated": 0,
                "strong_total": 0,
                "signals": [],
                "error": "prediction_unavailable",
            })
            return base

        snapshot = self.provider.fetch(all_predictions.keys())
        age_ms = snapshot.age_ms(now_ts)
        # 取数失败时沿用上一份**全市场**有效快照，避免误判为「强信号归零」。
        # 关键：必须读专用的 _last_all_market_snapshot，绝不读 run_once 写入的
        # _last_snapshot（后者在 focused 模式只含关注池行情，会让「全量」口径串味）。
        if (
            not snapshot.quotes
            and self._last_all_market_snapshot is not None
            and self._last_all_market_snapshot.quotes
        ):
            snapshot = self._last_all_market_snapshot
            age_ms = snapshot.age_ms(now_ts)
            error = "snapshot_refresh_failed_using_last"
            fallback_scope = "all_market_last"
        else:
            error = snapshot.error
            fallback_scope = None
            if snapshot.quotes:
                self._last_all_market_snapshot = snapshot

        results: List[Dict[str, Any]] = []
        for code, prediction in all_predictions.items():
            quote = snapshot.quotes.get(code)
            if not quote:
                continue
            item = evaluate(prediction, quote, self.config, snapshot_at=snapshot.fetched_at)
            if item is None or item.get("level") != LEVEL_STRONG_SIGNAL:
                continue
            item["data_age_ms"] = int(age_ms) if age_ms is not None else None
            item["watch_source"] = ""
            results.append(item)

        # 强信号排序：LC 低→收幅度优先，匹配度次之（与 snapshot 主榜一致）。
        results.sort(
            key=lambda item: (
                float(item.get("lc_actual_low_to_close_pct") or 0.0),
                float(item.get("match_score") or 0.0),
            ),
            reverse=True,
        )
        data = dict(base)
        data.update({
            "universe": len(all_predictions),
            "quoted": len(snapshot.quotes),
            "evaluated": len(snapshot.quotes),
            "strong_total": len(results),
            "signals": results,
            "data_age_ms": int(age_ms) if age_ms is not None else None,
            "snapshot_at": _iso(snapshot.fetched_at),
            "error": error,
            "fallback_scope": fallback_scope,
            "cache_hit": False,
        })
        with self._lock:
            self._all_strong_cache = data
            self._all_strong_cache_at = self.now_provider()
        return self._truncate_strong(data, top_n, cache_hit=False)

    @staticmethod
    def _truncate_strong(
        data: Dict[str, Any],
        top_n: Optional[int],
        *,
        cache_hit: bool,
    ) -> Dict[str, Any]:
        """在返回侧截断强信号数量；缓存始终保存完整结果。"""
        payload = dict(data)
        signals = list(data.get("signals") or [])
        if top_n is not None:
            try:
                n = max(1, int(top_n))
            except (TypeError, ValueError):
                n = None
            if n is not None:
                signals = signals[:n]
        payload["signals"] = signals
        payload["shown"] = len(signals)
        payload["cache_hit"] = cache_hit
        return payload

    # ── 主循环 ──────────────────────────────────────────────────────────
    def run_once(self) -> Dict[str, Any]:
        """执行一轮：取快照 → 逐只评测 → 生成提醒 → 更新状态。"""
        if not self.config.enabled:
            return self.latest()

        target_date, all_predictions, stale, generated_at = self.predictions_loader()
        if not all_predictions:
            with self._lock:
                self._latest.update({
                    "enabled": True,
                    "universe": 0,
                    "quoted": 0,
                    "evaluated": 0,
                    "error": "prediction_unavailable",
                    "target_date": target_date,
                    "prediction_stale": stale,
                    "last_run_at": _iso(self.now_provider()),
                })
            return self.latest()

        # 关注池：focused 模式下只评测「持仓 ∪ 选股 ∪ 自选」∩ 当日预测，
        # 并把每只票的来源标签注入 prediction，随信号/提醒一起留痕。
        predictions, watch = self.universe_provider.intersect_predictions(all_predictions)
        if watch.mode == "focused" and not predictions:
            with self._lock:
                self._latest.update({
                    "enabled": True,
                    "universe": len(all_predictions),
                    "quoted": 0,
                    "evaluated": 0,
                    "error": "focus_universe_empty",
                    "target_date": target_date,
                    "prediction_stale": stale,
                    "watch_universe": watch.as_dict(),
                    "last_run_at": _iso(self.now_provider()),
                })
            return self.latest()
        # 不原地修改 predictions_loader 的返回（调用方可能复用同一份缓存 dict），
        # 浅拷贝后再注入来源标签，避免跨轮污染。全市场模式没有来源标签（watch.sources 为空），
        # 跳过逐只浅拷贝（5400 只 × 1s 一轮的固定开销，且 evaluate 不读 watch_source）。
        if watch.sources:
            predictions = {
                code: {**item, "watch_source": watch.sources.get(code, "")}
                for code, item in predictions.items()
            }

        snapshot = self.provider.fetch(predictions.keys())
        now_ts = self.now_provider()
        age_ms = snapshot.age_ms(now_ts)

        # 本轮完全取不到行情时，保留上一份有效快照的价格（只更新 data_age），
        # 避免把「数据源抖动」误判成「全市场回到正常」。
        if not snapshot.quotes and self._last_snapshot is not None and self._last_snapshot.quotes:
            snapshot = self._last_snapshot
            age_ms = snapshot.age_ms(now_ts)
            error = "snapshot_refresh_failed_using_last"
        else:
            error = snapshot.error
            if snapshot.quotes:
                self._last_snapshot = snapshot

        results: List[Dict[str, Any]] = []
        for code, prediction in predictions.items():
            quote = snapshot.quotes.get(code)
            if not quote:
                continue
            item = evaluate(prediction, quote, self.config, snapshot_at=snapshot.fetched_at)
            if item is None:
                continue
            item["data_age_ms"] = int(age_ms) if age_ms is not None else None
            item["watch_source"] = prediction.get("watch_source") or ""
            results.append(item)

        self._emit_alerts(results, now_ts)
        state = self._build_state(
            target_date=target_date,
            predictions=predictions,
            snapshot=snapshot,
            age_ms=age_ms,
            generated_at=generated_at,
            stale=stale,
            results=results,
            error=error,
            now_ts=now_ts,
            watch=watch,
            universe_total=len(all_predictions),
        )
        with self._lock:
            self._latest = state
        return self.latest()

    def _emit_alerts(self, results: List[Dict[str, Any]], now_ts: float) -> int:
        emitted = 0
        pending: List[Dict[str, Any]] = []
        # 留痕去重按北京时间交易日隔离：换日清空已写键（服务常驻跨日时不会漏写）。
        day = (_iso(now_ts) or "")[:10]
        if self.config.journal_dedupe and day != self._journal_day:
            self._journal_seen.clear()
            self._journal_day = day
        for item in results:
            rank = int(item.get("level_rank") or 0)
            if rank <= 0:
                continue
            code = item["stock_code"]
            key = (code, item.get("level"), item.get("action"))
            with self._lock:
                last_rank = self._last_level.get(code, 0)
                last_at = self._last_emit_at.get(key, 0.0)
                if rank < last_rank:
                    self._last_level[code] = rank
                    continue
                if rank == last_rank and now_ts - last_at < self.config.cooldown_seconds:
                    continue
                escalated = rank > last_rank
                record = self._build_record(item, now_ts)
                self._last_level[code] = rank
                self._last_emit_at[key] = now_ts
                self._recent.append(record)
            emitted += 1
            # 幂等留痕（opt-in）：同一交易日同一 key 只落盘一次；_recent 与推送语义不变。
            need_write = not (
                self.config.journal_dedupe and self._journal_seen.get(key) == day
            )
            if need_write:
                pending.append(record)
                if self.config.journal_dedupe:
                    self._journal_seen[key] = day
            # 只有等级**升高**到强信号时才推送；同一等级在冷却后重复留痕但不重复打扰
            if (
                escalated
                and item.get("level") == LEVEL_STRONG_SIGNAL
                and self.config.notify_strong
            ):
                self._notify(record)
        # 一轮的留痕合并为一次落盘：逐条 open/close 在 Windows 上 ~4.7ms/条，
        # 全市场一轮数千条会阻塞监控线程数十秒。
        if pending:
            journal.append_many(self.config.alert_log_path, pending)
        return emitted

    def _build_record(self, item: Dict[str, Any], now_ts: float) -> Dict[str, Any]:
        return {
            "triggered_at": _iso(now_ts),
            "stock_code": item.get("stock_code"),
            "stock_name": item.get("stock_name"),
            "level": item.get("level"),
            "level_label": item.get("level_label"),
            "action": item.get("action"),
            "action_label": item.get("action_label"),
            "lc_actual_low_to_close_pct": item.get("lc_actual_low_to_close_pct"),
            "lc_actual_low_to_high_pct": item.get("lc_actual_low_to_high_pct"),
            "lc_pred_low_to_close_pct": item.get("lc_pred_low_to_close_pct"),
            "lc_pred_low_to_high_pct": item.get("lc_pred_low_to_high_pct"),
            "actual_ohlc": item.get("actual"),
            "predicted_ohlc": item.get("predicted"),
            "dev_pct": item.get("dev_pct"),
            "dev_avg_abs_pct": item.get("dev_avg_abs_pct"),
            "match_score": item.get("match_score"),
            "target_date": item.get("target_date"),
            "prev_close": item.get("prev_close"),
            "watch_source": item.get("watch_source") or "",
            "data_age_ms": item.get("data_age_ms"),
            "snapshot_at": _iso(item.get("snapshot_at")),
            "reasons": item.get("reasons"),
        }

    def _notify(self, record: Dict[str, Any]) -> None:
        title = (
            f"强交易信号 | {record.get('stock_name') or ''}"
            f"（{record.get('stock_code')}）"
        )
        content = "；".join(record.get("reasons") or []) or "触发强交易信号"
        content += (
            f"\nLC 低→收 {record.get('lc_actual_low_to_close_pct')}%，"
            f"匹配度 {record.get('match_score')}，"
            f"动作：{record.get('action_label')}"
        )
        # 统一走提醒总线：与吸筹/持仓信号共用一套去重与通知出口。
        # 若测试注入了自定义 notifier，仍直接调用它，保持既有测试语义。
        if self.notifier is not None:
            try:
                from src.notification import NotificationBuilder

                alert = NotificationBuilder.build_simple_alert(
                    title=title, content=content, alert_type="warning"
                )
                self.notifier.send_with_results(alert, route_type="alert")
            except Exception as exc:  # noqa: BLE001
                logger.warning("[TradingMonitor] 强信号通知失败: %s", exc)
            return
        from src.services import monitor_alert_bus

        monitor_alert_bus.emit(
            source="trading_monitor",
            code=str(record.get("stock_code") or ""),
            name=str(record.get("stock_name") or ""),
            title=title,
            content=content,
            level="warning",
            action=str(record.get("action") or ""),
            notify=True,
        )

    def _build_state(
        self,
        *,
        target_date: str,
        predictions: Dict[str, Dict[str, Any]],
        snapshot: MarketSnapshot,
        age_ms: Optional[float],
        generated_at: str,
        stale: bool,
        results: List[Dict[str, Any]],
        error: Optional[str],
        now_ts: float,
        watch: Optional[WatchUniverse] = None,
        universe_total: Optional[int] = None,
    ) -> Dict[str, Any]:
        counts = {
            LEVEL_DEVIATION_WARN: 0,
            LEVEL_KEY_CONFIRM: 0,
            LEVEL_STRONG_SIGNAL: 0,
            ACTION_ENTRY: 0,
            ACTION_EXIT: 0,
        }
        for item in results:
            level = item.get("level")
            if level in counts:
                counts[level] += 1
            action = item.get("action")
            if action in counts:
                counts[action] += 1

        ordered = sorted(
            results,
            key=lambda item: (
                int(item.get("level_rank") or 0),
                float(item.get("lc_actual_low_to_close_pct") or 0.0),
                float(item.get("match_score") or 0.0),
            ),
            reverse=True,
        )
        signals = [item for item in ordered if int(item.get("level_rank") or 0) > 0]
        if not signals:
            signals = ordered[: self.config.max_items]
        signals = signals[: self.config.max_items]

        matches = [float(item["match_score"]) for item in results if item.get("match_score") is not None]
        lcs = [
            float(item["lc_actual_low_to_close_pct"])
            for item in results
            if item.get("lc_actual_low_to_close_pct") is not None
        ]
        avg_match = round(sum(matches) / len(matches), 2) if matches else None
        median_lc = None
        if lcs:
            ordered_lcs = sorted(lcs)
            median_lc = round(ordered_lcs[len(ordered_lcs) // 2], 2)

        state = self._empty_state()
        state.update({
            "enabled": True,
            "watch_universe": watch.as_dict() if watch else None,
            "universe_total": universe_total if universe_total is not None else len(predictions),
            "target_date": target_date,
            "prediction_stale": stale,
            "predictions_generated_at": generated_at,
            "snapshot_at": _iso(snapshot.fetched_at),
            "data_age_ms": int(age_ms) if age_ms is not None else None,
            "snapshot_elapsed_ms": int(snapshot.elapsed_ms) if snapshot.elapsed_ms else None,
            "universe": len(predictions),
            "quoted": len(snapshot.quotes),
            "evaluated": len(results),
            "counts": counts,
            "stats": {"avg_match": avg_match, "median_lc_pct": median_lc},
            "signals": signals,
            "last_run_at": _iso(now_ts),
            "interval_ms": self.config.interval_ms,
            "thresholds": self._thresholds(),
            "error": error,
            "note": "data_age_ms 为「本轮取到快照」到「本次评测」的真实间隔；上游刷新能力决定下限",
        })
        return state


# ── 进程级单例与启动入口 ────────────────────────────────────────────────
def get_service() -> TradingMonitorService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = TradingMonitorService()
        return _SERVICE


def reset_service_for_tests(service: Optional[TradingMonitorService]) -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = service


def start_trading_monitor() -> Optional[threading.Thread]:
    """启动交易监控守护线程（默认关闭；单实例、自愈）。"""
    config = load_config()
    if not config.enabled:
        logger.info(
            "[TradingMonitor] 未启用（DSA_TRADING_MONITOR_ENABLED != true），跳过监控线程"
        )
        return None

    global _THREAD
    with _THREAD_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return _THREAD
        _STOP.clear()
        service = get_service()
        service.config = config
        # provider 在构造时绑定了 config；仅替换 service.config 会让关注池模式/缓存 TTL
        # 继续走旧值，必须在启动时同步重建。
        if getattr(service.universe_provider, "config", None) is not config:
            service.universe_provider = UniverseProvider(config)
        interval = max(0.2, config.interval_ms / 1000.0)
        idle = max(5.0, float(config.idle_seconds))

        def _loop() -> None:
            logger.info(
                "[TradingMonitor] 监控线程已启动：间隔 %.2fs，目标日预测只读，提醒写入 %s",
                interval,
                config.alert_log_path,
            )
            while not _STOP.is_set():
                if not is_trading_session():
                    service.set_session_active(False)
                    _STOP.wait(idle)
                    continue
                service.set_session_active(True)
                tick_started = time.monotonic()
                try:
                    service.run_once()
                except Exception as exc:  # noqa: BLE001 - 后台线程必须自愈
                    logger.warning("[TradingMonitor] 本轮评测失败: %s", exc)
                # 按「开始到开始」对齐节奏：取数耗时计入间隔，尽量保持 1s 一轮；
                # 取数本身超过间隔时立即进入下一轮，不再额外等待。
                elapsed = time.monotonic() - tick_started
                _STOP.wait(max(0.05, interval - elapsed))

        _THREAD = threading.Thread(target=_loop, daemon=True, name="trading-monitor")
        _THREAD.start()
        return _THREAD


def stop_trading_monitor() -> None:
    _STOP.set()
