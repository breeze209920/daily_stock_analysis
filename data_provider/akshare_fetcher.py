# -*- coding: utf-8 -*-
"""
===================================
AkshareFetcher - 主数据源 (Priority 1)
===================================

数据来源：
1. 东方财富爬虫（通过 akshare 库） - 默认数据源
2. 新浪财经接口 - 备选数据源
3. 腾讯财经接口 - 备选数据源

特点：免费、无需 Token、数据全面
风险：爬虫机制易被反爬封禁

防封禁策略：
1. 每次请求前随机休眠 2-5 秒
2. 随机轮换 User-Agent
3. 使用 tenacity 实现指数退避重试
4. 熔断器机制：连续失败后自动冷却

增强数据：
- 实时行情：量比、换手率、市盈率、市净率、总市值、流通市值
- 筹码分布：获利比例、平均成本、筹码集中度
"""

import inspect
import logging
import multiprocessing
import os
import random
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import requests
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.config import get_config
from src.patches.eastmoney_patch import eastmoney_patch

from .base import (
    STANDARD_COLUMNS,
    BaseFetcher,
    DataFetchError,
    DataSourceUnavailableError,
    RateLimitError,
    is_bse_code,
    is_kc_cy_stock,
    is_st_stock,
    normalize_stock_code,
)
from .realtime_types import (
    ChipDistribution,
    RealtimeSource,
    UnifiedRealtimeQuote,
    get_realtime_circuit_breaker,
    get_sina_spot_circuit_breaker,
    safe_float,  # 使用统一的类型转换函数
    safe_int,
)
from .us_index_mapping import is_us_stock_code

# 保留旧的 RealtimeQuote 别名，用于向后兼容
RealtimeQuote = UnifiedRealtimeQuote


logger = logging.getLogger(__name__)

SINA_REALTIME_ENDPOINT = "hq.sinajs.cn/list"
TENCENT_REALTIME_ENDPOINT = "qt.gtimg.cn/q"
# 东财分钟K线端点（`klt=1/5/15/30/60`，本机房实测可用：klt=1 返回当日 1 分钟 OHLCV）。
#
# 为什么分钟级 K 线挂在 AkshareFetcher：能取分钟数据的三个源（Efinance / Pytdx / Baostock）
# 在本机房被结构性禁用（东财 IP 段、通达信端口不通、Baostock 拉黑，见 base.py 的
# `DISABLED_FETCHERS` 说明），于是「分钟级动态预测」这条线根本没有输入。
# 本 fetcher 已启用且与该端点同源，把分钟路径放这里，日线取数队列一行都不用改。
EASTMONEY_MINUTE_ENDPOINT = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
# 新浪分钟K线端点（具名 JSON：day/open/high/low/close/volume/amount，无字段顺序陷阱）。
#
# 为什么必须留这条兜底：东财 push2his 在本机房实测被结构性拒绝
# （``Connection aborted / RemoteDisconnected``，0.2s 内即断开），而东财又是当前
# 唯一的分钟级来源。没有兜底时，分钟级动态预测拿不到任何输入，引擎只能回退成
# 「数据不足 / 评分 -- / 概率 50%」，面板看起来像「0 轮在跑」。
SINA_MINUTE_ENDPOINT = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
#: 主源（东财）网络级失败后的静默期：盘中每分钟×每只股票都去打一个不可达端点纯属浪费
_MINUTE_PRIMARY_COOLDOWN_SECONDS = float(
    os.getenv("AKSHARE_MINUTE_PRIMARY_COOLDOWN_SECONDS", "300") or 300.0
)
_MINUTE_KLT = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "60m": 60}
#: 各粒度每个交易日的根数（按 days 折算 lmt，多取几根覆盖跨日）
_MINUTE_BARS_PER_DAY = {"1m": 240, "5m": 48, "15m": 16, "30m": 8, "60m": 4}
#: 分钟K线单次请求超时（秒）：盘中每分钟都要取，不能像日线那样容忍 30s
_MINUTE_HTTP_TIMEOUT = float(os.getenv("AKSHARE_MINUTE_HTTP_TIMEOUT_SECONDS", "15") or 15.0)
#: 新浪兜底的超时与重试：机房高峰期实测偶发 ``Read timed out``（单次超时就会让面板
#: 该标的回退成「数据不足」，评分/量比/止损全空），故比主源更短、允许重试一次。
_MINUTE_SINA_HTTP_TIMEOUT = float(
    os.getenv("AKSHARE_MINUTE_SINA_TIMEOUT_SECONDS", "10") or 10.0)
_MINUTE_SINA_ATTEMPTS = max(1, int(
    os.getenv("AKSHARE_MINUTE_SINA_RETRY_ATTEMPTS", "2") or 2))
# 单次 akshare 历史调用的硬超时（秒）。
#
# 这个值**不能按「越短越好」来调**：线上实测 akshare 成功取一次日线需要 15~20 秒
# （日志里 `使用 [AkshareFetcher] 获取成功: rows=162, elapsed=15.44s/17.04s/20.29s`），
# 一度把它压到 12 秒，结果「新浪」与「腾讯」两个渠道都在 12 秒被砍，反而把原本能
# 成功的路径砍掉了。默认保持 30 秒；真正把单请求耗时压下来的是下面不再重试，
# 以及 DataFetcherManager 的整请求预算。可用环境变量覆盖。
_AKSHARE_HISTORY_CALL_TIMEOUT = float(
    os.getenv("AKSHARE_HISTORY_CALL_TIMEOUT_SECONDS", "30") or 30.0
)
_AKSHARE_TIMEOUT_PROCESS_JOIN_GRACE = 1.0
# 限时子进程的启动方式。Linux 优先 fork，其余平台退回 spawn。
#
# 为什么不能一直用 spawn：spawn 会**重新导入父进程的 __main__**，于是出现两类故障：
#   1) 若 __main__ 的模块级代码又会触发一次 akshare 调用（例如分析脚本、批处理入口在
#      模块级就取数），子进程在「导入 __main__」阶段再次 start()，直接撞上
#      multiprocessing 的启动保护并抛
#      「An attempt has been made to start a new process before the current process has
#        finished its bootstrapping phase」——线上日志里 akshare 全渠道失败的最后一条
#      就是这个；
#   2) 即便不撞保护，spawn 子进程要重新导入整个应用（本仓 app + akshare + pandas，
#      数百 MB），冷启动本身就要十几秒，把 8~30 秒的调用预算吃掉大半。实测「新浪财经」
#      渠道因此在 30 秒超时被放弃，而同一个 `ak.stock_zh_a_daily(adjust="qfq")` 在主进程
#      内直调只需数秒、返回 254 条——新浪恰恰是与标准前复权一致的两个源之一
#      （见 docs/TODO.md），白等一轮的代价是把数据落到口径偏离的腾讯源上。
#
# fork 不重新导入 __main__，子进程启动近乎瞬时，上述两类问题都不存在。代价是 fork 一个
# 多线程进程时的经典风险（子进程可能继承到别的线程持锁的中间态）；这里子进程只做一次
# 网络取数并立即退出，且 CPython 自 3.7 起为 logging 等模块注册了 at-fork 处理，风险有界。
# Windows 没有 fork，保持 spawn 的既有行为不变。
_AKSHARE_TIMEOUT_PROCESS_START_METHOD = "fork" if hasattr(os, "fork") else "spawn"
# 筹码分布（ak.stock_cyq_em）单次调用的硬超时，超时后立即放弃并触发本地K线估算兜底。
# 2026-10-02 实测东财 push2his kline/get 对本服务器 IP 级风控（0.22s 秒断 RemoteDisconnected），
# 8s 会让任务队列空等近 7.4s 才降级。2026-10-05 复核发现：风控表现为「快速秒断」与
# 「无响应挂死」两种，后者会让 3.0s 硬超时贴到 3.1s 降级预算上限；而本地 K 线估算兜底
# 又快又稳（约 0.2s），故默认收紧到 1.5s，可用 AKSHARE_CHIP_CALL_TIMEOUT 覆盖。
_AKSHARE_CHIP_CALL_TIMEOUT = max(0.2, float(os.getenv("AKSHARE_CHIP_CALL_TIMEOUT", "1.5") or 1.5))

# ak.stock_cyq_em 内部会 new 一个 py_mini_racer（V8）实例，而 V8 初始化不是线程安全的：
# 2026-11-17 20:47:49 线上 dsa-pool-full-cycle 进程两个线程同时进入该调用，
# 直接在 py_mini_racer.py:__init__ 里 SIGSEGV（faulthandler 已抓到双线程栈）。
# 这里用进程级互斥把真实接口调用串行化；锁等待同样受硬超时约束，避免某个卡死的
# 线程永久占锁后把后续筹码请求无限阻塞。
_CHIP_EM_CALL_LOCK = threading.Lock()

# 新浪「所有 A 股实时行情」(ak.stock_zh_a_spot) 回退的进程内单飞锁。
#
# 这个回退是全市场分页抓取（约 70 页、单次约 1 分钟、约 5000 行 DataFrame），
# 一旦并发执行就会把小规格机器（线上 2 核 / 3.5G）直接打满。同一时刻只允许一次
# 抓取，其余请求立即放弃并走上层降级；熔断（见 get_sina_spot_circuit_breaker）
# 负责「已经失败过就别再撞」的跨请求/跨重启记忆。
_SINA_SPOT_SOURCE_KEY = "akshare_sina_spot"
_SINA_SPOT_SINGLEFLIGHT_LOCK = threading.Lock()


# User-Agent 池，用于随机轮换
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15',
    'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
]


# 缓存实时行情数据（避免重复请求）
# TTL 设为 20 分钟 (1200秒)：
# - 批量分析场景：通常 30 只股票在 5 分钟内分析完，20 分钟足够覆盖
# - 实时性要求：股票分析不需要秒级实时数据，20 分钟延迟可接受
# - 防封禁：减少 API 调用频率
# 注意：**只有成功拿到非空快照**才允许用这个长 TTL；失败/空结果必须改用短负缓存，
# 否则一次瞬时失败会把整个东财快照源污染 20 分钟（历史故障：15:54 一次
# RemoteDisconnected 把空 DataFrame 写入缓存，导致 15:59 全体个股「无可用数据源」）。
_REALTIME_FULL_CACHE_TTL = 1200
_REALTIME_EMPTY_CACHE_TTL = 30

_realtime_cache: Dict[str, Any] = {
    'data': None,
    'timestamp': 0,
    'ttl': _REALTIME_FULL_CACHE_TTL  # 20分钟缓存有效期
}

# 东财「全市场快照」刷新的单飞锁。
# ak.stock_zh_a_spot_em() 一次拉全市场，2 次尝试 × 上游超时可达分钟级；它是单只
# 行情降级链（em → sina → tencent）的第一站，冷启动时多个批量请求会各自跑一遍，
# 把 kline_service 的实时上游闸门槽位占满。2026-10-25 线上：批量行情端到端从
# 正常约 1s 恶化到 17~22s，并有请求卡在「全量刷新」上。
# 规则：同一时刻只允许一个线程刷新，其余立即放弃本数据源（返回 None），由
# sina / tencent 这类单只轻量接口补齐，不排队等全量结果。
_realtime_em_refresh_lock = threading.Lock()

# ETF 实时行情缓存
_etf_realtime_cache: Dict[str, Any] = {
    'data': None,
    'timestamp': 0,
    'ttl': _REALTIME_FULL_CACHE_TTL  # 20分钟缓存有效期
}


def _is_etf_code(stock_code: str) -> bool:
    """
    判断代码是否为 ETF 基金

    ETF 代码规则：
    - 上交所 ETF: 51xxxx, 52xxxx, 56xxxx, 58xxxx
    - 深交所 ETF: 15xxxx, 16xxxx, 18xxxx

    Args:
        stock_code: 股票/基金代码

    Returns:
        True 表示是 ETF 代码，False 表示是普通股票代码
    """
    etf_prefixes = ('51', '52', '56', '58', '15', '16', '18')
    code = stock_code.strip().split('.')[0]
    return code.startswith(etf_prefixes) and len(code) == 6


def _is_hk_code(stock_code: str) -> bool:
    """
    判断代码是否为港股

    港股代码规则：
    - 5位数字代码，如 '00700' (腾讯控股)
    - 部分港股代码可能带有前缀，如 'hk00700', 'hk1810'

    Args:
        stock_code: 股票代码

    Returns:
        True 表示是港股代码，False 表示不是港股代码
    """
    # 去除可能的 'hk' 前缀并检查是否为纯数字
    code = stock_code.strip().lower()
    if code.endswith('.hk'):
        numeric_part = code[:-3]
        return numeric_part.isdigit() and 1 <= len(numeric_part) <= 5
    if code.startswith('hk'):
        # 带 hk 前缀的一定是港股，去掉前缀后应为纯数字（1-5位）
        numeric_part = code[2:]
        return numeric_part.isdigit() and 1 <= len(numeric_part) <= 5
    # 无前缀时，5位纯数字才视为港股（避免误判 A 股代码）
    return code.isdigit() and len(code) == 5


def _normalize_tencent_volume(fields: List[str]) -> Optional[int]:
    """
    将腾讯实时行情成交量归一为股。

    腾讯返回内容对字段 6 的公开说明和实际返回不完全一致。优先使用
    换手率、价格、流通市值交叉校验，在原值和旧的“手转股”结果中选择
    更接近的一方。若无法交叉校验，则保留旧的“手转股”兜底逻辑，避免
    传统腾讯返回内容回归为原成交量的 1/100。
    """
    if len(fields) <= 6 or not fields[6]:
        return None

    raw_volume = safe_int(fields[6])
    if raw_volume is None:
        return None

    price = safe_float(fields[3]) if len(fields) > 3 else None
    turnover_rate = safe_float(fields[38]) if len(fields) > 38 else None
    circ_mv_yi = safe_float(fields[44]) if len(fields) > 44 and fields[44] else None
    circ_mv = circ_mv_yi * 100000000 if circ_mv_yi is not None else None

    if price and price > 0 and turnover_rate and turnover_rate > 0 and circ_mv and circ_mv > 0:
        expected_volume = (circ_mv / price) * (turnover_rate / 100)
        if expected_volume > 0:
            raw_delta = abs(raw_volume - expected_volume)
            hand_to_share_volume = raw_volume * 100
            hand_delta = abs(hand_to_share_volume - expected_volume)
            return raw_volume if raw_delta <= hand_delta else hand_to_share_volume

    return raw_volume * 100


def _parse_tencent_amount(fields: List[str]) -> Optional[float]:
    """
    解析腾讯实时行情成交额，单位为元。

    观测到的返回内容中，字段 35 包含更精确的“价格/成交量/成交额”
    三元组。字段 37 是旧的“万元”口径兜底字段。
    """
    if len(fields) > 35 and fields[35]:
        parts = fields[35].split("/")
        if len(parts) >= 3:
            precise_amount = safe_float(parts[2])
            if precise_amount is not None:
                return precise_amount

    amount_wan = safe_float(fields[37]) if len(fields) > 37 and fields[37] else None
    return amount_wan * 10000 if amount_wan is not None else None


def is_hk_stock_code(stock_code: str) -> bool:
    """
    Public API: determine if a stock code is a Hong Kong stock.

    Delegates to _is_hk_code for internal compatibility.

    Args:
        stock_code: Stock code (e.g. '00700', 'hk00700')

    Returns:
        True if HK stock, False otherwise
    """
    return _is_hk_code(stock_code)


def _is_us_code(stock_code: str) -> bool:
    """
    判断代码是否为美股股票（不包括美股指数）。

    委托给 us_index_mapping 模块的 is_us_stock_code()。

    Args:
        stock_code: 股票代码

    Returns:
        True 表示是美股代码，False 表示不是美股代码

    Examples:
        >>> _is_us_code('AAPL')
        True
        >>> _is_us_code('TSLA')
        True
        >>> _is_us_code('SPX')
        False
        >>> _is_us_code('600519')
        False
    """
    return is_us_stock_code(stock_code)


def _to_sina_tx_symbol(stock_code: str) -> str:
    """Convert 6-digit A-share code to sh/sz/bj prefixed symbol for Sina/Tencent APIs."""
    base = (stock_code.strip().split(".")[0] if "." in stock_code else stock_code).strip()
    if is_bse_code(base):
        return f"bj{base}"
    # Shanghai: 60xxxx, 5xxxx (ETF), 90xxxx (B-shares)
    if base.startswith(("6", "5", "90")):
        return f"sh{base}"
    return f"sz{base}"


# 腾讯多 symbol 批量行情单次请求的最大标的数；超过则分片（可用 env 覆盖）。
TENCENT_BATCH_QUOTE_CHUNK_SIZE = max(
    1, int(os.getenv("REALTIME_BATCH_QUOTE_CHUNK_SIZE", "60") or 60)
)


def _build_tencent_realtime_quote(
    stock_code: str, data_str: str
) -> Optional[UnifiedRealtimeQuote]:
    """把腾讯行情 payload（`~` 分隔字段串）映射为 UnifiedRealtimeQuote。

    单只与批量接口共用同一份字段映射，避免两套解析口径漂移。
    调用方需先校验字段数（< 45 视为无效）。
    """
    fields = data_str.split('~')
    # 腾讯数据字段顺序（完整）：
    # 1:名称 2:代码 3:最新价 4:昨收 5:今开 6:成交量 7:外盘 8:内盘
    # 9-28:买卖五档 30:时间戳 31:涨跌额 32:涨跌幅(%) 33:最高 34:最低 35:收盘/成交量/成交额
    # 36:成交量(口径随 payload 变化) 37:成交额(万) 38:换手率(%) 39:市盈率 43:振幅(%)
    # 44:流通市值(亿) 45:总市值(亿) 46:市净率 47:涨停价 48:跌停价 49:量比
    return UnifiedRealtimeQuote(
        code=stock_code,
        name=fields[1] if len(fields) > 1 else "",
        source=RealtimeSource.TENCENT,
        price=safe_float(fields[3]),
        change_pct=safe_float(fields[32]),
        change_amount=safe_float(fields[31]) if len(fields) > 31 else None,
        volume=_normalize_tencent_volume(fields),
        amount=_parse_tencent_amount(fields),
        open_price=safe_float(fields[5]),
        high=safe_float(fields[33]) if len(fields) > 33 else None,  # 字段 33 是最高价
        low=safe_float(fields[34]) if len(fields) > 34 else None,  # 字段 34 是最低价
        pre_close=safe_float(fields[4]),
        turnover_rate=safe_float(fields[38]) if len(fields) > 38 else None,
        amplitude=safe_float(fields[43]) if len(fields) > 43 else None,
        volume_ratio=safe_float(fields[49]) if len(fields) > 49 else None,  # 量比
        pe_ratio=safe_float(fields[39]) if len(fields) > 39 else None,  # 市盈率
        pb_ratio=safe_float(fields[46]) if len(fields) > 46 else None,  # 市净率
        circ_mv=(
            safe_float(fields[44]) * 100000000
            if len(fields) > 44 and fields[44]
            else None
        ),  # 流通市值(亿->元)
        total_mv=(
            safe_float(fields[45]) * 100000000
            if len(fields) > 45 and fields[45]
            else None
        ),  # 总市值(亿->元)
    )


def _realtime_get_with_deadline(url: str, headers: dict, timeout_total: float = 3.0) -> "requests.Response":
    """总时长受限的 requests.get。

    腾讯/新浪行情接口偶发「持续慢流」（每段数据间隔 < read 超时，但总耗时 3~5s，
    2026-10-04 线上实测 600623/688678 等 2.8~4.8s），requests 的 read 超时无法限制
    总时长，会让批量行情轮询串行卡死事件循环（health 也排队 4s+）。
    这里用守护线程强制到点抛错，让调用方快速失败降级到下一数据源。
    """
    outcome: dict = {}

    def _runner() -> None:
        try:
            outcome["response"] = requests.get(url, headers=headers, timeout=timeout_total)
        except Exception as exc:  # noqa: BLE001 - 跨线程回抛给调用方
            outcome["error"] = exc

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join(timeout_total + 0.2)

    if thread.is_alive():
        raise requests.exceptions.ReadTimeout(f"实时行情总耗时超过 {timeout_total:.0f}s，强制降级")
    if "error" in outcome:
        raise outcome["error"]
    if "response" not in outcome:
        # 线程已退出但既无结果也无异常：极端情况（如线程内 BaseException 逃逸），显式报错而非 KeyError
        raise requests.exceptions.RequestException(f"实时行情请求线程异常退出: {url}")
    return outcome["response"]


def _classify_realtime_http_error(exc: Exception) -> Tuple[str, str]:
    """Classify Sina/Tencent realtime quote failures into stable categories."""
    detail = str(exc).strip() or type(exc).__name__
    lowered = detail.lower()

    remote_disconnect_keywords = (
        "remotedisconnected",
        "remote end closed connection without response",
        "connection aborted",
        "connection broken",
        "protocolerror",
        "chunkedencodingerror",
    )
    timeout_keywords = (
        "timeout",
        "timed out",
        "readtimeout",
        "connecttimeout",
    )
    rate_limit_keywords = (
        "banned",
        "blocked",
        "频率",
        "rate limit",
        "too many requests",
        "429",
        "限制",
        "forbidden",
        "403",
    )

    if any(keyword in lowered for keyword in remote_disconnect_keywords):
        return "remote_disconnect", detail
    if isinstance(exc, (TimeoutError, requests.exceptions.Timeout)) or any(
        keyword in lowered for keyword in timeout_keywords
    ):
        return "timeout", detail
    if any(keyword in lowered for keyword in rate_limit_keywords):
        return "rate_limit_or_anti_bot", detail
    if isinstance(exc, requests.exceptions.RequestException):
        return "request_error", detail
    return "unknown_request_error", detail


def _build_realtime_failure_message(
    source_name: str,
    endpoint: str,
    stock_code: str,
    symbol: str,
    category: str,
    detail: str,
    elapsed: float,
    error_type: str,
) -> str:
    return (
        f"{source_name} 实时行情接口失败: endpoint={endpoint}, stock_code={stock_code}, "
        f"symbol={symbol}, category={category}, error_type={error_type}, "
        f"elapsed={elapsed:.2f}s, detail={detail}"
    )


def _akshare_call_with_timeout(
    func,
    *args,
    timeout: Optional[float] = None,
    call_name: str = "akshare",
    **kwargs,
):
    """Run an akshare call with a bounded wait time."""
    wait_seconds = _AKSHARE_HISTORY_CALL_TIMEOUT if timeout is None else float(timeout)

    multiprocessing.freeze_support()
    ctx = multiprocessing.get_context(_AKSHARE_TIMEOUT_PROCESS_START_METHOD)
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    process = ctx.Process(
        target=_akshare_timeout_worker,
        args=(child_conn, func, args, kwargs),
        name=f"akshare-{call_name}",
        daemon=True,
    )

    process.start()
    child_conn.close()

    try:
        if not parent_conn.poll(wait_seconds):
            _terminate_akshare_process(process)
            raise TimeoutError(f"{call_name} 调用超过 {wait_seconds:g}s，已放弃等待")

        try:
            ok, value = parent_conn.recv()
        except EOFError as exc:
            raise RuntimeError(f"{call_name} 调用进程未返回结果") from exc
    finally:
        parent_conn.close()
        process.join(_AKSHARE_TIMEOUT_PROCESS_JOIN_GRACE)
        _terminate_akshare_process(process)

    if ok:
        return value
    raise value


def fetch_index_daily_sina(symbol: str):
    """新浪指数日线（sh000001 / sz399001 / sz399006）。

    akshare 1.20.44 起把 ``stock_zh_index_daily`` 更名为 ``index_zh_daily_sina``，
    旧名调用会直接抛异常；这里新名优先、旧名兜底，兼容 requirements 的
    ``akshare>=1.12.0``。调用方仍需自行处理网络异常与空结果。
    """
    import akshare as ak

    fetch = getattr(ak, "index_zh_daily_sina", None) or getattr(ak, "stock_zh_index_daily")
    return fetch(symbol=symbol)


def _akshare_timeout_worker(conn, func, args, kwargs) -> None:
    try:
        conn.send((True, func(*args, **kwargs)))
    except BaseException as exc:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
        try:
            conn.send((False, exc))
        except BaseException:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
            try:
                conn.send((False, RuntimeError(f"{type(exc).__name__}: {exc}")))
            except BaseException:  # noqa: BLE001 - 子任务错误已 conn 上报（审计 H3 第四批）
                pass
    finally:
        conn.close()


def _terminate_akshare_process(process) -> None:
    if process.is_alive():
        process.terminate()
        process.join(_AKSHARE_TIMEOUT_PROCESS_JOIN_GRACE)
    if process.is_alive():
        process.kill()
        process.join(_AKSHARE_TIMEOUT_PROCESS_JOIN_GRACE)


class AkshareFetcher(BaseFetcher):
    """
    Akshare 数据源实现

    优先级：1（最高）
    数据来源：东方财富网爬虫

    关键策略：
    - 每次请求前随机休眠 2.0-5.0 秒
    - 随机 User-Agent 轮换
    - 失败后指数退避重试（最多3次）
    """

    name = "AkshareFetcher"
    priority = int(os.getenv("AKSHARE_PRIORITY", "1"))

    def __init__(self, sleep_min: Optional[float] = None, sleep_max: Optional[float] = None):
        """
        初始化 AkshareFetcher

        Args:
            sleep_min: 最小休眠时间（秒）；不传时读 ``AKSHARE_SLEEP_MIN``，缺省 2.0
            sleep_max: 最大休眠时间（秒）；不传时读 ``AKSHARE_SLEEP_MAX``，缺省 5.0

        这个抖动是防封禁用的，默认值保持不变；交互式场景（接口被高频轮询）可在
        ``.env`` 里调小以降低每次取数的固定开销，代价是对东财的请求间隔变短。
        """
        self.sleep_min = (
            float(os.getenv("AKSHARE_SLEEP_MIN", "2.0") or 2.0) if sleep_min is None else sleep_min
        )
        self.sleep_max = (
            float(os.getenv("AKSHARE_SLEEP_MAX", "5.0") or 5.0) if sleep_max is None else sleep_max
        )
        # 实时行情轻量节流的上次请求时间（腾讯/新浪高频轮询场景）
        self._last_realtime_request_time: Optional[float] = None
        self._last_request_time: Optional[float] = None
        self._history_call_timeout = _AKSHARE_HISTORY_CALL_TIMEOUT
        # 东财补丁开启才执行打补丁操作
        if get_config().enable_eastmoney_patch:
            eastmoney_patch()

    def _set_random_user_agent(self) -> None:
        """
        设置随机 User-Agent

        通过修改 requests Session 的 headers 实现
        这是关键的反爬策略之一
        """
        try:
            pass
            # akshare 内部使用 requests，我们通过环境变量或直接设置来影响
            # 实际上 akshare 可能不直接暴露 session，这里通过 fake_useragent 作为补充
            random_ua = random.choice(USER_AGENTS)
            logger.debug(f"设置 User-Agent: {random_ua[:50]}...")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug(f"设置 User-Agent 失败: {e}")

    def _enforce_realtime_rate_limit(self) -> None:
        """实时行情轻量节流（腾讯/新浪高频轮询专用）。

        统一 _enforce_rate_limit 默认每次 random_sleep(2~5s)，批量行情轮询时
        每只股票都要睡 2~5 秒，串行拖垮事件循环（health 排队 4s+、点击跳转卡顿）。
        实时行情接口轻量且 T+0 矩阵 3s 轮询，这里收敛到 0.3s 间隔即可。
        """
        if self._last_realtime_request_time is not None:
            elapsed = time.time() - self._last_realtime_request_time
            if elapsed < 0.3:
                time.sleep(0.3 - elapsed)
        self._last_realtime_request_time = time.time()

    def _enforce_rate_limit(self) -> None:
        """
        强制执行速率限制

        策略：
        1. 检查距离上次请求的时间间隔
        2. 如果间隔不足，补充休眠时间
        3. 然后再执行随机 jitter 休眠
        """
        if self._last_request_time is not None:
            elapsed = time.time() - self._last_request_time
            min_interval = self.sleep_min
            if elapsed < min_interval:
                additional_sleep = min_interval - elapsed
                logger.debug(f"补充休眠 {additional_sleep:.2f} 秒")
                time.sleep(additional_sleep)

        # 执行随机 jitter 休眠
        self.random_sleep(self.sleep_min, self.sleep_max)
        self._last_request_time = time.time()

    def _standardize_df(self, df: pd.DataFrame, rename_map: Optional[Dict[str, str]] = None, calculate_pct: bool = False, calculate_amount: bool = False) -> pd.DataFrame:
        """Helper to format DataFrame columns consistently to reduce code duplication."""
        if df is None or df.empty:
            return pd.DataFrame()
        if rename_map:
            if 'date' in df.columns and 'date' not in rename_map:
                rename_map['date'] = '日期'
            df = df.rename(columns=rename_map)

        if calculate_pct:
            if 'pct_chg' in df.columns:
                df = df.rename(columns={'pct_chg': '涨跌幅'})
            elif '收盘' in df.columns:
                df['涨跌幅'] = df['收盘'].pct_change() * 100
                df['涨跌幅'] = df['涨跌幅'].fillna(0)

        if calculate_amount:
            if '成交量' in df.columns and '收盘' in df.columns and '成交额' not in df.columns:
                df['成交额'] = df['成交量'] * df['收盘']

        return df

    @retry(
        stop=stop_after_attempt(1),  # 不再重试：内部已有「新浪 -> 腾讯」双渠道兜底，
        # 外层再由 DataFetcherManager 做六源降级；3 次重试 × 单次 12s 会把
        # 单只股票的最坏耗时推到 40 秒以上（efinance 侧早已改为 1 次，理由相同）。
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((ConnectionError, TimeoutError)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 Akshare 获取原始数据

        根据代码类型自动选择 API：
        - 美股：不支持，抛出异常由 YfinanceFetcher 处理（Issue #311）
        - 港股：使用 ak.stock_hk_hist()
        - ETF 基金：使用 ak.fund_etf_hist_em()
        - 普通 A 股：使用 ak.stock_zh_a_hist()

        流程：
        1. 判断代码类型（美股/港股/ETF/A股）
        2. 设置随机 User-Agent
        3. 执行速率限制（随机休眠）
        4. 调用对应的 akshare API
        5. 处理返回数据
        """
        # 根据代码类型选择不同的获取方法
        if _is_us_code(stock_code):
            # 美股：akshare 的 stock_us_daily 接口复权存在已知问题（参见 Issue #311）
            # 交由 YfinanceFetcher 处理，确保复权价格一致
            raise DataFetchError(
                f"AkshareFetcher 不支持美股 {stock_code}，请使用 YfinanceFetcher 获取正确的复权价格"
            )
        elif _is_hk_code(stock_code):
            return self._fetch_hk_data(stock_code, start_date, end_date)
        elif _is_etf_code(stock_code):
            return self._fetch_etf_data(stock_code, start_date, end_date)
        else:
            return self._fetch_stock_data(stock_code, start_date, end_date)

    def _fetch_stock_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取普通 A 股历史数据

        策略：
        1. 优先尝试东方财富接口 (ak.stock_zh_a_hist)
        2. 失败后尝试新浪财经接口 (ak.stock_zh_a_daily)
        3. 最后尝试腾讯财经接口 (ak.stock_zh_a_hist_tx)
        """
        # 尝试列表
        methods = [
            (self._fetch_stock_data_em, "东方财富"),
            (self._fetch_stock_data_sina, "新浪财经"),
            (self._fetch_stock_data_tx, "腾讯财经"),
        ]

        last_error = None

        for fetch_method, source_name in methods:
            try:
                logger.info(f"[数据源] 尝试使用 {source_name} 获取 {stock_code}...")
                df = fetch_method(stock_code, start_date, end_date)

                if df is not None and not df.empty:
                    logger.info(f"[数据源] {source_name} 获取成功")
                    return df
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                last_error = e
                logger.warning(f"[数据源] {source_name} 获取失败: {e}")
                # 继续尝试下一个

        # 所有都失败
        raise DataFetchError(f"Akshare 所有渠道获取失败: {last_error}")

    def _fetch_stock_data_em(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取普通 A 股历史数据 (东方财富)
        数据来源：ak.stock_zh_a_hist()
        """
        import akshare as ak

        # 防封禁策略 1: 随机 User-Agent
        self._set_random_user_agent()

        # 防封禁策略 2: 强制休眠
        self._enforce_rate_limit()

        logger.info(f"[API调用] ak.stock_zh_a_hist(symbol={stock_code}, ...)")

        try:
            import time as _time
            api_start = _time.time()

            df = ak.stock_zh_a_hist(
                symbol=stock_code,
                period="daily",
                start_date=start_date.replace('-', ''),
                end_date=end_date.replace('-', ''),
                adjust="qfq"
            )

            api_elapsed = _time.time() - api_start

            if df is not None and not df.empty:
                logger.info(f"[API返回] ak.stock_zh_a_hist 成功: {len(df)} 行, 耗时 {api_elapsed:.2f}s")
                return df
            else:
                logger.warning("[API返回] ak.stock_zh_a_hist 返回空数据")
                return pd.DataFrame()

        except Exception as e:
            error_msg = str(e).lower()
            if any(keyword in error_msg for keyword in ['banned', 'blocked', '频率', 'rate', '限制']):
                raise RateLimitError(f"Akshare(EM) 可能被限流: {e}") from e
            raise e

    def _fetch_stock_data_sina(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取普通 A 股历史数据 (新浪财经)
        数据来源：ak.stock_zh_a_daily()
        """
        import akshare as ak

        # 转换代码格式：sh600000, sz000001, bj920748
        symbol = _to_sina_tx_symbol(stock_code)

        self._enforce_rate_limit()

        try:
            df = _akshare_call_with_timeout(
                ak.stock_zh_a_daily,
                symbol=symbol,
                start_date=start_date.replace('-', ''),
                end_date=end_date.replace('-', ''),
                adjust="qfq",
                timeout=self._history_call_timeout,
                call_name="ak.stock_zh_a_daily",
            )

            # 标准化新浪数据列名
            rename_map = {
                'date': '日期', 'open': '开盘', 'high': '最高', 'low': '最低',
                'close': '收盘', 'volume': '成交量', 'amount': '成交额'
            }
            return self._standardize_df(df, rename_map, calculate_pct=True)

        except Exception as e:
            raise e

    def _fetch_stock_data_tx(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取普通 A 股历史数据 (腾讯财经)
        数据来源：ak.stock_zh_a_hist_tx()
        """
        import akshare as ak

        # 转换代码格式：sh600000, sz000001, bj920748
        symbol = _to_sina_tx_symbol(stock_code)

        self._enforce_rate_limit()

        try:
            df = _akshare_call_with_timeout(
                ak.stock_zh_a_hist_tx,
                symbol=symbol,
                start_date=start_date.replace('-', ''),
                end_date=end_date.replace('-', ''),
                adjust="qfq",
                timeout=self._history_call_timeout,
                call_name="ak.stock_zh_a_hist_tx",
            )

            # 标准化腾讯数据列名
            rename_map = {
                'date': '日期', 'open': '开盘', 'high': '最高',
                'low': '最低', 'close': '收盘', 'volume': '成交量',
                'amount': '成交额'
            }
            return self._standardize_df(df, rename_map, calculate_pct=True)

        except Exception as e:
            raise e

    def _fetch_etf_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取 ETF 基金历史数据

        数据来源：ak.fund_etf_hist_em()

        Args:
            stock_code: ETF 代码，如 '512400', '159883'
            start_date: 开始日期，格式 'YYYY-MM-DD'
            end_date: 结束日期，格式 'YYYY-MM-DD'

        Returns:
            ETF 历史数据 DataFrame
        """
        import akshare as ak

        # 防封禁策略 1: 随机 User-Agent
        self._set_random_user_agent()

        # 防封禁策略 2: 强制休眠
        self._enforce_rate_limit()

        logger.info(f"[API调用] ak.fund_etf_hist_em(symbol={stock_code}, period=daily, "
                   f"start_date={start_date.replace('-', '')}, end_date={end_date.replace('-', '')}, adjust=qfq)")

        try:
            import time as _time
            api_start = _time.time()

            # 调用 akshare 获取 ETF 日线数据
            df = ak.fund_etf_hist_em(
                symbol=stock_code,
                period="daily",
                start_date=start_date.replace('-', ''),
                end_date=end_date.replace('-', ''),
                adjust="qfq"  # 前复权
            )

            api_elapsed = _time.time() - api_start

            # 记录返回数据摘要
            if df is not None and not df.empty:
                logger.info(f"[API返回] ak.fund_etf_hist_em 成功: 返回 {len(df)} 行数据, 耗时 {api_elapsed:.2f}s")
                logger.info(f"[API返回] 列名: {list(df.columns)}")
                logger.info(f"[API返回] 日期范围: {df['日期'].iloc[0]} ~ {df['日期'].iloc[-1]}")
                logger.debug(f"[API返回] 最新3条数据:\n{df.tail(3).to_string()}")
            else:
                logger.warning(f"[API返回] ak.fund_etf_hist_em 返回空数据, 耗时 {api_elapsed:.2f}s")

            return df

        except Exception as e:
            error_msg = str(e).lower()

            # 检测反爬封禁
            if any(keyword in error_msg for keyword in ['banned', 'blocked', '频率', 'rate', '限制']):
                logger.warning(f"检测到可能被封禁: {e}")
                raise RateLimitError(f"Akshare 可能被限流: {e}") from e

            raise DataFetchError(f"Akshare 获取 ETF 数据失败: {e}") from e

            raise DataFetchError(f"Akshare 获取美股数据失败: {e}") from e

    def _fetch_hk_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        获取港股历史数据

        数据来源：ak.stock_hk_hist()

        Args:
            stock_code: 港股代码，如 '00700', '01810'
            start_date: 开始日期，格式 'YYYY-MM-DD'
            end_date: 结束日期，格式 'YYYY-MM-DD'

        Returns:
            港股历史数据 DataFrame
        """
        import akshare as ak

        # 防封禁策略 1: 随机 User-Agent
        self._set_random_user_agent()

        # 防封禁策略 2: 强制休眠
        self._enforce_rate_limit()

        # 确保代码格式正确（5位数字）
        code = stock_code.lower().replace('hk', '').zfill(5)

        logger.info(f"[API调用] ak.stock_hk_hist(symbol={code}, period=daily, "
                   f"start_date={start_date.replace('-', '')}, end_date={end_date.replace('-', '')}, adjust=qfq)")

        try:
            import time as _time
            api_start = _time.time()

            # 调用 akshare 获取港股日线数据
            df = ak.stock_hk_hist(
                symbol=code,
                period="daily",
                start_date=start_date.replace('-', ''),
                end_date=end_date.replace('-', ''),
                adjust="qfq"  # 前复权
            )

            api_elapsed = _time.time() - api_start

            # 记录返回数据摘要
            if df is not None and not df.empty:
                logger.info(f"[API返回] ak.stock_hk_hist 成功: 返回 {len(df)} 行数据, 耗时 {api_elapsed:.2f}s")
                logger.info(f"[API返回] 列名: {list(df.columns)}")
                logger.info(f"[API返回] 日期范围: {df['日期'].iloc[0]} ~ {df['日期'].iloc[-1]}")
                logger.debug(f"[API返回] 最新3条数据:\n{df.tail(3).to_string()}")
            else:
                logger.warning(f"[API返回] ak.stock_hk_hist 返回空数据, 耗时 {api_elapsed:.2f}s")

            return df

        except Exception as e:
            error_msg = str(e).lower()

            # 检测反爬封禁
            if any(keyword in error_msg for keyword in ['banned', 'blocked', '频率', 'rate', '限制']):
                logger.warning(f"检测到可能被封禁: {e}")
                raise RateLimitError(f"Akshare 可能被限流: {e}") from e

            raise DataFetchError(f"Akshare 获取港股数据失败: {e}") from e

    @staticmethod
    def _eastmoney_minute_secid(stock_code: str) -> str:
        """东财 secid：1=沪市（6/9/5 开头），0=深市与北交所。"""
        code = normalize_stock_code(stock_code)
        return f"1.{code}" if code.startswith(("6", "9", "5")) else f"0.{code}"

    def _fetch_raw_minute_data(self, stock_code: str, days: int = 1,
                               interval: str = "1m") -> pd.DataFrame:
        """分钟级 K 线（东财主源 + 新浪兜底；A 股/ETF）。

        背景：能取分钟数据的 Efinance / Pytdx / Baostock 在本机房被禁用（见模块常量注释），
        分钟级动态预测因此没有输入。这里直连公开端点，粒度 1m/5m/15m/30m/60m。

        主源东财在本机房可能被结构性拒绝（实测 ``RemoteDisconnected``），一旦网络级失败
        进入 ``_MINUTE_PRIMARY_COOLDOWN_SECONDS`` 静默期，直接走新浪，避免每分钟×每只
        股票都去打一个已知不可达的端点。两个源都失败才向上抛 ``DataFetchError``。
        非 A 股/ETF 抛 ``NotImplementedError``，交回 DataFetcherManager 走其他源。
        """
        if interval not in _MINUTE_KLT:
            raise NotImplementedError(f"AkshareFetcher 不支持 {interval} 分钟粒度")
        if _is_us_code(stock_code) or _is_hk_code(stock_code):
            raise NotImplementedError(f"AkshareFetcher 分钟K线暂只支持 A 股/ETF：{stock_code}")

        bars = _MINUTE_BARS_PER_DAY[interval] * max(1, int(days or 1)) + 5
        errors: List[str] = []
        if time.time() >= type(self)._minute_primary_blocked_until:
            try:
                df = self._fetch_eastmoney_minute_data(stock_code, interval, bars)
                type(self)._minute_primary_blocked_until = 0.0
                return df
            except DataSourceUnavailableError as exc:
                # 端点级不可用才进入静默期；个股无数据不拖累主源
                errors.append(str(exc))
                type(self)._minute_primary_blocked_until = (
                    time.time() + _MINUTE_PRIMARY_COOLDOWN_SECONDS)
                logger.warning(
                    "[AkshareFetcher] 东财分钟K线不可用，%ss 内改走新浪兜底: %s",
                    int(_MINUTE_PRIMARY_COOLDOWN_SECONDS), str(exc)[:120])
            except DataFetchError as exc:
                errors.append(str(exc))
        try:
            return self._fetch_sina_minute_data(stock_code, interval, bars)
        except DataSourceUnavailableError as exc:
            errors.append(str(exc))
            raise
        except DataFetchError as exc:
            errors.append(str(exc))
        raise DataFetchError("；".join(errors) or f"{stock_code} 分钟级数据获取失败")

    #: 主源（东财）网络级失败后的静默截止时间（类级，跨实例共享）
    _minute_primary_blocked_until: float = 0.0

    def _fetch_eastmoney_minute_data(self, stock_code: str, interval: str,
                                     bars: int) -> pd.DataFrame:
        """东财分钟 K 线。字段顺序：``时间,开,收,高,低,量,额``（**收在高/低之前**）。"""
        self._enforce_realtime_rate_limit()
        klt = _MINUTE_KLT[interval]
        params = {
            "secid": self._eastmoney_minute_secid(stock_code),
            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
            "fields1": "f1,f2,f3,f4,f5",
            "fields2": "f51,f52,f53,f54,f55,f56,f57",
            "klt": klt,
            "fqt": 1,
            "end": "20500000",
            "lmt": min(1000, max(20, bars)),
        }
        url = EASTMONEY_MINUTE_ENDPOINT
        logger.info(
            f"[API调用] {EASTMONEY_MINUTE_ENDPOINT.split('//')[1].split('/')[0]} "
            f"分钟K线: stock_code={stock_code}, interval={interval}, klt={klt}, lmt={params['lmt']}")
        try:
            response = requests.get(
                url,
                params=params,
                headers={"User-Agent": random.choice(USER_AGENTS)},
                timeout=_MINUTE_HTTP_TIMEOUT,
            )
            response.raise_for_status()
            payload = response.json() or {}
        except Exception as exc:  # noqa: BLE001 - 交给上层熔断/切换
            raise DataSourceUnavailableError(
                f"[AkshareFetcher] {stock_code} {interval} 分钟K线请求失败: {exc}") from exc

        klines = ((payload.get("data") or {}) if isinstance(payload, dict) else {}).get("klines") or []
        rows: List[Dict[str, Any]] = []
        for line in klines:
            parts = str(line).split(",")
            if len(parts) < 6:
                continue
            try:
                rows.append({
                    "日期": parts[0],
                    "开盘": float(parts[1]),
                    "收盘": float(parts[2]),
                    "最高": float(parts[3]),
                    "最低": float(parts[4]),
                    "成交量": float(parts[5]),
                    "成交额": float(parts[6]) if len(parts) > 6 and parts[6] not in ("", "-") else None,
                })
            except (TypeError, ValueError):
                continue
        if not rows:
            raise DataFetchError(
                f"[AkshareFetcher] {stock_code} 未获取到 {interval} 分钟级数据"
                f"（东财返回 {len(klines)} 根原始K线）")
        df = pd.DataFrame(rows)
        if df["成交额"].isna().all():
            df = df.drop(columns=["成交额"])
        return df

    @staticmethod
    def _sina_minute_symbol(stock_code: str) -> str:
        """新浪分钟K线代码前缀：沪 sh / 深 sz / 北 bj。"""
        code = normalize_stock_code(stock_code)
        if code.startswith("920") or code.startswith(("4", "8")):
            return f"bj{code}"
        if code.startswith(("6", "9", "5")):
            return f"sh{code}"
        return f"sz{code}"

    def _fetch_sina_minute_data(self, stock_code: str, interval: str,
                                bars: int) -> pd.DataFrame:
        """新浪分钟 K 线兜底：具名 JSON（day/open/high/low/close/volume/amount），

        字段直接对齐标准列，不存在东财「收在高/低之前」的顺序陷阱。
        """
        self._enforce_realtime_rate_limit()
        params = {
            "symbol": self._sina_minute_symbol(stock_code),
            "scale": _MINUTE_KLT[interval],
            "ma": "no",
            "datalen": min(1023, max(20, bars)),
        }
        logger.info(
            f"[API调用] 新浪分钟K线: stock_code={stock_code}, interval={interval}, "
            f"symbol={params['symbol']}, datalen={params['datalen']}")
        payload = None
        last_exc: Optional[Exception] = None
        for attempt in range(1, _MINUTE_SINA_ATTEMPTS + 1):
            try:
                response = requests.get(
                    SINA_MINUTE_ENDPOINT,
                    params=params,
                    headers={
                        "User-Agent": random.choice(USER_AGENTS),
                        "Referer": "https://finance.sina.com.cn/",
                    },
                    timeout=_MINUTE_SINA_HTTP_TIMEOUT,
                )
                response.raise_for_status()
                payload = response.json()
                break
            except Exception as exc:  # noqa: BLE001 - 交给上层熔断/切换
                last_exc = exc
                if attempt < _MINUTE_SINA_ATTEMPTS:
                    logger.info(
                        "[AkshareFetcher] 新浪分钟K线第 %s 次失败，重试: %s %s",
                        attempt, stock_code, str(exc)[:80])
                    time.sleep(0.5)
        if payload is None:
            raise DataSourceUnavailableError(
                f"[AkshareFetcher] {stock_code} {interval} 新浪分钟K线请求失败: {last_exc}"
            ) from last_exc

        if not isinstance(payload, list):
            raise DataFetchError(
                f"[AkshareFetcher] {stock_code} 新浪分钟K线返回异常: {str(payload)[:80]}")
        rows: List[Dict[str, Any]] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            try:
                rows.append({
                    "date": str(item["day"]),
                    "open": float(item["open"]),
                    "high": float(item["high"]),
                    "low": float(item["low"]),
                    "close": float(item["close"]),
                    "volume": float(item.get("volume") or 0.0),
                    "amount": (
                        float(item["amount"])
                        if item.get("amount") not in (None, "", "-") else None
                    ),
                })
            except (KeyError, TypeError, ValueError):
                continue
        if not rows:
            raise DataFetchError(
                f"[AkshareFetcher] {stock_code} 新浪未返回 {interval} 分钟级数据")
        df = pd.DataFrame(rows)
        if "amount" in df.columns and df["amount"].isna().all():
            df = df.drop(columns=["amount"])
        return df

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化 Akshare 数据

        Akshare 返回的列名（中文）：
        日期, 开盘, 收盘, 最高, 最低, 成交量, 成交额, 振幅, 涨跌幅, 涨跌额, 换手率

        需要映射到标准列名：
        date, open, high, low, close, volume, amount, pct_chg
        """
        df = df.copy()

        # 列名映射（Akshare 中文列名 -> 标准英文列名）
        column_mapping = {
            '日期': 'date',
            '开盘': 'open',
            '收盘': 'close',
            '最高': 'high',
            '最低': 'low',
            '成交量': 'volume',
            '成交额': 'amount',
            '涨跌幅': 'pct_chg',
            '换手率': 'turnover_rate',
        }

        # 重命名列
        df = df.rename(columns=column_mapping)

        # 添加股票代码列
        df['code'] = stock_code

        # 只保留需要的列（turnover_rate 若数据源提供则透传，缺省不影响）
        keep_cols = ['code'] + STANDARD_COLUMNS + (['turnover_rate'] if 'turnover_rate' in df.columns else [])
        existing_cols = [col for col in keep_cols if col in df.columns]
        df = df[existing_cols]

        return df

    def get_realtime_quote(self, stock_code: str, source: str = "em", force_refresh: bool = False, **kwargs) -> Optional[UnifiedRealtimeQuote]:
        """
        获取实时行情数据（支持多数据源）

        数据源优先级（可配置）：
        1. em: 东方财富（akshare ak.stock_zh_a_spot_em）- 数据最全，含量比/PE/PB/市值等
        2. sina: 新浪财经（akshare ak.stock_zh_a_spot）- 轻量级，基本行情
        3. tencent: 腾讯直连接口 - 单股票查询，负载小

        Args:
            stock_code: 股票/ETF代码
            source: 数据源类型，可选 "em", "sina", "tencent"

        Returns:
            UnifiedRealtimeQuote 对象，获取失败返回 None
        """
        circuit_breaker = get_realtime_circuit_breaker()

        # 根据代码类型选择不同的获取方法
        if _is_us_code(stock_code):
            # 美股不使用 Akshare，由 YfinanceFetcher 处理
            logger.debug(f"[API跳过] {stock_code} 是美股，Akshare 不支持美股实时行情")
            return None
        elif _is_hk_code(stock_code):
            return self._get_hk_realtime_quote(stock_code)
        elif _is_etf_code(stock_code):
            source_key = "akshare_et"
            if not circuit_breaker.is_available(source_key):
                logger.info(f"[熔断] 数据源 {source_key} 处于熔断状态，跳过")
                return None
            return self._get_etf_realtime_quote(stock_code, force_refresh=force_refresh)
        else:
            source_key = f"akshare_{source}"
            if not circuit_breaker.is_available(source_key):
                logger.info(f"[熔断] 数据源 {source_key} 处于熔断状态，跳过")
                return None
            # 普通 A 股：根据 source 选择数据源，并实现降级
            if source == "sina":
                return self._get_stock_realtime_quote_sina(stock_code)
            elif source == "tencent":
                return self._get_stock_realtime_quote_tencent(stock_code)
            else:
                # 默认尝试 em
                quote = self._get_stock_realtime_quote_em(stock_code, force_refresh=force_refresh)
                if quote is None:
                    # 降级链也要过熔断：新浪被风控时（HTTP 403 / 5s 才超时）每只票都
                    # 白等一遍才轮到 tencent，是 2026-10-25 批量行情 17~22s 的放大器。
                    if circuit_breaker.is_available("akshare_sina"):
                        logger.warning(f"[行情降级] {stock_code} em 数据源获取失败或无数据，尝试 fallback 到 sina")
                        quote = self._get_stock_realtime_quote_sina(stock_code)
                    else:
                        logger.info("[熔断] 数据源 akshare_sina 处于熔断状态，跳过 sina 降级")
                    if quote is None:
                        if circuit_breaker.is_available("akshare_tencent"):
                            logger.warning(f"[行情降级] {stock_code} em/sina 均失败，尝试 fallback 到 tencent")
                            quote = self._get_stock_realtime_quote_tencent(stock_code)
                        else:
                            logger.info("[熔断] 数据源 akshare_tencent 处于熔断状态，跳过 tencent 降级")
                return quote

    def _refresh_em_snapshot(self) -> "pd.DataFrame":
        """抓取并缓存东财全市场快照（调用方必须持有 ``_realtime_em_refresh_lock``）。

        成功用长 TTL、失败/空结果用短负缓存，避免一次瞬时失败把整个东财源污染
        20 分钟（见 ``_REALTIME_FULL_CACHE_TTL`` 注释）。
        """
        import akshare as ak

        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_em"
        current_time = time.time()

        logger.info("[缓存未命中] 触发全量刷新 A股实时行情(东财)")
        last_error: Optional[Exception] = None
        df = None
        for attempt in range(1, 3):
            try:
                # 防封禁策略
                self._set_random_user_agent()
                self._enforce_realtime_rate_limit()

                logger.info(f"[API调用] ak.stock_zh_a_spot_em() 获取A股实时行情... (attempt {attempt}/2)")
                api_start = time.time()
                df = ak.stock_zh_a_spot_em()
                logger.info(
                    f"[API返回] ak.stock_zh_a_spot_em 成功: 返回 {len(df)} 只股票, "
                    f"耗时 {time.time() - api_start:.2f}s"
                )
                circuit_breaker.record_success(source_key)
                break
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                last_error = e
                logger.info(f"[API错误] ak.stock_zh_a_spot_em 获取失败 (attempt {attempt}/2): {e}")
                time.sleep(min(2 ** attempt, 5))

        # 更新缓存：成功缓存数据；失败也缓存空数据，避免同一轮任务对同一接口反复请求
        if df is None:
            logger.info(f"[API错误] ak.stock_zh_a_spot_em 最终失败: {last_error}")
            circuit_breaker.record_failure(source_key, str(last_error))
            df = pd.DataFrame()
        _realtime_cache['data'] = df
        _realtime_cache['timestamp'] = current_time
        # 空/失败结果只做短负缓存：既避免同一轮任务反复打接口，又能让上游恢复后
        # 30s 内自愈，不会把整个东财源污染 20 分钟
        is_empty = df is None or df.empty
        _realtime_cache['ttl'] = (
            _REALTIME_EMPTY_CACHE_TTL if is_empty else _REALTIME_FULL_CACHE_TTL
        )
        logger.info(
            "[缓存更新] A股实时行情(东财) 缓存已刷新，TTL=%ss%s",
            _realtime_cache['ttl'],
            "（空结果负缓存，30s 后自动重试）" if is_empty else "",
        )
        return df

    def _get_stock_realtime_quote_em(self, stock_code: str, force_refresh: bool = False) -> Optional[UnifiedRealtimeQuote]:
        """
        获取普通 A 股实时行情数据（东方财富数据源）

        数据来源：ak.stock_zh_a_spot_em()
        优点：数据最全，含量比、换手率、市盈率、市净率、总市值、流通市值等
        缺点：全量拉取，数据量大，容易超时/限流
        """
        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_em"

        try:
            # 检查缓存
            current_time = time.time()
            if (not force_refresh and _realtime_cache['data'] is not None and
                current_time - _realtime_cache['timestamp'] < _realtime_cache['ttl']):
                df = _realtime_cache['data']
                cache_age = int(current_time - _realtime_cache['timestamp'])
                logger.debug(f"[缓存命中] A股实时行情(东财) - 缓存年龄 {cache_age}s/{_realtime_cache['ttl']}s")
            else:
                # 单飞：全市场快照刷新只允许一个线程执行（见 _realtime_em_refresh_lock 注释）。
                # 抢不到锁说明已有线程在刷，直接放弃东财这个源，让调用方去试
                # sina / tencent 的单只轻量接口，避免每个冷启动请求都白等一遍分钟级抓取。
                if not _realtime_em_refresh_lock.acquire(blocking=False):
                    logger.info("[缓存未命中] A股实时行情(东财) 正由其他线程刷新，跳过等待")
                    return None
                try:
                    df = self._refresh_em_snapshot()
                finally:
                    _realtime_em_refresh_lock.release()

            if df is None or df.empty:
                logger.info(f"[实时行情] A股实时行情数据为空，跳过 {stock_code}")
                return None

            # 查找指定股票
            row = df[df['代码'] == stock_code]
            if row.empty:
                logger.info(f"[API返回] 未找到股票 {stock_code} 的实时行情")
                return None

            row = row.iloc[0]

            # 使用 realtime_types.py 中的统一转换函数
            quote = UnifiedRealtimeQuote(
                code=stock_code,
                name=str(row.get('名称', '')),
                source=RealtimeSource.AKSHARE_EM,
                price=safe_float(row.get('最新价')),
                change_pct=safe_float(row.get('涨跌幅')),
                change_amount=safe_float(row.get('涨跌额')),
                volume=safe_int(row.get('成交量')),
                amount=safe_float(row.get('成交额')),
                volume_ratio=safe_float(row.get('量比')),
                turnover_rate=safe_float(row.get('换手率')),
                amplitude=safe_float(row.get('振幅')),
                open_price=safe_float(row.get('今开')),
                high=safe_float(row.get('最高')),
                low=safe_float(row.get('最低')),
                pe_ratio=safe_float(row.get('市盈率-动态')),
                pb_ratio=safe_float(row.get('市净率')),
                total_mv=safe_float(row.get('总市值')),
                circ_mv=safe_float(row.get('流通市值')),
                change_60d=safe_float(row.get('60日涨跌幅')),
                high_52w=safe_float(row.get('52周最高')),
                low_52w=safe_float(row.get('52周最低')),
            )

            logger.info(f"[实时行情-东财] {stock_code} {quote.name}: 价格={quote.price}, 涨跌={quote.change_pct}%, "
                       f"量比={quote.volume_ratio}, 换手率={quote.turnover_rate}%")
            return quote

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.info(f"[API错误] 获取 {stock_code} 实时行情(东财)失败: {e}")
            circuit_breaker.record_failure(source_key, str(e))
            return None

    def _get_stock_realtime_quote_sina(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取普通 A 股实时行情数据（新浪财经数据源）

        数据来源：新浪财经接口（直连，单股票查询）
        优点：单股票查询，负载小，速度快
        缺点：数据字段较少，无量比/PE/PB等

        接口格式：http://hq.sinajs.cn/list=sh600519,sz000001
        """
        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_sina"
        symbol = _to_sina_tx_symbol(stock_code)
        url = f"http://{SINA_REALTIME_ENDPOINT}={symbol}"
        api_start = time.time()

        try:
            headers = {
                'Referer': 'http://finance.sina.com.cn',
                'User-Agent': random.choice(USER_AGENTS)
            }

            logger.info(
                f"[API调用] 新浪财经接口获取 {stock_code} 实时行情: endpoint={SINA_REALTIME_ENDPOINT}, symbol={symbol}"
            )

            self._enforce_realtime_rate_limit()
            # 新浪行情接口总时长限 3s 快速失败（持续慢流时掐断，避免批量串行卡顿）
            response = _realtime_get_with_deadline(url, headers, timeout_total=3.0)
            response.encoding = 'gbk'
            api_elapsed = time.time() - api_start

            if response.status_code != 200:
                failure_message = _build_realtime_failure_message(
                    source_name="新浪",
                    endpoint=SINA_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="http_status",
                    detail=f"HTTP {response.status_code}",
                    elapsed=api_elapsed,
                    error_type="HTTPStatus",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            # 解析数据：var hq_str_sh600519="贵州茅台,1866.000,1870.000,..."
            content = response.text.strip()
            if '=""' in content or not content:
                failure_message = _build_realtime_failure_message(
                    source_name="新浪",
                    endpoint=SINA_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="empty_response",
                    detail="empty quote payload",
                    elapsed=api_elapsed,
                    error_type="EmptyResponse",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            # 提取引号内的数据
            data_start = content.find('"')
            data_end = content.rfind('"')
            if data_start == -1 or data_end == -1:
                failure_message = _build_realtime_failure_message(
                    source_name="新浪",
                    endpoint=SINA_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="malformed_payload",
                    detail="quote payload missing quotes",
                    elapsed=api_elapsed,
                    error_type="MalformedPayload",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            data_str = content[data_start+1:data_end]
            fields = data_str.split(',')

            if len(fields) < 32:
                failure_message = _build_realtime_failure_message(
                    source_name="新浪",
                    endpoint=SINA_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="insufficient_fields",
                    detail=f"field_count={len(fields)}",
                    elapsed=api_elapsed,
                    error_type="InsufficientFields",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            circuit_breaker.record_success(source_key)

            # 新浪数据字段顺序：
            # 0:名称 1:今开 2:昨收 3:最新价 4:最高 5:最低 6:买一价 7:卖一价
            # 8:成交量(股) 9:成交额(元) ... 30:日期 31:时间
            # 使用 realtime_types.py 中的统一转换函数
            price = safe_float(fields[3])
            pre_close = safe_float(fields[2])
            change_pct = None
            change_amount = None
            if price and pre_close and pre_close > 0:
                change_amount = price - pre_close
                change_pct = (change_amount / pre_close) * 100

            quote = UnifiedRealtimeQuote(
                code=stock_code,
                name=fields[0],
                source=RealtimeSource.AKSHARE_SINA,
                price=price,
                change_pct=change_pct,
                change_amount=change_amount,
                volume=safe_int(fields[8]),  # 成交量（股）
                amount=safe_float(fields[9]),  # 成交额（元）
                open_price=safe_float(fields[1]),
                high=safe_float(fields[4]),
                low=safe_float(fields[5]),
                pre_close=pre_close,
            )

            logger.info(
                f"[实时行情-新浪] {stock_code} {quote.name}: endpoint={SINA_REALTIME_ENDPOINT}, "
                f"价格={quote.price}, 涨跌={quote.change_pct}, 成交量={quote.volume}, elapsed={api_elapsed:.2f}s"
            )
            return quote

        except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
            api_elapsed = time.time() - api_start
            category, detail = _classify_realtime_http_error(e)
            failure_message = _build_realtime_failure_message(
                source_name="新浪",
                endpoint=SINA_REALTIME_ENDPOINT,
                stock_code=stock_code,
                symbol=symbol,
                category=category,
                detail=detail,
                elapsed=api_elapsed,
                error_type=type(e).__name__,
            )
            logger.info(failure_message)
            circuit_breaker.record_failure(source_key, failure_message)
            return None

    def _get_stock_realtime_quote_tencent(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取普通 A 股实时行情数据（腾讯财经数据源）

        数据来源：腾讯财经接口（直连，单股票查询）
        优点：单股票查询，负载小，包含换手率
        缺点：无量比/PE/PB等估值数据

        接口格式：http://qt.gtimg.cn/q=sh600519,sz000001
        """
        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_tencent"
        symbol = _to_sina_tx_symbol(stock_code)
        url = f"http://{TENCENT_REALTIME_ENDPOINT}={symbol}"
        api_start = time.time()

        try:
            headers = {
                'Referer': 'http://finance.qq.com',
                'User-Agent': random.choice(USER_AGENTS)
            }

            logger.info(
                f"[API调用] 腾讯财经接口获取 {stock_code} 实时行情: endpoint={TENCENT_REALTIME_ENDPOINT}, symbol={symbol}"
            )

            self._enforce_realtime_rate_limit()
            # 腾讯行情接口总时长限 3s 快速失败（2026-10-04 线上实测持续慢流 2.8~4.8s）
            response = _realtime_get_with_deadline(url, headers, timeout_total=3.0)
            response.encoding = 'gbk'
            api_elapsed = time.time() - api_start

            if response.status_code != 200:
                failure_message = _build_realtime_failure_message(
                    source_name="腾讯",
                    endpoint=TENCENT_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="http_status",
                    detail=f"HTTP {response.status_code}",
                    elapsed=api_elapsed,
                    error_type="HTTPStatus",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            content = response.text.strip()
            if '=""' in content or not content:
                failure_message = _build_realtime_failure_message(
                    source_name="腾讯",
                    endpoint=TENCENT_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="empty_response",
                    detail="empty quote payload",
                    elapsed=api_elapsed,
                    error_type="EmptyResponse",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            # 提取数据
            data_start = content.find('"')
            data_end = content.rfind('"')
            if data_start == -1 or data_end == -1:
                failure_message = _build_realtime_failure_message(
                    source_name="腾讯",
                    endpoint=TENCENT_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="malformed_payload",
                    detail="quote payload missing quotes",
                    elapsed=api_elapsed,
                    error_type="MalformedPayload",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            data_str = content[data_start+1:data_end]
            fields = data_str.split('~')

            if len(fields) < 45:
                failure_message = _build_realtime_failure_message(
                    source_name="腾讯",
                    endpoint=TENCENT_REALTIME_ENDPOINT,
                    stock_code=stock_code,
                    symbol=symbol,
                    category="insufficient_fields",
                    detail=f"field_count={len(fields)}",
                    elapsed=api_elapsed,
                    error_type="InsufficientFields",
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)
                return None

            circuit_breaker.record_success(source_key)

            # 字段映射见 _build_tencent_realtime_quote（与批量接口共用）
            quote = _build_tencent_realtime_quote(stock_code, data_str)

            logger.info(
                f"[实时行情-腾讯] {stock_code} {quote.name}: endpoint={TENCENT_REALTIME_ENDPOINT}, "
                f"价格={quote.price}, 涨跌={quote.change_pct}%, 量比={quote.volume_ratio}, "
                f"换手率={quote.turnover_rate}%, elapsed={api_elapsed:.2f}s"
            )
            return quote

        except Exception as e:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
            api_elapsed = time.time() - api_start
            category, detail = _classify_realtime_http_error(e)
            failure_message = _build_realtime_failure_message(
                source_name="腾讯",
                endpoint=TENCENT_REALTIME_ENDPOINT,
                stock_code=stock_code,
                symbol=symbol,
                category=category,
                detail=detail,
                elapsed=api_elapsed,
                error_type=type(e).__name__,
            )
            logger.info(failure_message)
            circuit_breaker.record_failure(source_key, failure_message)
            return None

    def get_realtime_quotes_batch(self, stock_codes: List[str]) -> Dict[str, UnifiedRealtimeQuote]:
        """腾讯多 symbol 批量行情（A 股）：一次 HTTP 拉取多只，返回已解析成功的映射。

        线上 `/api/v1/realtime/quotes` 曾对每只票单独外呼腾讯（0.2~0.5s/只），
        50 只票单次请求 5s+、每分钟 700+ 次外呼，把机器的一整核打满。
        腾讯接口本身支持 `q=sh600519,sz000001`，这里按 chunk 合并请求。

        失败/缺失的代码不出现在返回值里，由调用方逐只链路兜底，因此本方法不抛异常。
        """
        result: Dict[str, UnifiedRealtimeQuote] = {}
        codes = [c.strip() for c in (stock_codes or []) if c and c.strip()]
        if not codes:
            return result

        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_tencent"
        headers = {
            'Referer': 'http://finance.qq.com',
            'User-Agent': random.choice(USER_AGENTS),
        }

        for start in range(0, len(codes), TENCENT_BATCH_QUOTE_CHUNK_SIZE):
            chunk = codes[start:start + TENCENT_BATCH_QUOTE_CHUNK_SIZE]
            symbol_to_code = {_to_sina_tx_symbol(c): c for c in chunk}
            url = f"http://{TENCENT_REALTIME_ENDPOINT}={','.join(symbol_to_code)}"
            api_start = time.time()
            try:
                self._enforce_realtime_rate_limit()
                response = _realtime_get_with_deadline(url, headers, timeout_total=3.0)
                response.encoding = 'gbk'
                api_elapsed = time.time() - api_start

                if response.status_code != 200:
                    failure_message = _build_realtime_failure_message(
                        source_name="腾讯",
                        endpoint=TENCENT_REALTIME_ENDPOINT,
                        stock_code=f"batch({len(chunk)})",
                        symbol=",".join(symbol_to_code)[:120],
                        category="http_status",
                        detail=f"HTTP {response.status_code}",
                        elapsed=api_elapsed,
                        error_type="HTTPStatus",
                    )
                    logger.info(failure_message)
                    circuit_breaker.record_failure(source_key, failure_message)
                    continue

                content = response.text.strip()
                if not content:
                    failure_message = _build_realtime_failure_message(
                        source_name="腾讯",
                        endpoint=TENCENT_REALTIME_ENDPOINT,
                        stock_code=f"batch({len(chunk)})",
                        symbol=",".join(symbol_to_code)[:120],
                        category="empty_response",
                        detail="empty quote payload",
                        elapsed=api_elapsed,
                        error_type="EmptyResponse",
                    )
                    logger.info(failure_message)
                    circuit_breaker.record_failure(source_key, failure_message)
                    continue

                parsed = 0
                # 腾讯多 symbol 返回形如 `v_sh600519="...";\nv_sz000001="...";`，换行与分号都可能作分隔
                for segment in content.replace('\n', ';').split(';'):
                    segment = segment.strip()
                    if not segment.startswith('v_') or '="' not in segment:
                        continue
                    symbol, _, payload = segment.partition('=')
                    data_str = payload.strip().strip('"')
                    if not data_str:
                        continue
                    code = symbol_to_code.get(symbol[2:])
                    if code is None:
                        continue
                    if len(data_str.split('~')) < 45:
                        continue
                    result[code] = _build_tencent_realtime_quote(code, data_str)
                    parsed += 1

                if parsed:
                    circuit_breaker.record_success(source_key)
                logger.info(
                    "[实时行情-腾讯] 批量 %d 只: endpoint=%s, 成功 %d, elapsed=%.2fs",
                    len(chunk),
                    TENCENT_REALTIME_ENDPOINT,
                    parsed,
                    api_elapsed,
                )
            except Exception as e:  # noqa: BLE001 - 单分片失败不阻断其余分片
                api_elapsed = time.time() - api_start
                category, detail = _classify_realtime_http_error(e)
                failure_message = _build_realtime_failure_message(
                    source_name="腾讯",
                    endpoint=TENCENT_REALTIME_ENDPOINT,
                    stock_code=f"batch({len(chunk)})",
                    symbol=",".join(symbol_to_code)[:120],
                    category=category,
                    detail=detail,
                    elapsed=api_elapsed,
                    error_type=type(e).__name__,
                )
                logger.info(failure_message)
                circuit_breaker.record_failure(source_key, failure_message)

        return result

    def _get_etf_realtime_quote(self, stock_code: str, force_refresh: bool = False) -> Optional[UnifiedRealtimeQuote]:
        """
        获取 ETF 基金实时行情数据

        数据来源：ak.fund_etf_spot_em()
        包含：最新价、涨跌幅、成交量、成交额、换手率等

        Args:
            stock_code: ETF 代码

        Returns:
            UnifiedRealtimeQuote 对象，获取失败返回 None
        """
        import akshare as ak
        circuit_breaker = get_realtime_circuit_breaker()
        source_key = "akshare_et"

        try:
            # 检查缓存
            current_time = time.time()
            if (_etf_realtime_cache['data'] is not None and
                current_time - _etf_realtime_cache['timestamp'] < _etf_realtime_cache['ttl']):
                df = _etf_realtime_cache['data']
                logger.debug("[缓存命中] 使用缓存的ETF实时行情数据")
            else:
                last_error: Optional[Exception] = None
                df = None
                for attempt in range(1, 3):
                    try:
                        # 防封禁策略
                        self._set_random_user_agent()
                        self._enforce_realtime_rate_limit()

                        logger.info(f"[API调用] ak.fund_etf_spot_em() 获取ETF实时行情... (attempt {attempt}/2)")
                        import time as _time
                        api_start = _time.time()

                        df = ak.fund_etf_spot_em()

                        api_elapsed = _time.time() - api_start
                        logger.info(f"[API返回] ak.fund_etf_spot_em 成功: 返回 {len(df)} 只ETF, 耗时 {api_elapsed:.2f}s")
                        circuit_breaker.record_success(source_key)
                        break
                    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                        last_error = e
                        logger.info(f"[API错误] ak.fund_etf_spot_em 获取失败 (attempt {attempt}/2): {e}")
                        time.sleep(min(2 ** attempt, 5))

                if df is None:
                    logger.info(f"[API错误] ak.fund_etf_spot_em 最终失败: {last_error}")
                    circuit_breaker.record_failure(source_key, str(last_error))
                    df = pd.DataFrame()
                _etf_realtime_cache['data'] = df
                _etf_realtime_cache['timestamp'] = current_time
                # 同 A股：空/失败结果只做 30s 短负缓存，避免污染整条 ETF 行情链路
                _etf_realtime_cache['ttl'] = (
                    _REALTIME_EMPTY_CACHE_TTL if (df is None or df.empty) else _REALTIME_FULL_CACHE_TTL
                )

            if df is None or df.empty:
                logger.info(f"[实时行情] ETF实时行情数据为空，跳过 {stock_code}")
                return None

            # 查找指定 ETF
            row = df[df['代码'] == stock_code]
            if row.empty:
                logger.info(f"[API返回] 未找到 ETF {stock_code} 的实时行情")
                return None

            row = row.iloc[0]

            # 使用 realtime_types.py 中的统一转换函数
            # ETF 行情数据构建
            quote = UnifiedRealtimeQuote(
                code=stock_code,
                name=str(row.get('名称', '')),
                source=RealtimeSource.AKSHARE_EM,
                price=safe_float(row.get('最新价')),
                change_pct=safe_float(row.get('涨跌幅')),
                change_amount=safe_float(row.get('涨跌额')),
                volume=safe_int(row.get('成交量')),
                amount=safe_float(row.get('成交额')),
                volume_ratio=safe_float(row.get('量比')),
                turnover_rate=safe_float(row.get('换手率')),
                amplitude=safe_float(row.get('振幅')),
                open_price=safe_float(row.get('开盘价')),
                high=safe_float(row.get('最高价')),
                low=safe_float(row.get('最低价')),
                total_mv=safe_float(row.get('总市值')),
                circ_mv=safe_float(row.get('流通市值')),
                high_52w=safe_float(row.get('52周最高')),
                low_52w=safe_float(row.get('52周最低')),
            )

            logger.info(f"[ETF实时行情] {stock_code} {quote.name}: 价格={quote.price}, 涨跌={quote.change_pct}%, "
                       f"换手率={quote.turnover_rate}%")
            return quote

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.info(f"[API错误] 获取 ETF {stock_code} 实时行情失败: {e}")
            circuit_breaker.record_failure(source_key, str(e))
            return None

    def _get_hk_realtime_quote(self, stock_code: str) -> Optional[UnifiedRealtimeQuote]:
        """
        获取港股实时行情数据

        主数据源：ak.stock_hk_spot_em()（东方财富）
        备用数据源：ak.stock_hk_spot()（新浪）
        包含：最新价、涨跌幅、成交量、成交额等

        Args:
            stock_code: 港股代码

        Returns:
            UnifiedRealtimeQuote 对象，获取失败返回 None
        """
        import akshare as ak
        circuit_breaker = get_realtime_circuit_breaker()
        em_key = "akshare_hk_em"
        sina_key = "akshare_hk_sina"

        # 防封禁策略
        self._set_random_user_agent()
        self._enforce_rate_limit()

        # 确保代码格式正确（5位数字）
        raw_code = stock_code.strip().lower()
        if raw_code.endswith('.hk'):
            raw_code = raw_code[:-3]
        if raw_code.startswith('hk'):
            raw_code = raw_code[2:]
        code = raw_code.zfill(5)

        # --- 主数据源：东方财富 ---
        if circuit_breaker.is_available(em_key):
            try:
                logger.info("[API调用] ak.stock_hk_spot_em() 获取港股实时行情...")
                import time as _time
                api_start = _time.time()

                df = ak.stock_hk_spot_em()

                api_elapsed = _time.time() - api_start
                logger.info(f"[API返回] ak.stock_hk_spot_em 成功: 返回 {len(df)} 只港股, 耗时 {api_elapsed:.2f}s")
                circuit_breaker.record_success(em_key)

                # 查找指定港股
                row = df[df['代码'] == code]
                if row.empty:
                    logger.info(f"[API返回] 未找到港股 {code} 的实时行情 (stock_hk_spot_em)")
                else:
                    row = row.iloc[0]
                    quote = UnifiedRealtimeQuote(
                        code=stock_code,
                        name=str(row.get('名称', '')),
                        source=RealtimeSource.AKSHARE_EM,
                        price=safe_float(row.get('最新价')),
                        change_pct=safe_float(row.get('涨跌幅')),
                        change_amount=safe_float(row.get('涨跌额')),
                        volume=safe_int(row.get('成交量')),
                        amount=safe_float(row.get('成交额')),
                        volume_ratio=safe_float(row.get('量比')),
                        turnover_rate=safe_float(row.get('换手率')),
                        amplitude=safe_float(row.get('振幅')),
                        pe_ratio=safe_float(row.get('市盈率')),
                        pb_ratio=safe_float(row.get('市净率')),
                        total_mv=safe_float(row.get('总市值')),
                        circ_mv=safe_float(row.get('流通市值')),
                        high_52w=safe_float(row.get('52周最高')),
                        low_52w=safe_float(row.get('52周最低')),
                    )
                    logger.info(f"[港股实时行情] {stock_code} {quote.name}: 价格={quote.price}, 涨跌={quote.change_pct}%, "
                                f"换手率={quote.turnover_rate}%")
                    return quote

            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.warning(f"[API错误] ak.stock_hk_spot_em 获取港股 {stock_code} 失败: {e}，尝试 stock_hk_spot 备用接口")
                circuit_breaker.record_failure(em_key, str(e))
        else:
            logger.info(f"[熔断] 数据源 {em_key} 处于熔断状态，尝试使用备用链路")

        # --- 备用数据源：新浪 ---
        if not circuit_breaker.is_available(sina_key):
            logger.info(f"[熔断] 数据源 {sina_key} 处于熔断状态，跳过备用链路")
            return None

        try:
            logger.info("[API调用] ak.stock_hk_spot() 获取港股实时行情（备用）...")
            import time as _time
            api_start = _time.time()

            df_spot = ak.stock_hk_spot()

            api_elapsed = _time.time() - api_start
            logger.info(f"[API返回] ak.stock_hk_spot 成功: 返回 {len(df_spot)} 只港股, 耗时 {api_elapsed:.2f}s")

            row = df_spot[df_spot['代码'] == code]
            if row.empty:
                logger.info(f"[API返回] 未找到港股 {code} 的实时行情 (stock_hk_spot)")
                return None

            row = row.iloc[0]
            quote = UnifiedRealtimeQuote(
                code=stock_code,
                name=str(row.get('名称', '')),
                source=RealtimeSource.AKSHARE_EM,
                price=safe_float(row.get('最新价')),
                change_pct=safe_float(row.get('涨跌幅')),
                change_amount=safe_float(row.get('涨跌额')),
                volume=safe_int(row.get('成交量')),
                amount=safe_float(row.get('成交额')),
            )
            circuit_breaker.record_success(sina_key)
            logger.info(f"[港股实时行情-备用] {stock_code} {quote.name}: 价格={quote.price}, 涨跌={quote.change_pct}%")
            return quote

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.info(f"[API错误] ak.stock_hk_spot 备用接口也失败: {e}")
            circuit_breaker.record_failure(sina_key, str(e))
            return None

    def _report_chip_transport_failure(self, reason: str) -> None:
        """把筹码接口的传输层失败上报给筹码熔断器（上报失败不得影响主流程）。

        为什么要在 fetcher 内部上报：ak.stock_cyq_em 的异常会被 get_chip_distribution
        吞成 None 返回，DataFetcherManager 拿不到异常，只能走 record_inconclusive——
        而它在 CLOSED 态是空操作，于是熔断器永远触发不了，每次请求都要白等一整个硬超时
        （历史故障：几乎每次筹码都耗时 ~3.1s 才降级回本地估算）。
        熔断器 key 必须与 DataFetcherManager.get_chip_distribution 的生成规则一致：
        f"{fetcher.name.replace('Fetcher', '').lower()}_chip"。
        """
        try:
            from .realtime_types import get_chip_circuit_breaker

            source_key = f"{self.name.replace('Fetcher', '').lower()}_chip"
            get_chip_circuit_breaker().record_failure(source_key, reason)
        except Exception:  # noqa: BLE001 - 熔断器上报失败绝不能影响筹码主流程
            logger.debug("[筹码分布] 筹码熔断器上报失败（忽略）", exc_info=True)

    def get_chip_distribution(self, stock_code: str) -> Optional[ChipDistribution]:
        """
        获取筹码分布数据

        数据来源：ak.stock_cyq_em()
        包含：获利比例、平均成本、筹码集中度

        注意：ETF/指数没有筹码分布数据，会直接返回 None

        Args:
            stock_code: 股票代码

        Returns:
            ChipDistribution 对象（最新一天的数据），获取失败返回 None
        """
        import akshare as ak

        # 美股没有筹码分布数据（Akshare 不支持）
        if _is_us_code(stock_code):
            logger.debug(f"[API跳过] {stock_code} 是美股，无筹码分布数据")
            return None

        # 港股没有筹码分布数据（stock_cyq_em 是 A 股专属接口）
        if _is_hk_code(stock_code):
            logger.debug(f"[API跳过] {stock_code} 是港股，无筹码分布数据")
            return None

        # ETF/指数没有筹码分布数据
        if _is_etf_code(stock_code):
            logger.debug(f"[API跳过] {stock_code} 是 ETF/指数，无筹码分布数据")
            return None

        # py_mini_racer(V8) 原生崩溃治理（2026-11-21 Windows WER 取证）：
        # ak.stock_cyq_em 每次调用都会 new MiniRacer，近 30 天本机 python.exe 10 次崩溃中
        # 9 次故障模块为 mini_racer.dll（0x80000003，故障偏移一致），进程级互斥无法覆盖
        # V8 的整个生命周期；本机东财 push2his 又处于 IP 级风控（实测 15/15 ConnectionError），
        # 远程调用只剩崩溃风险、没有数据收益。默认直接返回 None，由上层
        # DataFetcherManager 走本地 K 线 CYQ 估算兜底（忠实复刻东财算法）。
        # 确认网络可用且接受该风险时，设 AKSHARE_CHIP_REMOTE_ENABLED=1 可恢复真实接口。
        if os.getenv("AKSHARE_CHIP_REMOTE_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
            logger.debug(f"[API跳过] {stock_code} 远程筹码接口默认禁用，使用本地 K 线 CYQ 估算")
            return None

        try:
            # 防封禁策略
            self._set_random_user_agent()
            # 筹码接口每次分析只调用一次，且东财 stock_cyq_em 常被风控快速拒绝；
            # 这里用轻量节流替代默认 random_sleep(2~5s)，避免每次分析白等 2~5 秒
            self._enforce_realtime_rate_limit()

            logger.info(f"[API调用] ak.stock_cyq_em(symbol={stock_code}) 获取筹码分布...")
            import threading as _threading
            import time as _time
            api_start = _time.time()

            from .base import normalize_stock_code
            ak_code = normalize_stock_code(stock_code)

            df = None
            last_error = None
            chip_call_result: Dict[str, Any] = {}
            abandoned = _threading.Event()

            def _fetch_cyq():
                # 进程级互斥：stock_cyq_em 内部初始化 py_mini_racer(V8)，
                # 并发初始化会直接把进程打成 SIGSEGV（2026-11-17 线上现场）。
                if not _CHIP_EM_CALL_LOCK.acquire(timeout=_AKSHARE_CHIP_CALL_TIMEOUT):
                    chip_call_result["error"] = (
                        f"等待 stock_cyq_em 互斥锁超时(>{_AKSHARE_CHIP_CALL_TIMEOUT:g}s)，"
                        "上一次调用仍未释放"
                    )
                    return
                try:
                    # 主线程已因硬超时放弃，被遗弃的线程不得再发起真实调用，
                    # 否则又会与新的调用并发初始化 V8。
                    if abandoned.is_set():
                        return
                    chip_call_result["df"] = ak.stock_cyq_em(symbol=ak_code)
                except BaseException as exc:  # noqa: BLE001 - 线程内异常需回传主线程处理
                    chip_call_result["error"] = exc
                finally:
                    _CHIP_EM_CALL_LOCK.release()

            # daemon 线程 + join 硬超时：避免 akshare 底层请求无 timeout 时挂死整条分析链路。
            # 这里不能用 ThreadPoolExecutor 的 with 语句，其退出时会 shutdown(wait=True) 阻塞等待
            # 卡死的线程，导致超时保护完全失效（历史故障：单次调用阻塞 2758s）。
            worker = _threading.Thread(
                target=_fetch_cyq,
                name=f"akshare-chip-{ak_code}",
                daemon=True,
            )
            worker.start()
            worker.join(_AKSHARE_CHIP_CALL_TIMEOUT)

            if worker.is_alive():
                abandoned.set()
                last_error = f"stock_cyq_em 超时(>{_AKSHARE_CHIP_CALL_TIMEOUT:g}s)，放弃重试，触发本地估算兜底"
                logger.warning(
                    f"[API超时] {ak_code} stock_cyq_em 超过 {_AKSHARE_CHIP_CALL_TIMEOUT:g}s 无响应，快速失败"
                )
                df = None
            elif "error" in chip_call_result:
                last_error = chip_call_result["error"]
                logger.warning(f"[API错误] ak.stock_cyq_em(symbol={ak_code}) 获取失败: {last_error}")
                df = None
            else:
                df = chip_call_result.get("df")

            api_elapsed = _time.time() - api_start


            if df is None or df.empty:
                logger.warning(f"[API返回] ak.stock_cyq_em 返回空数据或最终失败, 耗时 {api_elapsed:.2f}s, error: {last_error}")
                if last_error:
                    # 传输层失败（硬超时 / 连接被风控秒断）：主动上报筹码熔断器，
                    # 连续失败达阈值后直接跳过远端、走本地估算，避免每次白等硬超时。
                    # last_error 为 None 表示接口正常返回了空表（如新上市无筹码数据），
                    # 这种情况不计入熔断，避免误伤。
                    self._report_chip_transport_failure(str(last_error))
                return None

            logger.info(f"[API返回] ak.stock_cyq_em 成功: 返回 {len(df)} 天数据, 耗时 {api_elapsed:.2f}s")
            logger.debug(f"[API返回] 筹码数据列名: {list(df.columns)}")

            # 取最近两天数据，用于差分估算主力持仓动向（成本下移+获利扩大=吸筹）
            latest = df.iloc[-1]
            prev = df.iloc[-2] if len(df) >= 2 else None

            def _safe_ratio(val) -> Optional[float]:
                v = safe_float(val)
                if v is None:
                    return None
                # ak.stock_cyq_em 的获利比例本身是 0~1 占比；仅兼容历史上返回百分数(>1)的口径
                return v / 100.0 if abs(v) > 1 else v

            # 主力动向：平均成本与获利比例的相对变化
            main_force_trend = "neutral"
            main_force_desc = ""
            main_force_score = 0.0
            if prev is not None:
                cost_prev = safe_float(prev.get('平均成本'))
                cost_now = safe_float(latest.get('平均成本'))
                profit_prev = _safe_ratio(prev.get('获利比例'))
                profit_now = _safe_ratio(latest.get('获利比例'))
                if cost_prev and cost_now and profit_prev is not None and profit_now is not None:
                    cost_chg = (cost_now - cost_prev) / cost_prev
                    profit_chg = profit_now - profit_prev
                    # 成本下移 + 获利扩大 → 吸筹；成本上移 + 获利收窄 → 派发
                    if cost_chg <= -0.005 and profit_chg >= 0.02:
                        main_force_trend = "accumulating"
                        main_force_score = min(1.0, 0.4 + abs(cost_chg) * 10 + profit_chg * 2)
                        main_force_desc = f"筹码成本下移 {abs(cost_chg)*100:.1f}% 且获利比例扩大，主力吸筹迹象"
                    elif cost_chg >= 0.005 and profit_chg <= -0.02:
                        main_force_trend = "distributing"
                        main_force_score = max(-1.0, -0.4 - cost_chg * 10 - abs(profit_chg) * 2)
                        main_force_desc = f"筹码成本上移 {cost_chg*100:.1f}% 且获利比例收窄，主力派发迹象"
                    else:
                        main_force_desc = "筹码成本与获利比例变化平稳，主力动向中性"

            # 使用 realtime_types.py 中的统一转换函数
            chip = ChipDistribution(
                code=stock_code,
                date=str(latest.get('日期', '')),
                profit_ratio=safe_float(latest.get('获利比例')),
                avg_cost=safe_float(latest.get('平均成本')),
                cost_90_low=safe_float(latest.get('90成本-低')),
                cost_90_high=safe_float(latest.get('90成本-高')),
                concentration_90=safe_float(latest.get('90集中度')),
                cost_70_low=safe_float(latest.get('70成本-低')),
                cost_70_high=safe_float(latest.get('70成本-高')),
                concentration_70=safe_float(latest.get('70集中度')),
                main_force_trend=main_force_trend,
                main_force_desc=main_force_desc,
                main_force_score=round(main_force_score, 3),
            )

            logger.info(f"[筹码分布] {stock_code} 日期={chip.date}: 获利比例={chip.profit_ratio:.1%}, "
                       f"平均成本={chip.avg_cost}, 90%集中度={chip.concentration_90:.2%}, "
                       f"70%集中度={chip.concentration_70:.2%}")
            return chip

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[API错误] 获取 {stock_code} 筹码分布失败: {e}")
            return None

    def get_stock_fund_flow(self, stock_code: str) -> Optional[Dict[str, Any]]:
        """获取个股近期主力资金流向"""
        if not stock_code or len(stock_code) < 6:
            return None

        symbol = stock_code[-6:]
        market = "sh" if symbol.startswith(("6", "5")) else "sz"

        try:
            import akshare as ak

            def _fetch_flow():
                return ak.stock_individual_fund_flow(stock=symbol, market=market)

            df = _akshare_call_with_timeout(_fetch_flow, timeout=5)

            if df is not None and not df.empty:
                latest = df.iloc[-1]
                return {
                    "date": str(latest.get("日期", "")),
                    "main_net_inflow": self._safe_float(latest.get("主力净流入-净额", 0)),
                    "main_net_inflow_ratio": self._safe_float(latest.get("主力净流入-净占比", 0)),
                    "super_large_inflow": self._safe_float(latest.get("超大单净流入-净额", 0)),
                    "large_inflow": self._safe_float(latest.get("大单净流入-净额", 0)),
                    "medium_inflow": self._safe_float(latest.get("中单净流入-净额", 0)),
                    "small_inflow": self._safe_float(latest.get("小单净流入-净额", 0))
                }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[API错误] 获取 {stock_code} 资金流向失败: {e}")

        return None

    def get_enhanced_data(self, stock_code: str, days: int = 60) -> Dict[str, Any]:
        """
        获取增强数据（历史K线 + 实时行情 + 筹码分布）

        Args:
            stock_code: 股票代码
            days: 历史数据天数

        Returns:
            包含所有数据的字典
        """
        result = {
            'code': stock_code,
            'daily_data': None,
            'realtime_quote': None,
            'chip_distribution': None,
            'fund_flow': None,
        }

        # 获取日线数据
        try:
            df = self.get_daily_data(stock_code, days=days)
            result['daily_data'] = df
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"获取 {stock_code} 日线数据失败: {e}")

        # 获取实时行情
        result['realtime_quote'] = self.get_realtime_quote(stock_code)

        # 获取筹码分布
        result['chip_distribution'] = self.get_chip_distribution(stock_code)

        # 获取资金流向
        result['fund_flow'] = self.get_stock_fund_flow(stock_code)

        return result

    def get_main_indices(self, region: str = "cn") -> Optional[List[Dict[str, Any]]]:
        """
        获取主要指数实时行情 (新浪接口)，仅支持 A 股
        """
        if region != "cn":
            return None
        import akshare as ak

        # 主要指数代码映射
        indices_map = {
            'sh000001': '上证指数',
            'sz399001': '深证成指',
            'sz399006': '创业板指',
            'sh000688': '科创50',
            'sh000016': '上证50',
            'sh000300': '沪深300',
        }

        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            # 使用 akshare 获取指数行情（新浪财经接口）
            df = ak.stock_zh_index_spot_sina()

            results = []
            if df is not None and not df.empty:
                for code, name in indices_map.items():
                    # 查找对应指数
                    row = df[df['代码'] == code]
                    if row.empty:
                        # 尝试带前缀查找
                        row = df[df['代码'].str.contains(code)]

                    if not row.empty:
                        row = row.iloc[0]
                        current = safe_float(row.get('最新价', 0))
                        prev_close = safe_float(row.get('昨收', 0))
                        high = safe_float(row.get('最高', 0))
                        low = safe_float(row.get('最低', 0))

                        # 计算振幅
                        amplitude = 0.0
                        if prev_close > 0:
                            amplitude = (high - low) / prev_close * 100

                        results.append({
                            'code': code,
                            'name': name,
                            'current': current,
                            'change': safe_float(row.get('涨跌额', 0)),
                            'change_pct': safe_float(row.get('涨跌幅', 0)),
                            'open': safe_float(row.get('今开', 0)),
                            'high': high,
                            'low': low,
                            'prev_close': prev_close,
                            'volume': safe_float(row.get('成交量', 0)),
                            'amount': safe_float(row.get('成交额', 0)),
                            'amplitude': amplitude,
                        })
            return results

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[Akshare] 获取指数行情失败: {e}")
            return None

    def get_market_stats(self) -> Optional[Dict[str, Any]]:
        """
        获取市场涨跌统计

        数据源优先级：
        1. 东财接口 (ak.stock_zh_a_spot_em)
        2. 新浪接口 (ak.stock_zh_a_spot)
        """
        import akshare as ak

        # 优先东财接口
        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            started_at = time.monotonic()
            logger.info(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot_em action=request_start"
            )
            df = ak.stock_zh_a_spot_em()
            elapsed = time.monotonic() - started_at
            logger.info(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot_em action=request_complete elapsed=%.2fs",
                elapsed,
            )
            if df is not None and not df.empty:
                return self._calc_market_stats(df)
            logger.warning(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot_em action=parse status=empty"
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot_em action=failed error=%s fallback=ak.stock_zh_a_spot",
                e,
            )

        # 东财失败后，尝试新浪接口。
        #
        # 新浪这个接口（ak.stock_zh_a_spot）是全市场分页抓取（约 70 页、单次约 1 分钟），
        # 代价远高于一次普通请求，且 akshare 官方 docstring 明确警告「重复运行会被新浪
        # 暂时封 IP」。因此这里必须加两层保护：
        #   1) 熔断：失败一次即冷却（默认 30 分钟，AKSHARE_SINA_SPOT_COOLDOWN_SECONDS 可调），
        #      避免 IP 已被封时反复重试；
        #   2) 单飞：同一时刻只允许一次分页抓取，其余请求立即放弃并走上层降级。
        breaker = get_sina_spot_circuit_breaker()
        if not breaker.is_available(_SINA_SPOT_SOURCE_KEY):
            logger.warning(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=skipped reason=circuit_open"
            )
            return None
        if not _SINA_SPOT_SINGLEFLIGHT_LOCK.acquire(blocking=False):
            logger.warning(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=skipped reason=already_running"
            )
            return None

        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            started_at = time.monotonic()
            logger.info(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=request_start"
            )
            df = ak.stock_zh_a_spot()
            elapsed = time.monotonic() - started_at
            logger.info(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=request_complete elapsed=%.2fs",
                elapsed,
            )
            if df is not None and not df.empty:
                breaker.record_success(_SINA_SPOT_SOURCE_KEY)
                return self._calc_market_stats(df)
            logger.warning(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=parse status=empty"
            )
            breaker.record_inconclusive(_SINA_SPOT_SOURCE_KEY)
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(
                "[MarketStats] component=market_stats provider=AkshareFetcher "
                "api=ak.stock_zh_a_spot action=failed error=%s",
                e,
            )
            breaker.record_failure(_SINA_SPOT_SOURCE_KEY, str(e))
        finally:
            _SINA_SPOT_SINGLEFLIGHT_LOCK.release()

        return None

    def _calc_market_stats(
        self,
        df: pd.DataFrame,
        ) -> Optional[Dict[str, Any]]:
        """从行情 DataFrame 计算涨跌统计。"""
        import numpy as np

        df = df.copy()

        # 1. 提取基础比对数据：最新价、昨收
        # 兼容不同接口返回的列名 sina/em efinance tushare xtdata
        code_col = next((c for c in ['代码', '股票代码', 'ts_code','stock_code'] if c in df.columns), None)
        name_col = next((c for c in ['名称', '股票名称','name','name'] if c in df.columns), None)
        close_col = next((c for c in ['最新价', '最新价', 'close','lastPrice'] if c in df.columns), None)
        pre_close_col = next((c for c in ['昨收', '昨日收盘', 'pre_close','lastClose'] if c in df.columns), None)
        amount_col = next((c for c in ['成交额', '成交额', 'amount','amount'] if c in df.columns), None)

        limit_up_count = 0
        limit_down_count = 0
        up_count = 0
        down_count = 0
        flat_count = 0

        for code, name, current_price, pre_close, amount in zip(
            df[code_col], df[name_col], df[close_col], df[pre_close_col], df[amount_col]
        , strict=False):

            # 停牌过滤 efinance 的停牌数据有时候会缺失价格显示为 '-'，em 显示为none
            if pd.isna(current_price) or pd.isna(pre_close) or current_price in ['-'] or pre_close in ['-'] or amount == 0:
                continue

            # em、efinance 为str 需要转换为float
            current_price = float(current_price)
            pre_close = float(pre_close)

            # 获取去除前缀的纯数字代码
            pure_code = normalize_stock_code(str(code))

            # A. 确定每只股票的涨跌幅比例 (使用纯数字代码判断)
            if is_bse_code(pure_code):
                ratio = 0.30
            elif is_kc_cy_stock(pure_code): #pure_code.startswith(('688', '30')):
                ratio = 0.20
            elif is_st_stock(name): #'ST' in str_name:
                ratio = 0.05
            else:
                ratio = 0.10

            # B. 严格按照 A 股规则计算涨跌停价：昨收 * (1 ± 比例) -> 四舍五入保留2位小数
            limit_up_price = np.floor(pre_close * (1 + ratio) * 100 + 0.5) / 100.0
            limit_down_price = np.floor(pre_close * (1 - ratio) * 100 + 0.5) / 100.0

            limit_up_price_Tolerance = round(abs(pre_close * (1 + ratio) - limit_up_price), 10)
            limit_down_price_Tolerance = round(abs(pre_close * (1 - ratio) - limit_down_price), 10)

            # C. 精确比对
            if current_price > 0 :
                is_limit_up = (current_price > 0) and (abs(current_price - limit_up_price) <= limit_up_price_Tolerance)
                is_limit_down = (current_price > 0) and (abs(current_price - limit_down_price) <= limit_down_price_Tolerance)

                if is_limit_up:
                    limit_up_count += 1
                if is_limit_down:
                    limit_down_count += 1

                if current_price > pre_close:
                    up_count += 1
                elif current_price < pre_close:
                    down_count += 1
                else:
                    flat_count += 1

        # 统计数量
        stats = {
            'up_count': up_count,
            'down_count': down_count,
            'flat_count': flat_count,
            'limit_up_count': limit_up_count,
            'limit_down_count': limit_down_count,
            'total_amount': 0.0,
        }

        # 成交额统计
        if amount_col and amount_col in df.columns:
            df[amount_col] = pd.to_numeric(df[amount_col], errors='coerce')
            stats['total_amount'] = (df[amount_col].sum() / 1e8)

        return stats

    def get_sector_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """
        获取行业板块涨跌榜

        数据源优先级：
        1. 东财接口 (ak.stock_board_industry_name_em)
        2. 新浪接口 (ak.stock_sector_spot)
        """
        import akshare as ak

        def _get_rank_top_n(df: pd.DataFrame, change_col: str, industry_name: str, n: int) -> Tuple[list, list]:
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])

            # 涨幅前n
            top = df.nlargest(n, change_col)
            top_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in top.iterrows()
            ]

            bottom = df.nsmallest(n, change_col)
            bottom_sectors = [
                {'name': row[industry_name], 'change_pct': row[change_col]}
                for _, row in bottom.iterrows()
            ]
            return top_sectors, bottom_sectors

        # 优先东财接口。东财对本机房间歇性 RemoteDisconnected（瞬时抖动，
        # 常有短暂放行窗口），失败一次就降级过于激进——做 2 次短退避重试，
        # 仍失败才走新浪，与文件内其他东财调用的重试约定保持一致。
        sector_df = None
        for attempt in range(1, 3):
            try:
                self._set_random_user_agent()
                self._enforce_rate_limit()

                logger.info(
                    "[API调用] ak.stock_board_industry_name_em() 获取板块排行... "
                    f"(attempt {attempt}/2)"
                )
                sector_df = ak.stock_board_industry_name_em()
                if sector_df is not None and not sector_df.empty:
                    change_col = '涨跌幅'
                    name = '板块名称'
                    return _get_rank_top_n(sector_df, change_col, name, n)
                # 空 DataFrame 也视为失败，重试一次；不再 fall through 到新浪前先退避
                raise RuntimeError("东财板块排行返回空数据")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.info(
                    f"[API错误] ak.stock_board_industry_name_em 失败 "
                    f"(attempt {attempt}/2): {e}"
                )
                if attempt < 2:
                    time.sleep(min(2 ** attempt, 5))
        logger.warning("[Akshare] 东财接口获取行业板块排行失败（已重试2次），尝试新浪接口")

        # 东财失败后，尝试新浪接口
        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            logger.info("[API调用] ak.stock_sector_spot() 获取行业板块排行(新浪)...")
            df = ak.stock_sector_spot(indicator='行业')
            if df is None or df.empty:
                return None
            change_col = '涨跌幅'
            name = '板块'
            return _get_rank_top_n(df, change_col, name, n)

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[Akshare] 新浪接口获取板块排行也失败: {e}")
            return None

    def get_concept_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """获取概念/题材涨跌榜。

        数据源优先级：
        1. 东财接口 (ak.stock_board_concept_name_em)
        2. 新浪接口 (ak.stock_sector_spot)
        """
        import akshare as ak

        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            logger.info("[API调用] ak.stock_board_concept_name_em() 获取概念排行...")
            df = ak.stock_board_concept_name_em()
            if df is None or df.empty:
                return None

            change_col = '涨跌幅'
            name_col = '板块名称'
            if change_col not in df.columns or name_col not in df.columns:
                return None

            df = df.copy()
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])
            top = df.nlargest(n, change_col)
            bottom = df.nsmallest(n, change_col)
            return (
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in top.iterrows()
                ],
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in bottom.iterrows()
                ],
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"[Akshare] 东财接口获取概念排行失败: {e}，尝试新浪接口")

        # 东财失败后，尝试新浪接口
        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            logger.info("[API调用] ak.stock_sector_spot() 获取概念板块排行(新浪)...")
            df = ak.stock_sector_spot(indicator='概念')
            if df is None or df.empty:
                return None

            change_col = '涨跌幅'
            name_col = '板块'
            if change_col not in df.columns or name_col not in df.columns:
                return None

            df = df.copy()
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])
            top = df.nlargest(n, change_col)
            bottom = df.nsmallest(n, change_col)
            return (
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in top.iterrows()
                ],
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in bottom.iterrows()
                ],
            )
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[Akshare] 新浪接口获取概念板块排行也失败: {e}")
            return None

    def get_hot_stocks(self, n: int = 10) -> Optional[List[Dict[str, Any]]]:
        """获取人气股榜，按免配置热榜数据源降级。"""
        import akshare as ak

        fetch_attempts = (
            ("东方财富人气榜", lambda top_n: self._get_eastmoney_hot_stocks(ak, top_n)),
            ("东方财富飙升榜", lambda top_n: self._get_eastmoney_hot_up_stocks(ak, top_n)),
            ("雪球关注榜", lambda top_n: self._get_xueqiu_hot_stocks(ak, top_n)),
        )
        last_error = ""
        for source, fetch in fetch_attempts:
            try:
                rows = fetch(n)
                if rows:
                    return rows[:n]
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                last_error = f"{source}: {e}"
                logger.debug("[Akshare] 人气股候选源失败 source=%s: %s", source, e)
        if last_error:
            logger.warning("[Akshare] 获取人气股全部候选源失败: %s", last_error)
        return None

    def get_region_rankings(self, n: int = 5) -> Optional[Tuple[List[Dict], List[Dict]]]:
        """获取地域板块涨跌榜。

        数据源优先级：
        1. 东财接口 (ak.stock_board_region_name_em，新版 akshare 提供)
        2. 新浪接口 (ak.stock_sector_spot，兼容旧版 akshare)
        """
        import akshare as ak

        def _from_df(df, change_col: str, name_col: str) -> Optional[Tuple[List[Dict], List[Dict]]]:
            if df is None or df.empty:
                return None
            if change_col not in df.columns or name_col not in df.columns:
                return None
            df = df.copy()
            df[change_col] = pd.to_numeric(df[change_col], errors='coerce')
            df = df.dropna(subset=[change_col])
            top = df.nlargest(n, change_col)
            bottom = df.nsmallest(n, change_col)
            return (
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in top.iterrows()
                ],
                [
                    {'name': str(row[name_col]), 'change_pct': float(row[change_col])}
                    for _, row in bottom.iterrows()
                ],
            )

        # 优先东财接口（仅在新版 akshare 提供该函数时尝试）
        if hasattr(ak, 'stock_board_region_name_em'):
            try:
                self._set_random_user_agent()
                self._enforce_rate_limit()

                logger.info("[API调用] ak.stock_board_region_name_em() 获取地域板块排行...")
                result = _from_df(ak.stock_board_region_name_em(), '涨跌幅', '板块名称')
                if result is not None:
                    return result
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.warning(f"[Akshare] 东财接口获取地域板块排行失败: {e}，尝试新浪接口")
        else:
            logger.warning("[Akshare] 当前 akshare 无 stock_board_region_name_em，改用新浪接口")

        # 东财不可用/失败后，尝试新浪接口
        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            logger.info("[API调用] ak.stock_sector_spot() 获取地域板块排行(新浪)...")
            result = _from_df(ak.stock_sector_spot(indicator='地域'), '涨跌幅', '板块')
            if result is not None:
                return result
            return None
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.error(f"[Akshare] 新浪接口获取地域板块排行也失败: {e}")
            return None

    def _get_eastmoney_hot_stocks(self, ak: Any, n: int = 10) -> Optional[List[Dict[str, Any]]]:
        """获取东方财富人气股榜。"""
        self._set_random_user_agent()
        self._enforce_rate_limit()

        logger.info("[API调用] ak.stock_hot_rank_em() 获取东方财富人气股...")
        df = ak.stock_hot_rank_em()
        if df is None or df.empty:
            return None

        rows: List[Dict[str, Any]] = []
        for _, row in df.head(n).iterrows():
            rows.append({
                'rank': self._safe_int(row.get('当前排名')),
                'code': str(row.get('代码', '')).strip(),
                'name': str(row.get('股票名称', '')).strip(),
                'price': self._safe_float(row.get('最新价')),
                'change_pct': self._safe_float(row.get('涨跌幅')),
                'source': '东方财富人气榜',
            })
        return rows

    def _get_eastmoney_hot_up_stocks(self, ak: Any, n: int = 10) -> Optional[List[Dict[str, Any]]]:
        """获取东方财富飙升榜。"""
        self._set_random_user_agent()
        self._enforce_rate_limit()

        logger.info("[API调用] ak.stock_hot_up_em() 获取东方财富飙升榜...")
        df = ak.stock_hot_up_em()
        if df is None or df.empty:
            return None

        code_col = self._find_first_column(df, ("代码", "股票代码"))
        name_col = self._find_first_column(df, ("股票名称", "名称", "股票简称"))
        rank_col = self._find_first_column(df, ("当前排名", "排名", "序号"))
        price_col = self._find_first_column(df, ("最新价", "现价"))
        change_col = self._find_column_containing(df, ("涨跌幅",))
        if not code_col or not name_col:
            return None

        rows: List[Dict[str, Any]] = []
        for _, row in df.head(n).iterrows():
            rows.append({
                'rank': self._safe_int(row.get(rank_col)) if rank_col else len(rows) + 1,
                'code': str(row.get(code_col, '')).strip(),
                'name': str(row.get(name_col, '')).strip(),
                'price': self._safe_float(row.get(price_col)) if price_col else None,
                'change_pct': self._safe_float(row.get(change_col)) if change_col else None,
                'source': '东方财富飙升榜',
            })
        return rows

    def _get_xueqiu_hot_stocks(self, ak: Any, n: int = 10) -> Optional[List[Dict[str, Any]]]:
        """获取雪球关注榜兜底。该接口较慢，仅在人气榜失败后尝试。"""
        self._set_random_user_agent()
        self._enforce_rate_limit()

        logger.info("[API调用] ak.stock_hot_follow_xq() 获取雪球关注榜...")
        df = ak.stock_hot_follow_xq(symbol='最热门')
        if df is None or df.empty:
            return None

        rows: List[Dict[str, Any]] = []
        for idx, (_, row) in enumerate(df.head(n).iterrows(), 1):
            rows.append({
                'rank': idx,
                'code': str(row.get('股票代码', '')).strip(),
                'name': str(row.get('股票简称', '')).strip(),
                'price': self._safe_float(row.get('最新价')),
                'change_pct': None,
                'source': '雪球关注榜',
            })
        return rows

    def get_limit_up_pool(
        self,
        date: Optional[str] = None,
        n: int = 20,
    ) -> Optional[List[Dict[str, Any]]]:
        """获取涨停池，优先按连板数和封板时间展示。"""
        import akshare as ak

        query_date = date or datetime.now().strftime('%Y%m%d')
        try:
            self._set_random_user_agent()
            self._enforce_rate_limit()

            logger.info("[API调用] ak.stock_zt_pool_em(date=%s) 获取涨停池...", query_date)
            df = ak.stock_zt_pool_em(date=query_date)
            if df is None or df.empty:
                return None

            df = df.copy()
            for col in ('连板数', '封板资金', '成交额', '换手率', '涨跌幅'):
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors='coerce')
            if '首次封板时间' in df.columns:
                df['首次封板时间'] = df['首次封板时间'].map(self._normalize_limit_time_value)
                df['_首次封板时间排序'] = df['首次封板时间'].where(df['首次封板时间'] != '', '999999')
            sort_cols = [col for col in ('连板数', '_首次封板时间排序') if col in df.columns]
            if sort_cols:
                ascending = [False if col == '连板数' else True for col in sort_cols]
                df = df.sort_values(sort_cols, ascending=ascending)

            rows: List[Dict[str, Any]] = []
            for _, row in df.head(n).iterrows():
                rows.append({
                    'code': str(row.get('代码', '')).strip(),
                    'name': str(row.get('名称', '')).strip(),
                    'change_pct': self._safe_float(row.get('涨跌幅')),
                    'price': self._safe_float(row.get('最新价')),
                    'amount': self._safe_float(row.get('成交额')),
                    'turnover_rate': self._safe_float(row.get('换手率')),
                    'seal_amount': self._safe_float(row.get('封板资金')),
                    'first_limit_time': str(row.get('首次封板时间', '')).strip(),
                    'last_limit_time': self._normalize_limit_time_value(row.get('最后封板时间')),
                    'break_count': self._safe_int(row.get('炸板次数')),
                    'limit_stat': str(row.get('涨停统计', '')).strip(),
                    'consecutive_boards': self._safe_int(row.get('连板数')),
                    'industry': str(row.get('所属行业', '')).strip(),
                })
            return rows
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"[Akshare] 获取涨停池失败: {e}")
            return None

    def get_belong_board(self, stock_code: str) -> Optional[pd.DataFrame]:
        """获取股票所属行业板块（东财个股资料），本地行业词典未收录时的联网兜底。

        数据来源：ak.stock_individual_info_em()（东财个股资料，含「行业」字段）。
        主路径（WarehouseFetcher 命中本地申万词典）不走这里；新股等词典未收录的
        代码才落到本方法。东财个股端点对本机房**间歇性拒绝**（RemoteDisconnected，
        ~0.1s 快速失败，偶有短暂放行窗口），失败时快速返回 None，由 manager 落到
        下一个候选源或保持无行业；显式传 timeout 兜住 akshare 默认无超时（连接
        挂起会永久占用线程池 worker），保证 7s 内必然出结果、不吃光调用方预算。

        Returns:
            单行 DataFrame（板块名称/板块类型），与 manager 的
            ``_normalize_belong_boards`` 约定一致；获取失败返回 None。
        """
        import akshare as ak

        code = normalize_stock_code(stock_code)
        if not code.isdigit():
            return None

        try:
            self._set_random_user_agent()
            # 个股资料是单次轻量 HTTP 调用，不适用 2~5s 防封抖动（会吃光调用方预算）；
            # 与实时行情共用同一节流时间戳，对东财轻量请求统一限速
            if self._last_realtime_request_time is not None:
                elapsed = time.time() - self._last_realtime_request_time
                if elapsed < 0.3:
                    time.sleep(0.3 - elapsed)
            self._last_realtime_request_time = time.time()

            logger.info(f"[API调用] ak.stock_individual_info_em(symbol={code}) 获取个股行业...")
            info_fn = ak.stock_individual_info_em
            # akshare 1.20.x 起 stock_individual_info_em 不再接受 timeout 参数；
            # 支持时保留 7s 显式超时，不支持时由 akshare 自身请求配置兜底。
            try:
                timeout_kwargs = (
                    {"timeout": 7.0}
                    if "timeout" in inspect.signature(info_fn).parameters
                    else {}
                )
            except (TypeError, ValueError):
                timeout_kwargs = {}
            df = info_fn(symbol=code, **timeout_kwargs)
            if df is None or df.empty or "item" not in df.columns:
                logger.warning(f"[API返回] 未获取到 {code} 的个股资料")
                return None

            industry = ""
            for _, row in df.iterrows():
                if str(row.get("item", "")).strip() == "行业":
                    industry = str(row.get("value", "")).strip()
                    break
            if not industry or industry.lower() in {"nan", "none", "null"}:
                logger.warning(f"[API返回] {code} 个股资料中无行业字段")
                return None

            logger.info(f"[API返回] ak.stock_individual_info_em 成功: {code} -> {industry}")
            return pd.DataFrame([{"板块名称": industry, "板块类型": "东财行业"}])
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"[API错误] 获取 {code} 所属行业失败: {e}")
            return None

    @staticmethod
    def _normalize_limit_time_value(value: Any) -> str:
        """Normalize AkShare HHMMSS-like seal time values to zero-padded HHMMSS."""
        try:
            if pd.isna(value):
                return ""
        except TypeError:
            pass

        text = str(value).strip()
        if not text or text.lower() in {"nan", "nat", "none", "null", "-", "--"}:
            return ""

        if ":" in text:
            parts = text.split(":")
            try:
                hour = int(parts[0])
                minute = int(parts[1]) if len(parts) > 1 else 0
                second = int(parts[2]) if len(parts) > 2 else 0
                return f"{hour:02d}{minute:02d}{second:02d}"
            except (TypeError, ValueError):
                return text

        try:
            return f"{int(float(text)):06d}"
        except (TypeError, ValueError):
            digits = "".join(ch for ch in text if ch.isdigit())
            return digits.zfill(6) if digits else text

    @staticmethod
    def _safe_float(value: Any) -> Optional[float]:
        try:
            if pd.isna(value):
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_int(value: Any) -> int:
        try:
            if pd.isna(value):
                return 0
            return int(float(value))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _find_first_column(df: pd.DataFrame, candidates: Tuple[str, ...]) -> Optional[str]:
        columns = [str(col) for col in df.columns]
        for candidate in candidates:
            if candidate in columns:
                return candidate
        return None

    @staticmethod
    def _find_column_containing(df: pd.DataFrame, keywords: Tuple[str, ...]) -> Optional[str]:
        for col in df.columns:
            col_text = str(col)
            if all(keyword in col_text for keyword in keywords):
                return col
        return None


if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.DEBUG)

    fetcher = AkshareFetcher()

    # 测试普通股票
    print("=" * 50)
    print("测试普通股票数据获取")
    print("=" * 50)
    try:
        df = fetcher.get_daily_data('600519')  # 茅台
        print(f"[股票] 获取成功，共 {len(df)} 条数据")
        print(df.tail())
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[股票] 获取失败: {e}")

    # 测试 ETF 基金
    print("\n" + "=" * 50)
    print("测试 ETF 基金数据获取")
    print("=" * 50)
    try:
        df = fetcher.get_daily_data('512400')  # 有色龙头ETF
        print(f"[ETF] 获取成功，共 {len(df)} 条数据")
        print(df.tail())
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[ETF] 获取失败: {e}")

    # 测试 ETF 实时行情
    print("\n" + "=" * 50)
    print("测试 ETF 实时行情获取")
    print("=" * 50)
    try:
        quote = fetcher.get_realtime_quote('512880')  # 证券ETF
        if quote:
            print(f"[ETF实时] {quote.name}: 价格={quote.price}, 涨跌幅={quote.change_pct}%")
        else:
            print("[ETF实时] 未获取到数据")
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[ETF实时] 获取失败: {e}")

    # 测试港股历史数据
    print("\n" + "=" * 50)
    print("测试港股历史数据获取")
    print("=" * 50)
    try:
        df = fetcher.get_daily_data('00700')  # 腾讯控股
        print(f"[港股] 获取成功，共 {len(df)} 条数据")
        print(df.tail())
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[港股] 获取失败: {e}")

    # 测试港股实时行情
    print("\n" + "=" * 50)
    print("测试港股实时行情获取")
    print("=" * 50)
    try:
        quote = fetcher.get_realtime_quote('00700')  # 腾讯控股
        if quote:
            print(f"[港股实时] {quote.name}: 价格={quote.price}, 涨跌幅={quote.change_pct}%")
        else:
            print("[港股实时] 未获取到数据")
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[港股实时] 获取失败: {e}")

    # 测试市场统计
    print("\n" + "=" * 50)
    print("Testing get_market_stats (akshare)")
    print("=" * 50)
    try:
        stats = fetcher.get_market_stats()
        if stats:
            print("Market Stats successfully computed:")
            print(f"Up: {stats['up_count']} (Limit Up: {stats['limit_up_count']})")
            print(f"Down: {stats['down_count']} (Limit Down: {stats['limit_down_count']})")
            print(f"Flat: {stats['flat_count']}")
            print(f"Total Amount: {stats['total_amount']:.2f} 亿 (Yi)")
        else:
            print("Failed to compute market stats.")
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"Failed to compute market stats: {e}")

    # 测试筹码分布数据
    print("\n" + "=" * 50)
    print("测试筹码分布数据获取")
    print("=" * 50)
    try:
        chip = fetcher.get_chip_distribution('600519')  # 茅台
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[筹码分布] 获取失败: {e}")

    # 测试行业板块排名
    print("\n" + "=" * 50)
    print("测试行业板块排名获取")
    print("=" * 50)
    try:
        rankings = fetcher.get_sector_rankings(n=5)
        if rankings:
            top, bottom = rankings
            print("涨幅榜 Top 5:")
            for sector in top:
                print(f"{sector['name']}: {sector['change_pct']}%")
            print("\n跌幅榜 Top 5:")
            for sector in bottom:
                print(f"{sector['name']}: {sector['change_pct']}%")
        else:
            print("未获取到行业板块排名数据")
    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"[行业板块排名] 获取失败: {e}")
