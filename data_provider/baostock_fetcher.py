# -*- coding: utf-8 -*-
"""
===================================
BaostockFetcher - 备用数据源 2 (Priority 3)
===================================

数据来源：证券宝（Baostock）
特点：免费、无需 Token、需要登录管理
优点：稳定、无配额限制

关键策略：
1. 进程级单会话复用（懒加载登录一次，查询后不再 logout）
2. 所有查询共用一把全局锁串行化，请求之间保持最小间隔节流
3. 登录/查询命中黑名单（error_code=10001011）立即熔断，冷却期内零网络调用
4. 失败后指数退避重试（仅用于分钟线取数）
"""

import atexit
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Dict, Generator, Optional

import pandas as pd
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .base import (
    STANDARD_COLUMNS,
    BaseFetcher,
    DataFetchError,
    _is_hk_market,
    is_bse_code,
    normalize_stock_code,
)

logger = logging.getLogger(__name__)

# Baostock 自己管理 socket 且不暴露超时参数：实测一次 login 失败可以阻塞 246 秒
# （2026-09-17 线上日志：`[BaostockFetcher] 601857 获取成功 elapsed=246.57s` 与
# `Baostock 登录失败: 网络接收错误`），这是单只股票取数 50~320 秒的主要来源。
# 这里在守护线程里限时等待，到点立即抛错交给上层切换数据源并计入熔断。
_BAOSTOCK_LOGIN_TIMEOUT = float(os.getenv("BAOSTOCK_LOGIN_TIMEOUT_SECONDS", "8") or 8)
_BAOSTOCK_QUERY_TIMEOUT = float(os.getenv("BAOSTOCK_QUERY_TIMEOUT_SECONDS", "12") or 12)


def _call_with_deadline(func, timeout_seconds: float, what: str, stock_code: str = ""):
    """限时执行 ``func()``；超时抛 ``DataFetchError``，不等待后台线程结束。

    超时后线程被遗弃（daemon，不阻塞进程退出）。无法强杀是因为卡在 socket 上的
    调用没有取消点；用它换取「请求有明确上界」是这里刻意的取舍。
    """
    outcome: dict = {}

    def _runner() -> None:
        try:
            outcome["value"] = func()
        except BaseException as exc:  # noqa: BLE001 - 原样回抛给调用方
            outcome["error"] = exc

    thread = threading.Thread(target=_runner, name=f"baostock-{what}", daemon=True)
    thread.start()
    thread.join(max(0.1, float(timeout_seconds)))

    if thread.is_alive():
        suffix = f" {stock_code}" if stock_code else ""
        raise DataFetchError(f"Baostock {what} 超时（>{timeout_seconds:.0f}s）{suffix}")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def _is_us_code(stock_code: str) -> bool:
    """
    判断代码是否为美股

    美股代码规则：
    - 1-5个大写字母，如 'AAPL', 'TSLA'
    - 可能包含 '.'，如 'BRK.B'
    """
    code = stock_code.strip().upper()
    return bool(re.match(r'^[A-Z]{1,5}(\.[A-Z])?$', code))


# ----------------------------------------------------------------------
# 进程级 Baostock 会话（单会话复用 / 串行化 / 节流 / 黑名单熔断）
#
# 背景（2026-09）：原实现「每次查询 login + logout」，全市场换手率回填时对每只股票
# 都发起一次登录，触发服务端 IP 级限流（error_code=10001011 黑名单用户），导致
# daily_bars.turnover_rate 大面积缺失（2026-09 缺失率 84.9%）。官方用法是
# 「一次登录 → 批量查询 → 最后登出」，这里据此收敛：
#   1. 懒加载登录一次并复用会话，查询后不再 logout；
#   2. 所有查询共用一把全局锁串行化，两次请求之间保持最小间隔节流（默认 0.4s）；
#   3. 命中黑名单 → 立即熔断并进入冷却（默认到次日），冷却期内不发起任何网络调用；
#   4. 长时间空闲（默认 30 分钟无请求）或进程退出时才登出，下次请求自动重登。
# ----------------------------------------------------------------------


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    """读取浮点型环境变量；空白/非法值回落默认值，并夹下界。"""
    raw = str(os.getenv(name, "") or "").strip()
    try:
        value = float(raw) if raw else float(default)
    except (TypeError, ValueError):
        value = float(default)
    return max(float(minimum), value)


def _seconds_until_next_day() -> float:
    """到次日 00:00 的秒数（黑名单冷却的默认时长）。"""
    now = datetime.now()
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (tomorrow - now).total_seconds())


# 两次请求之间的最小间隔（秒），DSA_BAOSTOCK_MIN_INTERVAL_SECONDS 可覆盖
_BAOSTOCK_MIN_INTERVAL_SECONDS = _env_float("DSA_BAOSTOCK_MIN_INTERVAL_SECONDS", 0.4)
# 空闲多久后主动登出（秒），DSA_BAOSTOCK_IDLE_LOGOUT_SECONDS 可覆盖
_BAOSTOCK_IDLE_LOGOUT_SECONDS = _env_float("DSA_BAOSTOCK_IDLE_LOGOUT_SECONDS", 1800.0)
# 熔断冷却时长（秒），DSA_BAOSTOCK_COOLDOWN_SECONDS 可覆盖（默认到次日）
_BAOSTOCK_COOLDOWN_SECONDS = _env_float("DSA_BAOSTOCK_COOLDOWN_SECONDS", _seconds_until_next_day())
# 黑名单错误码（服务端 IP 级限流）
_BAOSTOCK_BLACKLIST_CODES = {"10001011"}

# 全局锁：Baostock 客户端非线程安全，登录/查询/登出都在这把锁内完成（串行化）
_BAOSTOCK_LOCK = threading.RLock()
_BAOSTOCK_STATE: Dict[str, Any] = {
    "logged_in": False,
    "last_request_at": 0.0,   # 单调时钟
    "disabled_until": 0.0,    # 单调时钟；> now 表示冷却中
    "disabled_reason": None,
    "disabled_warned": False,
}


def _monotonic() -> float:
    """单调时钟（测试可注入假实现）。"""
    return time.monotonic()


def _sleep(seconds: float) -> None:
    """节流用的 sleep（测试可注入假实现）。"""
    time.sleep(seconds)


def _reset_baostock_state() -> None:
    """重置会话/熔断状态（测试与显式恢复用；不发起网络调用）。"""
    with _BAOSTOCK_LOCK:
        _BAOSTOCK_STATE.update(
            {
                "logged_in": False,
                "last_request_at": 0.0,
                "disabled_until": 0.0,
                "disabled_reason": None,
                "disabled_warned": False,
            }
        )


def _cooldown_remaining() -> float:
    """剩余冷却秒数（调用方需持有 ``_BAOSTOCK_LOCK``）。"""
    return max(0.0, float(_BAOSTOCK_STATE["disabled_until"] or 0.0) - _monotonic())


def is_baostock_available() -> bool:
    """Baostock 当前是否可用（只读判断，不发起网络调用）。

    熔断冷却期内返回 False，调用方据此跳过 Baostock 相关取数。
    """
    with _BAOSTOCK_LOCK:
        return _cooldown_remaining() <= 0.0


def baostock_disabled_reason() -> Optional[str]:
    """Baostock 不可用的原因；可用时返回 None。"""
    with _BAOSTOCK_LOCK:
        if _cooldown_remaining() > 0.0:
            return str(_BAOSTOCK_STATE["disabled_reason"] or "Baostock 熔断冷却中")
    return None


def _is_blacklist_error(error_code: Any, error_msg: Any) -> bool:
    """是否命中黑名单限流（error_code=10001011 或 error_msg 含「黑名单」）。"""
    if str(error_code or "").strip() in _BAOSTOCK_BLACKLIST_CODES:
        return True
    return "黑名单" in str(error_msg or "")


def _is_session_lost_error(error_msg: Any) -> bool:
    """错误信息是否表示会话失效（需要重新登录）。"""
    text = str(error_msg or "").lower()
    return "登录" in text or "login" in text


def _trip_baostock_breaker(reason: str) -> None:
    """进入熔断冷却；冷却期内不再发起任何网络调用。"""
    state = _BAOSTOCK_STATE
    state["logged_in"] = False
    state["disabled_until"] = _monotonic() + float(_BAOSTOCK_COOLDOWN_SECONDS)
    state["disabled_reason"] = reason
    if not state["disabled_warned"]:
        # 只记一次，避免对剩余几千只标的逐条刷日志
        state["disabled_warned"] = True
        logger.warning(
            "Baostock 进入熔断冷却（%.0f 秒内不再发起请求）: %s",
            float(_BAOSTOCK_COOLDOWN_SECONDS),
            reason,
        )


def note_baostock_error(error_code: Any, error_msg: Any) -> str:
    """登记一次 Baostock 错误并返回分类：blacklist / session_lost / other。

    - blacklist：立即熔断，冷却期内不再发请求；
    - session_lost：作废登录态，下一次请求自动重登；
    - other：不改状态。
    """
    if _is_blacklist_error(error_code, error_msg):
        with _BAOSTOCK_LOCK:
            _trip_baostock_breaker(f"查询被拒（{error_code}: {error_msg}）")
        return "blacklist"
    if _is_session_lost_error(error_msg):
        with _BAOSTOCK_LOCK:
            _BAOSTOCK_STATE["logged_in"] = False
        return "session_lost"
    return "other"


def invalidate_baostock_session() -> None:
    """作废当前登录态（网络异常导致连接可能已损坏时调用），下次请求会重登。"""
    with _BAOSTOCK_LOCK:
        _BAOSTOCK_STATE["logged_in"] = False


def _import_baostock():
    """懒加载 baostock 模块。"""
    import baostock as bs

    return bs


def _logout_locked(bs, silent: bool = False) -> None:
    """登出（调用方需持有 ``_BAOSTOCK_LOCK``）。"""
    _BAOSTOCK_STATE["logged_in"] = False
    try:
        result = _call_with_deadline(bs.logout, _BAOSTOCK_LOGIN_TIMEOUT, "登出")
        if getattr(result, "error_code", "0") != "0" and not silent:
            logger.warning("Baostock 登出异常: %s", getattr(result, "error_msg", ""))
    except Exception as exc:  # noqa: BLE001 - 登出失败不影响主流程
        if not silent:
            logger.warning("Baostock 登出时发生错误: %s", exc)


def _login_locked(bs, stock_code: str = "") -> None:
    """确保会话已登录（调用方需持有 ``_BAOSTOCK_LOCK``）；失败抛 DataFetchError。"""
    state = _BAOSTOCK_STATE
    if state["logged_in"]:
        idle = _monotonic() - float(state["last_request_at"] or 0.0)
        if idle <= float(_BAOSTOCK_IDLE_LOGOUT_SECONDS):
            return
        logger.debug("Baostock 空闲 %.0fs，主动登出后重登", idle)
        _logout_locked(bs, silent=True)

    login_result = _call_with_deadline(bs.login, _BAOSTOCK_LOGIN_TIMEOUT, "登录", stock_code)
    error_code = getattr(login_result, "error_code", "0")
    error_msg = getattr(login_result, "error_msg", "")
    if str(error_code) != "0":
        if _is_blacklist_error(error_code, error_msg):
            _trip_baostock_breaker(f"登录被拒（{error_code}: {error_msg}）")
        raise DataFetchError(f"Baostock 登录失败: {error_msg or error_code}")

    state["logged_in"] = True
    state["disabled_reason"] = None
    state["disabled_warned"] = False
    logger.debug("Baostock 登录成功（进程级会话复用）")


def _throttle_locked() -> None:
    """在两次请求之间保持最小间隔（调用方需持有 ``_BAOSTOCK_LOCK``）。"""
    state = _BAOSTOCK_STATE
    min_interval = float(_BAOSTOCK_MIN_INTERVAL_SECONDS)
    last = float(state["last_request_at"] or 0.0)
    now = _monotonic()
    if last > 0.0 and min_interval > 0.0:
        wait = min_interval - (now - last)
        if wait > 0:
            _sleep(wait)
            now = _monotonic()
    state["last_request_at"] = now


@contextmanager
def baostock_session(bs_module=None) -> Generator:
    """复用会话的上下文管理器（进程级，供 Fetcher 与脚本共用）。

    进入时依次做：熔断冷却检查 → 确保已登录（懒加载一次）→ 请求间隔节流；
    退出时**不登出**——会话由本模块托管，空闲超时或进程退出时才登出。
    熔断冷却中直接抛 ``DataFetchError``，不发起任何网络调用。
    """
    bs = bs_module if bs_module is not None else _import_baostock()
    with _BAOSTOCK_LOCK:
        if _cooldown_remaining() > 0.0:
            raise DataFetchError(
                f"Baostock 处于熔断冷却中，跳过请求: {_BAOSTOCK_STATE['disabled_reason']}"
            )
        _login_locked(bs)
        _throttle_locked()
        yield bs


def _logout_on_exit() -> None:
    """进程退出时登出（best-effort）。"""
    with _BAOSTOCK_LOCK:
        if not _BAOSTOCK_STATE["logged_in"]:
            return
        try:
            bs = _import_baostock()
        except Exception:  # noqa: BLE001 - 模块不可用时直接放弃
            _BAOSTOCK_STATE["logged_in"] = False
            return
        _logout_locked(bs, silent=True)


atexit.register(_logout_on_exit)


class BaostockFetcher(BaseFetcher):
    """
    Baostock 数据源实现

    优先级：3
    数据来源：证券宝 Baostock API

    关键策略：
    - 进程级单会话复用（懒加载登录一次，查询后不登出）
    - 查询串行化 + 请求间隔节流；命中黑名单限流则熔断冷却
    - 失败后指数退避重试

    Baostock 特点：
    - 免费、无需注册
    - 需要显式登录/登出
    - 数据更新略有延迟（T+1）
    """

    name = "BaostockFetcher"
    priority = int(os.getenv("BAOSTOCK_PRIORITY", "3"))

    def __init__(self):
        """初始化 BaostockFetcher"""
        self._bs_module = None

    def _get_baostock(self):
        """
        延迟加载 baostock 模块

        只在首次使用时导入，避免未安装时报错
        """
        if self._bs_module is None:
            self._bs_module = _import_baostock()
        return self._bs_module

    @contextmanager
    def _baostock_session(self) -> Generator:
        """Baostock 连接上下文管理器（进程级会话复用）。

        进入时确保已登录（懒加载一次、线程安全、含节流与熔断检查），
        退出时**不登出**——会话由本模块托管，空闲超时或进程退出时才登出，
        避免每次查询都 login/logout 触发服务端 IP 级限流。

        使用示例：
            with self._baostock_session():
                # 在这里执行数据查询
        """
        with baostock_session(self._get_baostock()) as bs:
            yield bs

    def _convert_stock_code(self, stock_code: str) -> str:
        """
        转换股票代码为 Baostock 格式

        Baostock 要求的格式：
        - 沪市：sh.600519
        - 深市：sz.000001

        Args:
            stock_code: 原始代码，如 '600519', '000001'

        Returns:
            Baostock 格式代码，如 'sh.600519', 'sz.000001'
        """
        raw_code = stock_code.strip()
        upper = raw_code.upper()

        # HK stocks are not supported by Baostock
        if _is_hk_market(raw_code):
            raise DataFetchError(f"BaostockFetcher 不支持港股 {raw_code}，请使用 AkshareFetcher")

        # 保留既有小写 baostock 格式输入的内部容错，但用户配置仍推荐 6 位裸代码。
        if raw_code.startswith(('sh.', 'sz.')):
            return raw_code.lower()

        exchange_hint = None
        if upper.startswith(('SH', 'SS')) or upper.endswith(('.SH', '.SS')):
            exchange_hint = 'sh'
        elif upper.startswith('SZ') or upper.endswith('.SZ'):
            exchange_hint = 'sz'

        code = normalize_stock_code(raw_code)

        if exchange_hint in ('sh', 'sz') and code.isdigit() and len(code) == 6:
            return f"{exchange_hint}.{code}"

        # ETF: Shanghai ETF (51xx, 52xx, 56xx, 58xx) -> sh; Shenzhen ETF (15xx, 16xx, 18xx) -> sz
        if len(code) == 6:
            if code.startswith(('51', '52', '56', '58')):
                return f"sh.{code}"
            if code.startswith(('15', '16', '18')):
                return f"sz.{code}"

        # 北交所没有 Baostock 行情：不能落到下面的 sz. 兜底（会拼出 sz.920xxx 假代码）。
        # 日线/分钟线入口已前置 is_bse_code 拦截，这里再兜一层，防止将来新入口直接复用本函数。
        if is_bse_code(code):
            raise DataFetchError(f"BaostockFetcher 不支持北交所 {code}")

        # 根据代码前缀判断市场
        if code.startswith(('600', '601', '603', '605', '688')):
            return f"sh.{code}"
        elif code.startswith(('000', '001', '002', '003', '300', '301')):
            return f"sz.{code}"
        else:
            logger.warning(f"无法确定股票 {code} 的市场，默认使用深市")
            return f"sz.{code}"

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((ConnectionError, TimeoutError)),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _fetch_raw_minute_data(self, stock_code: str, days: int = 1, interval: str = '1m') -> pd.DataFrame:
        """获取分钟级历史数据（Baostock，独立服务器，不受东财风控影响）。

        frequency 映射：5m/15m/30m/60m；Baostock 不支持 1m → 抛错由上层切换数据源。
        """
        from datetime import datetime as dt
        from datetime import timedelta

        if _is_us_code(stock_code):
            raise DataFetchError(f"BaostockFetcher 不支持美股 {stock_code}")
        if _is_hk_market(stock_code):
            raise DataFetchError(f"BaostockFetcher 不支持港股 {stock_code}")
        if is_bse_code(stock_code):
            raise DataFetchError(f"BaostockFetcher 不支持北交所 {stock_code}")

        freq_map = {"5m": "5", "15m": "15", "30m": "30", "60m": "60"}
        frequency = freq_map.get(interval)
        if frequency is None:
            raise DataFetchError(f"BaostockFetcher 不支持 {interval} 分钟数据（支持 5/15/30/60）")

        bs_code = self._convert_stock_code(stock_code)
        end_dt = dt.now()
        start_dt = end_dt - timedelta(days=days)

        with self._baostock_session() as bs:
            try:
                rs = bs.query_history_k_data_plus(
                    code=bs_code,
                    fields="date,open,high,low,close,volume,amount",
                    start_date=start_dt.strftime("%Y-%m-%d"),
                    end_date=end_dt.strftime("%Y-%m-%d"),
                    frequency=frequency,
                    adjustflag="2",
                )
                if rs.error_code != "0":
                    raise DataFetchError(f"Baostock 分钟查询失败: {rs.error_msg}")
                data_list = []
                while rs.next():
                    data_list.append(rs.get_row_data())
                if not data_list:
                    raise DataFetchError(f"Baostock 未查询到 {stock_code} 的分钟数据")
                df = pd.DataFrame(data_list, columns=rs.fields)
                df["date"] = pd.to_datetime(df["date"])
                return df
            except Exception as e:
                if isinstance(e, DataFetchError):
                    raise
                raise DataFetchError(f"Baostock 获取分钟数据失败: {e}") from e

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        """
        从 Baostock 获取原始数据

        使用 query_history_k_data_plus() 获取日线数据

        流程：
        1. 检查是否为美股（不支持）
        2. 使用上下文管理器管理连接
        3. 转换股票代码格式
        4. 调用 API 查询数据
        5. 将结果转换为 DataFrame
        """
        # 美股不支持，抛出异常让 DataFetcherManager 切换到其他数据源
        if _is_us_code(stock_code):
            raise DataFetchError(f"BaostockFetcher 不支持美股 {stock_code}，请使用 AkshareFetcher 或 YfinanceFetcher")

        # 港股不支持，抛出异常让 DataFetcherManager 切换到其他数据源
        if _is_hk_market(stock_code):
            raise DataFetchError(f"BaostockFetcher 不支持港股 {stock_code}，请使用 AkshareFetcher")

        # 北交所不支持，抛出异常让 DataFetcherManager 切换到其他数据源
        if is_bse_code(stock_code):
            raise DataFetchError(
                f"BaostockFetcher 不支持北交所 {stock_code}，将自动切换其他数据源"
            )

        # 转换代码格式
        bs_code = self._convert_stock_code(stock_code)

        logger.debug(f"调用 Baostock query_history_k_data_plus({bs_code}, {start_date}, {end_date})")

        with self._baostock_session() as bs:
            try:
                # 查询与逐行读取放在同一次限时里：行数据同样走这个 socket 拉取，
                # 只给 query 调用限时挡不住读行阶段的阻塞。
                # adjustflag: 1-后复权，2-前复权，3-不复权
                def _query_daily() -> tuple:
                    result = bs.query_history_k_data_plus(
                        code=bs_code,
                        fields="date,open,high,low,close,volume,amount,pctChg",
                        start_date=start_date,
                        end_date=end_date,
                        frequency="d",  # 日线
                        adjustflag="2",  # 前复权
                    )
                    if result.error_code != '0':
                        raise DataFetchError(f"Baostock 查询失败: {result.error_msg}")
                    rows = []
                    while result.next():
                        rows.append(result.get_row_data())
                    return result, rows

                rs, data_list = _call_with_deadline(
                    _query_daily, _BAOSTOCK_QUERY_TIMEOUT, "日线查询", stock_code
                )

                if not data_list:
                    raise DataFetchError(f"Baostock 未查询到 {stock_code} 的数据")

                df = pd.DataFrame(data_list, columns=rs.fields)

                return df

            except Exception as e:
                if isinstance(e, DataFetchError):
                    raise
                raise DataFetchError(f"Baostock 获取数据失败: {e}") from e

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        """
        标准化 Baostock 数据

        Baostock 返回的列名：
        date, open, high, low, close, volume, amount, pctChg

        需要映射到标准列名：
        date, open, high, low, close, volume, amount, pct_chg
        """
        df = df.copy()

        # 列名映射（只需要处理 pctChg）
        column_mapping = {
            'pctChg': 'pct_chg',
        }

        df = df.rename(columns=column_mapping)

        # 数值类型转换（Baostock 返回的都是字符串）
        numeric_cols = ['open', 'high', 'low', 'close', 'volume', 'amount', 'pct_chg']
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce')

        # 添加股票代码列
        df['code'] = stock_code

        # 只保留需要的列
        keep_cols = ['code'] + STANDARD_COLUMNS
        existing_cols = [col for col in keep_cols if col in df.columns]
        df = df[existing_cols]

        return df

    def get_stock_name(self, stock_code: str) -> Optional[str]:
        """
        获取股票名称

        使用 Baostock 的 query_stock_basic 接口获取股票基本信息

        Args:
            stock_code: 股票代码

        Returns:
            股票名称，失败返回 None
        """
        # 检查缓存
        if hasattr(self, '_stock_name_cache') and stock_code in self._stock_name_cache:
            return self._stock_name_cache[stock_code]

        # 初始化缓存
        if not hasattr(self, '_stock_name_cache'):
            self._stock_name_cache = {}

        try:
            bs_code = self._convert_stock_code(stock_code)

            with self._baostock_session() as bs:
                # 查询股票基本信息
                rs = bs.query_stock_basic(code=bs_code)

                if rs.error_code == '0':
                    data_list = []
                    while rs.next():
                        data_list.append(rs.get_row_data())

                    if data_list:
                        # Baostock 返回的字段：code, code_name, ipoDate, outDate, type, status
                        fields = rs.fields
                        name_idx = fields.index('code_name') if 'code_name' in fields else None
                        if name_idx is not None and len(data_list[0]) > name_idx:
                            name = data_list[0][name_idx]
                            self._stock_name_cache[stock_code] = name
                            logger.debug(f"Baostock 获取股票名称成功: {stock_code} -> {name}")
                            return name

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"Baostock 获取股票名称失败 {stock_code}: {e}")

        return None

    def get_stock_list(self) -> Optional[pd.DataFrame]:
        """
        获取股票列表

        使用 Baostock 的 query_stock_basic 接口获取全部股票列表

        Returns:
            包含 code, name 列的 DataFrame，失败返回 None
        """
        try:
            with self._baostock_session() as bs:
                # 查询所有股票基本信息
                rs = bs.query_stock_basic()

                if rs.error_code == '0':
                    data_list = []
                    while rs.next():
                        data_list.append(rs.get_row_data())

                    if data_list:
                        df = pd.DataFrame(data_list, columns=rs.fields)

                        # 转换代码格式（去除 sh. 或 sz. 前缀）
                        df['code'] = df['code'].apply(lambda x: x.split('.')[1] if '.' in x else x)
                        df = df.rename(columns={'code_name': 'name'})

                        # 更新缓存
                        if not hasattr(self, '_stock_name_cache'):
                            self._stock_name_cache = {}
                        for _, row in df.iterrows():
                            self._stock_name_cache[row['code']] = row['name']

                        logger.info(f"Baostock 获取股票列表成功: {len(df)} 条")
                        return df[['code', 'name']]

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"Baostock 获取股票列表失败: {e}")

        return None


if __name__ == "__main__":
    # 测试代码
    logging.basicConfig(level=logging.DEBUG)

    fetcher = BaostockFetcher()

    try:
        # 测试历史数据
        df = fetcher.get_daily_data('600519')  # 茅台
        print(f"获取成功，共 {len(df)} 条数据")
        print(df.tail())

        # 测试股票名称
        name = fetcher.get_stock_name('600519')
        print(f"股票名称: {name}")

    except Exception as e:  # noqa: BLE001 - 演示入口 print 留痕（审计 H3 第四批）
        print(f"获取失败: {e}")
