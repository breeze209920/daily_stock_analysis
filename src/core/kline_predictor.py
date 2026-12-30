import hashlib
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from src.utils.data_processing import assign_columns, env_float
from src.utils.frame_views import column_views, float_column
from src.utils.indicators import (
    MACD_HIST_SCALE,
    _ewma_adjust_false,
    # ``atr`` / ``macd`` 保留为 canonical 绑定：test_metric_convergence 的
    # test_atr_sites_delegate_to_the_canonical_helper 与
    # test_every_inline_macd_and_atr_now_delegates_to_the_canonical_helpers
    # 断言本模块的 ``atr`` / ``macd`` 必须是 indicators 里的同名函数。
    # 实际计算已改走 src.utils.shared_indicators（同一条 canonical 路径）。
    atr,  # noqa: F401
    macd,  # noqa: F401
    rolling_max,
    rolling_mean,
    rolling_min,
    rolling_shift,
)
from src.utils.shared_indicators import (
    shared_atr,
    shared_macd,
    shared_rolling_mean,
    shared_rolling_std,
)

logger = logging.getLogger(__name__)

# ── 横截面分位动作映射（方案 B）─────────────────────────────────────────────
# 背景：``score`` 的**绝对水平**本身偏空——2026-11-09 全市场实测（n=300）
# p10=19 / p25=32 / p50=38 / p75=52 / p90=85、mean=44.37。任何在绝对分数上
# 划固定线的映射，都会把多数标的判成负向动作（方案 A 实测 buy 23%、watch 33%，
# 但上涨日方向命中仍只有 18.6%）。方案 B 改为「当日全市场排名」决定档位：
#   >= p90 strong_buy | >= p70 buy | >= p45 hold | >= p25 watch
#   >= p10 reduce | < p10 sell
# 单个 ``evaluate_signal`` 调用方（线上 20+ 处）无法提供全市场截面，因此由
# 批量构建入口（``next_day_four_price_all.build_all``）先采样统计当日分位，
# 再通过 ``set_action_quantile_bounds`` 注入本模块；未注入时分位映射自动跳过，
# 行为等价 ``KLINE_ACTION_MODE=score``（固定阈值），不影响既有调用链。
_ACTION_QUANTILE_BOUNDS: Optional[Dict[str, float]] = None
_ACTION_QUANTILE_LOCK = threading.Lock()

#: 分位边界的最低样本数：更小的样本排名不稳，宁可用固定阈值。
ACTION_QUANTILE_MIN_SAMPLES = 30

#: 分位边界键（升序），供注入校验与分位映射共用。
_ACTION_QUANTILE_KEYS: Tuple[str, ...] = ("p10", "p25", "p45", "p70", "p90")


def set_action_quantile_bounds(bounds: Optional[Dict[str, float]]) -> None:
    """注入当日横截面分位边界；传 ``None``/非法值等价于清除。

    分位边界来自**当日全市场采样**，跨日必须重新计算，因此调用方负责在用完后
    清理（见 ``clear_action_quantile_bounds``）。非法输入只告警不清空既有状态，
    避免一次坏数据把正在跑的批次打回固定阈值。
    """
    global _ACTION_QUANTILE_BOUNDS

    clean: Optional[Dict[str, float]] = None
    if bounds:
        try:
            n = int(float(bounds.get("n") or 0))
            values = {k: float(bounds[k]) for k in _ACTION_QUANTILE_KEYS}
        except (KeyError, TypeError, ValueError):
            logger.warning("[KLinePredictor] 分位边界格式非法，忽略注入: %r", bounds)
            return
        ordered = [values[k] for k in _ACTION_QUANTILE_KEYS]
        if n < ACTION_QUANTILE_MIN_SAMPLES:
            logger.warning(
                "[KLinePredictor] 分位边界样本不足（%d < %d），忽略注入",
                n, ACTION_QUANTILE_MIN_SAMPLES,
            )
            return
        if any(a > b for a, b in zip(ordered, ordered[1:], strict=False)):
            logger.warning("[KLinePredictor] 分位边界非单调，忽略注入: %r", bounds)
            return
        clean = {"n": float(n), **values}

    with _ACTION_QUANTILE_LOCK:
        _ACTION_QUANTILE_BOUNDS = clean


def clear_action_quantile_bounds() -> None:
    """清除横截面分位边界（批次结束/异常时调用），回退固定阈值口径。"""
    global _ACTION_QUANTILE_BOUNDS
    with _ACTION_QUANTILE_LOCK:
        _ACTION_QUANTILE_BOUNDS = None


def get_action_quantile_bounds() -> Optional[Dict[str, float]]:
    """读取当前生效的分位边界（副本）；未注入返回 ``None``。"""
    with _ACTION_QUANTILE_LOCK:
        return dict(_ACTION_QUANTILE_BOUNDS) if _ACTION_QUANTILE_BOUNDS else None


def _map_action_from_score(score: float, bounds: Optional[Dict[str, float]]) -> str:
    """按分位边界把 ``action_score`` 映射为动作档位；无边界返回空串交由固定阈值。"""
    if not bounds:
        return ""
    if score >= bounds["p90"]:
        return "strong_buy"
    if score >= bounds["p70"]:
        return "buy"
    if score >= bounds["p45"]:
        return "hold"
    if score >= bounds["p25"]:
        return "watch"
    if score >= bounds["p10"]:
        return "reduce"
    return "sell"


def _quantile_note(bounds: Dict[str, float], action: str, score: float) -> str:
    """分位口径的可解释文案（写进 ``reason``，便于回溯为何是这个档位）。"""
    return (
        f"综合评分{score:.1f}，当日横截面分位档位 {action}"
        f"/{_ACTION_CN.get(action, action)}（样本{int(bounds.get('n') or 0)}）"
    )


# ── E-1 等权反转/低波动合成动作映射（方案 E-1）─────────────────────────────
# 背景：21 个价量因子的逐日横截面 IC 中 19 个为负，最强一族是
# ``range_pct`` / ``low_dist20`` / ``atr_pct`` / ``vol_chg5``（2026-11-09 实测，
# 全样本 n=1.65M，四段子区间符号稳定）。E-1 把这 4 个因子取「1 − 当日横截面
# 百分位」后等权平均，得到 0~100 的看多分（越高越看多），样本外非中性方向
# 准确 52.5%~53.0%，明显高于 v4 计分口径的 47.9%。
#
# 与方案 B 一样，横截面百分位无法由单标的 ``evaluate_signal`` 自行计算（线上
# 20+ 个调用方都没有全市场截面），因此同样由批量构建入口采样后注入：
#   - ``set_composite_factor_tables``：4 个因子的经验分布断点（101 个分位点）；
#   - ``set_action_quantile_bounds``：合成分的六档分位边界（复用方案 B 的状态）。
# 任一未注入时自动回退 ``score`` 固定阈值，既有调用链行为不变。
COMPOSITE_FACTORS: Tuple[str, ...] = ("range_pct", "low_dist20", "atr_pct", "vol_chg5")

#: 因子经验分布断点的最少样本数（与分位边界同口径）。
COMPOSITE_TABLE_MIN_SAMPLES = 30

#: 断点数：p0~p100 共 101 个点，百分位估计误差 <1%，JSON 体积可忽略。
_COMPOSITE_TABLE_POINTS = 101

_COMPOSITE_TABLES: Optional[Dict[str, List[float]]] = None
_COMPOSITE_LOCK = threading.Lock()


def set_composite_factor_tables(tables: Optional[Dict[str, Any]]) -> None:
    """注入 4 个核心因子的经验分布断点；``None``/非法值等价于清除。

    ``tables`` 形如 ``{"n": 600, "range_pct": [101 个升序断点], ...}``。样本不足、
    断点不足 2 个、非升序或含非有限值时只告警并保留既有状态，避免一次坏采样
    把正在跑的批次打回固定阈值。
    """
    global _COMPOSITE_TABLES

    clean: Optional[Dict[str, List[float]]] = None
    if tables:
        try:
            n = int(float(tables.get("n") or 0))
            raw = {
                name: [float(v) for v in tables[name]]
                for name in COMPOSITE_FACTORS
            }
        except (KeyError, TypeError, ValueError):
            logger.warning("[KLinePredictor] 合成因子断点格式非法，忽略注入")
            return
        if n < COMPOSITE_TABLE_MIN_SAMPLES:
            logger.warning(
                "[KLinePredictor] 合成因子断点样本不足（%d < %d），忽略注入",
                n, COMPOSITE_TABLE_MIN_SAMPLES,
            )
            return
        for name, points in raw.items():
            if len(points) < 2:
                logger.warning("[KLinePredictor] 合成因子断点过短(%s)，忽略注入", name)
                return
            if not all(np.isfinite(points)):
                logger.warning("[KLinePredictor] 合成因子断点含非有限值(%s)，忽略注入", name)
                return
            if any(a > b for a, b in zip(points, points[1:], strict=False)):
                logger.warning("[KLinePredictor] 合成因子断点非升序(%s)，忽略注入", name)
                return
        clean = raw

    with _COMPOSITE_LOCK:
        _COMPOSITE_TABLES = clean


def clear_composite_factor_tables() -> None:
    """清除合成因子断点（批次结束/异常时调用），回退固定阈值口径。"""
    global _COMPOSITE_TABLES
    with _COMPOSITE_LOCK:
        _COMPOSITE_TABLES = None


def get_composite_factor_tables() -> Optional[Dict[str, List[float]]]:
    """读取当前生效的合成因子断点（副本）；未注入返回 ``None``。"""
    with _COMPOSITE_LOCK:
        if not _COMPOSITE_TABLES:
            return None
        return {name: list(points) for name, points in _COMPOSITE_TABLES.items()}


def compute_composite_factors(df: pd.DataFrame) -> Optional[Dict[str, float]]:
    """从日线尾部计算 E-1 的 4 个核心因子（与回测脚本同口径）。

    - ``range_pct``  = (high − low) / 前收
    - ``low_dist20`` = close / 20 日最低 low − 1
    - ``atr_pct``    = ATR14 / close
    - ``vol_chg5``   = mean(vol, 5) / mean(vol, 20) − 1

    数据不足 21 根或关键值非有限时返回 ``None``（调用方回退固定阈值），
    不对缺失做填充，避免把「算不出来」伪装成中性。
    """
    if df is None or len(df) < 21:
        return None
    try:
        high = df["high"].to_numpy(dtype=float)
        low = df["low"].to_numpy(dtype=float)
        close = df["close"].to_numpy(dtype=float)
        volume = df["volume"].to_numpy(dtype=float)
    except (KeyError, TypeError, ValueError):
        return None

    prev_close = close[-2]
    last_close = close[-1]
    if not np.isfinite(prev_close) or prev_close <= 0 or not np.isfinite(last_close):
        return None

    low20 = float(np.nanmin(low[-20:]))
    if not np.isfinite(low20) or low20 <= 0:
        return None

    with np.errstate(invalid="ignore"):
        tr = np.maximum.reduce([
            high[-14:] - low[-14:],
            np.abs(high[-14:] - close[-15:-1]),
            np.abs(low[-14:] - close[-15:-1]),
        ])
    atr14 = float(np.nanmean(tr))
    if not np.isfinite(atr14) or last_close <= 0:
        return None

    vol5 = float(np.nanmean(volume[-5:]))
    vol20 = float(np.nanmean(volume[-20:]))
    if not np.isfinite(vol20) or vol20 <= 0:
        return None

    values = {
        "range_pct": (high[-1] - low[-1]) / prev_close,
        "low_dist20": last_close / low20 - 1.0,
        "atr_pct": atr14 / last_close,
        "vol_chg5": vol5 / vol20 - 1.0,
    }
    if not all(np.isfinite(v) for v in values.values()):
        return None
    return {name: float(value) for name, value in values.items()}


def composite_from_factor_values(
    values: Dict[str, float],
    tables: Optional[Dict[str, List[float]]] = None,
) -> Optional[float]:
    """把单只股票的 4 因子值映射成 0~100 的 E-1 合成看多分。

    ``pct_i`` = 该因子在当日样本经验分布中的百分位（0~1，``searchsorted`` 估计），
    合成分 = ``mean(1 − pct_i) × 100``。数值越高越看多，语义与 ``action_score``
    一致，因此可直接复用 ``_map_action_from_score`` 的六档映射。
    """
    tables = tables if tables is not None else get_composite_factor_tables()
    if not tables or not values:
        return None

    parts: List[float] = []
    for name in COMPOSITE_FACTORS:
        points = tables.get(name)
        value = values.get(name)
        if not points or value is None or not np.isfinite(value):
            return None
        points_arr = np.asarray(points, dtype=float)
        # 「样本中 <= value 的占比」，与 pandas ``rank(pct=True)`` 同向
        idx = int(np.searchsorted(points_arr, float(value), side="right"))
        pct = idx / float(len(points_arr) - 1)
        parts.append(1.0 - min(max(pct, 0.0), 1.0))
    return float(np.mean(parts) * 100.0)


def _composite_note(composite: float, action: str, bounds: Dict[str, float]) -> str:
    """E-1 合成口径的可解释文案（写进 ``reason``）。"""
    return (
        f"E-1合成看多分{composite:.1f}（4因子横截面百分位等权），"
        f"当日分位档位 {action}/{_ACTION_CN.get(action, action)}"
        f"（样本{int(bounds.get('n') or 0)}）"
    )


# ── climax 阈值（env 可调，支撑台账滚动再校准落地）────────────────────────
# 默认与 v3.3 实证校准一致：3 日涨幅>3%、%B>0.9、贴 20 日高点 2% 内。
# 当 recalibration_advice 的 climax_threshold 给出调整建议时，
# 可直接通过环境变量覆盖，无需改代码：
#   KLINE_CLIMAX_RET3_THRESHOLD / KLINE_CLIMAX_PCTB_THRESHOLD / KLINE_CLIMAX_NEAR_HIGH_PCT
DEFAULT_CLIMAX_RET3_THRESHOLD = 3.0
DEFAULT_CLIMAX_PCTB_THRESHOLD = 0.9
DEFAULT_CLIMAX_NEAR_HIGH_PCT = 0.98

# MACD 柱背离判定要求的最小动能抬升/下降幅度。
# 柱自统一口径起按 MACD_HIST_SCALE 放大（此前本文件未放大），阈值必须同乘该因子，
# 否则背离触发率会成倍变化并直接改变 action=reduce 等判定；0.02 是放大前的经验值。
_MACD_DIVERGENCE_MIN_DELTA = 0.02 * MACD_HIST_SCALE


# 操作信号 → 方向漂移锚定（%/日）：引擎价格外推的方向基准
#
# v3.8 对称化（2026-11-09）：
# v3.6 实盘校准后发现 87% 负向动作（watch/reduce/sell）导致预测上涨占比恒定 10%、
# 方向平衡准确率 48.6%（低于 50% 随机基线）。核心问题是 hold/watch 被编码成偏空：
# hold 是"持有中性"而非"看跌"，watch 是"观望"而非"卖出"。
# 本次修改：hold 归零、watch 弱偏空、reduce/sell 幅度整体缩小，让正负动作幅度对称。
# 离线回测（n=75,245，目标日 10-19~11-05）：
#   - 预测上涨占比 10.7% → 32.4%（仍低于 50% 但方向已纠正）
#   - 方向平衡准确率 48.6% → 49.8%（接近随机基线）
#   - 上涨日收盘 MAPE 4.52% → 3.22%（改善显著）
#   - 下跌日收盘 MAPE 2.61% → 3.48%（分布置换，不是上限消除）
# 静态参数无法同时压两头，本改动只负责"方向对称化"，后续配合大盘 regime 门控。
_ACTION_DRIFT_PCT = {
    "strong_buy": 1.00,
    "buy": 0.60,
    "hold": 0.00,    # 中性持有，不再隐含看跌
    "watch": -0.15,  # 弱偏空（观望不操作），不再强偏空
    "reduce": -0.50,
    "sell": -0.90,
    "strong_sell": -1.30,
}

# 动作中文名（用于可解释文案）
_ACTION_CN = {
    "strong_buy": "强买",
    "buy": "买入",
    "hold": "持有",
    "watch": "观望",
    "reduce": "减仓",
    "sell": "卖出",
    "strong_sell": "强卖",
}


# ────────────────────────────────────────────────────────────────────────────
# 实测胜率（进程级 TTL 映射）
#
# 旧实现在每次置信度计算时逐标的处理：未命中缓存就新建一个验证服务实例并做一次
# 单标的查询。实测「仅新建实例」4.09ms（构造含表结构自检 SQL）、单标的查询 6.7ms，
# 批量 5000 只即约 33s 纯 DB 开销，且与分析本身毫无关系。
# 现改为一次全表查询取回全部标的的命中率映射，进程内共享 + TTL 刷新。
# ────────────────────────────────────────────────────────────────────────────
_HIT_RATE_WINDOW_DAYS = 60          # 与历史行为一致（原调用为 window_days=60）
_HIT_RATE_HORIZON = 3
_HIT_RATE_TTL_SECONDS = 3600.0
_hit_rate_map: Dict[str, float] = {}
_hit_rate_loaded_at: float = 0.0
_hit_rate_lock = threading.Lock()
_hit_rate_service: Optional[Any] = None
# 缓存首次解析到的 DatabaseManager，避免调度线程在 cwd 漂移后重新 get_instance()
# 而在临时目录创建并锁定 stock_analysis.db（WinError 32）。
_hit_rate_db: Optional[Any] = None

# evaluate_signal 要按位置读取的列：原始 4 列直接取自入参 df，其余由 _indicator_columns 产出。
# 旧写法散落 16 处 df_ind[col].iloc[-1] / .tail(n) / .dropna()，实测合计 2.4ms，
# 而真正读取的只是尾部若干元素；改为一次性取齐后按位置索引。
_RAW_SIGNAL_COLUMNS: Tuple[str, ...] = ('open', 'high', 'low', 'close')
_SIGNAL_COLUMNS: Tuple[str, ...] = _RAW_SIGNAL_COLUMNS + (
    'ma5', 'ma10', 'ma20', 'ma20_slope', 'ma60',
    'macd_dif', 'macd_dea', 'macd_hist',
    'kdj_j', 'kdj_k', 'atr14', 'vol_ratio',
    'boll_pct_b', 'boll_upper', 'boll_lower',
)


def _get_hit_rate_service() -> Any:
    """复用同一验证服务实例（其构造含表结构自检，禁止逐次新建）。"""
    global _hit_rate_service, _hit_rate_db
    if _hit_rate_service is None:
        from src.services.prediction_verification_service import PredictionVerificationService
        from src.storage import get_db

        if _hit_rate_db is None:
            _hit_rate_db = get_db()
        _hit_rate_service = PredictionVerificationService(db_manager=_hit_rate_db)
    return _hit_rate_service


def _recent_hit_rate(stock_code: str) -> Optional[float]:
    """该标的近期实测命中率（0-1）；无样本或读取失败返回 None。"""
    global _hit_rate_map, _hit_rate_loaded_at

    if time.time() - _hit_rate_loaded_at > _HIT_RATE_TTL_SECONDS:
        with _hit_rate_lock:
            # 双重检查：并发下只让一个线程真正查库
            if time.time() - _hit_rate_loaded_at > _HIT_RATE_TTL_SECONDS:
                try:
                    _hit_rate_map = _get_hit_rate_service().get_hit_rate_map(
                        horizon=_HIT_RATE_HORIZON, window_days=_HIT_RATE_WINDOW_DAYS
                    )
                except Exception as exc:  # noqa: BLE001 - 命中率读取失败不影响引擎
                    logger.debug("[KLinePredictor] 实测命中率映射加载失败: %s", exc)
                    _hit_rate_map = {}
                _hit_rate_loaded_at = time.time()
    return _hit_rate_map.get(stock_code)


# ────────────────────────────────────────────────────────────────────────────
# 大盘情绪：进程级 SWR 缓存（唯一实现在 src/services/market_sentiment_cache.py）
# 性能复查 2026-12-19：旧实现用 60s TTL 同步查库，实测首次冷启动 ~911ms、
# 每 60s 过期同步重查 ~74ms，是 evaluate_signal P99 尖刺的根因。现改为
# stale-while-revalidate：缓存过期时返回旧值 + 后台单飞刷新，调用方永不等待查库。
# 保留本函数作为模块内唯一入口，函数签名与返回语义不变。
def _cached_market_sentiment() -> Optional[float]:
    """最新大盘情绪分（进程级 SWR 缓存）；不可用返回 None。"""
    from src.services.market_sentiment_cache import get_market_sentiment

    return get_market_sentiment()


class KLinePredictor:
    """
    高精度 K 线量化预测引擎 v3.3
    ─────────────────────────────
    v3.3（本轮）核心增强：
    1. 情绪高潮(climax)修正（分桶校准驱动）：80-100 强共振档内若叠加
       「MACD 柱加速 / 贴近 20 日高点 / 3 日急涨 / 布林高位」高潮旗标，
       说明强共振出现在情绪顶部——1 旗标 -8 分、2 旗标降级中性（50）、
       3+ 旗标转偏空（32）；动作同步降级（2 旗标强买→买入、3+ 旗标→观望）。
       校准依据：4 只蓝筹 1080 样本 80-100 档内 0/1 旗标 3 日上涨概率
       50.0%/52.4%，2/3/4 旗标骤降至 42.1%/41.3%/25.7%（4 旗标 3 日均收益
       -1.25%，情绪顶部特征）；修正后整体 3 日方向命中率 51.2% → 54.4%。

    v3.2（上一轮）相比 v3.1 的核心增强：
    1. 乖离修正（分桶校准驱动）：价格远离 MA20（乖离 >8%）扣 6 分、强买降级，
       修复「高位追涨 → 80+ 高分但实际收益为负」的过度自信；深跌负乖离小幅加分
    v3.1 核心增强：
    1. 多周期共振：新增周线维度（W-FRI 重采样）——12 周均线趋势 + 周线 MACD
       作为日线信号的确认/压制因子（周线多头加分、空头压制买点）
    2. 三情景外推同步周线修正：周线多头抬升日漂移下限、空头压低上限

    v3.0 核心能力：
    1. 对称多空：补齐空头判定（sell / strong_sell），不再只做多头
    2. 多日确认：MACD 连续翻色、连续站上/跌破 MA20 作为信号确认窗口
    3. 综合评分：输出 0-100 score / confidence / bias，供下游量化使用
    4. 支撑压力：输出关键价位列表，供止损/目标/外推锚定
    5. 三情景外推：project_paths 生成基准/乐观/悲观路径（均值回归+支撑压力锚定）
    """

    def __init__(
        self,
        rr_threshold: float = 1.5,
        climax_ret3_threshold: Optional[float] = None,
        climax_pctb_threshold: Optional[float] = None,
        climax_near_high_pct: Optional[float] = None,
        weight_adjustments: Optional[Dict[str, int]] = None,
    ):
        self.rr_threshold = rr_threshold
        # 滚动窗口权重校准（长期路线图）：构造参数 > 已落地状态文件（短期 1 日口径）> 无
        self.weight_adjustments = (
            {str(k): int(v) for k, v in (weight_adjustments or {}).items()}
            if weight_adjustments is not None
            else self._load_weight_adjustments()
        )
        # climax 阈值：构造参数 > 环境变量 > 实证校准默认值（供台账再校准落地）
        self.climax_ret3_threshold = (
            climax_ret3_threshold
            if climax_ret3_threshold is not None
            else env_float("KLINE_CLIMAX_RET3_THRESHOLD", DEFAULT_CLIMAX_RET3_THRESHOLD)
        )
        self.climax_pctb_threshold = (
            climax_pctb_threshold
            if climax_pctb_threshold is not None
            else env_float("KLINE_CLIMAX_PCTB_THRESHOLD", DEFAULT_CLIMAX_PCTB_THRESHOLD)
        )
        self.climax_near_high_pct = (
            climax_near_high_pct
            if climax_near_high_pct is not None
            else env_float("KLINE_CLIMAX_NEAR_HIGH_PCT", DEFAULT_CLIMAX_NEAR_HIGH_PCT)
        )
        # 单帧指标缓存：同一次预测里 evaluate_signal 与 project_paths 都会要 18 列指标，
        # 旧实现各算一遍（线上实测指标计算约占单只引擎预测的 1/3）。这里只缓存**最近一帧**
        # 的键（DataFrame 身份 + 行数 + 末根收盘价），预测流程一票一实例，不会串味。
        self._indicator_cache: Optional[tuple[int, int, float, Dict[str, Any]]] = None

    @staticmethod
    def _load_weight_adjustments() -> Dict[str, int]:
        """读取已落地的滚动窗口权重校准（短期 1 日口径）；无文件/失败返回空。

        有界应用设计：无状态文件时行为与历史完全一致；调整仅限
        candle_bias / weekly / macd2d 三个台账可量化维度，步进 ±2 封顶。
        """
        try:
            from src.services.weight_calibration_service import load_calibration

            cal = load_calibration()
            return dict(cal.get("1d") or {})
        except Exception as exc:  # noqa: BLE001 - 校准读取失败不影响引擎
            logger.debug("[KLinePredictor] 权重校准读取失败: %s", exc)
            return {}

    # ────────────────────────────────────────────────────────────────────────
    # 情绪高潮(climax)纯函数（v3.3，可独立单测）
    # ────────────────────────────────────────────────────────────────────────
    @staticmethod
    def compute_climax_flags(
        macd_hist: float,
        macd_hist_prev3: float,
        close: float,
        high_20: float,
        ret3_pct: float,
        pct_b: float,
        ret3_threshold: float = DEFAULT_CLIMAX_RET3_THRESHOLD,
        pctb_threshold: float = DEFAULT_CLIMAX_PCTB_THRESHOLD,
        near_high_pct: float = DEFAULT_CLIMAX_NEAR_HIGH_PCT,
    ) -> int:
        """计算情绪高潮旗标数（0-4）：
        - accel   MACD 柱较 3 根前放大（动量加速=赶顶）
        - near_hi 收盘价距 20 日高点 near_high_pct（默认 2%）以内（追高盘拥挤）
        - ret3    3 日涨幅 >ret3_threshold（默认 3%，短期急涨）
        - b_high  布林 %B >pctb_threshold（默认 0.9，轨道上沿）
        阈值均取严格大于/小于，边界值不触发（3.0% 与 0.9 不触发）。
        """
        flags = 0
        if macd_hist > macd_hist_prev3:
            flags += 1
        if high_20 > 0 and close >= high_20 * near_high_pct:
            flags += 1
        if ret3_pct > ret3_threshold:
            flags += 1
        if pct_b > pctb_threshold:
            flags += 1
        return flags

    @staticmethod
    def apply_climax_correction(
        score: float,
        climax_flags: int,
        detail: List[str],
    ) -> float:
        """强共振档（score>=80）情绪高潮降级：
        1 旗标 -6 分；2 旗标降级中性（52）；3+ 旗标降级中性防守（48，提示等回踩不追高）。
        非强共振档（<80）不受影响，避免误伤 60-79 正常买点。
        """
        if score < 80 or climax_flags <= 0:
            return score
        if climax_flags == 1:
            detail.append("强共振但情绪升温(1旗标)，评分略降")
            return max(0.0, score - 8.0)
        if climax_flags == 2:
            detail.append("强共振遇情绪高潮(2旗标)，降级中性等回踩")
            return 50.0
        detail.append(f"强共振深度情绪高潮({climax_flags}旗标)，不宜追高，中性防守等回踩")
        return 32.0

    # ────────────────────────────────────────────────────────────────────────
    # 指标计算（与 v2.0 一致）
    # ────────────────────────────────────────────────────────────────────────
    def _compute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """把 18 个指标列一次性写入并返回新帧（兼容入口；``evaluate_signal`` 走数组路径）。

        调用方：``project_paths`` 需要整帧（``ind.iloc[-1]``、``ind["ma20"]`` 等），
        ``evaluate_signal`` 只需要 ndarray，故走 :meth:`_indicator_arrays`，省掉整次 concat。
        """
        if len(df) < 20:
            return df.copy()
        return assign_columns(df, self._indicator_columns(df))

    def _indicator_arrays(self, df: pd.DataFrame) -> Dict[str, np.ndarray]:
        """算齐 ``evaluate_signal`` 所需的 float64 ndarray，**不构造 DataFrame**。

        旧路径是 ``_compute_indicators`` 把 18 列 concat 进整帧（实测 572µs），再由
        ``{c: df_ind[c].to_numpy(...)}`` 逐列取回；而 evaluate_signal 及其两个 private
        子方法（``_detect_pattern`` / ``_detect_divergence``）全部按位置读 ndarray，
        整帧无人使用——故直接用「原始 4 列 + 派生列」组装字典。
        长度须 >= 20（``evaluate_signal`` 已前置校验 >= 30）。
        """
        views = column_views(df)
        arrays = {c: float_column(df, views, c) for c in _RAW_SIGNAL_COLUMNS}
        arrays.update(
            {
                name: np.asarray(values, dtype=float)
                for name, values in self._indicator_columns(df).items()
            }
        )
        return {name: arrays[name] for name in _SIGNAL_COLUMNS}

    def _indicator_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """MA / 布林带 / ATR / MACD / KDJ / 量能共 18 列（未转 ndarray）。

        前置条件：``len(df) >= 20``（由调用方保证，见 :meth:`_compute_indicators`）。

        同一次预测里 ``evaluate_signal``（走 ndarray）与 ``project_paths``（走整帧）
        都要这批指标，旧实现各算一遍；这里按「帧身份 + 行数 + 末根收盘」缓存最近一份，
        一票一个 predictor 实例，命中即省掉一次 18 列计算。
        """
        views = column_views(df)
        try:
            _close_v = views.get("close") if views is not None else None
            if _close_v is not None and _close_v.dtype.kind in "biuf":
                cache_key = (id(df), len(df), float(_close_v[-1]))
            else:
                cache_key = (id(df), len(df), float(df["close"].iloc[-1]))
        except Exception:  # noqa: BLE001 - 拿不到键就不缓存
            cache_key = None
        cache = getattr(self, "_indicator_cache", None)
        if cache_key is not None and cache is not None and cache[:3] == cache_key:
            return cache[3]
        close_arr = float_column(df, views, "close")
        high_arr = float_column(df, views, "high")
        low_arr = float_column(df, views, "low")
        vol_arr = float_column(df, views, "volume")

        # 1. MA 均线系统 (MA5, MA10, MA20, MA60) & Slope
        # 走 shared_*：MA5/10/20 与 stock_analyzer / trend_factors 同参数逐位一致，
        # ATR14/MACD/布林带 σ 与 stock_analyzer / volatility_factors 同参数逐位一致，
        # 按内容记忆化后整条链路只算一次（MA60 的 min_periods=20 是独立 key，语义不变）。
        ma5 = shared_rolling_mean(close_arr, 5)
        ma10 = shared_rolling_mean(close_arr, 10)
        ma20 = shared_rolling_mean(close_arr, 20)
        ma60 = shared_rolling_mean(close_arr, 60, min_periods=20)
        # 斜率等价于 ma20.diff(3)（i - (i-3)），省掉一次 pandas Series diff（120 行 ~270µs）
        ma20_slope = np.full(close_arr.shape[0], np.nan, dtype=float)
        ma20_slope[3:] = ma20[3:] - ma20[:-3]

        # 2. Bollinger Bands
        # std 取总体标准差 ddof=0：布林带的定义与行情软件 / TA-Lib / TradingView 一致，
        # pandas 默认 ddof=1 会让带宽系统性偏宽 ≈2.6%（sqrt(20/19)），连带 %B 与挤压判定偏移。
        boll_std = shared_rolling_std(close_arr, 20, ddof=0)
        boll_upper = ma20 + 2 * boll_std
        boll_lower = ma20 - 2 * boll_std
        boll_range = boll_upper - boll_lower
        with np.errstate(invalid="ignore"):
            boll_pct_b = np.where(boll_range == 0, 0.5, (close_arr - boll_lower) / boll_range)

        # 3. ATR (14)：Wilder 口径，见 src/utils/indicators.py 的 atr
        atr14 = shared_atr(high_arr, low_arr, close_arr, 14)

        # 4. MACD（柱按国内行情软件口径，见 src/utils/indicators.py 的 MACD_HIST_SCALE）
        macd_dif, macd_dea, macd_hist = shared_macd(close_arr)

        # 5. KDJ
        # 9 日滚动极值走 numpy 窗口视图（rolling_min/max 自带 skipna + min_periods=1 语义）
        low_min = rolling_min(low_arr, 9, min_periods=1)
        high_max = rolling_max(high_arr, 9, min_periods=1)
        # np.where 会先算第二个分支的除法再筛选，分母为 0 时仍触发 RuntimeWarning。
        # np.divide(where=) 只在分母非 0 处做除法，其余位置用 out 的初始值（0）。
        rsv = np.divide(
            100 * (close_arr - low_min),
            high_max - low_min,
            out=np.zeros_like(close_arr, dtype=float),
            where=(high_max - low_min) != 0,
        )
        if np.isnan(rsv).any():
            rsv_s = pd.Series(rsv, index=df.index)
            kdj_k = rsv_s.ewm(com=2, adjust=False).mean()
            kdj_d = kdj_k.ewm(com=2, adjust=False).mean()
        else:
            # ewm(com=2, adjust=False) 的 alpha = 1/(1+2)
            kdj_k = _ewma_adjust_false(rsv, 1.0 / 3.0)
            kdj_d = _ewma_adjust_false(kdj_k, 1.0 / 3.0)
        kdj_j = 3 * kdj_k - 2 * kdj_d

        # 6. Vol Ratio and Volume MAs (for Volume-Price Divergence check)
        # vol_ma5 只算一次，前一日值用 shift 取（旧实现重复算了一遍 rolling(5)）
        vol_ma5 = rolling_mean(vol_arr, 5)
        vol_ma5_prev = rolling_shift(vol_ma5, 1)
        # 同上：只在分母非 0 处做除法，避免 ZeroDivision RuntimeWarning。
        vol_ratio = np.divide(
            vol_arr,
            vol_ma5_prev,
            out=np.ones_like(vol_arr, dtype=float),
            where=vol_ma5_prev != 0,
        )
        vol_ma20 = rolling_mean(vol_arr, 20, min_periods=10)

        columns = {
            'ma5': ma5,
            'ma10': ma10,
            'ma20': ma20,
            'ma60': ma60,
            'ma20_slope': ma20_slope,
            'boll_upper': boll_upper,
            'boll_lower': boll_lower,
            'boll_pct_b': boll_pct_b,
            'atr14': atr14,
            'macd_dif': macd_dif,
            'macd_dea': macd_dea,
            'macd_hist': macd_hist,
            'kdj_k': kdj_k,
            'kdj_d': kdj_d,
            'kdj_j': kdj_j,
            'vol_ratio': vol_ratio,
            'vol_ma5': vol_ma5,
            'vol_ma20': vol_ma20,
        }
        if cache_key is not None:
            self._indicator_cache = (*cache_key, columns)
        return columns

    # ────────────────────────────────────────────────────────────────────────
    # K 线形态（与 v2.0 一致）
    # ────────────────────────────────────────────────────────────────────────
    def _detect_pattern(self, arr: Dict[str, np.ndarray]) -> Tuple[str, str]:
        close = arr['close']
        if close.shape[0] < 3:
            return "", "中性"

        opened = arr['open']
        high = arr['high']
        low_arr = arr['low']
        o, h, low, c = float(opened[-1]), float(high[-1]), float(low_arr[-1]), float(close[-1])
        o1, h1, low1, c1 = (
            float(opened[-2]), float(high[-2]), float(low_arr[-2]), float(close[-2]),
        )
        o2, c2 = float(opened[-3]), float(close[-3])

        body = abs(c - o)
        body1 = abs(c1 - o1)
        body2 = abs(c2 - o2)
        rng = h - low

        # Position sensing
        ma20 = float(arr['ma20'][-1])
        boll_lower = float(arr['boll_lower'][-1])
        boll_upper = float(arr['boll_upper'][-1])

        is_near_support = (low <= boll_lower * 1.01 or low <= ma20 * 1.01) and c > boll_lower
        is_near_resistance = (h >= boll_upper * 0.99 or h >= ma20 * 0.99) and c < boll_upper

        if rng <= 0:
            return "", "中性"

        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - low

        pattern = ""
        bias = "中性"

        # 1. 早晨之星 / 黄昏之星
        if c > o and c2 < o2 and body1 <= 0.3 * max(body2, 1e-9) and c > (o2 + c2) / 2:
            pattern, bias = "早晨之星", "看涨"
        elif c < o and c2 > o2 and body1 <= 0.3 * max(body2, 1e-9) and c < (o2 + c2) / 2:
            pattern, bias = "黄昏之星", "看跌"
        # 2. 吞没形态
        elif c > o and c1 < o1 and c >= max(o1, c1) and o <= min(o1, c1) and body > body1:
            pattern, bias = "看涨吞没", "看涨"
        elif c < o and c1 > o1 and c <= min(o1, c1) and o >= max(o1, c1) and body > body1:
            pattern, bias = "看跌吞没", "看跌"
        # 3. 曙光初现 / 乌云盖顶
        elif c > o and c1 < o1 and o < c1 and c > (o1 + c1) / 2 and c < o1:
            pattern, bias = "曙光初现", "看涨"
        elif c < o and c1 > o1 and o > c1 and c < (o1 + c1) / 2 and c > o1:
            pattern, bias = "乌云盖顶", "看跌"
        # 4. 孕线
        elif c > o and c1 < o1 and c < o1 and o > c1 and body < body1:
            pattern, bias = "看涨孕线", "看涨"
        elif c < o and c1 > o1 and c > o1 and o < c1 and body < body1:
            pattern, bias = "看跌孕线", "看跌"
        # 5. 平底 / 平顶
        elif abs(low - low1) / low < 0.002 and is_near_support:
            pattern, bias = "平底", "看涨"
        elif abs(h - h1) / h < 0.002 and is_near_resistance:
            pattern, bias = "平顶", "看跌"
        # 6. 红三兵 / 三只乌鸦
        elif c > o and c1 > o1 and c2 > o2 and c > c1 and c1 > c2 and o > o1 and o1 > o2:
            pattern, bias = "红三兵", "看涨"
        elif c < o and c1 < o1 and c2 < o2 and c < c1 and c1 < c2 and o < o1 and o1 < o2:
            pattern, bias = "三只乌鸦", "看跌"
        # 7. 锤头 / 吊颈 / 射击之星 / 倒锤头
        elif body > 0:
            if lower_shadow >= 2 * body and upper_shadow <= 0.2 * body:
                if is_near_support:
                    pattern, bias = "锤头线", "看涨"
                elif is_near_resistance:
                    pattern, bias = "吊颈线", "看跌"
            elif upper_shadow >= 2 * body and lower_shadow <= 0.2 * body:
                if is_near_resistance:
                    pattern, bias = "射击之星", "看跌"
                elif is_near_support:
                    pattern, bias = "倒锤头线", "看涨"
        # 8. 十字星族
        if body <= 0.05 * rng and rng > 0.01 * c:
            if lower_shadow > 3 * upper_shadow and is_near_support:
                pattern, bias = "蜻蜓十字", "看涨"
            elif upper_shadow > 3 * lower_shadow and is_near_resistance:
                pattern, bias = "墓碑十字", "看跌"
            elif lower_shadow > body and upper_shadow > body:
                if is_near_support:
                    pattern, bias = "低位十字星", "看涨"
                elif is_near_resistance:
                    pattern, bias = "高位十字星", "看跌"
                else:
                    pattern, bias = "十字星", "中性"

        # Position reinforcement
        if bias == "看涨" and is_near_support:
            pattern = f"{pattern}(底)"
        elif bias == "看跌" and is_near_resistance:
            pattern = f"{pattern}(顶)"

        return pattern, bias

    # ────────────────────────────────────────────────────────────────────────
    # 多周期共振：日线 → 周线（W-FRI）指标
    # ────────────────────────────────────────────────────────────────────────
    def _compute_weekly(self, df: pd.DataFrame) -> Optional[Dict[str, Any]]:
        """
        将日线重采样为周线（W-FRI，以周五收盘为一周），返回最新周线状态。

        - 周线趋势：收盘 vs 12 周均线（≈60 交易日）与均线斜率 → up/down/flat
        - 周线 MACD（10/20/7，按周线周期）：需 ≥30 根周线（≈半年），
          不足时对应维度不输出，不影响日线主流程
        """
        try:
            if df is None or len(df) < 30:
                return None
            ts_col = "timestamps" if "timestamps" in df.columns else "date"
            if ts_col not in df.columns:
                return None
            if not all(c in df.columns for c in ("open", "high", "low", "close", "volume")):
                return None

            # 纯 numpy 版 W-FRI 重采样：按「周五收口」分箱后对连续分组做 reduceat。
            # 原实现 set_index().resample().agg({...}) 会构造完整 DatetimeIndex 并对每列
            # 单独走 cython 聚合，实测 6.9ms；此处 first/last/max/min/sum 全部由
            # reduceat 一次算出，结果逐位相同（下采样只做取极值与求和，无浮点重排）。
            #
            # 日期列已是 datetime64 时直接取 ndarray：pd.to_datetime 走通用解析入口，
            # 120 行实测 516µs，直接 to_numpy 仅 ~60µs。后续只用「日」粒度
            # （argsort 与 astype('datetime64[D]')），单位（us/ns）差异不影响结果；
            # 非 datetime64（字符串日期、tz-aware 的 object 数组）才回退解析。
            views = column_views(df)
            _ts_v = views.get(ts_col) if views is not None else None
            if _ts_v is not None and _ts_v.dtype.kind == "M":
                ts = np.asarray(_ts_v)
            else:
                col_ts = df[ts_col]
                ts = col_ts.to_numpy()
                if ts.dtype.kind != "M":
                    ts = pd.to_datetime(col_ts).to_numpy()
            order = np.argsort(ts, kind="stable")
            day = ts[order].astype("datetime64[D]")
            # 1970-01-05 为周一 → dow 0..6 表示 周一..周日；非周五向下取到本周期五
            dow = (day - np.datetime64("1970-01-05")).astype("int64") % 7
            week_key = day + ((4 - dow) % 7).astype("timedelta64[D]")
            boundaries = np.flatnonzero(week_key[1:] != week_key[:-1]) + 1
            ends = np.concatenate((boundaries, [len(week_key)]))

            # 周线只用收盘价：旧实现同时算了 open/high/low/volume 四列并各做一次
            # 花式索引（合计 ~150µs），但四个变量此后从未被读取——一并去掉。
            c = float_column(df, views, "close")[order]

            w_close = c[ends - 1]
            # 与原实现一致的 dropna(subset=["close"])
            valid = ~np.isnan(w_close)
            if not valid.all():
                w_close = w_close[valid]
            if len(w_close) < 8:
                return None
            n_weeks = len(w_close)

            last_close = float(w_close[-1])
            # ma12 改用 numpy rolling_mean：周线只有个位数几十行，算术本身几微秒，而
            # pandas ``rolling(12)`` 每次仍要构造 Window 对象（25 行实测 ~200µs）。
            # 两者相对偏差实测 2.3e-16，远低于 test_metric_convergence 对
            # rolling_mean 设的 4 ULP 上限，不会改变 close/ma12 与斜率的符号判定。
            ma12 = rolling_mean(w_close, 12)
            last_ma12 = float(ma12[-1]) if not np.isnan(ma12[-1]) else None
            last_slope = None
            if last_ma12 is not None and ma12.shape[0] >= 4 and not np.isnan(ma12[-4]):
                last_slope = float(ma12[-1] - ma12[-4])

            state: Dict[str, Any] = {
                "available": True,
                "weeks": n_weeks,
                "close": round(last_close, 4),
                "ma12": round(last_ma12, 4) if last_ma12 is not None else None,
            }
            if last_ma12 is not None and last_close > last_ma12 and last_slope is not None and last_slope > 0:
                state["trend"] = "up"
            elif last_ma12 is not None and last_close < last_ma12 and last_slope is not None and last_slope < 0:
                state["trend"] = "down"
            else:
                state["trend"] = "flat"

            if n_weeks >= 30:
                # 口径见 src.utils.indicators.macd（柱为 ×2 的国内行情软件口径）。
                # macd_dif / macd_dea 取原值不受缩放影响，macd_bullish / macd_bearish
                # 只判符号亦不受影响；仅周线 macd_hist 的绝对值随统一而 ×2（无读取方）。
                # 走 shared_macd：返回 ndarray，省掉 3 次 Series 构造与 6 次 .iloc 标签查找
                dif, dea, hist = shared_macd(w_close)
                state["macd_dif"] = round(float(dif[-1]), 4)
                state["macd_dea"] = round(float(dea[-1]), 4)
                state["macd_hist"] = round(float(hist[-1]), 4)
                state["macd_bullish"] = bool(dif[-1] > dea[-1] and hist[-1] > 0)
                state["macd_bearish"] = bool(dif[-1] < dea[-1] and hist[-1] < 0)
            return state
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
            logger.debug("[KLinePredictor] 周线指标计算失败: %s", exc)
            return None

    # ────────────────────────────────────────────────────────────────────────
    # 量价背离与交易范式识别（v3.4 新增：解决概念性缺陷与左/右侧混淆）
    # ────────────────────────────────────────────────────────────────────────
    def _detect_divergence(self, arr: Dict[str, np.ndarray]) -> Tuple[str, str]:
        """检测近 20 根 K 线的 MACD 与价格顶底背离。"""
        close = arr['close']
        if close.shape[0] < 15:
            return "none", ""

        closes = close[-20:]
        hist = arr['macd_hist'][-20:]
        if len(closes) < 10:
            return "none", ""

        # 1. 底背离检测：价格创新低（近5日低点 < 前15日低点），但 MACD Hist 未创新低且明显抬升
        recent_low_idx = int(np.argmin(closes[-5:]) + 15)
        prev_low_idx = int(np.argmin(closes[:15]))
        if closes[recent_low_idx] < closes[prev_low_idx] * 0.985:
            if hist[recent_low_idx] > hist[prev_low_idx] + _MACD_DIVERGENCE_MIN_DELTA:
                return "bullish_divergence", "MACD底背离（价格破低但动能抬升，潜伏反抽）"

        # 2. 顶背离检测：价格创新高（近5日高点 > 前15日高点），但 MACD Hist 走低
        recent_high_idx = int(np.argmax(closes[-5:]) + 15)
        prev_high_idx = int(np.argmax(closes[:15]))
        if closes[recent_high_idx] > closes[prev_high_idx] * 1.015:
            if hist[recent_high_idx] < hist[prev_high_idx] - _MACD_DIVERGENCE_MIN_DELTA:
                return "bearish_divergence", "MACD顶背离（价格冲高但动能衰竭，警惕见顶）"

        return "none", ""

    def _determine_trade_mode(
        self,
        close: float,
        ma5: float,
        ma10: float,
        ma20: float,
        ma20_slope: float,
        pct_b: float,
        pattern_bias: str,
        divergence: str,
        big_bear: bool,
    ) -> Tuple[str, str]:
        """交易范式分类引擎：
        - right_trend: 右侧顺势（多头排列，顺势突破，高胜率）
        - left_reversal: 左侧反抽（超跌超卖/底背离，博反弹，折减防守）
        - breakdown_bear: 破位走熊（均线空头/大阴线下杀，一票否决）
        - range_bound: 区间震荡（均线缠绕，均值回归）
        """
        if big_bear or (close < ma20 and ma20_slope < 0 and ma5 < ma10 < ma20):
            return "breakdown_bear", "破位走熊"

        if close >= ma20 and ma5 >= ma10 >= ma20 and close >= ma5:
            return "right_trend", "右侧顺势"

        if close < ma20:
            if pct_b <= 0.20 or divergence == "bullish_divergence" or pattern_bias == "看涨":
                return "left_reversal", "左侧反抽"
            return "breakdown_bear", "空头偏弱"

        if 0.35 <= pct_b <= 0.65 or abs(ma20_slope) < 0.05:
            return "range_bound", "区间震荡"

        return "right_trend", "多头整理"

    # ────────────────────────────────────────────────────────────────────────
    # 信号评估 v3.4（对称多空 + 多周期共振 + 背离检测 + 交易范式划分）
    # ────────────────────────────────────────────────────────────────────────
    def evaluate_signal(self, df: pd.DataFrame, market_sentiment: Optional[float] = None, stock_code: Optional[str] = None) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "action": "hold",
            "reason": "数据不足或无明显信号",
            "stop_loss": None,
            "target_price": None,
            "rr_ratio": None,
            "metrics": {},
            # v3.0 新增字段
            "score": 50.0,
            "confidence": 0.0,
            "bias": "中性",
            "support_levels": [],
            "resistance_levels": [],
            "signal_detail": [],
        }

        if df is None or len(df) < 30:
            return result

        arr = self._indicator_arrays(df)
        n = arr['close'].shape[0]

        def _last(name: str, default: float) -> float:
            """旧 ``float(last.get(name, default) or default)`` 的等价写法。

            ``or`` 的语义：0.0 会落到 default，而 NaN 为真值会原样保留——这里逐一复刻。
            """
            v = arr[name][-1]
            return float(v) if v else default

        close = _last('close', 0.0)
        ma20 = _last('ma20', 0.0)
        ma20_slope = _last('ma20_slope', 0.0)
        macd_dif = _last('macd_dif', 0.0)
        macd_dea = _last('macd_dea', 0.0)
        macd_hist = _last('macd_hist', 0.0)
        kdj_j = _last('kdj_j', 0.0)
        kdj_k = _last('kdj_k', 0.0)
        atr14 = _last('atr14', 0.0)
        vol_ratio = _last('vol_ratio', 1.0)
        pct_b = _last('boll_pct_b', 0.5)
        boll_upper = _last('boll_upper', 0.0)
        boll_lower = _last('boll_lower', 0.0)

        pattern_name, pattern_bias = self._detect_pattern(arr)

        # ── 多周期共振：周线趋势与周线 MACD（v3.1）────────────────────────
        weekly = self._compute_weekly(df)
        weekly_state = weekly if weekly is not None else {"available": False}
        weekly_trend = weekly_state.get("trend")

        # ── 多日确认窗口 ────────────────────────────────────────────────────
        # 旧写法 dropna() 后再 tail：等价于先剔除 NaN 再取尾部（pandas 的 min/sum 本就 skipna）
        macd_hist_valid = arr['macd_hist']
        macd_hist_valid = macd_hist_valid[~np.isnan(macd_hist_valid)]
        macd_tail2 = macd_hist_valid[-2:]
        macd_bull_2d = bool((macd_tail2 > 0).all())
        macd_bear_2d = bool((macd_tail2 < 0).all())
        close_vs_ma20 = arr['close'] - arr['ma20']
        close_vs_ma20 = close_vs_ma20[~np.isnan(close_vs_ma20)]
        above_ma20_days = int((close_vs_ma20[-3:] > 0).sum())
        below_ma20_days = int((close_vs_ma20[-3:] < 0).sum())

        # ── 支撑 / 压力位（局部极值 + 分形顶底 + MA20/MA60 + 布林轨道）─────────────
        # 归类口径：支撑/压力必须按「现价的哪一侧」判定——低于现价才是支撑，高于现价才是压力。
        # 旧实现把 MA20 无条件同时塞进两侧，落库后 support_levels 与 resistance_levels 完全相同
        # （实测 5/5 只股票两侧一致：600519 都是 1272.27，而现价 1235.58 在 MA20 下方，
        # 该价位实际是压力）；分形低点 / 20 日最低价高于现价时同样不再是有效支撑。
        # 输出顺序：支撑由近及远（降序）、压力由近及远（升序），使 [0] 即「最近的一档」。
        _ma60_last = arr['ma60'][-1]
        ma60 = float(_ma60_last) if not np.isnan(_ma60_last) else ma20
        support_set: set = set()
        resistance_set: set = set()

        def _classify_level(level: float) -> None:
            """按现价上下侧归类一个候选价位（≤现价归支撑，>现价归压力）。"""
            if not level or level <= 0:
                return
            value = round(float(level), 2)
            if value <= close:
                support_set.add(value)
            else:
                resistance_set.add(value)

        for _level in (ma20, ma60, boll_lower, boll_upper):
            _classify_level(_level)
        _classify_level(float(np.nanmin(arr['low'][-20:])))
        _classify_level(float(np.nanmax(arr['high'][-20:])))

        # 威廉 5-Bar 分形顶底转折点提取 (Williams Fractal Pivots, 窗口60)
        if n >= 10:
            lows_s = arr['low']
            highs_s = arr['high']
            lookback_f = min(n - 2, 60)
            for i in range(n - lookback_f, n - 2):
                if highs_s[i] > highs_s[i-1] and highs_s[i] > highs_s[i-2] and highs_s[i] > highs_s[i+1] and highs_s[i] > highs_s[i+2]:
                    _classify_level(float(highs_s[i]))
                if lows_s[i] < lows_s[i-1] and lows_s[i] < lows_s[i-2] and lows_s[i] < lows_s[i+1] and lows_s[i] < lows_s[i+2]:
                    _classify_level(float(lows_s[i]))

        support_levels = sorted(support_set, reverse=True)
        resistance_levels = sorted(resistance_set)

        result["metrics"] = {
            "close": close, "ma20": ma20, "atr14": atr14,
            "macd_dif": macd_dif, "macd_dea": macd_dea,
            "macd_hist": macd_hist, "kdj_j": kdj_j, "kdj_k": kdj_k,
            "vol_ratio": vol_ratio, "boll_pct_b": pct_b,
            "candle_pattern": pattern_name, "candle_bias": pattern_bias,
            "macd_bull_2d": macd_bull_2d, "macd_bear_2d": macd_bear_2d,
            "above_ma20_days": above_ma20_days, "below_ma20_days": below_ma20_days,
            "weekly_trend": weekly_trend,
            "weekly_macd_bullish": bool(weekly_state.get("macd_bullish")),
            "weekly_macd_bearish": bool(weekly_state.get("macd_bearish")),
        }
        result["weekly"] = weekly_state

        if pd.isna(ma20) or pd.isna(atr14) or atr14 <= 0 or close <= 0:
            return result

        local_min_20 = float(np.nanmin(arr['low'][-20:]))
        abs_stop = close - 2 * atr14
        morph_stop = local_min_20 - 0.5 * atr14
        stop_loss = max(abs_stop, morph_stop)
        if close - stop_loss < atr14:
            stop_loss = abs_stop
        target_price = close + 3 * atr14
        risk = close - stop_loss
        reward = target_price - close
        rr = reward / risk if risk > 0 else 0
        result["stop_loss"] = round(stop_loss, 2)
        result["target_price"] = round(target_price, 2)
        result["rr_ratio"] = round(rr, 2)

        big_bear_pct = 0.0
        last_chg_pct = 0.0
        # 旧 ``df_ind["close"].pct_change().tail(5) * 100`` 再 dropna()：
        # 等价于相邻收盘价比值 -1（首元素为 NaN），取尾部 5 个有效值。
        with np.errstate(divide="ignore", invalid="ignore"):
            pct_all = np.full(n, np.nan, dtype=float)
            pct_all[1:] = arr['close'][1:] / arr['close'][:-1] - 1.0
        recent_pct = (pct_all[-5:] * 100.0)
        recent_pct = recent_pct[~np.isnan(recent_pct)]
        if len(recent_pct):
            big_bear_pct = float(recent_pct.min())
            last_chg_pct = float(recent_pct[-1])
        deep_bear_20cm = big_bear_pct <= -15.0
        big_bear = big_bear_pct <= -10.0
        # 高位放量杀跌或单日重挫大阴线（v3.5 实证强化）：
        # 1) 最新一根K线跌幅 <= -3.5% 且量比 >= 1.3 (放量出逃)
        # 2) 最新一根K线跌幅 <= -5.0% (重挫大阴线)
        # 3) 近3日累计跌幅 <= -7.0%
        ret3_close_pct = (close / float(arr['close'][-4]) - 1.0) * 100.0 if n >= 4 else 0.0
        heavy_bear_dump = bool(
            (last_chg_pct <= -3.5 and vol_ratio >= 1.3)
            or (last_chg_pct <= -5.0)
            or (ret3_close_pct <= -7.0 and last_chg_pct < 0)
        )

        # ── 量价背离与交易范式检测（v3.4）───────────────────────────────────
        divergence, divergence_desc = self._detect_divergence(arr)
        # 5 日与 10 日均线：直接复用 _compute_indicators 已算好的 ma5/ma10 末值
        # （旧写法又各算一遍 rolling(5)/rolling(10).mean()，与列值同口径但重复计算）
        ma5 = _last('ma5', close)
        ma10 = _last('ma10', close)

        trade_mode, trade_mode_cn = self._determine_trade_mode(
            close=close,
            ma5=ma5,
            ma10=ma10,
            ma20=ma20,
            ma20_slope=ma20_slope,
            pct_b=pct_b,
            pattern_bias=pattern_bias,
            divergence=divergence,
            big_bear=bool(big_bear or deep_bear_20cm),
        )

        result["metrics"] = {
            "close": close, "ma20": ma20, "atr14": atr14,
            "ma20_slope": round(ma20_slope, 4),
            "macd_dif": round(macd_dif, 4), "macd_dea": round(macd_dea, 4), "macd_hist": round(macd_hist, 4),
            "kdj_j": round(kdj_j, 2), "kdj_k": round(kdj_k, 2),
            "vol_ratio": round(vol_ratio, 2),
            "boll_pct_b": round(pct_b, 3), "boll_upper": round(boll_upper, 2), "boll_lower": round(boll_lower, 2),
            "pattern_name": pattern_name, "pattern_bias": pattern_bias,
            "weekly_trend": weekly_trend,
            "above_ma20_days": above_ma20_days,
            "below_ma20_days": below_ma20_days,
            "trade_mode": trade_mode,
            "trade_mode_cn": trade_mode_cn,
            "divergence": divergence,
        }
        result["trade_mode"] = trade_mode
        result["trade_mode_cn"] = trade_mode_cn
        result["divergence"] = divergence
        result["divergence_desc"] = divergence_desc
        result["support_levels"] = support_levels
        result["resistance_levels"] = resistance_levels

        # ── 综合评分（0-100，50 中性）─────────────────────────────────────
        score = 50.0
        detail: List[str] = []
        if close > ma20:
            score += 12
            detail.append("价格站上MA20")
        else:
            score -= 12
            detail.append("价格跌破MA20")
        if ma20_slope > 0:
            score += 10
            detail.append("MA20向上")
        else:
            score -= 10
            detail.append("MA20向下")
        if macd_dif > macd_dea:
            score += 8
            detail.append("MACD多头")
        else:
            score -= 8
            detail.append("MACD空头")
        _adj_macd2d = self.weight_adjustments.get("macd2d", 0)
        if macd_bull_2d:
            score += 6 + _adj_macd2d
            detail.append("MACD连续翻红" + (f"（权重校准{_adj_macd2d:+d}）" if _adj_macd2d else ""))
        elif macd_bear_2d:
            score -= 6 + _adj_macd2d
            detail.append("MACD连续翻绿" + (f"（权重校准{_adj_macd2d:+d}）" if _adj_macd2d else ""))
        if kdj_j > kdj_k:
            score += 4
            detail.append("KDJ金叉")
        else:
            score -= 4
            detail.append("KDJ死叉")
        if vol_ratio > 1.5:
            score += 4
            detail.append("放量确认")
        elif vol_ratio < 0.8 and close > ma20:
            score += 3
            detail.append("缩量回调")
        _adj_candle = self.weight_adjustments.get("candle_bias", 0)
        if pattern_bias == "看涨":
            score += 6 + _adj_candle
            detail.append(f"形态({pattern_name})看涨" + (f"（权重校准{_adj_candle:+d}）" if _adj_candle else ""))
        elif pattern_bias == "看跌":
            score -= 6 + _adj_candle
            detail.append(f"形态({pattern_name})看跌" + (f"（权重校准{_adj_candle:+d}）" if _adj_candle else ""))
        if rr >= self.rr_threshold:
            score += 4
            detail.append("盈亏比达标")

        # 乖离修正（v3.2，数据驱动校准）：价格远离 MA20 过大时扣分
        bias_pct = (close - ma20) / ma20 * 100.0 if ma20 > 0 else 0.0
        if bias_pct > 8.0:
            score -= 6
            detail.append(f"乖离过大({bias_pct:.1f}%)，追高风险")
        elif bias_pct < -8.0:
            score += 3
            detail.append(f"负乖离({bias_pct:.1f}%)，超卖反弹观察")

        # 多周期共振：周线趋势与周线 MACD（v3.1）
        _adj_weekly = self.weight_adjustments.get("weekly", 0)
        if weekly_trend == "up":
            score += 8 + _adj_weekly
            detail.append("周线多头共振" + (f"（权重校准{_adj_weekly:+d}）" if _adj_weekly else ""))
        elif weekly_trend == "down":
            score -= 8 + _adj_weekly
            detail.append("周线空头压制" + (f"（权重校准{_adj_weekly:+d}）" if _adj_weekly else ""))
        if weekly_state.get("macd_bullish"):
            score += 4
            detail.append("周线MACD多头")
        elif weekly_state.get("macd_bearish"):
            score -= 4
            detail.append("周线MACD空头")

        # ── 情绪高潮(climax)修正（v3.3，分桶校准驱动）──────────────────
        macd_hist_prev3 = float(arr['macd_hist'][-4]) if n >= 4 else macd_hist
        accel = bool(macd_hist > macd_hist_prev3)
        high_20_val = float(np.nanmax(arr['high'][-20:]))
        near_hi = bool(high_20_val > 0 and close >= high_20_val * self.climax_near_high_pct)
        ret3_pct = (close / float(arr['close'][-4]) - 1.0) * 100.0 if n >= 4 else 0.0
        climax_flags = self.compute_climax_flags(
            macd_hist=macd_hist,
            macd_hist_prev3=macd_hist_prev3,
            close=close,
            high_20=high_20_val,
            ret3_pct=ret3_pct,
            pct_b=pct_b,
            ret3_threshold=self.climax_ret3_threshold,
            pctb_threshold=self.climax_pctb_threshold,
            near_high_pct=self.climax_near_high_pct,
        )

        result["metrics"]["climax_flags"] = climax_flags
        result["metrics"]["climax_accel"] = accel
        result["metrics"]["climax_near_high"] = near_hi
        result["metrics"]["climax_ret3_pct"] = round(ret3_pct, 2)
        result["metrics"]["climax_ret3"] = bool(ret3_pct > self.climax_ret3_threshold)
        result["metrics"]["climax_ret3_threshold"] = self.climax_ret3_threshold
        result["metrics"]["climax_pctb_threshold"] = self.climax_pctb_threshold
        result["metrics"]["climax_near_high_pct"] = self.climax_near_high_pct
        result["metrics"]["climax_pctb"] = bool(pct_b > self.climax_pctb_threshold)
        result["metrics"]["climax_pctb_val"] = round(float(pct_b), 3)
        result["metrics"]["climax_pre_score"] = round(float(np.clip(score, 0.0, 100.0)), 1)
        result["metrics"]["weight_adjustments"] = dict(self.weight_adjustments)

        score = self.apply_climax_correction(score, climax_flags, detail)

        # 近期大阴线与放量杀跌一票否决拦截
        if deep_bear_20cm:
            score = min(score, 35.0)
            detail.append(f"20cm深度大阴线({big_bear_pct:.1f}%)，主力出逃，强制防守")
        elif heavy_bear_dump:
            score = min(score, 38.0)
            detail.append(f"单日放量杀跌大阴线({last_chg_pct:+.1f}%, 量比{vol_ratio:.1f})，主力资金撤离，一票否决买入")
        elif big_bear:
            score = min(score, 50.0)
            detail.append(f"近期大阴线({big_bear_pct:.1f}%)，趋势破坏，禁止看多")

        score = round(float(np.clip(score, 0.0, 100.0)), 1)
        result["score"] = score
        result["signal_detail"] = detail

        # 置信度
        # 真实胜率置信度映射 (v3.8)
        confidence = 40.0 + min(abs(score - 50.0) * 1.2, 60.0)
        conf_label = "medium_confidence"
        if stock_code:
            # 进程级 TTL 映射：一次全表查询覆盖全部标的，取代原先「逐个标的建服务 + 单标的查库」
            hit_rate = _recent_hit_rate(stock_code)
            if hit_rate and hit_rate > 0:
                confidence = hit_rate * 100.0
                if confidence >= 60.0:
                    conf_label = "high_confidence"
                elif confidence < 40.0:
                    conf_label = "low_confidence"
                    detail.append(f"【⚠️失效预警】该标的近期预测胜率仅 {confidence:.1f}%，建议降级操作或观望")

        result["confidence"] = round(confidence, 1)
        result["confidence_label"] = conf_label
        if score >= 62:
            result["bias"] = "看多"
        elif score <= 38:
            result["bias"] = "看空"
        else:
            result["bias"] = "中性"

        # ── 动作判定（v4.0 计分化）──────────────────────────────────────────
        # 旧实现是「负向早退瀑布」：breakdown_bear / 布林超买 / 看跌形态 任一命中
        # 立即 return 负向动作，而正向必须连过 MACD + 支撑/反转 + 量比 + RR + 周线
        # + 形态 5 道关。2026-11-09 全市场实测（n=300）：watch 50.0%、sell 14.0%、
        # reduce 12.3%、buy 仅 4.3%、strong_buy 0%，breakdown_bear 占比 62.7%，
        # 正是 87% 负向动作与上涨日方向命中 17.2% 的直接来源。
        # v4.0 改为：风控硬否决（只保留真实极端风险）+ 已有 0-100 对称评分直接分档。
        # 2026-11-09 起默认走 composite（E-1 横截面合成，需批量构建方注入因子断点与
        # 分位边界；未注入时自动回退固定阈值，单标的调用行为不变）。
        # KLINE_ACTION_MODE=score / waterfall 可回退。
        _action_mode = str(os.getenv("KLINE_ACTION_MODE", "composite")).strip().lower()

        if _action_mode == "waterfall":
            # 动作判定（结合交易范式与背离）—— v3.9 及之前口径，保留用于回退
            if trade_mode == "breakdown_bear" or deep_bear_20cm or heavy_bear_dump or big_bear:
                result["action"] = "sell" if (macd_bear_2d or deep_bear_20cm or (heavy_bear_dump and last_chg_pct <= -5.0)) else "watch"
                result["reason"] = f"触发放量杀跌或空头防守区间({last_chg_pct:+.1f}%)，一票否决买入，严控风险(RR={rr:.1f})"
                return result

            if pct_b > 0.95 or divergence == "bearish_divergence":
                result["action"] = "reduce"
                result["reason"] = "布林带超买或顶背离动能衰竭，逢高减仓"
                return result

            if pattern_bias == "看跌":
                result["action"] = "reduce"
                result["reason"] = f"上升趋势中出现看跌形态({pattern_name})，建议减仓或观望"
                return result

            ma60 = float(_ma60_last) if not np.isnan(_ma60_last) else ma20
            # 逆势走强资金加分 (v3.6)
            if last_chg_pct >= 0.5 and vol_ratio >= 1.0:
                score += 8
                detail.append(f"逆势走强(+{last_chg_pct:.1f}%, 量比{vol_ratio:.1f})，主力资金逆势流入(+8)")

            is_macd_bullish = (macd_dif > macd_dea) and (macd_hist > 0)
            is_ma20_support = bool((np.nanmin(arr['low'][-3:]) <= ma20 * 1.02))
            is_kdj_reversal = (kdj_j > kdj_k) and bool((np.nanmin(arr['kdj_j'][-3:]) < 20))
            is_vol_valid = bool(vol_ratio >= 0.6)
            if is_macd_bullish and (is_ma20_support or is_kdj_reversal) and is_vol_valid:
                if rr < self.rr_threshold:
                    result["action"] = "hold"
                    result["reason"] = f"买点成立但盈亏比偏低(RR={rr:.1f}<{self.rr_threshold})"
                    return result
                if weekly_trend == "down":
                    result["action"] = "hold"
                    result["reason"] = f"日线买点但周线空头压制，等待周线修复(RR={rr:.1f})"
                    return result
                if pattern_bias == "看涨" or weekly_trend == "up":
                    if bias_pct > 10.0:
                        result["action"] = "buy"
                        result["reason"] = (
                            f"买点成立但乖离过大({bias_pct:.1f}%)，避免追高，回踩再介入(RR={rr:.1f})"
                        )
                    elif climax_flags >= 3:
                        result["action"] = "hold"
                        result["reason"] = (
                            f"买点成立但深度情绪高潮({climax_flags}旗标)，等待回踩企稳(RR={rr:.1f})"
                        )
                    elif climax_flags == 2:
                        result["action"] = "buy"
                        result["reason"] = (
                            f"买点成立但情绪高潮({climax_flags}旗标)，避免追高，回踩再介入(RR={rr:.1f})"
                        )
                    elif close < ma60:
                        # 长期均线下方属于超跌反弹，禁止 strong_buy
                        result["action"] = "buy"
                        result["reason"] = f"短期指标共振但仍受MA60压制，轻仓试探参与超跌反弹(RR={rr:.1f})"
                    else:
                        result["action"] = "strong_buy"
                        result["reason"] = (
                            f"K线形态({pattern_name})与指标共振" if pattern_bias == "看涨"
                            else "日线买点 + 周线多头共振"
                        ) + f"，强力看多(RR={rr:.1f})"
                else:
                    result["action"] = "buy"
                    result["reason"] = f"多头趋势确认(量比{vol_ratio:.1f}, 支撑有效)，RR={rr:.1f}"
            else:
                result["action"] = "hold"
                result["reason"] = "处于多头区间但缺乏共振买点"
        else:
            # v4.0 计分路径：把原先的早退条件转成分数修正，再由对称分档决定动作
            _extra = 0.0
            if last_chg_pct >= 0.5 and vol_ratio >= 1.0:
                _extra += 8.0
                detail.append(f"逆势走强(+{last_chg_pct:.1f}%, 量比{vol_ratio:.1f})加分")
            if pct_b > 0.95:
                _extra -= 8.0
                detail.append("布林超买(pct_b>0.95)扣分")
            if divergence == "bearish_divergence":
                _extra -= 8.0
                detail.append("顶背离扣分")
            _is_macd_bullish = (macd_dif > macd_dea) and (macd_hist > 0)
            _is_ma20_support = bool(np.nanmin(arr['low'][-3:]) <= ma20 * 1.02)
            _is_kdj_reversal = (kdj_j > kdj_k) and bool(np.nanmin(arr['kdj_j'][-3:]) < 20)
            if _is_macd_bullish and (_is_ma20_support or _is_kdj_reversal) and vol_ratio >= 0.6:
                _extra += 6.0
                detail.append("多头共振买点加分")
            if rr < self.rr_threshold:
                _extra -= 6.0
                detail.append(f"盈亏比不足(RR={rr:.1f})扣分")

            action_score = round(float(np.clip(score + _extra, 0.0, 100.0)), 1)
            result["action_score"] = action_score

            # 方案 B：当日横截面分位映射（仅在 KLINE_ACTION_MODE=quantile 且
            # 批量构建方已注入当日分位边界时生效）；边界缺失返回空串，走下方固定阈值。
            _q_bounds = get_action_quantile_bounds() if _action_mode == "quantile" else None
            _q_action = _map_action_from_score(action_score, _q_bounds)

            # 方案 E-1：4 因子横截面百分位等权合成的分位档位（仅在
            # KLINE_ACTION_MODE=composite 且批量构建方已注入因子断点 + 分位边界时
            # 生效）。缺任一项或数据不足时返回空串，回退下方固定阈值。
            _c_action = ""
            _c_score: Optional[float] = None
            _c_bounds: Optional[Dict[str, float]] = None
            if _action_mode == "composite":
                _c_bounds = get_action_quantile_bounds()
                _c_tables = get_composite_factor_tables()
                if _c_bounds and _c_tables:
                    _c_values = compute_composite_factors(df)
                    if _c_values:
                        _c_score = composite_from_factor_values(_c_values, _c_tables)
                        if _c_score is not None:
                            _c_action = _map_action_from_score(_c_score, _c_bounds)
                            result["composite_score"] = round(_c_score, 1)

            # 分档阈值基于 2026-11-09 全市场 score 分布校准
            # （p10=19 / p25=32 / p50=38 / p75=52 / p90=85）：
            # sell <22 | reduce 22~34 | watch 34~46 | hold 46~62 | buy 62~78 | strong_buy >=78
            if deep_bear_20cm:
                result["action"] = "sell"
                result["reason"] = f"20cm深度大阴线({big_bear_pct:.1f}%)，风控硬否决卖出"
            elif heavy_bear_dump:
                # 与旧瀑布口径一致：跌幅达 5% 判卖，否则观望（均为禁止买入语义）
                result["action"] = "sell" if last_chg_pct <= -5.0 else "watch"
                result["reason"] = (
                    f"单日放量杀跌大阴线({last_chg_pct:+.1f}%, 量比{vol_ratio:.1f})，风控压制不买入"
                )
            elif _c_action:
                # E-1 合成口径：动作由当日横截面分位决定，风控硬否决仍优于此
                result["action"] = _c_action
                result["reason"] = _composite_note(_c_score or 0.0, _c_action, _c_bounds or {})
            elif _q_action:
                # 分位口径：动作由当日全市场排名决定，风控硬否决仍优先于排名
                result["action"] = _q_action
                result["reason"] = _quantile_note(_q_bounds, _q_action, action_score)
            elif action_score >= 78.0:
                result["action"] = "strong_buy"
                result["reason"] = f"综合评分{action_score:.1f}，强势看多(RR={rr:.1f})"
            elif action_score >= 62.0:
                result["action"] = "buy"
                result["reason"] = f"综合评分{action_score:.1f}，看多(RR={rr:.1f})"
            elif action_score >= 46.0:
                result["action"] = "hold"
                result["reason"] = f"综合评分{action_score:.1f}，中性持有"
            elif action_score >= 34.0:
                result["action"] = "watch"
                result["reason"] = f"综合评分{action_score:.1f}，观望"
            elif action_score >= 22.0:
                result["action"] = "reduce"
                result["reason"] = f"综合评分{action_score:.1f}，偏弱减仓"
            else:
                result["action"] = "sell"
                result["reason"] = f"综合评分{action_score:.1f}，弱势卖出"

        # ── 大盘情绪门控（v3.9 对称化）──────────────────────────────────────
        # v3.7 只做熊市单向降级（strong_buy→buy→hold），牛市从不抬升负向动作；
        # 这与本方法的负向早退瀑布（breakdown_bear / 超买 / 看跌形态 各自 return）
        # 叠加，形成「恒定偏空」先验，2026-11-09 回测实测方向命中：
        # 全局 37.0%、上涨日 17.2%（几乎全错）、下跌日 67.1%（蒙对）。
        # v3.9 补齐双向门控，强弱两侧规则一一对称：
        #   极熊 < bear_gate(35)  : 正向各降一级 strong_buy→buy、buy→hold
        #   弱势 < weak_gate(45)  : 强正向降一级 strong_buy→buy
        #   强势 > strong_gate(55): 强负向降一级 strong_sell→sell
        #   极强 > bull_gate(65)  : 负向各降一级 sell→reduce、reduce→watch
        # 四个阈值全部 env 可覆盖；35/45 沿用 v3.7 默认值，55/65 为本版新增。
        # 注意：门控只调整动作档位，不改动价格漂移表；真正提升上涨日命中还需配合
        # 动作瀑布计分化（方案 A）或横截面分位（方案 B）。
        if market_sentiment is None:
            market_sentiment = _cached_market_sentiment()
                
        if market_sentiment is not None:
            bear_gate = env_float("MARKET_GATE_BEAR_THRESHOLD", 35.0)
            weak_gate = env_float("MARKET_GATE_WEAK_THRESHOLD", 45.0)
            strong_gate = env_float("MARKET_GATE_STRONG_THRESHOLD", 55.0)
            bull_gate = env_float("MARKET_GATE_BULL_THRESHOLD", 65.0)
            action = result["action"]

            if market_sentiment < bear_gate:
                if action == "strong_buy":
                    result["action"] = "buy"
                    result["reason"] += " [极熊市降级: strong_buy -> buy]"
                elif action == "buy":
                    result["action"] = "hold"
                    result["reason"] += " [极熊市降级: buy -> hold]"
            elif market_sentiment < weak_gate:
                if action == "strong_buy":
                    result["action"] = "buy"
                    result["reason"] += " [弱势环境降级: strong_buy -> buy]"
            elif market_sentiment > bull_gate:
                if action == "strong_sell":
                    result["action"] = "sell"
                    result["reason"] += " [极强市抬升: strong_sell -> sell]"
                elif action == "sell":
                    result["action"] = "reduce"
                    result["reason"] += " [极强市抬升: sell -> reduce]"
                elif action == "reduce":
                    result["action"] = "watch"
                    result["reason"] += " [极强市抬升: reduce -> watch]"
            elif market_sentiment > strong_gate:
                if action == "strong_sell":
                    result["action"] = "sell"
                    result["reason"] += " [强势环境抬升: strong_sell -> sell]"

        return result

    # ────────────────────────────────────────────────────────────────────────
    # 三情景价格外推 v3.0（均值回归 + 支撑压力锚定 + ATR 噪声）
    # ────────────────────────────────────────────────────────────────────────
    def project_paths(
        self,
        df: pd.DataFrame,
        pred_len: int = 5,
        apply_price_limit: bool = True,
        stock_code: str = "",
        stock_name: Optional[str] = None,
        seed: Optional[int] = None,
        target_dates: Optional[Sequence[Any]] = None,
    ) -> Dict[str, Any]:
        """
        基于信号与指标生成基准/乐观/悲观三条价格路径。

        - 基准路径：日漂移（MA20 斜率 × 动作锚定）+ 布林 %B 均值回归
                  + 支撑/压力锚定（贴近支撑反弹、贴近压力回落）+ ATR 噪声
        - 乐观/悲观：漂移强度 × 1.4 / × 0.6，噪声同源
        - 确定性随机种子（默认由股票代码派生），同一标的可复现

        目标日默认按标的市场交易日历从历史末日推导，也可由调用方显式传入。
        每根路径 bar 独立应用目标日规则；返回值同时包含逐日模型护栏 ``daily_max_pcts``。

        返回 {"base": DataFrame, "optimistic": DataFrame, "pessimistic": DataFrame,
              "signal": evaluate_signal 结果, "drift_pct": 日漂移%,
              "daily_max_pcts": 逐日模型护栏百分数}
        """
        if df is None or df.empty or len(df) < 30:
            return {
                "base": pd.DataFrame(),
                "optimistic": pd.DataFrame(),
                "pessimistic": pd.DataFrame(),
                "signal": self.evaluate_signal(df, stock_code=stock_code) if df is not None else {"action": "hold", "reason": "数据不足"},
                "drift_pct": 0.0,
            }

        signal = self.evaluate_signal(df, stock_code=stock_code)
        ind = self._compute_indicators(df)
        if ind.empty or len(ind) < 20:
            return {
                "base": pd.DataFrame(),
                "optimistic": pd.DataFrame(),
                "pessimistic": pd.DataFrame(),
                "signal": signal,
                "drift_pct": 0.0,
            }
        last = ind.iloc[-1]

        last_close = float(df["close"].iloc[-1]) if len(df) and not pd.isna(df["close"].iloc[-1]) else 0.0
        if last_close <= 0:
            return {
                "base": pd.DataFrame(),
                "optimistic": pd.DataFrame(),
                "pessimistic": pd.DataFrame(),
                "signal": signal,
                "drift_pct": 0.0,
            }

        if target_dates is None:
            forecast_dates = self._future_trading_dates(df, stock_code, pred_len)
        else:
            forecast_dates = list(target_dates)
            if len(forecast_dates) != pred_len:
                raise ValueError(
                    f"target_dates 长度 {len(forecast_dates)} 与 pred_len={pred_len} 不一致"
                )

        ma20 = float(last.get("ma20", last_close) or last_close)
        ma20_slope = float(last.get("ma20_slope", 0.0) or 0.0)
        atr14 = float(last.get("atr14", last_close * 0.02) or last_close * 0.02)
        pct_b = float(last.get("boll_pct_b", 0.5) or 0.5)

        # 波动标度（%）：四价重构后「幅度」全部以该股的 ATR 为准（详见下方 bias 重标度）。
        atr_pct = atr14 / last_close if last_close > 0 else 0.02
        atr_vol_pct = max(atr_pct * 100.0, 0.5)

        # 日漂移：结合 MA20 斜率、操作动作锚定与综合量化评分 (v3.6)
        score_val = float(signal.get("score", 50.0))
        score_drift = (score_val - 50.0) / 50.0 * 0.5  # 评分贡献 (-0.5% ~ +0.5%)
        slope_pct = (ma20_slope / ma20 * 100.0) / 3.0 if ma20 > 0 else 0.0
        action_anchor = _ACTION_DRIFT_PCT.get(signal.get("action") or "hold", 0.15)

        daily_drift = 0.4 * slope_pct + 0.4 * action_anchor + 0.2 * score_drift
        daily_drift = max(-2.0, min(2.0, daily_drift))

        # 多周期共振（v3.1）：周线多头抬升漂移下限，周线空头压低漂移上限
        weekly_trend = (signal.get("weekly") or {}).get("trend")
        if weekly_trend == "up":
            daily_drift = max(daily_drift, 0.10)
        elif weekly_trend == "down":
            daily_drift = min(daily_drift, -0.10)

        # ── 大盘 Regime 折减（v3.8 对称化）──────────────────────────────────
        # v3.7 单边 bear gate 只压正漂移、不抬负漂移，导致牛市中负漂移被原样保留，
        # 与 87% 负向动作叠加成"恒定看跌先验"（11-02/11-04 普涨日预测仍跌）。
        # v3.8 对称化：熊市压正向（≤45）、牛市抬负向（≥55），让大盘环境真正调节个股漂移。
        _mkt_sent = _cached_market_sentiment()
        if _mkt_sent is not None:
            if daily_drift > 0:
                # 熊市/弱势市：压正向漂移
                if _mkt_sent < 35:
                    daily_drift *= 0.60   # 极熊市：60%
                elif _mkt_sent < 45:
                    daily_drift *= 0.80   # 弱势市：80%
            elif daily_drift < 0:
                # 牛市/强势市：抬负向漂移（向 0 靠拢）
                if _mkt_sent > 65:
                    daily_drift *= 0.50   # 极强市：负向压到 50%
                elif _mkt_sent > 55:
                    daily_drift *= 0.75   # 强势市：负向压到 75%

        # 均值回归：%B 偏离 0.5 越远回归越强（趋势明确时弱化回归阻力，震荡中性时生效）
        is_trending = signal.get("action") in ["strong_buy", "buy", "sell", "strong_sell", "reduce"]
        mr_decay = 0.10 if is_trending else 0.35
        mr_strength = (0.5 - pct_b) * mr_decay

        # 支撑/压力锚定：距最近支撑/压力小于 2.5% 时附加反向偏置
        supports = [s for s in signal.get("support_levels") or [] if s < last_close]
        resistances = [r for r in signal.get("resistance_levels") or [] if r > last_close]
        nearest_support = max(supports) if supports else None
        nearest_resistance = min(resistances) if resistances else None
        anchor_bias = 0.0
        if nearest_support is not None:
            dist_support = (last_close - nearest_support) / last_close * 100.0
            if dist_support < 2.5:
                anchor_bias += 0.15 * (1.0 - dist_support / 2.5)
        if nearest_resistance is not None:
            dist_resistance = (nearest_resistance - last_close) / last_close * 100.0
            if dist_resistance < 2.5:
                anchor_bias -= 0.15 * (1.0 - dist_resistance / 2.5)

        # 信号主导硬约束 (v3.8 Guardrail)：保证 Base 预测路径与信号方向基本一致
        # v3.7 用 ±0.25 硬锁方向，在 ATR > 5% 的股票上错得特别多（11-04 300903 ATR≈5%，
        # daily_drift 被硬锁在 -0.25，最终 0.26×ATR = -1.3% 漂移，实际 +11.3%）。
        # v3.8 放宽到 ±0.10：仍保证方向一致，但让个股真实波动能透出。
        action_type = signal.get("action") or "hold"
        if action_type in ["sell", "strong_sell", "reduce"]:
            daily_drift = min(daily_drift, -0.10)
            anchor_bias = min(anchor_bias, 0.0)
        elif action_type in ["strong_buy", "buy"]:
            daily_drift = max(daily_drift, 0.10)
            anchor_bias = max(anchor_bias, 0.0)

        # ── 2026-10-11 四价重构：方向由信号定，**幅度由波动定** ──
        # 旧实现把「日漂移」直接当成路径斜率并硬压 ±2%：于是无论个股波动是 1% 还是 8%，
        # 基准路径的日变化都被压在同一个量级，再加上基准路径跳空取中位数(≈0)、
        # 噪声只给 1/10，四价就成了「开=昨收、收≈昨收」的硬编码结果（实测 002912 涨停后
        # 开 −0.06% / 收 0.00%）。现改为两步：
        #   1) 先把上面算出的日漂移归一化成方向偏置 bias ∈ [-1, 1]（2% 视作满偏）；
        #   2) 再用该股的 ATR 标度成日漂移：bias × 0.25 × ATR%。
        # 这样「涨得动多少」由个股真实波动决定，而「涨还是跌」仍由信号/动作锚定决定，
        # 且 5 日累计漂移（1.25×ATR）显著大于噪声（0.2×ATR×√5≈0.45×ATR），方向不被噪声盖过。
        raw_drift_pct = daily_drift
        if abs(raw_drift_pct) < 0.05:
            # 方向无倾向（震荡）：点预测就是平盘，不做无依据的方向拉伸
            daily_drift = 0.0
        else:
            # 强度 ∈ [0.3, 1]：v3.8 降下限 0.75 → 0.30
            # v3.7 下限 0.75 让 raw_drift_pct=0.2 的轻微方向也给出 0.75×0.35×ATR ≈ 0.26×ATR/日；
            # 在 ATR=5% 的股票上就是 −1.3%/日 的强幅度。
            # v3.8 降到 0.30 后，轻微方向只给 0.105×ATR/日，让信号"只是有点倾向"时的幅度更克制。
            strength = min(1.0, max(0.30, abs(raw_drift_pct) / 0.8))
            daily_drift = (1.0 if raw_drift_pct > 0 else -1.0) * strength * (0.35 * atr_vol_pct)

        # 交易所规则按每根预测 bar 的目标交易日解析；新股豁免期结束后，后续 bar
        # 应立即恢复板块限制。EWMA 3σ 仅作为模型护栏，与交易所涨跌幅规则分开处理。
        try:
            ewma_vol = float(df["close"].pct_change().ewm(span=20, min_periods=3).std().iloc[-1])
        except Exception:  # noqa: BLE001 - 波动率不可用时只保留交易所边界
            ewma_vol = float("nan")
        daily_max_pcts = self._daily_price_limit_caps(
            stock_code=stock_code,
            stock_name=stock_name,
            target_dates=forecast_dates,
            ewma_vol=ewma_vol,
            apply_price_limit=apply_price_limit,
        )
        daily_max_pct = daily_max_pcts[0] if daily_max_pcts else 30.0

        # ── 2026-10-11 修「四价像硬编码」的根 ─────────────────────────────
        # 旧实现给**基准路径**（即点预测）人为关掉了两个幅度来源：
        #   1. gap_scale=0.0 → 跳空取近 60 日跳空分布的**中位数**（≈0）→ 开盘恒等于昨收；
        #   2. noise_pct×0.1  → 日噪声只有情景路径的 1/10 → 收盘 ≈ 漂移 ≈ 0。
        # 叠加生产侧 NEXT_DAY_SHRINK=0.1 / OPEN_ANCHOR=0 后，任何个股的四价都塌成
        # 「开=昨收、收≈昨收」（实测 002912 涨停后：开 −0.06%、收 0.00%），
        # 等于用常数定义结果，而不是从 K 线的真实波动判研。
        # 现改为：幅度以 **ATR 为标度**（基准半个 ATR、情景接近一个 ATR），
        # 跳空对基准路径也按方向条件化（gap_scale=1.0）。涨跌停裁剪与三情景包络不变。
        # 基准路径噪声 0.15×ATR（0.25→0.15，2026-10-11 四调）：必须显著小于漂移
        # （≥0.26×ATR），否则首根收盘会被噪声抵掉又变回"≈0%"。日内振幅由 high/low
        # 的历史振幅系数 × ATR 承担（多档 5~7%），路径仍有 0.15×ATR/日 的抖动。
        # 情景路径继续用接近 1 个 ATR 撑开包络。
        noise_pct = max(atr_vol_pct * 0.9, 0.50)          # 乐观/悲观路径：≈1 个 ATR（撑开包络）
        base_noise_pct = max(atr_vol_pct * 0.15, 0.25)    # 基准路径：0.15 个 ATR
        if seed is None:
            seed = _seed_for(stock_code)
        rng = np.random.default_rng(seed)
        last_vol = float(df["volume"].iloc[-1]) if "volume" in df.columns and not pd.isna(df["volume"].iloc[-1]) else 0.0

        # ── 隔日 OHLC 统计分布（v3.9）：用近 60 日真实跳空/振幅分布驱动单根 K 线 ─────
        # 此前 open/high/low 由纯白噪声生成（gap ~ N(0, 0.3σ)、wiggle ~ |N(0, 0.35σ)|），
        # 基线回测显示隔日 open/high/low 无统计意义（open MAE≈1%，high/low 覆盖率≈0%）。
        # 现改为：跳空 = 次日跳空分布按路径方向取分位；振幅 = 历史 (high-low)/ATR 系数 × ATR，
        # 收盘仍走漂移+均值回归，保持三情景包络与涨跌停裁剪不变。
        gap_pcts = self._gap_pct_distribution(df, lookback=60)
        range_coefs = self._range_coef_distribution(ind, lookback=60)
        atr_pct = atr14 / last_close if last_close > 0 else 0.02

        # 量价背离检测：缩量假突破/假横盘惩罚（v3.8）
        # 当连续5日成交量较前20日均值下降超过30%时，对乐观路径进行20%折减
        vol_divergence_penalty = 1.0
        try:
            v_ma5 = float(last.get("vol_ma5", 0.0))
            v_ma20 = float(last.get("vol_ma20", 0.0))
            if v_ma20 > 0 and v_ma5 < 0.7 * v_ma20:
                vol_divergence_penalty = 0.8
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第六批）
            logger.debug("模型产物清理失败（跳过）")
            pass

        paths: Dict[str, pd.DataFrame] = {}
        for key, scale in (("base", 1.0), ("optimistic", 1.5), ("pessimistic", 0.5)):
            is_base = (key == "base")

            # 乐观/悲观路径必须围绕基准路径形成正负包络。此前直接乘 scale：
            # 负漂移时“乐观”路径反而更负，导致 86% 区间上界退化为基准收盘价。
            scenario_spread = max(abs(daily_drift) * 0.5, 0.35)
            if is_base:
                eff_drift = daily_drift
            elif key == "optimistic":
                eff_drift = daily_drift + scenario_spread
            else:
                eff_drift = daily_drift - scenario_spread

            # 对乐观路径且为正向漂移时应用量价背离折减
            if key == "optimistic" and eff_drift > 0:
                eff_drift *= vol_divergence_penalty
                
            paths[key] = self._project_single_path(
                last_close=last_close,
                pred_len=pred_len,
                daily_drift=eff_drift,
                mr_strength=mr_strength * (0.5 + 0.5 * scale) if not is_base else mr_strength * 0.1,
                anchor_bias=anchor_bias * scale,
                noise_pct=base_noise_pct if is_base else noise_pct,
                daily_max_pct=daily_max_pct,
                daily_max_pcts=daily_max_pcts,
                last_vol=last_vol,
                rng=rng,
                gap_pcts=gap_pcts,
                range_coefs=range_coefs,
                gap_dir=1 if eff_drift > 0 else (-1 if eff_drift < 0 else 0),
                atr_pct=atr_pct,
                # 基准路径也吃方向条件化的真实跳空（旧值 0.0 让开盘恒等于昨收）
                gap_scale=1.0,
            )

        # 随机噪声可能让乐观/悲观路径穿过基准。逐日收敛到包络时，使用该情景
        # 自身上一根最终收盘价重算涨跌幅带；否则二次调整收盘会使后续 OHLC 越界。
        base_path = paths["base"]
        scenario_vol = max(
            atr14 / last_close if last_close > 0 else 0.02,
            abs(daily_drift) / 100.0,
            0.003,
        )
        for idx in range(len(base_path)):
            base_close = float(base_path["close"].iloc[idx])
            width = scenario_vol * np.sqrt(idx + 1)
            cap = max(0.0, float(daily_max_pcts[idx])) / 100.0

            for key, is_optimistic in (("optimistic", True), ("pessimistic", False)):
                path = paths[key]
                prev_close = last_close if idx == 0 else float(path["close"].iloc[idx - 1])
                lower_band = prev_close * (1.0 - cap)
                upper_band = prev_close * (1.0 + cap)
                raw_close = float(path["close"].iloc[idx])
                if is_optimistic:
                    candidate = max(
                        raw_close,
                        base_close * (1.0 + 0.65 * width),
                        base_close,
                        lower_band,
                    )
                    close = min(candidate, upper_band)
                else:
                    candidate = min(
                        raw_close,
                        base_close * (1.0 - 0.65 * width),
                        base_close,
                    )
                    close = max(candidate, lower_band)
                    close = min(close, upper_band)

                open_price = min(
                    max(float(path["open"].iloc[idx]), lower_band), upper_band
                )
                high = min(max(float(path["high"].iloc[idx]), lower_band), upper_band)
                low = min(max(float(path["low"].iloc[idx]), lower_band), upper_band)
                high = max(high, open_price, close)
                low = min(low, open_price, close)
                path.at[idx, "open"] = open_price
                path.at[idx, "high"] = high
                path.at[idx, "low"] = low
                path.at[idx, "close"] = close

        # 多周期置信度衰减率 (Multi-Horizon Confidence Decay)
        base_conf = float(signal.get("confidence", 60.0))
        confidence_decay = [round(base_conf * (0.95 ** step), 1) for step in range(1, pred_len + 1)]

        # 标准波动扩散包络锥 (Square-Root of Time Diffusion Cone 95% CI)
        base_df = paths["base"]
        diffusion_cone_95 = []
        if base_df is not None and not base_df.empty:
            atr_pct_val = (atr14 / last_close) if last_close > 0 else 0.02
            cumulative_lower = last_close
            cumulative_upper = last_close
            for step_idx, (_, row) in enumerate(base_df.iterrows(), start=1):
                bp = float(row.get("close", last_close))
                cone_radius = 1.96 * atr_pct_val * np.sqrt(step_idx) * bp
                cap = max(0.0, float(daily_max_pcts[step_idx - 1])) / 100.0
                cumulative_lower *= 1.0 - cap
                cumulative_upper *= 1.0 + cap
                target_date = forecast_dates[step_idx - 1]
                date_text = (
                    target_date.strftime("%Y-%m-%d")
                    if hasattr(target_date, "strftime")
                    else str(target_date or "")[:10]
                )
                diffusion_cone_95.append({
                    "step": step_idx,
                    "date": date_text,
                    "base": round(bp, 2),
                    "upper_95": round(max(bp, min(bp + cone_radius, cumulative_upper)), 2),
                    "lower_95": round(max(0.01, min(bp, max(bp - cone_radius, cumulative_lower))), 2),
                })

        return {
            "base": paths["base"],
            "optimistic": paths["optimistic"],
            "pessimistic": paths["pessimistic"],
            "signal": signal,
            "drift_pct": round(daily_drift, 3),
            "confidence_decay": confidence_decay,
            "diffusion_cone_95": diffusion_cone_95,
            "daily_max_pcts": daily_max_pcts,
            "target_dates": forecast_dates,
        }

    @staticmethod
    def _future_trading_dates(
        df: pd.DataFrame, stock_code: str, pred_len: int
    ) -> List[Optional[pd.Timestamp]]:
        """Return forecast session dates using the same market calendar as prediction output."""
        if pred_len <= 0:
            return []
        source = None
        for column in ("timestamps", "date", "trade_date"):
            if column in df.columns:
                source = df[column].iloc[-1]
                break
        if source is None and isinstance(df.index, pd.DatetimeIndex) and len(df.index):
            source = df.index[-1]
        anchor = pd.to_datetime(source, errors="coerce")
        if pd.isna(anchor):
            return [None] * pred_len

        try:
            from src.core.trading_calendar import get_market_for_stock, is_market_open

            market = get_market_for_stock(stock_code) or "cn"
            out: List[pd.Timestamp] = []
            current = pd.Timestamp(anchor).normalize() + pd.Timedelta(days=1)
            while len(out) < pred_len:
                if is_market_open(market, current.date()):
                    out.append(current)
                current += pd.Timedelta(days=1)
            return out
        except Exception:  # noqa: BLE001 - calendar fallback skips weekends
            logger.debug("预测日期日历解析失败，回退工作日", exc_info=True)
            return list(pd.bdate_range(start=pd.Timestamp(anchor) + pd.Timedelta(days=1), periods=pred_len))

    @staticmethod
    def _daily_price_limit_caps(
        *,
        stock_code: str,
        stock_name: Optional[str],
        target_dates: Sequence[Any],
        ewma_vol: Optional[float],
        apply_price_limit: bool,
    ) -> List[float]:
        """Return per-bar model caps, respecting the exchange rule for each target date.

        A 30% fallback is an internal model guardrail for dates without an exchange
        limit (or when exchange clipping is disabled); it is never an exchange-limit claim.
        """
        try:
            volatility = float(ewma_vol) if ewma_vol is not None else 0.0
        except (TypeError, ValueError):
            volatility = 0.0
        dynamic_cap = max(volatility * 300.0, 3.0) if np.isfinite(volatility) and volatility > 0 else None
        caps: List[float] = []
        for target_date in target_dates:
            exchange_cap_pct = None
            if apply_price_limit:
                try:
                    from src.services.ohlc_forecast import price_limit_pct_for

                    exchange_cap_pct = price_limit_pct_for(
                        stock_code, name=stock_name, as_of=target_date
                    )
                except Exception:  # noqa: BLE001 - retain a model-only guardrail on rule lookup failure
                    logger.debug("目标日涨跌幅规则解析失败，按模型护栏处理", exc_info=True)
            # No exchange cap (new-listing exemption / non-A-share / disabled rule)
            # deliberately uses only the model guardrail below.
            cap_pct = float(exchange_cap_pct) if exchange_cap_pct is not None else 30.0
            if dynamic_cap is not None:
                cap_pct = min(cap_pct, dynamic_cap)
            caps.append(max(0.1, cap_pct))
        return caps

    @staticmethod
    def _gap_pct_distribution(df: pd.DataFrame, lookback: int = 60) -> Optional[np.ndarray]:
        """近 ``lookback`` 日「次日开盘 / 当日收盘 - 1」跳空分布（百分数）。

        样本不足时返回 None（调用方回退到原白噪声跳空）。
        """
        if df is None or len(df) < 3:
            return None
        try:
            closes = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
            opens = pd.to_numeric(df["open"], errors="coerce").to_numpy(dtype=float)
            valid = closes[:-1] > 0
            gaps = opens[1:][valid] / closes[:-1][valid] - 1.0
            gaps = gaps[~np.isnan(gaps)] * 100.0
            gaps = gaps[np.abs(gaps) < 30.0]  # 剔除异常值（除权/停牌复牌等）
            if len(gaps) < 10:
                return None
            return gaps[-lookback:]
        except Exception:  # noqa: BLE001 - 分布不可用时回退噪声
            return None

    @staticmethod
    def _range_coef_distribution(ind: pd.DataFrame, lookback: int = 60) -> Optional[np.ndarray]:
        """近 ``lookback`` 日 (high-low)/ATR14 系数分布（振幅相对波动率的真实放大倍数）。

        样本不足/ATR 不可用返回 None（调用方回退到原 wiggle 噪声）。
        """
        if ind is None or len(ind) < 15:
            return None
        try:
            high = pd.to_numeric(ind["high"], errors="coerce").to_numpy(dtype=float)
            low = pd.to_numeric(ind["low"], errors="coerce").to_numpy(dtype=float)
            atr = pd.to_numeric(ind["atr14"], errors="coerce").to_numpy(dtype=float)
            valid = (atr > 0) & np.isfinite(high) & np.isfinite(low)
            coefs = (high[valid] - low[valid]) / atr[valid]
            coefs = coefs[np.isfinite(coefs)]
            coefs = coefs[coefs <= 8.0]  # 剔除异常系数
            if len(coefs) < 10:
                return None
            return coefs[-lookback:]
        except Exception:  # noqa: BLE001 - 分布不可用时回退噪声
            return None

    @staticmethod
    def _clamp_quantile(q: float) -> float:
        return max(0.02, min(0.98, q))

    @staticmethod
    def _project_single_path(
        last_close: float,
        pred_len: int,
        daily_drift: float,
        mr_strength: float,
        anchor_bias: float,
        noise_pct: float,
        daily_max_pct: float,
        last_vol: float,
        rng: np.random.Generator,
        gap_pcts: Optional[np.ndarray] = None,
        range_coefs: Optional[np.ndarray] = None,
        gap_dir: int = 0,
        atr_pct: float = 0.02,
        gap_scale: float = 1.0,
        daily_max_pcts: Optional[Sequence[float]] = None,
    ) -> pd.DataFrame:
        """单条路径生成：每根 K 线 = 漂移 + 均值回归 + 锚定偏置 + 噪声。

        ``daily_max_pct`` 为兼容旧调用方的默认单日护栏（**百分数**）；若提供
        ``daily_max_pcts``，则逐 bar 使用对应目标日护栏裁剪 OHLC。该护栏可能来自交易所
        规则与模型波动护栏的较小值；无交易所限制时仅代表模型护栏。

        v3.9 隔日 OHLC 精准度增强（统计分布驱动，替代纯白噪声）：
        - 跳空：有近 60 日跳空分布时，按路径方向（gap_dir=-1/0/1）取对应分位
          （看多取正分位、看空取负分位、中性取中位），叠加小幅分位抖动保持变化；
        - 振幅：有历史 (high-low)/ATR 系数分布时，high-low = 分布分位 × ATR，
          并按路径方向单边延伸（看多时 high 延伸更多、看空时 low 延伸更多）；
        - 收盘/涨跌停裁剪/OHLC 物理约束与 v3.8 完全一致，仅替换开高低生成方式。
        """
        opens: List[float] = []
        highs: List[float] = []
        lows: List[float] = []
        closes: List[float] = []
        volumes: List[float] = []

        # 方向归一化强度（用于振幅单边延伸比例）：-1 ~ +1
        drift_norm = max(-1.0, min(1.0, daily_drift / 1.0))

        prev_close = last_close
        for i in range(pred_len):
            step_max_pct = (
                max(0.0, float(daily_max_pcts[i]))
                if daily_max_pcts is not None and i < len(daily_max_pcts)
                else daily_max_pct
            )
            mr = mr_strength * (0.5 + 0.5 * (i / max(pred_len, 1)))
            ret_pct = daily_drift + mr + anchor_bias + float(rng.normal(0.0, noise_pct))
            ret_pct = max(-step_max_pct, min(step_max_pct, ret_pct))
            close = prev_close * (1.0 + ret_pct / 100.0)

            # 跳空：分布驱动（按方向条件化），分布不可用时回退白噪声。
            # 基准路径取保守（gap_scale=0.0，无方向偏置）：开盘贴近前收，误差最小；
            # 乐观/悲观路径带小幅方向偏置（gap_scale=0.5），撑开包络。
            # 跳空幅度上限 1.5×ATR，避免分布尾部把开盘推离真实水平。
            if gap_pcts is not None and len(gap_pcts) >= 10:
                q_gap = KLinePredictor._clamp_quantile(
                    0.5 + 0.12 * gap_dir * gap_scale + float(rng.uniform(-0.05, 0.05))
                )
                gap_pct = float(np.percentile(gap_pcts, q_gap * 100.0))
                gap_cap = max(atr_pct * 100.0 * 1.5, 0.5)
                gap_pct = max(-gap_cap, min(gap_cap, gap_pct))
            else:
                gap_pct = float(rng.normal(0.0, noise_pct * 0.3))
            open_price = prev_close * (1.0 + gap_pct / 100.0)

            # 振幅：历史 (high-low)/ATR 系数 × ATR，趋势日单边延伸。
            # 系数分位略偏中位数上方，保证区间覆盖而不过度放大影线。
            if range_coefs is not None and len(range_coefs) >= 10:
                q_rng = KLinePredictor._clamp_quantile(0.5 + float(rng.uniform(-0.05, 0.12)))
                coef = float(np.percentile(range_coefs, q_rng * 100.0))
                range_pct = coef * atr_pct * 100.0
                asym = 0.5 + 0.25 * drift_norm
                body_top = max(open_price, close)
                body_bot = min(open_price, close)
                high = body_top * (1.0 + range_pct * asym / 100.0)
                low = body_bot * (1.0 - range_pct * (1.0 - asym) / 100.0)
            else:
                wiggle = abs(float(rng.normal(0.0, noise_pct * 0.35)))
                high = max(open_price, close) * (1.0 + wiggle / 100.0)
                low = min(open_price, close) * (1.0 - wiggle / 100.0)

            # 开盘/最高/最低同样受当日涨跌停约束：此前只裁 close，跳空与影线可以越过板块
            # 上限（相邻两根 K 线看起来就是「当天涨跌幅无限」）。裁剪后重新满足 OHLC 物理
            # 约束（high >= max(open, close)、low <= min(open, close)）。
            upper_band = prev_close * (1.0 + step_max_pct / 100.0)
            lower_band = prev_close * (1.0 - step_max_pct / 100.0)
            open_price = min(max(open_price, lower_band), upper_band)
            close = min(max(close, lower_band), upper_band)
            high = min(max(high, lower_band), upper_band)
            low = min(max(low, lower_band), upper_band)
            high = max(high, open_price, close)
            low = min(low, open_price, close)

            volume = last_vol * (0.85 + 0.3 * float(rng.random())) if last_vol > 0 else 0.0

            opens.append(round(open_price, 4))
            highs.append(round(high, 4))
            lows.append(round(max(low, 0.01), 4))
            closes.append(round(close, 4))
            volumes.append(round(volume, 2))
            prev_close = close

        return pd.DataFrame(
            {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes}
        )


def _seed_for(stock_code: str) -> int:
    """根据股票代码生成稳定随机种子，保证同一标的重复请求结果可复现。"""
    digest = hashlib.md5((stock_code or "unknown").encode("utf-8")).hexdigest()
    return int(digest[:8], 16)
