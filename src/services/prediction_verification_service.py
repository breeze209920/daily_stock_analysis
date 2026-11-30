# -*- coding: utf-8 -*-
"""融合预测验证服务 (Prediction Verification Service)

目标：对开盘前综合研判（market_review）输出的个股分析预测
（短期 1-3 日 / 中期 1-2 周方向），用未来真实收盘价做方向命中验证，
形成「技术 × 资讯 × 价值」融合预测的独立命中率台账，
与 trend_eval_records（纯技术信号 walk-forward 回放）互补对照。

口径（与 docs/个股预测与K线精准度研究.md 对齐）：
- 预测方向 = market_review.stock_section.stocks[].short_term / medium_term.direction；
- 验证窗口：短期用 3 个交易日后收盘、中期用 10 个交易日后收盘（1/5 日作参考）；
- 命中 = 方向与真实涨跌一致（看多 → fwd>0、看空 → fwd<0、震荡不计方向命中）；
- code + record_date 唯一：同一交易日每只股票只保留一份预测快照。

CLI：python -m src.services.prediction_verification_service --daily/--sync/--verify/--summary
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.services.pre_market_service import _cn_now, _is_in_window, _normalize_window
from src.storage import DatabaseManager, MarketReviewAnalysis, StockPredictionRecord
from src.utils.data_processing import safe_json_loads
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

# 验证窗口（未来第 N 个交易日收盘 vs 预测基准收盘）
VERIFY_HORIZONS = (1, 3, 5, 10)
# 短期预测代表窗口 / 中期预测代表窗口（对齐 market_review 的 1-3 日、1-2 周口径）
SHORT_VERIFY_HORIZON = 3
MEDIUM_VERIFY_HORIZON = 10
# 反向偏离判定阈值：预测方向与真实走势显著相反（%）时计入「反向偏离」，
# 用于门禁监控（反向偏离率较基线上升 >2pp 即判定劣化）
REVERSE_DEVIATION_PCT = 3.0
# 「震荡」命中口径：
#   - "market_median"：跑赢同期全市场收益中位数（相对基准，随机标的理论命中率≈50%）
#   - "absolute"：|未来收益| <= 1%（旧口径，仅在基准不可用时回退）
OSCILLATION_BASIS_MARKET_MEDIAN = "market_median"
OSCILLATION_BASIS_ABSOLUTE = "absolute"
# 旧绝对口径的震荡带（±%）
OSCILLATION_ABSOLUTE_BAND_PCT = 1.0

# 预测分值分档（区分度单调性检验用）。边界按重归一化后的分值（-1~1）设定：
# 技术面归一化 (score-50)/50，在 A 股常见评分区间 30-70 下取值约 ±0.4，
# 故 ±0.05 / ±0.15 足以把「弱信号」与「强信号」分开。
SCORE_BUCKETS: Tuple[Tuple[str, float, float], ...] = (
    ("≤-0.15", -1.0001, -0.15),
    ("-0.15~-0.05", -0.15, -0.05),
    ("-0.05~0.05", -0.05, 0.05),
    ("0.05~0.15", 0.05, 0.15),
    (">0.15", 0.15, 1.0001),
)
# 调度配置
PRED_VERIFY_ENABLED_ENV = "PRED_VERIFY_ENABLED"
PRED_VERIFY_START_TIME_ENV = "PRED_VERIFY_START_TIME"
PRED_VERIFY_END_TIME_ENV = "PRED_VERIFY_END_TIME"
DEFAULT_VERIFY_START_TIME = "15:05"
DEFAULT_VERIFY_END_TIME = "23:59"


def _entry_hit(entry: Any) -> Optional[bool]:
    """从 ``verify_horizons`` 的单个 horizon 条目取命中标记：True / False / None（无法判定）。

    写入方 :meth:`PredictionVerificationService._verify_records_for_code` 落库的字段是
    ``{"fwd_return", "hit": bool, "actual_close", "mfe", "mae", "bench_median", "bench_basis"}``，
    而此前两个读取方（``get_stock_hit_rate`` / ``get_hit_rate_map``）只认
    ``entry["outcome"] in ("hit", "miss")`` —— 与写入方的 ``hit`` 永不匹配，
    于是命中率恒为空、``KLinePredictor._recent_hit_rate`` 永远拿不到值。
    这里统一取值口径，并兼容 ``outcome`` 的历史/外部写法。
    """
    if isinstance(entry, dict):
        hit = entry.get("hit")
        if isinstance(hit, bool):
            return hit
        outcome = entry.get("outcome")
        if outcome in ("hit", "miss"):
            return outcome == "hit"
        return None
    if entry in ("hit", "miss"):
        return entry == "hit"
    return None


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return str(obj)


class PredictionVerificationService:
    """开盘前综合研判个股预测的方向验证与命中率台账。"""

    FETCH_TIMEOUT_SECONDS = 60.0
    # 结算所需的历史长度（与原实现 ``get_daily_data(days=160)`` 保持一致）
    HISTORY_DAYS = 160
    # 复权基准一致性容差：base 与数据源收盘的偏差超过此值即认定「基准不同」。
    # 相对 0.1% 保证远小于 hit 阈值（FRICTION_COST_PCT=0.0015）；再叠加一个「一个
    # 最小价格变动 0.01 + 余量」的绝对下限，避免低价股（如 2 元）仅因分位舍入误判。
    BASIS_TOLERANCE_PCT = 0.001
    BASIS_TOLERANCE_ABS = 0.011

    def __init__(
        self,
        horizons: Sequence[int] = VERIFY_HORIZONS,
        db_manager: Optional[DatabaseManager] = None,
    ):
        self.horizons = tuple(int(h) for h in horizons)
        self.db = db_manager or DatabaseManager.get_instance()
        # 全市场「按交易日涨跌幅中位数」序列：单次扫描仓库后进程内缓存
        self._median_series: Optional[List[Tuple[date, float]]] = None
        self._ensure_prediction_columns()

    @staticmethod
    def _ensure_prediction_columns() -> None:
        """轻量迁移：stock_prediction_records 缺列时 ALTER 补齐（stop_loss）。"""
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                from sqlalchemy import text

                cols = [r[1] for r in session.execute(
                    text("PRAGMA table_info(stock_prediction_records)")).fetchall()]
                if "stop_loss" not in cols:
                    session.execute(text(
                        "ALTER TABLE stock_prediction_records ADD COLUMN stop_loss FLOAT"))
                    logger.info("[PredVerify] stock_prediction_records 已补充 stop_loss 列")
                session.commit()
        except Exception as exc:  # noqa: BLE001 - 表不存在等场景不阻断
            logger.debug("[PredVerify] 预测表列迁移跳过: %s", exc)

    # ------------------------------------------------------------------
    # 预测快照同步（从 market_review 报告）
    # ------------------------------------------------------------------
    def _get_market_review_by_date(self, record_date: date) -> Optional[MarketReviewAnalysis]:
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(MarketReviewAnalysis).where(MarketReviewAnalysis.record_date == record_date)
                ).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询 %s 综合研判失败: %s", record_date, exc)
            return None

    def _get_latest_market_review(self) -> Optional[MarketReviewAnalysis]:
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(MarketReviewAnalysis).order_by(MarketReviewAnalysis.record_date.desc()).limit(1)
                ).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询最近综合研判失败: %s", exc)
            return None

    def _extract_forecasts(self, analysis: MarketReviewAnalysis, record_date: date) -> List[Dict[str, Any]]:
        """从综合研判报告提取个股预测快照（不含 technical/news 冗余明细）。

        **无有效基准价的条目直接剔除，不进预测台账**：结算式是 ``actual / close - 1``，
        且 :meth:`_verify_records_for_code` 对 ``base <= 0`` 一律 ``continue``，因此
        ``close<=0`` 的台账行永远拿不到 ``verify_horizons``，只会让所属 cohort 一直
        「缺 N 条」，把复核门禁（``scripts/recheck_3d.py``）永久卡死。
        这类条目的成因是资讯关联把「无可取行情」的代码带进了个股池，实测两类：
        尚未上市（如 301718 上市日 2026-10-22，却在 10-09 出现在报告里）、
        上市首日尚无前收（如 920157，当日 15:05 生成报告时仓库尚未落当日 K 线），
        以及本地无行情源的港股/韩股代码。报告展示保持不变，仅是不进台账。
        """
        payload = analysis.to_dict().get("payload") or {}
        report = payload.get("report") or {}
        stocks = (report.get("stock_section") or {}).get("stocks") or []
        records: List[Dict[str, Any]] = []
        skipped_no_price: List[str] = []
        for s in stocks:
            code = str(s.get("code") or "").strip()
            if not code:
                continue
            try:
                close = float(s.get("close"))
            except (TypeError, ValueError):
                close = 0.0
            if close <= 0:
                skipped_no_price.append(code)
                continue
            short_term = s.get("short_term") or {}
            medium_term = s.get("medium_term") or {}
            records.append({
                "code": code,
                "name": s.get("name") or "",
                "close": close,
                "short_direction": short_term.get("direction"),
                "short_score": short_term.get("score"),
                "medium_direction": medium_term.get("direction"),
                "medium_score": medium_term.get("score"),
                "tech_score": s.get("tech_score"),
                "news_count": s.get("news_count"),
                "news_impact": s.get("news_impact"),
                "value_rating": s.get("value_rating"),
                "support_levels": s.get("support_levels") or [],
                "resistance_levels": s.get("resistance_levels") or [],
                "stop_loss": s.get("stop_loss"),
                "explanation": s.get("explanation", ""),
                "record_date": record_date.isoformat(),
            })
        if skipped_no_price:
            logger.info(
                "[PredVerify] %s 跳过 %d 条无基准价的预测（不可结算）：%s",
                record_date,
                len(skipped_no_price),
                ",".join(skipped_no_price[:8]) + ("…" if len(skipped_no_price) > 8 else ""),
            )
        return records

    def save_records(
        self,
        records: Sequence[Dict[str, Any]],
        record_date: date,
        force: bool = False,
    ) -> List[Dict[str, Any]]:
        """持久化预测快照（code + record_date 唯一；force 允许覆盖）。"""
        saved: List[Dict[str, Any]] = []
        try:
            with self.db.get_session() as session:
                for r in records:
                    code = str(r.get("code") or "").strip()
                    if not code:
                        continue
                    payload = json.dumps(r, ensure_ascii=False, default=_json_default)
                    existing = session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date == record_date,
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        if not force:
                            saved.append(existing.to_dict())
                            continue
                        existing.name = r.get("name")
                        existing.close = r.get("close")
                        existing.short_direction = r.get("short_direction")
                        existing.short_score = r.get("short_score")
                        existing.medium_direction = r.get("medium_direction")
                        existing.medium_score = r.get("medium_score")
                        existing.payload = payload
                        # force 重跑：重置验证状态，等待重新验证
                        existing.verify_horizons = None
                        existing.verified_at = None
                        session.commit()
                        session.refresh(existing)
                        saved.append(existing.to_dict())
                        continue
                    row = StockPredictionRecord(
                        code=code,
                        record_date=record_date,
                        name=r.get("name"),
                        close=r.get("close"),
                        short_direction=r.get("short_direction"),
                        short_score=r.get("short_score"),
                        medium_direction=r.get("medium_direction"),
                        medium_score=r.get("medium_score"),
                        payload=payload,
                    )
                    session.add(row)
                    session.commit()
                    session.refresh(row)
                    saved.append(row.to_dict())
        except IntegrityError:
            logger.warning("[PredVerify] %s 预测快照保存唯一键冲突，按已存在处理", record_date)
            saved = [r.to_dict() for r in self._load_by_date(record_date)]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] %s 预测快照保存失败: %s", record_date, exc)
        return saved

    def sync_from_market_review(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """同步综合研判个股预测到验证台账（优先指定日，缺省取最近报告）。"""
        from src.services.pre_market_service import today_cn

        target = record_date or today_cn()
        analysis = self._get_market_review_by_date(target) or self._get_latest_market_review()
        if analysis is None:
            logger.warning("[PredVerify] 暂无综合研判报告可同步")
            return {"record_date": target.isoformat(), "synced": 0, "source_date": None}
        source_date = analysis.record_date
        records = self._extract_forecasts(analysis, source_date)
        saved = self.save_records(records, source_date, force=force)
        logger.info("[PredVerify] 同步 %s 综合研判预测 %d 条", source_date, len(saved))
        return {
            "record_date": target.isoformat(),
            "source_date": source_date.isoformat() if source_date else None,
            "synced": len(saved),
        }

    # ------------------------------------------------------------------
    # 方向验证
    # ------------------------------------------------------------------
    def _load_pending(self, limit: Optional[int] = None) -> List[StockPredictionRecord]:
        try:
            with self.db.get_session() as session:
                query = (
                    select(StockPredictionRecord)
                    .where(StockPredictionRecord.verified_at.is_(None))
                    .order_by(StockPredictionRecord.record_date)
                )
                if limit:
                    query = query.limit(int(limit))
                return list(session.execute(query).scalars().all())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询待验证记录失败: %s", exc)
            return []

    def _load_by_date(self, record_date: date) -> List[StockPredictionRecord]:
        try:
            with self.db.get_session() as session:
                return list(
                    session.execute(
                        select(StockPredictionRecord).where(StockPredictionRecord.record_date == record_date)
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 读取 %s 快照失败: %s", record_date, exc)
            return []

    def _count_pending(self) -> int:
        try:
            with self.db.get_session() as session:
                return len(
                    session.execute(
                        select(StockPredictionRecord.id).where(StockPredictionRecord.verified_at.is_(None))
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 统计待验证失败: %s", exc)
            return 0

    def _has_records_for_date(self, record_date: date) -> bool:
        try:
            with self.db.get_session() as session:
                return (
                    session.execute(
                        select(StockPredictionRecord.id).where(
                            StockPredictionRecord.record_date == record_date
                        ).limit(1)
                    ).first() is not None
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询 %s 快照失败: %s", record_date, exc)
            return False

    # ------------------------------------------------------------------
    # 震荡基准：同期全市场收益中位数
    # ------------------------------------------------------------------
    def _load_market_median_series(self) -> List[Tuple[date, float]]:
        """加载「按交易日的全市场涨跌幅中位数」序列（单次扫描，进程内缓存）。

        数据源为日线仓库 ``daily_bars``（duckdb），与市场统计对齐模块同一份数据，
        因此不依赖外部行情接口、可离线复算任意历史窗口。
        """
        if self._median_series is not None:
            return self._median_series

        series: List[Tuple[date, float]] = []
        try:

            from src.services.market_stats_alignment import DEFAULT_WAREHOUSE_PATH

            path = Path(DEFAULT_WAREHOUSE_PATH)
            if path.is_file():
                con = open_duckdb_readonly(str(path))
                try:
                    rows = con.execute(
                        "SELECT trade_date, median(pct_chg) AS m FROM daily_bars "
                        "WHERE pct_chg IS NOT NULL GROUP BY trade_date ORDER BY trade_date"
                    ).fetchall()
                finally:
                    con.close()
                series = [(r[0], float(r[1])) for r in rows if r[0] is not None and r[1] is not None]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 全市场中位数序列加载失败，震荡基准回退绝对口径: %s", exc)
            series = []

        self._median_series = series
        logger.debug("[PredVerify] 全市场中位数序列 %d 个交易日", len(series))
        return series

    def _market_median_cum_return_for_dates(self, forward_dates: Sequence[date]) -> Optional[float]:
        """给定「未来交易日序列」，返回**同期**全市场收益中位数（逐日中位数复利）。

        用显式日期而非「预测日 + N」是刻意的：个股可能停牌/缺根，验证窗口用的是该股自己的
        日线序列；基准必须按同一批日期取中位数才能保证「同期」。任一日期缺基准数据即返回
        ``None``，由调用方回退绝对口径，绝不用错位日期凑基准。
        """
        if not forward_dates:
            return None
        series = self._load_market_median_series()
        if not series:
            return None
        by_date = dict(series)
        cum = 1.0
        for day in forward_dates:
            median_pct = by_date.get(day)
            if median_pct is None:
                return None
            cum *= 1.0 + median_pct / 100.0
        return cum - 1.0

    def _market_median_cum_return(self, record_date: date, horizon: int) -> Optional[float]:
        """预测日之后第 ``horizon`` 个交易日的全市场**累计**收益中位数（0.012 表示 +1.2%）。

        口径说明：以「全市场当日涨跌幅中位数」逐日复利累乘近似同期持有全市场等权组合的
        中位收益。严格意义上，h 日横截面收益中位数需对每只股票各自累计后取中位数（成本极高）；
        逐日中位数复利是同一基准的稳定近似，且对任意历史窗口可离线复算。

        历史窗口未满（后续交易日数据尚未入库）时返回 ``None``，由调用方回退绝对口径。
        """
        series = self._load_market_median_series()
        if not series:
            return None
        forward = [d for d, _ in series if d > record_date][:horizon]
        if len(forward) < horizon:
            return None
        return self._market_median_cum_return_for_dates(forward)

    @staticmethod
    def _is_hit(
        row: "StockPredictionRecord",
        horizon: int,
        verify_data: Dict[str, Any],
        benchmark_median: Optional[float] = None,
    ) -> Optional[bool]:
        """P2 改进版方向命中判定（引入路径依赖与止损熔断）。

        变更：
        1. 引入 MAE（最大不利偏移），如果盘中跌破止损线，则判定为止损出局（False），修复幸存者偏差。
        2. 加入摩擦成本门槛（印花税+佣金约 0.15%），涨幅仅 0.01% 不再算命中。
        """
        FRICTION_COST_PCT = 0.0015

        if isinstance(verify_data, (int, float)):
            # 兼容旧契约：直接传入未来收益率（测试/外部调用）
            fwd_return = float(verify_data)
            mae = 0.0
        else:
            fwd_return = verify_data.get("fwd_return", 0.0)
            mae = verify_data.get("mae", 0.0)

        # 获取止损线（默认 5% 止损）
        stop_loss_pct = -0.05
        if row.stop_loss and row.stop_loss > 0 and row.close and row.close > 0:
            # 如果有具体止损价，计算跌幅
            calc_stop_pct = (row.stop_loss - row.close) / row.close
            if calc_stop_pct < 0:
                stop_loss_pct = calc_stop_pct

        if horizon >= MEDIUM_VERIFY_HORIZON:
            direction = row.medium_direction
        else:
            direction = row.short_direction

        # 如果看多且期间最低价跌破了止损线，无论最终收盘价如何，都算作止损出局（失败）
        if direction == "看多" and mae <= stop_loss_pct:
            return False

        if direction == "看多":
            # 必须超过摩擦成本才算真正命中
            return fwd_return > FRICTION_COST_PCT
        if direction == "看空":
            return fwd_return < -FRICTION_COST_PCT
        if direction in ("看震荡", "震荡", "横盘"):
            # 震荡命中：跑赢同期全市场收益中位数（相对基准）。
            # 旧口径「|未来收益| <= 1%」是绝对的，存在基准率虚高——市场整体平静时任何标的
            # 都会被判命中，命中率因此失去区分度。改为相对基准后，随机标的理论命中率≈50%，
            # 命中率本身即可读作「是否具备择时/选股能力」。
            # 基准不可用（仓库缺该窗口数据）时回退旧绝对口径，并在 verify 明细里标注 basis。
            if benchmark_median is not None:
                return fwd_return > benchmark_median
            return abs(fwd_return) <= (OSCILLATION_ABSOLUTE_BAND_PCT / 100.0)
        # 无法识别的方向标签，剔除
        return None


    # ── 日线取数：本地仓库优先，外部数据源兜底 ────────────────────────────────
    # 背景：结算原先只走 ``DataFetcherManager().get_daily_data()``（外部源）。实测在
    # 2026-10-06 一次运行中四个源全部失败（腾讯 501 + 熔断、东财 RemoteDisconnected、
    # akShare >15s 超时、efinance >10s 超时，600036 直接耗尽 25s 预算被跳过），
    # 22 条记录只有 13 条拿到数据——而当日线已经落在本地 ``warehouse.duckdb daily_bars``
    # 里（每日 15:35 由 dsa-warehouse-refresh.timer 增量刷新）。改为仓库优先后，
    # 结算既快又不受外部源风控/熔断影响，外部源仅在仓库不可用时兜底。
    @staticmethod
    def _warehouse_path() -> Path:
        """本地全市场日线仓库路径（``MARKET_QUANT_WAREHOUSE_PATH`` 可覆盖，与其它模块同约定）。"""
        raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
        root = Path(__file__).resolve().parent.parent.parent
        path = Path(raw) if raw else root / "data" / "warehouse.duckdb"
        return path if path.is_absolute() else root / path

    def _read_warehouse_bars(self, code: str, days: int) -> Optional[pd.DataFrame]:
        """从本地日线仓库读该标的最近 ``days`` 根日线；不可用返回 ``None``。

        返回形如 ``date`` 升序的 ``date/open/high/low/close/volume`` 帧，与
        ``src/sim_trading/universe._read_warehouse_frame`` 同源同形（此处内联一份，
        避免验证链路反向依赖横截面选股包——该包导入约 1.3s）。
        仓库缺失、读取异常、行数不足一律返回 ``None``，由调用方回退外部数据源。
        """
        try:

            wh = self._warehouse_path()
            if not wh.is_file():
                return None
            conn = open_duckdb_readonly(str(wh))
            try:
                df = conn.execute(
                    "SELECT trade_date AS date, open, high, low, close, volume "
                    "FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT ?",
                    [str(code), int(days)],
                ).fetchdf()
            finally:
                conn.close()
            if df is None or df.empty:
                return None
            for col in ("open", "high", "low", "close", "volume"):
                df[col] = pd.to_numeric(df[col], errors="coerce")
            return df.sort_values("date").reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001 - 仓库不可用则回退网络取数
            logger.debug("[PredVerify] %s 本地仓库读取失败，回退外部数据源: %s", code, exc)
            return None

    @staticmethod
    def _prepare_bars(source: str, df: Optional[pd.DataFrame]):
        """把一次取数结果规整为结算所需结构 ``(source, dates, closes, highs, lows)``。

        不可用（``None``／缺 ``date`` 列／行数 < 3）返回 ``None``。
        """
        if df is None or len(df) < 3:
            return None
        if "date" not in df.columns:
            return None
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"]).dt.date
        df = df.sort_values("date").reset_index(drop=True)
        return (
            source,
            list(df["date"]),
            pd.to_numeric(df["close"], errors="coerce"),
            pd.to_numeric(df["high"], errors="coerce"),
            pd.to_numeric(df["low"], errors="coerce"),
        )

    def _locate_base(self, dates, closes, record_date: date, base_price) -> Tuple[Optional[int], bool]:
        """返回 ``(base_idx, basis_ok)``。

        - ``base_idx``：``base`` 在序列中的位次，同时也是**结算 h 的起算位**。
        - ``basis_ok``：该位次处收盘与 ``base`` 的差在容差内（即该数据源与 base 同复权基准）。

        为什么起点不是 ``record_date`` 当天：预测由**盘前**综合研判生成（见类 docstring），
        ``base`` 取的是**前一个交易日收盘**，实测 22/22 条均满足 ``base == close[前一天]``。
        原实现用「最后一根 <= record_date」（即 record_date 当天）当起点，等于把每个 h
        都多算了一根 K 线——h=1 量的是两天涨跌，「3 日」量的是 4 个交易日。本方法把起点
        锚到 base 所在那根，使 h 名副其实。
        """
        if not base_price or base_price <= 0:
            return None, False
        idx0: Optional[int] = None
        for i, d in enumerate(dates):
            if d <= record_date:
                idx0 = i
            else:
                break
        if idx0 is None:
            return None, False
        tol = max(self.BASIS_TOLERANCE_ABS, self.BASIS_TOLERANCE_PCT * float(base_price))
        # 先验「前一根」（盘前生成的预期位置），再容忍「当天」（若上游改成盘后生成）
        for j in (idx0 - 1, idx0):
            if j < 0:
                continue
            c = closes.iloc[j]
            if c and c > 0 and abs(float(c) - float(base_price)) <= tol:
                return j, True
        # 基准对不上：退化为「record_date 的前一根」作为起点，交由调用方告警
        return (idx0 - 1 if idx0 >= 1 else idx0), False

    def _fetch_external_bars(self, code: str) -> Optional[pd.DataFrame]:
        """外部数据源兜底取数；保留原有超时与失败日志语义，失败返回 ``None``。"""
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FuturesTimeoutError

        from data_provider.base import DataFetcherManager

        # 不用 `with ThreadPoolExecutor(...) as pool`：退出时 shutdown(wait=True) 会 join
        # 工作线程，使 future.result(timeout) 无法真正限时（超时后仍要等底层跑完）。
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            future = pool.submit(
                lambda: DataFetcherManager().get_daily_data(code, days=self.HISTORY_DAYS)
            )
            df, _source = future.result(timeout=self.FETCH_TIMEOUT_SECONDS)
        except FuturesTimeoutError:
            logger.warning("[PredVerify] %s 日线拉取超时（>%ss），跳过验证", code, self.FETCH_TIMEOUT_SECONDS)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] %s 日线获取失败: %s", code, exc)
            return None
        finally:
            pool.shutdown(wait=False)
        return df

    def _verify_records_for_code(
        self,
        code: str,
        rows: List[StockPredictionRecord],
    ) -> Tuple[int, int]:
        """用该代码日线验证全部待验证记录（按 code 一次取数，省请求）。

        取数顺序：本地 ``warehouse.duckdb`` 优先，``DataFetcherManager`` 兜底。

        **复权基准一致性检查**：结算式是 ``actual / base - 1``，其中 ``base`` 来自预测当时
        的快照（``row.close``），未来收盘来自本次取数的序列；两者必须**同复权基准**，
        否则整段收益会被基准差整体缩放。实测同一区间内 warehouse 与外部源（都声明 qfq）
        对 601318 相差 **2.07%**，远超 ``FRICTION_COST_PCT``(0.0015) 的命中阈值，
        足以翻转 hit/miss。因此这里反过来在序列中定位 ``base`` 的位次：取
        ``record_date`` 当天或前一个交易日（预测在盘前生成，base 通常取前收盘），
        收盘与 ``base`` 的差需落在容差内才认为该数据源基准可用；优先选用基准一致的
        数据源，仅在仓库与外部源**都对不上**时才带着告警继续（避免结算停摆）。

        定位到的位次同时作为 **h 的起算位**（见 :meth:`_locate_base`）：原实现以
        ``record_date`` 当天为起点，使 h=1 实际度量两天、h=3 实际度量四个交易日。
        该口径修正会让已结算记录被重算——本台账仅有 22 条、且引擎侧消费端此前因字段名
        不一致恒为空，故不存在需要保护的历史基线，现在修正代价最低。
        """
        datasets = []
        wh_ds = self._prepare_bars("warehouse", self._read_warehouse_bars(code, self.HISTORY_DAYS))
        if wh_ds is not None:
            datasets.append(wh_ds)

        # 需要外部源：仓库不可用；或存在「仓库基准对不上 base」的记录
        need_external = not datasets
        if not need_external:
            for row in rows:
                base = row.close
                if not base or base <= 0:
                    continue
                _, ok = self._locate_base(wh_ds[1], wh_ds[2], row.record_date, base)
                if not ok:
                    need_external = True
                    break
        if need_external:
            ext_ds = self._prepare_bars("external", self._fetch_external_bars(code))
            if ext_ds is not None:
                datasets.append(ext_ds)
            elif not datasets:
                return 0, 0
        if not datasets:
            return 0, 0
        logger.debug("[PredVerify] %s 可选数据源=%s", code, [d[0] for d in datasets])

        verified = 0
        completed = 0
        for row in rows:
            base = row.close
            if not base or base <= 0:
                continue
            picked = None
            for ds in datasets:
                b_i, ok = self._locate_base(ds[1], ds[2], row.record_date, base)
                if b_i is None:
                    continue
                if ok:
                    picked = (ds, b_i, True)
                    break
                if picked is None:
                    picked = (ds, b_i, False)   # 备选：基准不一致，仅在没有一致源时用
            if picked is None:
                continue
            ds, base_idx, basis_ok = picked
            source, dates, closes, highs, lows = ds
            if not basis_ok:
                tol = max(self.BASIS_TOLERANCE_ABS, self.BASIS_TOLERANCE_PCT * float(base))
                logger.warning(
                    "[PredVerify] %s @%s base=%s 与数据源 %s 的复权基准不一致（容差 %.4f），"
                    "仍按该源结算但命中可能失真",
                    code, row.record_date, base, source, tol,
                )
            verify: Dict[str, Dict[str, Any]] = {}
            for h in self.horizons:
                # h 从 base 所在那根起算（base_idx），使「h 日」恰为 h 个交易日的涨跌
                fwd_idx = base_idx + int(h)
                if fwd_idx < len(dates):
                    actual = float(closes.iloc[fwd_idx])
                    
                    if fwd_idx > base_idx:
                        period_highs = highs.iloc[base_idx + 1 : fwd_idx + 1]
                        period_lows = lows.iloc[base_idx + 1 : fwd_idx + 1]
                        highest = float(period_highs.max())
                        lowest = float(period_lows.min())
                    else:
                        highest = actual
                        lowest = actual
                        
                    if actual and actual > 0:
                        verify[str(h)] = {
                            "fwd_return": round(actual / base - 1, 4),
                            "actual_close": round(actual, 2),
                            "mfe": round(highest / base - 1, 4) if highest > 0 else 0,
                            "mae": round(lowest / base - 1, 4) if lowest > 0 else 0,
                        }
            if not verify:
                continue
            # 仅在全部验证窗口数据齐备时标记已验证；否则保留部分结果等待后续补验
            complete = (base_idx + max(self.horizons)) < len(dates)
            for h, v in verify.items():
                horizon = int(h)
                # 基准窗口严格取该记录自己那 h 根未来交易日（起点同为 base_idx，与 fwd_idx 同源），
                # 再按同一批日期去全市场中位数序列取值，确保「同期」。
                fwd_idx_end = min(base_idx + horizon, len(dates) - 1)
                bench_median = self._market_median_cum_return_for_dates(dates[base_idx + 1 : fwd_idx_end + 1])
                v["bench_median"] = round(bench_median, 4) if bench_median is not None else None
                v["bench_basis"] = (
                    OSCILLATION_BASIS_MARKET_MEDIAN
                    if bench_median is not None
                    else OSCILLATION_BASIS_ABSOLUTE
                )
                v["hit"] = self._is_hit(row, horizon, v, bench_median)
            try:
                with self.db.get_session() as session:
                    obj = session.execute(
                        select(StockPredictionRecord).where(StockPredictionRecord.id == row.id)
                    ).scalar_one_or_none()
                    if obj is None:
                        continue
                    obj.verify_horizons = json.dumps(verify, ensure_ascii=False)
                    if complete:
                        obj.verified_at = _cn_now()
                    session.commit()
                verified += 1
                if complete:
                    completed += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("[PredVerify] %s @%s 验证落库失败: %s", code, row.record_date, exc)
        return verified, completed

    def verify_pending(self, limit: Optional[int] = None) -> Dict[str, Any]:
        """验证全部待验证预测（按代码分组拉取日线）。"""
        pending = self._load_pending(limit)
        by_code: Dict[str, List[StockPredictionRecord]] = {}
        for row in pending:
            by_code.setdefault(row.code, []).append(row)
        verified = 0
        completed = 0
        for code, rows in by_code.items():
            processed, done = self._verify_records_for_code(code, rows)
            verified += processed
            completed += done
        logger.info("[PredVerify] 待验证 %d 条，处理 %d 条（全部窗口完成 %d 条）", len(pending), verified, completed)
        return {"pending_before": len(pending), "verified": verified, "completed": completed}

    # ------------------------------------------------------------------
    # 命中率汇总（周 + 累计）
    # ------------------------------------------------------------------
    @staticmethod
    def _pool_metrics(
        rows: Sequence[StockPredictionRecord],
        horizon: int,
    ) -> Dict[str, Any]:
        """聚合单窗口指标：方向命中率 / 反向偏离率 / 平均收益 / 样本数。

        反向偏离率口径：仅统计有明确方向（看多/看空）且已产出未来收益的样本，
        真实走势与预测方向显著相反（看多却跌超 3%，看空却涨超 3%）即计入反向偏离。
        """
        hits, directional, returns = 0, 0, []
        reverse_dev, directional_samples = 0, 0
        reverse_threshold = REVERSE_DEVIATION_PCT / 100.0
        for row in rows:
            verify = safe_json_loads(row.verify_horizons, {})
            v = verify.get(str(horizon))
            if not v or "fwd_return" not in v:
                continue
            fwd_return = float(v["fwd_return"])
            returns.append(fwd_return)
            if v.get("hit") is not None:
                directional += 1
                if v["hit"]:
                    hits += 1
            direction = row.medium_direction if horizon >= MEDIUM_VERIFY_HORIZON else row.short_direction
            if direction in ("看多", "看空"):
                directional_samples += 1
                if (direction == "看多" and fwd_return <= -reverse_threshold) or (
                    direction == "看空" and fwd_return >= reverse_threshold
                ):
                    reverse_dev += 1
        return {
            "samples": len(returns),
            "directional": directional,
            "hit_rate": round(hits / directional * 100, 1) if directional else None,
            "reverse_deviation_rate": (
                round(reverse_dev / directional_samples * 100, 1) if directional_samples else None
            ),
            "avg_return": round(sum(returns) / len(returns), 4) if returns else None,
        }

    def _pool_metrics_by_score_bucket(
        self,
        rows: Sequence[StockPredictionRecord],
        horizon: int,
    ) -> Dict[str, Dict[str, Any]]:
        """按预测分值分档聚合，用于检验方向区分度。

        「区分度」的可验证定义是**单调性**：分值越高（越看多）命中率应越高。
        当前只有「方向分组命中率」，无法证伪——看多组的命中率高低可能只是行情
        恰好涨了。分档后即可看出分值是否具备排序能力，并据此校准
        ``market_review_service.DIRECTION_THRESHOLD``。

        注意：分值口径在 2026-10 做过一次修正（缺失维度剔除后重归一化），
        跨该时点的历史分档会有口径差异；方向标签不受影响（判定留在校准口径）。
        """
        field = "short_score" if horizon < MEDIUM_VERIFY_HORIZON else "medium_score"
        buckets: Dict[str, List[Any]] = {label: [] for label, _lo, _hi in SCORE_BUCKETS}
        for row in rows:
            score = getattr(row, field, None)
            if score is None:
                continue
            value = float(score)
            for label, low, high in SCORE_BUCKETS:
                if low <= value < high:
                    buckets[label].append(row)
                    break
        return {label: self._pool_metrics(bucket, horizon) for label, bucket in buckets.items()}

    def _pool_metrics_by_direction(
        self,
        rows: Sequence[StockPredictionRecord],
        horizon: int,
    ) -> Dict[str, Dict[str, Any]]:
        """按预测方向聚合命中率（看多/看空/震荡），供前端展示方向可信度。

        与 _pool_metrics 同口径（friction cost / 止损熔断由 _is_hit 判定），
        仅按 short_direction / medium_direction 分组输出。
        """
        groups: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            direction = row.short_direction if horizon < MEDIUM_VERIFY_HORIZON else row.medium_direction
            direction = direction or "未知"
            verify = safe_json_loads(row.verify_horizons, {})
            v = verify.get(str(horizon))
            if not v or "fwd_return" not in v:
                continue
            g = groups.setdefault(
                direction,
                {"samples": 0, "directional": 0, "hit_rate": None, "avg_return": None, "returns": []},
            )
            g["samples"] += 1
            g["returns"].append(float(v["fwd_return"]))
            if v.get("hit") is not None:
                g["directional"] += 1
                if v["hit"]:
                    g.setdefault("hits", 0)
                    g["hits"] += 1
        out: Dict[str, Dict[str, Any]] = {}
        for direction, g in groups.items():
            returns = g.pop("returns", [])
            hits = g.pop("hits", 0)
            out[direction] = {
                "samples": g["samples"],
                "directional": g["directional"],
                "hit_rate": round(hits / g["directional"] * 100, 1) if g["directional"] else None,
                "avg_return": round(sum(returns) / len(returns), 4) if returns else None,
            }
        return out

    def get_stock_history_stats(
        self,
        code: str,
        months: int = 3,
    ) -> Dict[str, Any]:
        """查询特定股票过去 N 个月的预测命中统计。"""
        from src.services.pre_market_service import today_cn

        start = today_cn() - timedelta(days=int(months) * 30)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verified_at.is_not(None),
                        )
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 股票查询失败: %s", exc)
            return {"verified": 0, "hit_rate": None}

        if not rows:
            return {"verified": 0, "hit_rate": None}

        # 根据短期/中期计算整体命中率（合并计算）
        hits = 0
        total_valid = 0
        for row in rows:
            if row.short_hit is not None:
                total_valid += 1
                if row.short_hit:
                    hits += 1
            if row.medium_hit is not None:
                total_valid += 1
                if row.medium_hit:
                    hits += 1

        hit_rate = (hits / total_valid) if total_valid > 0 else None
        return {
            "verified": len(rows),
            "valid_samples": total_valid,
            "hits": hits,
            "hit_rate": hit_rate,
        }

    def compute_summary(
        self,
        until: Optional[date] = None,
        weeks: int = 4,
    ) -> Dict[str, Any]:
        """按自然周聚合已结算预测（默认最近 4 周），并给出累计口径。

        样本口径为「该记录的 ``verify_horizons`` 已产出」（至少一个窗口结算完成），
        而**不是** ``verified_at``：后者要求 ``max(horizons)=10`` 个交易日全部齐备才落，
        会把 3 日短期命中率一并阻塞到第 10 个交易日之后；长假一断更是长期为 null。
        实测 9/28-9/30 的 22 条预测即因该口径 + 休市停摆，短期/中期命中率全部为 null。
        """
        from src.services.pre_market_service import today_cn

        until_date = until or today_cn()
        start = until_date - timedelta(days=int(weeks) * 7)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.record_date <= until_date,
                            StockPredictionRecord.verify_horizons.is_not(None),
                        )
                    ).scalars().all()
                )
                fully_verified = len(
                    session.execute(
                        select(StockPredictionRecord.id).where(
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.record_date <= until_date,
                            StockPredictionRecord.verified_at.is_not(None),
                        )
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 汇总查询失败: %s", exc)
            return {"weekly": [], "cumulative": {}, "verified": 0, "fully_verified": 0, "pending": 0}

        by_week: Dict[Tuple[int, int], List[StockPredictionRecord]] = {}
        for row in rows:
            iso = row.record_date.isocalendar()
            by_week.setdefault((iso[0], iso[1]), []).append(row)

        weekly: List[Dict[str, Any]] = []
        for (year, week), recs in sorted(by_week.items()):
            weekly.append({
                "year": year,
                "week": week,
                "week_key": f"{year}-W{week:02d}",
                "verified": len(recs),
                "short_term": self._pool_metrics(recs, SHORT_VERIFY_HORIZON),
                "medium_term": self._pool_metrics(recs, MEDIUM_VERIFY_HORIZON),
            })
        return {
            "until": until_date.isoformat(),
            "weeks": weeks,
            "weekly": list(reversed(weekly)),
            "cumulative": {
                "short_term": self._pool_metrics(rows, SHORT_VERIFY_HORIZON),
                "medium_term": self._pool_metrics(rows, MEDIUM_VERIFY_HORIZON),
                "by_direction": {
                    "short_term": self._pool_metrics_by_direction(rows, SHORT_VERIFY_HORIZON),
                    "medium_term": self._pool_metrics_by_direction(rows, MEDIUM_VERIFY_HORIZON),
                },
                # 分值分档：区分度的可验证定义就是「分值越高 → 命中率越高」，
                # 只看总体命中率或方向命中率都无法证伪。样本积累后可据此校准
                # market_review_service.DIRECTION_THRESHOLD。
                "by_score_bucket": {
                    "short_term": self._pool_metrics_by_score_bucket(rows, SHORT_VERIFY_HORIZON),
                    "medium_term": self._pool_metrics_by_score_bucket(rows, MEDIUM_VERIFY_HORIZON),
                },
            },
            # verified = 已进入聚合的样本数（verify_horizons 已产出）
            # fully_verified = 全部窗口齐备、verified_at 已落的记录数
            "verified": len(rows),
            "fully_verified": fully_verified,
            "pending": self._count_pending(),
        }

    # ------------------------------------------------------------------
    # 对外入口与调度
    # ------------------------------------------------------------------
    def run_daily(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
        verify_limit: Optional[int] = 100,
    ) -> Dict[str, Any]:
        """每日收盘后例行：同步当日预测 → 验证待验证记录 → 汇总。"""
        sync = self.sync_from_market_review(record_date, force)
        verify = self.verify_pending(limit=verify_limit)
        summary = self.compute_summary()
        summary.update({"sync": sync, "verify": verify})
        return summary

    @staticmethod
    def is_enabled() -> bool:
        return os.getenv(PRED_VERIFY_ENABLED_ENV, "true").strip().lower() not in {
            "0", "false", "no", "off",
        }

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        from src.core.trading_calendar import is_market_open

        now = now or _cn_now()
        today = now.date()
        if not self.is_enabled():
            return False, "disabled"
        try:
            trading = bool(is_market_open("cn", today))
        except Exception as exc:  # noqa: BLE001 - 交易日历异常时 fail-open 继续
            logger.warning("[PredVerify] 交易日判断失败，按交易日处理: %s", exc)
            trading = True

        pending = self._count_pending()

        # 休市日：今日既无新预测可同步，也不存在「未收盘的当日 K 线」，但历史待验证记录
        # 仍可用已收盘日线完成结算，因此只要有积压就照常补齐。
        # 否则长假整段停摆：实测 2026-10-01~10-07 连续 not_trading_day，22 条预测全部积压，
        # 命中率闭环无法恢复。
        if not trading:
            return (True, "backfill_holiday") if pending > 0 else (False, "not_trading_day")

        start = _normalize_window(os.getenv(PRED_VERIFY_START_TIME_ENV, ""), DEFAULT_VERIFY_START_TIME)
        end = _normalize_window(os.getenv(PRED_VERIFY_END_TIME_ENV, ""), DEFAULT_VERIFY_END_TIME)
        if not _is_in_window(now, start, end):
            return False, "outside_window"
        # 当日已同步且无待验证 → 已完成；仍有待验证（如昨日前日拉数失败）则继续补验
        if self._has_records_for_date(today) and self._count_pending() == 0:
            return False, "already_done"
        return True, "ready"

    def start_background_scheduler(self, interval_seconds: int = 300) -> threading.Thread:
        """启动背景守护线程：收盘后窗口内每 5 分钟检查一次。"""
        def _loop() -> None:
            logger.info("[PredVerify] 融合预测验证调度线程已启动，窗口 %s-%s（交易日）",
                        DEFAULT_VERIFY_START_TIME, DEFAULT_VERIFY_END_TIME)
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        logger.info("[PredVerify] 开始同步与验证（触发原因=%s）", reason)
                        try:
                            started = time.time()
                            result = self.run_daily()
                            logger.info(
                                "[PredVerify] 完成 同步=%d 验证=%d 已验证累计=%d 短期命中=%s 中期命中=%s 耗时=%.0fs",
                                result.get("sync", {}).get("synced", 0),
                                result.get("verify", {}).get("verified", 0),
                                result.get("verified"),
                                (result.get("cumulative") or {}).get("short_term", {}).get("hit_rate"),
                                (result.get("cumulative") or {}).get("medium_term", {}).get("hit_rate"),
                                time.time() - started,
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[PredVerify] 预测验证执行失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[PredVerify] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[PredVerify] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="pred-verify-scheduler")
        thread.start()
        return thread

    def get_stock_hit_rate(
        self,
        code: str,
        horizon: int = 3,
        window_days: int = 30,
    ) -> Optional[float]:
        """查询个股在近 window_days 自然日内的历史命中率（0.0-1.0）。

        用于 RecommendationService 以实测命中率替代评分线性缩放作为 acc_rate。
        - horizon: 验证窗口（天数），默认 3 日
        - window_days: 回望自然日数，默认 30 天
        - 返回：0.0-1.0 的命中率，样本不足（< 5）时返回 None
        """
        try:
            from datetime import date as _date
            from datetime import timedelta
            start = _date.today() - timedelta(days=window_days)
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verify_horizons.isnot(None),
                        )
                    ).scalars().all()
                )
            if len(rows) < 5:
                return None  # 样本不足，不给出命中率（降级为模型置信度）

            horizon_key = str(horizon)
            hit = 0
            total = 0
            for row in rows:
                vh = row.verify_horizons
                if isinstance(vh, str):
                    import json as _json
                    try:
                        vh = _json.loads(vh)
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("记录解析失败（跳过该条）")
                        continue
                if not isinstance(vh, dict):
                    continue
                entry = vh.get(horizon_key) or vh.get(f"{horizon}d")
                if not entry:
                    continue
                h = _entry_hit(entry)
                if h is not None:
                    total += 1
                    if h:
                        hit += 1

            if total < 5:
                return None
            return round(hit / total, 3)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[PredVerify] get_stock_hit_rate %s 失败: %s", code, exc)
            return None

    def get_hit_rate_map(
        self,
        horizon: int = 3,
        window_days: int = 30,
        min_samples: int = 5,
    ) -> Dict[str, float]:
        """一次性取回「样本达标的个股命中率」映射，口径与 :meth:`get_stock_hit_rate` 一致。

        批量分析时逐标的调用 ``get_stock_hit_rate`` 的固定开销会随标的数线性放大
        （实测单标的查询 6.7ms，5000 只约 33s）；这里改为一次全表查询后在内存分组，
        把 N 次查询压成 1 次。未达 ``min_samples`` 的标的直接不出现，等价于返回 None。
        """
        result: Dict[str, float] = {}
        try:
            from datetime import date as _date
            from datetime import timedelta

            start = _date.today() - timedelta(days=window_days)
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(
                            StockPredictionRecord.code,
                            StockPredictionRecord.verify_horizons,
                        ).where(
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verify_horizons.isnot(None),
                        )
                    ).all()
                )

            horizon_key = str(horizon)
            tally: Dict[str, List[int]] = {}
            for code, vh in rows:
                if isinstance(vh, str):
                    try:
                        vh = json.loads(vh)
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.debug("记录解析失败（跳过该条）")
                        continue
                if not isinstance(vh, dict):
                    continue
                entry = vh.get(horizon_key) or vh.get(f"{horizon}d")
                if not entry:
                    continue
                h = _entry_hit(entry)
                if h is None:
                    continue
                bucket = tally.setdefault(code, [0, 0])
                bucket[1] += 1
                if h:
                    bucket[0] += 1

            for code, (hit, total) in tally.items():
                if total >= min_samples:
                    result[code] = round(hit / total, 3)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[PredVerify] get_hit_rate_map 失败: %s", exc)
        return result


# ------------------------------------------------------------------
# 跟踪预测验证（自由文本方向判定 / 固定阈值分类 / 统计）
# 原 src/services/prediction_verification.py 迁入，统一预测验证口径。
# ------------------------------------------------------------------

# 预测方向关键词（使用多字短语，避免单字“涨/跌”命中“不涨/不跌”造成误判）
_BULLISH_HINTS = (
    "看涨", "看多", "看高", "上涨", "上行", "反弹", "上升", "拉升", "大涨",
    "回升", "走强", "转强", "突破", "强势", "做多", "加仓", "买入", "bullish", "up",
)
_BEARISH_HINTS = (
    "看跌", "看空", "下跌", "下行", "回落", "走弱", "转弱", "跌破", "大跌",
    "下探", "下挫", "弱势", "做空", "减仓", "卖出", "bearish", "down",
)
_RANGE_HINTS = (
    "震荡", "横盘", "盘整", "整理", "区间", "磨底", "拉锯", "反复", "range", "sideways",
)
# 判定参数
_DEFAULT_THRESHOLD_PCT = 1.0  # 方向命中所需的最小幅度（%）
_DEFAULT_NEUTRAL_BAND_PCT = 0.5  # 幅度在该区间内视为未达标（pending）
_MIN_VERIFY_DAYS = 1  # 至少经过 1 个交易日才允许判定
_NEGATION_CHARS = frozenset("不未难无别非")
_NEGATION_PHRASES = (
    "不会", "难以", "无法", "未能", "并未", "不宜", "不太", "不易", "没有",
    "别想", "休想", "不大", "不易于", "概率较低", "概率低", "可能性小",
    "不会很", "不太可能", "难差很多", "问题不大",
)
# 否定上下文扫描窗口（字数）
_NEGATION_WINDOW = 5


# 后置否定短语：出现在方向词之后，使方向词含义反转
# 例如：下跌[概率较低] → bearish 被否定
_POST_NEGATION_PHRASES = (
    "概率较低", "概率低", "可能性小", "概率不大", "难以成立",
    "暂不支持", "难以为继", "风险较小", "可能性不大",
)
# 后置否定词的扫描窗口（字数）
_POST_NEGATION_WINDOW = 6


def _scan_polarity(text: str, hints: Tuple[str, ...]) -> float:
    """扫描方向词出现次数；前后方的否定标记将权重折半并反转。

    修复 #4：
    - 前置否定：方向词前 _NEGATION_WINDOW 字内出现否定词，权重 -1.0
    - 后置否定：方向词后 _POST_NEGATION_WINDOW 字内出现否定短语，权重 -1.0
    避免"下跌概率较低"被误判为 bearish，"难以上涨"被误判为 bullish。
    """
    score = 0.0
    for hint in hints:
        # 修复 #4：对于纯英文词汇，使用单词边界防止如 drawdown, support 被误判为 down / up
        is_english_word = bool(re.match(r"^[a-zA-Z]+$", hint))
        pattern = rf"\b{re.escape(hint)}\b" if is_english_word else re.escape(hint)

        for match in re.finditer(pattern, text, re.IGNORECASE):
            pos = match.start()
            # 前置否定：在 hint 前 _NEGATION_WINDOW 字符内搜索否定线索
            window_start = max(0, pos - _NEGATION_WINDOW)
            pre_window = text[window_start:pos]
            prev_char = text[pos - 1] if pos > 0 else ""
            pre_negated = (
                prev_char in _NEGATION_CHARS
                or any(pre_window.endswith(phrase) or phrase in pre_window for phrase in _NEGATION_PHRASES)
            )
            # 后置否定：在 hint 后 _POST_NEGATION_WINDOW 字符内搜索否定语境
            hint_end = match.end()
            post_window = text[hint_end:hint_end + _POST_NEGATION_WINDOW]
            post_negated = any(post_window.startswith(phrase) or phrase in post_window for phrase in _POST_NEGATION_PHRASES)

            negated = pre_negated or post_negated
            score += -1.0 if negated else 1.0
    return score


def infer_prediction_direction(text: Optional[str]) -> Optional[str]:
    """从预测文本推断方向：up / down / range；无法推断返回 None。"""
    if not text:
        return None
    lowered = text.lower()
    bull = _scan_polarity(lowered, _BULLISH_HINTS)
    bear = _scan_polarity(lowered, _BEARISH_HINTS)

    score = bull - bear
    if bull != 0 or bear != 0:
        # 净方向得分 >= 1 判多、<= -1 判空；其余（多空并存或被否定）判震荡
        if score >= 1.0:
            return "up"
        if score <= -1.0:
            return "down"
        return "range"

    if any(h in lowered for h in _RANGE_HINTS):
        return "range"
    return None


def classify_prediction_outcome(
    *,
    prediction_date: date,
    anchor_price: float,
    verify_price: float,
    direction: Optional[str] = None,
    threshold_pct: float = _DEFAULT_THRESHOLD_PCT,
    neutral_band_pct: float = _DEFAULT_NEUTRAL_BAND_PCT,
    verify_date: Optional[date] = None,
    min_verify_days: int = _MIN_VERIFY_DAYS,
    use_trading_days: bool = False,
    market: Optional[str] = None,
) -> str:
    """
    判定预测是否命中（hit / miss / pending）。

    Args:
        prediction_date: 预测创建日期
        anchor_price: 预测时的锚点价格（创建预测时的现价）
        verify_price: 验证基准价（建议使用验证日收盘价）
        direction: 预测方向（up/down/range；None 表示无法推断方向）
        threshold_pct: 方向命中所需最小涨跌幅（%）
        neutral_band_pct: 幅度落在该区间内视为未达标
        verify_date: 验证日期（默认今天）
        min_verify_days: 至少经过的天数（自然日或交易日，见 use_trading_days）
        use_trading_days: 为 True 时按交易日计数（节假日不计），需提供 market
        market: 股票所属市场（cn/hk/us/...），仅 use_trading_days=True 时使用

    Returns:
        'hit' / 'miss' / 'pending'
    """
    if not anchor_price or anchor_price <= 0:
        return "pending"
    if not verify_price or verify_price <= 0:
        return "pending"

    verify_date = verify_date or date.today()

    if use_trading_days:
        if _trading_days_after(prediction_date, verify_date, market or "cn") < min_verify_days:
            return "pending"
    elif (verify_date - prediction_date).days < min_verify_days:
        return "pending"

    change_pct = (verify_price - anchor_price) / anchor_price * 100

    # 震荡方向：落在窄幅区间内为命中，越出阈值区间为未命中
    if direction == "range":
        if abs(change_pct) <= neutral_band_pct:
            return "hit"
        if abs(change_pct) >= threshold_pct:
            return "miss"
        return "pending"

    # 无方向信息时：只做幅度达标的“方向中立”判定（上涨即 hit，下跌即 miss）
    if direction is None:
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -threshold_pct:
            return "miss"
        return "pending"

    if direction == "up":
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -neutral_band_pct:
            return "miss"
        return "pending"

    if direction == "down":
        if change_pct <= -threshold_pct:
            return "hit"
        if change_pct >= neutral_band_pct:
            return "miss"
        return "pending"

    return "pending"


def _trading_days_after(prediction_date: date, verify_date: date, market: str) -> int:
    """统计 (prediction_date, verify_date] 之间的交易日数。"""
    try:
        from src.core.trading_calendar import is_market_open
    except Exception:  # noqa: BLE001
        return (verify_date - prediction_date).days

    count = 0
    cur = prediction_date + timedelta(days=1)
    while cur <= verify_date:
        if is_market_open(market, cur):
            count += 1
        cur += timedelta(days=1)
    return count


def compute_prediction_stats(
    outcomes: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    汇总预测验证统计，作为预测性能反馈：

    - total / verified / pending
    - hit / miss 数量
    - hit_rate（已验证预测中命中占比）
    - directional_hit_rate（仅统计 up/down 预测的命中率）
    - range_hit_rate（单独统计 range 预测的命中率）
    - direction_accuracy（有方向预测中的方向准确率）

    修复 #13：将 range 预测与有方向预测分离统计。
    range 的 hit 定义（≤±0.5%）过于宽泛，如果与 up/down 混入升会虚高整体胜率。
    """
    total = len(outcomes)
    verified = [o for o in outcomes if o.get("hit_status") in ("hit", "miss")]
    hits = [o for o in verified if o.get("hit_status") == "hit"]
    misses = [o for o in verified if o.get("hit_status") == "miss"]
    pending = [o for o in outcomes if o.get("hit_status") == "pending"]

    # 按方向类型分组
    directional_verified = [o for o in verified if o.get("direction") in ("up", "down")]
    range_verified = [o for o in verified if o.get("direction") == "range"]
    directional_hits = [o for o in directional_verified if o.get("hit_status") == "hit"]
    range_hits = [o for o in range_verified if o.get("hit_status") == "hit"]

    direction_correct = [
        o for o in verified
        if o.get("direction") is not None
        and o.get("direction_correct") is True
    ]
    direction_total = [
        o for o in verified
        if o.get("direction") is not None
    ]

    return {
        "total": total,
        "verified": len(verified),
        "pending": len(pending),
        "hit": len(hits),
        "miss": len(misses),
        "hit_rate": round(len(hits) / len(verified) * 100, 1) if verified else 0.0,
        # 修复 #13：分离统计 up/down 与 range 的命中率
        "directional_hit_rate": (
            round(len(directional_hits) / len(directional_verified) * 100, 1)
            if directional_verified else None
        ),
        "range_hit_rate": (
            round(len(range_hits) / len(range_verified) * 100, 1)
            if range_verified else None
        ),
        "direction_accuracy": (
            round(len(direction_correct) / len(direction_total) * 100, 1)
            if direction_total
            else None
        ),
    }


def _as_date(value: Any) -> Optional[date]:
    """兼容字符串 / datetime / date 的日期解析。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            cleaned = value.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            return dt.date()
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("结果解析失败（按 None 处理）")
            return None
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    args = sys.argv[1:]
    service = PredictionVerificationService()
    if "--daily" in args:
        print(json.dumps(service.run_daily(), ensure_ascii=False, indent=2, default=str))
    elif "--sync" in args:
        force = "--force" in args
        print(json.dumps(service.sync_from_market_review(force=force), ensure_ascii=False, indent=2, default=str))
    elif "--verify" in args:
        print(json.dumps(service.verify_pending(), ensure_ascii=False, indent=2, default=str))
    else:
        print(json.dumps(service.compute_summary(), ensure_ascii=False, indent=2, default=str))
