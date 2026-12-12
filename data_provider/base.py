# -*- coding: utf-8 -*-
"""
===================================
数据源基类与管理器
===================================

设计模式：策略模式 (Strategy Pattern)
- BaseFetcher: 抽象基类，定义统一接口
- DataFetcherManager: 策略管理器，实现自动切换

防封禁策略：
1. 每个 Fetcher 内置流控逻辑
2. 失败自动切换到下一个数据源
3. 指数退避重试机制
"""

import json
import logging
import os
import queue
import random
import time
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import BoundedSemaphore, RLock, Thread
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.data.stock_index_loader import get_index_stock_name
from src.data.stock_mapping import STOCK_NAME_MAP, is_meaningful_stock_name
from src.services.market_symbol_utils import is_suffix_market_symbol
from src.services.run_diagnostics import record_provider_run, record_provider_run_started
from src.utils.duckdb_read import open_duckdb_readonly

from .fundamental_adapter import AkshareFundamentalAdapter
from .realtime_types import ChipDistribution, CircuitBreaker
from .yfinance_fundamental_adapter import YfinanceFundamentalAdapter

# 配置日志
logger = logging.getLogger(__name__)

# 数据源初始化的日志只在"配置/结果变化"时打一次。
# DataFetcherManager 是**按请求构造**的（kline / grid / stock_categories 每个请求都会 new 一个），
# 每次构造都把同样 8 行初始化日志重打一遍 —— 线上实测占日志总量约 80%，还与请求线程抢
# logging 锁（2026-10-17 抓到 API 进程约 0.2~0.5 核空转在日志 emit 上）。
# 配置真的变了（改了 .env / 可选项增减）时签名不同，照常打印，不影响排查。
_FETCHER_INIT_LOG_SIGNATURE: Optional[str] = None

# 中国市场时区与交易时段判定（供全市场统计/指数本地缓存 TTL 分级使用）
_CN_TZ = timezone(timedelta(hours=8))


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


def _cn_is_trading_session(now: Optional[datetime] = None) -> bool:
    """北京时间周一至周五 09:15-15:05 视为交易时段（含集合竞价与收盘）。"""
    now = now or datetime.now(_CN_TZ)
    if now.weekday() >= 5:
        return False
    hm = now.hour * 100 + now.minute
    return 915 <= hm <= 1505


def cn_is_trading_session(now: Optional[datetime] = None) -> bool:
    """公共入口：供服务层复用同一交易时段口径，避免各处各写一份判断。"""
    return _cn_is_trading_session(now)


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


class BaseFetcher(ABC):
    """
    数据源抽象基类

    职责：
    1. 定义统一的数据获取接口
    2. 提供数据标准化方法
    3. 实现通用的技术指标计算

    子类实现：
    - _fetch_raw_data(): 从具体数据源获取原始数据
    - _normalize_data(): 将原始数据转换为标准格式
    """

    name: str = "BaseFetcher"
    priority: int = 99  # 优先级数字越小越优先
    allow_empty_daily_data: bool = False

    @abstractmethod
    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从数据源获取原始数据（子类必须实现）

        Args:
            stock_code: 股票代码，如 '600519', '000001'
            start_date: 开始日期，格式 'YYYY-MM-DD'
            end_date: 结束日期，格式 'YYYY-MM-DD'

        Returns:
            原始数据 DataFrame（列名因数据源而异）
        """

    @abstractmethod
    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化数据列名（子类必须实现）

        将不同数据源的列名统一为：
        ['date', 'open', 'high', 'low', 'close', 'volume', 'amount', 'pct_chg']
        """

    def _fetch_raw_minute_data(self, stock_code: str, days: int = 1, interval: str = '1m') -> pd.DataFrame:
        """
        获取分钟级/分时级别原始数据（默认抛出 NotImplementedError）。
        支持高频数据拉取的子类应重写此方法。
        """
        raise NotImplementedError(f"[{self.name}] 不支持分钟级数据拉取")

    def get_minute_data(self, stock_code: str, days: int = 1, interval: str = '1m') -> pd.DataFrame:
        """
        获取分钟级数据。
        """
        logger.info(f"[{self.name}] 开始获取 {stock_code} {interval} 级别数据: days={days}")
        
        try:
            raw_df = self._fetch_raw_minute_data(stock_code, days, interval)
            if raw_df is None or raw_df.empty:
                raise DataFetchError(f"[{self.name}] 未获取到 {stock_code} 的分钟级数据")
                
            df = self._normalize_data(raw_df, stock_code)
            return df
        except NotImplementedError:
            # 数据源本就不支持分钟级：原样抛出，让 DataFetcherManager 的那句
            # `except NotImplementedError: pass  # 数据源不支持分钟级，跳过` 真正生效。
            # 此前这里把「不支持」也包成 DataFetchError，于是 manager 逐个记失败——
            # 分钟级盯盘每分钟都要对每只股票调一次，等于持续给**日线源熔断器**喂失败
            # （2026-10-16 开启分钟级盯盘时发现：三个不支持分钟的好源每分钟被记 3×N 次）。
            raise
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[{self.name}] 获取分钟数据失败 {stock_code}: {e}")
            raise DataFetchError(f"[{self.name}] 分钟数据失败: {str(e)}")


    def get_main_indices(self, region: str = "cn") -> Optional[List[Dict[str, Any]]]:
        """
        获取主要指数实时行情

        Args:
            region: 市场区域，cn=A股 us=美股

        Returns:
            List[Dict]: 指数列表，每个元素为字典，包含:
                - code: 指数代码
                - name: 指数名称
                - current: 当前点位
                - change: 涨跌点数
                - change_pct: 涨跌幅(%)
                - volume: 成交量
                - amount: 成交额
        """
        return None

    def get_market_stats(self) -> Optional[Dict[str, Any]]:
        """
        获取市场涨跌统计

        Returns:
            Dict: 包含:
                - up_count: 上涨家数
                - down_count: 下跌家数
                - flat_count: 平盘家数
                - limit_up_count: 涨停家数
                - limit_down_count: 跌停家数
                - total_amount: 两市成交额
        """
        return None

    def get_sector_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """
        获取板块涨跌榜

        Args:
            n: 返回前n个

        Returns:
            Tuple: (领涨板块列表, 领跌板块列表)
        """
        return None

    def get_concept_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """
        获取概念/题材涨跌榜。

        Returns:
            Tuple: (领涨概念列表, 领跌概念列表)
        """
        return None

    def get_region_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """
        获取地域板块涨跌榜。

        Returns:
            Tuple: (领涨地域板块列表, 领跌地域板块列表)
        """
        return None

    def get_hot_stocks(self, n: int = 10) -> Optional[List[Dict[str, Any]]]:
        """
        获取市场人气股榜。

        Returns:
            List[Dict]: 人气股列表
        """
        return None

    def get_limit_up_pool(
        self,
        date: Optional[str] = None,
        n: int = 20,
    ) -> Optional[List[Dict[str, Any]]]:
        """
        获取涨停池/连板梯队。

        Args:
            date: YYYYMMDD，默认由具体数据源决定
            n: 返回条数
        """
        return None

    def get_daily_data(
        self,
        stock_code: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        days: int = 30
    ) -> pd.DataFrame:
        """
        获取日线数据（统一入口）

        流程：
        1. 计算日期范围
        2. 调用子类获取原始数据
        3. 标准化列名
        4. 计算技术指标

        Args:
            stock_code: 股票代码
            start_date: 开始日期（可选）
            end_date: 结束日期（可选，默认今天）
            days: 获取天数（当 start_date 未指定时使用）

        Returns:
            标准化的 DataFrame，包含技术指标
        """
        # 计算日期范围
        if end_date is None:
            end_date = datetime.now().strftime('%Y-%m-%d')

        if start_date is None:
            # 默认获取最近 30 个交易日（按日历日估算，多取一些）
            from datetime import timedelta
            start_dt = datetime.strptime(end_date, '%Y-%m-%d') - timedelta(days=days * 2)
            start_date = start_dt.strftime('%Y-%m-%d')

        request_start = time.time()
        logger.info(f"[{self.name}] 开始获取 {stock_code} 日线数据: 范围={start_date} ~ {end_date}")

        try:
            # Step 1: 获取原始数据
            raw_df = self._fetch_raw_data(stock_code, start_date, end_date)

            if raw_df is None:
                raise DataFetchError(f"[{self.name}] 未获取到 {stock_code} 的数据")
            if raw_df.empty:
                elapsed = time.time() - request_start
                logger.info(
                    f"[{self.name}] {stock_code} 返回空日线结果: 范围={start_date} ~ {end_date}, "
                    f"elapsed={elapsed:.2f}s"
                )
                if self.allow_empty_daily_data:
                    return pd.DataFrame(columns=STANDARD_COLUMNS)
                raise DataFetchError(f"[{self.name}] 未获取到 {stock_code} 的数据")

            # Step 2: 标准化列名
            df = self._normalize_data(raw_df, stock_code)

            # Step 3: 数据清洗
            df = self._clean_data(df)

            # Step 4: 计算技术指标
            df = self._calculate_indicators(df)

            elapsed = time.time() - request_start
            logger.info(
                f"[{self.name}] {stock_code} 获取成功: 范围={start_date} ~ {end_date}, "
                f"rows={len(df)}, elapsed={elapsed:.2f}s"
            )
            return df

        except Exception as e:
            elapsed = time.time() - request_start
            error_type, error_reason = summarize_exception(e)
            logger.error(
                f"[{self.name}] {stock_code} 获取失败: 范围={start_date} ~ {end_date}, "
                f"error_type={error_type}, elapsed={elapsed:.2f}s, reason={error_reason}"
            )
            raise DataFetchError(f"[{self.name}] {stock_code}: {error_reason}") from e

    def _clean_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        数据清洗

        处理：
        1. 确保日期列格式正确
        2. 数值类型转换
        3. 去除空值行
        4. 按日期排序
        """
        df = df.copy()

        # 确保日期列为 datetime 类型
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'])

        # 数值列类型转换
        numeric_cols = ['open', 'high', 'low', 'close', 'volume', 'amount', 'pct_chg']
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')

        # 去除关键列为空的行
        df = df.dropna(subset=['close', 'volume'])

        # 按日期升序排序
        df = df.sort_values('date', ascending=True).reset_index(drop=True)

        # P1: 动态复权修复 (Forward-adjustment Patch)
        df = self._fix_forward_adjustment_gap(df)

        return df

    def _fix_forward_adjustment_gap(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        P1: 修复免费 API 在除权除息日当天未及时更新前复权因子，导致 K 线出现断崖式暴跌的“数据毒药”问题。
        
        逻辑：通过 close 和 pct_chg 反推 implied_pre_close，若与前一天 close 的差异超过物理限制（如 A股15%），
        判定为未复权缺口，动态除以偏差因子将历史价格对齐到今日基准。
        """
        if 'pct_chg' not in df.columns or df.empty or len(df) < 2:
            return df
            
        stock_code = df['code'].iloc[0] if 'code' in df.columns else ""
        if not stock_code:
            return df
            
        from src.core.trading_calendar import get_market_for_stock
        market = get_market_for_stock(stock_code)
        
        # A股涨跌幅最大 20%，超过 15% 的“前收盘价不连续”即为复权缺口
        # 港美股无涨跌幅限制，设为 30% 容忍度
        # 注意：get_market_for_stock 对 6 位 A 股代码返回的是 "cn"（不会返回 sh/sz/bj），
        # 原写法 market in ("sh","sz","bj") 永不成立，A 股实际一直按 30% 处理。
        gap_threshold = 0.15 if market == "cn" else 0.30
        
        for i in range(1, len(df)):
            pct = df['pct_chg'].iloc[i]
            if pd.isna(pct):
                continue
                
            close_today = df['close'].iloc[i]
            close_prev = df['close'].iloc[i-1]
            
            if close_today <= 0 or close_prev <= 0:
                continue
                
            # 反推交易所给定的今日前收盘价
            implied_pre_close = close_today / (1 + pct / 100.0)
            if implied_pre_close <= 0:
                continue
                
            discrepancy = abs(close_prev / implied_pre_close - 1.0)
            
            if discrepancy > gap_threshold:
                adj_factor = close_prev / implied_pre_close
                logger.warning(
                    f"[{self.name}] P1 数据修复: {stock_code} 在 {df['date'].iloc[i].strftime('%Y-%m-%d')} "
                    f"检测到异常复权缺口 (昨收={close_prev:.2f}, 反推前收={implied_pre_close:.2f}, 偏差={discrepancy:.1%})。"
                    f"启动动态前复权修复，历史价格乘数={1/adj_factor:.4f}"
                )
                
                # 修复该日之前的历史数据
                cols_to_div = ['open', 'high', 'low', 'close']
                for col in cols_to_div:
                    if col in df.columns:
                        df.loc[:i-1, col] = df.loc[:i-1, col] / adj_factor
                        
                if 'volume' in df.columns:
                    # 将 volume 转为 float 以避免 pandas LossySetitemError (int64 无法原地赋 float)
                    df['volume'] = df['volume'].astype(float)
                    df.loc[:i-1, 'volume'] = df.loc[:i-1, 'volume'] * adj_factor
                    
        return df

    def _calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        计算技术指标

        计算指标：
        - MA5, MA10, MA20: 移动平均线
        - Volume_Ratio: 量比（今日成交量 / 5日平均成交量）
        """
        df = df.copy()

        # 移动平均线
        df['ma5'] = df['close'].rolling(window=5, min_periods=1).mean()
        df['ma10'] = df['close'].rolling(window=10, min_periods=1).mean()
        df['ma20'] = df['close'].rolling(window=20, min_periods=1).mean()

        # 量比：当日成交量 / 5日平均成交量
        # 注意：此处的 volume_ratio 是“日线成交量 / 前5日均量(shift 1)”的相对倍数，
        # 与部分交易软件口径的“分时量比（同一时刻对比）”不同，含义更接近“放量倍数”。
        # 该行为目前保留（按需求不改逻辑）。
        avg_volume_5 = df['volume'].rolling(window=5, min_periods=1).mean()
        df['volume_ratio'] = df['volume'] / avg_volume_5.shift(1)
        df['volume_ratio'] = df['volume_ratio'].fillna(1.0)

        # 保留2位小数
        for col in ['ma5', 'ma10', 'ma20', 'volume_ratio']:
            if col in df.columns:
                df[col] = df[col].round(2)

        return df

    @staticmethod
    def random_sleep(min_seconds: float = 1.0, max_seconds: float = 3.0) -> None:
        """
        智能随机休眠（Jitter）

        防封禁策略：模拟人类行为的随机延迟
        在请求之间加入不规则的等待时间
        """
        sleep_time = random.uniform(min_seconds, max_seconds)
        logger.debug(f"随机休眠 {sleep_time:.2f} 秒...")
        time.sleep(sleep_time)


# 日线取数的整请求预算（秒）。数据源是逐个串行尝试的，而单个源实测可以阻塞到
# 246 秒（2026-09-17 线上：单只股票取数 50~320 秒，把 24 个同步槽位长期占满，
# 最终连首页都排不进去）。超过预算就不再尝试剩余数据源，直接失败，交由上层
# 降级或回源缓存，避免一个请求拖住一个并发槽位好几分钟。
_DAILY_FETCH_BUDGET_SECONDS = float(os.getenv("DAILY_FETCH_BUDGET_SECONDS", "25") or 25)

# 单次数据源尝试的硬超时（秒）。整请求预算只在「两次尝试之间」检查，挡不住**单个源
# 自己耗掉的时间**——实测 Akshare 单源 30s+ 就能把整请求推到 78 秒。配合下面的预算，
# 每次尝试的等待被限制在「min(本值, 剩余预算)」内，整请求耗时因此被严格约束。
_DAILY_SOURCE_TIMEOUT_SECONDS = float(os.getenv("DAILY_SOURCE_TIMEOUT_SECONDS", "15") or 15)

# 取数成功后「注入实时行情、对齐最新收盘价」这一步的限时（秒）。它在取数循环之外，
# 既不受单源超时也不受整请求预算管辖，实测单次可达 4.81 秒——于是整请求的上界一直是
# 「预算 + 一次后处理」而不是预算本身。超时即跳过对齐，直接用数据源原值返回（行数不变）。
_REALTIME_ALIGN_TIMEOUT_SECONDS = float(os.getenv("REALTIME_ALIGN_TIMEOUT_SECONDS", "3") or 3)

# per-fetcher 实例锁的等待上界（秒）。看守线程在超时后只是「放弃等待」，线程本身仍会
# 握着自己刚拿到的实例锁阻塞在没有读超时的 socket 上；若后续调用在这里无限等锁，
# 调用方主线程就会被永久拖死——2026-11-16 线上 dsa-ledger-market 正因此零 CPU 卡死
# 30+ 分钟（主线程 futex 等锁，被遗弃线程 read 停在对端不响应的连接上）。
# 超时即按「该数据源本次失败」处理，交给调用方切下一个源。
_FETCHER_CALL_LOCK_TIMEOUT_SECONDS = 45.0

# 上游 WAF / 限流拦截的响应特征。2026-10-08 事故：全市场刷新（5382 只 × 16 并发）
# 触发腾讯 WAF，接口返回 501（响应体是 waf.tencent.com/501page.html）。这类响应是
# 「被拦截」而不是「数据源坏了」，若照常计入熔断失败数，25 次即熔断，随后整轮
# 数千只全部 CircuitOpen 秒失败、warehouse 0 行入库（越忙越熔断，熔断后整轮归零）。
_WAF_THROTTLE_MARKERS = (
    "Too Many Requests",    # HTTP 429
    "Forbidden",            # HTTP 403
    "Server Error",         # HTTP 5xx（含腾讯 WAF 的 501）
    "Service Unavailable",  # HTTP 503
)


def _is_waf_throttled(error_type: str, error_reason: str) -> bool:
    """本次取数失败是否属于「被上游 WAF/限流拦截」而非数据源自身故障。"""
    if str(error_type or "") != "HTTPError":
        return False
    text = str(error_reason or "")
    return any(marker in text for marker in _WAF_THROTTLE_MARKERS)

# 每个数据源两次日线取数之间的最小间隔（秒）。0 表示不限速。
# 免费行情接口对同一出口 IP 的 QPS 极敏感：2026-10-08 全市场刷新以约 50 次/秒提交，
# 触发腾讯 WAF 返回 501 并封禁出口 IP，整轮数据仓刷新归零。默认 0.2 即每源 5 次/秒，
# 可用环境变量覆盖；设 0 可完全关闭（回滚用）。
_DAILY_SOURCE_MIN_INTERVAL_SECONDS = float(
    os.getenv("DAILY_SOURCE_MIN_INTERVAL_SECONDS", "0.2") or 0.0
)


def _disabled_fetcher_names() -> "set[str]":
    """结构性不可用的数据源名单（逗号分隔，``DISABLED_FETCHERS``，默认空）。

    2026-10-09 实测本机房：东财 push2his/push2 连接即失败（IP 封禁，强制 v4/v6、带
    浏览器头均无效）、通达信行情端口不通（单次取数超时）、Baostock 服务端拉黑
    （error_code=10001011 黑名单用户）。这三家留在队列里不会成功，只会让每次取数
    逐个超时、把整轮预算耗光，因此按需禁用。

    这里默认空集合，实际禁用名单放在 ``.env``，便于随时清空恢复（不删代码）。
    """
    raw = os.getenv("DISABLED_FETCHERS", "") or ""
    return {name.strip() for name in raw.split(",") if name.strip()}

#: 这些 purpose 的 ``get_market_stats`` 先走「共享池聚合」（只读、毫秒级），再回落实时源。
#: 目前只有分钟级盯盘（``MarketSentimentService`` 每次传 purpose="intraday_exec"）：
#: 它每 5 分钟要一次市场情绪，而全市场快照抓取实测 1~2 分钟，是这条链上最重的一段。
_POOL_MARKET_STATS_PURPOSES = frozenset({"intraday_exec"})
#: 分钟级盯盘的市场统计缓存时长（秒）：全市场快照一次要 1~2 分钟，而盘中默认只缓存
#: 60 秒——等于每 5 分钟（情绪缓存 TTL）就重抓一次。给它一个更长的 TTL（默认 30 分钟，
#: 可配置），情绪分桶照旧 5 分钟重新判定一次，只是判定所依据的这份宽度统计更省。
#: 想更追求新鲜度就把 `INTRADAY_MARKET_STATS_TTL_SECONDS` 调小（≥60）。
def _intraday_market_stats_ttl_seconds() -> float:
    try:
        value = float(os.getenv("INTRADAY_MARKET_STATS_TTL_SECONDS", "1800") or 1800)
    except (TypeError, ValueError):
        value = 1800.0
    return max(60.0, value)

# WAF/限流「源级冷却」：同一源连续 `_WAF_COOLDOWN_TRIGGER` 次被 4xx/5xx 拦截后，
# 在 `_WAF_COOLDOWN_SECONDS` 内**直接跳过该源**（不再逐只重试），到期自动重试一次探测恢复。
#
# 为什么需要它：`_is_waf_throttled` 让被拦截的失败「不计入熔断」，避免了整轮熔断归零；
# 但代价是该源**永远不冷却**——2026-10-09 盘中腾讯 fqkline 被 501 封禁时，全市场
# 5382 只每一只都还会先去打一次被封的腾讯，既是纯浪费，也持续蹭在封禁上。
# 该冷却与 `_daily_source_health` 熔断器正交：熔断器判「源坏了」（阈值高、冷却长、
# 需重试恢复），这里只判「源此刻在拦我」（阈值低、冷却短、且**不改变熔断器计数**）。
# 连续计数在任一成功后清零，故偶发 501 不会触发冷却。
# 设 `DAILY_WAF_COOLDOWN_TRIGGER=0` 可整体关闭该机制（回滚用）。
_WAF_COOLDOWN_TRIGGER = int(os.getenv("DAILY_WAF_COOLDOWN_TRIGGER", "3") or 0)
_WAF_COOLDOWN_SECONDS = float(os.getenv("DAILY_WAF_COOLDOWN_SECONDS", "120") or 120)


class DataFetcherManager:
    """
    数据源策略管理器

    职责：
    1. 管理多个数据源（按优先级排序）
    2. 自动故障切换（Failover）
    3. 提供统一的数据获取接口

    切换策略：
    - 优先使用高优先级数据源
    - 失败后自动切换到下一个
    - 所有数据源都失败时抛出异常
    """

    _DAILY_MARKET_FETCHER_SUPPORT = {
        "EfinanceFetcher": {"cn"},
        "TencentFetcher": {"cn"},
        "AkshareFetcher": {"cn", "hk"},
        "TushareFetcher": {"cn", "hk"},
        "TickFlowFetcher": {"cn"},
        "PytdxFetcher": {"cn"},
        "BaostockFetcher": {"cn"},
        "YfinanceFetcher": {"cn", "hk", "us", "jp", "kr", "tw"},
        "LongbridgeFetcher": {"hk", "us"},
        "FinnhubFetcher": {"us"},
        "AlphaVantageFetcher": {"us"},
    }
    _daily_source_health = CircuitBreaker(failure_threshold=3, cooldown_seconds=300.0)
    _bulk_daily_source_health = CircuitBreaker(failure_threshold=25, cooldown_seconds=90.0)
    # 分钟级取数健康度：与日线熔断器**隔离**。分钟线盘中每只每分钟要取一次，
    # 共用 key 会让两边互相拖死：日线某次失败 → 分钟端点被整体跳过；
    # 分钟高频失败 → 把本来正常的日线源也熔断。
    _minute_source_health = CircuitBreaker(failure_threshold=3, cooldown_seconds=300.0)
    # 辅助接口健康度（审计 M13）：股票名称/所属板块/指数行情/市场统计/各类排行
    # 等辅助链路的降级循环此前无熔断——慢源每次超时都拖一轮降级链。与
    # daily/minute 隔离的第三个 breaker，键为 aux:<fetcher>（fetcher 级即可，
    # 辅助接口无市场维度）。只对 RateLimitError/DataSourceUnavailableError 记
    # 失败：普通异常多为"单股无数据/解析失败"，熔断整个源会误伤。
    _aux_source_health = CircuitBreaker(failure_threshold=3, cooldown_seconds=300.0)
    # 按源限速用的令牌桶（key = daily_data:<market>:<fetcher>，value = 下一个可用时间戳）
    _daily_source_slot_lock = RLock()
    _daily_source_next_slot: Dict[str, float] = {}
    # WAF/限流源级冷却（key = daily_data:<market>:<fetcher>，value = (连续拦截次数, 冷却截止时间戳)）
    _daily_waf_cooldown: Dict[str, Tuple[int, float]] = {}
    _CONCEPT_RANKINGS_CACHE_TTL_SECONDS = 300.0
    _CONCEPT_RANKINGS_EMPTY_CACHE_TTL_SECONDS = 30.0
    _concept_rankings_cache_lock = RLock()
    _concept_rankings_cache: Dict[int, Tuple[float, List[Dict], List[Dict]]] = {}
    _REGION_RANKINGS_CACHE_TTL_SECONDS = 300.0
    _REGION_RANKINGS_EMPTY_CACHE_TTL_SECONDS = 30.0
    _region_rankings_cache_lock = RLock()
    _region_rankings_cache: Dict[int, Tuple[float, List[Dict], List[Dict]]] = {}
    # 全市场统计/主要指数本地缓存（缓解远端限流：盘中短 TTL 保新鲜，非交易时段长 TTL 保上一快照）
    _MARKET_STATS_CACHE_TTL_TRADING_SECONDS = 60.0
    _MARKET_STATS_CACHE_TTL_IDLE_SECONDS = 3600.0
    _MARKET_STATS_EMPTY_CACHE_TTL_SECONDS = 30.0
    _market_stats_cache_lock = RLock()
    _market_stats_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
    _MAIN_INDICES_CACHE_TTL_TRADING_SECONDS = 30.0
    _MAIN_INDICES_CACHE_TTL_IDLE_SECONDS = 3600.0
    _MAIN_INDICES_EMPTY_CACHE_TTL_SECONDS = 30.0
    _MAIN_INDICES_SNAPSHOT_CACHE_TTL_SECONDS = 300.0
    _MAIN_INDICES_SNAPSHOT_MAX_AGE_HOURS = 72.0
    _main_indices_cache_lock = RLock()
    _main_indices_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
    # 指数快照兜底：live 全源失败时回退最近一次成功快照（72h 内），
    # 避免复盘报告「暂无指数数据」；来源由 market_analyzer 标注为快照。
    _main_indices_snapshot_path: Path = (
        Path(__file__).resolve().parent.parent / "data" / "cache" / "main_indices_snapshot.json"
    )

    def __init__(self, fetchers: Optional[List[BaseFetcher]] = None):
        """
        初始化管理器

        Args:
            fetchers: 数据源列表（可选，默认按优先级自动创建）
        """
        self._fetchers: List[BaseFetcher] = []
        self._fetchers_lock = RLock()
        self._fetchers_by_name: Dict[str, BaseFetcher] = {}
        self._fetcher_call_locks: Dict[int, RLock] = {}
        self._fetcher_call_locks_lock = RLock()
        self._stock_name_cache: Dict[str, str] = {}
        self._stock_name_cache_lock = RLock()

        if fetchers:
            # 按优先级排序
            self._fetchers = sorted(fetchers, key=lambda f: f.priority)
            self._refresh_fetcher_indexes_locked()
        else:
            # 默认数据源将在首次使用时延迟加载
            self._init_default_fetchers()
        self._fundamental_adapter = AkshareFundamentalAdapter()
        self._yfinance_fundamental_adapter = YfinanceFundamentalAdapter()
        self._tickflow_fetcher = None
        self._tickflow_api_key: Optional[str] = None
        self._tickflow_lock = RLock()
        self._fundamental_cache: Dict[str, Dict[str, Any]] = {}
        self._fundamental_cache_lock = RLock()
        self._fundamental_timeout_worker_limit = 8
        self._fundamental_timeout_slots = BoundedSemaphore(self._fundamental_timeout_worker_limit)

    def _ensure_concurrency_guards(self) -> None:
        """Lazily initialize thread-safety primitives for test scaffolds using __new__."""
        if not hasattr(self, "_fetchers_lock") or self._fetchers_lock is None:
            self._fetchers_lock = RLock()
        if not hasattr(self, "_fetchers_by_name") or self._fetchers_by_name is None:
            self._fetchers_by_name = {}
        if not hasattr(self, "_fetcher_call_locks") or self._fetcher_call_locks is None:
            self._fetcher_call_locks = {}
        if not hasattr(self, "_fetcher_call_locks_lock") or self._fetcher_call_locks_lock is None:
            self._fetcher_call_locks_lock = RLock()
        if not hasattr(self, "_stock_name_cache") or self._stock_name_cache is None:
            self._stock_name_cache = {}
        if not hasattr(self, "_stock_name_cache_lock") or self._stock_name_cache_lock is None:
            self._stock_name_cache_lock = RLock()
        if not hasattr(self, "_daily_source_slot_lock") or self._daily_source_slot_lock is None:
            self._daily_source_slot_lock = RLock()
        if not hasattr(self, "_daily_waf_cooldown") or self._daily_waf_cooldown is None:
            self._daily_waf_cooldown = {}

    def _get_fetchers_snapshot(self) -> List[BaseFetcher]:
        self._ensure_concurrency_guards()
        with self._fetchers_lock:
            return list(getattr(self, "_fetchers", []))

    def _refresh_fetcher_indexes_locked(self) -> None:
        self._fetchers_by_name = {fetcher.name: fetcher for fetcher in self._fetchers}

    def _get_fetcher_by_name(self, fetcher_name: str, capability: str = "") -> Optional[BaseFetcher]:
        self._ensure_concurrency_guards()
        with self._fetchers_lock:
            fetcher = self._fetchers_by_name.get(fetcher_name)
            if fetcher is None and self._fetchers:
                self._refresh_fetcher_indexes_locked()
                fetcher = self._fetchers_by_name.get(fetcher_name)
        if fetcher is None:
            return None
        if not self._is_fetcher_available(fetcher, capability=capability):
            return None
        return fetcher

    @staticmethod
    def _call_availability_probe(fetcher: BaseFetcher, probe_name: str, capability: str) -> Optional[bool]:
        probe = getattr(fetcher, probe_name, None)
        if not callable(probe):
            return None
        try:
            if probe_name == "is_available_for_request":
                return bool(probe(capability))
            return bool(probe())
        except TypeError:
            return bool(probe())
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug(
                "[数据源可用性] %s.%s 检查失败(capability=%s): %s",
                fetcher.name,
                probe_name,
                capability or "default",
                exc,
            )
            return False

    @classmethod
    def _is_fetcher_available(cls, fetcher: BaseFetcher, capability: str = "") -> bool:
        for probe_name in ("is_available_for_request", "is_available", "_is_available"):
            result = cls._call_availability_probe(fetcher, probe_name, capability)
            if result is not None:
                return result
        return True

    def _get_fetcher_call_lock(self, fetcher: BaseFetcher) -> RLock:
        self._ensure_concurrency_guards()
        fetcher_id = id(fetcher)
        with self._fetcher_call_locks_lock:
            lock = self._fetcher_call_locks.get(fetcher_id)
            if lock is None:
                lock = RLock()
                self._fetcher_call_locks[fetcher_id] = lock
            return lock

    def _call_fetcher_method(self, fetcher: BaseFetcher, method_name: str, *args, **kwargs):
        """Serialize shared fetcher state access through manager-owned per-instance locks."""
        method = getattr(fetcher, method_name)
        lock = self._get_fetcher_call_lock(fetcher)
        if not lock.acquire(timeout=_FETCHER_CALL_LOCK_TIMEOUT_SECONDS):
            raise DataFetchError(
                f"[{fetcher.name}] {method_name} 等待实例锁超时"
                f"（>{_FETCHER_CALL_LOCK_TIMEOUT_SECONDS:.0f}s，疑似被遗弃的看守线程占用），"
                "跳过该数据源"
            )
        try:
            return method(*args, **kwargs)
        finally:
            lock.release()

    def _call_with_deadline(
        self,
        timeout_seconds: float,
        func: Callable[[], Any],
        what: str,
    ) -> Any:
        """在短生命周期守护线程里限时执行 ``func()``；超时抛 ``DataFetchError``。

        为什么需要它：``_DAILY_FETCH_BUDGET_SECONDS`` 的检查点在两次尝试之间，能拦住
        后续数据源，却拦不住**某一步自己耗掉的时间**——实测 Akshare 单源 30 秒以上时
        整请求冲到 78 秒、成功后的实时行情对齐单次 4.81 秒又把上界顶破。这里给每一步
        单独封顶。

        取舍：超时后线程被遗弃（daemon，不阻塞进程退出），它可能仍持有某个 fetcher 的
        实例锁直到自己结束（各 fetcher 内部另有超时：akshare 30s、baostock 8/12s）。
        期间同一 fetcher 的其它尝试会等在锁上——锁等待本身由
        ``_FETCHER_CALL_LOCK_TIMEOUT_SECONDS`` 封顶，超时按该源失败处理，不会再无限
        等待；日线取数超时还会被记为失败、连续 3 次进入熔断冷却，实际影响有界。
        """
        outcome: Dict[str, Any] = {}

        def _runner() -> None:
            try:
                outcome["value"] = func()
            except BaseException as exc:  # noqa: BLE001 - 原样回抛给调用方
                outcome["error"] = exc

        worker = Thread(target=_runner, name=f"deadline-{what}", daemon=True)
        worker.start()
        worker.join(max(0.1, float(timeout_seconds)))

        if worker.is_alive():
            raise DataFetchError(f"{what} 超时（>{timeout_seconds:.1f}s），已放弃等待")
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("value")

    def _call_daily_with_deadline(
        self,
        fetcher: BaseFetcher,
        timeout_seconds: float,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """限时执行一次日线取数（超时视为该源失败，交给 except 分支记账并切下一个源）。"""
        return self._call_with_deadline(
            timeout_seconds,
            lambda: self._call_fetcher_method(fetcher, "get_daily_data", *args, **kwargs),
            f"[{fetcher.name}] 单次取数",
        )

    @staticmethod
    def _daily_attempt_budget(used_seconds: float) -> float:
        """单次尝试的硬超时上界：封顶在「单源上限」与「剩余整请求预算」的较小值上。

        CN 路由与美股专用路由共用它，避免两条路由各写一份公式而口径漂移。
        """
        return min(
            _DAILY_SOURCE_TIMEOUT_SECONDS,
            max(0.5, _DAILY_FETCH_BUDGET_SECONDS - used_seconds),
        )

    @classmethod
    def _filter_daily_fetchers_for_market(
        cls,
        fetchers: List[BaseFetcher],
        market: str,
    ) -> List[BaseFetcher]:
        """Skip built-in daily fetchers that are known not to support a market."""

        kept: List[BaseFetcher] = []
        skipped: List[str] = []
        for fetcher in fetchers:
            supported = cls._DAILY_MARKET_FETCHER_SUPPORT.get(fetcher.name)
            if supported is not None and market not in supported:
                skipped.append(fetcher.name)
            else:
                kept.append(fetcher)

        if skipped:
            logger.info(
                "[数据源路由] %s 日线跳过不支持的数据源: %s",
                market,
                ", ".join(skipped),
            )
        return kept

    @classmethod
    def _filter_fetchers_by_capability(
        cls,
        fetchers: List[BaseFetcher],
        capability: str,
    ) -> List[BaseFetcher]:
        """Skip request-time unavailable fetchers before entering route-specific loops."""
        kept: List[BaseFetcher] = []
        skipped: List[str] = []

        for fetcher in fetchers:
            if cls._is_fetcher_available(fetcher, capability=capability):
                kept.append(fetcher)
            else:
                skipped.append(fetcher.name)

        if skipped:
            logger.info(
                "[数据源路由] %s 跳过暂不可用的数据源: %s",
                capability or "request",
                ", ".join(skipped),
            )

        return kept

    @classmethod
    def _daily_health_key(cls, fetcher: BaseFetcher, market: str) -> str:
        return f"daily_data:{market}:{fetcher.name}"

    @classmethod
    def _minute_health_key(cls, fetcher: BaseFetcher, market: str) -> str:
        return f"minute_data:{market}:{fetcher.name}"

    @classmethod
    def _aux_health_key(cls, fetcher: BaseFetcher) -> str:
        return f"aux:{fetcher.name}"

    @classmethod
    def _aux_source_available(cls, fetcher: BaseFetcher) -> bool:
        breaker = cls._aux_source_health
        key = cls._aux_health_key(fetcher)
        if breaker.is_available(key):
            return True
        logger.info("[数据源健康度] 跳过短期熔断的数据源: %s", fetcher.name)
        return False

    @classmethod
    def _note_aux_source_success(cls, fetcher: BaseFetcher) -> None:
        cls._aux_source_health.record_success(cls._aux_health_key(fetcher))

    @classmethod
    def _note_aux_source_failure(cls, fetcher: BaseFetcher, error: str) -> None:
        cls._aux_source_health.record_failure(cls._aux_health_key(fetcher), error=error)

    @classmethod
    def _throttle_daily_source(cls, fetcher: BaseFetcher, market: str) -> None:
        """按源限速：同一数据源两次取数至少间隔 ``_DAILY_SOURCE_MIN_INTERVAL_SECONDS``。

        必须在 ``attempt_start`` 之前调用，否则等待时间会被算进单源超时预算。
        """
        interval = _DAILY_SOURCE_MIN_INTERVAL_SECONDS
        if interval <= 0:
            return
        # 本地源（如 warehouse.duckdb）没有上游 QPS 概念，节流只会白白增加延迟
        if getattr(fetcher, "is_local_source", False):
            return
        key = cls._daily_health_key(fetcher, market)
        with cls._daily_source_slot_lock:
            now = time.time()
            slot = cls._daily_source_next_slot.get(key, 0.0)
            if slot <= now:
                cls._daily_source_next_slot[key] = now + interval
                return
            cls._daily_source_next_slot[key] = slot + interval
            wait = slot - now
        if wait > 0:
            time.sleep(wait)

    @classmethod
    def _waf_cooldown_remaining(cls, fetcher: BaseFetcher, market: str) -> float:
        """该源因被上游 WAF/限流拦截而进入的冷却剩余秒数；0 表示不在冷却中。"""
        if _WAF_COOLDOWN_TRIGGER <= 0:
            return 0.0
        key = cls._daily_health_key(fetcher, market)
        with cls._daily_source_slot_lock:
            entry = cls._daily_waf_cooldown.get(key)
        if not entry:
            return 0.0
        remaining = entry[1] - time.time()
        return remaining if remaining > 0 else 0.0

    @classmethod
    def _record_waf_throttle(cls, fetcher: BaseFetcher, market: str) -> None:
        """记一次「被上游 WAF/限流拦截」。连续次数达阈值即进入冷却期。

        只维护本冷却表，**不动熔断器计数**——保持「WAF 不计熔断」的既有语义。
        """
        if _WAF_COOLDOWN_TRIGGER <= 0:
            return
        key = cls._daily_health_key(fetcher, market)
        with cls._daily_source_slot_lock:
            count, until = cls._daily_waf_cooldown.get(key, (0, 0.0))
            count += 1
            if count >= _WAF_COOLDOWN_TRIGGER:
                until = time.time() + _WAF_COOLDOWN_SECONDS
                count = 0  # 冷却结束后重新计数，避免一次封禁永久拉黑
            cls._daily_waf_cooldown[key] = (count, until)

    @classmethod
    def _clear_waf_cooldown(cls, fetcher: BaseFetcher, market: str) -> None:
        """该源取数成功，清零其 WAF 连续拦截计数并退出冷却。"""
        if _WAF_COOLDOWN_TRIGGER <= 0:
            return
        key = cls._daily_health_key(fetcher, market)
        with cls._daily_source_slot_lock:
            cls._daily_waf_cooldown.pop(key, None)

    @classmethod
    def _is_daily_source_available(
        cls,
        fetcher: BaseFetcher,
        market: str,
        *,
        bulk_mode: bool = False,
    ) -> bool:
        key = cls._daily_health_key(fetcher, market)
        breaker = cls._bulk_daily_source_health if bulk_mode else cls._daily_source_health
        if breaker.is_available(key):
            return True
        logger.info(
            "[数据源健康度] %s 日线%s跳过短期熔断的数据源: %s",
            market,
            "批量模式" if bulk_mode else "",
            fetcher.name,
        )
        return False

    @staticmethod
    def _daily_source_unavailable_error(fetcher: BaseFetcher) -> str:
        return f"[{fetcher.name}] (CircuitOpen) 数据源短期熔断"

    @classmethod
    def _record_daily_source_success(
        cls,
        fetcher: BaseFetcher,
        market: str,
        *,
        bulk_mode: bool = False,
    ) -> None:
        breaker = cls._bulk_daily_source_health if bulk_mode else cls._daily_source_health
        breaker.record_success(cls._daily_health_key(fetcher, market))

    @classmethod
    def _record_daily_source_failure(
        cls,
        fetcher: BaseFetcher,
        market: str,
        error: str,
        *,
        bulk_mode: bool = False,
    ) -> None:
        breaker = cls._bulk_daily_source_health if bulk_mode else cls._daily_source_health
        breaker.record_failure(cls._daily_health_key(fetcher, market), error=error)

    @classmethod
    def note_daily_source_failure(
        cls,
        fetcher: BaseFetcher,
        market: str,
        stock_code: str,
        *,
        error_type: str,
        error_reason: str,
        bulk_mode: bool = False,
    ) -> None:
        """日线取数失败的唯一记账入口：按「被上游 WAF/限流拦截」与「源自身故障」分流。

        主取数链与第二条取数链（``EquityMarketDataService``）共用本方法，避免两条链对
        「WAF 不计熔断」这条语义各写一遍而漂移。
        """
        if _is_waf_throttled(error_type, error_reason):
            logger.info(
                "[数据源限流] [%s] %s 被上游限流/WAF 拦截，不计入熔断: %s",
                fetcher.name,
                stock_code,
                error_reason,
            )
            cls._record_waf_throttle(fetcher, market)
            return
        cls._record_daily_source_failure(fetcher, market, error_reason, bulk_mode=bulk_mode)

    @classmethod
    def reset_daily_source_health(cls) -> None:
        """Reset daily source health state for tests/admin diagnostics."""
        cls._daily_source_health.reset()
        cls._bulk_daily_source_health.reset()
        cls._aux_source_health.reset()

    def _get_cached_stock_name(self, stock_code: str) -> Optional[str]:
        self._ensure_concurrency_guards()
        with self._stock_name_cache_lock:
            return self._stock_name_cache.get(stock_code)

    def _cache_stock_name(self, stock_code: str, name: Optional[str]) -> Optional[str]:
        if name is None:
            return None
        self._ensure_concurrency_guards()
        with self._stock_name_cache_lock:
            self._stock_name_cache[stock_code] = name
        return name

    def _get_tickflow_fetcher(self):
        """Lazily create a TickFlow fetcher for market-review-only calls."""
        from src.config import get_config

        config = get_config()
        api_key = (getattr(config, "tickflow_api_key", None) or "").strip()

        if not hasattr(self, "_tickflow_lock") or self._tickflow_lock is None:
            self._tickflow_lock = RLock()

        with self._tickflow_lock:
            current_fetcher = getattr(self, "_tickflow_fetcher", None)
            current_key = getattr(self, "_tickflow_api_key", None)

            if not api_key:
                if current_fetcher is not None and hasattr(current_fetcher, "close"):
                    try:
                        current_fetcher.close()
                    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                        logger.debug("[TickFlowFetcher] 关闭旧实例失败: %s", exc)
                self._tickflow_fetcher = None
                self._tickflow_api_key = None
                return None

            configured_fetcher = self._get_fetcher_by_name("TickFlowFetcher")
            if configured_fetcher is not None:
                return configured_fetcher

            if current_fetcher is not None and current_key == api_key:
                return current_fetcher

            if current_fetcher is not None and hasattr(current_fetcher, "close"):
                try:
                    current_fetcher.close()
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                    logger.debug("[TickFlowFetcher] 切换实例时关闭失败: %s", exc)

            try:
                from .tickflow_fetcher import TickFlowFetcher

                fetcher = TickFlowFetcher(
                    api_key=api_key,
                    kline_adjust=getattr(config, "tickflow_kline_adjust", "none"),
                    batch_daily_enabled=getattr(config, "tickflow_batch_daily_enabled", True),
                    batch_size=getattr(config, "tickflow_batch_size", 100),
                    priority=getattr(config, "tickflow_priority", 2),
                )
                self._tickflow_fetcher = fetcher
                self._tickflow_api_key = api_key
                return fetcher
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.warning("[TickFlowFetcher] 初始化失败: %s", exc)
                self._tickflow_fetcher = None
                self._tickflow_api_key = None
                return None

    def close(self) -> None:
        """Best-effort release of manager-owned resources."""
        if not hasattr(self, "_tickflow_lock") or self._tickflow_lock is None:
            self._tickflow_lock = RLock()

        with self._tickflow_lock:
            current_fetcher = getattr(self, "_tickflow_fetcher", None)
            self._tickflow_fetcher = None
            self._tickflow_api_key = None

        if current_fetcher is not None and hasattr(current_fetcher, "close"):
            try:
                current_fetcher.close()
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug("[TickFlowFetcher] 关闭管理器资源失败: %s", exc)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 - 解释器关闭期尽力清理（审计 H3 第四批）
            # Best-effort cleanup during interpreter shutdown.
            pass

    def _get_fundamental_cache_key(self, stock_code: str, budget_seconds: Optional[float] = None) -> str:
        """生成基本面缓存 key（包含预算分桶以避免低预算结果污染高预算请求）。"""
        normalized_code = normalize_stock_code(stock_code)
        if budget_seconds is None:
            return f"{normalized_code}|budget=default"
        try:
            budget = max(0.0, float(budget_seconds))
        except (TypeError, ValueError):
            budget = 0.0
        # 100ms bucket to balance cache reuse and scenario isolation.
        budget_bucket = int(round(budget * 10))
        return f"{normalized_code}|budget={budget_bucket}"

    def _prune_fundamental_cache(self, ttl_seconds: int, max_entries: int) -> None:
        """Prune expired and overflow fundamental cache items."""
        with self._fundamental_cache_lock:
            if not self._fundamental_cache:
                return

            now_ts = time.time()
            if ttl_seconds > 0:
                cache_items = list(self._fundamental_cache.items())
                expired_keys = [
                    key
                    for key, value in cache_items
                    if now_ts > value.get("expire_at", float(value.get("ts", 0)) + ttl_seconds)
                ]
                for key in expired_keys:
                    self._fundamental_cache.pop(key, None)

            if max_entries > 0 and len(self._fundamental_cache) > max_entries:
                overflow = len(self._fundamental_cache) - max_entries
                sorted_items = sorted(
                    list(self._fundamental_cache.items()),
                    key=lambda item: float(item[1].get("ts", 0)),
                )
                for key, _ in sorted_items[:overflow]:
                    self._fundamental_cache.pop(key, None)

    @staticmethod
    def _try_scalar_isna(value: Any, context: str) -> Optional[bool]:
        """Return scalar ``pd.isna`` result, or ``None`` when callers should use fallback logic."""
        if isinstance(value, (dict, list, tuple, set, pd.DataFrame, pd.Series, pd.Index)):
            return None

        if isinstance(value, np.ndarray):
            if value.ndim != 0:
                return None
            value = value.item()

        try:
            isna_result = pd.isna(value)
        except (TypeError, ValueError) as exc:
            if hasattr(value, "__array__"):
                logger.debug(
                    "[%s] pd.isna failed for array-like object; re-raise: value_type=%s error_type=%s",
                    context,
                    type(value).__name__,
                    type(exc).__name__,
                )
                raise
            logger.debug(
                "[%s] pd.isna fallback: value_type=%s error_type=%s",
                context,
                type(value).__name__,
                type(exc).__name__,
            )
            return None

        if isinstance(isna_result, (bool, np.bool_)):
            return bool(isna_result)

        if isinstance(isna_result, np.ndarray):
            if isna_result.ndim == 0:
                return bool(isna_result.item())
            logger.debug(
                "[%s] pd.isna returned non-scalar result: value_type=%s result_type=%s",
                context,
                type(value).__name__,
                type(isna_result).__name__,
            )
            return None

        logger.debug(
            "[%s] pd.isna returned unexpected result type: value_type=%s result_type=%s",
            context,
            type(value).__name__,
            type(isna_result).__name__,
        )
        return None

    @staticmethod
    def _is_missing_board_value(value: Any) -> bool:
        """Return True when a board field value should be treated as missing."""
        if value is None:
            return True
        is_missing = DataFetcherManager._try_scalar_isna(value, "board_value")
        if is_missing is True:
            return True
        text = str(value).strip()
        return text == "" or text.lower() in {"nan", "none", "null", "na", "n/a"}

    @staticmethod
    def _daily_frame_covers_end_date(df: pd.DataFrame, end_date: Optional[str]) -> bool:
        """Return whether a daily frame reaches the explicitly requested cutoff date."""
        if not end_date or df is None or df.empty or "date" not in df.columns:
            return True
        try:
            target = pd.Timestamp(str(end_date).strip()[:10])
            latest = pd.to_datetime(df["date"], errors="coerce").max()
            return bool(pd.notna(latest) and pd.Timestamp(latest) >= target)
        except Exception:  # noqa: BLE001 - malformed provider dates continue through fallback.
            return False

    @staticmethod
    def _normalize_belong_boards(raw_data: Any) -> List[Dict[str, Any]]:
        """Normalize belong-board results from heterogeneous providers."""
        if DataFetcherManager._is_missing_board_value(raw_data):
            return []

        normalized: List[Dict[str, Any]] = []
        dedupe = set()

        if isinstance(raw_data, pd.DataFrame):
            if raw_data.empty:
                return []
            name_col = next(
                (
                    col
                    for col in raw_data.columns
                    if str(col) in {"板块名称", "板块", "所属板块", "板块名", "name", "industry"}
                ),
                None,
            )
            code_col = next(
                (
                    col
                    for col in raw_data.columns
                    if str(col) in {"板块代码", "代码", "code"}
                ),
                None,
            )
            type_col = next(
                (
                    col
                    for col in raw_data.columns
                    if str(col) in {"板块类型", "类别", "type"}
                ),
                None,
            )
            if name_col is None:
                return []
            for _, row in raw_data.iterrows():
                board_name_raw = row.get(name_col, "")
                if DataFetcherManager._is_missing_board_value(board_name_raw):
                    continue
                board_name = str(board_name_raw).strip()
                if board_name in dedupe:
                    continue
                dedupe.add(board_name)
                item = {"name": board_name}
                if code_col is not None:
                    board_code_raw = row.get(code_col, "")
                    if not DataFetcherManager._is_missing_board_value(board_code_raw):
                        item["code"] = str(board_code_raw).strip()
                if type_col is not None:
                    board_type_raw = row.get(type_col, "")
                    if not DataFetcherManager._is_missing_board_value(board_type_raw):
                        item["type"] = str(board_type_raw).strip()
                normalized.append(item)
            return normalized

        if isinstance(raw_data, dict):
            raw_data = [raw_data]

        if isinstance(raw_data, (list, tuple, set)):
            for item in raw_data:
                if isinstance(item, dict):
                    board_name_raw = (
                        item.get("name")
                        or item.get("board_name")
                        or item.get("板块名称")
                        or item.get("板块")
                        or item.get("所属板块")
                        or item.get("板块名")
                        or item.get("industry")
                        or item.get("行业")
                    )
                    if DataFetcherManager._is_missing_board_value(board_name_raw):
                        continue
                    board_name = str(board_name_raw).strip()
                    if board_name in dedupe:
                        continue
                    dedupe.add(board_name)
                    normalized_item: Dict[str, Any] = {"name": board_name}
                    code_raw = (
                        item.get("code")
                        or item.get("板块代码")
                        or item.get("代码")
                    )
                    if not DataFetcherManager._is_missing_board_value(code_raw):
                        normalized_item["code"] = str(code_raw).strip()
                    type_raw = (
                        item.get("type")
                        or item.get("板块类型")
                        or item.get("类别")
                    )
                    if not DataFetcherManager._is_missing_board_value(type_raw):
                        normalized_item["type"] = str(type_raw).strip()
                    normalized.append(normalized_item)
                    continue
                if DataFetcherManager._is_missing_board_value(item):
                    continue
                board_name = str(item).strip()
                if board_name in dedupe:
                    continue
                dedupe.add(board_name)
                normalized.append({"name": board_name})
            return normalized

        if not DataFetcherManager._is_missing_board_value(raw_data):
            board_name = str(raw_data).strip()
            return [{"name": board_name}]
        return []

    def _init_default_fetchers(self) -> None:
        """
        初始化默认数据源列表

        优先级动态调整逻辑：
        - 如果配置了 TUSHARE_TOKEN：实例化 TushareFetcher，并按其内部逻辑提升优先级
        - 如果配置了 Longbridge OAuth 或 Legacy 凭据：实例化 LongbridgeFetcher 作为美股/港股兜底
        - 未配置的可选数据源不实例化，避免在批量拉取时反复探测无效源
        - 默认优先级：
          0. EfinanceFetcher (Priority 0) - 最高优先级
          1. AkshareFetcher (Priority 1)
          2. PytdxFetcher (Priority 2) - 通达信
          3. BaostockFetcher (Priority 3)
          4. YfinanceFetcher (Priority 4)
        """
        from src.config import get_config

        # 必须**先加载配置再 import 各 Fetcher**：每个 Fetcher 的 priority 都是类体级的
        # `int(os.getenv("XXX_PRIORITY", ...))`，在模块首次 import 时就求值。get_config()
        # 会 load_dotenv() 把 .env 写入 os.environ；若 import 早于它，.env 里的 *_PRIORITY
        # 全部失效、静默退回代码默认值 —— systemd 单元有 EnvironmentFile 时看不出问题，
        # 但 `python scripts/xxx.py` 手工直跑就会踩到（实测 2026-10-09 冒烟：YfinanceFetcher
        # 仍停在 P4 队尾，WAF 期兜底落回 Akshare 而不是快源）。
        config = get_config()
        from .akshare_fetcher import AkshareFetcher
        from .baostock_fetcher import BaostockFetcher
        from .efinance_fetcher import EfinanceFetcher
        from .longbridge_fetcher import LongbridgeFetcher
        from .pytdx_fetcher import PytdxFetcher
        from .tencent_fetcher import TencentFetcher
        from .tickflow_fetcher import TickFlowFetcher
        from .tushare_fetcher import TushareFetcher
        from .warehouse_fetcher import WarehouseFetcher
        from .yfinance_fetcher import YfinanceFetcher
        # 创建所有数据源实例（优先级在各 Fetcher 的 __init__ 中确定）
        # 本地日线仓库排在所有联网源之前：毫秒级、零网络、覆盖全市场，
        # 当日那一根由 manager 用实时行情补齐（见 [数据源对齐]）。
        warehouse = WarehouseFetcher()
        efinance = EfinanceFetcher()
        tencent = TencentFetcher()
        akshare = AkshareFetcher()
        pytdx = PytdxFetcher()      # 通达信数据源（可配 PYTDX_HOST/PYTDX_PORT）
        baostock = BaostockFetcher()
        yfinance = YfinanceFetcher()
        optional_fetchers: List[BaseFetcher] = []
        # 未配置的可选源先收集名字，最后与"已初始化"摘要一起（且只在配置变化时）打一次：
        # 逐个 logger.debug 会在每次构造时重打 4 行，正是日志被淹没的主要来源之一。
        skipped_optional: List[str] = []

        tushare_token = (getattr(config, "tushare_token", None) or "").strip()
        if tushare_token:
            optional_fetchers.append(TushareFetcher())  # 会根据 Token 配置自动调整优先级
        else:
            skipped_optional.append("TushareFetcher")

        tickflow_api_key = (getattr(config, "tickflow_api_key", None) or "").strip()
        if tickflow_api_key:
            optional_fetchers.append(
                TickFlowFetcher(
                    api_key=tickflow_api_key,
                    kline_adjust=getattr(config, "tickflow_kline_adjust", "none"),
                    batch_daily_enabled=getattr(config, "tickflow_batch_daily_enabled", True),
                    batch_size=getattr(config, "tickflow_batch_size", 100),
                    priority=getattr(config, "tickflow_priority", 2),
                )
            )
        else:
            skipped_optional.append("TickFlowFetcher")

        if LongbridgeFetcher.has_configured_credentials(config):
            optional_fetchers.append(LongbridgeFetcher())  # 长桥（美股/港股兜底，懒加载）
        else:
            skipped_optional.append("LongbridgeFetcher")

        finnhub_api_key = (getattr(config, "finnhub_api_key", None) or "").strip()
        if finnhub_api_key:
            from .finnhub_fetcher import FinnhubFetcher
            optional_fetchers.append(FinnhubFetcher())
        else:
            skipped_optional.append("FinnhubFetcher")

        alphavantage_api_key = (getattr(config, "alphavantage_api_key", None) or "").strip()
        if alphavantage_api_key:
            from .alphavantage_fetcher import AlphaVantageFetcher
            optional_fetchers.append(AlphaVantageFetcher())
        else:
            skipped_optional.append("AlphaVantageFetcher")

        # 初始化数据源列表
        self._ensure_concurrency_guards()
        candidates: List[BaseFetcher] = [
            warehouse,
            efinance,
            tencent,
            akshare,
            pytdx,
            baostock,
            yfinance,
            *optional_fetchers,
        ]
        disabled_names = _disabled_fetcher_names()
        skipped = []
        if disabled_names:
            skipped = [f.name for f in candidates if f.name in disabled_names]
            candidates = [f for f in candidates if f.name not in disabled_names]

        with self._fetchers_lock:
            self._fetchers = candidates

            # 按优先级排序（Tushare 如果配置了 Token 且初始化成功，优先级为 0）
            self._fetchers.sort(key=lambda f: f.priority)
            self._refresh_fetcher_indexes_locked()

        # 只在数据源配置/结果变化时打一次初始化日志（DataFetcherManager 每个请求都会构造）
        global _FETCHER_INIT_LOG_SIGNATURE
        priority_info = ", ".join([f"{f.name}(P{f.priority})" for f in self._get_fetchers_snapshot()])
        signature = "|".join(
            [f"{f.name}(P{f.priority})" for f in self._get_fetchers_snapshot()]
            + [f"disabled={','.join(sorted(skipped))}"]
            + [f"skipped={','.join(sorted(skipped_optional))}"]
        )
        if signature != _FETCHER_INIT_LOG_SIGNATURE:
            _FETCHER_INIT_LOG_SIGNATURE = signature
            if skipped_optional:
                logger.debug("[数据源初始化] 跳过未配置的数据源: %s", ", ".join(skipped_optional))
            if skipped:
                logger.warning(
                    "[数据源初始化] DISABLED_FETCHERS 已禁用 %d 个结构性不可用的源: %s"
                    "（避免每次取数逐个超时耗光预算）",
                    len(skipped),
                    ", ".join(skipped),
                )
            logger.info(f"已初始化 {len(self._fetchers)} 个数据源（按优先级）: {priority_info}")

    def add_fetcher(self, fetcher: BaseFetcher) -> None:
        """添加数据源并重新排序"""
        self._ensure_concurrency_guards()
        with self._fetchers_lock:
            self._fetchers.append(fetcher)
            self._fetchers.sort(key=lambda f: f.priority)
            self._refresh_fetcher_indexes_locked()

    def get_daily_data(
        self,
        stock_code: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        days: int = 120,
        min_rows: int = 1,
        require_end_date: bool = False,
        bulk_mode: bool = False,
    ) -> Tuple[pd.DataFrame, str]:
        """
        获取日线数据（自动切换数据源）

        故障切换策略：
        1. 美股指数/美股股票直接路由到 YfinanceFetcher
        2. 其他代码从最高优先级数据源开始尝试
        3. 捕获异常后自动切换到下一个
        4. 记录每个数据源的失败原因
        5. 所有数据源失败后抛出详细异常

        Args:
            stock_code: 股票代码
            start_date: 开始日期
            end_date: 结束日期
            days: 获取天数
            min_rows: 最低可接受行数；不足时继续尝试后续数据源
            require_end_date: 为 True 时，返回序列必须覆盖 end_date，否则继续切换数据源
            bulk_mode: 批量入库模式；使用独立的高阈值熔断器，避免个别股票失败拖垮整批

        Returns:
            Tuple[DataFrame, str]: (数据, 成功的数据源名称)

        Raises:
            DataFetchError: 所有数据源都失败时抛出
        """
        from .us_index_mapping import is_us_index_code, is_us_stock_code

        # Normalize code (strip SH/SZ prefix etc.)
        stock_code = normalize_stock_code(stock_code)

        if stock_code.upper() == "MARKET":
            logger.warning(f"[DataFetcherManager] 拒绝为虚拟代码 {stock_code} 获取日线数据")
            # 虚拟市场复盘代码不应该请求真实行情接口，直接返回空结果以避免引发真实数据源断路器熔断
            return pd.DataFrame(), "Dummy"

        fetchers = self._get_fetchers_snapshot()
        errors = []
        request_start = time.time()

        # 快速路径：美股使用专用数据源路由；港股先过滤不支持港股日线的数据源
        #   - 配置长桥凭据后: Longbridge 为首选, YFinance/AkShare 兜底
        #   - 未配置长桥:     YFinance 为首选（美股）, 通用 fetcher 循环（港股）
        #   - 美股指数:       始终 YFinance 为首选（Longbridge 不提供指数K线）
        is_us_index = is_us_index_code(stock_code)
        is_us = is_us_index or is_us_stock_code(stock_code)
        is_hk = (not is_us) and _is_hk_market(stock_code)
        is_jp = (not is_us) and (not is_hk) and _is_jp_market(stock_code)
        is_kr = (not is_us) and (not is_hk) and _is_kr_market(stock_code)
        is_tw = (not is_us) and (not is_hk) and _is_tw_market(stock_code)
        market = "us" if is_us else "hk" if is_hk else "jp" if is_jp else "kr" if is_kr else "tw" if is_tw else "cn"
        if market != "cn":
            fetchers = self._filter_daily_fetchers_for_market(fetchers, market)
        fetchers = self._filter_fetchers_by_capability(fetchers, capability="daily_data")
        total_fetchers = len(fetchers)
        minimum_daily_rows = max(1, int(min_rows or 1))
        best_partial_daily: Optional[Tuple[pd.DataFrame, str]] = None

        if total_fetchers == 0:
            market_label = "美股指数" if is_us_index else "美股" if is_us else "港股" if is_hk else "台股" if is_tw else "A股"
            error_summary = f"{market_label} {stock_code} 获取失败:\n暂无可用数据源"
            logger.error(f"[数据源终止] {stock_code} 获取失败: {error_summary}")
            raise DataFetchError(error_summary)

        # 美股（含美股指数）使用专用路由；港股走下方通用数据源循环
        # Failover chain: Finnhub(P2) -> AlphaVantage(P3) -> Yfinance(P4) -> Longbridge(P5)
        # When Longbridge preferred: Longbridge -> Finnhub -> AlphaVantage -> Yfinance
        if is_us:
            prefer_lb = self._longbridge_preferred(capability="daily_data") and not is_us_index
            if is_us_index:
                # 指数始终 YFinance 首选（Longbridge 不提供指数K线）
                source_order = ["YfinanceFetcher", "FinnhubFetcher"]
            elif prefer_lb:
                source_order = ["LongbridgeFetcher", "FinnhubFetcher", "AlphaVantageFetcher", "YfinanceFetcher"]
            else:
                source_order = ["FinnhubFetcher", "AlphaVantageFetcher", "YfinanceFetcher", "LongbridgeFetcher"]
            market_label = "美股指数" if is_us_index else "美股"

            for order_index, src_name in enumerate(source_order):
                fallback_to = (
                    source_order[order_index + 1]
                    if order_index + 1 < len(source_order)
                    else None
                )
                for attempt, fetcher in enumerate(fetchers, start=1):
                    if fetcher.name != src_name:
                        continue
                    if not self._is_daily_source_available(fetcher, market, bulk_mode=bulk_mode):
                        errors.append(self._daily_source_unavailable_error(fetcher))
                        break
                    waf_remaining = self._waf_cooldown_remaining(fetcher, market)
                    if waf_remaining > 0:
                        logger.info(
                            "[数据源冷却] [%s] %s 近期被上游 WAF/限流拦截，跳过（剩余 %.0fs）",
                            fetcher.name,
                            stock_code,
                            waf_remaining,
                        )
                        errors.append(f"[{fetcher.name}] WAF 冷却中，跳过（剩余 {waf_remaining:.0f}s）")
                        break
                    self._throttle_daily_source(fetcher, market)
                    attempt_start = time.time()
                    try:
                        role = "首选" if src_name == source_order[0] else "兜底"
                        logger.info(
                            f"[数据源尝试 {attempt}/{total_fetchers}] [{fetcher.name}] "
                            f"{market_label} {stock_code} {role}路由..."
                        )
                        record_provider_run_started(
                            data_type="daily_data",
                            provider=fetcher.name,
                            operation="get_daily_data",
                        )
                        # 美股路由此前直接调 _call_fetcher_method，**没有单源硬超时**：一个
                        # 慢源可以长期占住并发槽位、把整请求上界顶破（CN 路由早已有该封顶）。
                        # 这里复用同一个预算公式，使两条路由的耗时上界口径一致。
                        attempt_budget = self._daily_attempt_budget(time.time() - request_start)
                        df = self._call_daily_with_deadline(
                            fetcher,
                            attempt_budget,
                            stock_code=stock_code,
                            start_date=start_date,
                            end_date=end_date,
                            days=days,
                        )
                        if df is not None and not df.empty:
                            if len(df) < minimum_daily_rows:
                                if best_partial_daily is None or len(df) > len(best_partial_daily[0]):
                                    best_partial_daily = (df.copy(), fetcher.name)
                                logger.warning(
                                    "[数据源不完整] [%s] %s 仅返回 %d 行（至少需要 %d 行），继续尝试下一个数据源",
                                    fetcher.name,
                                    stock_code,
                                    len(df),
                                    minimum_daily_rows,
                                )
                                errors.append(
                                    f"[{fetcher.name}] 数据不足: rows={len(df)}, required={minimum_daily_rows}"
                                )
                                record_provider_run(
                                    data_type="daily_data",
                                    provider=fetcher.name,
                                    operation="get_daily_data",
                                    success=False,
                                    latency_ms=int((time.time() - attempt_start) * 1000),
                                    error_type="insufficient_rows",
                                    error_message=f"rows={len(df)}, required={minimum_daily_rows}",
                                    record_count=len(df),
                                )
                                continue
                            if require_end_date and not self._daily_frame_covers_end_date(df, end_date):
                                error_msg = (
                                    f"[{fetcher.name}] 截止日覆盖不足: "
                                    f"latest={pd.to_datetime(df['date'], errors='coerce').max()}, end_date={end_date}"
                                )
                                logger.warning(
                                    "[数据源截止日不足] [%s] %s latest=%s < end_date=%s，继续尝试下一个数据源",
                                    fetcher.name,
                                    stock_code,
                                    pd.to_datetime(df["date"], errors="coerce").max(),
                                    end_date,
                                )
                                errors.append(error_msg)
                                record_provider_run(
                                    data_type="daily_data",
                                    provider=fetcher.name,
                                    operation="get_daily_data",
                                    success=False,
                                    latency_ms=int((time.time() - attempt_start) * 1000),
                                    error_type="stale_cutoff",
                                    error_message=error_msg,
                                    record_count=len(df),
                                )
                                continue
                            duration_ms = int((time.time() - attempt_start) * 1000)
                            record_provider_run(
                                data_type="daily_data",
                                provider=fetcher.name,
                                operation="get_daily_data",
                                success=True,
                                latency_ms=duration_ms,
                                record_count=len(df),
                            )
                            elapsed = time.time() - request_start
                            logger.info(
                                f"[数据源完成] {stock_code} 使用 [{fetcher.name}] 获取成功: "
                                f"rows={len(df)}, elapsed={elapsed:.2f}s"
                            )
                            self._record_daily_source_success(fetcher, market, bulk_mode=bulk_mode)
                            self._clear_waf_cooldown(fetcher, market)
                            return df, fetcher.name
                        duration_ms = int((time.time() - attempt_start) * 1000)
                        record_provider_run(
                            data_type="daily_data",
                            provider=fetcher.name,
                            operation="get_daily_data",
                            success=False,
                            latency_ms=duration_ms,
                            error_type="empty",
                            error_message="empty result",
                            fallback_to=fallback_to,
                            record_count=0,
                        )
                        if df is not None and df.empty:
                            self._record_daily_source_success(fetcher, market, bulk_mode=bulk_mode)
                    except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                        error_type, error_reason = summarize_exception(e)
                        error_msg = f"[{fetcher.name}] ({error_type}) {error_reason}"
                        duration_ms = int((time.time() - attempt_start) * 1000)
                        record_provider_run(
                            data_type="daily_data",
                            provider=fetcher.name,
                            operation="get_daily_data",
                            success=False,
                            latency_ms=duration_ms,
                            error_type=error_type,
                            error_message=error_reason,
                            fallback_to=fallback_to,
                        )
                        logger.warning(
                            f"[数据源失败 {attempt}/{total_fetchers}] [{fetcher.name}] {stock_code}: "
                            f"error_type={error_type}, reason={error_reason}"
                        )
                        self.note_daily_source_failure(
                            fetcher,
                            market,
                            stock_code,
                            error_type=error_type,
                            error_reason=error_reason,
                            bulk_mode=bulk_mode,
                        )
                        errors.append(error_msg)
                    break

            if best_partial_daily is not None:
                logger.warning(
                    "[数据源降级返回] %s 仅取得 %d 行，来源=%s（低于建议值 %d）",
                    stock_code,
                    len(best_partial_daily[0]),
                    best_partial_daily[1],
                    minimum_daily_rows,
                )
                return best_partial_daily

            error_summary = f"{market_label} {stock_code} 获取失败:\n" + "\n".join(errors)
            elapsed = time.time() - request_start
            logger.error(f"[数据源终止] {stock_code} 获取失败: elapsed={elapsed:.2f}s\n{error_summary}")
            raise DataFetchError(error_summary)

        for attempt, fetcher in enumerate(fetchers, start=1):
            if not self._is_daily_source_available(fetcher, market, bulk_mode=bulk_mode):
                errors.append(self._daily_source_unavailable_error(fetcher))
                continue
            waf_remaining = self._waf_cooldown_remaining(fetcher, market)
            if waf_remaining > 0:
                logger.info(
                    "[数据源冷却] [%s] %s 近期被上游 WAF/限流拦截，跳过（剩余 %.0fs）",
                    fetcher.name,
                    stock_code,
                    waf_remaining,
                )
                errors.append(f"[{fetcher.name}] WAF 冷却中，跳过（剩余 {waf_remaining:.0f}s）")
                continue
            used_seconds = time.time() - request_start
            if used_seconds >= _DAILY_FETCH_BUDGET_SECONDS:
                skipped = total_fetchers - attempt + 1
                logger.warning(
                    "[数据源预算] %s 已耗时 %.1fs（预算 %.0fs），跳过剩余 %d 个数据源",
                    stock_code,
                    used_seconds,
                    _DAILY_FETCH_BUDGET_SECONDS,
                    skipped,
                )
                errors.append(
                    f"[预算耗尽] 已耗时 {used_seconds:.1f}s（预算 "
                    f"{_DAILY_FETCH_BUDGET_SECONDS:.0f}s），跳过剩余 {skipped} 个数据源"
                )
                break
            # 按源限速：等待不计入单源预算，故必须置于 attempt_start 之前
            self._throttle_daily_source(fetcher, market)
            attempt_start = time.time()
            fallback_to = fetchers[attempt].name if attempt < total_fetchers else None
            try:
                logger.info(f"[数据源尝试 {attempt}/{total_fetchers}] [{fetcher.name}] 获取 {stock_code}...")
                record_provider_run_started(
                    data_type="daily_data",
                    provider=fetcher.name,
                    operation="get_daily_data",
                )
                # 单次尝试的硬超时：封顶在「单源上限」与「剩余预算」的较小值上，
                # 使整请求耗时严格受 _DAILY_FETCH_BUDGET_SECONDS 约束（此前预算只在
                # 两次尝试之间检查，单个慢源就能把整请求拖到 78 秒）。
                attempt_budget = self._daily_attempt_budget(used_seconds)
                df = self._call_daily_with_deadline(
                    fetcher,
                    attempt_budget,
                    stock_code=stock_code,
                    start_date=start_date,
                    end_date=end_date,
                    days=days,
                )

                if df is not None and not df.empty:
                    if len(df) < minimum_daily_rows:
                        if best_partial_daily is None or len(df) > len(best_partial_daily[0]):
                            best_partial_daily = (df.copy(), fetcher.name)
                        logger.warning(
                            "[数据源不完整] [%s] %s 仅返回 %d 行（至少需要 %d 行），继续尝试下一个数据源",
                            fetcher.name,
                            stock_code,
                            len(df),
                            minimum_daily_rows,
                        )
                        errors.append(
                            f"[{fetcher.name}] 数据不足: rows={len(df)}, required={minimum_daily_rows}"
                        )
                        record_provider_run(
                            data_type="daily_data",
                            provider=fetcher.name,
                            operation="get_daily_data",
                            success=False,
                            latency_ms=int((time.time() - attempt_start) * 1000),
                            error_type="insufficient_rows",
                            error_message=f"rows={len(df)}, required={minimum_daily_rows}",
                            record_count=len(df),
                        )
                        continue
                    # 注意：覆盖度判定排在下面的「实时对齐」之后，见该处的说明。
                    # ---- 注入实时行情，对齐最新收盘价 ----
                    try:
                        import datetime

                        today_str = datetime.date.today().strftime("%Y-%m-%d")
                        requested_end = str(end_date or "").strip()[:10]
                        rt_quote = None
                        # 显式请求历史日期时不能把当前实时报价伪装成该日 K 线。
                        # 尤其周末补跑会因此生成不存在的周六行情。
                        # 非交易日不得追加实时行情：休市日的实时报价恒等于上一交易日收盘，
                        # 追加会克隆出一根「今日」假 K 线（实测 2026-10-06 的 OHLC 与成交量
                        # 与 09-30 完全相同、volume 仅差 36），既污染所有「最近 N 根」指标，
                        # 又让预测验证把休市日误计为交易日、窗口整体错位。
                        _trading_day = True
                        try:
                            from datetime import date as _date

                            from src.core.trading_calendar import is_market_open
                            from src.services.market_symbol_utils import get_suffix_market

                            _mkt = get_suffix_market(stock_code) or "cn"
                            _y, _mo, _d = (int(x) for x in today_str.split("-"))
                            _trading_day = bool(is_market_open(_mkt, _date(_y, _mo, _d)))
                        except Exception as _exc:  # noqa: BLE001 - 判定不可用时按交易日处理，保持原行为
                            logger.debug("[数据源对齐] 交易日判定失败，按交易日处理: %s", _exc)
                        if (not requested_end or requested_end == today_str) and _trading_day:
                            rt_quote = self._call_with_deadline(
                                _REALTIME_ALIGN_TIMEOUT_SECONDS,
                                lambda: self.get_realtime_quote(stock_code, log_final_failure=False),
                                "实时行情对齐",
                            )
                        # 静默获取实时行情，避免失败时大面积打印错误；并给它限时——
                        # 这一步在取数循环之外，此前不受单源超时与整请求预算管辖
                        # （实测单次 4.81s，使整请求上界变成「预算 + 一次后处理」）。
                        # 超时会被下面的 except 捕获后跳过，序列本身照常返回。
                        if rt_quote and rt_quote.price and rt_quote.price > 0:
                            import numpy as np
                            last_ts = pd.to_datetime(df["date"].iloc[-1])
                            last_ts_str = last_ts.strftime("%Y-%m-%d")

                            is_updated = False

                            if last_ts_str < today_str:
                                # 数据源滞后，追加今天的新K线
                                logger.info(f"[数据源对齐] {stock_code} 追加实时行情: {today_str} 收盘价 {rt_quote.price}")
                                new_row = {
                                    "date": pd.to_datetime(today_str),
                                    "open": rt_quote.open_price or rt_quote.price,
                                    "high": rt_quote.high or rt_quote.price,
                                    "low": rt_quote.low or rt_quote.price,
                                    "close": rt_quote.price,
                                    "volume": rt_quote.volume or 0.0,
                                    "amount": rt_quote.amount or 0.0,
                                    "pct_chg": rt_quote.change_pct or 0.0,
                                }
                                # 补齐空列
                                for col in df.columns:
                                    if col not in new_row:
                                        new_row[col] = np.nan
                                df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)
                                is_updated = True
                            elif last_ts_str == today_str:
                                # 已有今天数据，但可能不是最新，用实时价格覆盖
                                logger.info(f"[数据源对齐] {stock_code} 刷新最新收盘价: {rt_quote.price}")
                                last_idx = df.index[-1]
                                df.at[last_idx, 'close'] = rt_quote.price
                                if rt_quote.open_price:
                                    df.at[last_idx, 'open'] = rt_quote.open_price
                                if rt_quote.high:
                                    df.at[last_idx, 'high'] = rt_quote.high
                                if rt_quote.low:
                                    df.at[last_idx, 'low'] = rt_quote.low
                                if rt_quote.volume:
                                    df.at[last_idx, 'volume'] = rt_quote.volume
                                if rt_quote.amount:
                                    df.at[last_idx, 'amount'] = rt_quote.amount
                                if rt_quote.change_pct:
                                    df.at[last_idx, 'pct_chg'] = rt_quote.change_pct
                                is_updated = True

                            if is_updated:
                                # 重新计算技术指标以反映最新价格
                                df = self._call_fetcher_method(fetcher, "_calculate_indicators", df)
                    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                        logger.warning(f"[数据源对齐] {stock_code} 注入实时行情失败，忽略: {e}")
                    # ----------------------------------------

                    # 覆盖度判定必须排在「实时对齐」之后：仓库源与滞后源只到上一交易日，
                    # 而 manager 会用实时行情把它们补/刷成当日那一根（warehouse_fetcher
                    # 的 docstring 明确依赖这一行为）。原先先判覆盖再对齐，这类源会在
                    # 走到对齐分支之前就被 continue 掉，导致「当日那一根」永远补不出来。
                    if require_end_date and not self._daily_frame_covers_end_date(df, end_date):
                        error_msg = (
                            f"[{fetcher.name}] 截止日覆盖不足: "
                            f"latest={pd.to_datetime(df['date'], errors='coerce').max()}, end_date={end_date}"
                        )
                        logger.warning(
                            "[数据源截止日不足] [%s] %s latest=%s < end_date=%s，继续尝试下一个数据源",
                            fetcher.name,
                            stock_code,
                            pd.to_datetime(df["date"], errors="coerce").max(),
                            end_date,
                        )
                        errors.append(error_msg)
                        record_provider_run(
                            data_type="daily_data",
                            provider=fetcher.name,
                            operation="get_daily_data",
                            success=False,
                            latency_ms=int((time.time() - attempt_start) * 1000),
                            error_type="stale_cutoff",
                            error_message=error_msg,
                            record_count=len(df),
                        )
                        continue

                    duration_ms = int((time.time() - attempt_start) * 1000)
                    record_provider_run(
                        data_type="daily_data",
                        provider=fetcher.name,
                        operation="get_daily_data",
                        success=True,
                        latency_ms=duration_ms,
                        record_count=len(df),
                    )
                    elapsed = time.time() - request_start
                    logger.info(
                        f"[数据源完成] {stock_code} 使用 [{fetcher.name}] 获取成功: "
                        f"rows={len(df)}, elapsed={elapsed:.2f}s"
                    )
                    self._record_daily_source_success(fetcher, market, bulk_mode=bulk_mode)
                    self._clear_waf_cooldown(fetcher, market)

                    return df, fetcher.name
                duration_ms = int((time.time() - attempt_start) * 1000)
                record_provider_run(
                    data_type="daily_data",
                    provider=fetcher.name,
                    operation="get_daily_data",
                    success=False,
                    latency_ms=duration_ms,
                    error_type="empty",
                    error_message="empty result",
                    fallback_to=fallback_to,
                    record_count=0,
                )
                if df is not None and df.empty:
                    self._record_daily_source_success(fetcher, market, bulk_mode=bulk_mode)

            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_type, error_reason = summarize_exception(e)
                error_msg = f"[{fetcher.name}] ({error_type}) {error_reason}"
                duration_ms = int((time.time() - attempt_start) * 1000)
                record_provider_run(
                    data_type="daily_data",
                    provider=fetcher.name,
                    operation="get_daily_data",
                    success=False,
                    latency_ms=duration_ms,
                    error_type=error_type,
                    error_message=error_reason,
                    fallback_to=fallback_to,
                )
                logger.warning(
                    f"[数据源失败 {attempt}/{total_fetchers}] [{fetcher.name}] {stock_code}: "
                    f"error_type={error_type}, reason={error_reason}"
                )
                self.note_daily_source_failure(
                    fetcher,
                    market,
                    stock_code,
                    error_type=error_type,
                    error_reason=error_reason,
                    bulk_mode=bulk_mode,
                )
                errors.append(error_msg)
                if attempt < total_fetchers:
                    next_fetcher = fetchers[attempt]
                    logger.info(f"[数据源切换] {stock_code}: [{fetcher.name}] -> [{next_fetcher.name}]")
                # 继续尝试下一个数据源
                continue

        # 所有数据源都失败
        if best_partial_daily is not None:
            logger.warning(
                "[数据源降级返回] %s 仅取得 %d 行，来源=%s（低于建议值 %d）",
                stock_code,
                len(best_partial_daily[0]),
                best_partial_daily[1],
                minimum_daily_rows,
            )
            return best_partial_daily

        error_summary = f"所有数据源获取 {stock_code} 失败:\n" + "\n".join(errors)
        elapsed = time.time() - request_start
        logger.error(f"[数据源终止] {stock_code} 获取失败: elapsed={elapsed:.2f}s\n{error_summary}")
        raise DataFetchError(error_summary)

    @property
    def available_fetchers(self) -> List[str]:
        """返回可用数据源名称列表"""
        return [f.name for f in self._get_fetchers_snapshot()]

    def prefetch_realtime_quotes(self, stock_codes: List[str]) -> int:
        """
        批量预取实时行情数据（在分析开始前调用）

        策略：
        1. 检查优先级中是否包含适合预取的数据源（efinance/akshare_em/tushare/tickflow）
        2. 如果不包含，跳过预取（新浪/腾讯是单股票查询，无需预取）
        3. 如果自选股数量 >= 5 且使用可预取数据源，则预取填充缓存

        这样做的好处：
        - 使用新浪/腾讯时：每只股票独立查询，无全量拉取问题
        - 使用 efinance/东财/Tushare 时：预取一次，后续缓存命中
        - 使用 TickFlow 时：按当前自选股批量预取，避免逐股重复请求

        Args:
            stock_codes: 待分析的股票代码列表

        Returns:
            预取的股票数量（0 表示跳过预取）
        """
        # Normalize all codes
        stock_codes = [normalize_stock_code(c) for c in stock_codes]

        from src.config import get_config

        config = get_config()

        # Issue #455: PREFETCH_REALTIME_QUOTES=false 可禁用预取，避免全市场拉取
        if not getattr(config, "prefetch_realtime_quotes", True):
            logger.debug("[预取] component=realtime_prefetch action=skip reason=disabled")
            return 0

        # 如果实时行情被禁用，跳过预取
        if not config.enable_realtime_quote:
            logger.debug("[预取] component=realtime_prefetch action=skip reason=realtime_quote_disabled")
            return 0

        # 检查优先级中是否包含适合批量预取的数据源
        # efinance/akshare_em/tushare 通过一次调用填充全市场缓存；
        # tickflow 通过 symbols 批量接口预取当前自选股缓存。
        priority = config.realtime_source_priority.lower()
        prefetch_sources = ['efinance', 'akshare_em', 'tushare', 'tickflow']

        # 如果优先级中前两个都不是可预取数据源，跳过预取
        # 因为新浪/腾讯是单股票查询，不需要预取
        priority_list = [s.strip() for s in priority.split(',')]
        first_prefetch_source_index = None
        for i, source in enumerate(priority_list):
            if source in prefetch_sources:
                first_prefetch_source_index = i
                break

        # 如果没有可预取数据源，跳过预取
        if first_prefetch_source_index is None:
            logger.info(
                "[预取] component=realtime_prefetch action=skip reason=no_prefetch_source priority=%s",
                priority,
            )
            return 0

        # 如果股票数量少于 5 个，不进行批量预取（逐个查询更高效）
        if len(stock_codes) < 5:
            logger.info(
                "[预取] component=realtime_prefetch action=skip reason=small_batch "
                "stock_count=%d threshold=5 prefetch_source=%s",
                len(stock_codes),
                priority_list[first_prefetch_source_index],
            )
            return 0

        prefetch_source = priority_list[first_prefetch_source_index]
        logger.info(
            "[预取] component=realtime_prefetch action=start stock_count=%d prefetch_source=%s first_code=%s",
            len(stock_codes),
            prefetch_source,
            stock_codes[0],
        )

        # TickFlow 使用 symbols 批量接口；其他可预取源通过首次查询触发自身缓存。
        if prefetch_source == "tickflow":
            fetcher = self._get_fetcher_by_name("TickFlowFetcher", capability="realtime_quote")
            if fetcher is None or not hasattr(fetcher, "prefetch_realtime_quotes"):
                logger.info(
                    "[prefetch] component=realtime_prefetch action=skip reason=tickflow_unavailable"
                )
                return 0
            try:
                return int(
                    self._call_fetcher_method(
                        fetcher,
                        "prefetch_realtime_quotes",
                        stock_codes,
                        batch_size=getattr(config, "tickflow_batch_size", 100),
                    )
                    or 0
                )
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.warning("[TickFlowFetcher] realtime prefetch failed: %s", exc)
                return 0

        try:
            # 用第一只股票触发全量拉取
            first_code = stock_codes[0]
            quote = self.get_realtime_quote(first_code)

            if quote:
                logger.info(
                    "[预取] component=realtime_prefetch action=complete status=success "
                    "stock_count=%d prefetch_source=%s",
                    len(stock_codes),
                    prefetch_source,
                )
                return len(stock_codes)
            else:
                logger.warning(
                    "[预取] component=realtime_prefetch action=complete status=failed "
                    "stock_count=%d prefetch_source=%s fallback=per_stock",
                    len(stock_codes),
                    prefetch_source,
                )
                return 0

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(
                "[预取] component=realtime_prefetch action=complete status=error "
                "stock_count=%d prefetch_source=%s error=%s",
                len(stock_codes),
                prefetch_source,
                e,
            )
            return 0

    def prefetch_daily_klines(self, stock_codes: List[str], days: int = 120) -> int:
        """Batch-prefetch daily K-lines and report effective local coverage."""
        normalized_codes: List[str] = []
        seen_codes = set()
        for raw_code in stock_codes or []:
            try:
                code = normalize_stock_code(str(raw_code))
            except Exception:  # noqa: BLE001 - 代码清洗降级留痕（审计 H3 第四批）
                code = str(raw_code or "").strip()
            if code and code not in seen_codes:
                seen_codes.add(code)
                normalized_codes.append(code)
        if not normalized_codes:
            return 0

        fetcher = self._get_fetcher_by_name("TickFlowFetcher", capability="daily_data")
        tickflow_count = 0
        if fetcher is not None and hasattr(fetcher, "prefetch_daily_klines"):
            try:
                tickflow_count = int(
                    self._call_fetcher_method(
                        fetcher,
                        "prefetch_daily_klines",
                        normalized_codes,
                        days=days,
                    )
                    or 0
                )
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.warning("[TickFlowFetcher] daily K-line prefetch failed: %s", exc)

        warehouse_count = self._local_warehouse_prefetch_coverage(normalized_codes, days)
        effective_count = min(len(normalized_codes), tickflow_count + warehouse_count)
        logger.info(
            "[日线预取] effective=%d/%d tickflow=%d warehouse=%d days=%d",
            effective_count,
            len(normalized_codes),
            tickflow_count,
            warehouse_count,
            days,
        )
        return effective_count

    @classmethod
    def _local_warehouse_prefetch_coverage(cls, stock_codes: List[str], days: int) -> int:
        """Count codes already covered by the local full-market warehouse."""
        if not stock_codes:
            return 0
        try:

            warehouse_path = Path(__file__).resolve().parent.parent / "data" / "warehouse.duckdb"
            if not warehouse_path.is_file():
                return 0
            placeholders = ",".join("?" for _ in stock_codes)
            required_rows = max(1, int(days or 1))
            connection = open_duckdb_readonly(str(warehouse_path))
            try:
                row = connection.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM (
                        SELECT code, COUNT(*) AS row_count
                        FROM daily_bars
                        WHERE code IN ({placeholders})
                        GROUP BY code
                    )
                    WHERE row_count >= ?
                    """,
                    [*stock_codes, required_rows],
                ).fetchone()
            finally:
                connection.close()
            return int(row[0] or 0) if row else 0
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug("[日线预取] 本地仓库覆盖统计失败: %s", exc)
            return 0

    @staticmethod
    def _utc_now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _parse_realtime_timestamp(value: Any) -> Optional[datetime]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            parsed = value
        else:
            text = str(value).strip()
            if not text:
                return None
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            try:
                parsed = datetime.fromisoformat(text)
            except ValueError:
                return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _realtime_fetcher_token(fetcher_name: str, **kw) -> str:
        if fetcher_name == "AkshareFetcher" and kw.get("source") == "hk":
            return "akshare_hk"
        mapping = {
            "LongbridgeFetcher": "longbridge",
            "YfinanceFetcher": "yfinance",
            "AkshareFetcher": "akshare",
            "FinnhubFetcher": "finnhub",
            "AlphaVantageFetcher": "alphavantage",
            "EfinanceFetcher": "efinance",
            "TushareFetcher": "tushare",
        }
        return mapping.get(fetcher_name, fetcher_name.replace("Fetcher", "").lower())

    def _enrich_realtime_quote(
        self,
        quote,
        *,
        fallback_from: Optional[str] = None,
        realtime_cache_ttl: Optional[int] = None,
    ):
        """Attach runtime metadata without inventing provider-side timestamps."""
        if quote is None:
            return None

        fetched_at = self._utc_now_iso()
        setattr(quote, "fetched_at", fetched_at)
        if fallback_from:
            setattr(quote, "fallback_from", str(fallback_from))

        provider_dt = self._parse_realtime_timestamp(
            getattr(quote, "provider_timestamp", None)
        )
        if provider_dt is None:
            setattr(quote, "provider_timestamp", None)
            setattr(quote, "stale_seconds", None)
            setattr(quote, "is_stale", None)
            return quote

        setattr(quote, "provider_timestamp", provider_dt.isoformat())
        fetched_dt = self._parse_realtime_timestamp(fetched_at) or datetime.now(timezone.utc)
        stale_seconds = max(0, int((fetched_dt - provider_dt).total_seconds()))
        ttl = realtime_cache_ttl if realtime_cache_ttl is not None else 600
        setattr(quote, "stale_seconds", stale_seconds)
        setattr(quote, "is_stale", stale_seconds > int(ttl))
        return quote

    def get_minute_data(
        self, 
        stock_code: str, 
        days: int = 1, 
        interval: str = '1m', 
    ) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
        """
        获取分钟级别高频数据（自动 fallback）
        
        Args:
            stock_code: 股票代码
            days: 获取天数，默认为1
            interval: 级别，如 '1m', '5m', '15m'
            
        Returns:
            (DataFrame, 成功的数据源名称)
        """
        from .us_index_mapping import is_us_index_code, is_us_stock_code
        stock_code = normalize_stock_code(stock_code)
        is_us_index = is_us_index_code(stock_code)
        is_us = is_us_index or is_us_stock_code(stock_code)
        is_hk = (not is_us) and _is_hk_market(stock_code)
        is_jp = (not is_us) and (not is_hk) and _is_jp_market(stock_code)
        is_kr = (not is_us) and (not is_hk) and _is_kr_market(stock_code)
        is_tw = (not is_us) and (not is_hk) and _is_tw_market(stock_code)
        market = "us" if is_us else "hk" if is_hk else "jp" if is_jp else "kr" if is_kr else "tw" if is_tw else "cn"

        fetchers = self._fetchers
        if not fetchers:
            raise DataFetchError("无可用数据源")

        err_logs = []
        breaker = self._minute_source_health
        for fetcher in fetchers:
            key = self._minute_health_key(fetcher, market)
            if not breaker.is_available(key):
                logger.info(
                    "[数据源健康度] %s 分钟级跳过短期熔断的数据源: %s", market, fetcher.name)
                continue
            try:
                # 若 fetcher 不支持，它自己抛出 NotImplementedError
                df = fetcher.get_minute_data(stock_code, days=days, interval=interval)
                if df is not None and not df.empty:
                    breaker.record_success(key)
                    logger.debug(f"[DataFetcherManager] 通过 {fetcher.name} 获取 {stock_code} {interval} 数据成功")
                    return df, fetcher.name
            except NotImplementedError:
                pass # 数据源不支持分钟级，跳过
            except (RateLimitError, DataSourceUnavailableError) as e:
                breaker.record_failure(key, error=str(e))
                err_logs.append(f"{fetcher.name}: {e}")
            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                # 个股级无数据/解析失败不熔断整个源，否则单只停牌股会拖垮整池分钟K
                err_logs.append(f"{fetcher.name}: {e}")

        logger.error(f"[DataFetcherManager] {stock_code} 分钟级数据获取失败: {err_logs}")
        return None, None


    def get_realtime_quotes_batch(self, stock_codes: List[str]) -> Dict[str, Any]:
        """A 股实时行情批量预取（腾讯多 symbol 合并请求）。

        为什么需要它：`/api/v1/realtime/quotes` 对每只票单独外呼上游（0.2~0.5s/只），
        50 只票单次请求 5s+、每分钟 700+ 次外呼，把机器的一整核打满。腾讯接口本身
        支持 `q=sh600519,sz000001` 一次取多只，这里把 A 股合并成少数几次请求。

        只返回解析成功的 ``{规范化代码: UnifiedRealtimeQuote}``：
        - 港股/美股/日韩台不在覆盖范围，缺失的代码由调用方逐只链路兜底；
        - 批量失败不抛异常，避免把一次网络抖动扩散成整批不可用。
        """
        from src.config import get_config

        from .akshare_fetcher import _is_us_code
        from .us_index_mapping import is_us_index_code

        config = get_config()
        if not config.enable_realtime_quote:
            return {}

        # 只有当腾讯/zzshare 在实时行情优先级里才走批量，避免绕过用户自定义的数据源顺序
        priority = [
            source.strip().lower()
            for source in (config.realtime_source_priority or "").split(",")
            if source.strip()
        ]
        use_zzshare = "zzshare" in priority
        use_tencent = any(source in ("tencent", "akshare_qq") for source in priority)
        if not use_zzshare and not use_tencent:
            return {}

        cn_codes: List[str] = []
        for raw_code in stock_codes or []:
            if not (raw_code or "").strip():
                continue
            code = normalize_stock_code(raw_code)
            if not code or code in cn_codes:
                continue
            if is_us_index_code(code) or _is_us_code(code):
                continue
            if _is_hk_market(code) or _is_jp_market(code) or _is_kr_market(code) or _is_tw_market(code):
                continue
            cn_codes.append(code)
        if not cn_codes:
            return {}

        quotes: Dict[str, Any] = {}
        if use_zzshare:
            # zzshare 批量快照：一次请求合并多只，命中部分先行返回，缺失仍走腾讯批量兜底。
            try:
                from .zzshare_fetcher import get_realtime_quotes_batch as zzshare_batch

                quotes = zzshare_batch(cn_codes) or {}
            except Exception as exc:  # noqa: BLE001 - 增强源失败不影响既有链路
                logger.debug("[实时行情] zzshare 批量预取失败，回退腾讯批量: %s", exc)

        missing_codes = [code for code in cn_codes if code not in quotes]
        if missing_codes and use_tencent:
            try:
                fetcher = self._get_fetcher_by_name("AkshareFetcher", capability="realtime_quote")
                if fetcher is not None and hasattr(fetcher, "get_realtime_quotes_batch"):
                    tencent_quotes = fetcher.get_realtime_quotes_batch(missing_codes) or {}
                    quotes.update(tencent_quotes)
            except Exception as exc:  # noqa: BLE001 - 批量预取失败必须退回逐只链路
                logger.debug("[实时行情] 批量预取失败，回退逐只: %s", exc)

        if quotes:
            logger.info(
                "[实时行情] 批量预取 %d 只（zzshare/腾讯多 symbol），成功 %d",
                len(cn_codes),
                len(quotes),
            )
        return quotes

    def get_realtime_quote(
        self,
        stock_code: str,
        *,
        log_final_failure: bool = True,
        force_refresh: bool = False,
        return_on_first: bool = False,
    ):
        """
        获取实时行情数据（自动故障切换）

        故障切换策略（按配置的优先级）：
        1. 美股：使用 YfinanceFetcher.get_realtime_quote()
        2. EfinanceFetcher.get_realtime_quote()
        3. AkshareFetcher.get_realtime_quote(source="em")  - 东财
        4. AkshareFetcher.get_realtime_quote(source="sina") - 新浪
        5. AkshareFetcher.get_realtime_quote(source="tencent") - 腾讯
        6. 返回 None（降级兜底）

        Args:
            stock_code: 股票代码
            log_final_failure: Whether to emit the final "all sources failed"
                summary log when no realtime quote is available.
            force_refresh: Whether to force bypass cache.
            return_on_first: Return as soon as the first source supplies a
                usable quote instead of waiting for optional field enrichment.

        Returns:
            UnifiedRealtimeQuote 对象，所有数据源都失败则返回 None
        """
        raw_stock_code = (stock_code or "").strip()
        # Normalize code (strip SH/SZ prefix etc.)
        stock_code = normalize_stock_code(stock_code)

        from src.config import get_config

        from .akshare_fetcher import _is_us_code
        from .us_index_mapping import is_us_index_code

        config = get_config()

        # 如果实时行情功能被禁用，直接返回 None
        if not config.enable_realtime_quote:
            logger.debug(f"[实时行情] 功能已禁用，跳过 {stock_code}")
            return None

        # ----------------------------------------------------------
        # 美股 (指数 + 个股) / 港股 — 专用双源路由
        #   配置长桥后: Longbridge 首选, YFinance/AkShare 补充
        #   未配置长桥: YFinance/AkShare 首选, Longbridge 补充
        #   美股指数:   始终 YFinance 首选（Longbridge 不提供指数行情）
        # ----------------------------------------------------------
        is_us_index = is_us_index_code(stock_code)
        is_us = is_us_index or _is_us_code(stock_code)
        is_hk = (not is_us) and _is_hk_market(stock_code)
        is_jp = (not is_us) and (not is_hk) and _is_jp_market(stock_code)
        is_kr = (not is_us) and (not is_hk) and _is_kr_market(stock_code)
        is_tw = (not is_us) and (not is_hk) and _is_tw_market(stock_code)

        if is_jp or is_kr or is_tw:
            market_label = "日股" if is_jp else "韩股" if is_kr else "台股"
            quote = self._try_fetcher_quote(stock_code, "YfinanceFetcher", force_refresh=force_refresh)
            if quote is not None:
                logger.info(f"[实时行情] {market_label} {stock_code} 成功获取 (来源: YfinanceFetcher)")
                return self._enrich_realtime_quote(
                    quote,
                    realtime_cache_ttl=getattr(config, "realtime_cache_ttl", None),
                )
            if log_final_failure:
                logger.info(f"[实时行情] {market_label} {stock_code} 无可用数据源")
            return None

        if is_us or is_hk:
            prefer_lb = self._longbridge_preferred() and not is_us_index
            if is_us:
                primary_src = "LongbridgeFetcher" if prefer_lb else "YfinanceFetcher"
                secondary_src = "YfinanceFetcher" if prefer_lb else "LongbridgeFetcher"
                market_label = "美股指数" if is_us_index else "美股"
                primary_kw: dict = {}
                secondary_kw: dict = {}
            else:
                primary_src = "LongbridgeFetcher" if prefer_lb else "AkshareFetcher"
                secondary_src = "AkshareFetcher" if prefer_lb else "LongbridgeFetcher"
                market_label = "港股"
                primary_kw = {"source": "hk"} if primary_src == "AkshareFetcher" else {}
                secondary_kw = {"source": "hk"} if secondary_src == "AkshareFetcher" else {}

            primary_token = self._realtime_fetcher_token(primary_src, **primary_kw)
            primary_quote = self._try_fetcher_quote(stock_code, primary_src, force_refresh=force_refresh, **primary_kw)
            fallback_from = primary_token if primary_quote is None else None
            if primary_quote is not None:
                logger.info(f"[实时行情] {market_label} {stock_code} 成功获取 (来源: {primary_src})")
            primary_quote = self._supplement_quote(
                stock_code, primary_quote, secondary_src, force_refresh=force_refresh, **secondary_kw,
            )
            # 美股个股（非指数）尝试从 Finnhub/AlphaVantage 补充缺失字段
            if is_us and not is_us_index and primary_quote is not None:
                for extra_src in ["FinnhubFetcher", "AlphaVantageFetcher"]:
                    primary_quote = self._supplement_quote(
                        stock_code, primary_quote, extra_src, force_refresh=force_refresh,
                    )
            if primary_quote is not None:
                return self._enrich_realtime_quote(
                    primary_quote,
                    fallback_from=fallback_from,
                    realtime_cache_ttl=getattr(config, "realtime_cache_ttl", None),
                )
            if log_final_failure:
                logger.info(f"[实时行情] {market_label} {stock_code} 无可用数据源")
            return None

        # 获取配置的数据源优先级
        source_priority = [
            source.strip().lower()
            for source in config.realtime_source_priority.split(',')
            if source.strip()
        ]

        errors = []
        failed_sources: List[str] = []
        # primary_quote holds the first successful result; we may supplement
        # missing fields (volume_ratio, turnover_rate, etc.) from later sources.
        primary_quote = None
        primary_fallback_from: Optional[str] = None

        for source_index, source in enumerate(source_priority):
            attempt_start = time.time()
            fallback_to = source_priority[source_index + 1] if source_index + 1 < len(source_priority) else None
            fetcher = None
            try:
                quote = None

                if source == "efinance":
                    fetcher = self._get_fetcher_by_name("EfinanceFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', stock_code, force_refresh=force_refresh)

                elif source == "akshare_em":
                    fetcher = self._get_fetcher_by_name("AkshareFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', stock_code, source="em", force_refresh=force_refresh)

                elif source == "akshare_sina":
                    fetcher = self._get_fetcher_by_name("AkshareFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', stock_code, source="sina", force_refresh=force_refresh)

                elif source in ("tencent", "akshare_qq"):
                    fetcher = self._get_fetcher_by_name("AkshareFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', stock_code, source="tencent", force_refresh=force_refresh)

                elif source == "tushare":
                    fetcher = self._get_fetcher_by_name("TushareFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', raw_stock_code or stock_code, force_refresh=force_refresh)

                elif source == "tickflow":
                    fetcher = self._get_fetcher_by_name("TickFlowFetcher", capability="realtime_quote")
                    if fetcher is not None and hasattr(fetcher, 'get_realtime_quote'):
                        record_provider_run_started(
                            data_type="realtime_quote",
                            provider=fetcher.name,
                            operation="get_realtime_quote",
                        )
                        quote = self._call_fetcher_method(fetcher, 'get_realtime_quote', raw_stock_code or stock_code, force_refresh=force_refresh)

                provider_name = fetcher.name if fetcher is not None else source

                if quote is not None and quote.has_basic_data():
                    record_provider_run(
                        data_type="realtime_quote",
                        provider=provider_name,
                        operation="get_realtime_quote",
                        success=True,
                        latency_ms=int((time.time() - attempt_start) * 1000),
                        fallback_to=fallback_to if primary_quote is None and self._quote_needs_supplement(quote) else None,
                        record_count=1,
                    )
                    if primary_quote is None:
                        # First successful source becomes primary
                        primary_quote = quote
                        primary_fallback_from = failed_sources[0] if failed_sources else None
                        logger.info(f"[实时行情] {stock_code} 成功获取 (来源: {source})")
                        # If all key supplementary fields are present, return early
                        if return_on_first or not self._quote_needs_supplement(primary_quote):
                            return self._enrich_realtime_quote(
                                primary_quote,
                                fallback_from=primary_fallback_from,
                                realtime_cache_ttl=getattr(config, "realtime_cache_ttl", None),
                            )
                        # Otherwise, continue to try later sources for missing fields
                        logger.debug(f"[实时行情] {stock_code} 部分字段缺失，尝试从后续数据源补充")
                        supplement_attempts = 0
                    else:
                        # Supplement missing fields from this source (limit attempts)
                        supplement_attempts += 1
                        if supplement_attempts > 1:
                            logger.debug(f"[实时行情] {stock_code} 补充尝试已达上限，停止继续")
                            break
                        merged = self._merge_quote_fields(primary_quote, quote)
                        if merged:
                            logger.info(f"[实时行情] {stock_code} 从 {source} 补充了缺失字段: {merged}")
                        # Stop supplementing once all key fields are filled
                        if not self._quote_needs_supplement(primary_quote):
                            break
                else:
                    record_provider_run(
                        data_type="realtime_quote",
                        provider=provider_name,
                        operation="get_realtime_quote",
                        success=False,
                        latency_ms=int((time.time() - attempt_start) * 1000),
                        error_type="empty",
                        error_message="empty or incomplete quote",
                        fallback_to=fallback_to,
                        record_count=0,
                    )
                    if primary_quote is None:
                        failed_sources.append(source)

            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_msg = f"[{source}] 失败: {str(e)}"
                error_type, error_reason = summarize_exception(e)
                record_provider_run(
                    data_type="realtime_quote",
                    provider=getattr(fetcher, "name", source),
                    operation="get_realtime_quote",
                    success=False,
                    latency_ms=int((time.time() - attempt_start) * 1000),
                    error_type=error_type,
                    error_message=error_reason,
                    fallback_to=fallback_to,
                )
                logger.info(f"[实时行情] {stock_code} {error_msg}，继续尝试下一个数据源")
                errors.append(error_msg)
                if primary_quote is None:
                    failed_sources.append(source)
                continue

        # Return primary even if some fields are still missing
        if primary_quote is not None:
            return self._enrich_realtime_quote(
                primary_quote,
                fallback_from=primary_fallback_from,
                realtime_cache_ttl=getattr(config, "realtime_cache_ttl", None),
            )

        # 所有数据源都失败，返回 None（降级兜底）
        if log_final_failure:
            if errors:
                logger.info(f"[实时行情] {stock_code} 所有数据源均失败: {'; '.join(errors)}")
            else:
                logger.info(f"[实时行情] {stock_code} 无可用数据源")

        return None

    # Fields worth supplementing from secondary sources when the primary
    # source returns None for them. Ordered by importance.
    _SUPPLEMENT_FIELDS = [
        'volume_ratio', 'turnover_rate',
        'pe_ratio', 'pb_ratio', 'total_mv', 'circ_mv',
        'amplitude',
    ]

    @classmethod
    def _quote_needs_supplement(cls, quote) -> bool:
        """Check if any key supplementary field is still None."""
        for f in cls._SUPPLEMENT_FIELDS:
            if getattr(quote, f, None) is None:
                return True
        return False

    @classmethod
    def _merge_quote_fields(cls, primary, secondary) -> list:
        """
        Copy non-None fields from *secondary* into *primary* where
        *primary* has None. Returns list of field names that were filled.
        """
        filled = []
        for f in cls._SUPPLEMENT_FIELDS:
            if getattr(primary, f, None) is None:
                val = getattr(secondary, f, None)
                if val is not None:
                    setattr(primary, f, val)
                    filled.append(f)
        return filled

    def _longbridge_preferred(self, capability: str = "realtime_quote") -> bool:
        """Return True when Longbridge keys are configured and available.

        When True, non-A-share routing (US & HK) uses Longbridge as the
        primary data source with Yfinance/AkShare as fallback.
        """
        return self._get_fetcher_by_name(
            "LongbridgeFetcher",
            capability=capability,
        ) is not None

    def _try_fetcher_quote(self, stock_code: str, fetcher_name: str, **kw):
        """Try to get a realtime quote from a named fetcher; returns quote or None."""
        fetcher = self._get_fetcher_by_name(fetcher_name, capability="realtime_quote")
        if fetcher is None or not hasattr(fetcher, 'get_realtime_quote'):
            record_provider_run(
                data_type="realtime_quote",
                provider=fetcher_name,
                operation="get_realtime_quote",
                success=False,
                error_type="unavailable",
                error_message="fetcher unavailable",
            )
            return None
        attempt_start = time.time()
        try:
            record_provider_run_started(
                data_type="realtime_quote",
                provider=fetcher.name,
                operation="get_realtime_quote",
            )
            q = self._call_fetcher_method(fetcher, 'get_realtime_quote', stock_code, **kw)
            if q is not None and q.has_basic_data():
                record_provider_run(
                    data_type="realtime_quote",
                    provider=fetcher.name,
                    operation="get_realtime_quote",
                    success=True,
                    latency_ms=int((time.time() - attempt_start) * 1000),
                    record_count=1,
                )
                return q
            record_provider_run(
                data_type="realtime_quote",
                provider=fetcher.name,
                operation="get_realtime_quote",
                success=False,
                latency_ms=int((time.time() - attempt_start) * 1000),
                error_type="empty",
                error_message="empty or incomplete quote",
                record_count=0,
            )
        except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
            error_type, error_reason = summarize_exception(e)
            record_provider_run(
                data_type="realtime_quote",
                provider=fetcher.name,
                operation="get_realtime_quote",
                success=False,
                latency_ms=int((time.time() - attempt_start) * 1000),
                error_type=error_type,
                error_message=error_reason,
            )
            logger.debug(f"[实时行情] {stock_code} {fetcher_name} 获取失败: {e}")
        return None

    def _supplement_quote(self, stock_code: str, primary_quote, fetcher_name: str, **kw):
        """Supplement *primary_quote* with data from *fetcher_name*.

        If *primary_quote* is None, try *fetcher_name* as the sole source.
        Returns the (potentially enriched) quote, or None.
        """
        if primary_quote is not None:
            if not self._quote_needs_supplement(primary_quote):
                return primary_quote
            try:
                secondary = self._try_fetcher_quote(stock_code, fetcher_name, **kw)
                if secondary is not None:
                    filled = self._merge_quote_fields(primary_quote, secondary)
                    if filled:
                        logger.info(f"[实时行情] {stock_code} 从 {fetcher_name} 补充了: {filled}")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug(f"[实时行情] {stock_code} {fetcher_name} 补充失败: {e}")
            return primary_quote

        q = self._try_fetcher_quote(stock_code, fetcher_name, **kw)
        if q is not None:
            logger.info(f"[实时行情] {stock_code} 从 {fetcher_name} 获取成功 (独立数据源)")
        return q

    def _supplement_from_longbridge(self, stock_code: str, primary_quote):
        """Shortcut kept for backward-compat with A-share general loop."""
        return self._supplement_quote(stock_code, primary_quote, "LongbridgeFetcher")

    def get_chip_distribution(self, stock_code: str):
        """
        获取筹码分布数据（带熔断和多数据源降级）

        策略：
        1. 检查配置开关
        2. 检查熔断器状态
        3. 依次尝试多个数据源：数据源优先级与获取daily的数据优先级一致
        4. 所有数据源失败则返回 None（降级兜底）

        Args:
            stock_code: 股票代码

        Returns:
            ChipDistribution 对象，失败则返回 None
        """
        # Normalize code (strip SH/SZ prefix etc.)
        stock_code = normalize_stock_code(stock_code)

        from src.config import get_config

        from .realtime_types import get_chip_circuit_breaker

        config = get_config()

        # 如果筹码分布功能被禁用，直接返回 None
        if not config.enable_chip_distribution:
            logger.debug(f"[筹码分布] 功能已禁用，跳过 {stock_code}")
            return None

        circuit_breaker = get_chip_circuit_breaker()

        candidate_fetchers = []
        # 直接遍历管理器已经按 priority 排好序的数据源列表
        for fetcher in self._get_fetchers_snapshot():
            # 只处理实现了筹码分布逻辑的数据源
            if not hasattr(fetcher, 'get_chip_distribution'):
                continue

            fetcher_name = fetcher.name
            # 动态生成熔断器的 key，例如 "TushareFetcher" -> "tushare_chip"
            source_key = f"{fetcher_name.replace('Fetcher', '').lower()}_chip"

            # 检查熔断器状态
            if not circuit_breaker.is_available(source_key):
                logger.debug(f"[熔断] {fetcher_name} 筹码接口处于熔断状态，尝试下一个")
                continue

            candidate_fetchers.append((fetcher, fetcher_name, source_key))

        for index, (fetcher, fetcher_name, source_key) in enumerate(candidate_fetchers):
            fallback_to = (
                candidate_fetchers[index + 1][1]
                if index + 1 < len(candidate_fetchers)
                else None
            )
            attempt_start = time.time()
            try:
                record_provider_run_started(
                    data_type="chip",
                    provider=fetcher_name,
                    operation="get_chip_distribution",
                )
                chip = self._call_fetcher_method(fetcher, 'get_chip_distribution', stock_code)
                latency_ms = int((time.time() - attempt_start) * 1000)
                if _is_meaningful_chip_distribution(chip):
                    record_provider_run(
                        data_type="chip",
                        provider=fetcher_name,
                        operation="get_chip_distribution",
                        success=True,
                        latency_ms=latency_ms,
                        record_count=1,
                    )
                    circuit_breaker.record_success(source_key)
                    logger.info(f"[筹码分布] {stock_code} 成功获取 (来源: {fetcher_name})")
                    return chip
                else:
                    record_provider_run(
                        data_type="chip",
                        provider=fetcher_name,
                        operation="get_chip_distribution",
                        success=False,
                        latency_ms=latency_ms,
                        error_type="empty",
                        error_message="empty or incomplete chip distribution",
                        fallback_to=fallback_to,
                        record_count=0,
                    )
                    if chip is not None:
                        logger.warning(
                            "[筹码分布] %s 返回字段不完整或占位值，继续尝试下一个数据源",
                            fetcher_name,
                        )
                    # 空结果或占位结果：释放 HALF_OPEN 探测名额，避免卡死
                    circuit_breaker.record_inconclusive(source_key)
            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_type, error_reason = summarize_exception(e)
                record_provider_run(
                    data_type="chip",
                    provider=fetcher_name,
                    operation="get_chip_distribution",
                    success=False,
                    latency_ms=int((time.time() - attempt_start) * 1000),
                    error_type=error_type,
                    error_message=error_reason,
                    fallback_to=fallback_to,
                )
                logger.warning(f"[筹码分布] {fetcher_name} 获取 {stock_code} 失败: {e}")
                circuit_breaker.record_failure(source_key, str(e))
                continue

        logger.warning(f"[筹码分布] {stock_code} 所有数据源均失败，尝试本地K线估算兜底")
        last_attempted_provider = candidate_fetchers[-1][1] if candidate_fetchers else None
        estimate_start = time.time()
        estimate_reason: Dict[str, str] = {}
        estimated = self._estimate_chip_from_local_kline(stock_code, reason_out=estimate_reason)
        estimate_latency_ms = int((time.time() - estimate_start) * 1000)
        if _is_meaningful_chip_distribution(estimated):
            # 兜底成功同样要上报诊断，否则界面只显示远端源“失败”，与实际已拿到估算筹码不一致
            record_provider_run(
                data_type="chip",
                provider="LocalKlineEstimate",
                operation="estimate_chip_from_kline",
                success=True,
                latency_ms=estimate_latency_ms,
                fallback_from=last_attempted_provider,
                record_count=1,
            )
            logger.info(f"[筹码分布] {stock_code} 已使用本地K线估算结果兜底")
        else:
            # 兜底失败也必须上报，否则拓扑只剩「远端失败」，看不出估算为何也没产出
            record_provider_run(
                data_type="chip",
                provider="LocalKlineEstimate",
                operation="estimate_chip_from_kline",
                success=False,
                latency_ms=estimate_latency_ms,
                error_type="estimate_failed",
                error_message=estimate_reason.get("reason") or "本地日线估算未产出有效筹码",
                fallback_from=last_attempted_provider,
                record_count=0,
            )
            logger.warning(
                "[筹码分布] %s 本地K线估算兜底同样失败：%s",
                stock_code,
                estimate_reason.get("reason") or "未知原因",
            )
        return estimated

    @staticmethod
    def _load_local_daily_bars(
        stock_code: str,
        limit: int = 200,
        min_rows: int = 5,
    ) -> "Optional[Tuple[List[float], List[float], List[float], List[float], List[float], List[Any]]]":
        """读取本地日线（旧→新），返回 (open, close, high, low, volume, turnover)。

        优先全市场日线仓库 data/warehouse.duckdb 的 daily_bars（毫秒级、覆盖全市场、
        自带真实换手率 turnover_rate）；仓库不可用或该股缺失时回退 SQLite stock_daily
        （无换手率字段，返回 None 序列 → 算法退回量比近似）。无有效数据返回 None。

        min_rows: 有效根数下限（默认 5，CYQ 估算下限）。传 1 可拿到「实际有多少根」，
        供调用方区分「仓库完全无此股数据」与「新股仅 N 个交易日」。
        """
        window = max(5, int(limit))

        # ── 1. 优先：本地全市场日线仓库（duckdb，191 万行量级，毫秒级） ──
        try:

            warehouse_path = Path(__file__).resolve().parent.parent / "data" / "warehouse.duckdb"
            if warehouse_path.is_file():
                connection = open_duckdb_readonly(str(warehouse_path))
                try:
                    rows = connection.execute(
                        """
                        SELECT open, close, high, low, volume, turnover_rate
                        FROM daily_bars
                        WHERE code = ?
                        ORDER BY trade_date DESC
                        LIMIT ?
                        """,
                        [stock_code, window],
                    ).fetchall()
                finally:
                    connection.close()
                if rows:
                    prepared = _prepare_local_daily_rows(list(reversed(rows)), min_rows=min_rows)
                    if prepared is not None:
                        return prepared
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug("[筹码估算] %s 读取本地日线仓库失败，回退 SQLite: %s", stock_code, exc)

        # ── 2. 回退：SQLite stock_daily ──
        try:
            from datetime import date, timedelta

            from src.storage import DatabaseManager

            db = DatabaseManager.get_instance()
            today = date.today()
            bars = db.get_data_range(stock_code, today - timedelta(days=window * 2), today)
            if not bars:
                return None
            rows = []
            for bar in list(bars)[-window:]:
                rows.append((
                    getattr(bar, "open", None),
                    getattr(bar, "close", None) or getattr(bar, "closing_price", None),
                    getattr(bar, "high", None),
                    getattr(bar, "low", None),
                    getattr(bar, "volume", None),
                    None,
                ))
            return _prepare_local_daily_rows(rows, min_rows=min_rows)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug("[筹码估算] %s 读取 SQLite 日线失败: %s", stock_code, exc)
            return None

    def _estimate_chip_from_local_kline(
        self,
        stock_code: str,
        reason_out: "Optional[Dict[str, str]]" = None,
    ) -> "Optional[ChipDistribution]":
        """
        当所有远程筹码接口均不可用时，基于本地日线数据进行估算。

        数据来源优先级：
        1. 全市场日线仓库 data/warehouse.duckdb（daily_bars：毫秒级、覆盖全市场、
           含真实换手率 turnover_rate）——远端筹码接口被风控时这是唯一可靠兜底；
        2. 回退 SQLite stock_daily（DatabaseManager.get_data_range）。

        2026-10-02 升级：忠实复刻东方财富 CYQ 筹码算法（akshare stock_cyq_em 内嵌
        JS），以「每价位筹码堆叠 + 换手率衰减」替代原先的「收盘价加权平均」：
        - 最近 120 根日K，150 个价位桶，按 (open+close+high+low)/4 为峰做上下三角叠加
        - 旧筹码按日换手率衰减（优先仓库真实 turnover_rate，缺失时按量比近似）
        - avg_cost=中位成本（50% 筹码分位），获利比例=现价下方筹码占比，
          90/70 区间与集中度按东财 computePercentChips 公式
        注意：这是估算值，会在 source 字段注明 'estimated_from_kline'。
        """
        from .realtime_types import ChipDistribution
        try:
            from datetime import date

            today = date.today()
            # min_rows=1：先拿到「实际有多少根」，以便区分「仓库完全无此股」与
            # 「新股仅几个交易日」（后者原先统一报 0 根，看不出真实原因）
            bars = self._load_local_daily_bars(stock_code, min_rows=1)
            bar_count = len(bars[0]) if bars else 0
            if bar_count < 5:
                if reason_out is not None:
                    reason_out["reason"] = (
                        f"本地日线仅 {bar_count} 根（CYQ 估算需 ≥5 根），无法估算筹码"
                        if bar_count
                        else "本地日线仓库无该股数据（0 根），无法估算筹码"
                    )
                logger.debug(f"[筹码估算] {stock_code} 本地K线不足（{bar_count} 根），跳过估算")
                return None

            opens, closes, highs, lows, volumes, turnovers = bars
            result = estimate_cyq_distribution(
                opens, closes, highs, lows, volumes, turnovers=turnovers,
            )
            if result is None:
                if reason_out is not None:
                    reason_out["reason"] = "本地日线价格区间无效，无法估算筹码"
                logger.debug(f"[筹码估算] {stock_code} 价格区间无效，跳过估算")
                return None
            yrange, xdata, total_chips = result
            accuracy = max(0.01, (yrange[-1] - yrange[0]) / (max(1, len(yrange)) - 1))
            minprice = yrange[0]
            current_price = closes[-1]

            # 获利比例：现价以下（≤现价）的筹码占比（东财 getBenefitPart）
            profit_ratio = sum(
                x for i, x in enumerate(xdata) if minprice + i * accuracy <= current_price
            ) / total_chips

            # 中位成本 / 90% / 70% 区间与集中度（东财 computePercentChips）
            avg_cost = _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, total_chips * 0.5)
            cost_90_low = _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, total_chips * 0.05)
            cost_90_high = _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, total_chips * 0.95)
            cost_70_low = _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, total_chips * 0.15)
            cost_70_high = _cyq_get_cost_by_chip(xdata, yrange, accuracy, minprice, total_chips * 0.85)
            concentration_90 = 0.0 if (cost_90_low + cost_90_high) == 0 else \
                (cost_90_high - cost_90_low) / (cost_90_low + cost_90_high)
            concentration_70 = 0.0 if (cost_70_low + cost_70_high) == 0 else \
                (cost_70_high - cost_70_low) / (cost_70_low + cost_70_high)

            chip = ChipDistribution(
                code=stock_code,
                date=str(today),
                source="estimated_from_kline",
                profit_ratio=round(min(1.0, max(0.0, profit_ratio)), 4),
                avg_cost=round(float(avg_cost), 2),
                cost_90_low=round(float(cost_90_low), 2),
                cost_90_high=round(float(cost_90_high), 2),
                concentration_90=round(float(concentration_90), 4),
                cost_70_low=round(float(cost_70_low), 2),
                cost_70_high=round(float(cost_70_high), 2),
                concentration_70=round(float(concentration_70), 4),
                main_force_trend="neutral",
                main_force_desc=(
                    "东方财富同款CYQ算法基于本地日线仓库估算（真实换手率衰减），"
                    "未含主力资金明细，动向中性"
                    + (
                        f"；仅 {len(closes)} 根日线，样本偏少、估算精度有限"
                        if len(closes) < 60
                        else ""
                    )
                ),
                main_force_score=0.0,
            )
            logger.info(
                f"[筹码估算] {stock_code} 本地K线估算成功（{len(closes)}根K线, 东财CYQ算法）: "
                f"获利比例={chip.profit_ratio:.1%}, 平均成本={chip.avg_cost}, "
                f"90%区间=[{chip.cost_90_low},{chip.cost_90_high}], 90%集中度={chip.concentration_90:.2%}"
            )
            return chip
        except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
            if reason_out is not None:
                reason_out["reason"] = f"本地筹码估算异常：{e}"
            logger.debug(f"[筹码估算] {stock_code} 本地估算失败（fail-open）: {e}")
            return None


    def get_stock_name(self, stock_code: str, allow_realtime: bool = True) -> Optional[str]:
        """
        获取股票中文名称（自动切换数据源）

        尝试从多个数据源获取股票名称：
        1. 先从内存缓存中获取（如果有）
        2. 再尝试本地维护映射与 stocks.index.json 索引
        3. 然后按需查询实时行情
        4. 依次尝试各个数据源的 get_stock_name 方法

        Args:
            stock_code: 股票代码
            allow_realtime: Whether to query realtime quote first. Set False when
                caller only wants lightweight prefetch without triggering heavy
                realtime source calls.

        Returns:
            股票中文名称，所有数据源都失败则返回 None
        """
        raw_stock_code = (stock_code or "").strip()
        # Normalize code (strip SH/SZ prefix etc.)
        stock_code = normalize_stock_code(stock_code)
        static_name = STOCK_NAME_MAP.get(stock_code)

        # 1. 先检查缓存
        cached_name = self._get_cached_stock_name(stock_code)
        if cached_name is not None:
            return cached_name

        if is_meaningful_stock_name(static_name, stock_code):
            return self._cache_stock_name(stock_code, static_name) or static_name

        index_name = get_index_stock_name(stock_code)
        if is_meaningful_stock_name(index_name, stock_code):
            return self._cache_stock_name(stock_code, index_name) or index_name

        # 2. 尝试从实时行情中获取（最快，可按需禁用）
        if allow_realtime:
            quote = self.get_realtime_quote(raw_stock_code or stock_code, log_final_failure=False)
            if quote and hasattr(quote, 'name') and is_meaningful_stock_name(getattr(quote, 'name', ''), stock_code):
                name = quote.name
                self._cache_stock_name(stock_code, name)
                logger.info(f"[股票名称] 从实时行情获取: {stock_code} -> {name}")
                return name

        # 3. 依次尝试各个数据源
        from .akshare_fetcher import _is_us_code
        is_us = _is_us_code(stock_code)
        _US_CAPABLE_FETCHERS = {"YfinanceFetcher", "LongbridgeFetcher", "FinnhubFetcher", "AlphaVantageFetcher"}
        for fetcher in self._get_fetchers_snapshot():
            if not hasattr(fetcher, 'get_stock_name'):
                continue
            if is_us and fetcher.name not in _US_CAPABLE_FETCHERS:
                continue
            if not self._is_fetcher_available(fetcher, capability="stock_name"):
                continue
            if not self._aux_source_available(fetcher):
                continue
            try:
                name = self._call_fetcher_method(fetcher, 'get_stock_name', stock_code)
                if is_meaningful_stock_name(name, stock_code):
                    self._note_aux_source_success(fetcher)
                    self._cache_stock_name(stock_code, name)
                    logger.info(f"[股票名称] 从 {fetcher.name} 获取: {stock_code} -> {name}")
                    return name
            except (RateLimitError, DataSourceUnavailableError) as e:
                # 审计 M13：源级故障（限流/不可用）记入辅助链路熔断
                self._note_aux_source_failure(fetcher, str(e))
                logger.debug(f"[股票名称] {fetcher.name} 获取失败: {e}")
                continue
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug(f"[股票名称] {fetcher.name} 获取失败: {e}")
                continue

        # 4. 所有数据源都失败
        logger.warning(f"[股票名称] 所有数据源都无法获取 {stock_code} 的名称")
        return ""

    def get_belong_boards(self, stock_code: str) -> List[Dict[str, Any]]:
        """
        Get stock membership boards through capability probing.

        Keep this at manager layer to avoid changing BaseFetcher abstraction.
        """
        stock_code = normalize_stock_code(stock_code)
        if _market_tag(stock_code) != "cn":
            return []
        candidate_fetchers = [
            fetcher
            for fetcher in self._fetchers
            if hasattr(fetcher, "get_belong_board")
        ]
        for index, fetcher in enumerate(candidate_fetchers):
            fallback_to = (
                candidate_fetchers[index + 1].name
                if index + 1 < len(candidate_fetchers)
                else None
            )
            if not self._aux_source_available(fetcher):
                continue
            start = time.time()
            try:
                record_provider_run_started(
                    data_type="belong_boards",
                    provider=fetcher.name,
                    operation="get_belong_board",
                )
                raw_data = fetcher.get_belong_board(stock_code)
                boards = self._normalize_belong_boards(raw_data)
                if boards:
                    self._note_aux_source_success(fetcher)
                    record_provider_run(
                        data_type="belong_boards",
                        provider=fetcher.name,
                        operation="get_belong_board",
                        success=True,
                        latency_ms=int((time.time() - start) * 1000),
                        record_count=len(boards),
                    )
                    logger.info(f"[{fetcher.name}] 获取所属板块成功: {stock_code}, count={len(boards)}")
                    return boards
                record_provider_run(
                    data_type="belong_boards",
                    provider=fetcher.name,
                    operation="get_belong_board",
                    success=False,
                    latency_ms=int((time.time() - start) * 1000),
                    error_type="empty",
                    error_message="empty belong boards",
                    fallback_to=fallback_to,
                    record_count=0,
                )
            except (RateLimitError, DataSourceUnavailableError) as e:
                # 审计 M13：源级故障记入辅助链路熔断
                self._note_aux_source_failure(fetcher, str(e))
                error_type, error_reason = summarize_exception(e)
                record_provider_run(
                    data_type="belong_boards",
                    provider=fetcher.name,
                    operation="get_belong_board",
                    success=False,
                    latency_ms=int((time.time() - start) * 1000),
                    error_type=error_type,
                    error_message=error_reason,
                    fallback_to=fallback_to,
                )
                logger.debug(f"[{fetcher.name}] 获取所属板块失败: {e}")
                continue
            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_type, error_reason = summarize_exception(e)
                record_provider_run(
                    data_type="belong_boards",
                    provider=fetcher.name,
                    operation="get_belong_board",
                    success=False,
                    latency_ms=int((time.time() - start) * 1000),
                    error_type=error_type,
                    error_message=error_reason,
                    fallback_to=fallback_to,
                )
                logger.debug(f"[{fetcher.name}] 获取所属板块失败: {e}")
                continue
        return []

    def prefetch_stock_names(self, stock_codes: List[str], use_bulk: bool = False) -> None:
        """
        Pre-fetch stock names into cache before parallel analysis (Issue #455).

        When use_bulk=False, only calls get_stock_name per code (no get_stock_list),
        avoiding full-market fetch. Sequential execution to avoid rate limits.

        Args:
            stock_codes: Stock codes to prefetch.
            use_bulk: If True, may use get_stock_list (full fetch). Default False.
        """
        if not stock_codes:
            return
        stock_codes = [normalize_stock_code(c) for c in stock_codes]
        if use_bulk:
            self.batch_get_stock_names(stock_codes)
            return
        for code in stock_codes:
            # Skip realtime lookup to avoid triggering expensive full-market quote
            # requests during the prefetch phase.
            self.get_stock_name(code, allow_realtime=False)

    def batch_get_stock_names(self, stock_codes: List[str]) -> Dict[str, str]:
        """
        批量获取股票中文名称

        先尝试从支持批量查询的数据源获取股票列表，
        然后再逐个查询缺失的股票名称。

        Args:
            stock_codes: 股票代码列表

        Returns:
            {股票代码: 股票名称} 字典
        """
        result = {}
        missing_codes = set(stock_codes)

        # 1. 先检查缓存
        self._ensure_concurrency_guards()
        with self._stock_name_cache_lock:
            for code in stock_codes:
                cached_name = self._stock_name_cache.get(code)
                if cached_name is not None:
                    result[code] = cached_name
                    missing_codes.discard(code)

        if not missing_codes:
            return result

        # 2. 尝试批量获取股票列表
        for fetcher in self._get_fetchers_snapshot():
            if not hasattr(fetcher, 'get_stock_list') or not missing_codes:
                continue
            if not self._is_fetcher_available(fetcher, capability="stock_list"):
                continue
            if not self._aux_source_available(fetcher):
                continue
            try:
                stock_list = self._call_fetcher_method(fetcher, 'get_stock_list')
                if stock_list is not None and not stock_list.empty:
                    self._note_aux_source_success(fetcher)
                    cache_updates: Dict[str, str] = {}
                    for _, row in stock_list.iterrows():
                        code = row.get('code')
                        name = row.get('name')
                        if code and name:
                            cache_updates[code] = name
                            if code in missing_codes:
                                result[code] = name
                                missing_codes.discard(code)

                    if cache_updates:
                        with self._stock_name_cache_lock:
                            self._stock_name_cache.update(cache_updates)

                    if not missing_codes:
                        break

                    logger.info(f"[股票名称] 从 {fetcher.name} 批量获取完成，剩余 {len(missing_codes)} 个待查")
            except (RateLimitError, DataSourceUnavailableError) as e:
                # 审计 M13：源级故障记入辅助链路熔断
                self._note_aux_source_failure(fetcher, str(e))
                logger.debug(f"[股票名称] {fetcher.name} 批量获取失败: {e}")
                continue
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug(f"[股票名称] {fetcher.name} 批量获取失败: {e}")
                continue

        # 3. 逐个获取剩余的
        for code in list(missing_codes):
            name = self.get_stock_name(code)
            if name:
                result[code] = name
                missing_codes.discard(code)

        logger.info(f"[股票名称] 批量获取完成，成功 {len(result)}/{len(stock_codes)}")
        return result

    def _load_indices_snapshot(self, key: str) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
        """读取本地指数快照；超龄/损坏返回 None。"""
        path = self.__class__._main_indices_snapshot_path
        try:
            if not path.is_file():
                return None
            payload = json.loads(path.read_text(encoding="utf-8"))
            fetched_at = payload.get("fetched_at")
            rows = ((payload.get("regions") or {}).get(key)) or []
            if not fetched_at or not rows:
                return None
            # 丢弃退化占位行（仅 code 无行情），避免污染下游 MarketIndex 组装
            rows = [r for r in rows if self._is_valid_index_row(r)]
            if not rows:
                return None
            age_hours = (datetime.now().timestamp() - datetime.fromisoformat(fetched_at).timestamp()) / 3600.0
            if age_hours > self.__class__._MAIN_INDICES_SNAPSHOT_MAX_AGE_HOURS:
                logger.warning(
                    "[指数行情] 快照超龄拒绝 region=%s fetched_at=%s age=%.1fh",
                    key, fetched_at, age_hours,
                )
                return None
            return fetched_at, [dict(r) for r in rows]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[指数行情] 快照读取失败 region=%s error=%s", key, exc)
            return None

    def _save_indices_snapshot(self, key: str, rows: List[Dict[str, Any]]) -> None:
        """把最近一次成功的指数行情写入本地快照（write-through）。"""
        path = self.__class__._main_indices_snapshot_path
        try:
            payload: Dict[str, Any] = {}
            if path.is_file():
                try:
                    payload = json.loads(path.read_text(encoding="utf-8")) or {}
                except Exception:  # noqa: BLE001
                    payload = {}
            payload["fetched_at"] = datetime.now().isoformat(timespec="seconds")
            valid_rows = [dict(r) for r in rows if self._is_valid_index_row(r)]
            payload.setdefault("regions", {})[key] = valid_rows
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[指数行情] 快照写入失败 region=%s error=%s", key, exc)

    @staticmethod
    def _is_valid_index_row(row: Dict[str, Any]) -> bool:
        """指数行情行有效性：必须含名称且最新价可解析为数值（拒绝仅 code 的退化行）。"""
        try:
            return bool(row.get("name")) and float(row.get("current")) is not None
        except (TypeError, ValueError):
            return False

    def get_main_indices(self, region: str = "cn", *, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """获取主要指数实时行情（自动切换数据源 + 本地 TTL 缓存缓解限流）。

        数据源全部失败时回退最近一次成功快照（72h 内），并给行附加
        source=snapshot / fetched_at 标记，供报告层标注数据滞后。
        """
        key = str(region or "cn")
        now = time.monotonic()
        with self.__class__._main_indices_cache_lock:
            cached = self.__class__._main_indices_cache.get(key)
            if not force_refresh and cached and cached[0] > now:
                logger.debug("[指数行情] 命中本地缓存 region=%s", key)
                return [dict(r) for r in cached[1]]

        data: List[Dict[str, Any]] = []
        if region == "cn":
            tickflow_fetcher = self._get_tickflow_fetcher()
            if tickflow_fetcher is not None:
                try:
                    data = tickflow_fetcher.get_main_indices(region=region)
                    if data:
                        logger.info("[TickFlowFetcher] 获取指数行情成功")
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                    logger.warning(f"[TickFlowFetcher] 获取指数行情失败: {e}")

        if not data:
            for fetcher in self._fetchers:
                if region == "cn" and fetcher.name == "TickFlowFetcher":
                    continue
                if not self._aux_source_available(fetcher):
                    continue
                try:
                    fetched = fetcher.get_main_indices(region=region)
                    if fetched:
                        self._note_aux_source_success(fetcher)
                        data = fetched
                        logger.info(f"[{fetcher.name}] 获取指数行情成功")
                        break
                except (RateLimitError, DataSourceUnavailableError) as e:
                    # 审计 M13：源级故障记入辅助链路熔断
                    self._note_aux_source_failure(fetcher, str(e))
                    logger.warning(f"[{fetcher.name}] 获取指数行情失败: {e}")
                    continue
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                    logger.warning(f"[{fetcher.name}] 获取指数行情失败: {e}")
                    continue

        # 丢弃退化占位行（仅 code 无行情）；过滤后为空视为无数据，走快照兜底
        data = [r for r in data if self._is_valid_index_row(r)]
        fallback_from_snapshot = False
        if data:
            ttl = (
                self.__class__._MAIN_INDICES_CACHE_TTL_TRADING_SECONDS
                if region == "cn" and _cn_is_trading_session()
                else self.__class__._MAIN_INDICES_CACHE_TTL_IDLE_SECONDS
            )
            self._save_indices_snapshot(key, data)
        else:
            snapshot = self._load_indices_snapshot(key)
            if snapshot is not None:
                fetched_at, rows = snapshot
                logger.warning(
                    "[指数行情] action=snapshot_fallback region=%s fetched_at=%s",
                    key, fetched_at,
                )
                for row in rows:
                    row.setdefault("source", "snapshot")
                    row.setdefault("fetched_at", fetched_at)
                data = rows
                fallback_from_snapshot = True
                ttl = self.__class__._MAIN_INDICES_SNAPSHOT_CACHE_TTL_SECONDS
            else:
                ttl = self.__class__._MAIN_INDICES_EMPTY_CACHE_TTL_SECONDS
        cached_rows = [dict(r) for r in data]
        if fallback_from_snapshot:
            logger.info(
                "[指数行情] action=snapshot_fallback cached region=%s rows=%d ttl=%.0fs",
                key, len(cached_rows), ttl,
            )
        with self.__class__._main_indices_cache_lock:
            self.__class__._main_indices_cache[key] = (time.monotonic() + ttl, cached_rows)
        return cached_rows

    @classmethod
    def clear_main_indices_cache_for_tests(cls) -> None:
        with cls._main_indices_cache_lock:
            cls._main_indices_cache.clear()

    @staticmethod
    def _market_stats_from_pool(*, purpose: str = "unspecified") -> Optional[Dict[str, Any]]:
        """用共享股票池聚合市场统计（只读、不抓数）；覆盖不足返回 None 交回实时源。"""
        try:
            from src.services.stock_pool import aggregate_market_snapshot

            started_at = time.monotonic()
            stats = aggregate_market_snapshot()
            elapsed = time.monotonic() - started_at
        except Exception as exc:  # noqa: BLE001 - 聚合失败只是少一次尝试
            logger.warning("[MarketStats] action=pool_failed purpose=%s error=%s", purpose, exc)
            return None
        if not stats:
            logger.info(
                "[MarketStats] action=pool_insufficient purpose=%s（覆盖不足，回落实时源）", purpose)
            return None
        logger.info(
            "[MarketStats] action=provider_success purpose=%s provider=StockPool "
            "fresh=%s up=%s down=%s limit_up=%s elapsed=%.3fs",
            purpose, stats.get("pool_fresh"), stats.get("up_count"), stats.get("down_count"),
            stats.get("limit_up_count"), elapsed,
        )
        return stats

    def get_market_stats(self, *, purpose: str = "unspecified", force_refresh: bool = False) -> Dict[str, Any]:
        """获取市场涨跌统计（自动切换数据源 + 本地 TTL 缓存缓解限流）。"""
        logger.info("[MarketStats] component=market_stats action=start purpose=%s", purpose)
        # 按中国自然日缓存：盘中短 TTL 保新鲜，非交易时段长 TTL 保留上一交易日快照（开盘前研判直接用）
        key = datetime.now(_CN_TZ).strftime("%Y-%m-%d")
        now = time.monotonic()
        with self.__class__._market_stats_cache_lock:
            cached = self.__class__._market_stats_cache.get(key)
            if not force_refresh and cached and cached[0] > now:
                logger.debug("[MarketStats] 命中本地缓存 date=%s", key)
                return dict(cached[1])

        data: Dict[str, Any] = {}
        # 这些 purpose 走「共享池聚合」：只读一次 SQLite，不触发全市场快照抓取。
        # 分钟级盯盘每 5 分钟取一次市场情绪，而全市场抓取实测 1~2 分钟（akshare 分页 59 页），
        # 是整条链上最重的一段；池子本来就在按 10 分钟刷新，直接聚合即可。
        # 聚合覆盖不足时返回 None → 下面照旧回落实时源（行为不变，只是多了一次尝试）。
        if purpose in _POOL_MARKET_STATS_PURPOSES:
            data = self._market_stats_from_pool(purpose=purpose) or {}
        tickflow_fetcher = self._get_tickflow_fetcher()
        if tickflow_fetcher is not None:
            started_at = time.monotonic()
            try:
                data = tickflow_fetcher.get_market_stats()
                elapsed = time.monotonic() - started_at
                if data:
                    logger.info(
                        "[MarketStats] component=market_stats action=provider_success "
                        "purpose=%s provider=TickFlowFetcher elapsed=%.2fs",
                        purpose,
                        elapsed,
                    )
                else:
                    logger.info(
                        "[MarketStats] component=market_stats action=provider_empty "
                        "purpose=%s provider=TickFlowFetcher elapsed=%.2fs",
                        purpose,
                        elapsed,
                    )
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                elapsed = time.monotonic() - started_at
                logger.warning(
                    "[MarketStats] component=market_stats action=provider_failed "
                    "purpose=%s provider=TickFlowFetcher elapsed=%.2fs error=%s",
                    purpose,
                    elapsed,
                    e,
                )

        if not data:
            for fetcher in self._fetchers:
                if fetcher.name == "TickFlowFetcher":
                    continue
                if not self._aux_source_available(fetcher):
                    continue
                started_at = time.monotonic()
                try:
                    data = fetcher.get_market_stats()
                    elapsed = time.monotonic() - started_at
                    if data:
                        self._note_aux_source_success(fetcher)
                        logger.info(
                            "[MarketStats] component=market_stats action=provider_success "
                            "purpose=%s provider=%s elapsed=%.2fs",
                            purpose,
                            fetcher.name,
                            elapsed,
                        )
                        break
                    logger.info(
                        "[MarketStats] component=market_stats action=provider_empty "
                        "purpose=%s provider=%s elapsed=%.2fs",
                        purpose,
                        fetcher.name,
                        elapsed,
                    )
                except (RateLimitError, DataSourceUnavailableError) as e:
                    # 审计 M13：源级故障记入辅助链路熔断
                    self._note_aux_source_failure(fetcher, str(e))
                    elapsed = time.monotonic() - started_at
                    logger.warning(
                        "[MarketStats] component=market_stats action=provider_failed "
                        "purpose=%s provider=%s elapsed=%.2fs error=%s",
                        purpose,
                        fetcher.name,
                        elapsed,
                        e,
                    )
                    continue
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                    elapsed = time.monotonic() - started_at
                    logger.warning(
                        "[MarketStats] component=market_stats action=provider_failed "
                        "purpose=%s provider=%s elapsed=%.2fs error=%s",
                        purpose,
                        fetcher.name,
                        elapsed,
                        e,
                    )
                    continue

        data = data or {}
        if not data:
            logger.warning("[MarketStats] component=market_stats action=complete status=empty purpose=%s", purpose)

        # 口径对齐：非交易时段且日线仓库含目标日期时，以仓库（daily_bars）覆盖
        # 宽度/涨跌停/成交额，消除大盘复盘市场统计与日线仓库的历史矛盾（§10.28/10.29）。
        trading_session = _cn_is_trading_session()
        if not trading_session or data:
            try:
                from src.services.market_stats_alignment import align_market_stats
                aligned = align_market_stats(
                    data,
                    trade_date=datetime.now(_CN_TZ).strftime("%Y-%m-%d"),
                    trading_session=trading_session,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[MarketStats] component=market_stats action=align_failed purpose=%s error=%s",
                    purpose,
                    exc,
                )
            else:
                # 仅当对齐后具备真实涨跌统计（live 或仓库兜底）才采用；
                # 实时源全挂且仓库也无数据时保持空 {}，消费方按缺数据降级，避免误报 0 家上涨。
                if aligned.get("up_count") or aligned.get("down_count") or data:
                    data = aligned

        if data:
            ttl = (
                self.__class__._MARKET_STATS_CACHE_TTL_TRADING_SECONDS
                if _cn_is_trading_session()
                else self.__class__._MARKET_STATS_CACHE_TTL_IDLE_SECONDS
            )
            if purpose in _POOL_MARKET_STATS_PURPOSES:
                # 分钟级盯盘：同一份全市场统计多留一会儿，避免每 5 分钟重抓一次
                # （全市场快照实测 1~2 分钟，是这条链上最重的一段）。
                ttl = max(ttl, _intraday_market_stats_ttl_seconds())
                logger.info(
                    "[MarketStats] action=cache_ttl purpose=%s ttl=%.0fs", purpose, ttl)
        else:
            ttl = self.__class__._MARKET_STATS_EMPTY_CACHE_TTL_SECONDS
        cached_stats = dict(data)
        with self.__class__._market_stats_cache_lock:
            self.__class__._market_stats_cache[key] = (time.monotonic() + ttl, cached_stats)
        return cached_stats

    @classmethod
    def clear_market_stats_cache_for_tests(cls) -> None:
        with cls._market_stats_cache_lock:
            cls._market_stats_cache.clear()

    def warmup_market_snapshot(self, region: str = "cn") -> Dict[str, Any]:
        """开盘前预拉：提前填充全市场统计与主要指数本地缓存，缓解分析高峰远端限流。"""
        stats = self.get_market_stats(purpose="warmup")
        self.get_main_indices(region=region)
        return stats

    def _run_with_timeout(
        self,
        task: Callable[[], Any],
        timeout_seconds: float,
        task_name: str,
    ) -> Tuple[Optional[Any], Optional[str], int]:
        """
        Execute a task in a short-lived thread and enforce a timeout.

        Returns:
            (result, error, duration_ms)
        """
        start = time.time()
        timeout_value = max(0.0, timeout_seconds)
        if timeout_value <= 0:
            return None, f"{task_name} timeout", 0
        result_holder: Dict[str, Any] = {}
        error_holder: Dict[str, Exception] = {}

        if not self._fundamental_timeout_slots.acquire(blocking=False):
            return None, f"{task_name} timeout worker pool exhausted", int(timeout_value * 1000)

        def runner() -> None:
            try:
                result_holder["value"] = task()
            except Exception as exc:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_holder["value"] = exc
            finally:
                try:
                    self._fundamental_timeout_slots.release()
                except ValueError:
                    pass

        worker = Thread(target=runner, daemon=True, name=f"fundamental-{task_name}")
        try:
            worker.start()
        except Exception as exc:  # noqa: BLE001 - 信号量释放清理（审计 H3 第四批）
            try:
                self._fundamental_timeout_slots.release()
            except ValueError:
                pass
            return None, str(exc), int((time.time() - start) * 1000)
        worker.join(timeout=timeout_value)
        if worker.is_alive():
            return None, f"{task_name} timeout", int(timeout_value * 1000)
        if "value" in error_holder:
            return None, str(error_holder["value"]), int((time.time() - start) * 1000)
        return result_holder.get("value"), None, int((time.time() - start) * 1000)

    def _run_with_retry(
        self,
        task: Callable[[], Any],
        timeout_seconds: float,
        task_name: str,
    ) -> Tuple[Optional[Any], Optional[str], int]:
        """
        Execute a task with bounded budget and best-effort retries.

        Returns:
            (result, error, total_duration_ms)
        """
        config = self._get_fundamental_config()
        attempts = max(1, int(config.fundamental_retry_max))
        remaining_seconds = max(0.0, float(timeout_seconds))
        total_cost_ms = 0
        last_error: Optional[str] = None

        for _ in range(attempts):
            if remaining_seconds <= 0:
                break
            result, err, cost_ms = self._run_with_timeout(task, remaining_seconds, task_name)
            total_cost_ms += cost_ms
            remaining_seconds = max(0.0, remaining_seconds - cost_ms / 1000)
            if err is None:
                return result, None, total_cost_ms
            last_error = err
            if remaining_seconds <= 0:
                break

        return None, last_error, total_cost_ms

    def _get_fundamental_config(self):
        from src.config import get_config
        return get_config()

    @staticmethod
    def _normalize_source_chain(
        entries: Any,
        provider: str,
        result: str,
        duration_ms: int,
    ) -> List[Dict[str, Any]]:
        """Normalize free-form source chain entries to structured dict list."""
        if entries is None:
            return [{"provider": provider, "result": result, "duration_ms": duration_ms}]

        normalized: List[Dict[str, Any]] = []
        if not isinstance(entries, (list, tuple)):
            entries = [entries]

        for item in entries:
            if isinstance(item, dict):
                normalized.append({
                    "provider": str(item.get("provider") or provider),
                    "result": str(item.get("result") or result),
                    "duration_ms": int(item.get("duration_ms", duration_ms)),
                })
                continue

            if item is None:
                continue

            provider_name = str(item)
            normalized.append({
                "provider": provider_name,
                "result": result,
                "duration_ms": duration_ms,
            })

        if not normalized:
            return [{"provider": provider, "result": result, "duration_ms": duration_ms}]

        return normalized

    @staticmethod
    @staticmethod
    def _build_fundamental_block(
        status: str,
        payload: Optional[Dict[str, Any]] = None,
        source_chain: Optional[List[Dict[str, Any]]] = None,
        errors: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        return {
            "status": status,
            "coverage": {"status": status},
            "source_chain": source_chain or [],
            "errors": errors or [],
            "data": payload or {},
        }

    @staticmethod
    def _has_meaningful_payload(payload: Any) -> bool:
        if payload is None:
            return False
        if isinstance(payload, str):
            normalized = payload.strip().lower()
            return normalized not in ("", "-", "nan", "none", "null", "n/a", "na")
        if isinstance(payload, dict):
            return any(DataFetcherManager._has_meaningful_payload(v) for v in payload.values())
        if isinstance(payload, pd.DataFrame):
            if payload.empty:
                return False
            return any(
                DataFetcherManager._has_meaningful_payload(v)
                for v in payload.to_numpy().flat
            )
        if isinstance(payload, (pd.Series, pd.Index)):
            return any(DataFetcherManager._has_meaningful_payload(v) for v in payload.tolist())
        if isinstance(payload, np.ndarray):
            if payload.ndim == 0:
                payload = payload.item()
            else:
                return any(
                    DataFetcherManager._has_meaningful_payload(v)
                    for v in payload.flat
                )
        if isinstance(payload, (list, tuple, set)):
            return any(DataFetcherManager._has_meaningful_payload(v) for v in payload)
        if DataFetcherManager._try_scalar_isna(payload, "fundamental_payload") is True:
            return False
        return True

    @staticmethod
    def _infer_block_status(payload: Any, fallback_status: str) -> str:
        if DataFetcherManager._has_meaningful_payload(payload):
            return "ok"
        if fallback_status in ("failed", "partial", "not_supported"):
            return fallback_status
        return "partial"

    @staticmethod
    def _should_cache_fundamental_context(context: Any) -> bool:
        if not isinstance(context, dict):
            return False
        status = str(context.get("status", "")).strip().lower()
        if status == "ok":
            return True
        if status == "failed":
            return False
        for block in (
            "valuation",
            "growth",
            "earnings",
            "institution",
            "capital_flow",
            "dragon_tiger",
            "boards",
        ):
            payload = context.get(block, {})
            if isinstance(payload, dict) and DataFetcherManager._has_meaningful_payload(payload.get("data")):
                return True
        return False

    def _build_market_not_supported(self, market: str, reason: str) -> Dict[str, Any]:
        blocks = {
            "valuation": self._build_fundamental_block(
                "partial" if market == "et" else "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "growth": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "earnings": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "institution": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "capital_flow": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "dragon_tiger": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
            "boards": self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                [reason],
            ),
        }
        return {
            "market": market,
            "status": "partial" if market == "et" else "not_supported",
            "coverage": {
                block: blocks[block]["status"] for block in blocks
            },
            "source_chain": [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
            "errors": [reason],
            **blocks,
        }

    def _build_offshore_fundamental_context(
        self,
        stock_code: str,
        market: str,
        budget_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        """HK/US fundamental aggregation via yfinance.

        Mirrors :meth:`get_fundamental_context` but skips A-share-specific
        blocks (capital_flow, dragon_tiger, sector rankings). belong_boards is
        sourced from yfinance ``info.sector`` / ``info.industry``.

        Cache, retry and fail-open semantics intentionally match the CN path so
        upstream callers see the same shape regardless of market.
        """
        from src.config import get_config

        config = get_config()
        stage_timeout = float(
            budget_seconds if budget_seconds is not None else config.fundamental_stage_timeout_seconds
        )
        stage_timeout = max(0.0, stage_timeout)
        fetch_timeout = float(config.fundamental_fetch_timeout_seconds)
        fetch_timeout = max(0.0, fetch_timeout)

        cache_ttl = int(config.fundamental_cache_ttl_seconds)
        cache_max_entries = max(0, int(getattr(config, "fundamental_cache_max_entries", 256)))
        cache_key = self._get_fundamental_cache_key(stock_code, stage_timeout)
        if cache_ttl > 0:
            self._prune_fundamental_cache(cache_ttl, cache_max_entries)
            with self._fundamental_cache_lock:
                cache_item = self._fundamental_cache.get(cache_key)
                if cache_item:
                    age = time.time() - float(cache_item.get("ts", 0))
                    if age <= cache_ttl:
                        return cache_item.get("context", {})

        result_ctx: Dict[str, Any] = {
            "market": market,
            "provider": "yfinance",
            "as_o": datetime.now(timezone.utc).isoformat(),
            "data_quality": "unavailable",
            "missing_fields": [],
            "valuation": {},
            "growth": {},
            "earnings": {},
            "institution": {},
            "capital_flow": {},
            "dragon_tiger": {},
            "boards": {},
            "belong_boards": [],
            "coverage": {},
            "source_chain": [],
            "errors": [],
        }
        start_ts = time.time()

        # Valuation: reuse realtime quote payload — yfinance returns pe/pb in the
        # same shape as AkShare, so the existing block formatter still works.
        valuation_timeout = min(fetch_timeout, stage_timeout) if stage_timeout > 0 else 0
        if valuation_timeout > 0:
            quote_payload, valuation_err, valuation_ms = self._run_with_retry(
                lambda: self.get_realtime_quote(stock_code),
                valuation_timeout,
                "fundamental_valuation",
            )
        else:
            quote_payload, valuation_err, valuation_ms = None, "fundamental stage timeout", 0
        valuation_payload = {
            "pe_ratio": getattr(quote_payload, "pe_ratio", None) if quote_payload else None,
            "pb_ratio": getattr(quote_payload, "pb_ratio", None) if quote_payload else None,
            "total_mv": getattr(quote_payload, "total_mv", None) if quote_payload else None,
            "circ_mv": getattr(quote_payload, "circ_mv", None) if quote_payload else None,
        }
        valuation_status = self._infer_block_status(
            valuation_payload,
            "partial" if quote_payload is not None else "not_supported",
        )
        if valuation_status == "partial" and valuation_err and not self._has_meaningful_payload(valuation_payload):
            valuation_status = "failed"
        result_ctx["valuation"] = self._build_fundamental_block(
            valuation_status,
            valuation_payload,
            self._normalize_source_chain(
                [{"provider": "realtime_quote", "result": valuation_status, "duration_ms": valuation_ms}],
                "realtime_quote",
                valuation_status,
                valuation_ms,
            ),
            [valuation_err] if valuation_err else [],
        )

        # Fundamental bundle via yfinance.
        bundle_timeout = min(fetch_timeout, max(stage_timeout - (time.time() - start_ts), 0.0))
        if bundle_timeout <= 0:
            bundle_payload, bundle_err, bundle_ms = {}, "fundamental stage timeout", 0
        else:
            bundle_payload, bundle_err, bundle_ms = self._run_with_retry(
                lambda: self._yfinance_fundamental_adapter.get_fundamental_bundle(stock_code),
                bundle_timeout,
                "fundamental_bundle_yfinance",
            )
        if not isinstance(bundle_payload, dict):
            bundle_payload = {}

        bundle_chain = self._normalize_source_chain(
            bundle_payload.get("source_chain", []),
            "fundamental_bundle_yfinance",
            str(bundle_payload.get("status", "not_supported")),
            bundle_ms,
        )
        adapter_errors = list(bundle_payload.get("errors", []))
        if bundle_err:
            adapter_errors.append(bundle_err)

        growth_payload = bundle_payload.get("growth", {}) if isinstance(bundle_payload.get("growth"), dict) else {}
        earnings_payload = bundle_payload.get("earnings", {}) if isinstance(bundle_payload.get("earnings"), dict) else {}
        belong_boards = bundle_payload.get("belong_boards") if isinstance(bundle_payload.get("belong_boards"), list) else []

        growth_status = self._infer_block_status(growth_payload, str(bundle_payload.get("status", "not_supported")))
        earnings_status = self._infer_block_status(earnings_payload, str(bundle_payload.get("status", "not_supported")))

        result_ctx["growth"] = self._build_fundamental_block(
            growth_status,
            growth_payload,
            bundle_chain,
            list(adapter_errors),
        )
        result_ctx["earnings"] = self._build_fundamental_block(
            earnings_status,
            earnings_payload,
            bundle_chain,
            list(adapter_errors),
        )

        # capital_flow / dragon_tiger / boards: no offshore data feed today -> not_supported.
        for block in ("capital_flow", "dragon_tiger", "boards"):
            result_ctx[block] = self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["not supported for offshore market"],
            )

        # institution: tw (台股) has a free official 三大法人 (institutional net buy/sell)
        # feed (TWSE T86 / TPEx OpenAPI); every other offshore market keeps not_supported.
        # tw-only + strictly additive + fail-open: any error or no-data -> not_supported,
        # which never interrupts the main analysis. Raw net figures only — no derived
        # signal / score / schema (per the v2 scope confirmed on issue #1777).
        tw_record = None
        if market == "tw":
            fetcher = getattr(self, "_tw_institutional_fetcher", None)
            if fetcher is None:
                # Wiring (import + construct) is a one-time op; a failure here is a
                # programming / deploy bug, so log it LOUD (error). Still fail-open
                # (never interrupt the main analysis — a hard requirement of #1777).
                try:
                    from data_provider.tw_institutional_fetcher import TwInstitutionalFetcher

                    fetcher = TwInstitutionalFetcher()
                    self._tw_institutional_fetcher = fetcher
                except Exception as exc:  # noqa: BLE001 - wiring failure: loud but fail-open
                    logger.error("[tw-inst] fetcher init failed (wiring bug?) code=%s: %s", stock_code, exc)
                    fetcher = None
            # fetch_timeout == 0 disables per-fetch fundamental fetches (same as valuation /
            # bundle above, which gate on fetch_timeout); honour that for institution too so
            # the FUNDAMENTAL_FETCH_TIMEOUT_SECONDS=0 config semantic is not bypassed.
            if fetcher is not None and fetch_timeout > 0:
                # The tw institution block is a WHOLE-MARKET download (~4-5s), far slower
                # than the per-symbol quote/bundle fetches, and it is the LAST offshore
                # block. When enabled, give it the full REMAINING stage budget rather than
                # the ~3s per-fetch cap that starves it and makes the first/only stock of a
                # run coin-flip between ok and not_supported. Bounded by the stage deadline
                # via _run_with_retry, so it fails open (never blocks).
                inst_timeout = max(stage_timeout - (time.time() - start_ts), 0.0)
                if inst_timeout > 0:
                    tw_record, inst_err, _inst_ms = self._run_with_retry(
                        lambda: fetcher.get_institutional_net(stock_code),
                        inst_timeout,
                        "fundamental_tw_institution",
                    )
                    if inst_err:
                        logger.warning("[tw-inst] fetch failed/timeout code=%s: %s", stock_code, inst_err)
                else:
                    tw_record = None
        # status 'ok' only when the record carries all core net figures (a genuine 0 is
        # kept — 0 is not None); None / missing core field / fetch failure -> not_supported.
        _tw_core = ("foreign_net", "trust_net", "dealer_net", "total_net")
        if tw_record is not None and all(tw_record.get(key) is not None for key in _tw_core):
            institution_status = "ok"
            result_ctx["institution"] = self._build_fundamental_block(
                "ok",
                {
                    "foreign_net": tw_record.get("foreign_net"),
                    "trust_net": tw_record.get("trust_net"),
                    "dealer_net": tw_record.get("dealer_net"),
                    "total_net": tw_record.get("total_net"),
                    "unit": tw_record.get("unit"),
                    "date": tw_record.get("date"),
                    "source": tw_record.get("source"),
                },
                [{"provider": tw_record.get("source", "tw-institutional"), "result": "ok", "duration_ms": 0}],
                [],
            )
        else:
            institution_status = "not_supported"
            result_ctx["institution"] = self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["not supported for offshore market"],
            )

        result_ctx["belong_boards"] = belong_boards

        block_statuses = {
            "valuation": result_ctx["valuation"].get("status", "not_supported"),
            "growth": growth_status,
            "earnings": earnings_status,
            "institution": institution_status,
            "capital_flow": "not_supported",
            "dragon_tiger": "not_supported",
            "boards": "not_supported",
        }
        result_ctx["coverage"] = block_statuses
        for block in ("valuation", "growth", "earnings", "institution", "capital_flow", "dragon_tiger", "boards"):
            result_ctx["errors"].extend(result_ctx[block].get("errors", []))
            result_ctx["source_chain"].extend(result_ctx[block].get("source_chain", []))

        active_statuses = {"valuation": valuation_status, "growth": growth_status, "earnings": earnings_status}
        # tw institution (when present) counts toward the OVERALL status so a report that
        # only has 三大法人 data still surfaces fundamentals (consumers key off the top-level
        # status). missing_fields stays the original three blocks, so offshore markets
        # without institution data are byte-identical (institution is not_supported there).
        status_values = list(active_statuses.values())
        if institution_status == "ok":
            status_values.append("ok")
        if all(value == "not_supported" for value in status_values):
            result_ctx["status"] = "not_supported"
            result_ctx["data_quality"] = "unavailable"
        elif "failed" in status_values or "partial" in status_values:
            result_ctx["status"] = "partial"
            result_ctx["data_quality"] = "partial"
        else:
            result_ctx["status"] = "ok"
            result_ctx["data_quality"] = "ok"
        result_ctx["missing_fields"] = [
            block for block, status in active_statuses.items() if status != "ok"
        ]

        result_ctx["elapsed_ms"] = int((time.time() - start_ts) * 1000)
        if cache_ttl > 0 and self._should_cache_fundamental_context(result_ctx):
            with self._fundamental_cache_lock:
                self._fundamental_cache[cache_key] = {
                    "ts": time.time(),
                    "expire_at": time.time() + cache_ttl,
                    "context": result_ctx,
                }
            self._prune_fundamental_cache(cache_ttl, cache_max_entries)
        return result_ctx

    def build_failed_fundamental_context(self, stock_code: str, reason: str) -> Dict[str, Any]:
        """Build a consistent failed-context payload for caller-side fallback."""
        market = _market_tag(stock_code)
        block_names = (
            "valuation",
            "growth",
            "earnings",
            "institution",
            "capital_flow",
            "dragon_tiger",
            "boards",
        )
        blocks = {
            block: self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": 0}],
                [reason],
            )
            for block in block_names
        }
        return {
            "market": market,
            "status": "failed",
            "coverage": {block: "failed" for block in block_names},
            "source_chain": [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": 0}],
            "errors": [reason],
            **blocks,
        }

    def get_fundamental_context(
        self,
        stock_code: str,
        budget_seconds: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Aggregate fundamental blocks with fail-open semantics.
        """
        from src.config import get_config

        config = get_config()
        if not config.enable_fundamental_pipeline:
            return self._build_market_not_supported(
                market=_market_tag(stock_code),
                reason="fundamental pipeline disabled",
            )

        stock_code = normalize_stock_code(stock_code)
        market = _market_tag(stock_code)
        is_etf = _is_etf_code(stock_code)
        if market in {"us", "hk", "jp", "kr", "tw"}:
            return self._build_offshore_fundamental_context(
                stock_code,
                market=market,
                budget_seconds=budget_seconds,
            )

        stage_timeout = float(
            budget_seconds if budget_seconds is not None else config.fundamental_stage_timeout_seconds
        )
        stage_timeout = max(0.0, stage_timeout)
        fetch_timeout = float(config.fundamental_fetch_timeout_seconds)
        fetch_timeout = max(0.0, fetch_timeout)

        cache_ttl = int(config.fundamental_cache_ttl_seconds)
        cache_max_entries = max(0, int(getattr(config, "fundamental_cache_max_entries", 256)))
        cache_key = self._get_fundamental_cache_key(stock_code, stage_timeout)
        if cache_ttl > 0:
            self._prune_fundamental_cache(cache_ttl, cache_max_entries)
            with self._fundamental_cache_lock:
                cache_item = self._fundamental_cache.get(cache_key)
                if cache_item:
                    age = time.time() - float(cache_item.get("ts", 0))
                    if age <= cache_ttl:
                        return cache_item.get("context", {})

        remaining_seconds = stage_timeout
        result_ctx: Dict[str, Any] = {
            "market": market,
            "valuation": {},
            "growth": {},
            "earnings": {},
            "institution": {},
            "capital_flow": {},
            "dragon_tiger": {},
            "boards": {},
            "coverage": {},
            "source_chain": [],
            "errors": [],
        }

        start_ts = time.time()

        def _consume_budget(consumed_ms: int) -> None:
            nonlocal remaining_seconds
            remaining_seconds = max(0.0, remaining_seconds - consumed_ms / 1000.0)

        valuation_timeout = min(fetch_timeout, remaining_seconds)
        if valuation_timeout > 0:
            quote_payload, valuation_err, valuation_ms = self._run_with_retry(
                lambda: self.get_realtime_quote(stock_code),
                valuation_timeout,
                "fundamental_valuation",
            )
            _consume_budget(valuation_ms)
        else:
            quote_payload, valuation_err, valuation_ms = None, "fundamental stage timeout", 0

        valuation_payload = {
            "pe_ratio": getattr(quote_payload, "pe_ratio", None) if quote_payload else None,
            "pb_ratio": getattr(quote_payload, "pb_ratio", None) if quote_payload else None,
            "total_mv": getattr(quote_payload, "total_mv", None) if quote_payload else None,
            "circ_mv": getattr(quote_payload, "circ_mv", None) if quote_payload else None,
        }
        valuation_status = self._infer_block_status(
            valuation_payload,
            "partial" if quote_payload is not None else "not_supported",
        )
        if valuation_status == "partial" and valuation_err and not self._has_meaningful_payload(valuation_payload):
            valuation_status = "failed"
        result_ctx["valuation"] = self._build_fundamental_block(
            valuation_status,
            valuation_payload,
            self._normalize_source_chain(
                [{"provider": "realtime_quote", "result": valuation_status, "duration_ms": valuation_ms}],
                "realtime_quote",
                valuation_status,
                valuation_ms,
            ),
            [valuation_err] if valuation_err else [],
        )

        # growth / earnings / institution (one AkShare call)
        if remaining_seconds <= 0:
            bundle_status = "failed"
            bundle_payload: Dict[str, Any] = {}
            bundle_errors = ["fundamental stage timeout"]
            bundle_ms = 0
        else:
            # Reserve a small slice for the independent, high-value capital-flow
            # source; the slower financial bundle must not consume the whole stage.
            capital_flow_reserve = min(4.0, remaining_seconds)
            bundle_timeout = min(
                fetch_timeout,
                max(0.5, remaining_seconds - capital_flow_reserve),
            )
            bundle_payload, bundle_err_msg, bundle_ms = self._run_with_retry(
                lambda: self._fundamental_adapter.get_fundamental_bundle(stock_code),
                bundle_timeout,
                "fundamental_bundle",
            )
            _consume_budget(bundle_ms)
            if not isinstance(bundle_payload, dict):
                bundle_status = "failed"
                bundle_payload = {}
                bundle_errors = ["fundamental_bundle failed"]
                if bundle_err_msg:
                    bundle_errors.append(bundle_err_msg)
            else:
                bundle_status = str(bundle_payload.get("status", "not_supported"))
                bundle_errors = [bundle_err_msg] if bundle_err_msg else []

        bundle_chain = self._normalize_source_chain(
            bundle_payload.get("source_chain", []),
            "fundamental_bundle",
            bundle_status,
            bundle_ms,
        ) if isinstance(bundle_payload, dict) else self._normalize_source_chain(
            None,
            "fundamental_bundle",
            bundle_status,
            bundle_ms,
        )
        growth_payload = bundle_payload.get("growth", {}) if isinstance(bundle_payload, dict) else {}
        earnings_payload = bundle_payload.get("earnings", {}) if isinstance(bundle_payload, dict) else {}
        institution_payload = bundle_payload.get("institution", {}) if isinstance(bundle_payload, dict) else {}
        if not isinstance(growth_payload, dict):
            growth_payload = {}
        else:
            growth_payload = dict(growth_payload)
        if not isinstance(earnings_payload, dict):
            earnings_payload = {}
        else:
            earnings_payload = dict(earnings_payload)
        if not isinstance(institution_payload, dict):
            institution_payload = {}
        else:
            institution_payload = dict(institution_payload)

        # Derive TTM dividend yield from already-fetched quote price; avoid extra quote calls.
        earnings_extra_errors: List[str] = []
        dividend_payload = earnings_payload.get("dividend")
        if isinstance(dividend_payload, dict):
            dividend_payload = dict(dividend_payload)
            ttm_cash_raw = dividend_payload.get("ttm_cash_dividend_per_share")
            ttm_cash = None
            if ttm_cash_raw is not None:
                try:
                    ttm_cash = float(ttm_cash_raw)
                except (TypeError, ValueError):
                    earnings_extra_errors.append("invalid_ttm_cash_dividend_per_share")
            if isinstance(quote_payload, dict):
                latest_price_raw = quote_payload.get("price")
            else:
                latest_price_raw = getattr(quote_payload, "price", None) if quote_payload else None
            latest_price = None
            if latest_price_raw is not None:
                try:
                    latest_price = float(latest_price_raw)
                except (TypeError, ValueError):
                    latest_price = None
            ttm_yield = None
            if ttm_cash is not None:
                if latest_price is not None and latest_price > 0:
                    ttm_yield = round(ttm_cash / latest_price * 100.0, 4)
                else:
                    earnings_extra_errors.append("invalid_price_for_ttm_dividend_yield")

            dividend_payload["ttm_dividend_yield_pct"] = ttm_yield
            if ttm_yield is not None:
                dividend_payload["yield_formula"] = "ttm_cash_dividend_per_share / latest_price * 100"
            earnings_payload["dividend"] = dividend_payload

        adapter_errors = list(bundle_payload.get("errors", [])) if isinstance(bundle_payload, dict) else []
        adapter_errors.extend(bundle_errors)
        growth_errors = list(adapter_errors)
        earnings_errors = list(adapter_errors)
        earnings_errors.extend(earnings_extra_errors)
        institution_errors = list(adapter_errors)

        growth_status = self._infer_block_status(growth_payload, bundle_status)
        earnings_status = self._infer_block_status(earnings_payload, bundle_status)
        institution_status = self._infer_block_status(institution_payload, bundle_status)

        result_ctx["growth"] = self._build_fundamental_block(
            growth_status,
            growth_payload,
            bundle_chain,
            growth_errors,
        )
        result_ctx["earnings"] = self._build_fundamental_block(
            earnings_status,
            earnings_payload,
            bundle_chain,
            earnings_errors,
        )
        result_ctx["institution"] = self._build_fundamental_block(
            institution_status,
            institution_payload,
            bundle_chain,
            institution_errors,
        )

        # capital flow
        if is_etf:
            result_ctx["capital_flow"] = self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["etf not fully supported"],
            )
            result_ctx["dragon_tiger"] = self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["etf not fully supported"],
            )
            result_ctx["boards"] = self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["etf not fully supported"],
            )
            result_ctx["status"] = "partial"
        else:
            capital_flow_budget = min(fetch_timeout, remaining_seconds)
            capital_flow_start = time.time()
            result_ctx["capital_flow"] = self.get_capital_flow_context(
                stock_code,
                budget_seconds=capital_flow_budget,
            )
            _consume_budget(int((time.time() - capital_flow_start) * 1000))

            dragon_tiger_budget = min(fetch_timeout, remaining_seconds)
            dragon_tiger_start = time.time()
            result_ctx["dragon_tiger"] = self.get_dragon_tiger_context(
                stock_code,
                budget_seconds=dragon_tiger_budget,
            )
            _consume_budget(int((time.time() - dragon_tiger_start) * 1000))

            result_ctx["boards"] = self.get_board_context(
                stock_code,
                budget_seconds=min(fetch_timeout, remaining_seconds),
            )

        block_statuses = {
            "valuation": result_ctx["valuation"].get("status", "not_supported"),
            "growth": result_ctx["growth"].get("status", "not_supported"),
            "earnings": result_ctx["earnings"].get("status", "not_supported"),
            "institution": result_ctx["institution"].get("status", "not_supported"),
            "capital_flow": result_ctx["capital_flow"].get("status", "not_supported"),
            "dragon_tiger": result_ctx["dragon_tiger"].get("status", "not_supported"),
            "boards": result_ctx["boards"].get("status", "not_supported"),
        }
        result_ctx["coverage"] = block_statuses
        for block in (
            "valuation",
            "growth",
            "earnings",
            "institution",
            "capital_flow",
            "dragon_tiger",
            "boards",
        ):
            result_ctx["errors"].extend(result_ctx[block].get("errors", []))
            result_ctx["source_chain"].extend(result_ctx[block].get("source_chain", []))

        if is_etf:
            # Keep ETF downgrade semantics for overall status even when valuation is available.
            result_ctx["status"] = (
                "not_supported" if all(value == "not_supported" for value in block_statuses.values()) else "partial"
            )
        elif all(value == "not_supported" for value in block_statuses.values()):
            result_ctx["status"] = "not_supported"
        elif "failed" in block_statuses.values() or "partial" in block_statuses.values():
            result_ctx["status"] = "partial"
        else:
            result_ctx["status"] = "ok"

        result_ctx["elapsed_ms"] = int((time.time() - start_ts) * 1000)
        if cache_ttl > 0 and self._should_cache_fundamental_context(result_ctx):
            with self._fundamental_cache_lock:
                self._fundamental_cache[cache_key] = {
                    "ts": time.time(),
                    "expire_at": time.time() + cache_ttl,
                    "context": result_ctx,
                }
            self._prune_fundamental_cache(cache_ttl, cache_max_entries)
        return result_ctx

    def get_capital_flow_context(self, stock_code: str, budget_seconds: Optional[float] = None) -> Dict[str, Any]:
        """资金流向块（fail-open）。"""
        from src.config import get_config

        config = get_config()
        stock_code = normalize_stock_code(stock_code)
        timeout = float(budget_seconds if budget_seconds is not None else config.fundamental_fetch_timeout_seconds)
        if _market_tag(stock_code) != "cn" or _is_etf_code(stock_code):
            return self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["not supported"],
            )

        if timeout <= 0:
            return self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": 0}],
                ["fundamental stage timeout"],
            )
        payload, err, cost_ms = self._run_with_retry(
            lambda: self._fundamental_adapter.get_capital_flow(stock_code),
            timeout,
            "capital_flow",
        )
        if not isinstance(payload, dict):
            return self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": cost_ms}],
                [err or "capital_flow failed"],
            )

        stock_flow = payload.get("stock_flow") or {}
        sector_rankings = payload.get("sector_rankings") or {}
        has_stock_flow = False
        if isinstance(stock_flow, dict):
            has_stock_flow = any(v is not None for v in stock_flow.values())
        has_sector_rankings = bool(sector_rankings.get("top")) or bool(sector_rankings.get("bottom"))
        adapter_status = str(payload.get("status", "not_supported"))
        if has_stock_flow or has_sector_rankings:
            capital_flow_status = "ok"
        elif adapter_status == "not_supported":
            capital_flow_status = "not_supported"
        else:
            capital_flow_status = "partial"

        return self._build_fundamental_block(
            capital_flow_status,
            {
                "stock_flow": payload.get("stock_flow", {}),
                "sector_rankings": payload.get("sector_rankings", {}),
            },
            self._normalize_source_chain(
                payload.get("source_chain", []),
                "capital_flow",
                capital_flow_status,
                cost_ms,
            ),
            list(payload.get("errors", [])) + ([err] if err else []),
        )

    def get_dragon_tiger_context(self, stock_code: str, budget_seconds: Optional[float] = None) -> Dict[str, Any]:
        """龙虎榜块（fail-open）。"""
        from src.config import get_config

        config = get_config()
        stock_code = normalize_stock_code(stock_code)
        timeout = float(budget_seconds if budget_seconds is not None else config.fundamental_fetch_timeout_seconds)
        if _market_tag(stock_code) != "cn" or _is_etf_code(stock_code):
            return self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["not supported"],
            )

        if timeout <= 0:
            return self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": 0}],
                ["fundamental stage timeout"],
            )
        payload, err, cost_ms = self._run_with_retry(
            lambda: self._fundamental_adapter.get_dragon_tiger_flag(stock_code),
            timeout,
            "dragon_tiger",
        )
        if not isinstance(payload, dict):
            return self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": cost_ms}],
                [err or "dragon_tiger failed"],
            )
        return self._build_fundamental_block(
            (payload.get("status") if isinstance(payload.get("status"), str) else "partial"),
            {
                "is_on_list": bool(payload.get("is_on_list", False)),
                "recent_count": int(payload.get("recent_count", 0)),
                "latest_date": payload.get("latest_date"),
            },
            self._normalize_source_chain(
                payload.get("source_chain", []),
                "dragon_tiger",
                str(payload.get("status", "ok")),
                cost_ms,
            ),
            list(payload.get("errors", [])) + ([err] if err else []),
        )

    def get_board_context(self, stock_code: str, budget_seconds: Optional[float] = None) -> Dict[str, Any]:
        """板块榜单块（fail-open）。"""
        from src.config import get_config

        config = get_config()
        stock_code = normalize_stock_code(stock_code)
        timeout = float(budget_seconds if budget_seconds is not None else config.fundamental_fetch_timeout_seconds)
        if _market_tag(stock_code) != "cn" or _is_etf_code(stock_code):
            return self._build_fundamental_block(
                "not_supported",
                {},
                [{"provider": "fundamental_pipeline", "result": "not_supported", "duration_ms": 0}],
                ["not supported"],
            )

        if timeout <= 0:
            return self._build_fundamental_block(
                "failed",
                {},
                [{"provider": "fundamental_pipeline", "result": "failed", "duration_ms": 0}],
                ["fundamental stage timeout"],
            )

        def task() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], str]:
            return self._get_sector_rankings_with_meta(5)

        rankings, err, cost_ms = self._run_with_retry(task, timeout, "boards")
        if isinstance(rankings, tuple) and len(rankings) == 4:
            top, bottom, chain, chain_error = rankings
            if chain_error and not err:
                err = chain_error
            if not top and not bottom:
                return self._build_fundamental_block(
                    "failed",
                    {},
                    chain if chain else [{"provider": "sector_rankings", "result": "failed", "duration_ms": cost_ms}],
                    [err or "boards empty from all sources"],
                )
            board_status = "ok" if top and bottom else "partial"
            return self._build_fundamental_block(
                board_status,
                {"top": top or [], "bottom": bottom or []},
                chain if chain else self._normalize_source_chain(
                    ["sector_rankings"],
                    "boards",
                    board_status,
                    cost_ms,
                ),
                [err] if err else [],
            )

        return self._build_fundamental_block(
            "failed",
            {},
            [{"provider": "sector_rankings", "result": "failed", "duration_ms": cost_ms}],
            [err or "boards failed"],
        )

    def _get_sector_rankings_with_meta(
            self,
            n: int = 5,
        ) -> Tuple[List[Dict], List[Dict], List[Dict[str, Any]], str]:
            """Get sector rankings with ordered fallback chain metadata."""
            source_chain: List[Dict[str, Any]] = []
            last_error = ""

            # 直接遍历管理器已经按 priority 排好序的数据源列表
            for fetcher in self._fetchers:
                if not hasattr(fetcher, 'get_sector_rankings'):
                    continue
                if not self._aux_source_available(fetcher):
                    continue

                start = time.time()
                try:
                    data = fetcher.get_sector_rankings(n)
                    duration_ms = int((time.time() - start) * 1000)
                    if data and data[0] is not None and data[1] is not None:
                        self._note_aux_source_success(fetcher)
                        source_chain.append(
                            {
                                "provider": fetcher.name,
                                "result": "ok",
                                "duration_ms": duration_ms,
                            }
                        )
                        logger.info(f"[{fetcher.name}] 获取板块排行成功")
                        return data[0], data[1], source_chain, ""

                    last_error = f"{fetcher.name}返回空结果"
                    source_chain.append(
                        {
                            "provider": fetcher.name,
                            "result": "empty",
                            "duration_ms": duration_ms,
                            "error": last_error,
                        }
                    )
                except (RateLimitError, DataSourceUnavailableError) as e:
                    # 审计 M13：源级故障记入辅助链路熔断
                    self._note_aux_source_failure(fetcher, str(e))
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    duration_ms = int((time.time() - start) * 1000)
                    source_chain.append(
                        {
                            "provider": fetcher.name,
                            "result": "failed",
                            "duration_ms": duration_ms,
                            "error": error_reason,
                        }
                    )
                    logger.warning(f"[{fetcher.name}] 获取板块排行失败: {error_reason}")
                except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    duration_ms = int((time.time() - start) * 1000)
                    source_chain.append(
                        {
                            "provider": fetcher.name,
                            "result": "failed",
                            "duration_ms": duration_ms,
                            "error": error_reason,
                        }
                    )
                    logger.warning(f"[{fetcher.name}] 获取板块排行失败: {error_reason}")

            return [], [], source_chain, last_error

    def get_sector_rankings(self, n: int = 5) -> Tuple[List[Dict], List[Dict]]:
        """获取板块涨跌榜（自动切换数据源）"""
        # 按需求固定回退顺序：Akshare(EM) -> Akshare(Sina) -> Tushare -> Efinance
        top, bottom, _, last_error = self._get_sector_rankings_with_meta(n)
        if top or bottom:
            return top, bottom
        logger.warning(f"[板块排行] 所有数据源均失败，最终错误: {last_error}")
        return [], []

    @staticmethod
    def _copy_ranking_rows(rows: List[Dict]) -> List[Dict]:
        return [dict(row) if isinstance(row, dict) else row for row in rows or []]

    @classmethod
    def clear_concept_rankings_cache_for_tests(cls) -> None:
        with cls._concept_rankings_cache_lock:
            cls._concept_rankings_cache.clear()

    def get_concept_rankings(self, n: int = 5) -> Tuple[List[Dict], List[Dict]]:
        """获取概念/题材涨跌榜（自动切换数据源）。"""
        try:
            normalized_n = int(n)
        except (TypeError, ValueError):
            normalized_n = 5
        if normalized_n <= 0:
            normalized_n = 5

        last_error = ""
        now = time.monotonic()

        with self.__class__._concept_rankings_cache_lock:
            cached = self.__class__._concept_rankings_cache.get(normalized_n)
            if cached and cached[0] > now:
                logger.debug("[概念排行] 命中共享缓存 n=%s", normalized_n)
                return self._copy_ranking_rows(cached[1]), self._copy_ranking_rows(cached[2])

            top: List[Dict] = []
            bottom: List[Dict] = []
            for fetcher in self._get_fetchers_snapshot():
                if not self._aux_source_available(fetcher):
                    continue
                try:
                    data = fetcher.get_concept_rankings(normalized_n)
                    if data and (data[0] or data[1]):
                        self._note_aux_source_success(fetcher)
                        top = data[0] or []
                        bottom = data[1] or []
                        logger.info(f"[{fetcher.name}] 获取概念排行成功")
                        break
                    last_error = f"{fetcher.name}返回空结果"
                except (RateLimitError, DataSourceUnavailableError) as e:
                    # 审计 M13：源级故障记入辅助链路熔断
                    self._note_aux_source_failure(fetcher, str(e))
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    logger.warning(f"[{fetcher.name}] 获取概念排行失败: {error_reason}")
                except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    logger.warning(f"[{fetcher.name}] 获取概念排行失败: {error_reason}")

            if not top and not bottom and last_error:
                logger.warning(f"[概念排行] 所有数据源均失败，最终错误: {last_error}")

            ttl = (
                self.__class__._CONCEPT_RANKINGS_CACHE_TTL_SECONDS
                if top or bottom
                else self.__class__._CONCEPT_RANKINGS_EMPTY_CACHE_TTL_SECONDS
            )
            cached_top = self._copy_ranking_rows(top)
            cached_bottom = self._copy_ranking_rows(bottom)
            self.__class__._concept_rankings_cache[normalized_n] = (
                time.monotonic() + ttl,
                cached_top,
                cached_bottom,
            )
            return self._copy_ranking_rows(cached_top), self._copy_ranking_rows(cached_bottom)

    @classmethod
    def clear_region_rankings_cache_for_tests(cls) -> None:
        with cls._region_rankings_cache_lock:
            cls._region_rankings_cache.clear()

    def get_region_rankings(self, n: int = 5) -> Tuple[List[Dict], List[Dict]]:
        """获取地域板块涨跌榜（自动切换数据源）。"""
        try:
            normalized_n = int(n)
        except (TypeError, ValueError):
            normalized_n = 5
        if normalized_n <= 0:
            normalized_n = 5

        last_error = ""
        now = time.monotonic()

        with self.__class__._region_rankings_cache_lock:
            cached = self.__class__._region_rankings_cache.get(normalized_n)
            if cached and cached[0] > now:
                logger.debug("[地域板块排行] 命中共享缓存 n=%s", normalized_n)
                return self._copy_ranking_rows(cached[1]), self._copy_ranking_rows(cached[2])

            top: List[Dict] = []
            bottom: List[Dict] = []
            for fetcher in self._get_fetchers_snapshot():
                if not self._aux_source_available(fetcher):
                    continue
                try:
                    data = fetcher.get_region_rankings(normalized_n)
                    if data and (data[0] or data[1]):
                        self._note_aux_source_success(fetcher)
                        top = data[0] or []
                        bottom = data[1] or []
                        logger.info(f"[{fetcher.name}] 获取地域板块排行成功")
                        break
                    last_error = f"{fetcher.name}返回空结果"
                except (RateLimitError, DataSourceUnavailableError) as e:
                    # 审计 M13：源级故障记入辅助链路熔断
                    self._note_aux_source_failure(fetcher, str(e))
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    logger.warning(f"[{fetcher.name}] 获取地域板块排行失败: {error_reason}")
                except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                    error_type, error_reason = summarize_exception(e)
                    last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                    logger.warning(f"[{fetcher.name}] 获取地域板块排行失败: {error_reason}")

            if not top and not bottom and last_error:
                logger.warning(f"[地域板块排行] 所有数据源均失败，最终错误: {last_error}")

            ttl = (
                self.__class__._REGION_RANKINGS_CACHE_TTL_SECONDS
                if top or bottom
                else self.__class__._REGION_RANKINGS_EMPTY_CACHE_TTL_SECONDS
            )
            cached_top = self._copy_ranking_rows(top)
            cached_bottom = self._copy_ranking_rows(bottom)
            self.__class__._region_rankings_cache[normalized_n] = (
                time.monotonic() + ttl,
                cached_top,
                cached_bottom,
            )
            return self._copy_ranking_rows(cached_top), self._copy_ranking_rows(cached_bottom)

    def get_hot_stocks(self, n: int = 10) -> List[Dict[str, Any]]:
        """获取市场人气股榜（自动切换数据源）。"""
        last_error = ""
        for fetcher in self._fetchers:
            if not self._aux_source_available(fetcher):
                continue
            try:
                data = fetcher.get_hot_stocks(n)
                if data:
                    self._note_aux_source_success(fetcher)
                    logger.info(f"[{fetcher.name}] 获取人气股成功")
                    return data[:n]
                last_error = f"{fetcher.name}返回空结果"
            except (RateLimitError, DataSourceUnavailableError) as e:
                # 审计 M13：源级故障记入辅助链路熔断
                self._note_aux_source_failure(fetcher, str(e))
                error_type, error_reason = summarize_exception(e)
                last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                logger.warning(f"[{fetcher.name}] 获取人气股失败: {error_reason}")
            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_type, error_reason = summarize_exception(e)
                last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                logger.warning(f"[{fetcher.name}] 获取人气股失败: {error_reason}")
        if last_error:
            logger.warning(f"[人气股] 所有数据源均失败，最终错误: {last_error}")
        return []

    def get_limit_up_pool(
        self,
        date: Optional[str] = None,
        n: int = 20,
    ) -> List[Dict[str, Any]]:
        """获取涨停池与连板梯队（自动切换数据源）。"""
        last_error = ""
        for fetcher in self._fetchers:
            if not self._aux_source_available(fetcher):
                continue
            try:
                data = fetcher.get_limit_up_pool(date=date, n=n)
                if data:
                    self._note_aux_source_success(fetcher)
                    logger.info(f"[{fetcher.name}] 获取涨停池成功")
                    return data[:n]
                last_error = f"{fetcher.name}返回空结果"
            except (RateLimitError, DataSourceUnavailableError) as e:
                # 审计 M13：源级故障记入辅助链路熔断
                self._note_aux_source_failure(fetcher, str(e))
                error_type, error_reason = summarize_exception(e)
                last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                logger.warning(f"[{fetcher.name}] 获取涨停池失败: {error_reason}")
            except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                error_type, error_reason = summarize_exception(e)
                last_error = f"{fetcher.name} ({error_type}) {error_reason}"
                logger.warning(f"[{fetcher.name}] 获取涨停池失败: {error_reason}")
        if last_error:
            logger.warning(f"[涨停池] 所有数据源均失败，最终错误: {last_error}")
        return []


# ── DataFetcherManager 进程级复用池 ──────────────────────────────────────────
# 构造一个 manager 会重建约 10 个数据源与基本面适配器，线上实测约 69ms/次。
# 批量接口（趋势预测 / 红利机会 / 引擎信号）以往对每只票各构造一次，50 只就是
# ~3.4s 的纯 CPU 开销，且全部落在 API 进程内。
# manager 内部对每个 fetcher 加了 RLock，共用**同一个**实例会把整批取数串行化，
# 因此复用一个**实例池**：既省掉重复构造，又保留批次内并发（与 kline_service 同一模式）。
_DATA_MANAGER_POOL_SIZE = max(
    1, int(os.getenv("DATA_MANAGER_POOL_SIZE", "8") or 8)
)
_data_manager_pool: "queue.LifoQueue[DataFetcherManager]" = queue.LifoQueue()
_data_manager_pool_lock = RLock()
_data_manager_pool_created = 0


def acquire_data_manager() -> "DataFetcherManager":
    """从复用池借一个 manager；池已满时退化为临时实例（用完不计数）。"""
    global _data_manager_pool_created
    try:
        return _data_manager_pool.get_nowait()
    except queue.Empty:
        pass
    # 构造要 69ms 左右，必须在锁外做，否则并发取数会被串行化。
    with _data_manager_pool_lock:
        if _data_manager_pool_created < _DATA_MANAGER_POOL_SIZE:
            _data_manager_pool_created += 1
    return DataFetcherManager()


def release_data_manager(manager: Optional["DataFetcherManager"]) -> None:
    """归还 manager；池满则丢弃，避免临时实例把池撑大。"""
    if manager is None:
        return
    if _data_manager_pool.qsize() >= _DATA_MANAGER_POOL_SIZE:
        return
    _data_manager_pool.put(manager)
