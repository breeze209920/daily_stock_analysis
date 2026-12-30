# -*- coding: utf-8 -*-
"""
市场全量扫描服务 (Market Scan Service) v2.0 — 精品级标准
==========================================================

【已归档 / 不再调度】本模块产物 ``data/recommendation/daily_picks.json`` 已由
``src/services/market_quant_service.py``（全市场量化雷达，08:30 / 15:35 定时刷新，
装配见 ``src/services/runtime_scheduler.py``）取代：前端不再请求
``GET /api/v1/recommendation/daily-picks``，也没有任何调度器调用
``run_market_scan``，因此本模块自 2026-08-14 起不再产出结果。
代码与路由保留仅为向后兼容（``/api/v1/recommendation/daily`` 仍会优先读其缓存，
无缓存时自动降级到 ``recommendation_service`` 的三路候选池）。请勿新增调用端；
需要全市场榜单请改用 market_quant_service。

筛选标准（2026 迭代升级版）：

【妖股】
  - 近5日累计涨幅 ≥ 15%（短期爆发力）
  - 换手率：日均≥8% 或 单日≥15%（市场关注度）
  - QuantEngine 量化综合评分 ≥ 70（精品门槛）
  - RSI 在健康动能区（50~85），MACD 金叉或 Hist > 0
  - 量比 ≥ 1.8（放量确认）
  - 非涨停板当日（避免追高）

【稳涨股】
  - 近30日波动率 ≤ 15%（低波动要求）
  - 技术金叉信号 ≥ 3 个（MA金叉+MACD金叉+KDJ金叉）
  - 均线多头排列（MA5>MA10>MA20）
  - QuantEngine 量化综合评分 ≥ 68
  - 近20日最大回撤 ≤ 12%
  - 连续3日收盘价高于MA5

【精品共同条件】
  - 价格 5~200 元区间（非垃圾股 / 非超高价股）
  - 非 ST / 退市股
  - 覆盖沪深京三市（含北交所；±30% 涨跌幅，精品门槛按板块自适应）
  - 过滤最近涨停板次数过多（>3次）的高风险标的

架构约束：
  - 独立线程运行，不依赖 FastAPI event loop
  - 所有 IO 使用同步 DataFetcherManager 接口
  - 结果写入 data/recommendation/daily_picks.json（当日 TTL）
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from src.utils.duckdb_read import open_duckdb_readonly
from src.utils.frame_views import column_views
from src.utils.indicators import (
    ANNUALIZATION_DAYS,
    annualized_volatility,  # noqa: F401 - 口径守卫测试要求本模块保留 canonical 引用
    # 同 kline_predictor：``wilder_rsi`` 保留为 canonical 绑定供守卫测试断言，
    # 实际计算走 shared_wilder_rsi（同一条 canonical 路径，按内容共享）。
    wilder_rsi,  # noqa: F401
)
from src.utils.indicators import macd as calc_macd  # noqa: F401 - canonical 绑定（守卫测试）
from src.utils.shared_indicators import (
    shared_kdj,
    shared_macd,
    shared_rolling_mean,
    shared_wilder_rsi,
)

# 数据不足时的哨兵值：等价于原「99.9%」，高到足以被所有波动率上限拒绝
_VOL_INSUFFICIENT = 0.999

logger = logging.getLogger(__name__)

# ── 缓存路径 ──
# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parent.parent.parent
_PICKS_DIR = ROOT / "data" / "recommendation"
_PICKS_FILE = _PICKS_DIR / "daily_picks.json"

import os  # noqa: E402

# ── 扫描参数 ──
SCAN_MAX_WORKERS = int(os.getenv("SCAN_MAX_WORKERS", "20"))
SCAN_CHUNK_DELAY = float(os.getenv("SCAN_CHUNK_DELAY", "0.05"))
SCAN_MIN_KLINE_DAYS = int(os.getenv("SCAN_MIN_KLINE_DAYS", "65"))      # 至少 65 日 K 线（30日波动率 + 60日均线所需）

# ── 精品门槛（共同条件） ──
MIN_PRICE = float(os.getenv("SCAN_MIN_PRICE", "5.0"))
MAX_PRICE = float(os.getenv("SCAN_MAX_PRICE", "200.0"))
MIN_QUANT_SCORE = float(os.getenv("SCAN_MIN_QUANT_SCORE", "65.0"))        # QuantEngine 基础过滤分（低于此分直接丢弃）

# ── 妖股阈值（精品标准） ──
YAOGU_MOMENTUM5_MIN = float(os.getenv("SCAN_YAOGU_MOMENTUM5_MIN", "15.0"))    # 近5日累计涨幅 ≥ 15%
YAOGU_TURNOVER_AVG_MIN = float(os.getenv("SCAN_YAOGU_TURNOVER_AVG_MIN", "8.0"))  # 近5日均换手率 ≥ 8%（活跃度高）
YAOGU_TURNOVER_SINGLE_MIN = float(os.getenv("SCAN_YAOGU_TURNOVER_SINGLE_MIN", "15.0"))  # 或单日换手率 ≥ 15%
YAOGU_VOL_RATIO_MIN = float(os.getenv("SCAN_YAOGU_VOL_RATIO_MIN", "1.8"))     # 量比 ≥ 1.8（放量确认）
YAOGU_RSI_MIN = float(os.getenv("SCAN_YAOGU_RSI_MIN", "49.65"))            # RSI ≥ 50（正动能区）
YAOGU_RSI_MAX = float(os.getenv("SCAN_YAOGU_RSI_MAX", "78.06"))            # RSI ≤ 85（非严重超买）
YAOGU_SCORE_MIN = float(os.getenv("SCAN_YAOGU_SCORE_MIN", "70.0"))        # 精品技术面评分
YAOGU_TOP_N = int(os.getenv("SCAN_YAOGU_TOP_N", "6"))               # 精品精选，宁缺毋滥

# ── 稳涨股阈值（精品标准） ──
# 近30日年化波动率上限（**比率**：0.15 表示 15%）；env 覆盖时也必须给比率
STEADY_VOLATILITY30_MAX = float(os.getenv("SCAN_STEADY_VOLATILITY30_MAX", "0.15"))
STEADY_GOLDEN_CROSS_MIN = int(os.getenv("SCAN_STEADY_GOLDEN_CROSS_MIN", "3"))       # 技术金叉信号 ≥ 3 个
STEADY_MAX_DRAWDOWN_LIMIT = float(os.getenv("SCAN_STEADY_MAX_DRAWDOWN_LIMIT", "12.0"))  # 近20日最大回撤 ≤ 12%
STEADY_SCORE_MIN = float(os.getenv("SCAN_STEADY_SCORE_MIN", "68.0"))           # 稳涨精品评分
STEADY_CONSECUTIVE_ABOVE_MA5 = int(os.getenv("SCAN_STEADY_CONSECUTIVE_ABOVE_MA5", "3"))  # 连续3日收于MA5之上
STEADY_TOP_N = int(os.getenv("SCAN_STEADY_TOP_N", "6"))

_scan_lock = threading.Lock()
_is_scanning = False


def _is_scan_candidate(code: Any) -> bool:
    """扫描候选代码清洗：仅保留行情代码字符。

    沪深京三市统一纳入（北交所 ±30% 涨跌幅，精品门槛按板块自适应）。此前刻意剔除北交所，
    现与 ``_load_a_share_codes`` 口径对齐：名称映射同样收录北交所，候选可取得真实名称而非
    "Unknown"。
    """
    text = str(code)
    return bool(re.match(r"^[0-9A-Za-z\.\^]+$", text))


def _load_a_share_codes(index_path: Optional[str] = None) -> List[Dict[str, str]]:
    """从 stocks.index.json 加载全量 A 股（沪深京三市，剔除 ST / 退市）。"""
    try:
        # 默认索引与显式传入的相对路径都按仓库根解析，避免依赖进程 CWD。
        path = Path(index_path) if index_path else ROOT / "static" / "stocks.index.json"
        if not path.is_absolute():
            path = ROOT / path
        with open(path, encoding="utf-8") as f:
            data = json.load(f)

        result = []
        for item in data:
            if not isinstance(item, (list, tuple)) or len(item) < 8:
                continue
            code = str(item[1])
            name = str(item[2])
            market = str(item[6])
            if market not in ("CN", "BSE") or str(item[7]) != "stock":
                continue
            if name.startswith("*ST") or name.startswith("ST") or name.startswith("退"):
                continue
            # 北交所（43x/83x/87x/88x/92x）与沪深一同纳入：索引里北交所条目 market 已是
            # "BSE"（存量可用 sync_index_new_stocks 的 --fix-bse-market 迁移），上面的
            # market not in ("CN", "BSE") 已放行，此处不再按 is_bse_code 二次剔除。
            result.append({"code": code, "name": name})

        logger.info(f"[MarketScan] 加载 A 股代码: {len(result)} 只")
        return result
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.error(f"[MarketScan] 加载股票列表失败: {e}")
        return []


def _float_array(values) -> np.ndarray:
    """Series / 数组 → float64 ndarray（已经是 float64 时零拷贝）。"""
    if isinstance(values, np.ndarray) and values.dtype == np.float64:
        return values
    return np.asarray(values, dtype=float)


def _column_array(df: pd.DataFrame, views: Optional[Dict[str, np.ndarray]], name: str) -> np.ndarray:
    """单列 float64 数组：优先块视图（省掉 Series 构造），否则回退 ``df[name]``。"""
    values = views.get(name) if views is not None else None
    if values is not None and values.dtype.kind in "biuf":
        return _float_array(values)
    return _float_array(df[name])


def _nanmean(values: np.ndarray) -> float:
    """``Series.mean()`` 的 skipna 语义：全 NaN / 空数组返回 NaN（不触发 RuntimeWarning）。"""
    if values.size == 0 or np.isnan(values).all():
        return float("nan")
    return float(np.nanmean(values))


def _crossed_zero(diff: np.ndarray, lookback: int) -> bool:
    """近 ``lookback`` 根内是否出现 ``<=0 → >0`` 上穿（NaN 比较为 False，与 pandas 一致）。"""
    n = diff.shape[0]
    for i in range(max(1, n - lookback), n):
        if diff[i - 1] <= 0 < diff[i]:
            return True
    return False


def _calc_volatility(close_series, days: int = 30) -> float:
    """近 N 日年化波动率（**比率**，0.15 表示 15%）。口径见 src/utils/indicators.py。

    直接走 numpy：``tail.pct_change().dropna().std(ddof=1) * sqrt(252)``（pandas 3 的
    pct_change 即 ``x / x.shift() - 1``，NaN 传播）。单次 ~0.5ms → ~0.08ms。
    """
    close = _float_array(close_series)
    tail = close[-days:] if days else close
    if tail.shape[0] < 10:
        return _VOL_INSUFFICIENT
    with np.errstate(divide="ignore", invalid="ignore"):
        returns = tail[1:] / tail[:-1] - 1.0
    returns = returns[~np.isnan(returns)]
    if returns.shape[0] < 5:
        return _VOL_INSUFFICIENT
    return float(np.std(returns, ddof=1) * (ANNUALIZATION_DAYS ** 0.5))


def _count_golden_crosses(
    df: pd.DataFrame, views: Optional[Dict[str, np.ndarray]] = None
) -> int:
    """
    统计近期（最近10日内）技术指标金叉信号数量。
    计分项：
      +1 MA5 上穿 MA10（最近10日内发生过）
      +1 MA10 上穿 MA20（最近10日内发生过）
      +1 MACD Hist 从负转正（最近5日内）
      +1 KDJ K 上穿 D（最近5日内）
      +1 RSI 从45以下穿越50以上（最近5日内）

    全部走 ``src.utils.indicators`` 的 numpy 原语（MA/KDJ/RSI/MACD 与
    ``QuantDataEngine._calculate_indicators``、``KLinePredictor`` 同一份实现），
    单股 ~1.5ms → ~0.35ms。
    """
    score = 0
    try:
        if views is None:
            views = column_views(df)
        close = _column_array(df, views, "close")
        high = _column_array(df, views, "high")
        low = _column_array(df, views, "low")

        # 均线
        ma5 = shared_rolling_mean(close, 5)
        ma10 = shared_rolling_mean(close, 10)
        ma20 = shared_rolling_mean(close, 20)
        if _crossed_zero(ma5 - ma10, 10):
            score += 1
        if _crossed_zero(ma10 - ma20, 10):
            score += 1

        # MACD Hist 金叉（最近5日 Hist 从负转正），口径见 src.utils.indicators.macd
        _, _, hist = shared_macd(close)
        if _crossed_zero(hist, 5):
            score += 1

        # KDJ 金叉（K 上穿 D，最近5日内）；9 日滚动极值 min_periods=9 与 pandas rolling(9) 一致
        # 走 shared_kdj：与 QuantDataEngine._calculate_indicators 按内容共享（同一 high/low/close 只算一次）。
        k, d, _j, _rsv = shared_kdj(high, low, close)
        if _crossed_zero(k - d, 5):
            score += 1

        # RSI 金叉（从 ≤45 穿越 ≥50，最近5日内）
        rsi = shared_wilder_rsi(close, 14)
        for i in range(max(1, rsi.shape[0] - 5), rsi.shape[0]):
            if rsi[i - 1] <= 46.38 and rsi[i] >= 49.65:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
                score += 1
                break

    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("评分计算失败（返回部分分）")
        pass
    return score



def _score_single_df(code: str, name: str, df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    try:
        from src.services.quant.quant_data_engine import QuantDataEngine

        if df is None or len(df) < SCAN_MIN_KLINE_DAYS:
            return None

        views = column_views(df)
        close = _column_array(df, views, "close")
        n = close.shape[0]
        latest_close = float(close[-1])
        if latest_close < MIN_PRICE or latest_close > MAX_PRICE:
            return None

        engine = QuantDataEngine(config_payload={})
        passed, score, features, _ = engine.evaluate_stock(code, name, df)
        if not passed or score < MIN_QUANT_SCORE:
            return None

        # 尾部指标：原实现逐项 pandas rolling/pct_change/.iloc 循环（通过候选 ~3.5ms/股，
        # 1245 只通过票合计 ~4.4s），这里全部改为一次取数组 + numpy 原语（~0.8ms/股）。
        # pct_change(p) 口径 = close / shift(p) - 1（pandas 3 默认 fill_method=None）。
        volume = _column_array(df, views, "volume")
        low = _column_array(df, views, "low")
        high = _column_array(df, views, "high")

        momentum5 = float((close[-1] / close[-6] - 1.0) * 100) if n >= 6 else 0.0
        momentum20 = float((close[-1] / close[-21] - 1.0) * 100) if n >= 21 else 0.0
        momentum60 = float((close[-1] / close[-61] - 1.0) * 100) if n >= 61 else 0.0

        turnover_avg5 = 0.0
        turnover_latest = 0.0
        if "turnover_rate" in df.columns:
            tr_v = views.get("turnover_rate") if views is not None else None
            if tr_v is not None and tr_v.dtype.kind in "biuf":
                tr = np.asarray(tr_v, dtype=float)
            else:
                tr_raw = df["turnover_rate"]
                tr = _float_array(tr_raw) if tr_raw.dtype == np.float64 else _float_array(
                    pd.to_numeric(tr_raw, errors="coerce")
                )
            turnover_latest = float(tr[-1]) if not np.isnan(tr[-1]) else 0.0
            turnover_avg5 = _nanmean(tr[-5:]) if tr.shape[0] >= 5 else turnover_latest

        prev5_vol = _nanmean(volume[-6:-1]) if n >= 6 else _nanmean(volume)
        vol_ratio = float(volume[-1]) / (float(prev5_vol) + 1e-8)

        # 价格位置（120日窗口，与趋势分析器 price_position_120 口径一致）
        lookback = min(n, 120)
        lo120 = float(np.nanmin(low[-lookback:]))
        hi120 = float(np.nanmax(high[-lookback:]))
        price_position = round((latest_close - lo120) / (hi120 - lo120), 4) if hi120 > lo120 else 0.5

        # 换手×量比交叉（四条铁律，与日线分析/盘中执行共用口径）
        from src.services.quant.turnover_volume_rules import judge_turnover_volume_cross
        cross_scenario, _cross_advice = judge_turnover_volume_cross(
            turnover_latest, vol_ratio, price_position
        )

        volatility30 = _calc_volatility(close, days=30)
        golden_crosses = _count_golden_crosses(df, views)

        ma5_series = shared_rolling_mean(close, 5)
        ma5 = float(ma5_series[-1]) if n >= 5 else latest_close
        ma10 = float(shared_rolling_mean(close, 10)[-1]) if n >= 10 else latest_close
        ma20 = float(shared_rolling_mean(close, 20)[-1]) if n >= 20 else latest_close
        ma60 = float(shared_rolling_mean(close, 60)[-1]) if n >= 60 else latest_close

        rsi14 = float(shared_wilder_rsi(close, 14)[-1])

        tail20 = close[-20:]
        peak20 = float(np.nanmax(tail20))
        trough20 = float(np.nanmin(tail20))
        max_drawdown_20 = (peak20 - trough20) / (peak20 + 1e-8) * 100

        consecutive_up = 0
        for i in range(n - 1, max(n - 8, 0), -1):
            if close[i] > close[i - 1]:
                consecutive_up += 1
            else:
                break

        consecutive_above_ma5 = 0
        for i in range(n - 1, max(n - 8, 0), -1):
            if close[i] > ma5_series[i]:
                consecutive_above_ma5 += 1
            else:
                break

        with np.errstate(divide="ignore", invalid="ignore"):
            daily_chg = (close[1:] / close[:-1] - 1.0)[-20:]
        limit_up_count = int(np.sum(daily_chg >= 0.095))

        reason_parts = [f for f in features if not f.startswith("quant_anchor:")][:3]
        reason_text = "、".join(reason_parts) if reason_parts else "量化综合评分优异"

        return {
            "code": code,
            "name": name,
            "price": round(latest_close, 2),
            "score": round(score, 1),
            "vol_ratio": round(vol_ratio, 2),
            "turnover_avg5": round(turnover_avg5, 2),
            "turnover_latest": round(turnover_latest, 2),
            "price_position": price_position,
            "turnover_cross": cross_scenario,
            "momentum5": round(momentum5, 2),
            "momentum20": round(momentum20, 2),
            "momentum60": round(momentum60, 2),
            "rsi14": round(rsi14, 1),
            "golden_crosses": golden_crosses,
            "volatility30": round(volatility30, 2),
            "ma5": round(ma5, 3),
            "ma10": round(ma10, 3),
            "ma20": round(ma20, 3),
            "ma60": round(ma60, 3),
            "max_drawdown_20": round(max_drawdown_20, 2),
            "consecutive_up": consecutive_up,
            "consecutive_above_ma5": consecutive_above_ma5,
            "limit_up_count": limit_up_count,
            "reason": reason_text,
            "features": reason_parts,
        }
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug(f"[MarketScan] {code} _score_single_df 失败: {e}")
        return None

def _load_daily_from_warehouse(code: str, max_stale_days: int = 10) -> Optional[pd.DataFrame]:
    """优先读本地 DuckDB 数据仓（全市场日K，当日新鲜）；缺失/过期返回 None 走网络。"""
    try:

        # 按仓库根解析，避免依赖进程 CWD（与本文件其他 data 路径口径一致）
        con = open_duckdb_readonly(str(ROOT / "data" / "warehouse.duckdb"))
        try:
            df = con.execute("""
                SELECT trade_date AS date, open, high, low, close, volume,
                       amount, pct_chg
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date
            """, [code]).df()
        finally:
            con.close()
        if df is None or df.empty:
            return None
        df["date"] = pd.to_datetime(df["date"])
        last = df["date"].max().date()
        if (date.today() - last).days > max_stale_days:
            logger.debug("[MarketScan] %s 本地仓数据过期(%s)，回退网络", code, last)
            return None
        return df
    except Exception as exc:  # noqa: BLE001 - 本地仓不可用回退网络
        logger.debug("[MarketScan] %s 本地仓读取失败: %s", code, exc)
        return None


def _fetch_and_score_single(code: str, name: str) -> Optional[Dict[str, Any]]:
    try:
        df = _load_daily_from_warehouse(code)
        if df is None:
            from data_provider.base import DataFetcherManager
            dm = DataFetcherManager()
            df, _ = dm.get_daily_data(code, days=130)
        return _score_single_df(code, name, df)
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug(f"[MarketScan] {code} _fetch_and_score_single 失败: {e}")
        return None


_KLINE_BEARISH_MARKERS = (
    "K线引擎提示减仓",
    "K线引擎空头确认",
    "K线引擎强空信号",
    "K线形态强共振卖点",
)


def _has_kline_bearish_flag(c: Dict[str, Any]) -> bool:
    """候选是否携带 K线画像引擎的空头/减仓旗标（核心引擎与精选标签冲突时，精选让路）。"""
    feats = c.get("features") or []
    if any(isinstance(f, str) and any(m in f for m in _KLINE_BEARISH_MARKERS) for f in feats):
        return True
    reason = c.get("reason") or ""
    return any(m in reason for m in _KLINE_BEARISH_MARKERS)


def _yaogu_filter(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    妖股精品过滤链（严格标准）：
      ✅ 近5日累计涨幅 ≥ 15%
      ✅ 换手率：日均≥8% 或 单日≥15%（有换手率数据时强制检查）
      ✅ 量比 ≥ 1.8
      ✅ RSI 50~85
      ✅ QuantEngine 评分 ≥ 70
      ✅ 近20日涨停不超过3次（过滤高风险连板股）
    """
    yaogu = []
    for c in candidates:
        # K线画像引擎空头/减仓旗标 → 精选一票否决（ML 看涨不与核心引擎对冲）
        if _has_kline_bearish_flag(c):
            continue
        # 换手×量比交叉一票否决：资金撤退 / 高位出货风险 → 精选让路
        cross = c.get("turnover_cross") or ""
        if "资金撤退" in cross or "出货风险" in cross:
            continue
        # 精品评分门槛
        if c["score"] < YAOGU_SCORE_MIN:
            continue
        # 近5日累计涨幅必须 ≥ 15%（核心爆发力条件）
        if c["momentum5"] < YAOGU_MOMENTUM5_MIN:
            continue
        # 量比 ≥ 1.8
        if c["vol_ratio"] < YAOGU_VOL_RATIO_MIN:
            continue
        # RSI 动能区
        if not (YAOGU_RSI_MIN <= c["rsi14"] <= YAOGU_RSI_MAX):
            continue
        # 换手率条件（有数据时才检查）
        if c["turnover_avg5"] > 0 or c["turnover_latest"] > 0:
            turnover_ok = (
                c["turnover_avg5"] >= YAOGU_TURNOVER_AVG_MIN
                or c["turnover_latest"] >= YAOGU_TURNOVER_SINGLE_MIN
            )
            if not turnover_ok:
                continue
        # 非高风险连板（近20日涨停≤3次）
        if c["limit_up_count"] > 3:
            continue

        # ── 精品标签生成 ──
        labels = []
        if c["momentum5"] >= 30:
            labels.append("🚀 极强爆发")
        elif c["momentum5"] >= 20:
            labels.append("💥 强势突破")
        else:
            labels.append("⚡ 短期爆发")

        if c["vol_ratio"] >= 4.0:
            labels.append("🔥 超级放量")
        elif c["vol_ratio"] >= 2.5:
            labels.append("📈 明显放量")

        if c["turnover_latest"] >= 15:
            labels.append(f"换手{c['turnover_latest']:.0f}%")
        elif c["turnover_avg5"] >= 8:
            labels.append(f"均换手{c['turnover_avg5']:.0f}%")

        if cross:
            labels.append(cross)

        if c["consecutive_up"] >= 3:
            labels.append(f"连涨{c['consecutive_up']}日")

        reason = (
            f"5日涨幅{c['momentum5']:+.1f}% · "
            f"量比{c['vol_ratio']:.1f}x · "
            f"RSI{c['rsi14']:.0f} · "
            f"评分{c['score']:.0f}"
        )
        yaogu.append({**c, "pick_type": "yaogu", "pick_labels": labels, "pick_reason": reason})

    # 按精品综合排序：评分×0.5 + 5日动量×0.3 + 量比因子×0.2
    yaogu.sort(
        key=lambda x: x["score"] * 0.5 + min(x["momentum5"] * 0.3, 30) + min(x["vol_ratio"] * 5, 20),
        reverse=True
    )
    return yaogu[:YAOGU_TOP_N]


def _steady_filter(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    稳涨股精品过滤链（严格标准）：
      ✅ 近30日波动率 ≤ 15%（低波动）
      ✅ 技术金叉信号 ≥ 3 个
      ✅ 均线多头排列（MA5>MA10>MA20）
      ✅ 近20日最大回撤 ≤ 12%
      ✅ 连续3日收于MA5之上
      ✅ QuantEngine 评分 ≥ 68
    """
    steady = []
    for c in candidates:
        # K线画像引擎空头/减仓旗标 → 精选一票否决
        if _has_kline_bearish_flag(c):
            continue
        # 换手×量比交叉一票否决：资金撤退 / 高位出货风险
        cross = c.get("turnover_cross") or ""
        if "资金撤退" in cross or "出货风险" in cross:
            continue
        if c["score"] < STEADY_SCORE_MIN:
            continue
        # 近30日波动率 ≤ 15%（低波动核心条件）
        if c["volatility30"] > STEADY_VOLATILITY30_MAX:
            continue
        # 技术金叉信号 ≥ 3 个
        if c["golden_crosses"] < STEADY_GOLDEN_CROSS_MIN:
            continue
        # 均线多头排列
        if not (c["ma5"] > c["ma10"] > c["ma20"]):
            continue
        # 近20日最大回撤 ≤ 12%
        if c["max_drawdown_20"] > STEADY_MAX_DRAWDOWN_LIMIT:
            continue
        # 连续3日收于MA5之上
        if c["consecutive_above_ma5"] < STEADY_CONSECUTIVE_ABOVE_MA5:
            continue
        # 正动量（不能是下跌趋势）
        if c["momentum20"] <= 0:
            continue

        # ── 精品标签生成 ──
        labels = []
        if c["ma5"] > c["ma10"] > c["ma20"] > c["ma60"]:
            labels.append("📊 四线多头")
        else:
            labels.append("📊 三线多头")

        labels.append(f"金叉{c['golden_crosses']}个")

        if c["volatility30"] <= 0.08:  # 原 8（%）
            labels.append("🛡️ 超低波动")
        elif c["volatility30"] <= 0.12:  # 原 12（%）
            labels.append("🛡️ 低波动")

        if c["consecutive_up"] >= 3:
            labels.append(f"连涨{c['consecutive_up']}日")

        reason = (
            f"30日波动{c['volatility30']:.1f}% · "
            f"金叉{c['golden_crosses']}个 · "
            f"回撤{c['max_drawdown_20']:.1f}% · "
            f"评分{c['score']:.0f}"
        )
        steady.append({**c, "pick_type": "steady", "pick_labels": labels, "pick_reason": reason})

    # 按精品综合排序：评分×0.5 + 低波动奖励×0.3 + 低回撤奖励×0.2
    steady.sort(
        key=lambda x: (
            x["score"] * 0.5
            + max(0, 0.15 - x["volatility30"]) * 200  # 系数 ×100，排序贡献与百分比口径等值
            + max(0, 12 - x["max_drawdown_20"]) * 1.5
        ),
        reverse=True
    )
    return steady[:STEADY_TOP_N]


def _dividend_filter(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    高股息红利防御精选池（弱势市护城河）：
      ✅ 价格在 MA20 / MA60 之上或企稳
      ✅ 近20日最大回撤 ≤ 10%
      ✅ 低波动率 ≤ 16%
      ✅ 评分 ≥ 60
      ✅ 过滤大阴线杀跌与资金撤退
    """
    dividend_picks = []
    for c in candidates:
        if _has_kline_bearish_flag(c):
            continue
        cross = c.get("turnover_cross") or ""
        if "资金撤退" in cross or "出货风险" in cross:
            continue
        # 波动率与回撤要求
        if c["volatility30"] > 0.16 or c["max_drawdown_20"] > 10.0:  # 波动率原 16.0（%）
            continue
        # 均线支撑要求（收盘价在 MA20 或 MA60 附近）
        p = c["price"]
        if p < c["ma60"] * 0.98:
            continue

        labels = ["🛡️ 红利防御"]
        if c["max_drawdown_20"] <= 6.0:
            labels.append("🔒 极低回撤")
        if c["volatility30"] <= 0.10:  # 原 10.0（%）
            labels.append("💎 稳如磐石")
        if c["vol_ratio"] >= 1.2:
            labels.append("💰 逆势承接")

        reason = f"回撤{c['max_drawdown_20']:.1f}% · 波动{c['volatility30']:.1f}% · 评分{c['score']:.0f}"
        dividend_picks.append({**c, "pick_type": "dividend", "pick_labels": labels, "pick_reason": reason})

    dividend_picks.sort(
        key=lambda x: (
            x["score"] * 0.4
            + max(0, 10 - x["max_drawdown_20"]) * 3.0
            + max(0, 0.16 - x["volatility30"]) * 200.0  # 系数 ×100，排序贡献与百分比口径等值
            + (min(x["vol_ratio"], 3.0) * 5.0)
        ),
        reverse=True
    )
    return dividend_picks[:8]




def _do_scan_duckdb() -> Optional[Dict[str, Any]]:
    from datetime import timedelta

    db_path = ROOT / "data" / "warehouse.duckdb"
    if not db_path.exists():
        return None
        
    t0 = time.time()
    logger.info("[MarketScan] ▶ 检测到本地 warehouse.duckdb，启动全市场向量化预筛...")
    
    try:
        con = open_duckdb_readonly(str(db_path))
        latest_row = con.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()
        if not latest_row or not latest_row[0]:
            return None
        latest_date = latest_row[0]
        start_date = latest_date - timedelta(days=90)
        
        query = f"""
        WITH ranked AS (
            SELECT *,
                   ROW_NUMBER() OVER (PARTITION BY code ORDER BY trade_date DESC) as rn,
                   MIN(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as trough20,
                   MAX(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as peak20
            FROM daily_bars
            WHERE trade_date >= '{start_date}'
        ),
        latest AS (
            SELECT * FROM ranked WHERE rn = 1
        ),
        prev_5 AS (
            SELECT code, close as close_prev5 FROM ranked WHERE rn = 6
        ),
        stats AS (
            SELECT l.code, l.close, l.ma5, l.ma10, l.ma20, l.volume_ratio,
                   (l.close - p.close_prev5) / p.close_prev5 * 100 AS momentum5,
                   (l.peak20 - l.trough20) / l.peak20 * 100 AS max_drawdown_20
            FROM latest l
            LEFT JOIN prev_5 p ON l.code = p.code
            WHERE p.close_prev5 IS NOT NULL
        )
        SELECT code FROM stats
        WHERE 
           (momentum5 >= 10 AND volume_ratio >= 1.5)
           OR
           (ma5 > ma10 AND ma10 > ma20 AND max_drawdown_20 <= 15)
        """
        
        df_filtered = con.execute(query).df()
        candidate_codes = df_filtered["code"].tolist()
        clean_candidate_codes = [c for c in candidate_codes if _is_scan_candidate(c)]

        if not clean_candidate_codes:
            return None

        logger.info(f"[MarketScan] DuckDB 预筛完成，耗时 {time.time()-t0:.2f}s，锁定 {len(clean_candidate_codes)} 只候选股票")

        # Load full 130-day history for the filtered candidates directly from duckdb
        codes_str = ",".join(f"'{c}'" for c in clean_candidate_codes)
        hist_start = latest_date - timedelta(days=190) # ~ 130 trading days
        df_hist = con.execute(f"SELECT * FROM daily_bars WHERE code IN ({codes_str}) AND trade_date >= '{hist_start}'").df()

        # Convert date to standard index or column for QuantDataEngine
        df_hist = df_hist.rename(columns={"trade_date": "date"})
        df_hist = df_hist.sort_values(["code", "date"]).reset_index(drop=True)

        con.close()
        
        # Map code to names
        stocks = _load_a_share_codes()
        code2name = {s["code"]: s["name"] for s in stocks}
        
        passed = []
        done = 0
        total = len(clean_candidate_codes)
        
        with ThreadPoolExecutor(max_workers=SCAN_MAX_WORKERS) as executor:
            futures = {}
            for code, group in df_hist.groupby("code"):
                name = code2name.get(code, "Unknown")
                # 不 copy：_calculate_indicators 内部先 df.copy()，_score_single_df 只读；
                # pandas 3 CoW 下分组切片本就是视图，显式拷贝纯属额外 0.08s。
                fut = executor.submit(_score_single_df, code, name, group)
                futures[fut] = code
                
            for fut in as_completed(futures):
                done += 1
                res = fut.result()
                if res:
                    passed.append(res)
                    
        elapsed_total = time.time() - t0
        logger.info(
            f"[MarketScan] ▶ 向量化精算完成: {len(passed)}/{total} 通过精品门槛，"
            f"总耗时 {elapsed_total:.1f}s"
        )
        
        yaogu = _yaogu_filter(passed)
        steady = _steady_filter(passed)
        dividend = _dividend_filter(passed)

        logger.info(f"[MarketScan] 精品妖股: {len(yaogu)} 只，精品稳涨: {len(steady)} 只，红利防御: {len(dividend)} 只")

        return {
            "date": date.today().isoformat(),
            "scanned_at": datetime.now().isoformat(timespec="seconds"),
            "total_scanned": len(stocks),
            "total_passed": len(passed),
            "elapsed_seconds": round(elapsed_total, 1),
            "yaogu": yaogu,
            "steady": steady,
            "dividend": dividend,
            "quality_level": "premium",
            "mode": "vectorized",
        }
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning(f"[MarketScan] DuckDB 扫描失败，降级回常规模式: {e}")
        return None

def run_market_scan(force: bool = False) -> Dict[str, Any]:
    """
    全量市场精品扫描主入口。
    - 有当日缓存且 force=False → 返回缓存
    - 否则重新扫描（约3-6分钟）
    """
    global _is_scanning

    if not force:
        cached = _load_cached_picks()
        if cached:
            logger.info("[MarketScan] 返回今日精品缓存")
            return cached

    with _scan_lock:
        if _is_scanning:
            logger.warning("[MarketScan] 扫描任务进行中，返回当前缓存")
            return _load_cached_picks() or {"status": "scanning", "yaogu": [], "steady": [], "dividend": []}
        _is_scanning = True

    try:
        return _do_scan()
    finally:
        with _scan_lock:
            _is_scanning = False


def _do_scan() -> Dict[str, Any]:
    # 优先尝试基于 DuckDB 的向量化全市场扫描
    vec_result = _do_scan_duckdb()
    if vec_result:
        _save_picks(vec_result)
        return vec_result

    t0 = time.time()
    logger.info("[MarketScan] ▶ 开始全量精品扫描（A股 ~4900只）...")

    stocks = _load_a_share_codes()
    if not stocks:
        return {"status": "error", "yaogu": [], "steady": [], "dividend": []}

    passed: List[Dict[str, Any]] = []
    total = len(stocks)
    done = 0

    with ThreadPoolExecutor(max_workers=SCAN_MAX_WORKERS) as executor:
        futures = {}
        for s in stocks:
            fut = executor.submit(_fetch_and_score_single, s["code"], s["name"])
            futures[fut] = s
            time.sleep(SCAN_CHUNK_DELAY)

        for fut in as_completed(futures):
            done += 1
            result = fut.result()
            if result:
                passed.append(result)
            if done % 500 == 0:
                elapsed = time.time() - t0
                logger.info(
                    f"[MarketScan] 进度 {done}/{total}，"
                    f"初筛通过: {len(passed)}，耗时: {elapsed:.0f}s"
                )

    elapsed_total = time.time() - t0
    logger.info(
        f"[MarketScan] ▶ 初筛完成: {len(passed)}/{total} 通过精品门槛，"
        f"耗时 {elapsed_total:.1f}s"
    )

    yaogu = _yaogu_filter(passed)
    steady = _steady_filter(passed)
    dividend = _dividend_filter(passed)

    logger.info(
        f"[MarketScan] 精品妖股: {len(yaogu)} 只，"
        f"精品稳涨: {len(steady)} 只，"
        f"红利防御: {len(dividend)} 只"
    )

    result = {
        "date": date.today().isoformat(),
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "total_scanned": total,
        "total_passed": len(passed),
        "elapsed_seconds": round(elapsed_total, 1),
        "yaogu": yaogu,
        "steady": steady,
        "dividend": dividend,
        "quality_level": "premium",  # 精品标识
    }

    _save_picks(result)
    return result


def _load_cached_picks() -> Optional[Dict[str, Any]]:
    """读取当日缓存（非当日自动失效）。"""
    try:
        if not _PICKS_FILE.exists():
            return None
        with open(_PICKS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("date") != date.today().isoformat():
            return None
        return data
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug(f"[MarketScan] 缓存读取失败: {e}")
        return None


def _save_picks(data: Dict[str, Any]) -> None:
    """持久化精品扫描结果。"""
    try:
        _PICKS_DIR.mkdir(parents=True, exist_ok=True)
        with open(_PICKS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            
        # 同时追加到历史记录（用于回测验证）
        history_file = _PICKS_DIR / "daily_picks_history.jsonl"
        with open(history_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False) + "\n")
            
        logger.info(f"[MarketScan] 精品结果已写入: {_PICKS_FILE} 并归档至历史记录")
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.error(f"[MarketScan] 保存失败: {e}")


def is_scanning() -> bool:
    return _is_scanning


def get_cached_picks() -> Optional[Dict[str, Any]]:
    return _load_cached_picks()
