# -*- coding: utf-8 -*-
"""数据源基类的无状态辅助函数（代码规整、市场判定、筹码估算、异常语义）。

拆自 ``data_provider/base.py``（P2-1 按职责拆分）：只移动不依赖 ``BaseFetcher`` /
``DataFetcherManager`` 的纯函数与异常类型；``data_provider.base`` 仍导出全部同名对象
（re-export），既有 import 路径与行为不变。交易时段判定 ``_cn_is_trading_session`` /
``cn_is_trading_session`` 因被测试直接打桩，保留在 ``data_provider.base``。
"""

from typing import Any, List, Optional, Tuple

import numpy as np

from src.services.market_symbol_utils import is_suffix_market_symbol


def _normalize_turnover(raw: Any, volume: float, mean_vol: float) -> float:
    """归一化单日换手率到 0~1。

    优先使用真实换手率（本地日线仓库的 turnover_rate，兼容百分数/小数两种口径）；
    缺失时回退到「成交量相对窗口均量 × 假设平均换手 5%」的近似。
    """
    if raw is not None:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.0
        if value > 0:
            if value > 1.0:  # 百分数口径（如 3.2 表示 3.2%）
                value /= 100.0
            return min(1.0, value)
    if mean_vol > 0 and volume > 0:
        return min(1.0, 0.05 * volume / mean_vol)
    return 0.05


def _prepare_local_daily_rows(rows, min_rows: int = 5) -> Optional[Tuple[
    List[float], List[float], List[float], List[float], List[float], List[Any]
]]:
    """把 (open, close, high, low, volume, turnover) 行序列整理为 CYQ 算法入参（旧→新）。

    无效行（价格缺失/非正）直接跳过；有效根数不足 min_rows 返回 None。
    默认 5 根是 CYQ 估算下限；只想知道「实际拿到多少根」用于诊断时传 min_rows=1。
    """
    opens: List[float] = []
    closes: List[float] = []
    highs: List[float] = []
    lows: List[float] = []
    volumes: List[float] = []
    turnovers: List[Any] = []
    for row in rows:
        values = list(row) + [None] * 6
        o, c, h, low, v, t = values[:6]
        try:
            o_f, c_f, h_f, l_f = float(o), float(c), float(h), float(low)
        except (TypeError, ValueError):
            continue
        if min(o_f, c_f, h_f, l_f) <= 0:
            continue
        vol_f = 0.0
        try:
            candidate = float(v)
            if candidate > 0:
                vol_f = candidate
        except (TypeError, ValueError):
            vol_f = 0.0
        opens.append(o_f)
        closes.append(c_f)
        highs.append(h_f)
        lows.append(l_f)
        volumes.append(vol_f)
        turnovers.append(t)
    if len(opens) < max(1, int(min_rows)):
        return None
    return opens, closes, highs, lows, volumes, turnovers


def estimate_cyq_distribution(
    opens,
    closes,
    highs,
    lows,
    volumes,
    factor: int = 150,
    range_n: int = 120,
    turnovers=None,
) -> Optional[Tuple[List[float], List[float], float]]:
    """东方财富同款筹码分布算法（忠实复刻 akshare stock_cyq_em 内嵌的 CYQCalculator）。

    参数按 K 线顺序（旧→新）传入；内部只取最近 range_n 根。
    turnovers 为可选的真实换手率序列（与 K 线等长，百分数或小数均可）；
    缺失时用「成交量相对窗口均值 × 假设平均换手 5%」近似。

    Returns:
        (yrange 价格轴, xdata 每价位筹码量, total_chips)；数据不足返回 None。
    """
    import math

    if not opens or not closes or not highs or not lows or not volumes:
        return None
    n = min(len(closes), len(opens), len(highs), len(lows), len(volumes), range_n)
    if n < 3:
        return None
    opens = [float(x) for x in opens[-n:]]
    closes = [float(x) for x in closes[-n:]]
    highs = [float(x) for x in highs[-n:]]
    lows = [float(x) for x in lows[-n:]]
    volumes = [float(x) for x in volumes[-n:]]
    # 真实换手率需与 K 线窗口对齐；长度不足时整体回退到近似口径
    turnover_seq = list(turnovers) if turnovers is not None else []
    turnovers = turnover_seq[-n:] if len(turnover_seq) >= n else [None] * n

    maxprice = max(highs)
    minprice = min(lows)
    if not (maxprice > minprice):
        return None

    accuracy = max(0.01, (maxprice - minprice) / (factor - 1))
    yrange = [minprice + accuracy * i for i in range(factor)]
    xdata = [0.0] * factor

    mean_vol = sum(volumes) / n if n else 0.0
    for i in range(n):
        o, c, h, low = opens[i], closes[i], highs[i], lows[i]
        v = volumes[i]
        # h < l 才是脏数据；h == l（一字板）必须按矩形堆叠，不能在这里跳过
        if v <= 0 or h < low:
            continue
        turnover = _normalize_turnover(turnovers[i], v, mean_vol)
        if turnover <= 0:
            continue
        avg = (o + c + h + low) / 4.0
        H = math.floor((h - minprice) / accuracy)
        L = math.ceil((low - minprice) / accuracy)
        H = min(H, factor - 1)
        L = max(L, 0)
        # 衰减：旧筹码按本日换手率衰减
        for k in range(factor):
            xdata[k] *= (1.0 - turnover)
        if h == low:
            # 一字板：矩形面积是三角形的 2 倍
            g1 = int((avg - minprice) / accuracy)
            g1 = max(0, min(g1, factor - 1))
            xdata[g1] += (factor - 1) * turnover / 2.0
        else:
            g0 = 2.0 / (h - low)
            for j in range(L, H + 1):
                cur = minprice + accuracy * j
                if cur <= avg:
                    if abs(avg - low) < 1e-8:
                        xdata[j] += g0 * turnover
                    else:
                        xdata[j] += (cur - low) / (avg - low) * g0 * turnover
                else:
                    if abs(h - avg) < 1e-8:
                        xdata[j] += g0 * turnover
                    else:
                        xdata[j] += (h - cur) / (h - avg) * g0 * turnover

    total_chips = sum(xdata)
    if total_chips <= 0:
        return None
    return yrange, xdata, total_chips


def _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, chip) -> float:
    """获取累计筹码达到 chip 时的价格（东财 getCostByChip，返回桶下界价）。"""
    total = 0.0
    for i, x in enumerate(xdata):
        if total + x > chip:
            return minprice + i * accuracy
        total += x
    return float(yrange[-1])


# === 标准化列名定义 ===
STANDARD_COLUMNS = ['date', 'open', 'high', 'low', 'close', 'volume', 'amount', 'pct_chg']


def unwrap_exception(exc: Exception) -> Exception:
    """
    Follow chained exceptions and return the deepest non-cyclic cause.
    """
    current = exc
    visited = set()

    while current is not None and id(current) not in visited:
        visited.add(id(current))
        next_exc = current.__cause__ or current.__context__
        if next_exc is None:
            break
        current = next_exc

    return current


def summarize_exception(exc: Exception) -> Tuple[str, str]:
    """
    Build a stable summary for logs while preserving the application-layer message.
    """
    root = unwrap_exception(exc)
    error_type = type(root).__name__
    message = str(exc).strip() or str(root).strip() or error_type
    return error_type, " ".join(message.split())


def normalize_stock_code(stock_code: str) -> str:
    """
    Normalize stock code by stripping exchange prefixes/suffixes.

    层级定位（审计 M10）：本函数是**数据源层的格式剥离原语**，不是服务层
    标准入口——它盲剥离前缀/后缀（只校验位数，不校验交易所与代码一致性，
    如 SH000001 会被剥成 000001），无效输入原样透传，HK 码输出带前缀形式。
    服务层需要"校验 + 规范化"语义时请用
    ``src/services/stock_code_utils.normalize_code``（无效输入返回 None、
    HK 码输出 5 位裸数字）。两者差异基线见
    ``tests/test_stock_code_normalization_compare.py``，不可假设可互换。

    Accepted formats and their normalized results:
    - '600519'      -> '600519'   (already clean)
    - 'SH600519'    -> '600519'   (strip SH prefix)
    - 'SH.600519'   -> '600519'   (strip SH. prefix)
    - 'SZ000001'    -> '000001'   (strip SZ prefix)
    - 'SS600519'    -> '600519'   (strip legacy Yahoo Shanghai prefix)
    - 'SZ.000001'   -> '000001'   (strip SZ. prefix)
    - 'BJ920748'    -> '920748'   (strip BJ prefix, BSE)
    - 'BJ.920748'   -> '920748'   (strip BJ. prefix, BSE)
    - 'sh600519'    -> '600519'   (case-insensitive)
    - '600519.SH'   -> '600519'   (strip .SH suffix)
    - '000001.SZ'   -> '000001'   (strip .SZ suffix)
    - '920748.BJ'   -> '920748'   (strip .BJ suffix, BSE)
    - 'HK00700'     -> 'HK00700'  (keep HK prefix for HK stocks)
    - '1810.HK'     -> 'HK01810'  (normalize HK suffix to canonical prefix form)
    - '7203.T'      -> '7203.T'   (keep Japan Yahoo suffix form)
    - '005930.KS'   -> '005930.KS' (keep Korea Yahoo suffix form)
    - '2330.TW'     -> '2330.TW'  (keep Taiwan TWSE Yahoo suffix form)
    - '6505.TWO'    -> '6505.TWO' (keep Taiwan TPEx Yahoo suffix form)
    - 'AAPL'        -> 'AAPL'     (keep US stock ticker as-is)

    This function is applied at the DataProviderManager layer so that
    all individual fetchers receive a clean 6-digit code (for A-shares/ETFs).
    """
    code = stock_code.strip()
    upper = code.upper()

    # Normalize HK prefix to a canonical 5-digit form (e.g. hk1810 -> HK01810)
    if upper.startswith('HK') and not upper.startswith('HK.'):
        candidate = upper[2:]
        if candidate.isdigit() and 1 <= len(candidate) <= 5:
            return f"HK{candidate.zfill(5)}"

    # Strip SH/SZ/SS prefix (e.g. SH600519 -> 600519, SS600519 -> 600519)
    if upper.startswith(('SH', 'SZ', 'SS')) and not upper.startswith(('SH.', 'SZ.', 'SS.')):
        candidate = code[2:]
        # Only strip if the remainder looks like a valid numeric code
        if candidate.isdigit() and len(candidate) in (5, 6):
            return candidate

    # Strip dotted SH/SZ/SS prefix (e.g. SH.600519 -> 600519)
    if upper.startswith(('SH.', 'SZ.', 'SS.')):
        candidate = code[3:]
        if candidate.isdigit() and len(candidate) in (5, 6):
            return candidate

    # Strip BJ prefix (e.g. BJ920748 -> 920748)
    if upper.startswith('BJ') and not upper.startswith('BJ.'):
        candidate = code[2:]
        if candidate.isdigit() and len(candidate) == 6:
            return candidate

    # Strip dotted BJ prefix (e.g. BJ.920748 -> 920748)
    if upper.startswith('BJ.'):
        candidate = code[3:]
        if candidate.isdigit() and len(candidate) == 6:
            return candidate

    # Strip .SH/.SZ/.BJ suffix (e.g. 600519.SH -> 600519, 920748.BJ -> 920748)
    # while preserving explicit Yahoo suffix forms for JP/KR/TW.
    if '.' in code:
        base, suffix = code.rsplit('.', 1)
        if suffix.upper() == 'T' and base.isdigit() and len(base) in (4, 5):
            return f"{base}.{suffix.upper()}"
        if suffix.upper() in ('KS', 'KQ') and base.isdigit() and len(base) == 6:
            return f"{base}.{suffix.upper()}"
        if suffix.upper() in ('TW', 'TWO') and base.isdigit() and 4 <= len(base) <= 6:
            return f"{base}.{suffix.upper()}"
        if suffix.upper() == 'HK' and base.isdigit() and 1 <= len(base) <= 5:
            return f"HK{base.zfill(5)}"
        if base.upper() in ('SH', 'SS', 'SZ', 'BJ') and suffix.isdigit():
            return suffix
        if suffix.upper() in ('SH', 'SZ', 'SS', 'BJ') and base.isdigit():
            return base

    return code


ETF_PREFIXES = ("51", "52", "56", "58", "15", "16", "18")


def _is_us_market(code: str) -> bool:
    """判断是否为美股/美股指数代码（不含中文前后缀）。"""
    from .us_index_mapping import is_us_index_code, is_us_stock_code

    normalized = (code or "").strip().upper()
    return is_us_index_code(normalized) or is_us_stock_code(normalized)


def _is_hk_market(code: str) -> bool:
    """
    判定是否为港股代码。

    支持 `HK00700` 及纯 5 位数字形式（A 股 ETF/股票常见为 6 位）。
    """
    normalized = (code or "").strip().upper()
    if normalized.endswith(".HK"):
        base = normalized[:-3]
        return base.isdigit() and 1 <= len(base) <= 5
    if normalized.startswith("HK"):
        digits = normalized[2:]
        return digits.isdigit() and 1 <= len(digits) <= 5
    if normalized.isdigit() and len(normalized) == 5:
        return True
    return False


def _is_jp_market(code: str) -> bool:
    """判定是否为日本 Yahoo Finance suffix 代码（如 7203.T）。"""
    return is_suffix_market_symbol(code, "jp")


def _is_kr_market(code: str) -> bool:
    """判定是否为韩国 Yahoo Finance suffix 代码（如 005930.KS / 035720.KQ）。"""
    return is_suffix_market_symbol(code, "kr")


def _is_tw_market(code: str) -> bool:
    """判定是否为台湾 Yahoo Finance suffix 代码（TWSE 上市 2330.TW / TPEx 上柜 6505.TWO）。

    台股 base 为 4-6 位（普通股 4 位，ETF/其他至 6 位，如 00878 / 006208）。
    仅带 .TW/.TWO 后缀的代码才识别为台股，裸 6 位代码仍按 A 股语义处理。
    """
    return is_suffix_market_symbol(code, "tw")


def _is_etf_code(code: str) -> bool:
    """判定 A 股 ETF 基金代码（保守规则）。"""
    normalized = normalize_stock_code(code)
    return (
        normalized.isdigit()
        and len(normalized) == 6
        and normalized.startswith(ETF_PREFIXES)
    )


def _coerce_chip_metric(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        numeric = float(value)
        if np.isnan(numeric):
            return None
        return numeric
    except (TypeError, ValueError):
        return None


def _is_meaningful_chip_distribution(chip: Any) -> bool:
    """Validate that a provider returned usable core chip metrics."""
    if chip is None:
        return False
    avg_cost = _coerce_chip_metric(getattr(chip, "avg_cost", None))
    concentration_90 = _coerce_chip_metric(getattr(chip, "concentration_90", None))
    concentration_70 = _coerce_chip_metric(getattr(chip, "concentration_70", None))
    return (
        avg_cost is not None
        and avg_cost > 0
        and (
            (concentration_90 is not None and concentration_90 >= 0)
            or (concentration_70 is not None and concentration_70 >= 0)
        )
    )


def _market_tag(code: str) -> str:
    """返回市场标签: cn/us/hk/jp/kr/tw."""
    if _is_us_market(code):
        return "us"
    if _is_hk_market(code):
        return "hk"
    if _is_jp_market(code):
        return "jp"
    if _is_kr_market(code):
        return "kr"
    if _is_tw_market(code):
        return "tw"
    return "cn"


def is_bse_code(code: str) -> bool:
    """
    Check if the code is a Beijing Stock Exchange (BSE) A-share code.

    BSE rules (2026):
    - New format (2024+): 92xxxx main trading codes
    - Historical ranges: 43xxxx, 83xxxx, 87xxxx, 88xxxx
    - Special instruments: 81xxxx convertible bonds, 82xxxx preferred shares
    - Subscription codes: 889xxx
    Note: 900xxx are Shanghai B-shares and must return False.
    """
    c = (code or "").strip().split(".")[0]
    if len(c) != 6 or not c.isdigit():
        return False

    if c.startswith("900"):
        return False

    return c.startswith(("92", "43", "81", "82", "83", "87", "88"))

def is_st_stock(name: str) -> bool:
    """
    Check if the stock is an ST or *ST stock based on its name.

    ST stocks have special trading rules and typically a ±5% limit.
    """
    n = (name or "").upper()
    return 'ST' in n

def is_kc_cy_stock(code: str) -> bool:
    """
    Check if the stock is a STAR Market (科创板) or ChiNext (创业板) stock based on its code.

    - STAR Market: Codes starting with 688 / 689（689 为科创板存托凭证）
    - ChiNext: Codes starting with 300 / 301
    Both have a ±20% limit.
    """
    c = (code or "").strip().split(".")[0]
    return c.startswith(("688", "689")) or c.startswith("30")


def canonical_stock_code(code: str) -> str:
    """
    Return the canonical (uppercase) form of a stock code.

    审计 M10：display/storage 层大小写规范化原语（仅 upper），与剥离/校验
    两族语义均不同，有意独立（Issue #355）。

    This is a display/storage layer concern, distinct from normalize_stock_code
    which strips exchange prefixes. Apply at system input boundaries to ensure
    consistent case across BOT, WEB UI, API, and CLI paths (Issue #355).

    Examples:
        'aapl'    -> 'AAPL'
        'AAPL'    -> 'AAPL'
        '600519'  -> '600519'  (digits are unchanged)
        'hk00700' -> 'HK00700'
    """
    return (code or "").strip().upper()


class DataFetchError(Exception):
    """数据获取异常基类"""


class RateLimitError(DataFetchError):
    """API 速率限制异常"""


class DataSourceUnavailableError(DataFetchError):
    """数据源不可用异常"""
