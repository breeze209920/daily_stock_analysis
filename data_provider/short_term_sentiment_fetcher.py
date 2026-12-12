# -*- coding: utf-8 -*-
"""
短线情绪数据抓取器 (ShortTermSentimentFetcher)
===============================================

数据来源：东方财富（通过 akshare）
覆盖七步复盘框架所需全部原始数据：

  - 涨停板池    → stock_zt_pool_em          (步骤1情绪 / 步骤2连板梯队)
  - 跌停板池    → stock_zt_pool_dtgc_em     (步骤5亏钱效应)
  - 昨涨停今表现 → stock_zt_pool_previous_em (步骤1昨涨停今收益 / 步骤2梯队追踪)
  - 强势股池    → stock_zt_pool_strong_em   (步骤6重点标的)
  - 龙虎榜      → stock_lhb_detail_em       (步骤4资金流向)

设计原则：
  - 全部接口 fail-open：抓取失败返回空 DataFrame，不抛异常不阻塞
  - 建议在每日收盘后 15:30+ 调用
  - 无需 Token，无需配置，开箱即用
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

_DEFAULT_RETRY = 2
_RETRY_SLEEP = 2.0
# 单次上游调用的硬上限（秒）。akshare 底层 requests 默认不带超时，
# 东财接口偶发挂起时会一直阻塞调用线程，这里必须给出上限。
_CALL_TIMEOUT = 15.0


def _latest_trading_date() -> str:
    return datetime.now().strftime("%Y%m%d")


def _call_with_deadline(fn, *args, timeout: float = _CALL_TIMEOUT, **kwargs):
    """在守护线程中执行上游调用，超时即抛 TimeoutError，避免调用线程被无限占住。"""
    outcome: dict = {}

    def _target() -> None:
        try:
            outcome["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - 交由调用方按原有语义处理
            outcome["error"] = exc

    worker = threading.Thread(
        target=_target,
        name=f"short-term-fetch-{getattr(fn, '__name__', 'fn')}",
        daemon=True,
    )
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"{getattr(fn, '__name__', fn)} 调用超过 {timeout:g}s 未返回")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def _safe_fetch(fn, *args, retry: int = _DEFAULT_RETRY, timeout: float = _CALL_TIMEOUT, **kwargs) -> pd.DataFrame:
    """带重试的安全调用包装器，失败时返回空 DataFrame。"""
    for attempt in range(retry + 1):
        try:
            result = _call_with_deadline(fn, *args, timeout=timeout, **kwargs)
            if isinstance(result, pd.DataFrame):
                return result
            return pd.DataFrame()
        except TimeoutError as exc:
            # 上游已经卡住，重试只会继续占用线程；直接 fail-open。
            logger.error(
                "short_term_fetcher: %s 调用超过 %.1fs 未返回，放弃本轮抓取: %s",
                getattr(fn, "__name__", str(fn)), timeout, exc,
            )
            return pd.DataFrame()
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            if attempt < retry:
                logger.warning(
                    "short_term_fetcher: %s 第%d次失败，%.1fs后重试: %s",
                    getattr(fn, "__name__", str(fn)), attempt + 1, _RETRY_SLEEP, exc,
                )
                time.sleep(_RETRY_SLEEP)
            else:
                logger.error(
                    "short_term_fetcher: %s 全部重试耗尽: %s",
                    getattr(fn, "__name__", str(fn)), exc,
                )
    return pd.DataFrame()


class ShortTermSentimentFetcher:
    """超短线情绪数据抓取器（无状态，可复用）。"""

    def fetch_limit_up_pool(self, date: Optional[str] = None) -> pd.DataFrame:
        """今日涨停板池 — 含连板数、炸板次数、封板资金、首封时间。"""
        try:
            import akshare as ak
        except ImportError:
            logger.error("akshare 未安装")
            return pd.DataFrame()
        date = date or _latest_trading_date()
        logger.info("抓取涨停板池 date=%s", date)
        frame = _safe_fetch(ak.stock_zt_pool_em, date=date)
        if frame.empty:
            frame = self._zzshare_limit_up_fallback(date)
        return frame

    def _zzshare_limit_up_fallback(self, date: str) -> pd.DataFrame:
        """akshare 涨停池为空时的可选兜底（zzshare），失败仍返回空表。"""
        try:
            from .zzshare_review_fetcher import fetch_limit_up_pool

            frame = fetch_limit_up_pool(date)
        except Exception as exc:  # noqa: BLE001 - 兜底失败不影响主链路
            logger.debug("short_term_fetcher: zzshare 涨停池兜底失败: %s", exc)
            return pd.DataFrame()
        if not frame.empty:
            logger.info("short_term_fetcher: akshare 涨停池为空，zzshare 兜底 %d 只", len(frame))
        return frame

    def fetch_limit_down_pool(self, date: Optional[str] = None) -> pd.DataFrame:
        """今日跌停板池 — 含连续跌停数、开板次数。"""
        try:
            import akshare as ak
        except ImportError:
            return pd.DataFrame()
        date = date or _latest_trading_date()
        logger.info("抓取跌停板池 date=%s", date)
        return _safe_fetch(ak.stock_zt_pool_dtgc_em, date=date)

    def fetch_yesterday_limit_up_today(self, date: Optional[str] = None) -> pd.DataFrame:
        """昨日涨停今日表现 — 含昨日连板数、今日涨跌幅、振幅。"""
        try:
            import akshare as ak
        except ImportError:
            return pd.DataFrame()
        date = date or _latest_trading_date()
        logger.info("抓取昨日涨停今日表现 date=%s", date)
        return _safe_fetch(ak.stock_zt_pool_previous_em, date=date)

    def fetch_strong_pool(self, date: Optional[str] = None) -> pd.DataFrame:
        """强势股池 — 量比放大、创新高标的，步骤6重点标的来源。"""
        try:
            import akshare as ak
        except ImportError:
            return pd.DataFrame()
        date = date or _latest_trading_date()
        logger.info("抓取强势股池 date=%s", date)
        return _safe_fetch(ak.stock_zt_pool_strong_em, date=date)

    def fetch_dragon_tiger_board(self, date: Optional[str] = None) -> pd.DataFrame:
        """
        抓取龙虎榜明细数据（当日）。
        包含上榜原因、机构/游资解读、龙虎榜净买额等，
        用于步骤4「资金流向追踪」中的主力席位分析。

        返回 DataFrame 核心字段：
          代码, 名称, 上榜日, 解读, 涨跌幅,
          龙虎榜净买额, 龙虎榜买入额, 龙虎榜卖出额,
          净买额占总成交比, 上榜原因
        """
        try:
            import akshare as ak
        except ImportError:
            return pd.DataFrame()

        from datetime import timedelta
        date = date or _latest_trading_date()
        # lhb_detail_em 需要 start_date < end_date，扩大到前3天确保拿到数据
        dt = datetime.strptime(date, "%Y%m%d")
        start = (dt - timedelta(days=3)).strftime("%Y%m%d")
        logger.info("ShortTermSentimentFetcher: 抓取龙虎榜 date=%s", date)
        df = _safe_fetch(ak.stock_lhb_detail_em, start_date=start, end_date=date)
        # 只保留当日上榜记录（上榜日字段类型可能是 date 或 str）
        if not df.empty and "上榜日" in df.columns:
            target = pd.to_datetime(date, format="%Y%m%d").date()
            df["_date"] = pd.to_datetime(df["上榜日"]).dt.date
            df = df[df["_date"] == target].drop(columns=["_date"])
        return df

    def fetch_all_raw(self, date: Optional[str] = None) -> dict:
        """
        一次性返回全部五类原始 DataFrame 字典。
        任意一项失败不影响其他项。
        """
        date = date or _latest_trading_date()
        return {
            "date": date,
            "limit_up": self.fetch_limit_up_pool(date),
            "limit_down": self.fetch_limit_down_pool(date),
            "prev_limit_up": self.fetch_yesterday_limit_up_today(date),
            "strong": self.fetch_strong_pool(date),
            "dragon_tiger": self.fetch_dragon_tiger_board(date),
        }
