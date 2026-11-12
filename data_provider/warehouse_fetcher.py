"""本地全市场日线仓库数据源（``data/warehouse.duckdb`` 的 ``daily_bars``）。

为什么把它放在队列最前（``WAREHOUSE_PRIORITY`` 默认 -10，早于腾讯的 -5）：
东财 / 通达信 / Baostock 在本机房属于结构性不可用（东财 IP 封禁、通达信行情端口不通、
Baostock 服务端拉黑 error_code=10001011），仅靠腾讯一个源既慢又容易触发其 WAF。
而仓库覆盖全市场 5383 只、192 万根日线（2025-04 至今），毫秒级、零网络，是这个链路上
最可靠的一跳。

走仓库不会丢「当日那一根」：取数成功后 DataFetcherManager 会用实时行情补齐/刷新今天
（见其 ``[数据源对齐]`` 分支），所以仍然拿得到当日价。

边界（宁可让位，不给错数据）：
1. 仓库文件不存在 → 返回空，且 ``is_available_for_request`` 会先把自己摘掉；
2. 该股在请求窗口内无数据 → 返回空，交给下一个源（腾讯）；
3. 请求起点早于仓库最早交易日 → 返回空。此时仓库必然缺头部历史，交联网源处理，
   与改动前行为一致，绝不给出被静默截断的历史。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from src.utils.duckdb_read import open_duckdb_readonly

from .base import BaseFetcher

logger = logging.getLogger(__name__)

_WAREHOUSE_PATH = Path(__file__).resolve().parent.parent / "data" / "warehouse.duckdb"

# 与 BaseFetcher._normalize_data 的约定列一致（date/open/high/low/close/volume/amount/pct_chg）
_RAW_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount", "pct_chg"]
_VALUE_COLUMNS = ("open", "high", "low", "close", "volume", "amount", "pct_chg")

# 允许的「头部缺口」上限（日历日）。调用方（如 K 线端点）普遍按 ``days × 1.6`` 取窗口，
# 留了安全余量，因此请求区间常比实际需要的长一点点：仓库少覆盖开头几天完全不影响结果。
# 但若按「起点早于仓库最早日就整单让位」处理，就会为这区区几十天丢掉整个仓库、
# 退回联网全量拉取 —— 2026-10-09 实测 91 次让位全是这种情况（缺口仅 ~28 天）。
# 故这里只对「缺口超过阈值」的真·长历史需求让位，其余用仓库余下区间照常服务。
# 调大即可更激进地用本地仓库；设 0 即恢复「严格覆盖起点」的旧行为。
_MAX_HEAD_GAP_DAYS = int(os.getenv("WAREHOUSE_MAX_HEAD_GAP_DAYS", "60") or 60)


def _to_date_str(value: object) -> Optional[str]:
    """只接受 YYYY-MM-DD；其余（None/空/畸形）一律返回 None，由 SQL 跳过该条件。"""
    if value is None:
        return None
    text = str(value).strip()[:10]
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    return text


class WarehouseFetcher(BaseFetcher):
    """从本地全市场日线仓库读取日线（零网络、毫秒级）。"""

    name = "WarehouseFetcher"
    priority = int(os.getenv("WAREHOUSE_PRIORITY", "-10"))
    # 该股/该窗口无数据时返回空帧而不是抛错，交给下一个源（腾讯）兜底，
    # 也避免因为「某只新股缺历史」把这本地源打成熔断。
    allow_empty_daily_data = True
    # 本地文件读取没有上游 QPS 概念，豁免 manager 的「同源最小间隔」节流（否则每次白等 0.2s）
    is_local_source = True

    # 仓库全局最早交易日（进程内缓存；仓库按日全量重建，进程生命周期内不会变）
    _min_trade_date_cache: Optional[str] = None

    @classmethod
    def _warehouse_min_trade_date(cls) -> Optional[str]:
        if cls._min_trade_date_cache is not None:
            return cls._min_trade_date_cache or None
        value = ""
        try:

            connection = open_duckdb_readonly(str(_WAREHOUSE_PATH))
            try:
                row = connection.execute("SELECT min(trade_date) FROM daily_bars").fetchone()
            finally:
                connection.close()
            if row and row[0]:
                value = str(row[0])[:10]
        except Exception as exc:  # noqa: BLE001 - 仓库不可读时退化为「不设起点限制」
            logger.debug("[WarehouseFetcher] 读取仓库最早交易日失败: %s", exc)
        cls._min_trade_date_cache = value
        return value or None

    @classmethod
    def is_available_for_request(cls, capability: str = "") -> bool:
        """仓库文件不存在时先把自己摘掉，避免每轮白跑一次。"""
        return _WAREHOUSE_PATH.is_file()

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        if not _WAREHOUSE_PATH.is_file():
            logger.info("[WarehouseFetcher] 本地仓库不存在，让位给联网源: %s", _WAREHOUSE_PATH)
            return pd.DataFrame(columns=_RAW_COLUMNS)

        start = _to_date_str(start_date)
        end = _to_date_str(end_date)

        # 请求起点早于仓库最早交易日：缺口小就直接用仓库余下区间（调用方本就留了余量），
        # 只有缺口大到属于「真·长历史需求」时才整单让位给联网源
        if start:
            min_date = self._warehouse_min_trade_date()
            if min_date and start < min_date:
                try:
                    gap_days = (
                        datetime.strptime(min_date, "%Y-%m-%d")
                        - datetime.strptime(start, "%Y-%m-%d")
                    ).days
                except ValueError:
                    gap_days = 0
                if gap_days > _MAX_HEAD_GAP_DAYS:
                    logger.info(
                        "[WarehouseFetcher] %s 请求起点 %s 早于仓库最早交易日 %s 达 %d 天"
                        "（>%d 天容差），让位给联网源",
                        stock_code,
                        start,
                        min_date,
                        gap_days,
                        _MAX_HEAD_GAP_DAYS,
                    )
                    return pd.DataFrame(columns=_RAW_COLUMNS)
                logger.info(
                    "[WarehouseFetcher] %s 请求起点 %s 早于仓库最早交易日 %s 仅 %d 天"
                    "（≤%d 天容差），用仓库余下区间服务",
                    stock_code,
                    start,
                    min_date,
                    gap_days,
                    _MAX_HEAD_GAP_DAYS,
                )


        sql = (
            "SELECT trade_date, open, high, low, close, volume, amount, pct_chg "
            "FROM daily_bars WHERE code = ?"
        )
        params: list = [stock_code]
        if start:
            sql += " AND trade_date >= ?"
            params.append(start)
        if end:
            sql += " AND trade_date <= ?"
            params.append(end)
        sql += " ORDER BY trade_date"

        try:
            connection = open_duckdb_readonly(str(_WAREHOUSE_PATH))
            try:
                rows = connection.execute(sql, params).fetchall()
            finally:
                connection.close()
        except Exception as exc:  # noqa: BLE001 - 读库失败按「无数据」让位，不触发熔断
            logger.warning("[WarehouseFetcher] %s 读取本地仓库失败，让位给联网源: %s", stock_code, exc)
            return pd.DataFrame(columns=_RAW_COLUMNS)

        if not rows:
            return pd.DataFrame(columns=_RAW_COLUMNS)
        return pd.DataFrame(rows, columns=_RAW_COLUMNS)

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        out = df.copy()
        out["date"] = pd.to_datetime(out["date"], errors="coerce")
        out["code"] = stock_code
        for column in _VALUE_COLUMNS:
            if column in out.columns:
                out[column] = pd.to_numeric(out[column], errors="coerce")
        return out

    def get_belong_board(self, stock_code: str) -> Optional[pd.DataFrame]:
        """获取股票所属行业板块（零网络、毫秒级）。

        数据来源：``data/industry_hierarchy.json``（申万一/二级 + 成分股），经
        ``src/services/quant/industry_map`` 读取（mtime 缓存、fail-open），与行业
        势力图 / 行业中性化共用同一份词典，不新增配置项。

        边界（宁可让位，不给错数据）：
        - 词典缺失 / 损坏 / 该股未收录成分表 → 返回 None，由
          ``DataFetcherManager.get_belong_boards`` 落到下一个候选源（联网兜底）。

        Returns:
            两行 DataFrame（申万一级在前、二级在后），列与 manager 的
            ``_normalize_belong_boards`` 约定一致（板块名称/板块类型）。
        """
        from src.services.quant.industry_map import industry_of

        sw1 = industry_of(stock_code, "sw1")
        sw2 = industry_of(stock_code, "sw2")
        if not sw1 and not sw2:
            logger.debug("[WarehouseFetcher] %s 不在本地行业词典中，让位给联网源", stock_code)
            return None

        rows = []
        if sw1:
            rows.append({"板块名称": sw1, "板块类型": "申万一级行业"})
        if sw2:
            rows.append({"板块名称": sw2, "板块类型": "申万二级行业"})
        logger.info("[WarehouseFetcher] %s 命中本地行业词典: %s", stock_code, " / ".join(r["板块名称"] for r in rows))
        return pd.DataFrame(rows)
