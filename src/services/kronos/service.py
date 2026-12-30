"""
src/services/kronos/service.py
———————————————————————————————
Kronos K 线预测服务

设计原则：
- 延迟加载（Lazy Loading）：首次调用时才实例化 PyTorch 模型
- 单例复用：同一 model_type 在进程内只加载一次
- 依赖隔离：ML 依赖通过动态 import 隔离，不影响未启用预测功能的部署
- 功能完整：透传 temperature / top_p / sample_count；A 股涨跌停限制；结果摘要统计
"""

import copy
import logging
import math
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from src.core.price_limit import clip_interval_to_price_limits
from src.utils.duckdb_read import open_duckdb_readonly
from src.utils.env import env_float_bounded as _env_float
from src.utils.env import env_int

logger = logging.getLogger(__name__)


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    # 薄委托：私有历史语义（int(raw) 严格解析）由公共 env_int(strict=True) 承载。
    return env_int(name, default, minimum=minimum, maximum=maximum, strict=True)


def _forecast_cache_session_key() -> str:
    """区分盘前/盘中与收盘后会话，避免收盘后复用当日盘中缓存。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    session = "postclose" if now.hour >= 15 else "preclose"
    return f"{now.strftime('%Y-%m-%d')}:{session}"


def _apply_inference_profile_floor(
    *,
    lookback: int,
    pred_len: int,
    temperature: float,
    top_p: float,
    sample_count: int,
) -> tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    """把短周期默认参数抬到周期配置的最低质量线。

    只调整调用方明显偏低且仍处于"常规质量"区间的参数：
    - lookback >= 100 时不低于周期建议值；
    - sample_count >= 3 时不低于周期建议值；
    - 显式传入的极短 lookback / 单次采样保留，便于快速调试。
    """
    requested = {
        "lookback": int(lookback),
        "pred_len": int(pred_len),
        "temperature": round(float(temperature), 4),
        "top_p": round(float(top_p), 4),
        "sample_count": int(sample_count),
    }
    effective = dict(requested)
    adjustments: Dict[str, Any] = {}
    if not _env_flag("KRONOS_INFERENCE_PROFILE_FLOOR", True):
        return effective, requested, adjustments
    try:
        from src.services.kronos.horizon_intelligence import resolve_horizon_profile

        profile = resolve_horizon_profile(int(pred_len))
    except Exception:  # noqa: BLE001 - 配置不可用时保持调用方参数
        return effective, requested, adjustments

    if 100 <= int(lookback) < int(profile.lookback):
        effective["lookback"] = int(profile.lookback)
        adjustments["lookback"] = {
            "requested": int(lookback),
            "effective": int(profile.lookback),
            "reason": "周期上下文不足",
        }
    if 3 <= int(sample_count) < int(profile.sample_count):
        effective["sample_count"] = int(profile.sample_count)
        adjustments["sample_count"] = {
            "requested": int(sample_count),
            "effective": int(profile.sample_count),
            "reason": "中位数集成样本不足",
        }
    return effective, requested, adjustments


# 次日点预测的「幅度收缩」系数（0=完全锚定昨收，1=模型原始输出）。
# 依据：2026-10-09 用 640 个真实滚动窗口（40 只 × 16 步）做的收缩网格实测——
#   k=1.0（原始）MAPE 2.630% / 命中率 29.69%
#   k=0.1        MAPE 2.208%（最优）/ 命中率 31.25%
#   k=0.0（随机游走）MAPE 2.211%
# 结论：模型对次日「幅度」没有信息量（相当于在锚点上叠加噪声），但方向 sign 不受收缩影响，
# 故只收缩幅度、保留方向与区间。设 1.0 可回滚到原始行为。
# ⚠️ 重要（勿删）：全局收缩/开盘锚定/高低收缩是 2026-10 的实盘基线。
# 融合方案（模型原始 + 多维支持 + 新闻）上线后，这条链路仍保留作为对照与回滚，
# 不得删除或改写历史语义；只允许新增并列字段。
NEXT_DAY_SHRINK = _env_float("KRONOS_NEXT_DAY_SHRINK", 0.1, minimum=0.0, maximum=1.0)

# 次日「开盘」的锚定系数：0=直接取前收（默认），1=保留上面的收缩结果。
# 依据 2026-10-09 用 640 个真实滚动窗口做的逐字段实测（40 只 × 16 步）：
#   开盘缺口方向命中率仅 43.4%（低于 50%，即模型的"高开/低开"判断不如瞎猜）；
#   开盘幅度用模型 MAE 1.491%，而"直接用昨收"只有 0.803%——恰好等于该样本的
#   平均绝对跳空幅度 0.802%，即已达理论最优。
# 结论：模型对次日开盘（水平 + 幅度）零信息量，故默认完全锚定昨收。
# 设 1.0 可回滚；开盘锚定后 high/low 的包络会在吸附环节自动重建，保证
# low <= open <= high 不被破坏。
NEXT_DAY_OPEN_ANCHOR = _env_float(
    "KRONOS_NEXT_DAY_OPEN_ANCHOR", 0.0, minimum=0.0, maximum=1.0
)

# 次日「最高/最低」的收缩系数：默认 1.0 = **保持模型原始输出**。
# 与收盘不同，高/低是「极值」而非「水平」：用 MAE 评价本就不合适，且收缩会把
# 预测的日内波动系统性压扁，与面板「口径：次日盘中高低点（含影线）」的说明相冲突。
# 实测 k=0.1（跟随收盘）时展示幅度被压到约 ±0.3%，而原始输出更能表达"明天可能有多少波动"。
# 若日后想收敛，可设 0<=k<1（实测 k=0.3/0.5 对 MAE 略有帮助），可随时回滚。
NEXT_DAY_HILO_SHRINK = _env_float(
    "KRONOS_NEXT_DAY_HILO_SHRINK", 1.0, minimum=0.0, maximum=1.0
)


# ─────────────────────────────────────────────────────────────────────────────
# 模型映射：model_type → (tokenizer_id, model_id, max_context)
# ─────────────────────────────────────────────────────────────────────────────
MODEL_REGISTRY: Dict[str, tuple] = {
    "kronos-mini":  ("NeoQuasar/Kronos-Tokenizer-2k",  "NeoQuasar/Kronos-mini",  2048),
    "kronos-small": ("NeoQuasar/Kronos-Tokenizer-base", "NeoQuasar/Kronos-small", 512),
    "kronos-base":  ("NeoQuasar/Kronos-Tokenizer-base", "NeoQuasar/Kronos-base",  512),
}


def _local_model_root() -> str:
    """项目内 models/kronos 目录（离线权重优先于此加载）。

    目录布局：<project>/models/kronos/<ModelName>/{config.json, model.safetensors}
    存在即返回其绝对路径；否则返回空串表示回退到 HuggingFace Hub 在线下载。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.abspath(os.path.join(here, "..", "..", "..", "models", "kronos"))
    if os.path.isdir(candidate):
        return candidate
    return ""


def _resolve_model_ref(repo_or_dir: str) -> str:
    """优先返回本地已下载的模型目录，其次回退到原始 HF repo id。"""
    root = os.environ.get("KRONOS_MODEL_DIR", "").strip() or _local_model_root()
    if root:
        local = os.path.join(root, repo_or_dir.split("/")[-1])
        if os.path.isfile(os.path.join(local, "model.safetensors")):
            return local
    return repo_or_dir


# ─────────────────────────────────────────────────────────────────────────────
# A 股涨跌停辅助函数（移植自 Kronos examples/prediction_cn_markets_day.py）
# ─────────────────────────────────────────────────────────────────────────────
def resolve_price_limit_rate(stock_code: str, stock_name: Optional[str] = None) -> Optional[float]:
    """
    根据市场与板块解析 A 股涨跌停限制比例。

    - 港股 / 美股等非 A 股市场：无涨跌停，返回 None（不限制）
    - 北交所（92/43/83/87/88 开头）：±30%
    - 创业板（30 开头）/ 科创板（688/689 开头）：±20%
    - 沪深主板 ST / *ST：±5%（创业板/科创板/北交所的 ST 不因 ST 收窄）
    - A 股主板：±10%

    入参可为裸码或 Tushare 风格带后缀代码（600519.SH / 920748.BJ），后缀会被剥离后再判定。
    """
    try:
        from data_provider.base import is_bse_code, is_kc_cy_stock, is_st_stock
        from src.core.trading_calendar import get_market_for_stock
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("预期收益降级（按 0.10）")
        # 数据源层不可用时保守按 A 股主板 10% 处理
        return 0.10

    # 先剥交易所后缀：get_market_for_stock 只认 6 位裸码，带后缀会返回 None 而被误判成
    # 「非 A 股 = 无涨跌停」，导致回测（ts_code 形如 600519.SH）的涨跌停过滤被静默关闭。
    bare = str(stock_code or "").strip().split(".")[0]

    if get_market_for_stock(bare) != "cn":
        return None

    # 板块优先于 ST：创业板/科创板（±20%）与北交所（±30%）不因 ST 收窄，
    # 只有沪深主板 ST 才收窄到 ±5%。与 market_stats_alignment 的板块口径一致。
    if is_bse_code(bare):
        return 0.30
    if is_kc_cy_stock(bare):
        return 0.20
    if is_st_stock(stock_name or ""):
        return 0.05
    return 0.10


def _ewma_volatility(closes: pd.Series, span: int = 20) -> float:
    """
    计算对数收益率的 EWMA（指数加权）日波动率。

    相比等权历史标准差，EWMA 对近期波动更敏感，
    更贴合“预测起点附近的真实波动水平”，默认 span=20。
    """
    try:
        log_returns = np.log(closes / closes.shift(1)).dropna()
        if len(log_returns) < 3:
            return 0.02  # 数据不足时保守默认 2%
        ewma_std = log_returns.ewm(span=span, min_periods=3).std().iloc[-1]
        if not np.isfinite(ewma_std) or ewma_std <= 0:
            return 0.02
        return float(ewma_std)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("预期收益默认 0.02")
        return 0.02


# 次日盘中区间风险阈值：近 20 日实际振幅中位 ÷ 模型预测振幅 >= 该比值，
# 视为「该股实际波动超出模型区间」，UI 给出提示。
# 阈值来自 635 组走查标定（80 只 × 8 窗口，seed=20261006）：该组「实际最高价不超过
# 预测最高价」的比例为 41.9%，其余样本为 56.7%，区分度 15pp。
# ⚠️ 不能用「该股近 20 日绝对振幅高」打标：实测按绝对振幅分档（4~6% / 6~8%）并不单调
# （6~8% 档上界不破率反而最高），即「结构性高波动」并不能预测次日区间会不会被击穿；
# 有区分度的是「相对该股模型区间」的缺口。
AMPLITUDE_RISK_RATIO = 1.35


def _recent_intraday_amplitude_pct(df: pd.DataFrame, window: int = 20) -> Optional[float]:
    """近 ``window`` 个交易日的实际盘中振幅 ``(high-low)/open`` 中位数（%）。

    与预测侧同口径（分母同为开盘价），且只取「预测起点之前」的 K 线，不含未来数据。
    数据不足 / 缺列 / 空表时返回 None（上层据此不展示风险提示）。
    """
    try:
        tail = df.tail(window)
        opens = tail["open"].astype(float)
        amps = (tail["high"].astype(float) - tail["low"].astype(float)) / opens.replace(0, np.nan)
        amps = amps[np.isfinite(amps)]
        if not len(amps):
            return None
        return round(float(amps.median()) * 100.0, 2)
    except Exception:  # noqa: BLE001 - 缺列/空表一律按不可用处理
        return None


def _effective_prediction_limit_rate_for_date(
    *,
    stock_code: Optional[str],
    stock_name: Optional[str],
    target_date: Any,
    fallback_limit_rate: Optional[float],
    dynamic_limit: Optional[float],
) -> Optional[float]:
    """Resolve the effective per-day clipping rate without conflating model and exchange caps."""
    rule_limit = fallback_limit_rate
    model_guard_allowed = False
    if stock_code:
        try:
            from src.core.price_limit import board_limit_rate
            from src.services.ohlc_forecast import price_limit_pct_for

            limit_pct = price_limit_pct_for(
                stock_code, name=stock_name, as_of=target_date
            )
            if limit_pct is not None:
                rule_limit = float(limit_pct) / 100.0
            else:
                rule_limit = None
                model_guard_allowed = board_limit_rate(stock_code, stock_name) is not None
        except Exception:  # noqa: BLE001 - retain known static rule if lookup fails
            pass

    if rule_limit is not None:
        return min(rule_limit, dynamic_limit) if dynamic_limit is not None else rule_limit
    if model_guard_allowed:
        return dynamic_limit
    return None


def _apply_price_limit(
    pred_df: pd.DataFrame,
    last_close: float,
    limit_rate: Optional[float] = 0.1,
    ewma_vol: Optional[float] = None,
    stock_code: Optional[str] = None,
    stock_name: Optional[str] = None,
) -> pd.DataFrame:
    """逐根应用目标交易日适用的涨跌幅规则，并维持 OHLC 物理自洽。

    ``limit_rate`` 是无代码/静态调用方的兼容兜底值。传入 ``stock_code`` 时，优先
    按每根预测 bar 的日期重新解析交易所规则，避免上市初期豁免期与恢复限幅日被
    同一个固定比例覆盖。

    EWMA 3σ 是模型风险护栏，不是交易所涨跌停边界：有常规交易所限制时可收紧模型上限；
    已知 A 股上市无涨跌幅窗口时可单独作为模型护栏，非 A 股不因缺少交易所限制而套用。
    """
    original_index = pred_df.index.copy()
    forecast_dates = list(original_index)
    # 只重置为位置索引，供 .at[i, col] 按位置更新；不把 index 暴露成额外业务列。
    pred_df = pred_df.reset_index(drop=True).copy()
    price_cols = ["open", "high", "low", "close"]
    pred_df[price_cols] = pred_df[price_cols].astype("float64")

    dynamic_limit = None
    if ewma_vol is not None and np.isfinite(ewma_vol) and ewma_vol > 0:
        dynamic_limit = max(float(ewma_vol) * 3.0, 0.03)

    ref_close = last_close
    for i in range(len(pred_df)):
        target_date = forecast_dates[i] if i < len(forecast_dates) else None
        effective_limit = _effective_prediction_limit_rate_for_date(
            stock_code=stock_code,
            stock_name=stock_name,
            target_date=target_date,
            fallback_limit_rate=limit_rate,
            dynamic_limit=dynamic_limit,
        )

        if effective_limit is not None and effective_limit > 0:
            upper = ref_close * (1 + effective_limit)
            lower = ref_close * (1 - effective_limit)
            for col in price_cols:
                val = pred_df.at[i, col]
                if pd.notna(val):
                    pred_df.at[i, col] = float(max(min(val, upper), lower))

        # 无交易所限制的 bar 也必须维持 OHLC 包络自洽。
        o = pred_df.at[i, "open"]
        c = pred_df.at[i, "close"]
        h = pred_df.at[i, "high"]
        low_v = pred_df.at[i, "low"]
        pred_df.at[i, "high"] = float(max(h, o, c))
        pred_df.at[i, "low"] = float(min(low_v, o, c))
        ref_close = float(pred_df.at[i, "close"])

    # reset_index 可能生成名为 index/timestamps 等不同的日期列；保留原索引契约。
    pred_df.index = original_index
    return pred_df


# A 股 / 港股 / 美股报价最小变动单位（tick size）
_TICK_SIZE_CN = 0.01   # A 股主板/双创/北交所（含 ST）
_TICK_SIZE_HK = 0.001  # 港股低价段
_TICK_SIZE_US = 0.01   # 美股

# 个股区间宽度校正倍数的上限（与 band_calibration.MAX_MULTIPLIER 对齐）
# 2026-10-16 台账实测：包住 80% 需要 2.5~6.5×（按振幅分档），原 3.0 恰好卡住最需要加宽的一档；
# 分期放宽到 4.0（先不一次拉到 k80，避免区间宽到失去方向信息）。
_MAX_BAND_MULTIPLIER = 4.0

#: 概率用 σ 的校准倍数。
#: 2026-10-16 台账实测（n=30，`|dev_close_pct| / prob_sigma_pct`）：p50 = **1.84**（p80 = 5.65）
#: ——理论 σ 只有实际误差的一半左右，直接用会**系统性过度自信**（涨概率被推到极端）。
#: 故按 p50 保守放大 1.8 倍；`KRONOS_PROB_SIGMA_SCALE` 可覆盖（设 1.0 即回到旧口径）。
_PROB_SIGMA_SCALE = _env_float(
    "KRONOS_PROB_SIGMA_SCALE", 1.8, minimum=0.1, maximum=10.0
)


def _tick_size_for(stock_code: str) -> float:
    """按市场返回报价最小变动单位（未知市场退回 A 股 0.01 元）。"""
    code = str(stock_code or "").strip().upper()
    if code.endswith(".HK") or code.startswith("HK"):
        return _TICK_SIZE_HK
    if code.endswith((".SZ", ".SH", ".BJ")):
        return _TICK_SIZE_CN
    if "." in code:
        return _TICK_SIZE_US
    return _TICK_SIZE_CN


def _snap_to_tick(price: float, tick: float) -> float:
    """把价格吸附到真实可交易的报价网格（半值向上，与交易所报价口径一致）。

    2026-10-15 精度修正：此前用内置 ``round()``（半偶/银行家舍入 + 二进制除法误差），
    实测 ``3.005 → 3.00``、``12.345 → 12.34``——在 0.01 网格上等价于「半值向下」，
    对 2~3 元低价股是约 0.17% 的系统性下偏，且与行情源/交易所的报价习惯相反。
    改用 ``Decimal(repr(x))`` + ``ROUND_HALF_UP``：先取最短十进制表示消除二进制噪声，
    再按半值向上吸附。
    """
    if price is None or not np.isfinite(price) or tick <= 0:
        return float(price)
    from decimal import ROUND_HALF_UP, Decimal

    step = Decimal(repr(float(tick)))
    units = (Decimal(repr(float(price))) / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return float(units * step)


def _finite_price(value: Any, fallback: float) -> float:
    """把可能为 None / NaN / 非正数的模型输出收敛到可用价格。"""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    if not np.isfinite(parsed) or parsed <= 0:
        return float(fallback)
    return parsed


def _extract_first_bar_ohlc(pred_df: pd.DataFrame, last_close: float) -> Dict[str, Any]:
    """提取原始首根 bar，并单独标记物理约束问题。

    原始值刻意**不擅自修复**：``model_raw_*`` 的价值在于保留模型真实输出，
    用于归因"收缩/锚定/裁剪分别改变了多少"。物理非法、涨跌停越界等问题
    只作为诊断标记透出，修复留给后续独立步骤。
    """
    if pred_df is None or pred_df.empty or last_close <= 0:
        return {}
    first = pred_df.iloc[0]
    open_v = _finite_price(first.get("open"), last_close)
    close_v = _finite_price(first.get("close"), last_close)
    high_v = _finite_price(first.get("high"), max(open_v, close_v))
    low_v = _finite_price(first.get("low"), min(open_v, close_v))
    physical_invalid = bool(high_v < max(open_v, close_v) or low_v > min(open_v, close_v))
    return {
        "open": open_v,
        "high": high_v,
        "low": low_v,
        "close": close_v,
        "physical_invalid": physical_invalid,
    }


def _snap_pred_frame_to_tick(
    pred_df: pd.DataFrame,
    tick: float,
    last_close: Optional[float] = None,
    limit_rate: Optional[float] = None,
) -> pd.DataFrame:
    """把预测 OHLC 吸附到报价网格，并维持物理约束与涨跌停边界。

    动机：低价股 1 个 tick 即代表可观涨跌幅（2.29 元的 1 分钱 = 0.44%），
    直接输出 4 位小数（如 2.2683）属于不可成交的伪精度——用户看到「精确
    但无法下单」的价格，命中率 / MAPE 口径也被亚分精度污染。
    吸附偏移不超过半个 tick，且吸附后重新校验 OHLC 物理约束。
    """
    if pred_df is None or pred_df.empty or tick <= 0:
        return pred_df

    price_cols = ["open", "high", "low", "close"]
    # 预测 df 的 index 是 DatetimeIndex（下游按 index 生成日期字符串），
    # 因此这里先重置为位置索引写入、最后还原，避免 .at[整数] 触发 KeyError。
    original_index = pred_df.index
    work = pred_df.reset_index(drop=True).copy()
    ref = float(last_close) if last_close else None
    for i in range(len(work)):
        upper_b = lower_b = None
        if limit_rate is not None and ref is not None and ref > 0:
            upper_b = ref * (1 + limit_rate)
            lower_b = ref * (1 - limit_rate)
        for col in price_cols:
            if col not in work.columns:
                continue
            val = work.at[i, col]
            if pd.notna(val):
                snapped = _snap_to_tick(float(val), tick)
                # 吸附最多越限半个 tick：向内取整而非放宽边界
                if upper_b is not None and snapped > upper_b:
                    snapped = float(np.floor(upper_b / tick) * tick)
                if lower_b is not None and snapped < lower_b:
                    snapped = float(np.ceil(lower_b / tick) * tick)
                work.at[i, col] = float(max(snapped, tick))
        if set(price_cols).issubset(work.columns):
            o = work.at[i, "open"]
            c = work.at[i, "close"]
            h = work.at[i, "high"]
            low_v = work.at[i, "low"]
            work.at[i, "high"] = float(max(h, o, c))
            work.at[i, "low"] = float(min(low_v, o, c))
            ref = float(work.at[i, "close"])
    work.index = original_index
    return work


def _cap_close_band(
    point_close: float,
    upper: float,
    lower: float,
    upper_95: float,
    lower_95: float,
    *,
    wick_high: Optional[float] = None,
    wick_low: Optional[float] = None,
    max_width_pct: float = 12.0,
) -> tuple[float, float, float, float]:
    """Keep a close band executable without widening beyond the predicted bar.

    Confidence intervals describe uncertainty, not tradable intraday extremes.
    When a forecast OHLC bar is available, the close band may never extend past
    that bar's wick; a final width cap prevents a 20% uncertainty interval from
    being mistaken for a same-day execution range.
    """
    try:
        point = float(point_close)
        values = [float(upper), float(lower), float(upper_95), float(lower_95)]
    except (TypeError, ValueError):
        return upper, lower, upper_95, lower_95
    if point <= 0 or not np.isfinite(point) or any(not np.isfinite(v) for v in values):
        return upper, lower, upper_95, lower_95

    capped_upper, capped_lower, capped_upper_95, capped_lower_95 = values
    if wick_high is None and wick_low is None:
        return values[0], values[1], values[2], values[3]
    if wick_high is not None and np.isfinite(float(wick_high)):
        capped_upper = max(point, min(capped_upper, float(wick_high)))
    if wick_low is not None and np.isfinite(float(wick_low)):
        capped_lower = min(point, max(capped_lower, float(wick_low)))

    half_width = point * max(0.0, float(max_width_pct)) / 200.0
    capped_upper = max(point, min(capped_upper, point + half_width))
    capped_lower = min(point, max(capped_lower, point - half_width))

    return (
        capped_upper,
        capped_lower,
        max(capped_upper_95, capped_upper),
        min(capped_lower_95, capped_lower),
    )


# ⚠️ 重要（勿删）：路径校准（按技术共识收缩整条路径）是旧展示口径的第一层。
# 融合方案不会删除它：保留用于对照、回测归因与回滚。
def _seed_prediction_rng(*parts: Any) -> int:
    """为一次预测设置确定性随机种子。

    同一 (股票, 锚点日, 采样参数) 重算时，``torch.multinomial`` 的采样结果一致，
    解决「同一标的两次重算数字不同」的采样方差问题。种子由参数哈希得到，
    不同股票/不同日期仍各自独立。
    """
    import hashlib

    key = "|".join(str(p) for p in parts)
    seed = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)
    try:
        import random

        random.seed(seed)
    except Exception:  # noqa: BLE001
        pass
    try:
        import numpy as _np

        _np.random.seed(seed)
    except Exception:  # noqa: BLE001
        pass
    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except Exception:  # noqa: BLE001
        pass
    return seed


def _run_inference(
    *,
    predictor: Any,
    lock: Any,
    stock_code: str,
    last_ts: Any,
    x_df: pd.DataFrame,
    x_timestamp: Any,
    y_timestamp: Any,
    pred_len: int,
    temperature: float,
    top_p: float,
    sample_count: int,
) -> tuple[pd.DataFrame, Optional[np.ndarray], Optional[np.ndarray],
           Optional[np.ndarray], Optional[pd.Series]]:
    """执行模型推理（单采样 / 集成采样），返回点预测路径与样本不确定度。

    2026-10-15 从 ``forecast_klines``（当时 763 行）里抽出：这一段是整个「取数 → 推理 →
    收缩/锚定 → 四价 → 区间 → 概率」链路里唯一接触模型的部分，抽出来之后
    「输入什么、拿回什么」一目了然，函数体不再混杂特征构造与时间戳生成。

    Returns:
        ``(pred_df, samples_close, samples_highs, samples_lows, sample_std_pct_series)``
        —— 单采样时后四项均为 None。

    Notes:
        · 样本量 >1 时用集成采样：中位数路径作点预测，同时留下逐条路径的收盘与高/低
          （高/低供「样本分位口径」并列留痕，见 ``_build_next_day_forecast``）；
        · 种子按 (股票, 锚点日, 参数) 确定，保证同一输入重算结果一致；
        · 持锁执行，避免并发触发 PyTorch 缓存崩溃（调用方传入同一把锁）。
    """
    samples_close: Optional[np.ndarray] = None
    sample_highs: Optional[np.ndarray] = None
    sample_lows: Optional[np.ndarray] = None
    sample_std_pct_series: Optional[pd.Series] = None
    with lock:
        # 确定性采样种子：同一 (股票, 锚点日, 参数) 重算结果一致。
        _seed_prediction_rng(stock_code, last_ts, pred_len, temperature, top_p, sample_count)
        if sample_count > 1:
            # 集成采样：中位数路径作为点预测，同时获得经验不确定性
            uncertainty = predictor.predict_with_uncertainty(
                df=x_df,
                x_timestamp=x_timestamp,
                y_timestamp=pd.Series(y_timestamp),
                pred_len=pred_len,
                T=temperature,
                top_p=top_p,
                sample_count=sample_count,
                verbose=False,
            )
            pred_df = uncertainty["point"].copy()
            std_df = uncertainty["std"]
            samples_arr = uncertainty["samples"]  # (S, pred_len, feat)
            samples_close = samples_arr[:, :, 3]  # close 列
            # 每条采样路径的高/低（feat 序 = open/high/low/close[/volume/amount]）。
            # 2026-10-15：以前只留 close，于是「平均路径的极值」把 N 条路径的极值
            # 平滑掉——实测采样档预测区间只有实际振幅的 0.70（引擎档 1.15）。
            # 这里并列留痕「样本分位口径」（不改展示值），攒够台账再决定是否切换。
            sample_highs = samples_arr[:, :, 1] if samples_arr.shape[2] > 2 else None
            sample_lows = samples_arr[:, :, 2] if samples_arr.shape[2] > 2 else None
            point_closes = pred_df["close"].replace(0, np.nan)
            sample_std_pct_series = (std_df["close"] / point_closes).replace([np.inf, -np.inf], np.nan)
        else:
            pred_df = predictor.predict(
                df=x_df,
                x_timestamp=x_timestamp,
                y_timestamp=pd.Series(y_timestamp),
                pred_len=pred_len,
                T=temperature,
                top_p=top_p,
                sample_count=sample_count,
                verbose=False,
            )
    return pred_df, samples_close, sample_highs, sample_lows, sample_std_pct_series


def _extend_summary(
    summary: Dict[str, Any],
    *,
    pred_df: pd.DataFrame,
    last_close: float,
    reliable_horizon: Any,
    data_source: str,
    df: pd.DataFrame,
    limited_history: bool,
    data_seconds: float,
    inference_seconds: float,
    cache_ttl_seconds: float,
) -> None:
    """把「预测极值位置 / 可靠期限 / 数据来源与历史条数 / 有限历史降级 / 耗时」写进 summary。

    2026-10-15 从 ``forecast_klines``（当时 763 行）中抽出，属**原地更新**语义
    （与该函数原有行为一致）：调用方只需把上下文传进来，不再把这段与取数、推理混在一起。
    """
    pred_closes_arr = pred_df["close"].to_numpy(dtype=float)
    if len(pred_closes_arr) > 0:
        summary["pred_max_idx"] = int(np.nanargmax(pred_closes_arr))
        summary["pred_min_idx"] = int(np.nanargmin(pred_closes_arr))
        summary["expected_profit_ratio"] = _expected_profit_ratio(pred_closes_arr, last_close)
    summary["reliable_horizon"] = reliable_horizon
    summary["data_source"] = data_source
    summary["history_bars"] = len(df)
    summary["limited_history"] = limited_history
    if limited_history:
        summary["confidence"] = min(float(summary.get("confidence") or 0.0), 35.0)
        # 用户可读的降级说明：写清「只有 N 个交易日（少于 20 个）」与对结果的影响，
        # 避免只报原始行数、也不让用户以为预测照常可用。
        summary["degraded_reason"] = (
            f"历史数据仅 {len(df)} 个交易日（少于 20 个），本次预测已降级为有限历史模式，"
            "置信度上限 35%，结果仅供参考"
        )
    summary["performance"] = {
        "data_seconds": round(data_seconds, 3),
        "inference_seconds": round(inference_seconds, 3),
        "total_seconds": 0.0,
        "cache_ttl_seconds": cache_ttl_seconds,
    }


def _build_scenario(
    df: pd.DataFrame,
    predicted_data: List[Dict[str, Any]],
    summary: Dict[str, Any],
    quality: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """多维度预测剧本（三情景 + 关键价位 + 操作倾向）；失败一律 fail-open 返回 None。

    2026-10-15 从 ``forecast_klines`` 抽出：剧本是**独立的展示增强**，缺了不影响四价与区间，
    因此单独成函数后，这个「失败也不该影响预测」的语义在签名与 docstring 里就写明了。
    """
    try:
        from src.services.kronos.scenario import build_prediction_scenario

        return build_prediction_scenario(
            df=df,
            predicted_data=predicted_data,
            summary=summary,
            quality=quality,
        )
    except Exception as exc:  # noqa: BLE001 - 剧本不可用不影响预测主链路
        logger.warning("[Kronos] 预测剧本构建失败: %s", exc)
        return None


class _PreprocessingContext(NamedTuple):
    """§6/§6.1 预处理段的六个输出（用字段名取用，避免六元组按位置解包错位）。

    2026-10-15 从 ``forecast_klines`` 抽出：这一段同时产出「股票名 / 昨收 / EWMA 波动率 /
    涨跌停率 / 区间标定倍数 / 模型原始首根 bar」，并按涨跌停裁剪 ``pred_df``。
    六项里三项是 Optional，裸元组解包极容易写错，故用 NamedTuple。
    """

    pred_df: pd.DataFrame
    last_close: float
    stock_name: Optional[str]
    ewma_volatility: float
    limit_rate: Optional[float]
    band_multiplier: float
    model_raw_first: Optional[Dict[str, Any]]


def _resolve_preprocessing_context(
    *,
    pred_df: pd.DataFrame,
    df: pd.DataFrame,
    stock_code: str,
    manager: Any,
    apply_price_limit: bool,
) -> _PreprocessingContext:
    """§6 股票名与涨跌停限制 + §6.1 个股区间宽度校正（每请求只查一次标定表）。

    - 股票名取不到只记 None（不影响预测）；EWMA 波动率供后续幅度上限与概率 σ 使用；
    - ``model_raw_first`` 必须在涨跌停裁剪/路径校准/tick 吸附**之前**采集，否则
      ``model_raw_*`` 记录的是后处理结果、无法做三层归因；
    - 区间标定失败按中性 1.0 处理（fail-open）。
    """
    last_close = float(df["close"].iloc[-1])
    try:
        stock_name: Optional[str] = manager.get_stock_name(stock_code)
    except Exception:  # noqa: BLE001 - 名称缺失不影响预测
        stock_name = None
    ewma_volatility = _ewma_volatility(df["close"])
    limit_rate: Optional[float] = None
    model_raw_first = _extract_first_bar_ohlc(pred_df, last_close)

    band_multiplier = 1.0
    try:
        from src.services.kronos.band_calibration import get_multiplier

        band_multiplier = float(get_multiplier(stock_code))
    except Exception as _calib_exc:  # noqa: BLE001
        logger.debug("[Kronos] 区间标定读取失败，按中性值处理: %s", _calib_exc)
    if apply_price_limit:
        regular_limit_rate = resolve_price_limit_rate(stock_code, stock_name)
        try:
            from src.services.ohlc_forecast import price_limit_pct_for

            target_date = pred_df.index[0] if not pred_df.empty else None
            limit_pct = price_limit_pct_for(stock_code, name=stock_name, as_of=target_date)
            limit_rate = limit_pct / 100.0 if limit_pct is not None else None
        except Exception:  # noqa: BLE001 - retain the known board fallback on lookup failure
            logger.debug("[Kronos] 首日涨跌幅规则解析失败，沿用板块回退值", exc_info=True)
            limit_rate = regular_limit_rate
        pred_df = _apply_price_limit(
            pred_df,
            last_close,
            limit_rate=limit_rate,
            ewma_vol=ewma_volatility,
            stock_code=stock_code,
            stock_name=stock_name,
        )
    return _PreprocessingContext(
        pred_df=pred_df,
        last_close=last_close,
        stock_name=stock_name,
        ewma_volatility=ewma_volatility,
        limit_rate=limit_rate,
        band_multiplier=band_multiplier,
        model_raw_first=model_raw_first,
    )


def _apply_direction_consensus(
    summary: Dict[str, Any],
    quality: Optional[Dict[str, Any]],
) -> None:
    """方向共识校准：技术面背离 / 低置信 → 主方向与次日方向降级为观望（原地更新 summary）。

    2026-10-15 从 ``forecast_klines`` 抽出（当时 763 行）。两道门控：

    1. ``calibrate_direction`` 判主方向——强方向必须获得多因子技术面支持，否则降级 range，
       从源头消除「预测稳涨 → 实际大跌」式反向偏离；
    2. **次日方向共用同一道门控**——共识 < 40 或次日置信 < 45 时，次日方向也降级为震荡观望。
       否则同一次响应里会出现「区间震荡」与「次日看跌」自相矛盾（实测共识 25 分仍给出次日
       down + 39.8 置信度）。

    结果写入 ``summary["direction_revised"]`` / ``["direction_revise_reason"]``；任何异常
    fail-open，沿用原方向（校准本身不该让预测失败）。
    """
    direction_revised = False
    direction_revise_reason: Optional[str] = None
    if quality is not None:
        try:
            from src.services.kronos.quality import calibrate_direction

            calibrated_dir, calibrated_revised, calibrated_reason = calibrate_direction(
                direction=summary.get("direction", "range"),
                confidence=float(quality.get("adjusted_confidence") or summary.get("confidence", 50)),
                consensus_score=float(quality.get("consensus_score") or 50),
                regime_risk_level=str(quality.get("regime_risk_level") or "normal"),
                data_quality_score=float(quality.get("data_quality_score") or 100),
            )
            if calibrated_revised:
                summary["direction"] = calibrated_dir
                summary["confidence"] = round(float(quality["adjusted_confidence"]), 1)
                direction_revised = True
                direction_revise_reason = calibrated_reason

            next_dir = summary.get("next_day_direction")
            next_conf = float(summary.get("next_day_confidence") or 0.0)
            consensus_now = float(quality.get("consensus_score") or 50.0)
            if next_dir in ("up", "down") and (consensus_now < 40.0 or next_conf < 45.0):
                summary["next_day_direction"] = "range"
                summary["next_day_action"] = "hold"
                summary["next_day_action_label"] = "震荡观望"
                summary["next_day_action_reason"] = (
                    f"技术面共识 {consensus_now:.0f} 分、次日置信度 {next_conf:.1f}，"
                    "未达强方向门槛，次日方向降级观望"
                )
                direction_revised = True
                if not direction_revise_reason:
                    direction_revise_reason = (
                        f"次日强方向因技术面共识不足（{consensus_now:.0f} 分）降级观望"
                    )
        except Exception as exc:  # noqa: BLE001 - 校准失败沿用原方向
            logger.warning("[Kronos] 方向共识校准失败（忽略，沿用原方向）: %s", exc)
    summary["direction_revised"] = direction_revised
    summary["direction_revise_reason"] = direction_revise_reason


def _format_historical_data(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """把历史日线格式化成前端 K 线用的列表（date + OHLCV，四位小数）。

    2026-10-15 从 ``forecast_klines`` 抽出：这是一个纯映射步骤，和「取数 / 推理 / 校准」
    混在同一个函数里会让人以为它有什么副作用，其实只是 ``df`` → ``list[dict]``。

    2026-10-24：``df.iterrows()`` 换成 ``itertuples``。iterrows 每行都要构造一个
    Series（线上实测单只引擎预测里这一步约占 1/3 CPU），5.4k 只夜间批量被它吃掉
    十几分钟；映射口径（日期格式、四位小数、volume 缺省 0）保持不变。
    """
    volume_values = df["volume"].tolist() if "volume" in df.columns else [0.0] * len(df)
    return [
        {
            "date":   ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10],
            "open":   round(float(open_value),   4),
            "high":   round(float(high_value),   4),
            "low":    round(float(low_value),    4),
            "close":  round(float(close_value),  4),
            "volume": round(float(volume_value or 0), 2),
        }
        for (ts, open_value, high_value, low_value, close_value), volume_value
        in zip(
            df[["timestamps", "open", "high", "low", "close"]].itertuples(index=False, name=None),
            volume_values,
            strict=True,
        )
    ]


def _build_predicted_data(
    *,
    pred_df: pd.DataFrame,
    samples_close: Optional[np.ndarray],
    last_close: float,
    ewma_volatility: float,
    first_bar_dispersion_pct: Optional[float],
    sample_std_pct_series: Optional[pd.Series],
    band_multiplier: float,
    limit_rate: Optional[float],
    stock_code: str,
    up_ratio: float,
    reliable_horizon: int,
    stock_name: Optional[str] = None,
    apply_price_limit: bool = True,
) -> List[Dict[str, Any]]:
    """§9：把预测路径逐根格式化，并生成置信区间 + 逐根概率 / 拐点 / 可靠期限。

    2026-10-15 从 ``forecast_klines``（当时 763 行）抽出，属该函数里最大的内联块（88 行）。

    口径（搬动时逐字保留，未做任何行为改动）：
      · 区间优先用**模型样本经验分位数**（``sample_count >= 3`` 时由
        ``_build_confidence_bands`` 走样本分支），否则退回「历史 EWMA 波动率 + 样本离散度」
        的理论合成边界；
      · 区间按每根目标交易日的有效护栏逐日复合裁剪，再吸附到报价网格，并把包含关系
        重新固定为 ``95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界``，避免吸附造成跨界；
      · 逐根概率与次日汇总同口径（无采样样本时 ``Φ(本根涨跌 / σ)``，σ 取首根）。

    注：``_tick_size_for`` 目前逐根调用（纯函数，无副作用）；后续要提速可在循环外取一次，
    该优化已有快照测试兜底，但不在本次「只搬不改」的范围里。
    """
    pred_closes_arr = pred_df["close"].replace(0, np.nan).to_numpy(dtype=float)
    turn_points = _detect_turn_points(pred_closes_arr, last_close)
    prob_up_list = _prob_up_series(
        samples_close,
        pred_closes_arr,
        last_close,
        up_ratio=float(up_ratio),
        # 与逐根置信区间同一口径的 σ（首根）：分数单位，故离散度的百分数要 /100
        sigma_rel=_theoretical_sigma_rel(
            ewma_volatility,
            (first_bar_dispersion_pct / 100.0) if first_bar_dispersion_pct else None,
        ),
    )

    dynamic_limit = (
        max(float(ewma_volatility) * 3.0, 0.03)
        if np.isfinite(ewma_volatility) and ewma_volatility > 0
        else None
    )
    cumulative_envelopes: List[Optional[tuple[float, float]]] = []
    cumulative_lower = last_close
    cumulative_upper = last_close
    envelope_is_bounded = True
    for ts in pred_df.index:
        daily_rate = (
            _effective_prediction_limit_rate_for_date(
                stock_code=stock_code,
                stock_name=stock_name,
                target_date=ts,
                fallback_limit_rate=limit_rate,
                dynamic_limit=dynamic_limit,
            )
            if apply_price_limit
            else None
        )
        if daily_rate is None:
            envelope_is_bounded = False
        elif envelope_is_bounded:
            cumulative_lower *= 1.0 - daily_rate
            cumulative_upper *= 1.0 + daily_rate
        cumulative_envelopes.append(
            (cumulative_lower, cumulative_upper) if envelope_is_bounded else None
        )

    predicted_data: List[Dict[str, Any]] = []
    for idx, (ts, row) in enumerate(pred_df.iterrows()):
        date_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)

        close_price = round(float(row.get("close", 0) or 0), 4)

        sample_std_pct = None
        if sample_std_pct_series is not None and idx < len(sample_std_pct_series):
            val = sample_std_pct_series.iloc[idx]
            sample_std_pct = float(val) if pd.notna(val) else None

        samples_close_at_h = (
            samples_close[:, idx]
            if samples_close is not None and idx < samples_close.shape[1]
            else None
        )
        upper_bound, lower_bound, upper_bound_95, lower_bound_95 = _build_confidence_bands(
            point_close=close_price,
            days_ahead=idx + 1,
            ewma_vol=ewma_volatility,
            sample_std_pct=sample_std_pct,
            samples_close=samples_close_at_h,
            width_multiplier=band_multiplier,
        )
        envelope = cumulative_envelopes[idx] if idx < len(cumulative_envelopes) else None
        if envelope is not None:
            envelope_lower, envelope_upper = envelope
            lower_bound = max(lower_bound, envelope_lower)
            upper_bound = min(upper_bound, envelope_upper)
            lower_bound_95 = max(lower_bound_95, envelope_lower)
            upper_bound_95 = min(upper_bound_95, envelope_upper)
        # 区间同样吸附到报价网格，并把吸附后的包含关系重新固定为
        # 95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界，避免吸附造成跨界。
        _tick = _tick_size_for(stock_code)
        upper_bound = _snap_to_tick(upper_bound, _tick)
        lower_bound = _snap_to_tick(lower_bound, _tick)
        upper_bound_95 = _snap_to_tick(upper_bound_95, _tick)
        lower_bound_95 = _snap_to_tick(lower_bound_95, _tick)
        upper_bound = max(upper_bound, close_price)
        upper_bound_95 = max(upper_bound_95, upper_bound)
        lower_bound = min(max(lower_bound, _tick), close_price)
        lower_bound_95 = min(max(lower_bound_95, _tick), lower_bound)

        predicted_data.append(
            {
                "date":   date_str,
                "open":   round(float(row.get("open",   0) or 0), 4),
                "high":   round(float(row.get("high",   0) or 0), 4),
                "low":    round(float(row.get("low",    0) or 0), 4),
                "close":  close_price,
                "volume": round(float(row.get("volume", 0) or 0), 2),
                "upper_bound": upper_bound,
                "lower_bound": lower_bound,
                "upper_bound_95": upper_bound_95,
                "lower_bound_95": lower_bound_95,
                "sample_std_pct": round(sample_std_pct * 100, 3) if sample_std_pct is not None else None,
                "prob_up": prob_up_list[idx] if idx < len(prob_up_list) else None,
                "turn_point": turn_points[idx] if idx < len(turn_points) else None,
                "reliable_horizon": idx < reliable_horizon,
            }
        )
    return predicted_data


def _maybe_record_next_day_ledger(
    *,
    stock_code: str,
    stock_name: Optional[str],
    last_ts: Any,
    target_ts: Any,
    summary: Dict[str, Any],
    intraday_degraded: bool,
    session_in_progress: bool,
) -> None:
    """历史留存（不可修改、滚动保留一月）：**只留正式次日预测**，留存失败绝不影响预测。

    2026-10-15 从 ``forecast_klines`` 抽出（当时 763 行）。为什么只留「非交易时段生成的」：

    1. 锚点随价移动——实测 600641 2026-10-09 12:37 锚点 42.13、当日收盘 44.66，行内预测价
       整体偏低 5.9%，作为「次日预测」对照会凭空放大偏离；
    2. 旧 ``UNIQUE(stock_code, target_date)`` + ``INSERT OR IGNORE`` 保留首条，这条盘中行会
       **挡住**收盘后的正式行（600641 15:04 那次就被丢弃）。

    另外：``KRONOS_NEXT_DAY_LEDGER_FORCE`` 可强制留存（会显式打警告说明锚点可能是盘中价）；
    盘中实时取数失败导致降级时同样不写，避免把降级预测当成真实预测参与回测定级。
    """
    force_ledger_write = _env_truthy("KRONOS_NEXT_DAY_LEDGER_FORCE")
    anchor_unfinished_today = False
    if not force_ledger_write:
        try:
            from src.core.trading_calendar import get_market_now, infer_market_phase

            _ledger_market = resolve_market_for_timestamps(stock_code)
            _ledger_now = get_market_now(_ledger_market)
            _ledger_phase = infer_market_phase(_ledger_market, _ledger_now)
        except Exception:  # noqa: BLE001 - 拿不到日历就按当地时间兜底判断
            _ledger_market = resolve_market_for_timestamps(stock_code)
            _ledger_now = datetime.now()
            _ledger_phase = None
        anchor_unfinished_today = _anchor_is_unfinished_today(
            pd.to_datetime(last_ts).date(),
            _ledger_now,
            _ledger_market,
            _ledger_phase,
        )
    if _should_retain_next_day_forecast(
        intraday_degraded=intraday_degraded,
        session_in_progress=session_in_progress,
        anchor_is_unfinished_today=anchor_unfinished_today,
        force=force_ledger_write,
    ):
        if force_ledger_write and (intraday_degraded or session_in_progress):
            logger.warning(
                "[Kronos] 强制留存 %s：锚点 %s（盘中/降级状态被显式忽略，"
                "该行会按 predicted_at 留痕，请知悉其锚点可能是盘中价）",
                stock_code,
                last_ts.strftime("%Y-%m-%d %H:%M:%S") if hasattr(last_ts, "strftime") else last_ts,
            )
        try:
            from src.services.kronos.next_day_ledger import record_forecast

            record_forecast(
                stock_code=stock_code,
                stock_name=stock_name,
                as_of_date=last_ts,
                target_date=target_ts,
                summary=summary,
                market=resolve_market_for_timestamps(stock_code),
                engine_tier="kronos",
                source_path="kronos-panel",
            )
        except Exception as exc:  # noqa: BLE001 - 留存失败不影响预测
            logger.warning("[Kronos] 次日预测留存失败 %s: %s", stock_code, exc)
    elif anchor_unfinished_today:
        logger.info(
            "[Kronos] 跳过留存 %s：锚点 %s 是今天（尚未收盘），盘中快照不入库",
            stock_code,
            pd.to_datetime(last_ts).strftime("%Y-%m-%d %H:%M:%S"),
        )


def _assemble_forecast_result(
    *,
    stock_code: str,
    stock_name: Optional[str],
    model_type: str,
    historical_data: List[Dict[str, Any]],
    predicted_data: List[Dict[str, Any]],
    summary: Dict[str, Any],
    quality: Any,
    scenario: Any,
    engine_signal: Any,
    last_ts: Any,
    target_ts: Any,
    intraday_degraded: bool,
    requested_params: Dict[str, Any],
    effective_params: Dict[str, Any],
    param_adjustments: Dict[str, Any],
) -> Dict[str, Any]:
    """§12：把上面各步的产物组装成对外返回的预测结果（统一入口，避免字段漏接）。

    2026-10-15 从 ``forecast_klines`` 抽出（当时 763 行）。**两处就地写入 summary**，
    调用顺序有约束：必须在 ``_maybe_record_next_day_ledger`` 之前调用，留痕判据才看得到标记。

    1. 盘中降级标记 —— ``require_intraday=True`` 本应走联网分支拿当日实时 bar；但若 6 个数据源
       全失败，``_prepare_history_df`` 会静默回退到仓库：锚点停在上一交易日，而 ``is_stale``
       拿"上一交易日 vs 上一交易日"比较仍为 False，全链路没有任何信号（实测 2026-10-09 13:38：
       腾讯 501 + 东财断连 + Yahoo 无数据 + Pydtx 无服务器 + Baostock 黑名单 → 回退仓库，
       锚点 10-08 收 45.32，而当日实际开 44.20）。这里显式标出，并据此**阻断台账写入**，
       避免把降级预测当成真实预测参与回测定级。
    2. 参数调整镜像 —— ``param_adjustments`` 非空时写 ``summary["inference_param_adjustments"]``，
       让面板能说明"参数被抬到了周期最低质量线"。
    """
    if intraday_degraded and isinstance(summary.get("data_freshness"), dict):
        summary["data_freshness"]["intraday_degraded"] = True
        summary["data_freshness"]["intraday_degraded_reason"] = (
            "盘中实时取数失败，已回落至上一交易日收盘"
        )
        summary["next_day_intraday_degraded"] = True

    if param_adjustments:
        summary["inference_param_adjustments"] = param_adjustments

    return {
        "success":         True,
        "stock_code":      stock_code,
        "stock_name":      stock_name or stock_code,
        "model_type":      model_type,
        "historical_data": historical_data,
        "predicted_data":  predicted_data,
        "summary":         summary,
        "quality":         quality,
        "scenario":        scenario,
        "engine_signal":   engine_signal,
        "as_of_date":      last_ts.strftime("%Y-%m-%d"),
        "generated_at":    datetime.now().astimezone().isoformat(timespec="seconds"),
        "next_trading_date": (
            target_ts.strftime("%Y-%m-%d") if target_ts is not None else None
        ),
        "data_freshness": summary.get("data_freshness"),
        "inference_params": {
            "requested": requested_params,
            "effective": effective_params,
            "adjustments": param_adjustments,
        },
    }


def _calibrate_prediction_path(
    pred_df: pd.DataFrame,
    last_close: float,
    ewma_vol: float,
    historical_closes: pd.Series,
    consensus_score: Optional[float],
) -> tuple[pd.DataFrame, float]:
    """Shrink extreme model paths toward the recent drift when technical consensus is weak.

    Kronos is useful for distribution shape, but on low-consensus samples its median path can
    overshoot.  The calibration keeps direction while reducing magnitude; high-consensus paths
    remain almost unchanged.
    """
    if pred_df is None or pred_df.empty or last_close <= 0:
        return pred_df, 1.0

    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))
    if consensus >= 60.0:
        factor = 0.9
    elif consensus >= 40.0:
        factor = 0.72
    else:
        factor = 0.55

    recent_daily_drift = 0.0
    closes = pd.to_numeric(historical_closes, errors="coerce").dropna()
    if len(closes) >= 6 and float(closes.iloc[-6]) > 0:
        recent_daily_drift = (float(closes.iloc[-1]) / float(closes.iloc[-6]) - 1.0) / 5.0
    elif len(closes) >= 2 and float(closes.iloc[-2]) > 0:
        recent_daily_drift = float(closes.iloc[-1]) / float(closes.iloc[-2]) - 1.0
    drift_cap = max(0.001, float(ewma_vol or 0.02) * 0.5)
    recent_daily_drift = max(-drift_cap, min(drift_cap, recent_daily_drift))

    calibrated = pred_df.copy()
    price_cols = ["open", "high", "low", "close"]
    calibrated[price_cols] = calibrated[price_cols].astype("float64")
    prev_raw_close = float(last_close)
    prev_calibrated_close = float(last_close)
    close_pos = calibrated.columns.get_loc("close")
    price_positions = {
        col: calibrated.columns.get_loc(col)
        for col in ("open", "high", "low")
    }

    for idx in range(len(calibrated)):
        raw_close = float(calibrated.iat[idx, close_pos])
        if not np.isfinite(raw_close) or raw_close <= 0 or prev_raw_close <= 0:
            continue
        raw_return = raw_close / prev_raw_close - 1.0
        calibrated_return = factor * raw_return + (1.0 - factor) * recent_daily_drift
        calibrated_close = prev_calibrated_close * (1.0 + calibrated_return)
        ratio = calibrated_close / raw_close

        calibrated.iat[idx, close_pos] = calibrated_close
        for col in ("open", "high", "low"):
            col_pos = price_positions[col]
            value = float(calibrated.iat[idx, col_pos])
            if np.isfinite(value):
                calibrated.iat[idx, col_pos] = value * ratio

        open_v = float(calibrated.iat[idx, price_positions["open"]])
        high_v = float(calibrated.iat[idx, price_positions["high"]])
        low_v = float(calibrated.iat[idx, price_positions["low"]])
        calibrated.iat[idx, price_positions["high"]] = max(high_v, open_v, calibrated_close)
        calibrated.iat[idx, price_positions["low"]] = min(low_v, open_v, calibrated_close)
        prev_raw_close = raw_close
        prev_calibrated_close = calibrated_close

    return calibrated, factor


# ─────────────────────────────────────────────────────────────────────────────
# 预测方向与置信度推断
# ─────────────────────────────────────────────────────────────────────────────
def _infer_prediction_direction(
    change_pct: float,
    up_ratio: float,
    dispersion_pct: Optional[float] = None,
) -> tuple[str, float]:
    """
    根据预测涨跌幅与阳线占比推断方向标签与置信度（0-100）。

    direction: up（看涨）/ down（看跌）/ range（震荡）
    confidence: 基于预测幅度与多空一致性给出的 0-100 分数，
                幅度越大、方向越一致时置信度越高；
                传入样本离散度（dispersion_pct）时按离散度衰减，
                样本越发散（分歧越大）置信度越低，避免过度自信。

    方向判定校准（2026-08-16）：
    1. 强方向阈值由 ±0.5% 上调至 ±1%，过滤噪声波动误判；
    2. 样本离散度 >= 10% 时强方向降级为 range（分歧过大，方向不可信），
       避免高波动标的（如 20cm 板）在路径发散时给出误导性看多看空。
    """
    # 分歧过大：不再给出强方向，避免「稳涨变暴跌」式的反向偏离
    if dispersion_pct is not None and dispersion_pct >= 10.0:
        direction = "range"
    elif change_pct >= 1.0:
        direction = "up"
    elif change_pct <= -1.0:
        direction = "down"
    else:
        direction = "range"

    # 多空分歧越小（up_ratio 越接近 0 或 100）置信度越高
    agreement = abs(up_ratio - 50.0) / 50.0  # 0.0 ~ 1.0
    magnitude = min(abs(change_pct) / 10.0, 1.0)  # 10% 以上视为满幅度
    confidence = 40.0 + 40.0 * agreement + 20.0 * magnitude

    # 样本离散度校准：离散度 >= 10% 时置信度最多衰减 50%
    if dispersion_pct is not None and dispersion_pct > 0:
        confidence *= 1.0 - min(dispersion_pct / 10.0, 0.5)

    return direction, round(max(0.0, min(confidence, 100.0)), 1)


# ─────────────────────────────────────────────────────────────────────────────
# 预测摘要统计
# ─────────────────────────────────────────────────────────────────────────────
def _build_summary(
    last_close: float,
    pred_df: pd.DataFrame,
    dispersion_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """从预测 DataFrame 计算摘要统计数据。"""
    closes = pred_df["close"].dropna()
    opens  = pred_df["open"].dropna()

    pred_final = float(closes.iloc[-1]) if len(closes) else last_close
    pred_max   = float(closes.max())    if len(closes) else last_close
    pred_min   = float(closes.min())    if len(closes) else last_close
    change_pct = round((pred_final - last_close) / last_close * 100, 2) if last_close else 0.0

    # 阳线（close >= open）计数
    up_days   = int((pred_df["close"] >= pred_df["open"]).sum())
    down_days = int((pred_df["close"] <  pred_df["open"]).sum())
    total     = up_days + down_days
    up_ratio  = round(up_days / total * 100, 1) if total else 50.0

    # 次日跳空预估及日内最大振幅 (做T核心指标)
    next_day_gap_pct = 0.0
    if len(opens) > 0 and last_close > 0:
        next_day_gap_pct = round((float(opens.iloc[0]) - last_close) / last_close * 100, 2)

    max_intraday_amplitude = 0.0
    if len(pred_df) > 0:
        amplitudes = (pred_df["high"] - pred_df["low"]) / pred_df["open"].replace(0, 1)
        max_intraday_amplitude = round(float(amplitudes.max()) * 100, 2)

    direction, confidence = _infer_prediction_direction(change_pct, up_ratio, dispersion_pct=dispersion_pct)

    return {
        "last_close":       round(last_close, 4),
        "pred_final_close": round(pred_final, 4),
        "pred_change_pct":  change_pct,
        "pred_max_close":   round(pred_max, 4),
        "pred_min_close":   round(pred_min, 4),
        "up_days":          up_days,
        "down_days":        down_days,
        "up_ratio":         up_ratio,
        "next_day_gap_pct": next_day_gap_pct,
        "max_intraday_amplitude_pct": max_intraday_amplitude,
        "direction":        direction,
        "confidence":       confidence,
        "dispersion_pct":   round(dispersion_pct, 3) if dispersion_pct is not None else None,
    }


# ⚠️ 重要（勿删）：次日四价的校准与 raw_*/model_raw_* 透出是归因基础。
# 融合方案只在展示层叠加，不覆盖这里的语义。
def _build_next_day_forecast(
    last_close: float,
    pred_df: pd.DataFrame,
    samples_close: Optional[np.ndarray],
    ewma_vol: float,
    dispersion_pct: Optional[float],
    consensus_score: Optional[float],
    data_quality_score: Optional[float],
    regime_risk_level: Optional[str],
    tick_size: float = 0.01,
    width_multiplier: float = 1.0,
    stock_code: str = "",
    volatility_pct: Optional[float] = None,
    limit_rate: Optional[float] = None,
    recent_amplitude_pct: Optional[float] = None,
    first_bar_dispersion_pct: Optional[float] = None,
    # 采样路径的高/低矩阵（S, pred_len）：仅采样档传入，用于并列留痕「样本分位口径」极值
    samples_high: Optional[np.ndarray] = None,
    samples_low: Optional[np.ndarray] = None,
) -> Dict[str, Any]:
    """Build a next-trading-day recommendation from the first predicted bar and sample distribution."""
    if pred_df is None or pred_df.empty or last_close <= 0:
        return {}

    first_bar = _extract_first_bar_ohlc(pred_df, last_close)
    next_open = _finite_price(first_bar.get("open"), last_close)
    next_high = _finite_price(first_bar.get("high"), max(next_open, last_close))
    next_low = _finite_price(first_bar.get("low"), min(next_open, last_close))
    next_close = _finite_price(first_bar.get("close"), last_close)

    # 次日四价构造（2026-10-11 重构）。raw_* 始终保留模型原始预测，供诊断/台账反推。
    #
    # 旧口径（现降级为回滚模式 KRONOS_NEXT_DAY_MODE=affine）：
    #   收盘 = 昨收 + 0.1×(模型收盘−昨收)、开盘 = 昨收（完全锚定）、高/低保留原始。
    #   问题：k 是与个股波动无关的**定值压缩**，任何标的都被压向昨收——
    #   实测 002912 涨停后次日开 −0.06% / 收 0.00%，等于用常数定义结果。
    #
    # 新口径（默认 clamp）：**信任模型输出，只在超出该股「波动隐含区间」时收敛**。
    #   σ = EWMA 日波动（%）；开盘允许 |偏离| ≤ λo×σ、收盘 ≤ λc×σ（默认 0.4 / 0.6σ）。
    #   于是「幅度」由该股真实波动决定：波动大的票四价自然打得开，波动小的票自然收敛，
    #   而模型给出的方向与相对幅度被完整保留（不再乘一个 0.1 的定值）。
    #   高/低仍按 KRONOS_NEXT_DAY_HILO_SHRINK 处理（默认 1.0 保持原始极值）。
    raw_open, raw_high, raw_low, raw_close = next_open, next_high, next_low, next_close

    def _next_day_lambda(name: str, default: float) -> float:
        try:
            return max(0.0, float(os.getenv(name, str(default)) or default))
        except (TypeError, ValueError):
            return default

    if (os.getenv("KRONOS_NEXT_DAY_MODE", "clamp") or "clamp").strip().lower() == "affine":
        if 0.0 <= NEXT_DAY_SHRINK < 1.0:
            next_close = last_close + NEXT_DAY_SHRINK * (next_close - last_close)
        if 0.0 <= NEXT_DAY_OPEN_ANCHOR < 1.0:
            next_open = last_close + NEXT_DAY_OPEN_ANCHOR * (next_open - last_close)
    else:
        sigma_pct = max(0.2, float(ewma_vol or 0.02) * 100.0)
        # 2026-10-11 二调：λ 放宽（开 0.4→0.8σ、收 0.6→1.2σ）——只在上限处兜底，
        # 让引擎/模型真实的日内幅度能完整透出（否则 6% 级 ATR 的票开盘仍被削平）。
        open_cap = _next_day_lambda("KRONOS_NEXT_DAY_OPEN_LAMBDA", 0.8) * sigma_pct
        close_cap = _next_day_lambda("KRONOS_NEXT_DAY_CLOSE_LAMBDA", 1.2) * sigma_pct
        next_open = last_close + max(-open_cap, min(open_cap, next_open - last_close))
        next_close = last_close + max(-close_cap, min(close_cap, next_close - last_close))
    if 0.0 <= NEXT_DAY_HILO_SHRINK < 1.0:
        next_high = last_close + NEXT_DAY_HILO_SHRINK * (next_high - last_close)
        next_low = last_close + NEXT_DAY_HILO_SHRINK * (next_low - last_close)

    change_pct = (next_close - last_close) / last_close * 100.0

    sample_count = 0
    raw_prob_up = 0.5
    prob_source = "sample-frequency"
    if samples_close is not None:
        arr = np.asarray(samples_close, dtype=float)
        if arr.ndim == 2 and arr.shape[1] > 0:
            first_closes = arr[:, 0]
            finite = first_closes[np.isfinite(first_closes) & (first_closes > 0)]
            sample_count = len(finite)
            if sample_count:
                raw_prob_up = float(np.mean(finite >= last_close))

    if sample_count:
        # Laplace smoothing avoids 0/100% confidence from only three identical samples.
        prob_up = (raw_prob_up * sample_count + 1.5) / (sample_count + 3.0)
    else:
        # 低层口径修复（2026-10-15）：无采样样本时（引擎/确定性档 = 线上绝大多数行）
        # 旧实现硬编码 raw_prob_up=0.5，再经 (0.5·0+1.5)/3 平滑，**恒定输出 50%**——
        # 这正是「上涨概率与实际上涨零相关」的根因：它不是概率，是常数。
        # 现改为用模型自己的口径给出真实概率：
        #     p = Φ( 预测涨跌幅 / 单日相对σ )，σ 与置信区间同源（见 _theoretical_sigma_rel），
        # 即「按模型自己认定的波动幅度，收盘站上昨收的概率」。口径与面板上的区间一致，
        # 可被台账逐日核对（概率与 σ 都会落库）。
        # σ 必须与「下一交易日区间」实际使用的那份一致（见函数末尾 _build_confidence_bands
        # 的调用：该调用不传 sample_std_pct，故 σ = ewma_vol·√1）。注意 dispersion_pct
        # 的单位是**百分数**（1.5 = 1.5%），而 _theoretical_sigma_rel 收的是**分数**——
        # 这里刻意不并入离散度：区间没用它，概率也不该用，否则概率与展示区间不同源。
        # 校准后的 σ（见 _PROB_SIGMA_SCALE：台账实测理论 σ 偏小 ≈1.84 倍 → 按 p50 放大 1.8 倍）
        sigma_rel = _theoretical_sigma_rel(ewma_vol, None) * _PROB_SIGMA_SCALE
        move_rel = (float(next_close) - float(last_close)) / float(last_close)
        prob_source = "model-band"
        prob_up = _normal_cdf(move_rel / sigma_rel) if sigma_rel > 0 else 0.5
    prob_up = max(0.05, min(0.95, prob_up))

    # ── 市场条件概率（第二层，2026-10-15）────────────────────────────────────
    # 事实：逐日「收涨比例」在近期台账里从 0.176 摆到 0.544（3.1 倍）——**日间市场状态
    # 是主方差来源**；用「当日实际收涨比例」做先验的上限测算，Brier 0.146 vs 单股口径
    # 0.218，空间在市场层。但「上一交易日的收涨比例」当先验是**反预测**的（0.281），
    # 所以先验必须来自次日大盘预报，而不是市场惯性。
    # 因此这里做两件互不干扰的事：
    #   ① 记录先验（NEXT_DAY_PROB_MARKET_PRIOR，默认开）→ 台账攒证据；
    #   ② 只有显式打开 NEXT_DAY_PROB_MARKET_CONDITIONAL 时，才把它并进概率数值；
    # 先验取数走「只读缓存 + 后台预热」，取不到就按没有先验处理，绝不阻塞预测请求。
    market_prior_pct = None
    if _env_flag("NEXT_DAY_PROB_MARKET_PRIOR", True):
        try:
            from src.services.quant.prob_calibration import (
                combine_with_market_prior,
                market_prior_up,
            )

            prior = market_prior_up()
            if prior and prior.get("prob_up") is not None:
                market_prior_pct = round(float(prior["prob_up"]) * 100.0, 2)
                if _env_flag("NEXT_DAY_PROB_MARKET_CONDITIONAL", False):
                    prob_up = max(0.05, min(0.95, combine_with_market_prior(
                        prob_up, float(prior["prob_up"]))))
                    prob_source = "market-conditional"
        except Exception:  # noqa: BLE001 - 先验不可用不得影响预测
            market_prior_pct = None

    # ── 样本分位极值（口径对照用，2026-10-15）────────────────────────────────
    # 展示用的高/低取自「平均路径」的极值，N 条采样路径一平均，极值就被平滑掉：
    # 实测采样档预测区间只有实际振幅的 0.70（引擎档 1.15），高/低包住率仅 40.4% / 36.6%。
    # 这里把「样本分位口径」的极值（84 分位的高 / 16 分位的低）**并列留痕**，
    # 不改任何展示值与交易用价；攒够台账后用同一批判定（包住率 + MAPE）决定是否切换。
    sample_high_ref = None
    sample_low_ref = None
    sample_band_n = 0
    if samples_high is not None and samples_low is not None:
        try:
            highs = np.asarray(samples_high, dtype=float)
            lows = np.asarray(samples_low, dtype=float)
            if highs.ndim == 2 and lows.ndim == 2 and highs.shape[1] > 0:
                first_high = highs[:, 0]
                first_low = lows[:, 0]
                mask = (np.isfinite(first_high) & np.isfinite(first_low)
                        & (first_high > 0) & (first_low > 0))
                first_high = first_high[mask]
                first_low = first_low[mask]
                sample_band_n = int(len(first_high))
                if sample_band_n >= 3:
                    tick = _tick_size_for(stock_code) if stock_code else 0.01
                    sample_high_ref = float(_snap_to_tick(np.percentile(first_high, 84), tick))
                    sample_low_ref = float(_snap_to_tick(np.percentile(first_low, 16), tick))
        except Exception:  # noqa: BLE001 - 对照口径失败不影响预测
            sample_high_ref = sample_low_ref = None

    ewma_pct = max(0.2, float(ewma_vol or 0.02) * 100.0)
    agreement = abs(prob_up - 0.5) * 2.0
    magnitude = min(abs(change_pct) / max(ewma_pct * 1.5, 0.75), 1.0)
    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))
    quality = 100.0 if data_quality_score is None else max(0.0, min(100.0, float(data_quality_score)))
    raw_confidence = 35.0 + 40.0 * agreement + 15.0 * magnitude
    confidence_components: Dict[str, Any] = {}
    try:
        from src.services.kronos.horizon_intelligence import calibrate_confidence

        confidence, confidence_components = calibrate_confidence(
            raw_confidence=raw_confidence,
            pred_len=1,
            up_ratio=prob_up * 100.0,
            dispersion_pct=first_bar_dispersion_pct if first_bar_dispersion_pct is not None else dispersion_pct,
            sample_count=sample_count,
            consensus_score=consensus,
            data_quality_score=quality,
            direction="up" if change_pct >= 0 else "down",
            stock_code=stock_code,
            volatility_pct=volatility_pct,
        )
        if regime_risk_level == "high":
            confidence = round(confidence * 0.90, 1)
        elif regime_risk_level == "elevated":
            confidence = round(confidence * 0.96, 1)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("质量调整失败（保留原置信度）")
        confidence = raw_confidence
        confidence *= 0.8 + 0.2 * (quality / 100.0)
        if consensus < 40.0:
            confidence *= 0.72
        elif consensus < 55.0:
            confidence *= 0.86
        if regime_risk_level == "high":
            confidence *= 0.85
        elif regime_risk_level == "elevated":
            confidence *= 0.94
        if sample_count < 3:
            confidence = min(confidence, 65.0)
        confidence = round(max(0.0, min(confidence, 100.0)), 1)

    neutral_band_pct = max(0.25, min(0.65, ewma_pct * 0.45))
    if change_pct >= neutral_band_pct and prob_up >= 0.56:
        direction = "up"
    elif change_pct <= -neutral_band_pct and prob_up <= 0.44:
        direction = "down"
    else:
        direction = "range"

    can_trade = confidence >= 58.0 and consensus >= 50.0 and regime_risk_level not in ("high", "crash")
    if direction == "up" and prob_up >= 0.60 and can_trade:
        action, action_label = "buy", "逢低买入"
        action_reason = (
            f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
            f"技术共识 {consensus:.0f} 分"
        )
    elif direction == "down" and prob_up <= 0.40 and can_trade:
        action, action_label = "sell", "逢高抛出"
        action_reason = (
            f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
            f"技术共识 {consensus:.0f} 分"
        )
    else:
        action, action_label = "hold", "震荡观望"
        if direction == "down":
            action_reason = (
                f"模型偏弱，预计 {change_pct:+.2f}%，但技术共识仅 {consensus:.0f} 分，"
                "暂不追空，等待方向确认"
            )
        elif direction == "up":
            action_reason = (
                f"模型偏强，预计 {change_pct:+.2f}%，但技术共识仅 {consensus:.0f} 分，"
                "暂不追高，等待回踩确认"
            )
        else:
            action_reason = (
                f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
                f"技术共识 {consensus:.0f} 分，方向不明"
            )

    upper, lower, _upper95, _lower95 = _build_confidence_bands(
        point_close=next_close,
        days_ahead=1,
        ewma_vol=ewma_vol,
        samples_close=(samples_close[:, 0] if sample_count else None),
        width_multiplier=width_multiplier,
    )
    upper, lower, _upper95, _lower95 = _cap_close_band(
        next_close,
        upper,
        lower,
        _upper95,
        _lower95,
        wick_high=next_high,
        wick_low=next_low,
    )
    lower, upper = clip_interval_to_price_limits(
        lower,
        upper,
        prev_close=last_close,
        days_ahead=1,
        limit_rate=limit_rate,
        ewma_vol=ewma_vol,
    )
    lower = min(lower, next_close)
    upper = max(upper, next_close)

    # 次日价位吸附到报价网格，并用吸附后的收盘价重算涨跌幅，
    # 保证「展示价」与「展示涨跌幅」自洽。
    s_open = _snap_to_tick(max(next_open, tick_size), tick_size)
    s_high = _snap_to_tick(max(next_high, next_open, next_close), tick_size)
    s_low = _snap_to_tick(min(next_low, next_open, next_close), tick_size)
    s_close = _snap_to_tick(max(next_close, tick_size), tick_size)
    s_high = max(s_high, s_open, s_close)
    s_low = min(s_low, s_open, s_close)
    s_low = max(s_low, tick_size)
    # ── L3 收盘区间（独立口径，2026-11-06）──────────────────────────────────
    # 旧口径直接把「面板 1σ 带 / 引擎理论带」当展示区间，但它的覆盖率从未校准
    # （台账实测采样档高低包住率仅 40.4% / 36.6%）。现改为：以**锚点收盘**为中枢、
    # 单日相对 σ 为量纲、z(level) × 校准系数给出区间，只考核覆盖率与带宽比，
    # 不再与点估计的展示高低混用同一组价格。σ 与概率同源（同一 σ、同一放大系数），
    # 保证「区间 / 概率」两层不会互相打架。
    from src.services.kronos.range_probability import canonical_close_range

    sigma_rel_range = _theoretical_sigma_rel(ewma_vol, None) * _PROB_SIGMA_SCALE
    _range_low, _range_high, range_level, range_source = canonical_close_range(
        last_close, sigma_rel_range
    )
    _range_low, _range_high = clip_interval_to_price_limits(
        _range_low,
        _range_high,
        prev_close=last_close,
        days_ahead=1,
        limit_rate=limit_rate,
        ewma_vol=ewma_vol,
    )
    s_range_low = min(max(_snap_to_tick(_range_low, tick_size), tick_size), s_close)
    s_range_high = max(_snap_to_tick(_range_high, tick_size), s_close)
    change_pct = (s_close - last_close) / last_close * 100.0

    # 盘中区间风险：预测振幅相对该股近 20 日实际振幅的缺口。
    # 只做提示，不改动任何预测价（区间自适应缩放是后续独立议题）。
    # 注意：振幅必须用**模型原始预测**（raw_*）计算，而非收缩后的展示价——
    # 它表达"模型认为次日盘中会有多大波动"，是风险提示的比较基准；
    # 用收缩价会把该提示变成常态误报（k=0.1 时振幅被压到约 1/10，ratio 虚高）。
    _a_high = _snap_to_tick(max(raw_high, raw_open, raw_close), tick_size)
    _a_low = _snap_to_tick(min(raw_low, raw_open, raw_close), tick_size)
    _a_open = _snap_to_tick(max(raw_open, tick_size), tick_size)
    pred_amplitude_pct = round((_a_high - _a_low) / _a_open * 100.0, 2) if _a_open > 0 else None
    amplitude_ratio = None
    range_risk = None
    if recent_amplitude_pct and pred_amplitude_pct and pred_amplitude_pct > 0:
        amplitude_ratio = round(float(recent_amplitude_pct) / pred_amplitude_pct, 2)
        range_risk = "high" if amplitude_ratio >= AMPLITUDE_RISK_RATIO else "normal"

    # ── L4 概率再校准（2026-11-06）────────────────────────────────────────────
    # 一只字段只承担一个 KPI：这里的 ``next_day_prob_up`` 是**展示/落库的校准概率**，
    # 只考核 Brier 与分箱单调性；方向标签与动作语义仍用内部 ``prob_up``（原始口径），
    # 避免校准把「方向判断」一起改掉而无法归因。未配置校准表时恒等映射。
    from src.services.kronos.range_probability import calibrate_next_day_prob

    prob_raw_pct = round(prob_up * 100.0, 1)
    prob_out_pct, prob_calibration = calibrate_next_day_prob(prob_raw_pct)

    return {
        "next_day_open": s_open,
        "next_day_high": s_high,
        "next_day_low": s_low,
        "next_day_close": s_close,
        "next_day_change_pct": round(change_pct, 2),
        "next_day_prob_up": round(prob_out_pct if prob_out_pct is not None else prob_up * 100.0, 1),
        # 原始概率与校准口径留痕：台账/审计脚本据此复核「校准前后」的 Brier，
        # 也保证任何一次回滚都能看到当时到底展示的是哪一档。
        "next_day_prob_raw": prob_raw_pct,
        "next_day_prob_calibration": prob_calibration,
        # 概率口径留痕：来源（sample-frequency = 采样频率 / model-band = 模型自身区间口径）
        # 与所用 σ，供台账落库后逐日核对与再校准（见 scripts/audit_next_day_probability.py）。
        "next_day_prob_up_source": prob_source,
        # 台账里记的也是**校准后**的 σ：否则下一次复盘拿旧口径的 σ 去比，会把校准成果误判成"更差"
        "next_day_prob_sigma_pct": round(
            _theoretical_sigma_rel(ewma_vol, None) * _PROB_SIGMA_SCALE * 100.0, 3),
        # 市场先验（%）：仅记录不改数值；供台账逐日核对「市场条件概率值不值得启用」。
        "next_day_prob_market_prior": market_prior_pct,
        # 样本分位口径的极值（仅采样档有）：与展示用的「平均路径极值」并列落库，
        # 供逐日对照包住率/MAPE 后决定是否切换（见脚本 tune_next_day_calibration.py）。
        "next_day_sample_high": sample_high_ref,
        "next_day_sample_low": sample_low_ref,
        "next_day_sample_band_n": sample_band_n or None,
        "next_day_direction": direction,
        "next_day_confidence": confidence,
        "next_day_confidence_components": confidence_components,
        "next_day_action": action,
        "next_day_action_label": action_label,
        "next_day_action_reason": action_reason,
        # L3 收盘区间（覆盖率口径）：level 是覆盖目标，source 标识是否用了拟合系数。
        "next_day_range_low": s_range_low,
        "next_day_range_high": s_range_high,
        "next_day_range_level": round(float(range_level), 4),
        "next_day_range_source": range_source,
        "next_day_consensus_score": round(consensus, 1),
        "next_day_data_quality_score": round(quality, 1),
        "next_day_pred_amplitude_pct": pred_amplitude_pct,
        "next_day_recent_amplitude_pct": recent_amplitude_pct,
        "next_day_amplitude_ratio": amplitude_ratio,
        "next_day_range_risk": range_risk,
        # 模型原始预测（未收缩/未锚定）：供台账逐字段归因（如"开盘锚定后 MAE 降了多少"）。
        # ForecastSummary 未设 extra="forbid"，这些额外键会被 HTTP 响应忽略、不进前端。
        "next_day_raw_open": round(raw_open, 3),
        "next_day_raw_high": round(raw_high, 3),
        "next_day_raw_low": round(raw_low, 3),
        "next_day_raw_close": round(raw_close, 3),
    }


def _align_pred_path_to_next_day(
    pred_df: Optional[pd.DataFrame],
    next_day_summary: Optional[Dict[str, Any]],
) -> Optional[pd.DataFrame]:
    """把预测路径对齐到「下一交易日」卡片口径：首根逐字段一致，其余整体平移保持连续。

    ``predicted_data``（K 线图）直接取自 ``pred_df`` —— 路径校准 + 报价网格吸附后的模型
    输出，**未**做次日分量处理；而卡片展示的是 ``next_day_*``（开盘锚定昨收、收盘按
    NEXT_DAY_SHRINK 收缩、高/低保持模型原始）。同屏两者会打架，实测 600641 2026-10-09：
    图首根 open 44.75 / 卡片 45.00、收盘 43.66 / 44.87。

    两步处理：

    1. 首根改写为卡片四个价 —— 图上「下一交易日」那一根与卡片逐字段一致；
    2. 其余 K 线按首根收盘的位移整体平移（``delta = 卡片收盘 − 原始首根收盘``）。
       恒定位移保持所有**绝对差**不变，因此原路径上「上一根收盘 → 下一根开盘」的衔接
       关系被原样保留：输入连续则输出仍连续，对齐本身不会新增跳空。路径自身若存在细微
       缺口（``_calibrate_prediction_path`` 是逐根各自缩放，理论上会引入不连续），平移后
       仍是同样大小的缺口，既不被放大也不被抹平。
       OHLC 同位移 ⇒ 每根 K 线的实体/影线形状完全保留，图上只是整体抬升/下压（注意恒定
       位移保持的是绝对差，不是涨跌幅百分比）。

    注意：本函数只改 K 线图用的 ``pred_df``。``summary`` 的「预测终值 / 最高最低收盘」
    由 _build_summary 在平移之前算好，仍是模型原始口径（高/低保留原始输出是既定要求）。
    """
    if pred_df is None or pred_df.empty:
        return pred_df
    price_columns = [c for c in ("open", "high", "low", "close") if c in pred_df.columns]
    if len(price_columns) != 4:
        return pred_df
    summary = next_day_summary or {}
    keys = ("next_day_open", "next_day_high", "next_day_low", "next_day_close")
    values = [summary.get(key) for key in keys]
    if not all(isinstance(v, (int, float)) and np.isfinite(v) and v > 0 for v in values):
        return pred_df

    aligned = pred_df.copy()
    positions = [aligned.columns.get_loc(column) for column in price_columns]
    first_close = float(aligned.iloc[0, aligned.columns.get_loc("close")])
    aligned.iloc[0, positions] = [float(value) for value in values]

    delta = float(values[3]) - first_close
    if delta != 0.0 and len(aligned) > 1:
        aligned.iloc[1:, positions] = (
            pred_df.iloc[1:][price_columns].to_numpy(dtype=float) + delta
        )
    return aligned


def _reclip_future_bars_after_next_day_alignment(
    pred_df: Optional[pd.DataFrame],
    *,
    ewma_vol: Optional[float],
    limit_rate: Optional[float],
    stock_code: str,
    stock_name: Optional[str],
) -> Optional[pd.DataFrame]:
    """Reapply per-target-day OHLC caps after shifting the path to the next-day card.

    The aligned first bar is the card's already-validated OHLC. Later bars are anchored
    to that final close and must be reclipped because the alignment shift can change their
    percentage move relative to the previous close.
    """
    if pred_df is None or len(pred_df) <= 1:
        return pred_df
    first_bar = pred_df.iloc[:1].copy()
    tail = _apply_price_limit(
        pred_df.iloc[1:].copy(),
        last_close=float(first_bar["close"].iloc[0]),
        limit_rate=limit_rate,
        ewma_vol=ewma_vol,
        stock_code=stock_code,
        stock_name=stock_name,
    )
    return pd.concat([first_bar, tail], axis=0).reindex(columns=pred_df.columns)


# ─────────────────────────────────────────────────────────────────────────────
# 交易日时间戳生成（跳过周末与节假日）
# ─────────────────────────────────────────────────────────────────────────────
def _make_trading_timestamps(last_date: pd.Timestamp, pred_len: int, market: str = "cn") -> pd.DatetimeIndex:
    """
    生成未来 pred_len 个交易日时间戳。

    优先使用 exchange-calendars 交易日历跳过节假日（与全库交易日口径一致）；
    日历不可用时回退到 bdate_range（仅跳过周末）。
    """
    try:
        from src.core.trading_calendar import is_market_open

        out: List[pd.Timestamp] = []
        cur = last_date.normalize() + pd.Timedelta(days=1)
        while len(out) < pred_len:
            if is_market_open(market, cur.date()):
                out.append(cur)
            cur += pd.Timedelta(days=1)
        return pd.DatetimeIndex(out)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("交易日历构建失败（回退 bdate_range）")
        return pd.bdate_range(
            start=last_date + pd.Timedelta(days=1),
            periods=pred_len,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 历史数据准备（预测与自评估共用）
# ─────────────────────────────────────────────────────────────────────────────
def resolve_market_for_timestamps(stock_code: str) -> str:
    """解析股票所属市场，用于生成与市场一致的未来交易日时间戳。"""
    try:
        from src.core.trading_calendar import get_market_for_stock

        return get_market_for_stock(stock_code) or "cn"
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("市场识别失败（默认 cn）")
        return "cn"


def _resolve_warehouse_path():
    """本地全市场日线仓库路径（支持 ``KRONOS_WAREHOUSE_PATH`` 指向离线快照）。"""
    from pathlib import Path

    override = os.environ.get("KRONOS_WAREHOUSE_PATH")
    return Path(override) if override else Path(__file__).resolve().parents[3] / "data" / "warehouse.duckdb"


#: 仓库历史列（单只与批量必须完全一致，否则注入路径会悄悄改变下游口径）
_WAREHOUSE_HISTORY_SQL_COLUMNS = (
    "open, high, low, close, volume, amount, pct_chg, "
    "ma5, ma10, ma20, volume_ratio, turnover_rate"
)


def _load_warehouse_history(stock_code: str) -> Optional[pd.DataFrame]:
    """Load one stock's daily history from the local full-market warehouse."""
    try:
        from data_provider.base import normalize_stock_code

        # 允许离线长任务指向仓库快照（KRONOS_WAREHOUSE_PATH）。
        # 盘后增量刷新（runtime_scheduler，默认 15:35）会独占写锁，与这里的 read_only
        # 打开冲突，使整批股票被静默跳过——2026-10-07 实测 180 只里 156 只因此失败，
        # 且残缺结果仍被判为 active。未设置该环境变量时行为完全不变。
        warehouse_path = _resolve_warehouse_path()
        if not warehouse_path.is_file():
            return None


        code = normalize_stock_code(stock_code)
        connection = open_duckdb_readonly(str(warehouse_path))
        try:
            frame = connection.execute(
                f"""
                SELECT trade_date AS date, {_WAREHOUSE_HISTORY_SQL_COLUMNS}
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date
                """,
                [code],
            ).df()
        finally:
            connection.close()
        return frame if frame is not None and not frame.empty else None
    except Exception as exc:  # noqa: BLE001 - warehouse is an optional local fallback
        logger.warning("[Kronos] 仓库历史补齐失败 %s: %s", stock_code, exc)
        return None


def load_warehouse_history_bulk(stock_codes: Any) -> Dict[str, pd.DataFrame]:
    """批量读取多只股票的仓库日线（一次查询），供盘后全量预测复用。

    为什么：``_load_warehouse_history`` 每只开一次 DuckDB 读连接、单独查一次，
    线上实测 45–93ms/只，全市场 5.4k 只要 4–8 CPU·分钟。改成按批 ``code IN (...)``
    一次扫描后，1000 只实测 0.6s（≈0.6ms/只）。

    列与单只读取完全一致；返回 ``{code: DataFrame(date, open, ...)}``，
    空结果/异常一律返回 ``{}``（调用方回退到单只读取，行为不变）。
    """
    try:
        from data_provider.base import normalize_stock_code

        codes = []
        seen = set()
        for raw in stock_codes or []:
            code = normalize_stock_code(str(raw or ""))
            if code and code not in seen:
                seen.add(code)
                codes.append(code)
        if not codes:
            return {}
        warehouse_path = _resolve_warehouse_path()
        if not warehouse_path.is_file():
            return {}
        placeholders = ",".join("?" for _ in codes)
        connection = open_duckdb_readonly(str(warehouse_path))
        try:
            frame = connection.execute(
                f"""
                SELECT code, trade_date AS date, {_WAREHOUSE_HISTORY_SQL_COLUMNS}
                FROM daily_bars
                WHERE code IN ({placeholders})
                ORDER BY code, trade_date
                """,
                codes,
            ).df()
        finally:
            connection.close()
        if frame is None or frame.empty:
            return {}
        return {
            str(code): group.drop(columns=["code"]).reset_index(drop=True)
            for code, group in frame.groupby("code", sort=False)
        }
    except Exception as exc:  # noqa: BLE001 - 批量预取失败即回退单只读取
        logger.warning("[Kronos] 批量读取仓库历史失败（回退单只读取）: %s", exc)
        return {}


def _env_truthy(name: str) -> bool:
    """环境变量布尔开关（1 / true / yes / on 视为开启）。"""
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


def _should_retain_next_day_forecast(
    *,
    intraday_degraded: bool,
    session_in_progress: bool,
    anchor_is_unfinished_today: bool = False,
    force: bool = False,
) -> bool:
    """这次预测要不要写进「下一交易日预测」台账。

    默认只留**正式次日预测**：非交易时段生成（锚点就是最近收盘价）、没有盘中降级，
    且**锚点所属交易日已经收盘**——否则写进去的就是「锚点=当天盘中价」的快照：
    它的偏离会凭空放大，而且按 ``UNIQUE(stock_code, target_date)`` 保留首条的规则，
    还会把当天收盘后那条正式行挤掉（实测 2026-10-12 午休时段就有 6 只这样进来的）。

    ``force`` 是运维显式补跑开关（``KRONOS_NEXT_DAY_LEDGER_FORCE=1``）：清理误写、
    漏跑、或要立刻补一条留存时用。开启后跳过上面两道守卫，但操作者要显式承担
    「锚点可能是盘中价」带来的偏差 —— 行里仍然如实记着 as_of_date 与 predicted_at。
    """
    if force:
        return True
    if anchor_is_unfinished_today:
        return False
    return not intraday_degraded and not session_in_progress


#: 各市场当地收盘小时（交易日历拿不到时用它兜底判断「今天收盘了吗」）。
_CLOSE_HOUR_BY_MARKET = {"cn": 15, "hk": 16, "us": 16}


def _anchor_is_unfinished_today(anchor_date, market_now, market: str = "cn", phase: Any = None) -> bool:
    """锚点落在「今天」且今天还没收盘 → 属于盘中/午休快照。

    ``phase`` 走交易日历（能识别节假日）；拿不到时退回「当地收盘小时」兜底。
    """
    if anchor_date is None or market_now is None:
        return False
    if anchor_date != market_now.date():
        return False
    if phase is not None:
        try:
            from src.core.trading_calendar import MarketPhase

            return phase != MarketPhase.POSTMARKET
        except Exception:  # noqa: BLE001 - 枚举不可用就退回小时判断
            pass
    return market_now.hour < _CLOSE_HOUR_BY_MARKET.get(str(market or "cn").lower(), 15)


def _warehouse_history_is_fresh(
    frame: Optional[pd.DataFrame],
    *,
    stock_code: str,
    min_rows: int = 20,
    require_intraday: bool = False,
) -> bool:
    """Return whether warehouse history covers the latest reusable trading day.

    ``require_intraday=True``（**仅预测路径**）时，若当前处于交易时段，则要求仓库覆盖到
    **今天**。盘中仓库不可能有当日 bar（盘后 15:35 才增量刷新），于是必然回退到联网分支，
    由 ``get_daily_data`` 注入当日实时 bar。

    否则预测锚点会停在上一收盘日、而目标日被算成"今天"，与实时价严重偏离——
    实测 2026-10-09 盘中 600641：锚点 10-08 收 45.32，实时已 42.13(-7.04%)，
    面板却显示"次日开盘 46.28(+2.12%)"。

    验证/回放路径（evaluation）必须保持 ``False``：它按"已完成交易日"口径核对，
    注入未完成的当日 bar 会污染验证样本。
    """
    if frame is None or frame.empty or len(frame) < min_rows:
        return False
    try:
        dates = pd.to_datetime(frame["date"], errors="coerce").dropna()
        if dates.empty:
            return False
        from src.core.trading_calendar import (
            MarketPhase,
            get_effective_trading_date,
            get_market_now,
            infer_market_phase,
        )

        market = resolve_market_for_timestamps(stock_code)
        required_date = get_effective_trading_date(market)
        if require_intraday:
            market_now = get_market_now(market)
            market_today = market_now.date()
            # 同上：必须按「此刻是否在盘中」判断，不能只判「今天是不是交易日」。
            # 否则凌晨 0 点（当天是交易日但尚未开盘）也会把 requirement 抬到「今天」，
            # 逼预测走联网分支、并可能拿到一根日期为「今天」的占位 bar。
            session_live = infer_market_phase(market, market_now) in (
                MarketPhase.INTRADAY,
                MarketPhase.LUNCH_BREAK,
                MarketPhase.CLOSING_AUCTION,
            )
            if session_live:
                required_date = max(required_date, market_today)
        return dates.max().date() >= required_date
    except Exception as exc:  # noqa: BLE001 - fail back to network
        logger.debug("[Kronos] warehouse freshness check failed for %s: %s", stock_code, exc)
        return False


def _anchor_bar_volume(df: pd.DataFrame, quote: Any) -> Optional[float]:
    """实时锚点 bar 的成交量（股），缺失时前向携带历史量。

    实时报价的 ``volume`` 可能是 ``None`` / ``0``（部分行情源只给价不给量，或集合竞价、
    停牌阶段尚无成交）。此处**不能**写 0：Kronos 把成交量一并 token 化，而锚点 bar 是
    决定下一根预测最强的那个 token，写 0 等于告诉模型「今日量能崩塌」，会系统性拉偏
    原始首根 bar。

    历史上最后一个有效量前向携带可保持量级连续；历史本身无量时返回 ``None``，
    交由预测器内部的 ffill/bfill 处理。
    """
    try:
        raw = getattr(quote, "volume", None)
        value = float(raw) if raw is not None else 0.0
    except (TypeError, ValueError):
        value = 0.0
    if np.isfinite(value) and value > 0:
        return float(value)
    if "volume" in df.columns:
        history = pd.to_numeric(df["volume"], errors="coerce")
        history = history[np.isfinite(history) & (history > 0)]
        if len(history):
            return float(history.iloc[-1])
    return None


def _anchor_bar_amount(quote: Any, price: float, volume: Optional[float]) -> float:
    """实时锚点 bar 的成交额（元）：优先取报价，缺失时用 ``价 × 量`` 兜底。"""
    try:
        raw = float(getattr(quote, "amount", None) or 0.0)
    except (TypeError, ValueError):
        raw = 0.0
    if np.isfinite(raw) and raw > 0:
        return float(raw)
    if volume is not None and np.isfinite(volume) and volume > 0:
        return float(price) * float(volume)
    return float("nan")


def _prepare_history_df(
    stock_code: str,
    lookback: int,
    manager: Optional[Any] = None,
    require_intraday: bool = False,
    preset_df: Optional[pd.DataFrame] = None,
) -> tuple[Optional[pd.DataFrame], str]:
    """
    获取并预处理历史日 K 线，返回 (清洗后的 DataFrame, 数据源名)。

    与自评估（evaluate_stock）共用同一管线，确保预测与验证的数据口径一致：
    1. 拉取 lookback+60 天原始数据
    2. 列名统一 / 类型转换 / amount 补全
    3. StandardDataCleaner 标准化清洗（缺失插值、毛刺平滑、物理约束）
    4. 截取最近 lookback 根

    ``require_intraday=True``：预测路径专用。交易时段内要求数据覆盖到今日，
    从而绕过仓库捷径、走联网分支拿到注入的当日实时 bar（见
    ``_warehouse_history_is_fresh``）。验证/回放路径保持默认 False。

    ``preset_df``：盘后全量批量的「同批预取」注入。命中时跳过单只 DuckDB 查询，
    但**仍然走 freshness 判定**——不新鲜时照旧回退联网/实时注入，语义不变。
    """
    if manager is None:
        from data_provider.base import DataFetcherManager  # noqa: PLC0415

        manager = DataFetcherManager()

    warehouse_df = preset_df if preset_df is not None else _load_warehouse_history(stock_code)
    if _warehouse_history_is_fresh(
        warehouse_df, stock_code=stock_code, min_rows=20, require_intraday=require_intraday
    ):
        df = warehouse_df
        data_source = "warehouse.duckdb"
    else:
        df = None
        data_source = ""
        try:
            df, data_source = manager.get_daily_data(stock_code, days=lookback + 60, min_rows=20)
        except Exception as exc:  # noqa: BLE001 - warehouse fallback remains available
            logger.warning("[Kronos] 网络历史获取失败 %s: %s", stock_code, exc)

        if (df is None or df.empty or len(df) < 20) and warehouse_df is not None and not warehouse_df.empty:
            if df is not None and not df.empty:
                network_df = df.copy()
                if "date" not in network_df.columns and "timestamps" in network_df.columns:
                    network_df = network_df.rename(columns={"timestamps": "date"})
                combined = pd.concat([warehouse_df, network_df], ignore_index=True, sort=False)
                combined["date"] = pd.to_datetime(combined["date"], errors="coerce")
                combined = (
                    combined.dropna(subset=["date"])
                    .sort_values("date")
                    .drop_duplicates(subset=["date"], keep="last")
                    .reset_index(drop=True)
                )
                df = combined
                data_source = f"{data_source}+warehouse.duckdb" if data_source else "warehouse.duckdb"
            else:
                df = warehouse_df
                data_source = "warehouse.duckdb"

    if df is None or df.empty:
        return None, data_source

    df = df.copy()
    if "date" in df.columns:
        df = df.rename(columns={"date": "timestamps"})
    df["timestamps"] = pd.to_datetime(df["timestamps"])
    df = df.sort_values("timestamps").reset_index(drop=True)

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("volume", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # 补全 amount 列（Kronos 内部需要；如无则用 close * volume 近似）
    if "amount" not in df.columns or df["amount"].isna().all():
        df["amount"] = df["close"] * df.get("volume", pd.Series(0, index=df.index)).fillna(0)

    df = df.dropna(subset=["open", "high", "low", "close"])

    try:
        from src.services.data_preprocessing import StandardDataCleaner

        # 传入市场，让连续性检查按交易所日历排除节假日休市，避免长假被误报成断层。
        df = StandardDataCleaner.process(
            df,
            max_allowed_missing_days=3,
            market=resolve_market_for_timestamps(stock_code),
            symbol=stock_code,
        )
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.error("[DataCleaner] 数据清洗失败: %s", e)
        # 清洗失败不阻断预测流程，继续使用原 DataFrame

    # 数据未覆盖「今天」时，用实时行情补一根当日 bar 作为锚点。
    #
    # 触发场景：联网 EOD 尚未发布 / 被限流（Tencent 501、Yahoo 延迟），且仓库增量刷新
    # 还没跑（默认 15:35）或失败。实测 2026-10-09 15:1x：仓库最新仅 10-08（刷新服务前一晚
    # 因 DuckDB 锁冲突失败），锚点停在 10-08 收 45.32，而当日实际开 44.20 —— 次日卡因此
    # 凭空偏高 +2.5%。此时实时行情是可用的：同一次请求里 K 线源 501，但
    # ``get_realtime_quote`` 能正常返回当日 OHLC。
    if require_intraday and df is not None and not df.empty and "timestamps" in df.columns:
        try:
            from src.core.trading_calendar import (
                MarketPhase,
                get_market_now,
                infer_market_phase,
            )

            _rt_market = resolve_market_for_timestamps(stock_code)
            _rt_now = get_market_now(_rt_market)
            _rt_today = _rt_now.date()
            _rt_last = pd.to_datetime(df["timestamps"].iloc[-1]).date()
            # ⚠️ 这里必须用 ``infer_market_phase``（时段感知），不能用 ``is_market_open``：
            # 后者只判「当天是不是交易日」，整天都是 True。实测 2026-10-12 00:11（周一凌晨、
            # 尚未开盘）就被它放行，用隔夜陈旧报价补出一根「10-12」的 bar 当锚点，
            # 于是目标交易日从 10-12 顺延到 10-13，台账里留下 as_of=10-12 / target=10-13
            # 的假记录（同一锚点出现两条预测，且那条 10-13 永远等不到「正确的实际值」）。
            _rt_session_live = infer_market_phase(_rt_market, _rt_now) in (
                MarketPhase.INTRADAY,
                MarketPhase.LUNCH_BREAK,
                MarketPhase.CLOSING_AUCTION,
            )
            if _rt_session_live and _rt_last < _rt_today:
                _quote = manager.get_realtime_quote(stock_code)
                _price = getattr(_quote, "price", None)
                if _price is not None and float(_price) > 0:
                    _price = float(_price)
                    _volume = _anchor_bar_volume(df, _quote)
                    _bar: Dict[str, Any] = dict.fromkeys(df.columns, np.nan)
                    _bar["timestamps"] = pd.Timestamp(_rt_today)
                    _bar["open"] = float(getattr(_quote, "open_price", None) or _price)
                    _bar["high"] = float(getattr(_quote, "high", None) or _price)
                    _bar["low"] = float(getattr(_quote, "low", None) or _price)
                    _bar["close"] = _price
                    if "volume" in df.columns and _volume is not None:
                        _bar["volume"] = _volume
                    if "amount" in df.columns:
                        _bar["amount"] = _anchor_bar_amount(_quote, _price, _volume)
                    df = pd.concat([df, pd.DataFrame([_bar])], ignore_index=True)
                    data_source = f"{data_source}+realtime" if data_source else "realtime"
                    logger.warning(
                        "[Kronos] %s 历史未覆盖今日(%s)，已用实时行情补当日 bar 作锚点（收 %.2f）",
                        stock_code, _rt_today, _price,
                    )
        except Exception as exc:  # noqa: BLE001 - 补 bar 失败不阻断预测
            logger.debug("[Kronos] 实时补当日 bar 失败（忽略）: %s", exc)

    return df.tail(lookback).reset_index(drop=True), data_source


# ─────────────────────────────────────────────────────────────────────────────
# 置信区间构建（经验分位数优先，理论合成兜底）
# ─────────────────────────────────────────────────────────────────────────────
def _theoretical_sigma_rel(
    ewma_vol: Optional[float], sample_std_pct: Optional[float] = None, days_ahead: int = 1
) -> float:
    """单日「相对标准差」：历史 EWMA 路径波动与预测路径离散度的平方合成。

    这是置信区间（``_build_confidence_bands_raw`` 的理论分支）与次日方向概率
    （``_build_next_day_forecast`` 的 ``Φ(涨跌幅/σ)`` 口径）**共用的同一份 σ**，
    避免两处各自算一遍导致「概率与区间不同源」。
    """
    vol_std = max(0.0, float(ewma_vol or 0.0)) * np.sqrt(max(1, int(days_ahead)))
    disp_std = (
        float(sample_std_pct)
        if sample_std_pct is not None and np.isfinite(sample_std_pct)
        else 0.0
    )
    return float(np.sqrt(vol_std ** 2 + disp_std ** 2))


def _normal_cdf(x: float) -> float:
    """标准正态 CDF（只用 math.erf，避免额外依赖）。"""
    return 0.5 * (1.0 + math.erf(float(x) / math.sqrt(2.0)))


def _env_flag(name: str, default: bool) -> bool:
    """布尔环境开关：``0/false/no/off`` 视为关闭，其余（含未设置）取默认值。

    2026-10-15：本模块曾经有**两份**同名 ``_env_flag``，语义还不一样（被遮蔽的那份把空字符串
    当 True，且默认值是 ``True``）。实际生效的一直是这里的这份（定义在后、覆盖前者），
    故本次只删掉被遮蔽的那份，行为不变——留此说明以免日后又被复制一份。
    空字符串按"未设置"处理是刻意的：``.env`` 里留空的开关应回落到默认值。
    """
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return bool(default)
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _build_confidence_bands_raw(
    point_close: float,
    days_ahead: int,
    ewma_vol: float,
    sample_std_pct: Optional[float] = None,
    samples_close: Optional[np.ndarray] = None,
) -> tuple[float, float, float, float]:
    """
    计算单日预测价的置信区间，返回 (upper_86, lower_86, upper_95, lower_95)。

    策略：
    1. samples_close 样本数 >= 3 时，直接用样本经验分位数
       （16%/84% ≈ 主边界，2.5%/97.5% ≈ 95% 宽边界），
       反映模型对未来的真实不确定程度；
    2. 否则用“历史 EWMA 波动率 + 样本离散度”的平方合成标准差：
       σ_total = sqrt((close * ewma_vol * sqrt(days))^2 + (close * sample_std_pct)^2)，
       再按 1.5σ / 1.96σ 扩展。
    """
    ewma_vol = ewma_vol if ewma_vol and np.isfinite(ewma_vol) and ewma_vol > 0 else 0.02

    if samples_close is not None and len(samples_close) >= 3:
        finite = samples_close[np.isfinite(samples_close)]
        if len(finite) >= 3:
            upper = round(float(np.percentile(finite, 84)), 4)
            lower = round(float(np.percentile(finite, 16)), 4)
            upper_95 = round(float(np.percentile(finite, 97.5)), 4)
            lower_95 = round(float(np.percentile(finite, 2.5)), 4)
            # 区间退化修复（预测精准性专项）：
            # 点估计来自「共识校准后的路径」，样本分位来自「原始采样」，两者口径
            # 不同；且 sample_count=3 时 16/84 分位几乎等于极值，统计意义很弱。
            # 原实现用 max(upper, point_close) 强行把点估计并进区间，当样本分位
            # 整体低于点估计时区间会塌缩成「上限 = 预测价」的单边形态
            #（实测名义 86% 区间实际覆盖率低至 0%）。
            # 现改为与「历史 EWMA √t 理论区间」取并集，宽度取二者更宽者。
            _sqrt_h = float(np.sqrt(max(1, days_ahead)))
            theo_half = abs(point_close) * ewma_vol * _sqrt_h * 1.5
            theo_half_wide = abs(point_close) * ewma_vol * _sqrt_h * 1.96
            return (
                max(upper, point_close + theo_half),
                max(min(lower, point_close - theo_half), 0.01),
                max(upper_95, upper, point_close + theo_half_wide),
                max(min(lower_95, lower, point_close - theo_half_wide), 0.01),
            )

    # 理论合成边界（EWMA 路径波动 + 样本离散度）
    combined_std = _theoretical_sigma_rel(ewma_vol, sample_std_pct, days_ahead)

    margin = point_close * combined_std * 1.5
    margin_wide = point_close * combined_std * 1.96
    upper_bound = round(point_close + margin, 4)
    lower_bound = round(max(point_close - margin, 0.01), 4)
    upper_bound_95 = round(point_close + margin_wide, 4)
    lower_bound_95 = round(max(point_close - margin_wide, 0.01), 4)
    return upper_bound, lower_bound, upper_bound_95, lower_bound_95


def _build_confidence_bands(
    point_close: float,
    days_ahead: int,
    ewma_vol: float,
    sample_std_pct: Optional[float] = None,
    samples_close: Optional[np.ndarray] = None,
    width_multiplier: float = 1.0,
) -> tuple[float, float, float, float]:
    """置信区间入口：先算原始区间，再按「个股标定倍数」缩放半宽。

    width_multiplier 来自离线标定表（src/services/kronos/band_calibration.py 的
    get_multiplier），用于修复个股层面的区间欠覆盖——实测 80 只票中约 24% 的
    高波动标的覆盖率明显低于名义 86%。取默认值 1.0（无标定 / 文件失效）时，
    输出与原实现完全一致。

    性能约定：调用方应在「每次请求取一次」该倍数后透传进来，
    不要放进逐根 K 线的循环里重复取（那会放大成 pred_len 次查表）。
    """
    upper, lower, upper_95, lower_95 = _build_confidence_bands_raw(
        point_close, days_ahead, ewma_vol, sample_std_pct, samples_close
    )
    return _scale_band_width(point_close, upper, lower, upper_95, lower_95, width_multiplier)


def _scale_band_width(
    point_close: float,
    upper: float,
    lower: float,
    upper_95: float,
    lower_95: float,
    width_multiplier: float,
) -> tuple[float, float, float, float]:
    """按倍数缩放区间半宽，并保持 95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界。

    只放宽不收窄（k 被钳制到 >= 1.0）：留出验证表明「收窄」是主要伤害来源
    （训练期残差偏小 → 收窄 → 测试期欠覆盖，对称模式曾导致 33/80 只恶化），
    而放宽仅牺牲区间紧凑度，属于更安全的偏向。
    """
    try:
        k = float(width_multiplier)
    except (TypeError, ValueError):
        return upper, lower, upper_95, lower_95
    if not np.isfinite(k) or k <= 0 or abs(k - 1.0) < 1e-9:
        return upper, lower, upper_95, lower_95

    k = max(1.0, min(k, _MAX_BAND_MULTIPLIER))
    up_half = max(0.0, float(upper) - point_close) * k
    lo_half = max(0.0, point_close - float(lower)) * k
    up_half_95 = max(max(0.0, float(upper_95) - point_close), float(upper) - point_close) * k
    lo_half_95 = max(max(0.0, point_close - float(lower_95)), point_close - float(lower)) * k

    return (
        point_close + up_half,
        max(point_close - lo_half, 0.01),
        point_close + up_half_95,
        max(point_close - lo_half_95, 0.01),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 预测路径增强（拐点 / 上行概率 / 期望盈亏比）
# ─────────────────────────────────────────────────────────────────────────────
def _detect_turn_points(
    closes: np.ndarray,
    last_close: float,
    min_move_pct: float = 0.3,
) -> List[Optional[str]]:
    """
    检测预测中点路径的局部高低点（拐点）。

    返回与 closes 等长的列表：'peak'（局部高点）/ 'trough'（局部低点）/ None。
    要求与相邻点偏离 ≥ min_move_pct 才算有效极值，避免噪音标注。
    """
    n = len(closes)
    out: List[Optional[str]] = [None] * n
    if n < 3:
        return out
    arr = np.asarray(closes, dtype=float)
    for i in range(n):
        left = arr[i - 1] if i > 0 else last_close
        if left is None or left <= 0:
            continue
        move_pct = abs(arr[i] - left) / left * 100
        if move_pct < min_move_pct:
            continue
        if i < n - 1:
            right = arr[i + 1]
            if arr[i] > left and arr[i] >= right:
                out[i] = "peak"
            elif arr[i] < left and arr[i] <= right:
                out[i] = "trough"
        else:
            # 末端：与左邻及预测段起点比较，确认趋势延续极值
            if arr[i] > left and arr[i] > arr[0]:
                out[i] = "peak"
            elif arr[i] < left and arr[i] < arr[0]:
                out[i] = "trough"
    return out


def _prob_up_series(
    samples_close: Optional[np.ndarray],
    pred_closes: np.ndarray,
    last_close: float,
    up_ratio: float,
    sigma_rel: Optional[float] = None,
) -> List[float]:
    """
    逐根上行概率（0~1）：
    - 有集成采样样本时，用样本中“收盘高于前一根样本收盘”的频率；
    - 单次采样（无样本）时，与次日汇总同一口径：``Φ(本根涨跌幅 / 单日相对σ)``，
      即「按模型自己认定的波动幅度，站上上一根收盘的概率」。
      传入 ``sigma_rel`` 时用该 σ；未传（旧调用方）时退化为历史口径的
      「整体阳线占比与点路径局部方向的 1:1 混合」，保持向后兼容。
    """
    n = len(pred_closes)
    if n == 0:
        return []
    if samples_close is not None and samples_close.shape[0] >= 2:
        arr = np.asarray(samples_close, dtype=float)
        out: List[float] = []
        for i in range(n):
            base = arr[:, i - 1] if i > 0 else np.full(arr.shape[0], last_close)
            out.append(round(float(np.mean(arr[:, i] > base)), 4))
        return out
    if sigma_rel is not None and float(sigma_rel) > 0:
        out = []
        step = float(sigma_rel)
        for i, c in enumerate(pred_closes):
            prev = float(pred_closes[i - 1]) if i > 0 else float(last_close)
            if prev <= 0:
                out.append(0.5)
                continue
            out.append(round(_normal_cdf((float(c) - prev) / prev / step), 4))
        return out
    base_prob = float(up_ratio or 50.0) / 100.0
    out = []
    for i, c in enumerate(pred_closes):
        prev = pred_closes[i - 1] if i > 0 else last_close
        local = 0.62 if c > prev else (0.38 if c < prev else 0.5)
        out.append(round(0.5 * base_prob + 0.5 * local, 4))
    return out


def _expected_profit_ratio(pred_closes: np.ndarray, last_close: float) -> float:
    """预测期期望盈亏比：潜在上行空间 / 潜在下行空间（%）。"""
    if last_close is None or last_close <= 0 or len(pred_closes) == 0:
        return 0.0
    peak = float(np.max(pred_closes))
    trough = float(np.min(pred_closes))
    upside = (peak - last_close) / last_close * 100
    downside = (last_close - trough) / last_close * 100
    downside = max(downside, 0.3)  # 防除零：下行空间至少按 0.3% 计
    return round(upside / downside, 2)


# ─────────────────────────────────────────────────────────────────────────────
# ForecastService
# ─────────────────────────────────────────────────────────────────────────────
class ForecastService:
    """
    Kronos K 线预测服务（单例）。
    使用 threading.Lock 保护大模型推理，防止并发导致 PyTorch 缓存错乱或崩溃。
    """

    def __init__(self) -> None:
        self._tokenizer = None
        self._model = None
        self._predictor: Optional[Any] = None
        self._loaded_model_type: Optional[str] = None
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._result_cache: Dict[tuple, tuple[float, Dict[str, Any]]] = {}
        self._manager: Optional[Any] = None

    # ── 内部：模型加载 ────────────────────────────────────────────────────────

    def _lazy_load(self, model_type: str) -> bool:
        """延迟加载 Kronos 模型；同类型已加载则直接返回 True。

        整个检查+加载流程在同一把锁内完成，消除并发请求时
        "检查后释放锁再加载"的竞态窗口，防止模型被重复实例化。
        """
        if model_type not in MODEL_REGISTRY:
            logger.error("[Kronos] 未知模型类型: %s，可选: %s", model_type, list(MODEL_REGISTRY))
            return False

        with self._lock:
            # 在锁内二次检查，防止等锁期间已被其他线程加载完毕
            if self._loaded_model_type == model_type and self._predictor is not None:
                return True

            tokenizer_id, model_id, max_context = MODEL_REGISTRY[model_type]
            logger.info("[Kronos] 加载模型 %s | tokenizer=%s model=%s", model_type, tokenizer_id, model_id)

            try:
                try:
                    import torch

                    configured_threads = _env_int(
                        "KRONOS_TORCH_THREADS", 0, minimum=0, maximum=256
                    )
                    desired_threads = configured_threads or min(2, max(1, os.cpu_count() or 1))
                    torch.set_num_threads(max(1, min(desired_threads, 8)))
                    try:
                        torch.set_num_interop_threads(1)
                    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        pass
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("[Kronos] PyTorch 线程配置跳过: %s", exc)

                from .model.kronos import Kronos, KronosPredictor, KronosTokenizer  # noqa: PLC0415

                tokenizer = KronosTokenizer.from_pretrained(_resolve_model_ref(tokenizer_id))
                model     = Kronos.from_pretrained(_resolve_model_ref(model_id))
                # KronosPredictor 内部会自动检测 CUDA / MPS / CPU
                predictor = KronosPredictor(model, tokenizer, max_context=max_context)

                self._tokenizer = tokenizer
                self._model     = model
                self._predictor = predictor
                self._loaded_model_type = model_type

                logger.info("[Kronos] 模型 %s 加载完毕（device=%s）", model_type, predictor.device)
                return True

            except ImportError as exc:
                logger.error("[Kronos] 缺少 ML 依赖，请安装 requirements-ml.txt: %s", exc)
                return False
            except Exception as exc:
                logger.error("[Kronos] 模型加载失败: %s", exc, exc_info=True)
                return False

    def _cache_ttl_seconds(self) -> float:
        return _env_float(
            "KRONOS_FORECAST_CACHE_TTL_SECONDS", 300.0, minimum=0.0, maximum=86400.0
        )

    def _get_cached_result(self, cache_key: tuple) -> Optional[Dict[str, Any]]:
        ttl = self._cache_ttl_seconds()
        if ttl <= 0:
            return None
        now = time.monotonic()
        with self._cache_lock:
            cached = self._result_cache.get(cache_key)
            if cached is None:
                return None
            expires_at, result = cached
            if expires_at <= now:
                self._result_cache.pop(cache_key, None)
                return None
            return copy.deepcopy(result)

    def _store_cached_result(self, cache_key: tuple, result: Dict[str, Any]) -> Dict[str, Any]:
        ttl = self._cache_ttl_seconds()
        if ttl <= 0:
            return result
        with self._cache_lock:
            self._result_cache[cache_key] = (time.monotonic() + ttl, copy.deepcopy(result))
            if len(self._result_cache) > 128:
                oldest = sorted(self._result_cache.items(), key=lambda item: item[1][0])[:32]
                for key, _value in oldest:
                    self._result_cache.pop(key, None)
        return result

    def _get_manager(self) -> Any:
        from data_provider.base import DataFetcherManager  # noqa: PLC0415

        with self._cache_lock:
            if self._manager is None:
                self._manager = DataFetcherManager()
            return self._manager

    # ── 公开：模型状态 ────────────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        """返回当前模型加载状态，供 API 查询。"""
        if self._predictor is not None:
            return {
                "loaded": True,
                "model_type": self._loaded_model_type,
                "device": str(getattr(self._predictor, "device", "unknown")),
                "available_models": list(MODEL_REGISTRY.keys()),
            }
        return {
            "loaded": False,
            "model_type": None,
            "device": None,
            "available_models": list(MODEL_REGISTRY.keys()),
        }

    # ── 公开：K 线预测 ────────────────────────────────────────────────────────

    def forecast_klines(
        self,
        stock_code: str,
        lookback: int = 400,
        pred_len: int = 120,
        model_type: str = "kronos-mini",
        temperature: float = 1.0,
        top_p: float = 0.9,
        sample_count: int = 1,
        apply_price_limit: bool = True,
    ) -> Dict[str, Any]:
        """
        使用 Kronos 大模型预测未来 K 线序列。

        Args:
            stock_code:        股票代码（支持 A 股 / 港股 / 美股）
            lookback:          历史上下文 K 线根数，默认 400
            pred_len:          预测输出 K 线根数，默认 120
            model_type:        模型规格
            temperature:       采样温度（1.0 为默认；< 1.0 更保守；> 1.0 更发散）
            top_p:             核采样阈值，默认 0.9
            sample_count:      多次采样取均值，默认 1（多次更稳定，但更慢）
            apply_price_limit: 是否对 A 股预测结果应用涨跌停限制（按板块：主板 ±10% / 创业板·科创板 ±20% / 北交所 ±30% / 主板 ST ±5%）

        Returns:
            dict: success / stock_code / stock_name / model_type /
                  historical_data / predicted_data / summary / error
        """
        effective_params, requested_params, param_adjustments = _apply_inference_profile_floor(
            lookback=lookback,
            pred_len=pred_len,
            temperature=temperature,
            top_p=top_p,
            sample_count=sample_count,
        )
        lookback = int(effective_params["lookback"])
        pred_len = int(effective_params["pred_len"])
        temperature = float(effective_params["temperature"])
        top_p = float(effective_params["top_p"])
        sample_count = int(effective_params["sample_count"])
        cache_key = (
            str(stock_code).upper(),
            int(lookback),
            int(pred_len),
            str(model_type),
            round(float(temperature), 4),
            round(float(top_p), 4),
            int(sample_count),
            bool(apply_price_limit),
            _forecast_cache_session_key(),
        )
        cached_result = self._get_cached_result(cache_key)
        if cached_result is not None:
            logger.info("[Kronos] 预测命中短时缓存 %s", stock_code)
            return cached_result

        request_started = time.perf_counter()
        # 1. 懒加载模型 ──────────────────────────────────────────────────────
        if not self._lazy_load(model_type):
            return {
                "success": False,
                "stock_code": stock_code,
                "error": (
                    "Kronos 模型依赖未满足。"
                    "请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。"
                ),
            }

        try:
            # 2. 获取历史 K 线（统一预处理管线，与自评估共用同一数据底座）
            manager = self._get_manager()
            data_started = time.perf_counter()
            # 预测路径：盘中要求数据覆盖到今日，以便注入当日实时 bar（锚点不过期）
            df, data_source = _prepare_history_df(
                stock_code, lookback=lookback, manager=manager, require_intraday=True
            )
            data_seconds = time.perf_counter() - data_started

            # 盘中降级检测：交易时段内要求**最终数据日覆盖到「今天」**，否则锚点已过期。
            #
            # 判定只看「最终数据日」，不看 data_source 字符串——回退路径有三种形态：
            #   · 纯仓库            data_source == "warehouse.duckdb"
            #   · 联网+仓库混合      data_source == "YfinanceFetcher+warehouse.duckdb"
            #                        （联网有返回但不足 20 行，且同样没有当日 bar）
            #   · 联网成功但没今天    data_source == "YfinanceFetcher"
            # 只判第一种会漏掉后两种：实测 2026-10-09 14:23 的 600641 就是这样漏掉的
            # （台账 id=41：锚点停在 10-08 收 45.32，而当日实际开 44.20）。
            # 收盘后仓库本就有当日数据，那时数据日 == 今天，自然不判降级。
            intraday_degraded = False
            data_last_date = None
            session_in_progress = False
            if df is not None and not df.empty and "timestamps" in df.columns:
                try:
                    from src.core.trading_calendar import (
                        MarketPhase,
                        get_market_now,
                        infer_market_phase,
                        is_market_open,
                    )

                    _degrade_market = resolve_market_for_timestamps(stock_code)
                    _market_now = get_market_now(_degrade_market)
                    _market_today = _market_now.date()
                    # 注意：``is_market_open`` 只判「是不是交易日」（当天整天为 True），
                    # 要区分「此刻是否在盘中」必须用 ``infer_market_phase``（时段感知）。
                    session_in_progress = infer_market_phase(_degrade_market, _market_now) in (
                        MarketPhase.INTRADAY,
                        MarketPhase.LUNCH_BREAK,
                        MarketPhase.CLOSING_AUCTION,
                    )
                    data_last_date = pd.to_datetime(df["timestamps"].iloc[-1]).date()
                    intraday_degraded = bool(
                        is_market_open(_degrade_market, _market_today)
                        and data_last_date < _market_today
                    )
                except Exception:  # noqa: BLE001 - 判定失败时不误报降级、也不误封留存
                    intraday_degraded = False
                    session_in_progress = False
            if intraday_degraded:
                logger.warning(
                    "[Kronos] %s 盘中数据未覆盖今日（数据截止 %s，来源 %s），锚点过期，本次预测标记为降级",
                    stock_code,
                    data_last_date,
                    data_source,
                )

            if df is None or df.empty:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"无法获取 {stock_code} 的历史数据",
                }
            if len(df) < 3:
                from src.services.kronos.messages import insufficient_history_message

                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": insufficient_history_message(stock_code, len(df), 3),
                }
            limited_history = len(df) < 20
            if limited_history:
                logger.warning(
                    "[Kronos] %s 历史数据仅 %d 条，启用有限历史降级预测",
                    stock_code,
                    len(df),
                )

            logger.info("[Kronos] %s 历史数据 %d 行 via %s", stock_code, len(df), data_source)

            # 3. 时间戳（跳过周末与节假日）────────────────────────────────
            market = resolve_market_for_timestamps(stock_code)
            x_timestamp  = df["timestamps"]
            last_ts      = x_timestamp.iloc[-1]
            y_timestamp  = _make_trading_timestamps(last_ts, pred_len, market=market)

            # 4. 构造输入特征 ────────────────────────────────────────────────
            feat_cols = ["open", "high", "low", "close"]
            if "volume" in df.columns:
                feat_cols.append("volume")
            if "amount" in df.columns:
                feat_cols.append("amount")
            x_df = df[feat_cols].copy()

            # 5. 执行预测 (加锁，防止并发导致 PyTorch 缓存崩溃) ───────────────────
            logger.info(
                "[Kronos] 开始推理 %s | lookback=%d pred_len=%d T=%.2f top_p=%.2f sample_count=%d",
                stock_code, len(df), pred_len, temperature, top_p, sample_count,
            )
            inference_started = time.perf_counter()
            # 推理整段已抽到 _run_inference：契约是「输入特征与时间戳 → 点预测路径 + 样本不确定度」，
            # 这里只负责计时与日志（口径细节见该函数 docstring）。
            (pred_df, samples_close, sample_highs,
             sample_lows, sample_std_pct_series) = _run_inference(
                predictor=self._predictor,
                lock=self._lock,
                stock_code=stock_code,
                last_ts=last_ts,
                x_df=x_df,
                x_timestamp=x_timestamp,
                y_timestamp=y_timestamp,
                pred_len=pred_len,
                temperature=temperature,
                top_p=top_p,
                sample_count=sample_count,
            )
            logger.info("[Kronos] 推理完成 %s，预测 %d 行", stock_code, len(pred_df))
            inference_seconds = time.perf_counter() - inference_started

            # 6. 股票名称与 A 股涨跌停限制（按板块/市场自适应）──────────────
            # 6.1 个股区间宽度校正（离线标定，fail-open：无标定 / 文件失效时恒为 1.0）。
            # 六个输出与 pred_df 的涨跌停裁剪集中在一处（见 _PreprocessingContext 说明）。
            prep = _resolve_preprocessing_context(
                pred_df=pred_df,
                df=df,
                stock_code=stock_code,
                manager=manager,
                apply_price_limit=apply_price_limit,
            )
            pred_df = prep.pred_df
            last_close = prep.last_close
            stock_name = prep.stock_name
            ewma_volatility = prep.ewma_volatility
            limit_rate = prep.limit_rate
            band_multiplier = prep.band_multiplier
            model_raw_first = prep.model_raw_first

            # 7. 格式化历史数据 ──────────────────────────────────────────────
            historical_data: List[Dict[str, Any]] = _format_historical_data(df)

            # 8. 样本离散度与预测质量校验（提前执行，供 K 线标注可靠期限）───
            dispersion_pct = None
            first_bar_dispersion_pct = None
            if sample_std_pct_series is not None and not sample_std_pct_series.dropna().empty:
                valid_dispersion = sample_std_pct_series.dropna()
                dispersion_pct = float(valid_dispersion.mean() * 100)
                first_bar_dispersion_pct = float(valid_dispersion.iloc[0] * 100)
            elif ewma_volatility > 0:
                # sampleCount=1 时无真实离散度；用 EWMA 历史波动率的一半作为保守估计，
                # 避免单次采样因 dispersion_pct=None 而跳过扣分，出现置信度"倒挂"现象。
                dispersion_pct = ewma_volatility * 100 * 0.5
                first_bar_dispersion_pct = dispersion_pct
            summary = _build_summary(last_close, pred_df, dispersion_pct=dispersion_pct)
            quality = None
            reliable_horizon = pred_len
            quality_report = None
            try:
                from src.services.kronos.quality import analyze_prediction_quality

                quality_report = analyze_prediction_quality(
                    df=df,
                    kronos_direction=summary.get("direction", "range"),
                    kronos_confidence=summary.get("confidence", 50),
                    pred_len=pred_len,
                    dispersion_pct=dispersion_pct,
                    ewma_vol=ewma_volatility,
                )
                quality = {
                    "consensus_score": quality_report.consensus_score,
                    "consensus_detail": quality_report.consensus_detail,
                    "market_regime": quality_report.market_regime,
                    "regime_risk_level": quality_report.regime_risk_level,
                    "data_anomalies": quality_report.data_anomalies,
                    "data_quality_score": quality_report.data_quality_score,
                    "reliable_horizon": quality_report.reliable_horizon,
                    "adjusted_confidence": quality_report.adjusted_confidence,
                }
                reliable_horizon = max(1, int(quality_report.reliable_horizon or pred_len))
                quality["data_source"] = data_source
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning("[Kronos] 预测质量校验失败: %s", e)

            try:
                from src.services.kronos.horizon_intelligence import adaptive_band_scale

                band_multiplier *= adaptive_band_scale(
                    pred_len=pred_len,
                    confidence=float(summary.get("confidence") or 50.0),
                    dispersion_pct=dispersion_pct,
                    consensus_score=(quality or {}).get("consensus_score"),
                    stock_code=stock_code,
                    volatility_pct=ewma_volatility * 100.0,
                    trend=str(summary.get("direction") or "range"),
                )
            except Exception as _horizon_exc:  # noqa: BLE001
                logger.debug("[Kronos] 周期区间缩放读取失败，按中性值处理: %s", _horizon_exc)

            pred_df, path_calibration_factor = _calibrate_prediction_path(
                pred_df=pred_df,
                last_close=last_close,
                ewma_vol=ewma_volatility,
                historical_closes=df["close"],
                consensus_score=(quality or {}).get("consensus_score"),
            )

            # 8.4 报价网格吸附（预测精准性专项）：所有对外输出的预测价必须是
            # 真实可成交价格。放在路径校准之后，确保下面的 summary / 次日建议 /
            # 置信区间 / predicted_data 全部基于吸附后的同一套价格。
            pred_df = _snap_pred_frame_to_tick(
                pred_df,
                tick=_tick_size_for(stock_code),
                last_close=last_close,
                limit_rate=limit_rate,
            )

            summary = _build_summary(last_close, pred_df, dispersion_pct=dispersion_pct)
            summary["path_calibrated"] = path_calibration_factor < 0.999
            summary["path_calibration_factor"] = round(path_calibration_factor, 3)
            try:
                from src.services.kronos.horizon_intelligence import enrich_summary

                summary = enrich_summary(
                    summary=summary,
                    pred_df=pred_df,
                    last_close=last_close,
                    samples_close=samples_close,
                    sample_count=sample_count,
                    quality=quality,
                    as_of_date=last_ts,
                    market=market,
                    stock_code=stock_code,
                    stock_name=stock_name,
                    volatility_pct=ewma_volatility * 100.0,
                    limit_rate=limit_rate,
                    apply_price_limit=apply_price_limit,
                )
                if quality is not None:
                    quality["raw_adjusted_confidence"] = quality.get("adjusted_confidence")
                    quality["adjusted_confidence"] = summary.get("confidence")
                    quality["confidence_components"] = summary.get("confidence_components")
            except Exception as _enrich_exc:  # noqa: BLE001
                logger.warning("[Kronos] 周期智能增强失败: %s", _enrich_exc)

            # Next-day recommendation is based on the first predicted trading day,
            # not the multi-day endpoint or a discretized candle-win ratio.
            next_day_summary = _build_next_day_forecast(
                last_close=last_close,
                pred_df=pred_df,
                samples_close=samples_close,
                # 样本分位口径的极值（仅采样档有；供台账并列对照，不改展示值）
                samples_high=sample_highs,
                samples_low=sample_lows,
                ewma_vol=ewma_volatility,
                dispersion_pct=dispersion_pct,
                consensus_score=(quality or {}).get("consensus_score"),
                data_quality_score=(quality or {}).get("data_quality_score"),
                regime_risk_level=(quality or {}).get("regime_risk_level"),
                tick_size=_tick_size_for(stock_code),
                width_multiplier=band_multiplier,
                stock_code=stock_code,
                volatility_pct=ewma_volatility * 100.0,
                limit_rate=limit_rate,
                recent_amplitude_pct=_recent_intraday_amplitude_pct(df),
                first_bar_dispersion_pct=first_bar_dispersion_pct,
            )
            if model_raw_first and next_day_summary:
                next_day_summary["next_day_model_raw_open"] = round(model_raw_first["open"], 3)
                next_day_summary["next_day_model_raw_high"] = round(model_raw_first["high"], 3)
                next_day_summary["next_day_model_raw_low"] = round(model_raw_first["low"], 3)
                next_day_summary["next_day_model_raw_close"] = round(model_raw_first["close"], 3)
                next_day_summary["next_day_model_raw_physical_invalid"] = bool(
                    model_raw_first.get("physical_invalid")
                )
                raw_open = float(model_raw_first["open"])
                raw_high = float(model_raw_first["high"])
                raw_low = float(model_raw_first["low"])
                raw_close = float(model_raw_first["close"])
                next_day_summary["next_day_model_raw_gap_pct"] = round(
                    (raw_open - last_close) / last_close * 100.0, 3
                )
                raw_amplitude_high = max(raw_high, raw_open, raw_close)
                raw_amplitude_low = min(raw_low, raw_open, raw_close)
                next_day_summary["next_day_model_raw_amplitude_pct"] = round(
                    (raw_amplitude_high - raw_amplitude_low) / last_close * 100.0, 3
                )
                raw_limit_clipped = False
                if limit_rate is not None and limit_rate > 0:
                    upper = last_close * (1 + limit_rate)
                    lower = last_close * (1 - limit_rate)
                    raw_limit_clipped = any(
                        value > upper or value < lower
                        for value in (raw_open, raw_high, raw_low, raw_close)
                    )
                next_day_summary["next_day_model_raw_limit_clipped"] = raw_limit_clipped
                next_day_summary["next_day_model_raw_first_bar_dispersion_pct"] = (
                    round(first_bar_dispersion_pct, 3)
                    if first_bar_dispersion_pct is not None
                    else None
                )
                if model_raw_first.get("physical_invalid"):
                    logger.warning(
                        "[Kronos] %s 原始首根 bar OHLC 非物理，已原样留存用于归因：%s",
                        stock_code,
                        model_raw_first,
                    )
                if raw_limit_clipped:
                    logger.info(
                        "[Kronos] %s 原始首根 bar 触发涨跌停边界诊断（未改动原始值）",
                        stock_code,
                    )
            if next_day_summary:
                try:
                    closes = pd.to_numeric(df["close"], errors="coerce")
                    highs = pd.to_numeric(df["high"], errors="coerce")
                    rets = closes.pct_change()
                    limit_up_count = 0
                    if limit_rate:
                        for idx in range(len(df) - 1, 0, -1):
                            ret = rets.iloc[idx]
                            if (
                                pd.notna(ret)
                                and float(ret) >= float(limit_rate) - 0.005
                                and float(closes.iloc[idx]) >= float(highs.iloc[idx]) * 0.999
                            ):
                                limit_up_count += 1
                            else:
                                break
                    code = str(stock_code).split(".")[0]
                    if code.startswith("30"):
                        board = "growth"
                    elif code.startswith("68"):
                        board = "star"
                    elif code.startswith(("4", "8", "92")):
                        board = "bse"
                    else:
                        board = "main"
                    vol_pct = float(ewma_volatility or 0.02) * 100.0
                    vol_bucket = "low" if vol_pct < 1.5 else "mid" if vol_pct < 3.0 else "high"
                    next_day_summary["next_day_regime"] = {
                        "board": board,
                        "limit_up_count": limit_up_count,
                        "is_limit_up": limit_up_count > 0,
                        "vol_bucket": vol_bucket,
                    }
                except Exception as _regime_exc:  # noqa: BLE001
                    logger.debug("[Kronos] regime 归因计算失败: %s", _regime_exc)
            summary.update(next_day_summary)

            # 8.6 对齐 K 线图口径：首根 = 卡片四个价，其余整体平移保持路径连续
            # （见 _align_pred_path_to_next_day 的说明）。
            pred_df = _align_pred_path_to_next_day(pred_df, next_day_summary)
            if apply_price_limit and pred_df is not None:
                pred_df = _reclip_future_bars_after_next_day_alignment(
                    pred_df,
                    ewma_vol=ewma_volatility,
                    limit_rate=limit_rate,
                    stock_code=stock_code,
                    stock_name=stock_name,
                )

            # Reuse the already-prepared daily history for the independent engine
            # signal. This removes a second 120-day market-data fetch from the
            # request path and lets the signal travel with the 5-minute result cache.
            try:
                from src.services.kronos.deterministic import engine_signal_from_df

                engine_signal = engine_signal_from_df(df)
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("[Kronos] 引擎信号快照失败: %s", exc)
                engine_signal = None

            # 8.5 方向共识校准（预测精准性专项）：技术面背离 / 低置信 → 降级观望 ──
            # 两道门控（主方向 + 次日方向）与 fail-open 语义见 _apply_direction_consensus。
            _apply_direction_consensus(summary, quality)

            # 9. 格式化预测数据并生成置信区间 + 路径增强（拐点/概率/可靠期限）
            # 逐根区间/概率/拐点的口径见 _build_predicted_data 的 docstring。
            predicted_data = _build_predicted_data(
                pred_df=pred_df,
                samples_close=samples_close,
                last_close=last_close,
                ewma_volatility=ewma_volatility,
                first_bar_dispersion_pct=first_bar_dispersion_pct,
                sample_std_pct_series=sample_std_pct_series,
                band_multiplier=band_multiplier,
                limit_rate=limit_rate,
                stock_code=stock_code,
                up_ratio=float(summary.get("up_ratio", 50.0)),
                reliable_horizon=reliable_horizon,
                stock_name=stock_name,
                apply_price_limit=apply_price_limit,
            )

            # 10. 摘要扩展：预测极值位置 / 可靠期限 / 期望盈亏比 ─────────────
            _extend_summary(
                summary,
                pred_df=pred_df,
                last_close=last_close,
                reliable_horizon=reliable_horizon,
                data_source=data_source,
                df=df,
                limited_history=limited_history,
                data_seconds=data_seconds,
                inference_seconds=inference_seconds,
                cache_ttl_seconds=self._cache_ttl_seconds(),
            )

            # 11. 多维度预测剧本（三情景 + 关键价位 + 操作倾向）─────────────
            scenario = _build_scenario(df, predicted_data, summary, quality)

            # 12. 组装返回结果（stock_name 已在步骤 6 获取）─────────────────
            # 降级标记与参数调整镜像就地写在 helper 里（见其 docstring），故必须早于台账留存。
            result = _assemble_forecast_result(
                stock_code=stock_code,
                stock_name=stock_name,
                model_type=model_type,
                historical_data=historical_data,
                predicted_data=predicted_data,
                summary=summary,
                quality=quality,
                scenario=scenario,
                engine_signal=engine_signal,
                last_ts=last_ts,
                target_ts=y_timestamp[0] if len(y_timestamp) > 0 else None,
                intraday_degraded=intraday_degraded,
                requested_params=requested_params,
                effective_params=effective_params,
                param_adjustments=param_adjustments,
            )
            # 历史留存（不可修改，滚动保留一月）：判据与三条注意事项见该函数 docstring。
            _maybe_record_next_day_ledger(
                stock_code=stock_code,
                stock_name=stock_name,
                last_ts=last_ts,
                target_ts=(y_timestamp[0] if len(y_timestamp) > 0 else None),
                summary=summary,
                intraday_degraded=intraday_degraded,
                session_in_progress=session_in_progress,
            )
            result["summary"]["performance"]["total_seconds"] = round(
                time.perf_counter() - request_started, 3
            )
            return self._store_cached_result(cache_key, result)

        except Exception as exc:
            logger.error("[Kronos] forecast_klines 异常 %s: %s", stock_code, exc, exc_info=True)
            return {
                "success":    False,
                "stock_code": stock_code,
                "error":      str(exc),
            }


    # ── 公开：走查式自评估 ───────────────────────────────────────────────────

    def evaluate_stock(
        self,
        stock_code: str,
        lookback: int = 120,
        pred_len: int = 5,
        model_type: str = "kronos-mini",
        temperature: float = 0.5,
        top_p: float = 0.9,
        sample_count: int = 3,
        max_steps: int = 10,
        eval_stride: int = 2,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """
        对单只股票做滚动走查式自评估，量化模型/参数在该标的上的预测能力。

        内部复用与 :meth:`forecast_klines` 完全一致的数据预处理与推理路径，
        逐点预测并与真实走势对比，产出方向准确率、逐 horizon MAPE、
        次日命中率与置信区间覆盖率等指标；结果带 TTL 内存缓存。

        Returns:
            dict: success / metrics / horizons / steps / error
        """
        if not self._lazy_load(model_type):
            return {
                "success": False,
                "stock_code": stock_code,
                "error": (
                    "Kronos 模型依赖未满足。"
                    "请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。"
                ),
            }

        from src.services.kronos.evaluation import evaluate_forecast_history

        try:
            return evaluate_forecast_history(
                stock_code=stock_code,
                lookback=lookback,
                pred_len=pred_len,
                model_type=model_type,
                temperature=temperature,
                top_p=top_p,
                sample_count=sample_count,
                max_steps=max_steps,
                eval_stride=eval_stride,
                use_cache=use_cache,
            )
        except Exception as exc:
            logger.error("[Kronos] evaluate_stock 异常 %s: %s", stock_code, exc, exc_info=True)
            return {
                "success": False,
                "stock_code": stock_code,
                "error": str(exc),
            }


# ── 单例 ──────────────────────────────────────────────────────────────────────
# FastAPI 启动时不会触发模型加载，只有首次 HTTP 预测请求才触发 _lazy_load
forecast_service = ForecastService()
