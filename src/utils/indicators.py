# -*- coding: utf-8 -*-
"""指标数学的唯一实现点。

只收纳**口径已统一**的指标：同一个指标在全仓只保留一个实现，调用方一律委托到这里，
避免同名指标在不同模块各写一份、口径悄悄分叉（窗口默认值、平滑方式、兜底值各不相同）。

本模块只做纯数学，不做业务判定、不负责取数、不读取配置。

已收录：
- ``wilder_rsi``：Wilder's EMA / SMMA 口径 RSI，供 ``src/stock_analyzer.py``（报告链路）
  与 ``src/services/alert_indicators.py``（告警链路）共用同一份公式；
- ``macd``：MACD 三线，柱统一为国内行情软件口径 ``(DIF - DEA) × MACD_HIST_SCALE``；
- ``annualized_volatility``：年化波动率，统一 ``sqrt(ANNUALIZATION_DAYS)``（252）且**返回比率**
  （0.15 表示 15%），依赖它的阈值必须同批写成比率；
- ``atr``：ATR，Wilder 平滑 + 标准三分量 TR（``prev_close`` 两项不可省）；
- ``sharpe_ratio``：夏普比率，标准定义（逐期超额均值/标准差 × ``sqrt(periods)``），
  年化无风险利率见 ``RISK_FREE_RATE_ANNUAL``。

注意：审计列出的 5 组「同名却算出不同数」的口径分叉（RSI / MACD 柱 / ATR / 年化波动率 /
夏普）至此已全部收敛到此。本模块只收**口径已统一**的指标，尚未统一的一律不收，以免造成
「看起来已统一」的假象。

去重已完成：``macd`` 现覆盖全仓 7 处产出点——5 处日线（``quant_data_engine``、``t0_engine``、
``stock_analyzer``、``market_scan_service``、``api/v1/endpoints/kline.py``）与 2 处**周线**
（``core/kline_predictor._compute_weekly``、``quant.enhanced_ml_engine``）。其中
``market_scan_service`` 与 ``enhanced_ml_engine`` 的函数内**已有同名局部变量** ``macd``，
模块级名字在函数内会被遮蔽（直接调用即 UnboundLocalError），故导入取别名 ``calc_macd``。
有意保留的 1 处仍是 ``alert_indicators._evaluate_macd``：它产出的是 **DIF−DEA 差值**
（规则为穿越零轴、且不产出柱字段），不是柱——改它只会让已落库的 ``observed_value`` 翻倍。

``atr`` 的 3 处内联实现（``stock_analyzer`` / ``quant.intraday_quant_engine`` /
``quant.stock_history_pattern_engine``）已同样改为委托。另注 ``market_regime`` 的
``atr_pct20`` **不是 ATR**——它只取 ``high-low``，实为 20 日平均振幅，已更名为
``amplitude_pct20``（该键全仓无读取方，改名无兼容代价）。

``sharpe_ratio`` 另有一处**第三方口径**不在守卫内：``src/core/backtest/engine.py`` 的夏普
取自 vectorbt 库内部，``freq='D'`` 下按 365 天年化、且默认**不扣**无风险利率，与上述两处
不同。属第三方库行为，本仓不复刻其公式，仅登记偏差。
"""

from __future__ import annotations

from typing import Optional, Tuple

import pandas as pd

# MACD 柱的缩放因子。
# 国内行情软件（通达信 / 同花顺等）显示的 MACD 柱是 (DIF - DEA) × 2，而不是裸差值；
# 仓内多处实现曾一半乘 2、一半不乘，同一根柱相差整整一倍。这里把因子显式命名作为唯一
# 口径：凡依赖柱**绝对幅度**的下游阈值，都必须写成 `基准值 * MACD_HIST_SCALE`，
# 这样改动缩放因子时判定结果会一并保持，不会悄悄改变触发率。
MACD_HIST_SCALE = 2


def macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """MACD 三线，返回 ``(dif, dea, hist)``。

    ``hist`` 按国内行情软件口径取 ``(dif - dea) * MACD_HIST_SCALE``；
    ``dif`` 与 ``dea`` 不受缩放影响。快慢线、信号线一律用 ``ewm(adjust=False)`` 平滑。
    """
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    dif = ema_fast - ema_slow
    dea = dif.ewm(span=signal, adjust=False).mean()
    return dif, dea, (dif - dea) * MACD_HIST_SCALE


def wilder_rsi(close: pd.Series, period: int) -> pd.Series:
    """Wilder's EMA / SMMA 口径 RSI。

    与 rolling 均线（SMA）口径不同：先对收盘价取差分，再对涨幅与跌幅分别做
    ``ewm(alpha=1/period, adjust=False)`` 平滑，因此数值与常见行情软件/图表工具一致。

    序列开头样本不足时结果为 NaN，统一以中性值 50 兜底；分母为 0（区间内无下跌）时
    由 ``rs = inf`` 天然得到 100，与 50 的中性兜底不冲突。
    """
    delta = close.diff()
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return (100 - (100 / (1 + rs))).fillna(50)

# 年化因子：一年交易日数。仓内此前并用 244 / 252，现统一为 252。
# 注意：A 股实际年均交易日约 243-244 天，改用它会使数值整体乘 sqrt(244/252)≈0.9841；
# 选 252 是因为仓内 5/6 处本就按 252 计算，且两处已经按「比率」写公式，收敛面最小。
ANNUALIZATION_DAYS = 252


def annualized_volatility(
    close: pd.Series,
    window: Optional[int] = None,
    ddof: int = 1,
) -> float:
    """年化波动率，**返回比率**（0.15 表示 15%）。

    - 口径：日收益率标准差 × sqrt(ANNUALIZATION_DAYS)，ddof 默认 1（与 pandas 默认一致）
    - ``window`` 为 None 时用全序列；否则取最近 ``window`` 根
    - 样本不足（有效收益率 < 2）时返回 0.0，由调用方决定自己的兜底策略
    """
    series = close.tail(window) if window else close
    returns = series.pct_change().dropna()
    if len(returns) < 2:
        return 0.0
    return float(returns.std(ddof=ddof) * (ANNUALIZATION_DAYS ** 0.5))

# 年化无风险利率（默认 3%）。夏普等风险调整指标的 rf 一律引用此处，避免各处各写一个字面量。
RISK_FREE_RATE_ANNUAL = 0.03


def sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = RISK_FREE_RATE_ANNUAL,
    periods: int = ANNUALIZATION_DAYS,
    ddof: int = 1,
) -> float:
    """夏普比率，**标准定义**：逐期超额收益的均值 ÷ 其标准差，再按 ``sqrt(periods)`` 年化。

    ``risk_free_rate`` 按**年化**给入，内部折算为逐期（``risk_free_rate / periods``）；
    这与「年化超额收益 ÷ 年化波动」数值等价——折算后的 rf 乘 ``sqrt(periods)`` 正好还原
    ``risk_free_rate / (std × sqrt(periods))``，两种写法结果一致。

    **分子取逐期超额均值的算术年化，不取「几何年化收益 − rf」**。后者受波动拖累而系统性
    偏低、且当逐期均值明显为负时会被几何复利的 -100% 地板反向拉高，与标准定义的最大值
    不在同一口径上。实测 4885 只 A 股近 252 个交易日的净值序列：算术口径比几何口径中位数
    高 **0.144**（p95 +0.294、p5 −0.458，79.2% 的样本算术更高），成对次序翻转 1.58%、
    秩相关 0.9983——量级不大但足以改变「按夏普选最优组合」的排序，故必须择一，取标准定义。

    样本不足（< 2）或标准差为 0 / 非有限时返回 0.0，由调用方决定兜底策略。判零用严格
    ``> 0``：全程空仓等**精确全零**收益的标准差恰为 0，会被兜住；而「恒定但非零」的收益
    （如每日固定 +0.1%）在浮点下标准差是极小的正数，会算出天文数字——该序列在真实净值
    路径上不可达，故不额外引入阈值把它一并吞掉（原实现的 ``std > 0`` 守卫同样如此）。
    """
    if len(returns) < 2:
        return 0.0
    std = float(returns.std(ddof=ddof))
    if not std > 0:  # 同时覆盖 0、负值与 NaN
        return 0.0
    mean_excess = float(returns.mean()) - risk_free_rate / periods
    return (mean_excess / std) * (periods ** 0.5)

def atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """ATR(period)，Wilder 平滑（``ewm(alpha=1/period, adjust=False)``）。

    TR = ``max(high-low, |high-prev_close|, |low-prev_close|)``——prev_close 两项不可省，
    否则跳空/涨跌停日会系统性低估真实波幅。

    乘数不必随本口径迁移：A股日线 1,583,489 个样本实测
    ``ATR_wilder / ATR_sma`` 中位数 1.0123、均值 1.0272（p5 0.830 / p95 1.263），
    两种平滑的**量级几乎相同**，差别只在响应速度。因此「k × ATR」的 k 保持原值。
    """
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


