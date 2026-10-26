# -*- coding: utf-8 -*-
"""自动选股：从每日量化快照里按硬性风控 + 概率/盈亏比排序挑选候选标的。

数据来源
    ``data/market_quant/latest.json``（全市场日度快照，含 ``next_day_probability_pct``、
    ``risk_reward_ratio``、``trend_score``、``amount_yi``、``data_quality_status`` 等），
    由既有量化链路每日刷新，本模块只读取、不触发计算。

筛选口径（按大 A 实际可交易性）
    - 排除 ST / *ST / 退市整理（按名称）；
    - 排除当日无成交（停牌）与数据质量不达标（``data_quality_status != pass``）；
    - 排除用户配置的「标的排除清单」（``SIM_EXCLUDE_SYMBOLS``，默认空，见下）；
    - 成交额下限（默认 2 亿）保证流动性；
    - 价格区间（默认 2~300 元）避免仙股与超高价股难以整手配置；
    - 风险过滤（剔除高波动票）：振幅 ``amplitude_pct`` 上限、换手率 ``turnover_rate`` 上限，
      并拦掉接近涨跌停的异动（``|change_pct|`` 上限）；
    - 排序优先取 ``strict_opportunity`` / ``entry_ready``，否则按综合分排序。

说明
    快照里的 ``risk_level`` 字段实测无区分度（全市场几乎全为「高」），故不作为过滤依据，
    改用有真实分布、可量化的振幅与换手率作为波动度量。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from src.sim_trading.entry_timing import rank_candidate_timing
from src.utils.duckdb_read import open_duckdb_readonly
from src.utils.simple_ttl_cache import TTLCache

logger = logging.getLogger(__name__)

# 榜单元信息只依赖台账，同一目标日内几十秒内不会变；原先每次 /sim/account/auto
# 都全量跑一遍 rank()，在 DB 锁竞争下能拖到分钟级（2026-10-17 实测）。
_FOUR_PRICE_META_CACHE = TTLCache(ttl_seconds=60, max_entries=8)

DEFAULT_UNIVERSE_SIZE = int(os.getenv("SIM_TRADING_UNIVERSE_SIZE", "10"))
DEFAULT_MIN_AMOUNT_YI = float(os.getenv("SIM_TRADING_MIN_AMOUNT_YI", "2.0"))
DEFAULT_MIN_PRICE = float(os.getenv("SIM_TRADING_MIN_PRICE", "2.0"))
DEFAULT_MAX_PRICE = float(os.getenv("SIM_TRADING_MAX_PRICE", "300.0"))
# 风险过滤（剔除高波动票）：振幅 / 换手率上限 + 涨跌停异动拦截
DEFAULT_MAX_AMPLITUDE_PCT = float(os.getenv("SIM_TRADING_MAX_AMPLITUDE_PCT", "8.0"))
DEFAULT_MAX_TURNOVER_RATE = float(os.getenv("SIM_TRADING_MAX_TURNOVER_RATE", "15.0"))
DEFAULT_MAX_CHANGE_PCT = float(os.getenv("SIM_TRADING_MAX_CHANGE_PCT", "9.5"))
MAX_SNAPSHOT_AGE_DAYS = float(os.getenv("SIM_TRADING_SNAPSHOT_MAX_AGE_DAYS", "7"))
# 预测因子精排：先按原分取前 N 名，再对前 N 名计算隔日预测因子重排。
# 冷启动耗时 ≈ N × 单只预测耗时（面板口径每只约数秒~数十秒，之后命中 120s 进程内 + 5min
# 服务缓存），故 N 越小越省。取 20 而非「股票池 + 2」的原因：阶段二的空间硬过滤实测会
# 剔除前 N 名中约 25~30%（现价已贴近预测高位的标的），若只预筛 12 名，剔除后恰好压线在
# 9~10 只；且 Kronos 非确定性（temperature/sample_count 采样）会让边界标的在保留/排除间
# 翻转，故留约 2 倍余量取 20。取 N 的下限由 ``max(PRED_PRESELECT, limit)`` 保证：
# 股票池调大时自动跟随。
PRED_PRESELECT = int(os.getenv("SIM_TRADING_PRED_PRESELECT", "20"))
PRED_MIN_FRAME = 60
# 空间硬过滤：现价距「预测高位（=止盈参考）」空间不足 ``MIN_UPSIDE_PCT``% 的候选**直接排除**。
# 理由：这类标的买进去几乎立刻触及目标位止盈卖出，只贡献手续费与滑点。
# 设为 0 或负数即关闭该过滤（回退为只按评分排序）。
# 注意：过滤在「阶段二」（已算出预测）执行，故剔除后候选数可能少于 limit；
# 如需补足，调大 SIM_TRADING_PRED_PRESELECT（预筛池）即可。
MIN_UPSIDE_PCT = float(os.getenv("SIM_TRADING_MIN_UPSIDE_PCT", "1.0"))

# ── 四价强弱榜对齐（自动选股基准） ──
# 用户诉求（2026-10-16）：模拟盘的自动选股要**以「四价强弱榜」为基准**，而不是各自一套排序。
# 榜单本身就是同一套隔日四价预测（每只票取最新一次写入）按「预期涨幅=(预测收盘−锚定价)/锚定价」
# 排序的结果，所以这里直接把它当候选池：名单内先按榜序入选，再跑与量化精排**完全相同**的
# 风控与空间过滤；剩余名额才由量化快照精排补齐。
# 关闭方式：策略参数 ``four_price_align=false``，或环境变量 SIM_TRADING_FOUR_PRICE_ALIGN=0。
FOUR_PRICE_ALIGN_ENV = "SIM_TRADING_FOUR_PRICE_ALIGN"
# 选股是否要求「四价榜自检通过」才允许作为基准：
#   默认关（0）＝照旧用榜，但把自检结论写进 meta 与候选溯源，不改变交易判断标准；
#   设为 1 时，自检 fail（样本量不足、字段缺失超阈值等）直接退回纯量化精排。
FOUR_PRICE_REQUIRE_HEALTHY_ENV = "SIM_FOUR_PRICE_REQUIRE_HEALTHY"
# 从榜单里取多少只来筛（榜单前 N 会先过风控 + 空间过滤，实际入选通常少于 N）
DEFAULT_LIMIT_BOARD = int(os.getenv("SIM_TRADING_FOUR_PRICE_BOARD_LIMIT", "20"))

# 标的排除清单（用户可配置）：清单内的代码永远不被自动建仓，属阶段一硬过滤（直接排除）。
# 取值形如 ``605258,600519``（逗号分隔，兼容中英文逗号与多余空白）；默认空 = 不排除任何标的。
# 用于「某标的因交易台设计问题被误建仓，需永久不再被自动买入」等场景。
EXCLUDE_SYMBOLS_ENV = "SIM_EXCLUDE_SYMBOLS"

# ── 进程内缓存 ──
# FastAPI 是单进程单事件循环：端点里同步解析 7MB 快照、或对 30 只标的重复做隔日预测，
# 都会长时间占住 GIL，导致整站（含首页跳转）请求排队数秒。这里做两级缓存：
#   1) 快照解析缓存（按 mtime/size 失效）
#   2) 候选精排结果缓存（按快照签名 + 筛选参数缓存，默认 5 分钟）
_SNAPSHOT_CACHE_LOCK = threading.Lock()
_SNAPSHOT_CACHE: dict[str, Any] = {"signature": None, "data": None}
_CANDIDATES_CACHE_LOCK = threading.Lock()
_CANDIDATES_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CANDIDATES_TTL_SECONDS = float(os.getenv("SIM_TRADING_CANDIDATES_TTL", "300") or 300.0)

# ── 候选重算的两道闸（节流）──
# 候选精排要对预筛池里每只标的跑一次隔日预测（Kronos 采样推理 + 多源日线级联），
# 实测冷启动 24~46 秒。FastAPI 单进程单事件循环，一旦若干请求同时未命中缓存，
# 每个都会各跑一遍完整重算，把 GIL 占满 N 倍时长，整站（含首页）一起排队。
#   闸 1 单飞（single-flight）：同一时刻只允许一个线程真正重算，其余等待后复用结果，
#        把 N 次重算收敛成 1 次；
#   闸 2 过期先返回旧值 + 后台刷新（stale-while-revalidate）：请求永不等待重算，
#        旧值最多多服务一个 TTL 周期（候选来自日级快照，本就允许这个量级的陈旧）。
_CANDIDATES_COMPUTE_LOCK = threading.Lock()
_CANDIDATES_REFRESH_LOCK = threading.Lock()
_CANDIDATES_REFRESH_INFLIGHT: set[str] = set()
_CANDIDATES_REFRESH_POOL: Optional[Any] = None
_CANDIDATES_REFRESH_POOL_LOCK = threading.Lock()


def _refresh_pool() -> Any:
    """单线程后台刷新池（懒建；只用来跑候选重算，串行即可）。"""
    global _CANDIDATES_REFRESH_POOL
    with _CANDIDATES_REFRESH_POOL_LOCK:
        if _CANDIDATES_REFRESH_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _CANDIDATES_REFRESH_POOL = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="sim-candidates-refresh"
            )
        return _CANDIDATES_REFRESH_POOL


def _snapshot_signature(path: Path) -> tuple[Any, ...]:
    """(路径, mtime_ns, size)：用于判断快照文件是否已被刷新。"""
    try:
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return (str(path), None, None)


_BAD_NAME_MARKERS = ("ST", "退", "PT")


def snapshot_path() -> Path:
    """定位每日快照文件（与 ``Config.database_path`` 同级的 data 目录）。"""
    from src.config import Config

    data_dir = Path(Config.get_instance().database_path).expanduser().resolve().parent
    return data_dir / "market_quant" / "latest.json"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _opt_num(value: Any) -> float | None:
    """可选数值：缺失/非法/NaN 返回 None（与 ``_num`` 的 0 默认区分）。"""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def _prediction_value_score(item: dict[str, Any]) -> float | None:
    """预测四价价值分：0.7×开→收 + 0.3×低→收（与盯盘「价值排序」同一口径）。

    只用于给候选**标注**预测路径价值、便于前端与事后核验，
    不参与榜序与风控判断（交易判断标准保持「预期涨幅 + 空间/风控过滤」不变）。
    """
    open_to_close = _opt_num(item.get("open_to_close_pct"))
    low_to_close = _opt_num(item.get("low_to_close_pct"))
    if open_to_close is not None and low_to_close is not None:
        return round(open_to_close * 0.7 + low_to_close * 0.3, 2)
    single = open_to_close if open_to_close is not None else low_to_close
    return round(single, 2) if single is not None else None


def four_price_board_healthy_required() -> bool:
    """自动选股是否要求四价榜自检通过（``SIM_FOUR_PRICE_REQUIRE_HEALTHY``，默认关）。"""
    raw = (os.getenv(FOUR_PRICE_REQUIRE_HEALTHY_ENV) or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _board_quality(board: dict[str, Any]) -> dict[str, Any]:
    """把四价榜自检结论收敛成选股侧可读字段（不重算，直接复用榜单口径）。"""
    check = board.get("self_check") or {}
    checks = check.get("checks") or []
    return {
        "quality_status": str(check.get("status") or "unknown"),
        "quality_summary": str(check.get("summary") or ""),
        "quality_failed_checks": [
            str(item.get("key") or "")
            for item in checks
            if str(item.get("level") or "").strip().lower() == "fail"
        ],
    }


def _read_warehouse_frame(code: str, days: int = 120) -> Optional[pd.DataFrame]:
    """从本地全市场日线仓库 ``data/warehouse.duckdb`` 读取日线（毫秒级，无网络）。

    仓库缺失/读取失败返回 ``None``，由调用方回退网络取数。返回 ``date`` 升序的
    ``date/open/high/low/close/volume`` 帧。
    """
    try:
        from pathlib import Path

        wh = Path(__file__).resolve().parent.parent.parent / "data" / "warehouse.duckdb"
        if not wh.is_file():
            return None
        conn = open_duckdb_readonly(str(wh))
        try:
            df = conn.execute(
                "SELECT code, trade_date AS date, open, high, low, close, volume, amount "
                "FROM daily_bars WHERE code = ? ORDER BY trade_date DESC LIMIT ?",
                [str(code), int(days)],
            ).fetchdf()
        finally:
            conn.close()
        if df is None or df.empty:
            return None
        for col in ("open", "high", "low", "close", "volume"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.sort_values("date").reset_index(drop=True)
        return df
    except Exception as exc:  # noqa: BLE001 - 本地仓库不可用则回退网络取数
        logger.warning("[sim_universe] warehouse 读取失败(%s): %s", code, exc)
        return None


def _next_day_prediction_for_candidate(code: str) -> Optional[dict[str, Any]]:
    """隔日预测参考：悲观低点 / 乐观高点 / 基准收盘（供候选排序精排与时机评分）。

    口径：**优先取「预测面板」的预测高低点**（``prediction_levels.fetch_levels``，与成交价、
    买点时机评分、目标位止盈同源）；面板不可用（缺失或降级）时回退引擎 v3.9 隔日预测
    （悲观路径低点 / 乐观路径高点）。两者都不可用返回 ``None``（fail-open，保持原分排序）。

    面板口径每只标的要走一次预测链路（有 120s 进程内 + 5min 服务缓存），冷启动首轮选股
    会比纯引擎口径慢；本函数只对预筛后的候选调用（见 ``select_candidates`` 的两段式精排）。
    """
    # 1) 面板口径（与前端卡片、成交价、时机评分、止盈参考一致）
    try:
        from src.sim_trading.prediction_levels import fetch_levels

        levels = fetch_levels(code)
        if levels and not levels.get("degraded"):
            low = _num(levels.get("low"))
            high = _num(levels.get("high"))
            if low > 0 and high > 0 and high >= low:
                base_close = _num(levels.get("base_close"))
                return {
                    "pred_low": low,
                    "pred_high": high,
                    "pred_open": _num(levels.get("open")),
                    "pred_close": _num(levels.get("close")),
                    "pred_base_close": base_close if base_close > 0 else high,
                    "pred_target_date": str(levels.get("target_date") or ""),
                    "pred_as_of_date": str(levels.get("as_of_date") or ""),
                    "source": "panel",
                }
    except Exception as exc:  # noqa: BLE001 - 面板不可用时回退引擎预测
        logger.warning("[sim_universe] %s 面板预测取数失败，回退引擎预测: %s", code, exc)

    # 2) 回退：引擎 v3.9 隔日预测（悲观路径低点 / 乐观路径高点）
    from src.core.kline_predictor import KLinePredictor

    frame = _read_warehouse_frame(code, days=120)
    if frame is None:
        from src.sim_trading.pricing import fetch_daily_frame

        frame = fetch_daily_frame(code, days=120)
    if frame is None or not isinstance(frame, pd.DataFrame) or len(frame) < PRED_MIN_FRAME:
        return None
    if not {"open", "high", "low", "close", "volume"}.issubset(frame.columns):
        return None
    try:
        res = KLinePredictor(rr_threshold=1.5).project_paths(
            frame.reset_index(drop=True),
            pred_len=1,
            stock_code=str(code or ""),
        )
        pess = res.get("pessimistic")
        opt = res.get("optimistic")
        base = res.get("base")
        if (
            pess is None or opt is None or base is None
            or pess.empty or opt.empty or base.empty
        ):
            return None
        low = float(pess["low"].iloc[0])
        high = float(opt["high"].iloc[0])
        base_close = float(base["close"].iloc[0])
        if low <= 0 or high <= 0 or high < low:
            return None
    except Exception as exc:  # noqa: BLE001 - 预测失败 fail-open 保持原分
        logger.warning("[sim_universe] %s 隔日预测失败: %s", code, exc)
        return None
    from src.sim_trading.prediction_levels import next_trading_date

    anchor_date = pd.Timestamp(frame.iloc[-1]["date"]).date()
    return {
        "pred_low": low,
        "pred_high": high,
        "pred_open": float(pess["open"].iloc[0]),
        "pred_close": base_close,
        "pred_base_close": base_close,
        "pred_target_date": str(next_trading_date(anchor_date) or ""),
        "pred_as_of_date": anchor_date.isoformat(),
        "source": "engine",
    }


def _symbol_key(code: Any) -> str:
    """归一化标的代码为排除清单比对 key（复用既有 ``normalize_stock_code`` + 大写）。

    使 ``605258`` / ``SH605258`` / ``sh.605258`` 归一为同一 key。
    """
    from data_provider.base import normalize_stock_code

    return normalize_stock_code(str(code or "").strip()).strip().upper()


@lru_cache(maxsize=1)
def _excluded_symbols() -> frozenset[str]:
    """解析 ``SIM_EXCLUDE_SYMBOLS`` 为归一化后的代码集合（默认空集 = 不排除任何标的）。

    支持中英文逗号分隔与多余空白，忽略空项；结果按进程缓存（env 属启动期配置，
    变更需重启，与模块内其它 ``os.getenv`` 常量一致）。
    """
    raw = os.getenv(EXCLUDE_SYMBOLS_ENV, "") or ""
    keys = {
        _symbol_key(token)
        for token in raw.replace("，", ",").split(",")
        if token.strip()
    }
    return frozenset(key for key in keys if key)


def _is_excluded_symbol(code: Any) -> bool:
    """该代码是否命中「标的排除清单」（命中即永远不自动建仓）。"""
    excluded = _excluded_symbols()
    if not excluded:
        return False
    return _symbol_key(code) in excluded


def _eligible(
    row: dict[str, Any],
    *,
    min_amount_yi: float,
    price_range: tuple[float, float],
    max_amplitude_pct: float,
    max_turnover_rate: float,
    max_change_pct: float,
) -> bool:
    name = str(row.get("name") or "")
    if not name or any(marker in name for marker in _BAD_NAME_MARKERS):
        return False
    if str(row.get("data_quality_status") or "pass") != "pass":
        return False
    if _is_excluded_symbol(row.get("code")):
        return False
    if _num(row.get("volume")) <= 0:
        return False
    price = _num(row.get("close"))
    low, high = price_range
    if price < low or price > high:
        return False
    if _num(row.get("amount_yi")) < min_amount_yi:
        return False
    # 风险过滤：剔除高波动 / 高换手 / 涨跌停异动
    if max_amplitude_pct > 0 and _num(row.get("amplitude_pct")) > max_amplitude_pct:
        return False
    if max_turnover_rate > 0 and _num(row.get("turnover_rate")) > max_turnover_rate:
        return False
    if max_change_pct > 0 and abs(_num(row.get("change_pct"))) > max_change_pct:
        return False
    return True


def risk_limits(params: Optional[dict[str, Any]] = None) -> dict[str, float]:
    """从策略参数解析波动过滤阈值，缺省回落环境变量/内置默认值。

    参数名与前端配置项一致：``min_amount_yi`` / ``max_amplitude_pct`` /
    ``max_turnover_rate`` / ``max_change_pct``。
    """
    params = params or {}

    def pick(key: str, default: float) -> float:
        value = params.get(key)
        return default if value is None else _num(value, default)

    return {
        "min_amount_yi": pick("min_amount_yi", DEFAULT_MIN_AMOUNT_YI),
        "max_amplitude_pct": pick("max_amplitude_pct", DEFAULT_MAX_AMPLITUDE_PCT),
        "max_turnover_rate": pick("max_turnover_rate", DEFAULT_MAX_TURNOVER_RATE),
        "max_change_pct": pick("max_change_pct", DEFAULT_MAX_CHANGE_PCT),
    }


def _rank_score(row: dict[str, Any], pred: Optional[dict[str, float]] = None) -> float:
    """综合排序分：优先严格机会/可入场，再按概率、盈亏比、趋势与价值分加权。

    ``pred`` 为隔日预测（悲观低点/乐观高点/基准收盘，默认取预测面板口径），非空时叠加预测因子：
    - 上行空间   upside   = min((乐观high/现价 - 1)*100, 10)           -> x1.5
    - 低位缓冲   support  = min((现价/悲观low - 1)*100, 8)             -> x1.0
    - 预测方向   direction = sign(基准close - 现价) * 8.0              -> +-8
    - 总加权压 +-20 分内（激进吃预测，但避免完全淹没原分）。
    - 空间不足（现价距预测高位 < ``MIN_UPSIDE_PCT``%）的候选不在此扣分，而是由
      ``select_candidates`` 阶段二**硬过滤直接排除**（属风控，不是加权）。
    """
    score = 0.0
    if row.get("strict_opportunity"):
        score += 40.0
    if row.get("entry_ready"):
        score += 20.0
    score += _num(row.get("next_day_probability_pct")) * 0.8
    score += min(_num(row.get("risk_reward_ratio")), 5.0) * 6.0
    score += _num(row.get("trend_score")) * 0.2
    score += _num(row.get("next_day_value_score")) * 0.15
    score += min(_num(row.get("amount_yi")), 50.0) * 0.2
    score -= {"低": 0.0, "中": 4.0, "高": 8.0}.get(str(row.get("risk_level") or ""), 4.0)
    if pred:
        close = _num(row.get("close"))
        if close > 0:
            upside = min((pred["pred_high"] / close - 1.0) * 100.0, 10.0)
            support = min((close / pred["pred_low"] - 1.0) * 100.0, 8.0)
            direction = (
                8.0 if pred["pred_base_close"] > close
                else (-8.0 if pred["pred_base_close"] < close else 0.0)
            )
            score += _clamp(1.5 * upside + 1.0 * support + direction, -20.0, 20.0)
    return score


def _upside_room_pct(row: dict[str, Any], pred: Optional[dict[str, Any]]) -> Optional[float]:
    """现价距「预测高位（=止盈参考）」的空间（%）；预测缺失或现价无效时返回 ``None``。"""
    if not pred:
        return None
    close = _num(row.get("close"))
    high = _num(pred.get("pred_high"))
    if close <= 0 or high <= 0:
        return None
    return (high / close - 1.0) * 100.0


def _room_filtered_out(row: dict[str, Any], pred: Optional[dict[str, Any]]) -> bool:
    """空间硬过滤：距预测高位空间不足 ``MIN_UPSIDE_PCT``% 则排除。

    ``MIN_UPSIDE_PCT <= 0`` 表示关闭该过滤；预测取不到时 fail-open（保留候选，
    与模块整体「预测失败不误伤」的口径一致）。
    """
    if MIN_UPSIDE_PCT <= 0:
        return False
    room = _upside_room_pct(row, pred)
    return room is not None and room < MIN_UPSIDE_PCT


def _candidate_ohlc_quality(
    row: dict[str, Any], pred: Optional[dict[str, Any]]
) -> dict[str, Any]:
    """Evaluate the actual daily bar and predicted bar as one explicit snapshot."""
    from src.sim_trading.ohlc_quality import analyze_ohlc

    payload = {
        **row,
        "pred_low": _num((pred or {}).get("pred_low")),
        "pred_high": _num((pred or {}).get("pred_high")),
        "pred_base_close": _num((pred or {}).get("pred_base_close")),
    }
    return analyze_ohlc(payload)


def load_snapshot() -> Optional[dict[str, Any]]:
    """读取每日量化快照（带 mtime/size 级进程内缓存）。

    快照约 7MB / 5000+ 行，``read_text + json.loads`` 单次约 0.3s。FastAPI 是单进程
    事件循环，端点里同步解析会把 GIL 占满，导致整站请求（含首页跳转）排队数秒；
    而一次 ``/sim/account/auto`` 还会重复加载两次。缓存后仅在快照文件真正更新时重新解析。
    """
    path = snapshot_path()
    if not path.exists():
        logger.warning("[sim_universe] 快照不存在：%s", path)
        return None
    signature = _snapshot_signature(path)
    if signature[1] is not None:
        with _SNAPSHOT_CACHE_LOCK:
            if _SNAPSHOT_CACHE["signature"] == signature and _SNAPSHOT_CACHE["data"] is not None:
                return _SNAPSHOT_CACHE["data"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[sim_universe] 快照解析失败：%s", exc)
        return None
    with _SNAPSHOT_CACHE_LOCK:
        _SNAPSHOT_CACHE["signature"] = signature
        _SNAPSHOT_CACHE["data"] = data
    return data


def _candidates_cache_key(signature: tuple[Any, ...], **params: Any) -> str:
    return "|".join((
        str(signature[1]), str(signature[2]),
        str(int(params["limit"])), str(params["min_amount_yi"]), str(params["price_range"]),
        str(params["max_amplitude_pct"]), str(params["max_turnover_rate"]), str(params["max_change_pct"]),
        # 选股基准（四价强弱榜 / 纯量化）换了就是另一份候选，必须分开缓存
        "fp1" if params.get("four_price_align", True) else "fp0",
    ))


def _schedule_candidates_refresh(cache_key: str, **params: Any) -> None:
    """后台单飞刷新候选（同一 cache_key 同时只排一个任务）。"""
    with _CANDIDATES_REFRESH_LOCK:
        if cache_key in _CANDIDATES_REFRESH_INFLIGHT:
            return
        _CANDIDATES_REFRESH_INFLIGHT.add(cache_key)

    def _run() -> None:
        try:
            _compute_candidates(cache_key, **params)
        except Exception:  # noqa: BLE001 - 后台刷新失败不影响已返回的旧值
            logger.warning("[sim_universe] 候选后台刷新失败", exc_info=True)
        finally:
            with _CANDIDATES_REFRESH_LOCK:
                _CANDIDATES_REFRESH_INFLIGHT.discard(cache_key)

    try:
        _refresh_pool().submit(_run)
    except Exception:  # noqa: BLE001 - 线程池不可用时退化为「本次不刷新」，下个请求再试
        logger.warning("[sim_universe] 候选后台刷新排队失败，跳过本次刷新", exc_info=True)
        with _CANDIDATES_REFRESH_LOCK:
            _CANDIDATES_REFRESH_INFLIGHT.discard(cache_key)


def four_price_align_enabled(params: Optional[dict[str, Any]] = None) -> bool:
    """自动选股是否「以四价强弱榜为基准」。

    优先级：策略参数 ``four_price_align`` > 环境变量 ``SIM_TRADING_FOUR_PRICE_ALIGN`` > 默认开。
    榜单不可用（台账缺失/为空）时调用方会自动退回纯量化精排，这里只表达"用户是否想要"。
    """
    raw = (params or {}).get("four_price_align")
    if raw is not None:
        if isinstance(raw, str):
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return bool(raw)
    env = (os.getenv(FOUR_PRICE_ALIGN_ENV) or "").strip().lower()
    if env in {"0", "false", "no", "off"}:
        return False
    return True


def four_price_rank_meta(target_date: Optional[str] = None) -> dict[str, Any]:
    """四价强弱榜的元信息（只读，供接口展示"基准是哪一天、什么时候写的"）。"""
    cache_key = target_date or ""
    hit = _FOUR_PRICE_META_CACHE.get(cache_key)
    if hit is not None:
        return hit
    try:
        from src.services.ledger_four_price_rank import rank as rank_four_price

        board = rank_four_price(target_date=target_date, limit=1)
    except Exception as exc:  # noqa: BLE001 - 榜单不可用不影响自动操盘主流程
        logger.warning("[sim_universe] 读取四价强弱榜失败：%s", exc)
        return {"available": False, "error": str(exc)}
    meta = {
        "available": bool(board.get("gainers")) and board.get("error") is None,
        "target_date": board.get("target_date"),
        "as_of": board.get("as_of"),
        "cohort_size": board.get("cohort_size") or 0,
        "ranked_size": board.get("ranked_size") or 0,
        "basis": board.get("basis"),
        "caliber": board.get("caliber") or "",
        "error": board.get("error"),
        **_board_quality(board),
    }
    _FOUR_PRICE_META_CACHE.set(cache_key, meta)
    return meta


def _four_price_baseline(
    *,
    limit: int,
    row_by_code: dict[str, dict[str, Any]],
    **limits: Any,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按「四价强弱榜」榜序产出候选，并套用与量化精排同一套风控/空间过滤。

    - 数据源：``src/services/ledger_four_price_rank.rank``（生产台账只读）；
    - 只取 ``gainers``（预期涨幅前 N），榜序即优先级；
    - 每只票都要能在量化快照里找到行：风控阈值（成交额/价格/振幅/换手/涨跌停）全部
      依赖快照字段，找不到就跳过并在 meta 里留痕，避免"绕开风控直接建仓"；
    - 空间硬过滤复用榜单自带的预测高位（``high``），**不额外跑预测**（榜单已含四价预测）；
    - 输出与量化精排同构的 candidate dict，另加 ``source='four_price'`` 与 ``four_price``
      溯源块（榜位/预期涨幅/概率/档位/目标日/写入时间），供前端展示与事后核验。
    """
    meta: dict[str, Any] = {
        "enabled": True,
        "available": False,
        "target_date": None,
        "as_of": None,
        "cohort_size": 0,
        "ranked_size": 0,
        "basis": None,
        "quality_status": "unknown",
        "quality_summary": "",
        "quality_failed_checks": [],
        "picked": 0,
        "skipped_not_in_snapshot": 0,
        "skipped_risk": 0,
        "skipped_room": 0,
        "skipped_quality": 0,
        "error": None,
    }
    try:
        from src.services.ledger_four_price_rank import rank as rank_four_price

        board = rank_four_price(limit=max(int(limit), DEFAULT_LIMIT_BOARD))
    except Exception as exc:  # noqa: BLE001 - 只读失败即退回纯量化精排
        logger.warning("[sim_universe] 四价强弱榜不可用，退回量化精排：%s", exc)
        meta["error"] = str(exc)
        return [], meta

    meta["target_date"] = board.get("target_date")
    meta["as_of"] = board.get("as_of")
    meta["cohort_size"] = board.get("cohort_size") or 0
    meta["ranked_size"] = board.get("ranked_size") or 0
    meta["basis"] = board.get("basis")
    meta.update(_board_quality(board))
    if board.get("error"):
        meta["error"] = board.get("error")
    # 自检 fail 时是否拒绝用榜：默认只标记（不改交易判断标准），开关打开才退回量化精排。
    if meta["quality_status"] == "fail" and four_price_board_healthy_required():
        meta["available"] = False
        meta["error"] = f"四价榜自检未通过：{meta['quality_summary'] or '原因未返回'}"
        logger.warning("[sim_universe] %s，退回量化精排", meta["error"])
        return [], meta
    gainers = board.get("gainers") or []
    if not gainers:
        return [], meta
    meta["available"] = True

    picked: list[dict[str, Any]] = []
    for rank_index, item in enumerate(gainers, start=1):
        code = str(item.get("stock_code") or "")
        if not code:
            continue
        row = row_by_code.get(code)
        if row is None:
            meta["skipped_not_in_snapshot"] += 1
            continue
        if not _eligible(row, **limits):
            meta["skipped_risk"] += 1
            continue
        # 榜单自带预测高位 → 用同一个空间硬过滤口径，不额外跑模型
        pred = {
            "pred_high": _num(item.get("high")),
            "pred_low": _num(item.get("low")),
            "pred_base_close": _num(item.get("close")),
            "pred_target_date": str(item.get("target_date") or ""),
            "pred_as_of_date": str(item.get("as_of_date") or board.get("as_of") or ""),
            "source": "four_price_ledger",
        }
        if _room_filtered_out(row, pred):
            meta["skipped_room"] += 1
            continue
        quality = _candidate_ohlc_quality(row, pred)
        if quality.get("available") and not quality.get("execution_eligible"):
            meta["skipped_quality"] += 1
            continue

        row_with_pred = {**row, **{k: v for k, v in pred.items() if v}}
        timing = rank_candidate_timing(row_with_pred)
        expected_pct = _num(item.get("expected_pct"))
        tier = str(item.get("engine_tier") or "")
        prob_up = _num(item.get("prob_up"))
        picked.append(
            {
                "code": code,
                "name": str(item.get("stock_name") or row.get("name") or ""),
                "close": _num(row.get("close")) or _num(item.get("anchor_close")),
                "probability_pct": prob_up if prob_up > 0 else _num(row.get("next_day_probability_pct")),
                "risk_reward_ratio": _num(row.get("risk_reward_ratio")),
                "trend_score": _num(row.get("trend_score")),
                "amount_yi": _num(row.get("amount_yi")),
                "amplitude_pct": _num(row.get("amplitude_pct")),
                "turnover_rate": _num(row.get("turnover_rate")),
                "change_pct": _num(row.get("change_pct")),
                "expected_upside_pct": _num(row.get("expected_upside_pct")),
                "expected_downside_pct": _num(row.get("expected_downside_pct")),
                "pred_low": _num(item.get("low")),
                "pred_high": _num(item.get("high")),
                "pred_open": _num(item.get("open")),
                "pred_base_close": _num(item.get("close")),
                "pred_close": _num(item.get("close")),
                "pred_target_date": str(item.get("target_date") or ""),
                "pred_as_of_date": str(item.get("as_of_date") or board.get("as_of") or ""),
                "pred_source": "four_price_ledger",
                "ohlc_quality": quality,
                "risk_level": str(row.get("risk_level") or ""),
                "grade": str(row.get("opportunity_grade") or ""),
                "score": round(expected_pct, 2),
                "entry_score": timing["entry_score"],
                "entry_label": timing["entry_label"],
                "entry_reasons": timing["entry_reasons"],
                "reason": (
                    f"四价强弱榜 #{rank_index}：预期涨幅 {expected_pct:+.2f}%"
                    + (f" · 概率 {prob_up:.0f}%" if prob_up > 0 else "")
                    + (f" · {tier}档" if tier else "")
                ),
                # 自动选股基准溯源（前端展示 + 事后核验）
                "source": "four_price",
                "four_price": {
                    "rank": rank_index,
                    "expected_pct": round(expected_pct, 2),
                    "prob_up": round(prob_up, 1) if prob_up > 0 else None,
                    "engine_tier": tier or None,
                    "anchor_close": _num(item.get("anchor_close")),
                    "expected_close": _num(item.get("expected_close")),
                    # 预测路径价值：与盯盘「价值排序」同一口径，仅作溯源展示，不改榜序
                    "open_to_close_pct": _opt_num(item.get("open_to_close_pct")),
                    "low_to_close_pct": _opt_num(item.get("low_to_close_pct")),
                    "value_score": _prediction_value_score(item),
                    "quality_status": meta["quality_status"],
                    "target_date": item.get("target_date"),
                    "predicted_at": item.get("predicted_at"),
                },
            }
        )
        if len(picked) >= max(1, int(limit)):
            break

    meta["picked"] = len(picked)
    return picked, meta


def _compute_candidates(cache_key: str, **params: Any) -> list[dict[str, Any]]:
    """单飞重算：并发调用只会真算一次，其余线程等锁后复用同一结果。"""
    with _CANDIDATES_COMPUTE_LOCK:
        # 等锁期间可能已被别的线程算好，双检后再决定是否真的重算
        with _CANDIDATES_CACHE_LOCK:
            cached = _CANDIDATES_CACHE.get(cache_key)
        if (
            cached is not None
            and _CANDIDATES_TTL_SECONDS > 0
            and time.time() - cached[0] < _CANDIDATES_TTL_SECONDS
        ):
            return list(cached[1])
        picked = _build_candidates(**params)
        with _CANDIDATES_CACHE_LOCK:
            _CANDIDATES_CACHE.clear()
            _CANDIDATES_CACHE[cache_key] = (time.time(), picked)
        return picked


def _build_candidates(
    *,
    limit: int = DEFAULT_UNIVERSE_SIZE,
    min_amount_yi: float = DEFAULT_MIN_AMOUNT_YI,
    price_range: tuple[float, float] = (DEFAULT_MIN_PRICE, DEFAULT_MAX_PRICE),
    max_amplitude_pct: float = DEFAULT_MAX_AMPLITUDE_PCT,
    max_turnover_rate: float = DEFAULT_MAX_TURNOVER_RATE,
    max_change_pct: float = DEFAULT_MAX_CHANGE_PCT,
    four_price_align: bool = True,
) -> list[dict[str, Any]]:
    """候选精排的**纯计算**部分（不含缓存/节流），冷启动 24~46s，只在闸内调用。"""
    snapshot = load_snapshot()
    if not snapshot:
        return []
    universe = snapshot.get("universe") or []
    if not isinstance(universe, list):
        return []

    filter_kwargs: dict[str, Any] = {
        "min_amount_yi": min_amount_yi,
        "price_range": price_range,
        "max_amplitude_pct": max_amplitude_pct,
        "max_turnover_rate": max_turnover_rate,
        "max_change_pct": max_change_pct,
    }

    # ── 基准优先：先按「四价强弱榜」榜序取候选（只读台账，不跑预测，几乎零成本）──
    # 榜内标的同样要过风控与空间过滤；通过的直接占名额，剩余名额才交给量化精排，
    # 因此开了对齐之后阶段二的预测开销反而更小。
    baseline: list[dict[str, Any]] = []
    if four_price_align:
        row_by_code = {
            str(row.get("code")): row
            for row in universe
            if isinstance(row, dict) and row.get("code")
        }
        baseline, baseline_meta = _four_price_baseline(
            limit=max(1, int(limit)), row_by_code=row_by_code, **filter_kwargs
        )
        if baseline:
            logger.info(
                "[sim_universe] 四价强弱榜基准：目标日 %s（台账 %s，样本 %d）→ 入选 %d 只"
                "（不在快照 %d / 风控剔除 %d / 空间不足 %d）",
                baseline_meta.get("target_date"),
                baseline_meta.get("as_of"),
                baseline_meta.get("cohort_size") or 0,
                baseline_meta.get("picked") or 0,
                baseline_meta.get("skipped_not_in_snapshot") or 0,
                baseline_meta.get("skipped_risk") or 0,
                baseline_meta.get("skipped_room") or 0,
            )
    remaining = max(1, int(limit) - len(baseline))
    baseline_codes = {item["code"] for item in baseline}

    scored: list[tuple[float, dict[str, Any]]] = []
    excluded_hits: list[str] = []
    for row in universe:
        if not isinstance(row, dict) or not row.get("code"):
            continue
        # 已在榜单里的标的：榜序优先，不再参与量化精排（避免同一只票占两个名额）
        if str(row.get("code")) in baseline_codes:
            continue
        if _is_excluded_symbol(row.get("code")):
            # 命中排除清单：此处收集命中代码仅用于日志（实际硬过滤在 _eligible 内执行）
            excluded_hits.append(str(row.get("code")))
        if not _eligible(
            row,
            **filter_kwargs,
        ):
            continue
        scored.append((_rank_score(row), row))
    if excluded_hits:
        logger.info(
            "[sim_universe] 排除清单(%s)命中 %d 只，已直接排除：%s",
            EXCLUDE_SYMBOLS_ENV,
            len(excluded_hits),
            ", ".join(excluded_hits[:8]),
        )
    scored.sort(key=lambda item: item[0], reverse=True)

    # 两段式精排：先按原分预筛前 PRED_PRESELECT，再叠加隔日预测因子重排。
    # 预测口径取「预测面板」（与成交价/买点时机评分/目标位止盈同源），面板不可用时回退引擎；
    # 两者都不可用返回 None -> fail-open 保持原分，避免拖慢或误伤。
    # 阶段二同时做「空间硬过滤」：距预测高位不足 MIN_UPSIDE_PCT% 的候选直接排除。
    enriched: list[tuple[float, dict[str, Any], Optional[dict[str, float]]]] = []
    filtered: list[dict[str, Any]] = []
    for _base_score, row in scored[: max(PRED_PRESELECT, remaining)]:
        pred = _next_day_prediction_for_candidate(str(row.get("code")))
        if _room_filtered_out(row, pred):
            filtered.append(
                {
                    "code": str(row.get("code")),
                    "room_pct": round(_upside_room_pct(row, pred) or 0.0, 3),
                }
            )
            continue
        quality = _candidate_ohlc_quality(row, pred)
        if quality.get("available") and not quality.get("execution_eligible"):
            filtered.append(
                {
                    "code": str(row.get("code")),
                    "reason": f"ohlc_quality:{quality.get('execution_reason') or 'ineligible'}",
                }
            )
            continue
        enriched.append((_rank_score(row, pred), row, pred))
    if filtered:
        logger.info(
            "[sim_universe] 空间硬过滤排除 %d 只（现价距预测高位 < %s%%）：%s",
            len(filtered),
            MIN_UPSIDE_PCT,
            ", ".join(
                f"{item['code']}({item.get('room_pct', item.get('reason', 'filtered'))})"
                for item in filtered[:8]
            ),
        )
    enriched.sort(key=lambda item: item[0], reverse=True)

    picked: list[dict[str, Any]] = []
    for score, row, pred in enriched[:remaining]:
        row_with_pred = {**row}
        if pred:
            row_with_pred.update(pred)
        timing = rank_candidate_timing(row_with_pred)
        picked.append(
            {
                "code": str(row.get("code")),
                "name": str(row.get("name") or ""),
                "close": _num(row.get("close")),
                "probability_pct": _num(row.get("next_day_probability_pct")),
                "risk_reward_ratio": _num(row.get("risk_reward_ratio")),
                "trend_score": _num(row.get("trend_score")),
                "amount_yi": _num(row.get("amount_yi")),
                "amplitude_pct": _num(row.get("amplitude_pct")),
                "turnover_rate": _num(row.get("turnover_rate")),
                "change_pct": _num(row.get("change_pct")),
                # 模型预测区间（供「极值反转」策略计算相对高位/低位参考带）
                "expected_upside_pct": _num(row.get("expected_upside_pct")),
                "expected_downside_pct": _num(row.get("expected_downside_pct")),
                # v3.9 隔日预测参考（悲观低点=低位吸筹带 / 乐观高点=目标位出货带）
                "pred_low": _num(pred.get("pred_low")) if pred else 0.0,
                "pred_high": _num(pred.get("pred_high")) if pred else 0.0,
                "pred_open": _num(pred.get("pred_open")) if pred else 0.0,
                "pred_close": _num(pred.get("pred_close")) if pred else 0.0,
                "pred_base_close": _num(pred.get("pred_base_close")) if pred else 0.0,
                "pred_target_date": str((pred or {}).get("pred_target_date") or ""),
                "pred_as_of_date": str((pred or {}).get("pred_as_of_date") or ""),
                # 预测口径（panel=Kronos 面板 / engine=本地引擎）：跟随清单等下游要如实标注
                "pred_source": str((pred or {}).get("source") or ""),
                "ohlc_quality": _candidate_ohlc_quality(row, pred),
                "risk_level": str(row.get("risk_level") or ""),
                "grade": str(row.get("opportunity_grade") or ""),
                "score": round(score, 2),
                "entry_score": timing["entry_score"],
                "entry_label": timing["entry_label"],
                "entry_reasons": timing["entry_reasons"],
                "reason": "；".join(str(r) for r in (row.get("reasons") or [])[:3]) or "量化快照综合优选",
            }
        )
    if not baseline:
        return picked
    # 榜单候选在前（榜序即优先级），量化精排只补空缺（已在上面跳过榜内代码）
    return (baseline + picked)[: max(1, int(limit))]


def select_candidates(
    *,
    limit: int = DEFAULT_UNIVERSE_SIZE,
    min_amount_yi: float = DEFAULT_MIN_AMOUNT_YI,
    price_range: tuple[float, float] = (DEFAULT_MIN_PRICE, DEFAULT_MAX_PRICE),
    max_amplitude_pct: float = DEFAULT_MAX_AMPLITUDE_PCT,
    max_turnover_rate: float = DEFAULT_MAX_TURNOVER_RATE,
    max_change_pct: float = DEFAULT_MAX_CHANGE_PCT,
    four_price_align: Optional[bool] = None,
) -> list[dict[str, Any]]:
    """返回按综合分排序的候选标的（含选入理由），取不到快照时返回空列表。

    冷启动要给预筛池每只标的跑隔日预测（实测 24~46s），绝不能挂在请求路径上等待：
    - 缓存新鲜：直接返回；
    - 缓存过期：**先返回旧值**，同时后台单飞刷新，请求不等待（最多多服务一个 TTL 周期）；
    - 完全无缓存（进程刚起 / 快照刚换）：同步算一次，并用单飞锁把并发请求收敛成一次重算。
    """
    path = snapshot_path()
    signature = _snapshot_signature(path)
    params: dict[str, Any] = {
        "limit": limit,
        "min_amount_yi": min_amount_yi,
        "price_range": price_range,
        "max_amplitude_pct": max_amplitude_pct,
        "max_turnover_rate": max_turnover_rate,
        "max_change_pct": max_change_pct,
        # 未显式指定时按「策略参数 > 环境变量 > 默认开」解析，保证所有调用方口径一致
        "four_price_align": four_price_align_enabled(
            None if four_price_align is None else {"four_price_align": four_price_align}
        ),
    }
    cache_key = _candidates_cache_key(signature, **params)

    with _CANDIDATES_CACHE_LOCK:
        cached = _CANDIDATES_CACHE.get(cache_key)

    if cached is not None and _CANDIDATES_TTL_SECONDS > 0:
        if time.time() - cached[0] < _CANDIDATES_TTL_SECONDS:
            return list(cached[1])
        _schedule_candidates_refresh(cache_key, **params)
        return list(cached[1])

    return _compute_candidates(cache_key, **params)


def select_candidates_cached(
    *,
    limit: int = DEFAULT_UNIVERSE_SIZE,
    min_amount_yi: float = DEFAULT_MIN_AMOUNT_YI,
    price_range: tuple[float, float] = (DEFAULT_MIN_PRICE, DEFAULT_MAX_PRICE),
    max_amplitude_pct: float = DEFAULT_MAX_AMPLITUDE_PCT,
    max_turnover_rate: float = DEFAULT_MAX_TURNOVER_RATE,
    max_change_pct: float = DEFAULT_MAX_CHANGE_PCT,
    four_price_align: Optional[bool] = None,
) -> list[dict[str, Any]]:
    """**只读缓存**版候选：缓存缺失时立即返回空列表并后台刷新，绝不阻塞请求线程。

    为什么必须单独提供：``select_candidates`` 在完全没有缓存时会**同步**跑一遍隔日预测
    （冷启动实测 24~46 秒）；2026-10-13 线上跟随清单接口就是因为它，单次请求实测
    51~249 秒，把 API 执行器线程占满、整站请求排队超时。展示型接口（跟随清单等）
    一律用本函数：有缓存就用（过期先返回旧值），没有就触发后台单飞刷新后立刻返回。
    """
    path = snapshot_path()
    signature = _snapshot_signature(path)
    params: dict[str, Any] = {
        "limit": limit,
        "min_amount_yi": min_amount_yi,
        "price_range": price_range,
        "max_amplitude_pct": max_amplitude_pct,
        "max_turnover_rate": max_turnover_rate,
        "max_change_pct": max_change_pct,
        "four_price_align": four_price_align_enabled(
            None if four_price_align is None else {"four_price_align": four_price_align}
        ),
    }
    cache_key = _candidates_cache_key(signature, **params)

    with _CANDIDATES_CACHE_LOCK:
        cached = _CANDIDATES_CACHE.get(cache_key)
    if cached is None:
        _schedule_candidates_refresh(cache_key, **params)
        return []
    if _CANDIDATES_TTL_SECONDS > 0 and time.time() - cached[0] >= _CANDIDATES_TTL_SECONDS:
        _schedule_candidates_refresh(cache_key, **params)
    return list(cached[1])


def snapshot_meta() -> dict[str, Any]:
    snapshot = load_snapshot() or {}
    return {
        "available": bool(snapshot),
        "trade_date": snapshot.get("trade_date") or "",
        "generated_at": snapshot.get("generated_at") or "",
        "universe_size": snapshot.get("universe_size") or 0,
        "data_source": snapshot.get("data_source") or "",
    }
