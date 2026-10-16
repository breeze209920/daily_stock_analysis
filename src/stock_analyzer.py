# -*- coding: utf-8 -*-
"""
===================================
趋势交易分析器 - 基于用户交易理念
===================================

交易理念核心原则：
1. 严进策略 - 不追高，追求每笔交易成功率
2. 趋势交易 - MA5>MA10>MA20 多头排列，顺势而为
3. 效率优先 - 关注筹码结构好的股票
4. 买点偏好 - 在 MA5/MA10 附近回踩买入

技术标准：
- 多头排列：MA5 > MA10 > MA20
- 乖离率：(Close - MA5) / MA5 < 5%（不追高）
- 量能形态：缩量回调优先
"""

import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.config import get_config
from src.schemas.decision_scale import signal_key_for_score
from src.utils.data_processing import assign_columns
from src.utils.duckdb_read import open_duckdb_readonly

# ``macd`` / ``atr`` 保留为 canonical 绑定：test_metric_convergence 会断言
# ``src.stock_analyzer.macd is indicators.macd``、源码内不得再有第二份公式。
# 实际计算改由 src.utils.shared_indicators 统一委托（跨阶段复用，见该模块说明）。
from src.utils.indicators import atr, macd, wilder_rsi  # noqa: F401
from src.utils.shared_indicators import shared_atr, shared_macd, shared_rolling_mean

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"

# 「次新/新上市」判定阈值（交易日数），仅用于个股分析的「次新开板」场景。
# 口径说明（三者互不相同，勿混用）：
# - 本阈值 60 个交易日 ≈ 3 个月，对应上市初期的开板博弈期；
# - 回测股票池的 NEW_STOCK_DAYS = 250（约一年）「次新股」排除口径；
# - 新股系统的「上市后 5 个交易日无涨跌幅期」口径。
RECENTLY_LISTED_MAX_TRADING_DAYS = 60

# ── 形态识别的「历史列映射」开关 ────────────────────────────────────────────
# 背景：原实现在取第 2/3 根 K 线时写的是
#     o1, c1, h1, l1 = (float(p1[col]) for col in ('open', 'high', 'low', 'close'))
# 变量名是 o/c/h/l，列的取用顺序却是 open/**high**/**low**/close —— 于是 c1 实际拿到
# high、h1 拿到 low、l1 拿到 close。下游 `body1 = abs(c1 - o1)` 算的其实是 |high−open|，
# 吞没判定的 `c1 < o1` 变成 `high[-2] < open[-2]`（数学上几乎恒为假），**导致
# 「看涨/看跌吞没」「平底/平顶」在原实现里基本永远不会触发**。
# 修正后这些形态开始正常触发：真实数据上约 12% 标的的 candle_pattern / candle_bias 会变
# （实测 40 只沪深样本中 5 只）。
#
# 默认使用**修正后**的映射；置 DSA_CANDLE_LEGACY_MAP=1（或 set_legacy_candle_map(True)）
# 可切回原行为，用于 rollback 与真实数据 A/B 复核。
_USE_LEGACY_CANDLE_MAP = os.getenv("DSA_CANDLE_LEGACY_MAP", "0").strip().lower() in (
    "1", "true", "yes", "on",
)


def set_legacy_candle_map(flag: bool) -> None:
    """切换形态识别的列映射：True = 历史（有 bug 的）映射，False = 修正后（默认）。"""
    global _USE_LEGACY_CANDLE_MAP
    _USE_LEGACY_CANDLE_MAP = bool(flag)


def is_legacy_candle_map() -> bool:
    """当前是否使用历史列映射。"""
    return _USE_LEGACY_CANDLE_MAP


def _warehouse_path() -> Path:
    """日线仓库路径（MARKET_QUANT_WAREHOUSE_PATH 可覆盖，与 market_quant_service 一致）。"""
    raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
    path = Path(raw) if raw else DEFAULT_WAREHOUSE_PATH
    return path if path.is_absolute() else ROOT / path


class TrendStatus(Enum):
    """趋势状态枚举"""
    STRONG_BULL = "强势多头"      # MA5 > MA10 > MA20，且间距扩大
    BULL = "多头排列"             # MA5 > MA10 > MA20
    WEAK_BULL = "弱势多头"        # MA5 > MA10，但 MA10 < MA20
    CONSOLIDATION = "盘整"        # 均线缠绕
    WEAK_BEAR = "弱势空头"        # MA5 < MA10，但 MA10 > MA20
    BEAR = "空头排列"             # MA5 < MA10 < MA20
    STRONG_BEAR = "强势空头"      # MA5 < MA10 < MA20，且间距扩大


class VolumeStatus(Enum):
    """量能状态枚举"""
    HEAVY_VOLUME_UP = "放量上涨"       # 量价齐升
    HEAVY_VOLUME_DOWN = "放量下跌"     # 放量杀跌
    SHRINK_VOLUME_UP = "缩量上涨"      # 无量上涨
    SHRINK_VOLUME_DOWN = "缩量回调"    # 缩量回调（好）
    NORMAL = "量能正常"


class TurnoverStatus(Enum):
    """换手率区间枚举"""
    PANIC = "恐慌出逃区间"        # > 50%
    ULTRA_HIGH = "超高风险区间"   # 25% ~ 50%
    HIGH = "高活跃度区间"         # 8% ~ 25%
    MEDIUM = "中度活跃区间"       # 3% ~ 8%
    LOW = "低活跃区间"            # 1% ~ 3%
    DEAD = "死寂区间"             # < 1%


@dataclass
class TurnoverAnalysisResult:
    """换手率分析结果"""
    turnover_rate: float
    status: TurnoverStatus
    scenario: str = ""       # 实战应用场景判定
    action_advice: str = ""  # 操作策略
    description: str = ""    # 市场含义描述

    def to_dict(self) -> Dict[str, Any]:
        return {
            'turnover_rate': self.turnover_rate,
            'status': self.status.value,
            'scenario': self.scenario,
            'action_advice': self.action_advice,
            'description': self.description,
        }


class BuySignal(Enum):
    """买入信号枚举"""
    STRONG_BUY = "强烈买入"       # 多条件满足
    BUY = "买入"                  # 基本条件满足
    HOLD = "持有"                 # 已持有可继续
    WAIT = "观望"                 # 等待更好时机
    SELL = "卖出"                 # 趋势转弱
    STRONG_SELL = "强烈卖出"      # 趋势破坏


class MACDStatus(Enum):
    """MACD状态枚举"""
    GOLDEN_CROSS_ZERO = "零轴上金叉"      # DIF上穿DEA，且在零轴上方
    GOLDEN_CROSS = "金叉"                # DIF上穿DEA
    BULLISH = "多头"                    # DIF>DEA>0
    CROSSING_UP = "上穿零轴"             # DIF上穿零轴
    CROSSING_DOWN = "下穿零轴"           # DIF下穿零轴
    BEARISH = "空头"                    # DIF<DEA<0
    DEATH_CROSS = "死叉"                # DIF下穿DEA


class RSIStatus(Enum):
    """RSI状态枚举"""
    OVERBOUGHT = "超买"        # RSI > 70
    STRONG_BUY = "强势买入"    # 50 < RSI < 70
    NEUTRAL = "中性"          # 40 <= RSI <= 60
    WEAK = "弱势"             # 30 < RSI < 40
    OVERSOLD = "超卖"         # RSI < 30


@dataclass
class TrendAnalysisResult:
    """趋势分析结果"""
    code: str

    # 趋势判断
    trend_status: TrendStatus = TrendStatus.CONSOLIDATION
    ma_alignment: str = ""           # 均线排列描述
    trend_strength: float = 0.0      # 趋势强度 0-100

    # 均线数据
    ma5: float = 0.0
    ma10: float = 0.0
    ma20: float = 0.0
    ma60: float = 0.0
    current_price: float = 0.0

    # ── 操盘五大规则评估（MA5 Playbook）──────────────────────────────────────
    # 规则①：近N日内是否出现过涨幅≥5%的大阳线
    has_big_yang: bool = False
    big_yang_pct: float = 0.0        # 最近大阳线的涨幅
    big_yang_days_ago: int = -1      # 距今多少日（-1=无）

    # 规则②：是否处于"大阳线后回落触碰MA5"的绝佳买点
    is_ma5_pullback_buy: bool = False

    # 规则③：是否"向上远离MA5过大"（需卖出一半）
    is_far_from_ma5: bool = False

    # 规则④：是否"收盘跌破MA5"（减仓信号）
    is_below_ma5: bool = False

    # 规则⑤：跌破MA5后连续几日未站回（清仓信号）
    days_below_ma5: int = 0          # 连续跌破天数 ≥3 → 清仓

    # 综合操盘信号
    playbook_action: str = "观望"    # 买入/持有/减半/清仓/禁止/观望
    playbook_reason: str = ""

    # 乖离率（与 MA5 的偏离度）
    bias_ma5: float = 0.0            # (Close - MA5) / MA5 * 100
    bias_ma10: float = 0.0
    bias_ma20: float = 0.0

    # 量能分析
    volume_status: VolumeStatus = VolumeStatus.NORMAL
    volume_ratio_5d: float = 0.0     # 当日成交量/5日均量
    volume_trend: str = ""           # 量能趋势描述

    # 支撑压力
    support_ma5: bool = False        # MA5 是否构成支撑
    support_ma10: bool = False       # MA10 是否构成支撑
    resistance_levels: List[float] = field(default_factory=list)
    support_levels: List[float] = field(default_factory=list)

    # MACD 指标
    macd_dif: float = 0.0          # DIF 快线
    macd_dea: float = 0.0          # DEA 慢线
    macd_bar: float = 0.0           # MACD 柱状图
    macd_status: MACDStatus = MACDStatus.BULLISH
    macd_signal: str = ""            # MACD 信号描述

    # RSI 指标
    rsi_6: float = 0.0              # RSI(6) 短期
    rsi_12: float = 0.0             # RSI(12) 中期
    rsi_24: float = 0.0             # RSI(24) 长期
    rsi_status: RSIStatus = RSIStatus.NEUTRAL
    rsi_signal: str = ""              # RSI 信号描述

    # 波动率（ATR）
    atr: float = 0.0               # ATR(14) 真实波幅均值
    atr_pct: float = 0.0           # ATR/现价（%），波动率水平

    # 动量与价格位置特征
    momentum_5: float = 0.0        # 近5日涨跌幅（%）
    momentum_10: float = 0.0       # 近10日涨跌幅（%）
    momentum_20: float = 0.0       # 近20日涨跌幅（%）
    price_position_20: float = 0.0 # 现价在近20日高低区间的位置 0-1
    price_position_120: float = 0.5 # 现价在近120日高低区间的位置 0-1
    volume_trend_3d: float = 0.0   # 近3日均量 / 近20日均量

    # 换手率分析
    turnover_result: Optional['TurnoverAnalysisResult'] = None

    # K线形态识别
    candle_pattern: str = ""       # 形态名称（如：看涨吞没 / 锤头线）
    candle_bias: str = "中性"      # 形态偏向：看涨 / 看跌 / 中性

    # 指标背离
    macd_divergence: str = ""      # MACD 顶背离 / 底背离 / 空
    rsi_divergence: str = ""       # RSI 顶背离 / 底背离 / 空

    # 买入信号
    buy_signal: BuySignal = BuySignal.WAIT
    signal_score: int = 0            # 综合评分 0-100
    signal_reasons: List[str] = field(default_factory=list)
    risk_factors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'trend_status': self.trend_status.value,
            'ma_alignment': self.ma_alignment,
            'trend_strength': self.trend_strength,
            'ma5': self.ma5,
            'ma10': self.ma10,
            'ma20': self.ma20,
            'ma60': self.ma60,
            'current_price': self.current_price,
            'bias_ma5': self.bias_ma5,
            'bias_ma10': self.bias_ma10,
            'bias_ma20': self.bias_ma20,
            'volume_status': self.volume_status.value,
            'volume_ratio_5d': self.volume_ratio_5d,
            'volume_trend': self.volume_trend,
            'support_ma5': self.support_ma5,
            'support_ma10': self.support_ma10,
            'buy_signal': self.buy_signal.value,
            'signal_score': self.signal_score,
            'signal_reasons': self.signal_reasons,
            'risk_factors': self.risk_factors,
            'macd_dif': self.macd_dif,
            'macd_dea': self.macd_dea,
            'macd_bar': self.macd_bar,
            'macd_status': self.macd_status.value,
            'macd_signal': self.macd_signal,
            'atr': self.atr,
            'atr_pct': self.atr_pct,
            'momentum_5': self.momentum_5,
            'momentum_10': self.momentum_10,
            'momentum_20': self.momentum_20,
            'price_position_20': self.price_position_20,
            'volume_trend_3d': self.volume_trend_3d,
            'candle_pattern': self.candle_pattern,
            'candle_bias': self.candle_bias,
            'macd_divergence': self.macd_divergence,
            'rsi_divergence': self.rsi_divergence,
            'rsi_6': self.rsi_6,
            'rsi_12': self.rsi_12,
            'rsi_24': self.rsi_24,
            'rsi_status': self.rsi_status.value,
            'rsi_signal': self.rsi_signal,
            # 操盘规则
            'has_big_yang': self.has_big_yang,
            'big_yang_pct': self.big_yang_pct,
            'big_yang_days_ago': self.big_yang_days_ago,
            'is_ma5_pullback_buy': self.is_ma5_pullback_buy,
            'is_far_from_ma5': self.is_far_from_ma5,
            'is_below_ma5': self.is_below_ma5,
            'days_below_ma5': self.days_below_ma5,
            'playbook_action': self.playbook_action,
            'playbook_reason': self.playbook_reason,
            'price_position_120': self.price_position_120,
            'turnover_result': self.turnover_result.to_dict() if self.turnover_result else None,
        }


class StockTrendAnalyzer:
    """
    股票趋势分析器

    基于用户交易理念实现：
    1. 趋势判断 - MA5>MA10>MA20 多头排列
    2. 乖离率检测 - 不追高，偏离 MA5 超过 5% 不买
    3. 量能分析 - 偏好缩量回调
    4. 买点识别 - 回踩 MA5/MA10 支撑
    5. MACD 指标 - 趋势确认和金叉死叉信号
    6. RSI 指标 - 超买超卖判断
    """

    # 交易参数配置（BIAS_THRESHOLD 从 Config 读取，见 _generate_signal）
    VOLUME_SHRINK_RATIO = 0.7   # 缩量判断阈值（当日量/5日均量）
    VOLUME_HEAVY_RATIO = 1.5    # 放量判断阈值
    MA_SUPPORT_TOLERANCE = 0.02  # MA 支撑判断容忍度（2%）

    # MACD 参数（已锁定 10-20-7，与 src.utils.indicators.macd 默认值一致）
    MACD_FAST = 10              # 快线周期
    MACD_SLOW = 20             # 慢线周期
    MACD_SIGNAL = 7             # 信号线周期

    # RSI 参数
    RSI_SHORT = 6               # 短期RSI周期
    RSI_MID = 12               # 中期RSI周期
    RSI_LONG = 24              # 长期RSI周期
    RSI_OVERBOUGHT = 70        # 超买阈值
    RSI_OVERSOLD = 30          # 超卖阈值

    # ATR（真实波幅均值）参数
    ATR_PERIOD = 14              # ATR 周期（Wilder 平滑）

    # K线形态识别参数
    PATTERN_BODY_MIN_PCT = 3.0   # 大阳/大阴线实体涨幅门槛（%）
    DOJI_BODY_RANGE_RATIO = 0.1  # 十字星：实体/振幅上限
    SHADOW_BODY_RATIO = 2.0      # 锤头/射击之星：影线/实体倍数

    # 背离检测参数
    DIVERGENCE_LOOKBACK = 30     # 背离检测窗口（根K线）
    DIVERGENCE_MIN_SWING_PCT = 0.8  # 摆动点最小幅度（%），过滤噪声

    def __init__(self):
        """初始化分析器"""
        # 次新判定缓存：上市交易日数表（code → 上市以来第几个交易日），首次使用时懒加载。
        # 数据来自真实上市日 × 市场日历，与新股系统同源；取不到时按「未知」处理。
        self._listing_days_cache: Optional[Dict[str, int]] = None

    def analyze(
        self,
        df: pd.DataFrame,
        code: str,
        current_turnover: Optional[float] = None,
        volume_ratio: Optional[float] = None,
    ) -> TrendAnalysisResult:
        """
        分析股票趋势
        
        Args:
            df: 包含 OHLCV 数据的 DataFrame
            code: 股票代码
            current_turnover: 实时换手率（从 realtime_quote 传入）
            volume_ratio: 实时量比（从 realtime_quote 传入，用于换手×量比交叉判定）
            
        Returns:
            TrendAnalysisResult 分析结果
        """
        result = TrendAnalysisResult(code=code)

        if df is None or df.empty or len(df) < 20:
            logger.warning(f"{code} 数据不足，无法进行趋势分析")
            result.risk_factors.append("数据不足，无法完成分析")
            return result

        # 确保数据按日期排序（已升序时跳过 sort/reset 的整帧拷贝；后续全部按位置取值）
        if not df['date'].is_monotonic_increasing:
            df = df.sort_values('date').reset_index(drop=True)

        # 一次性算齐并取成 float64 ndarray 缓冲（含 MA/MACD/RSI/ATR）。
        # 旧路径分两步：先把 11 个指标列 concat 进整帧（实测 591µs），再逐列 to_numpy 取回；
        # 而下方 10 个消费方全部按位置读 ndarray，那张整帧无人使用——故直接组装数组。
        arr = self._analysis_arrays(df)

        # 获取最新数据
        result.current_price = float(arr['close'][-1])
        result.ma5 = float(arr['MA5'][-1])
        result.ma10 = float(arr['MA10'][-1])
        result.ma20 = float(arr['MA20'][-1])
        result.ma60 = float(arr['MA60'][-1])
        result.atr = float(arr['ATR'][-1])
        result.atr_pct = round(result.atr / result.current_price * 100, 2) if result.current_price > 0 else 0.0
        self._calculate_momentum_features(arr, result)

        # 1. 趋势判断
        self._analyze_trend(arr, result)

        # 2. 乖离率计算
        self._calculate_bias(result)

        # 3. 量能分析
        self._analyze_volume(arr, result)

        # 4. 支撑压力分析
        self._analyze_support_resistance(arr, result)

        # 5. MACD 分析
        self._analyze_macd(arr, result)

        # 6. RSI 分析
        self._analyze_rsi(arr, result)

        # 7. K线形态识别
        self._analyze_candlestick(arr, result)

        # 8. 指标背离检测（MACD / RSI）
        self._analyze_divergence(arr, result)

        # 9. 生成买入信号
        self._generate_signal(result)

        # 10. 操盘五大规则评估（MA5 Playbook）
        self._evaluate_playbook(arr, result)

        # 11. 换手率及实战场景分析
        if current_turnover is not None:
            self._analyze_turnover(df, result, current_turnover, volume_ratio)

        return result

    def _indicator_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """MA / MACD / RSI / ATR 共 11 个指标列（未转 ndarray）。

        公式与列名逐字不变，只是把「先算齐、再落盘」拆开，让数组路径
        （:meth:`_analysis_arrays`）与落盘路径（:meth:`_calculate_indicators`）共用同一份产出。
        """
        columns: Dict[str, Any] = {}
        columns.update(self._ma_columns(df))
        columns.update(self._macd_columns(df))
        columns.update(self._rsi_columns(df))
        columns.update(self._atr_columns(df))
        return columns

    def _calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """把 11 个指标列一次性写入并返回新帧（兼容入口；``analyze`` 热路径已不走这里）。

        旧实现由 ``_calculate_mas/_calculate_macd/_calculate_rsi/_calculate_atr`` 各自
        ``assign_columns``，每次都 ``pd.concat`` 整个（且不断变宽的）DataFrame——
        4 次拼接实测 ~4ms，而指标本身的算术只占 ~1.2ms。这里先算齐所有列再落一次盘，
        公式与列名逐字不变，仅减少整帧拷贝次数。
        """
        return assign_columns(df, self._indicator_columns(df))

    # 分析阶段的输入列（直接取自入参 df）与派生列（由 _indicator_columns 产出）；
    # 二者合起来就是 _analysis_arrays 的 16 个键。
    _RAW_ANALYSIS_COLUMNS: Tuple[str, ...] = ('open', 'high', 'low', 'close', 'volume')
    _ANALYSIS_COLUMNS: Tuple[str, ...] = _RAW_ANALYSIS_COLUMNS + (
        'MA5', 'MA10', 'MA20', 'MA60',
        'MACD_DIF', 'MACD_DEA', 'MACD_BAR', 'ATR',
        'RSI_6', 'RSI_12', 'RSI_24',
    )

    def _analysis_arrays(self, df: pd.DataFrame) -> Dict[str, np.ndarray]:
        """算齐分析所需的 16 列 float64 ndarray，**不构造 DataFrame**。

        旧写法在分析子方法里逐处 ``df.iloc[-1]`` / ``df[col].iloc[-1]``，每次都要构造
        Series（一行 ~82µs、一列 ~21µs）。这里一次性取齐（原始 5 列 ~0.1ms + 派生 11 列），
        之后所有标量/尾部窗口读取都是裸 ndarray 索引（~0.3µs）。
        """
        arrays = {col: df[col].to_numpy(dtype=float) for col in self._RAW_ANALYSIS_COLUMNS}
        arrays.update(
            {
                name: np.asarray(values, dtype=float)
                for name, values in self._indicator_columns(df).items()
            }
        )
        return arrays

    def _ma_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """MA5 / MA10 / MA20 / MA60 四列（numpy rolling，见 src.utils.indicators）。

        走 shared_rolling_mean：MA5/10/20 与 kline_predictor、trend_factors 的
        同参数计算**逐位一致**，按内容记忆化后只算一次（MA60 的 min_periods 口径与
        kline_predictor 不同，落在各自独立的 key 上，语义不变）。
        """
        closes = df['close'].to_numpy(dtype=float)
        ma5 = shared_rolling_mean(closes, 5)
        ma10 = shared_rolling_mean(closes, 10)
        ma20 = shared_rolling_mean(closes, 20)
        # 数据不足时使用 MA20 替代
        ma60 = shared_rolling_mean(closes, 60) if len(df) >= 60 else ma20
        return {'MA5': ma5, 'MA10': ma10, 'MA20': ma20, 'MA60': ma60}

    def _calculate_mas(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算均线"""
        return assign_columns(df, self._ma_columns(df))

    def _macd_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """MACD 三列：DIF / DEA / BAR（柱为 ×2 的国内行情软件口径）。"""
        # 计算口径见 src.utils.indicators.macd；与 kline_predictor 的同参数计算逐位一致，
        # 故统一走 shared_macd 只算一次（柱为 ×2 的国内行情软件口径）
        dif, dea, hist = shared_macd(
            df['close'], fast=self.MACD_FAST, slow=self.MACD_SLOW, signal=self.MACD_SIGNAL
        )
        return {'MACD_DIF': dif, 'MACD_DEA': dea, 'MACD_BAR': hist}

    def _calculate_macd(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 MACD 指标

        公式：
        - EMA(10)：10日指数移动平均
        - EMA(20)：20日指数移动平均
        - DIF = EMA(10) - EMA(20)
        - DEA = EMA(DIF, 7)
        - MACD = (DIF - DEA) * 2
        """
        return assign_columns(df, self._macd_columns(df))

    def _rsi_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """RSI_{6,12,24} 三列。"""
        close = df['close']
        return {
            f'RSI_{period}': wilder_rsi(close, period)
            for period in (self.RSI_SHORT, self.RSI_MID, self.RSI_LONG)
        }

    def _calculate_rsi(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算 RSI 指标（Wilder's EMA / SMMA 口径）

        实现委托到 ``src.utils.indicators.wilder_rsi``：报告链路与告警链路
        必须共用同一份公式，此前两份实现逐行重复，任一处改动都会让两边悄悄分叉。
        周期取 RSI_SHORT / RSI_MID / RSI_LONG（6 / 12 / 24），列名为 ``RSI_{period}``。
        """
        return assign_columns(df, self._rsi_columns(df))

    def _analyze_trend(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        分析趋势状态
        
        核心逻辑：判断均线排列和趋势强度
        """
        ma5, ma10, ma20 = result.ma5, result.ma10, result.ma20
        n = arr['close'].shape[0]
        # 与旧 ``df.iloc[-5] if len(df) >= 5 else df.iloc[-1]`` 同义
        pi = -5 if n >= 5 else -1
        prev_ma5 = arr['MA5'][pi]
        prev_ma20 = arr['MA20'][pi]

        # 判断均线排列
        if ma5 > ma10 > ma20:
            # 检查间距是否在扩大（强势）
            prev_spread = (prev_ma5 - prev_ma20) / prev_ma20 * 100 if prev_ma20 > 0 else 0
            curr_spread = (ma5 - ma20) / ma20 * 100 if ma20 > 0 else 0

            if curr_spread > prev_spread and curr_spread > 5:
                result.trend_status = TrendStatus.STRONG_BULL
                result.ma_alignment = "强势多头排列，均线发散上行"
                result.trend_strength = 90
            else:
                result.trend_status = TrendStatus.BULL
                result.ma_alignment = "多头排列 MA5>MA10>MA20"
                result.trend_strength = 75

        elif ma5 > ma10 and ma10 <= ma20:
            result.trend_status = TrendStatus.WEAK_BULL
            result.ma_alignment = "弱势多头，MA5>MA10 但 MA10≤MA20"
            result.trend_strength = 55

        elif ma5 < ma10 < ma20:
            prev_spread = (prev_ma20 - prev_ma5) / prev_ma5 * 100 if prev_ma5 > 0 else 0
            curr_spread = (ma20 - ma5) / ma5 * 100 if ma5 > 0 else 0

            if curr_spread > prev_spread and curr_spread > 5:
                result.trend_status = TrendStatus.STRONG_BEAR
                result.ma_alignment = "强势空头排列，均线发散下行"
                result.trend_strength = 10
            else:
                result.trend_status = TrendStatus.BEAR
                result.ma_alignment = "空头排列 MA5<MA10<MA20"
                result.trend_strength = 25

        elif ma5 < ma10 and ma10 >= ma20:
            result.trend_status = TrendStatus.WEAK_BEAR
            result.ma_alignment = "弱势空头，MA5<MA10 但 MA10≥MA20"
            result.trend_strength = 40

        else:
            result.trend_status = TrendStatus.CONSOLIDATION
            result.ma_alignment = "均线缠绕，趋势不明"
            result.trend_strength = 50

    def _calculate_bias(self, result: TrendAnalysisResult) -> None:
        """
        计算乖离率
        
        乖离率 = (现价 - 均线) / 均线 * 100%
        
        严进策略：乖离率超过 5% 不追高
        """
        price = result.current_price

        if result.ma5 > 0:
            result.bias_ma5 = (price - result.ma5) / result.ma5 * 100
        if result.ma10 > 0:
            result.bias_ma10 = (price - result.ma10) / result.ma10 * 100
        if result.ma20 > 0:
            result.bias_ma20 = (price - result.ma20) / result.ma20 * 100

    def _analyze_volume(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        分析量能
        
        偏好：缩量回调 > 放量上涨 > 缩量上涨 > 放量下跌
        """
        volume = arr['volume']
        close = arr['close']
        if close.shape[0] < 5:
            return

        vol_5d_avg = volume[-6:-1].mean()

        if vol_5d_avg > 0:
            result.volume_ratio_5d = float(volume[-1]) / vol_5d_avg

        # 判断价格变化
        prev_close = close[-2]
        price_change = (close[-1] - prev_close) / prev_close * 100

        # 量能状态判断
        if result.volume_ratio_5d >= self.VOLUME_HEAVY_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_UP
                result.volume_trend = "放量上涨，多头力量强劲"
            else:
                result.volume_status = VolumeStatus.HEAVY_VOLUME_DOWN
                result.volume_trend = "放量下跌，注意风险"
        elif result.volume_ratio_5d <= self.VOLUME_SHRINK_RATIO:
            if price_change > 0:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_UP
                result.volume_trend = "缩量上涨，上攻动能不足"
            else:
                result.volume_status = VolumeStatus.SHRINK_VOLUME_DOWN
                result.volume_trend = "缩量回调，洗盘特征明显（好）"
        else:
            result.volume_status = VolumeStatus.NORMAL
            result.volume_trend = "量能正常"

    def _analyze_support_resistance(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        分析支撑压力位
        
        买点偏好：回踩 MA5/MA10 获得支撑
        """
        price = result.current_price

        # 检查是否在 MA5 附近获得支撑
        if result.ma5 > 0:
            ma5_distance = abs(price - result.ma5) / result.ma5
            if ma5_distance <= self.MA_SUPPORT_TOLERANCE and price >= result.ma5:
                result.support_ma5 = True
                result.support_levels.append(result.ma5)

        # 检查是否在 MA10 附近获得支撑
        if result.ma10 > 0:
            ma10_distance = abs(price - result.ma10) / result.ma10
            if ma10_distance <= self.MA_SUPPORT_TOLERANCE and price >= result.ma10:
                result.support_ma10 = True
                if result.ma10 not in result.support_levels:
                    result.support_levels.append(result.ma10)

        # MA20 作为重要支撑
        if result.ma20 > 0 and price >= result.ma20:
            result.support_levels.append(result.ma20)

        # 近期高点作为压力
        high = arr['high']
        if high.shape[0] >= 20:
            recent_high = float(high[-20:].max())
            if recent_high > price:
                result.resistance_levels.append(recent_high)

    def _analyze_macd(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        分析 MACD 指标

        核心信号：
        - 零轴上金叉：最强买入信号
        - 金叉：DIF 上穿 DEA
        - 死叉：DIF 下穿 DEA
        """
        dif = arr['MACD_DIF']
        if dif.shape[0] < self.MACD_SLOW:
            result.macd_signal = "数据不足"
            return

        dea = arr['MACD_DEA']

        # 获取 MACD 数据
        result.macd_dif = float(dif[-1])
        result.macd_dea = float(dea[-1])
        result.macd_bar = float(arr['MACD_BAR'][-1])

        # 判断金叉死叉
        prev_dif_dea = dif[-2] - dea[-2]
        curr_dif_dea = result.macd_dif - result.macd_dea

        # 金叉：DIF 上穿 DEA
        is_golden_cross = prev_dif_dea <= 0 and curr_dif_dea > 0

        # 死叉：DIF 下穿 DEA
        is_death_cross = prev_dif_dea >= 0 and curr_dif_dea < 0

        # 零轴穿越
        prev_zero = dif[-2]
        curr_zero = result.macd_dif
        is_crossing_up = prev_zero <= 0 and curr_zero > 0
        is_crossing_down = prev_zero >= 0 and curr_zero < 0

        # 判断 MACD 状态
        if is_golden_cross and curr_zero > 0:
            result.macd_status = MACDStatus.GOLDEN_CROSS_ZERO
            result.macd_signal = "⭐ 零轴上金叉，强烈买入信号！"
        elif is_crossing_up:
            result.macd_status = MACDStatus.CROSSING_UP
            result.macd_signal = "⚡ DIF上穿零轴，趋势转强"
        elif is_golden_cross:
            result.macd_status = MACDStatus.GOLDEN_CROSS
            result.macd_signal = "✅ 金叉，趋势向上"
        elif is_death_cross:
            result.macd_status = MACDStatus.DEATH_CROSS
            result.macd_signal = "❌ 死叉，趋势向下"
        elif is_crossing_down:
            result.macd_status = MACDStatus.CROSSING_DOWN
            result.macd_signal = "⚠️ DIF下穿零轴，趋势转弱"
        elif result.macd_dif > 0 and result.macd_dea > 0:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = "✓ 多头排列，持续上涨"
        elif result.macd_dif < 0 and result.macd_dea < 0:
            result.macd_status = MACDStatus.BEARISH
            result.macd_signal = "⚠ 空头排列，持续下跌"
        else:
            result.macd_status = MACDStatus.BULLISH
            result.macd_signal = " MACD 中性区域"

    def _analyze_rsi(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        分析 RSI 指标

        核心判断：
        - RSI > 70：超买，谨慎追高
        - RSI < 30：超卖，关注反弹
        - 40-60：中性区域
        """
        rsi_short = arr[f'RSI_{self.RSI_SHORT}']
        if rsi_short.shape[0] < self.RSI_LONG:
            result.rsi_signal = "数据不足"
            return

        # 获取 RSI 数据
        result.rsi_6 = float(rsi_short[-1])
        result.rsi_12 = float(arr[f'RSI_{self.RSI_MID}'][-1])
        result.rsi_24 = float(arr[f'RSI_{self.RSI_LONG}'][-1])

        # 以中期 RSI(12) 为主进行判断
        rsi_mid = result.rsi_12

        # 判断 RSI 状态
        if rsi_mid > self.RSI_OVERBOUGHT:
            result.rsi_status = RSIStatus.OVERBOUGHT
            result.rsi_signal = f"⚠️ RSI超买({rsi_mid:.1f}>70)，短期回调风险高"
        elif rsi_mid > 60:
            result.rsi_status = RSIStatus.STRONG_BUY
            result.rsi_signal = f"✅ RSI强势({rsi_mid:.1f})，多头力量充足"
        elif rsi_mid >= 40:
            result.rsi_status = RSIStatus.NEUTRAL
            result.rsi_signal = f" RSI中性({rsi_mid:.1f})，震荡整理中"
        elif rsi_mid >= self.RSI_OVERSOLD:
            result.rsi_status = RSIStatus.WEAK
            result.rsi_signal = f"⚡ RSI弱势({rsi_mid:.1f})，关注反弹"
        else:
            result.rsi_status = RSIStatus.OVERSOLD
            result.rsi_signal = f"⭐ RSI超卖({rsi_mid:.1f}<30)，反弹机会大"

    def _atr_columns(self, df: pd.DataFrame) -> Dict[str, Any]:
        """ATR 一列（Wilder 平滑口径）。

        与 kline_predictor / volatility_factors / grid_strategy 的 ATR(14) 同源同参，
        走 shared_atr 只算一次。
        """
        return {'ATR': shared_atr(df['high'], df['low'], df['close'], self.ATR_PERIOD)}

    def _calculate_atr(self, df: pd.DataFrame) -> pd.DataFrame:
        """计算 ATR（Wilder 平滑口径），实现委托到 ``src.utils.indicators.atr``。

        TR = max(high-low, |high-prev_close|, |low-prev_close|)
        ATR = TR 的 Wilder EMA（alpha=1/period），period 取 ``self.ATR_PERIOD``
        """
        return assign_columns(df, self._atr_columns(df))

    def _calculate_momentum_features(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """动量 / 价格位置 / 量能趋势特征（供预测、回测与评估使用）。"""
        close = arr['close']
        n = close.shape[0]
        last_close = float(close[-1])
        if n >= 6 and close[-6] > 0:
            result.momentum_5 = round((last_close / float(close[-6]) - 1) * 100, 2)
        if n >= 11 and close[-11] > 0:
            result.momentum_10 = round((last_close / float(close[-11]) - 1) * 100, 2)
        if n >= 21 and close[-21] > 0:
            result.momentum_20 = round((last_close / float(close[-21]) - 1) * 100, 2)
        low = arr['low']
        high = arr['high']
        if n >= 20:
            lo20 = float(low[-20:].min())
            hi20 = float(high[-20:].max())
            if hi20 > lo20:
                result.price_position_20 = round((last_close - lo20) / (hi20 - lo20), 4)

        # 120日价格位置（如果不足120日则用全部天数）
        lookback_120 = min(n, 120)
        if lookback_120 >= 20:
            lo120 = float(low[-lookback_120:].min())
            hi120 = float(high[-lookback_120:].max())
            if hi120 > lo120:
                result.price_position_120 = round((last_close - lo120) / (hi120 - lo120), 4)

        volume = arr['volume']
        if n >= 20:
            v3 = float(volume[-3:].mean())
            v20 = float(volume[-20:].mean())
            if v20 > 0:
                result.volume_trend_3d = round(v3 / v20, 3)

    def _analyze_turnover(
        self,
        df: pd.DataFrame,
        result: TrendAnalysisResult,
        current_turnover: float,
        volume_ratio: Optional[float] = None,
    ) -> None:
        """
        分析换手率及实战场景

        覆盖五类实战情形：
        1. 3-5%：低位温和换手（主力吸筹初期）
        2. 8-15%：主力大举进场（持有/轻仓跟进，不宜重仓追高）
        3. >25%：高位高换手（出货信号，大阴线强化为见顶）
        4. >50%：主力出逃（果断卖出，不存侥幸）
        5. 次新开板：换手 50%→20% 衰减，热度消退及时离场
        """
        if current_turnover is None or current_turnover <= 0:
            return

        # 换手率分类（>50% 单独划为恐慌出逃档）
        if current_turnover > 50.0:
            status = TurnoverStatus.PANIC
            desc = "超高换手，主力疯狂出逃信号"
        elif current_turnover > 25.0:
            status = TurnoverStatus.ULTRA_HIGH
            desc = "主力出货信号明确"
        elif current_turnover >= 8.0:
            status = TurnoverStatus.HIGH
            desc = "主力资金深度介入"
        elif current_turnover >= 3.0:
            status = TurnoverStatus.MEDIUM
            desc = "主力试盘信号显现"
        elif current_turnover >= 1.0:
            status = TurnoverStatus.LOW
            desc = "处于正常交易范围"
        else:
            status = TurnoverStatus.DEAD
            desc = "无资金关注，缺乏行情基础"

        # 判定实战场景（按信息量优先级：次新开板 > 出逃 > 量比交叉 > 位置场景链）
        scenario = ""
        action_advice = ""

        # 情形⑤：次新开板（上市不足约60个交易日 + 换手≥20%）
        if self._is_recently_listed(df, result.code) and current_turnover >= 20.0:
            scenario = "次新开板高换手（博弈期）"
            action_advice = "开板初期可轻仓博弈；一旦换手率快速萎缩（回落至20%以下），视为热度消退，及时离场"

        # 情形④：超高换手出逃（>50%）
        elif current_turnover > 50.0:
            scenario = "超高换手（主力出逃）"
            action_advice = "果断卖出，不存侥幸，警惕恐慌性抛售引发股价快速崩塌"

        # 量比×换手交叉判定（四条铁律）
        if not action_advice and volume_ratio is not None:
            cross_scenario, cross_advice = self._judge_turnover_volume_cross(
                current_turnover, volume_ratio, result.price_position_120
            )
            if cross_scenario:
                scenario, action_advice = cross_scenario, cross_advice

        # 位置实战场景链（含大阴线强化）
        if not action_advice:
            # 底部低换手：低位盘整 + 换手率<1%
            if result.price_position_120 < 0.3 and status == TurnoverStatus.DEAD:
                scenario = "底部低换手（死股）"
                action_advice = "禁止抄底，避免时间成本浪费"

            # 情形③：高位高换手（>25%）：大阴线强化为见顶信号
            elif result.price_position_120 > 0.8 and status == TurnoverStatus.ULTRA_HIGH:
                if result.candle_pattern == "大阴线":
                    scenario = "高位大阴线高换手（见顶信号）"
                    action_advice = "果断卖出，宁可错过不可做错"
                elif result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
                    scenario = "高位放量高换手（出货确认）"
                    action_advice = "坚决离场，避免成为接盘侠"
                else:
                    scenario = "高位高换手（多空博弈）"
                    action_advice = "保持观望，立即卖出或待明确方向后再入场，避免高位套牢风险"

            # 高位无承接识别：历史高位 + 换手率放大但无新资金（放量滞涨或下跌）
            elif result.price_position_120 > 0.8 and result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
                scenario = "高位无承接（动能衰竭）"
                action_advice = "坚决离场，避免成为接盘侠"

            # 情形①/②：低位高换手吸筹：相对低位 + 换手率3-25%
            elif result.price_position_120 < 0.4 and status in (
                TurnoverStatus.MEDIUM,
                TurnoverStatus.HIGH,
            ):
                if status == TurnoverStatus.MEDIUM:
                    scenario = "低位温和换手（主力吸筹初期）"
                    action_advice = "交易活跃度适中，主力悄悄布局，纳入观察池分批低吸，等待放量确认"
                elif current_turnover <= 15.0:
                    scenario = "低位高换手（主力吸筹）"
                    action_advice = "主力资金大举进场，可持有或轻仓跟进，不宜重仓追高"
                else:
                    scenario = "低位高换手（主力吸筹）"
                    action_advice = "换手率过热，短线核心标的可中线低吸，注意控制节奏"

        # 默认操作策略
        if not action_advice:
            if status == TurnoverStatus.PANIC:
                action_advice = "果断卖出，不存侥幸，警惕恐慌性抛售"
            elif status == TurnoverStatus.ULTRA_HIGH:
                action_advice = "立即卖出，避免高位套牢风险"
            elif status == TurnoverStatus.HIGH:
                action_advice = "把握高赚钱效率机会，密切关注资金动向"
            elif status == TurnoverStatus.MEDIUM:
                action_advice = "纳入观察池，密切关注后续资金动向"
            elif status == TurnoverStatus.LOW:
                action_advice = "无需重点关注，节省盯盘精力"
            elif status == TurnoverStatus.DEAD:
                action_advice = "坚决规避，不参与任何交易"

        result.turnover_result = TurnoverAnalysisResult(
            turnover_rate=current_turnover,
            status=status,
            scenario=scenario,
            action_advice=action_advice,
            description=desc
        )

    def _load_listing_days(self) -> Dict[str, int]:
        """懒加载上市交易日数映射；仓库或辅助表不可用时返回空表。"""
        try:
            path = _warehouse_path()
            if not path.is_file():
                return {}

            from src.services.market_stats_alignment import load_listing_elapsed_days

            con = open_duckdb_readonly(str(path))
            try:
                return load_listing_elapsed_days(con)
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - 辅助表不可用时按「未知」处理
            logger.warning("上市交易日数表加载失败，次新判定将按「未知」处理: %s", exc)
            return {}

    def _listed_trading_days(self, code: str) -> Optional[int]:
        """该股上市以来第几个交易日（含上市首日）；上市日未知/辅助表不可用返回 None。"""
        bare = str(code or "").strip().split(".")[0]
        if not bare:
            return None
        if self._listing_days_cache is None:
            self._listing_days_cache = self._load_listing_days()
        return self._listing_days_cache.get(bare)

    def _is_recently_listed(self, df: pd.DataFrame, code: str = "") -> bool:
        """次新判定：按真实上市交易日数（与新股系统同源），阈值 RECENTLY_LISTED_MAX_TRADING_DAYS。

        此前用「仓库 K 线根数」近似上市天数：仓库覆盖不足时，只入库 1~2 根 K 线的老股会被
        误判成次新开板。现在上市日不可得时返回 False（不判定为次新），而不是继续猜。
        df 参数保留仅为兼容既有调用签名。
        """
        days = self._listed_trading_days(code) if code else None
        if days is None:
            return False
        return 0 < days < RECENTLY_LISTED_MAX_TRADING_DAYS

    def _judge_turnover_volume_cross(
        self,
        turnover: float,
        volume_ratio: float,
        price_position: float,
    ) -> Tuple[str, str]:
        """换手率×量比交叉判定（四条铁律），口径统一见 turnover_volume_rules。"""
        from src.services.quant.turnover_volume_rules import judge_turnover_volume_cross
        return judge_turnover_volume_cross(turnover, volume_ratio, price_position)

    def _analyze_candlestick(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """K线形态识别。

        单根形态：大阳线 / 大阴线 / 十字星 / 锤头线 / 射击之星；
        组合形态：早晨之星 / 黄昏之星 / 看涨吞没 / 看跌吞没 / 三连阳 / 三连阴。
        输出 result.candle_pattern（形态名）与 result.candle_bias（看涨/看跌/中性）。
        """
        opened = arr['open']
        high = arr['high']
        low = arr['low']
        close = arr['close']
        n = close.shape[0]
        if n < 3:
            return
        o, h, low_, c = float(opened[-1]), float(high[-1]), float(low[-1]), float(close[-1])
        body = abs(c - o)
        rng = h - low_
        if rng <= 0 or o <= 0:
            return
        body_pct = (c - o) / o * 100
        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - low_

        pattern, bias = "", "中性"

        if _USE_LEGACY_CANDLE_MAP:
            # 历史（有 bug 的）列映射：c1←high、h1←low、l1←close，见模块顶部说明。
            # 保留它只为 A/B 对照与回退，新逻辑请勿依赖。
            o1, c1, h1, l1 = float(opened[-2]), float(high[-2]), float(low[-2]), float(close[-2])  # noqa: F841
            o2, c2, h2, l2 = float(opened[-3]), float(high[-3]), float(low[-3]), float(close[-3])  # noqa: F841
        else:
            o1, c1, _, _ = float(opened[-2]), float(close[-2]), float(high[-2]), float(low[-2])
            o2, c2, _, _ = float(opened[-3]), float(close[-3]), float(high[-3]), float(low[-3])
        body1 = abs(c1 - o1)
        body2 = abs(c2 - o2)

        # 早晨之星：首根大阴 → 中间小实体 → 末根大阳且收盘越过首根阴线中点
        if c > o and c2 < o2 and body1 <= 0.5 * max(body2, 1e-9):
            if body_pct >= self.PATTERN_BODY_MIN_PCT and c > (o2 + c2) / 2:
                pattern, bias = "早晨之星", "看涨"
        # 黄昏之星：首根大阳 → 中间小实体 → 末根大阴且收盘跌破首根阳线中点
        elif c < o and c2 > o2 and body1 <= 0.5 * max(body2, 1e-9):
            if body_pct <= -self.PATTERN_BODY_MIN_PCT and c < (o2 + c2) / 2:
                pattern, bias = "黄昏之星", "看跌"

        # 吞没形态：末根实体完全吞没前一根实体
        if not pattern:
            if c > o and c1 < o1 and c >= max(o1, c1) and o <= min(o1, c1) and body > body1:
                pattern, bias = "看涨吞没", "看涨"
            elif c < o and c1 > o1 and c <= min(o1, c1) and o >= max(o1, c1) and body > body1:
                pattern, bias = "看跌吞没", "看跌"

        # 锤头线（下影≥2倍实体、上影≤实体） / 射击之星（上影≥2倍实体、下影≤实体）
        if not pattern and body > 0:
            if lower_shadow >= self.SHADOW_BODY_RATIO * body and upper_shadow <= body:
                pattern, bias = "锤头线", "看涨"
            elif upper_shadow >= self.SHADOW_BODY_RATIO * body and lower_shadow <= body:
                pattern, bias = "射击之星", "看跌"

        # 三连阳 / 三连阴
        if not pattern and n >= 3:
            if all(close[-i] > opened[-i] for i in (1, 2, 3)):
                pattern, bias = "三连阳", "看涨"
            elif all(close[-i] < opened[-i] for i in (1, 2, 3)):
                pattern, bias = "三连阴", "看跌"

        # 十字星（结合趋势上下文给偏向：高位十字星警惕变盘，低位十字星关注反转）
        if not pattern:
            if body <= self.DOJI_BODY_RANGE_RATIO * rng:
                pattern = "十字星"
                if result.trend_status in (TrendStatus.STRONG_BULL, TrendStatus.BULL):
                    bias = "看跌"
                elif result.trend_status in (TrendStatus.STRONG_BEAR, TrendStatus.BEAR):
                    bias = "看涨"
                else:
                    bias = "中性"

        # 大阳线 / 大阴线
        if not pattern:
            if body_pct >= self.PATTERN_BODY_MIN_PCT:
                pattern, bias = "大阳线", "看涨"
            elif body_pct <= -self.PATTERN_BODY_MIN_PCT:
                pattern, bias = "大阴线", "看跌"

        result.candle_pattern = pattern
        result.candle_bias = bias

    def _analyze_divergence(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """MACD / RSI 顶底背离检测。

        底背离：价格创出新低但指标低点抬高（下跌动能衰竭，偏看涨）；
        顶背离：价格创出新高但指标高点走低（上涨动能衰竭，偏看跌）。
        摆动点取 ±2 根K线的局部极值，且价格摆幅不低于 DIVERGENCE_MIN_SWING_PCT%。
        """
        if arr['close'].shape[0] < self.DIVERGENCE_LOOKBACK:
            return
        # 只取尾部 DIVERGENCE_LOOKBACK 根（旧的 reset_index + tail + reset_index 只为按位置取值）
        lb = self.DIVERGENCE_LOOKBACK
        close = arr['close'][-lb:]
        dif = arr['MACD_DIF'][-lb:]
        rsi = arr[f'RSI_{self.RSI_MID}'][-lb:]

        def _swings(values: np.ndarray) -> List[tuple]:
            # 直接用 ndarray 缓冲区索引，不再构造 Series 切片/Scalar
            n = values.shape[0]
            pts = []
            for i in range(2, n - 2):
                v = values[i]
                win = values[i - 2:i + 3]
                if v == win.min():
                    pts.append((i, 'low', float(v)))
                elif v == win.max():
                    pts.append((i, 'high', float(v)))
            return pts

        c_swings = _swings(close)
        lows = [p for p in c_swings if p[1] == 'low'][-2:]
        highs = [p for p in c_swings if p[1] == 'high'][-2:]

        if len(lows) == 2:
            (i0, _, p0), (i1, _, p1) = lows
            if p1 < p0 and (p0 - p1) / p0 * 100 >= self.DIVERGENCE_MIN_SWING_PCT:
                if float(dif[i1]) > float(dif[i0]):
                    result.macd_divergence = "底背离"
                if float(rsi[i1]) > float(rsi[i0]):
                    result.rsi_divergence = "底背离"

        if len(highs) == 2:
            (i0, _, p0), (i1, _, p1) = highs
            if p1 > p0 and (p1 - p0) / p0 * 100 >= self.DIVERGENCE_MIN_SWING_PCT:
                if float(dif[i1]) < float(dif[i0]):
                    result.macd_divergence = "顶背离"
                if float(rsi[i1]) < float(rsi[i0]):
                    result.rsi_divergence = "顶背离"

    def _generate_signal(self, result: TrendAnalysisResult) -> None:
        """
        生成买入信号

        综合评分系统：
        - 趋势（30分）：多头排列得分高
        - 乖离率（20分）：接近 MA5 得分高
        - 量能（15分）：缩量回调得分高
        - 支撑（10分）：获得均线支撑得分高
        - MACD（15分）：金叉和多头得分高
        - RSI（10分）：超卖和强势得分高
        """
        score = 0
        reasons = []
        risks = []

        # === 趋势评分（30分）===
        trend_scores = {
            TrendStatus.STRONG_BULL: 30,
            TrendStatus.BULL: 26,
            TrendStatus.WEAK_BULL: 18,
            TrendStatus.CONSOLIDATION: 12,
            TrendStatus.WEAK_BEAR: 8,
            TrendStatus.BEAR: 4,
            TrendStatus.STRONG_BEAR: 0,
        }
        trend_score = trend_scores.get(result.trend_status, 12)
        score += trend_score

        if result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            reasons.append(f"✅ {result.trend_status.value}，顺势做多")
        elif result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            risks.append(f"⚠️ {result.trend_status.value}，不宜做多")

        # === 乖离率评分（20分，强势趋势补偿）===
        bias = result.bias_ma5
        if bias != bias or bias is None:  # NaN or None defense
            bias = 0.0
        base_threshold = get_config().bias_threshold

        # Strong trend compensation: relax threshold for STRONG_BULL with high strength
        trend_strength = result.trend_strength if result.trend_strength == result.trend_strength else 0.0
        if result.trend_status == TrendStatus.STRONG_BULL and (trend_strength or 0) >= 70:
            effective_threshold = base_threshold * 1.5
            is_strong_trend = True
        else:
            effective_threshold = base_threshold
            is_strong_trend = False

        if bias < 0:
            # Price below MA5 (pullback)
            if bias > -3:
                score += 20
                reasons.append(f"✅ 价格略低于MA5({bias:.1f}%)，回踩买点")
            elif bias > -5:
                score += 16
                reasons.append(f"✅ 价格回踩MA5({bias:.1f}%)，观察支撑")
            else:
                score += 8
                risks.append(f"⚠️ 乖离率过大({bias:.1f}%)，可能破位")
        elif bias < 2:
            score += 18
            reasons.append(f"✅ 价格贴近MA5({bias:.1f}%)，介入好时机")
        elif bias < base_threshold:
            score += 14
            reasons.append(f"⚡ 价格略高于MA5({bias:.1f}%)，可小仓介入")
        elif bias > effective_threshold:
            score += 4
            risks.append(
                f"❌ 乖离率过高({bias:.1f}%>{effective_threshold:.1f}%)，严禁追高！"
            )
        elif bias > base_threshold and is_strong_trend:
            score += 10
            reasons.append(
                f"⚡ 强势趋势中乖离率偏高({bias:.1f}%)，可轻仓追踪"
            )
        else:
            score += 4
            risks.append(
                f"❌ 乖离率过高({bias:.1f}%>{base_threshold:.1f}%)，严禁追高！"
            )

        # === 量能评分（15分）===
        volume_scores = {
            VolumeStatus.SHRINK_VOLUME_DOWN: 15,  # 缩量回调最佳
            VolumeStatus.HEAVY_VOLUME_UP: 12,     # 放量上涨次之
            VolumeStatus.NORMAL: 10,
            VolumeStatus.SHRINK_VOLUME_UP: 6,     # 无量上涨较差
            VolumeStatus.HEAVY_VOLUME_DOWN: 0,    # 放量下跌最差
        }
        vol_score = volume_scores.get(result.volume_status, 8)
        score += vol_score

        if result.volume_status == VolumeStatus.SHRINK_VOLUME_DOWN:
            reasons.append("✅ 缩量回调，主力洗盘")
        elif result.volume_status == VolumeStatus.HEAVY_VOLUME_DOWN:
            risks.append("⚠️ 放量下跌，注意风险")

        # === 支撑评分（10分）===
        if result.support_ma5:
            score += 5
            reasons.append("✅ MA5支撑有效")
        if result.support_ma10:
            score += 5
            reasons.append("✅ MA10支撑有效")

        # === MACD 评分（15分）===
        macd_scores = {
            MACDStatus.GOLDEN_CROSS_ZERO: 15,  # 零轴上金叉最强
            MACDStatus.GOLDEN_CROSS: 12,      # 金叉
            MACDStatus.CROSSING_UP: 10,       # 上穿零轴
            MACDStatus.BULLISH: 8,            # 多头
            MACDStatus.BEARISH: 2,            # 空头
            MACDStatus.CROSSING_DOWN: 0,       # 下穿零轴
            MACDStatus.DEATH_CROSS: 0,        # 死叉
        }
        macd_score = macd_scores.get(result.macd_status, 5)
        score += macd_score

        if result.macd_status in [MACDStatus.GOLDEN_CROSS_ZERO, MACDStatus.GOLDEN_CROSS]:
            reasons.append(f"✅ {result.macd_signal}")
        elif result.macd_status in [MACDStatus.DEATH_CROSS, MACDStatus.CROSSING_DOWN]:
            risks.append(f"⚠️ {result.macd_signal}")
        else:
            reasons.append(result.macd_signal)

        # === RSI 评分（10分）===
        rsi_scores = {
            RSIStatus.OVERSOLD: 10,       # 超卖最佳
            RSIStatus.STRONG_BUY: 8,     # 强势
            RSIStatus.NEUTRAL: 5,        # 中性
            RSIStatus.WEAK: 3,            # 弱势
            RSIStatus.OVERBOUGHT: 0,       # 超买最差
        }
        rsi_score = rsi_scores.get(result.rsi_status, 5)
        score += rsi_score

        if result.rsi_status in [RSIStatus.OVERSOLD, RSIStatus.STRONG_BUY]:
            reasons.append(f"✅ {result.rsi_signal}")
        elif result.rsi_status == RSIStatus.OVERBOUGHT:
            risks.append(f"⚠️ {result.rsi_signal}")
        else:
            reasons.append(result.rsi_signal)

        # === 形态确认分（±3，封顶）===
        pattern_score = 0
        if result.candle_bias == "看涨":
            pattern_score = 3
            reasons.append(f"📊 K线形态：{result.candle_pattern}，看涨确认")
        elif result.candle_bias == "看跌":
            pattern_score = -3
            risks.append(f"📊 K线形态：{result.candle_pattern}，看跌警示")

        # === 背离确认分（±3，封顶）===
        divergence_score = 0
        divergence_notes = [d for d in (result.macd_divergence, result.rsi_divergence) if d]
        has_bull_div = "底背离" in divergence_notes
        has_bear_div = "顶背离" in divergence_notes
        if has_bull_div and not has_bear_div:
            divergence_score += 3
            reasons.append("📉 指标底背离（下跌动能衰竭），反转信号")
        elif has_bear_div and not has_bull_div:
            divergence_score -= 3
            risks.append("📈 指标顶背离（上涨动能衰竭），回调警示")
        elif divergence_notes:
            # 顶底背离并存（罕见矛盾）：保持中性，不加减分
            reasons.append("📊 指标背离信号矛盾（顶底并存），暂不确认")

        # === 综合判断（确认分钳制在 0-100，保持 canonical 档位口径）===
        result.signal_score = max(0, min(100, score + pattern_score + divergence_score))
        result.signal_reasons = reasons
        result.risk_factors = risks

        # 生成买入信号（与 canonical decision scale 保持一致）
        score_signal = signal_key_for_score(score)
        if score_signal == "strong_buy" and result.trend_status in [TrendStatus.STRONG_BULL, TrendStatus.BULL]:
            result.buy_signal = BuySignal.STRONG_BUY
        elif score_signal in {"strong_buy", "buy"} and result.trend_status in [
            TrendStatus.STRONG_BULL,
            TrendStatus.BULL,
            TrendStatus.WEAK_BULL,
        ]:
            result.buy_signal = BuySignal.BUY
        elif score_signal in {"strong_buy", "buy"} and result.trend_status in [
            TrendStatus.CONSOLIDATION,
            TrendStatus.WEAK_BEAR,
        ]:
            result.buy_signal = BuySignal.WAIT
        elif score_signal == "watch":
            result.buy_signal = BuySignal.WAIT
        elif score_signal == "sell" or result.trend_status in [TrendStatus.BEAR, TrendStatus.STRONG_BEAR]:
            result.buy_signal = BuySignal.STRONG_SELL
        else:
            result.buy_signal = BuySignal.SELL

    # ─────────────────────────────────────────────────────────────────────────
    # 操盘五大规则评估引擎（MA5 Playbook Engine）
    # ─────────────────────────────────────────────────────────────────────────

    BIG_YANG_THRESHOLD = 5.0   # 大阳线涨幅门槛（%）
    BIG_YANG_LOOKBACK  = 10    # 大阳线回溯天数
    FAR_FROM_MA5_RATIO = 7.0   # 远离MA5警戒线（%），超过此值减半
    MA5_BREAK_DAYS     = 3     # 跌破MA5后连续N日不回 → 清仓

    def _evaluate_playbook(self, arr: Dict[str, np.ndarray], result: TrendAnalysisResult) -> None:
        """
        操盘五大规则量化评估

        规则① 不参与：没有涨超5%大阳线 → 禁止入场
        规则② 买入点：大阳线后回落触碰MA5且不跌破 → 绝佳买点
        规则③ 远离卖：股价向上远离MA5过大 → 卖出一半
        规则④ 跌破减：收盘跌破MA5 → 减掉一半
        规则⑤ 破线清：跌破MA5后连续3日无法站回 → 全部清仓
        """
        n_rows = arr['close'].shape[0]
        if n_rows < 10:
            result.playbook_action = "数据不足"
            return

        price  = result.current_price
        ma5    = result.ma5
        bias   = result.bias_ma5   # (price - ma5) / ma5 * 100

        # ── 规则①：检测近期大阳线 ─────────────────────────────────────────
        # 旧写法用 lookback.iterrows() 逐行构造 Series（11 行实测 2.6ms）；此处整段向量化。
        # 语义逐条保持：时间从早到晚扫描、仅「严格大于当前最优」才替换，
        # 因此并列最大值时取最早那根（days_ago 最大）——与 np.argmax 取首次出现的语义一致。
        n_look = min(self.BIG_YANG_LOOKBACK + 1, n_rows)
        opens = arr['open'][-n_look:]
        closes = arr['close'][-n_look:]
        safe_opens = np.where(opens > 0, opens, 1.0)
        pct = np.where(opens > 0, (closes - opens) / safe_opens * 100.0, -np.inf)
        days_ago_arr = n_rows - 1 - np.arange(n_rows - n_look, n_rows)
        cand = (pct >= self.BIG_YANG_THRESHOLD) & (days_ago_arr != 0)

        best_yang_pct  = 0.0
        best_yang_days = -1
        if cand.any():
            j = int(np.argmax(np.where(cand, pct, -np.inf)))
            best_yang_pct  = float(pct[j])
            best_yang_days = int(days_ago_arr[j])

        result.has_big_yang      = best_yang_pct >= self.BIG_YANG_THRESHOLD
        result.big_yang_pct      = round(best_yang_pct, 2)
        result.big_yang_days_ago = best_yang_days

        # ── 规则④⑤：连续跌破MA5天数 ─────────────────────────────────────
        # 原 itertuples 同样去掉：尾部 10 行做向量比较，再从末行往前数连续 True。
        days_below = 0
        ma5_arr = arr['MA5'][-10:]
        close_arr = arr['close'][-10:]
        below = (ma5_arr > 0) & (close_arr < ma5_arr)   # NaN 比较恒 False，与旧写法一致
        below = below[::-1]
        days_below = int(below.shape[0] if below.all() else np.argmin(below))

        result.is_below_ma5   = price < ma5
        result.days_below_ma5 = days_below

        # ── 规则③：远离MA5 ────────────────────────────────────────────────
        result.is_far_from_ma5 = bias > self.FAR_FROM_MA5_RATIO

        # ── 规则②：大阳线后回落触碰MA5买点 ──────────────────────────────
        # 条件: 有大阳线 + 当前价接近MA5（±1.5%）+ 未跌破MA5
        near_ma5 = abs(bias) <= 1.5
        result.is_ma5_pullback_buy = (
            result.has_big_yang
            and near_ma5
            and not result.is_below_ma5
        )

        # ── 综合操盘指令 ────────────────────────────────────────────────────
        reasons = []

        # 优先级：清仓 > 减仓 > 禁止 > 买点 > 持有
        if days_below >= self.MA5_BREAK_DAYS:
            result.playbook_action = "🚨 清仓"
            reasons.append(f"跌破MA5已{days_below}日未站回，规则⑤触发全清")

        elif result.is_below_ma5:
            result.playbook_action = "🔴 减半"
            reasons.append(f"收盘跌破MA5（偏离{bias:.1f}%），规则④立即减仓一半")

        elif result.is_far_from_ma5:
            result.playbook_action = "🟡 减半"
            reasons.append(f"股价过度偏离MA5（+{bias:.1f}%>{self.FAR_FROM_MA5_RATIO}%），规则③先卖出一半锁利")

        elif result.is_ma5_pullback_buy:
            result.playbook_action = "🟢 买入"
            reasons.append(
                f"大阳线({result.big_yang_pct:.1f}%，{result.big_yang_days_ago}日前)"
                f"后回落触碰MA5（偏离{bias:.1f}%），规则②绝佳买点"
            )

        elif not result.has_big_yang:
            result.playbook_action = "⛔ 禁止入场"
            reasons.append(f"近{self.BIG_YANG_LOOKBACK}日无≥{self.BIG_YANG_THRESHOLD}%大阳线，规则①不参与")

        elif bias > 3.0:
            result.playbook_action = "⚠️ 追高风险"
            reasons.append(f"有大阳线但价格偏离MA5较大（+{bias:.1f}%），等待回踩")

        else:
            result.playbook_action = "🔵 持有/观望"
            if result.has_big_yang:
                reasons.append(f"有大阳线({result.big_yang_pct:.1f}%)，等待回踩MA5买点")
            else:
                reasons.append("等待5%以上大阳线触发")

        result.playbook_reason = "；".join(reasons)

    def format_analysis(self, result: TrendAnalysisResult) -> str:
        """
        格式化分析结果为文本

        Args:
            result: 分析结果

        Returns:
            格式化的分析文本
        """
        lines = [
            f"=== {result.code} 趋势分析 ===",
            "",
            f"📊 趋势判断: {result.trend_status.value}",
            f"   均线排列: {result.ma_alignment}",
            f"   趋势强度: {result.trend_strength}/100",
            "",
            "📈 均线数据:",
            f"   现价: {result.current_price:.2f}",
            f"   MA5:  {result.ma5:.2f} (乖离 {result.bias_ma5:+.2f}%)",
            f"   MA10: {result.ma10:.2f} (乖离 {result.bias_ma10:+.2f}%)",
            f"   MA20: {result.ma20:.2f} (乖离 {result.bias_ma20:+.2f}%)",
            "",
            f"📊 量能分析: {result.volume_status.value}",
            f"   量比(vs5日): {result.volume_ratio_5d:.2f}",
            f"   量能趋势: {result.volume_trend}",
            "",
            f"📈 MACD指标: {result.macd_status.value}",
            f"   DIF: {result.macd_dif:.4f}",
            f"   DEA: {result.macd_dea:.4f}",
            f"   MACD: {result.macd_bar:.4f}",
            f"   信号: {result.macd_signal}",
            "",
            f"📊 RSI指标: {result.rsi_status.value}",
            f"   RSI(6): {result.rsi_6:.1f}",
            f"   RSI(12): {result.rsi_12:.1f}",
            f"   RSI(24): {result.rsi_24:.1f}",
            f"   信号: {result.rsi_signal}",
            "",
            f"🎯 操作建议: {result.buy_signal.value}",
            f"   综合评分: {result.signal_score}/100",
        ]
        if result.candle_pattern:
            lines.append(f"📊 K线形态: {result.candle_pattern}（{result.candle_bias}）")
        divergence_notes = [d for d in (result.macd_divergence, result.rsi_divergence) if d]
        if divergence_notes:
            lines.append(f"📉 指标背离: {'、'.join(divergence_notes)}")
        if result.atr > 0:
            lines.append(f"🌊 波动率: ATR {result.atr:.2f}（{result.atr_pct:.1f}%）")

        if result.signal_reasons:
            lines.append("")
            lines.append("✅ 买入理由:")
            for reason in result.signal_reasons:
                lines.append(f"   {reason}")

        if result.risk_factors:
            lines.append("")
            lines.append("⚠️ 风险因素:")
            for risk in result.risk_factors:
                lines.append(f"   {risk}")

        return "\n".join(lines)


def analyze_stock(df: pd.DataFrame, code: str) -> TrendAnalysisResult:
    """
    便捷函数：分析单只股票
    
    Args:
        df: 包含 OHLCV 数据的 DataFrame
        code: 股票代码
        
    Returns:
        TrendAnalysisResult 分析结果
    """
    analyzer = StockTrendAnalyzer()
    return analyzer.analyze(df, code)


if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.INFO)

    # 模拟数据测试
    import numpy as np

    dates = pd.date_range(start='2025-01-01', periods=60, freq='D')
    np.random.seed(42)

    # 模拟多头排列的数据
    base_price = 10.0
    prices = [base_price]
    for _i in range(59):
        change = np.random.randn() * 0.02 + 0.003  # 轻微上涨趋势
        prices.append(prices[-1] * (1 + change))

    df = pd.DataFrame({
        'date': dates,
        'open': prices,
        'high': [p * (1 + np.random.uniform(0, 0.02)) for p in prices],
        'low': [p * (1 - np.random.uniform(0, 0.02)) for p in prices],
        'close': prices,
        'volume': [np.random.randint(1000000, 5000000) for _ in prices],
    })

    analyzer = StockTrendAnalyzer()
    result = analyzer.analyze(df, '000001')
    print(analyzer.format_analysis(result))
