"""
股票池管理器

管理回测的股票池范围，支持:
- 全市场 A 股
- 排除规则（ST、次新股、涨跌停）
- 获取调仓日期列表
"""

import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Set

from src.agent_common.enums import ExcludeRule, UniverseType
from src.agent_core.managers import data_source_manager, mongo_manager
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"


class UniverseManager:
    """
    股票池管理器
    
    职责:
    1. 获取指定日期的有效股票池
    2. 应用排除规则
    3. 生成调仓日期列表
    
    数据来源:
    - stock_daily: 获取当日有交易的股票
    - stock_basic: 获取 ST 状态、上市日期
    - limit_list: 获取涨跌停信息
    """

    # 次新股定义：上市不满多少个交易日（与日线仓库的 K 线根数口径一致）
    NEW_STOCK_DAYS = 250
    # 交易日 → 自然日近似折算（250 个交易日 ≈ 365 个自然日，A 股约 244~250 交易日/年）。
    # 仅用于回退 Mongo list_date（自然日）时，从 NEW_STOCK_DAYS 推导截止日，避免硬编码。
    CALENDAR_DAYS_PER_TRADING_DAY = 365 / 250

    async def get_universe(
        self,
        universe_type: UniverseType,
        trade_date: str,
        exclude_rules: Optional[List[ExcludeRule]] = None,
    ) -> Set[str]:
        """
        获取指定日期的股票池
        
        Args:
            universe_type: 股票池类型 (目前只支持全市场)
            trade_date: 交易日期 (YYYYMMDD)
            exclude_rules: 排除规则列表
            
        Returns:
            股票代码集合
        """
        # 1. 获取基础股票池（当日有交易的股票）
        logger.debug(f"[{trade_date}] Getting tradable stocks...")
        stocks = await self._get_tradable_stocks(trade_date)

        if not stocks:
            logger.warning(f"No tradable stocks found for {trade_date}")
            return set()

        logger.info(f"[{trade_date}] Base universe: {len(stocks)} stocks")

        # 2. 应用排除规则
        if exclude_rules:
            excluded = await self._apply_exclude_rules(stocks, trade_date, exclude_rules)
            stocks = stocks - excluded
            logger.debug(f"[{trade_date}] After exclusion: {len(stocks)} stocks")

        return stocks

    async def _get_tradable_stocks(self, trade_date: str) -> Set[str]:
        """获取当日有交易的股票"""
        # 从 stock_daily 获取当日有数据的股票
        result = await mongo_manager.find_many(
            "stock_daily",
            {"trade_date": trade_date},
            projection={"ts_code": 1},
        )
        return {doc["ts_code"] for doc in result}

    async def _apply_exclude_rules(
        self,
        stocks: Set[str],
        trade_date: str,
        rules: List[ExcludeRule],
    ) -> Set[str]:
        """应用排除规则，返回需要排除的股票集合"""
        excluded = set()

        for rule in rules:
            if rule == ExcludeRule.ST:
                st_stocks = await self._get_st_stocks()
                excluded.update(st_stocks & stocks)

            elif rule == ExcludeRule.NEW_STOCK:
                new_stocks = await self._get_new_stocks(trade_date)
                excluded.update(new_stocks & stocks)

            elif rule == ExcludeRule.LIMIT_UP:
                limit_up = await self._get_limit_up_stocks(trade_date)
                excluded.update(limit_up & stocks)

            elif rule == ExcludeRule.LIMIT_DOWN:
                limit_down = await self._get_limit_down_stocks(trade_date)
                excluded.update(limit_down & stocks)

        return excluded

    async def _get_st_stocks(self) -> Set[str]:
        """获取 ST 股票（从 stock_basic 表）"""
        # ST 股票名称包含 ST
        result = await mongo_manager.find_many(
            "stock_basic",
            {"name": {"$regex": "ST", "$options": "i"}},
            projection={"ts_code": 1},
        )
        return {doc["ts_code"] for doc in result}

    @staticmethod
    def _warehouse_path() -> Path:
        """日线仓库路径（MARKET_QUANT_WAREHOUSE_PATH 可覆盖，与 market_quant_service 一致）。"""
        raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
        path = Path(raw) if raw else DEFAULT_WAREHOUSE_PATH
        return path if path.is_absolute() else ROOT / path

    def _warehouse_new_stocks(self) -> Optional[Set[str]]:
        """用真实上市交易日数推算次新股（上市以来交易日数 < NEW_STOCK_DAYS）。

        与新股系统同源：上市日来自 stock_listing_dates、交易日序号来自 market_calendar。
        辅助表不可用/无数据返回 None，交由调用方回退 Mongo——此前用「仓库 K 线根数」近似，
        仓库覆盖不足时会把只入库少量 K 线的老股误判成次新。
        仓库 code 为 6 位裸码，而调用方用 ts_code（带 .SH/.SZ/.BJ 后缀）比对，
        故这里同时展开三种后缀形式。
        """
        path = self._warehouse_path()
        if not path.is_file():
            return None
        try:

            from src.services.market_stats_alignment import load_listing_elapsed_days

            con = open_duckdb_readonly(str(path))
            try:
                elapsed = load_listing_elapsed_days(con)
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - 辅助表不可用回退 Mongo
            logger.warning("[Universe] 上市交易日数读取失败，回退 Mongo: %s", exc)
            return None

        if not elapsed:
            return None
        codes = {code for code, days in elapsed.items() if 0 < days < self.NEW_STOCK_DAYS}
        expanded = set(codes)
        for code in codes:
            expanded.update({f"{code}.SH", f"{code}.SZ", f"{code}.BJ"})
        logger.debug("[Universe] 上市日口径次新股: %d 只", len(codes))
        return expanded

    async def _get_new_stocks_from_mongo(self, trade_date: str) -> Optional[Set[str]]:
        """回退路径：用 stock_basic.list_date 的自然日近似判定次新；无数据返回 None。"""
        trade_dt = datetime.strptime(trade_date, "%Y%m%d")
        # 由 NEW_STOCK_DAYS 推导自然日窗口（250 交易日 ≈ 365 自然日），不再硬编码 365。
        cutoff_days = round(self.NEW_STOCK_DAYS * self.CALENDAR_DAYS_PER_TRADING_DAY)
        cutoff_date = (trade_dt - timedelta(days=cutoff_days)).strftime("%Y%m%d")
        try:
            result = await mongo_manager.find_many(
                "stock_basic",
                {"list_date": {"$gt": cutoff_date}},
                projection={"ts_code": 1},
            )
        except Exception as exc:  # noqa: BLE001 - Mongo 不可用时明确告警
            logger.warning("[Universe] Mongo stock_basic 次新股判定失败: %s", exc)
            return None
        codes = {doc["ts_code"] for doc in result if doc.get("ts_code")}
        return codes or None

    async def _get_new_stocks(self, trade_date: str) -> Set[str]:
        """获取次新股（上市不满 NEW_STOCK_DAYS 个交易日）。

        优先用本地日线仓库按「已有 K 线根数」推算（离线、快）；仓库不可用/无数据时
        回退 Mongo stock_basic 的 list_date（自然日近似）；两者都拿不到数据时记录
        明确 warning 并返回空集（避免静默失效）。
        """
        from_warehouse = self._warehouse_new_stocks()
        if from_warehouse is not None:
            return from_warehouse

        from_mongo = await self._get_new_stocks_from_mongo(trade_date)
        if from_mongo is None:
            logger.warning(
                "[Universe] 次新股判定数据源均不可用（日线仓库 %s 与 Mongo stock_basic），"
                "本次 NEW_STOCK 排除规则不生效",
                self._warehouse_path(),
            )
            return set()
        logger.debug("[Universe] Mongo 口径次新股: %d 只", len(from_mongo))
        return from_mongo

    async def _get_limit_up_stocks(self, trade_date: str) -> Set[str]:
        """获取涨停股（一字板：开盘=最低=涨停价）"""
        # 从 limit_list 获取涨停股
        result = await mongo_manager.find_many(
            "limit_list",
            {"trade_date": trade_date, "limit": "U"},  # U = 涨停
            projection={"ts_code": 1, "open": 1, "low": 1, "close": 1},
        )

        # 筛选一字板：open == low == close (涨停价)
        limit_up = set()
        for doc in result:
            # 简化判断：如果在涨停榜且开盘=最低，认为是一字板
            if doc.get("open") and doc.get("low"):
                if abs(doc["open"] - doc["low"]) < 0.001:
                    limit_up.add(doc["ts_code"])

        return limit_up

    async def _get_limit_down_stocks(self, trade_date: str) -> Set[str]:
        """获取跌停股"""
        result = await mongo_manager.find_many(
            "limit_list",
            {"trade_date": trade_date, "limit": "D"},  # D = 跌停
            projection={"ts_code": 1},
        )
        return {doc["ts_code"] for doc in result}

    async def get_rebalance_dates(
        self,
        start_date: str,
        end_date: str,
        freq: str = "monthly",
    ) -> List[str]:
        """
        获取调仓日期列表
        
        Args:
            start_date: 开始日期
            end_date: 结束日期
            freq: 调仓频率 "daily" | "weekly" | "monthly" | "quarterly"
            
        Returns:
            调仓日期列表
        """
        # 获取交易日历
        logger.info(f"Getting rebalance dates: {start_date} -> {end_date}, freq={freq}")
        trade_dates, _ = await data_source_manager.get_trade_calendar(start_date, end_date)
        trade_dates = sorted(trade_dates)

        if not trade_dates:
            return []

        logger.info(f"Total trade dates: {len(trade_dates)}")

        if freq == "daily":
            result = trade_dates
        elif freq == "weekly":
            result = self._filter_by_week(trade_dates)
        elif freq == "monthly":
            result = self._filter_by_month(trade_dates)
        elif freq == "quarterly":
            result = self._filter_by_quarter(trade_dates)
        else:
            logger.warning(f"Unknown freq '{freq}', using all trade dates")
            result = trade_dates

        logger.info(f"Filtered rebalance dates: {len(result)} (freq={freq})")
        return result

    def _filter_by_week(self, dates: List[str]) -> List[str]:
        """筛选每周第一个交易日"""
        result = []
        last_week = None

        for d in dates:
            dt = datetime.strptime(d, "%Y%m%d")
            week = dt.isocalendar()[:2]  # (year, week)
            if week != last_week:
                result.append(d)
                last_week = week

        return result

    def _filter_by_month(self, dates: List[str]) -> List[str]:
        """筛选每月第一个交易日"""
        result = []
        last_month = None

        for d in dates:
            month = d[:6]  # YYYYMM
            if month != last_month:
                result.append(d)
                last_month = month

        return result

    def _filter_by_quarter(self, dates: List[str]) -> List[str]:
        """筛选每季度第一个交易日"""
        result = []
        last_quarter = None

        for d in dates:
            year = d[:4]
            month = int(d[4:6])
            quarter = (month - 1) // 3 + 1
            q = f"{year}Q{quarter}"
            if q != last_quarter:
                result.append(d)
                last_quarter = q

        return result

    async def get_all_trade_dates(
        self,
        start_date: str,
        end_date: str,
    ) -> List[str]:
        """获取日期范围内的所有交易日"""
        trade_dates, _ = await data_source_manager.get_trade_calendar(start_date, end_date)
        return sorted(trade_dates)
