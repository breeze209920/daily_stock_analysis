# -*- coding: utf-8 -*-
"""股票数据采集器的模板基类。

六份 collector（daily / daily_basic / index_daily / limit_list /
moneyflow_concept / moneyflow_industry）此前各自重复同一段骨架：
取最新交易日 → 判断是否已同步 → 确定同步范围 → 组装批次 → 并行采集写入 →
记录同步 → 拼返回结果。差异只在「批次怎么取、记录怎么取、写到哪里、结果键叫什么」。

本模块把这个骨架固定为模板方法 :meth:`TemplateStockCollector.collect`，子类只声明元
数据和四个钩子（``_get_items`` / ``_fetch_records`` / ``_persist`` / ``_log_start``）。
所有返回值、日志文案、休眠与重试语义保持与抽取前逐字一致。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional, Tuple

from src.agent_core.base import BaseCollector
from src.agent_core.managers import data_source_manager, mongo_manager
from src.agent_core.settings import settings


class TemplateStockCollector(BaseCollector):
    """日期/标的批次型采集器的公共模板。"""

    # ── 子类必须声明的元数据 ────────────────────────────────────────────────
    LOG_LABEL: str = ""
    SKIP_LABEL: str = ""
    ITEM_LABEL: str = "dates"
    COLLECTION: str = ""
    KEY_FIELDS: List[str] = ["ts_code", "trade_date"]
    SYNC_MODE: str = "simple"          # simple -> 二元组；history -> 三元组
    SUCCESS_KEY: str = "success_dates"
    FAILED_KEY: str = "failed_dates"
    REQUIRE_LATEST: bool = False
    API_INTERVAL: float = 0.0
    MAX_CONCURRENT: int = 3
    NO_ITEMS_MESSAGE: str = "No trade dates in range"
    SCHEDULE_ATTR: str = ""

    @property
    def schedule(self) -> str:
        return getattr(settings.data_sync, self.SCHEDULE_ATTR, None) or self.default_schedule

    # ── 模板钩子 ────────────────────────────────────────────────────────────
    async def _get_items(
        self, start_date: str, end_date: str, is_history_sync: bool
    ) -> List[Any]:
        """默认按交易日列表作为批次；股票代码/批次列表由子类覆盖。"""
        return await self._get_trade_dates(start_date, end_date)

    async def _fetch_records(
        self, item: Any, start_date: str, end_date: str
    ) -> Any:
        """取回单个批次的原始记录。"""
        raise NotImplementedError

    async def _persist(
        self, records: Any, item: Any, start_date: str, end_date: str
    ) -> int:
        """把单个批次的记录落库，返回实际写入条数。"""
        if not records:
            return 0
        return await self._write_buffer(
            buffer=records,
            collection=self.COLLECTION,
            key_fields=self.KEY_FIELDS,
        )

    def _item_id(self, item: Any) -> str:
        return str(item)

    def _log_start(
        self, start_date: str, end_date: str, items: List[Any], sync_type_desc: str
    ) -> None:
        prefix = f"[{sync_type_desc}] " if self.SYNC_MODE == "history" else ""
        self.logger.info(
            f"{prefix}Syncing {self.LOG_LABEL}: {start_date} -> {end_date} "
            f"({len(items)} {self.ITEM_LABEL})"
        )

    def _message(
        self, total_count: int, result: Dict[str, Any], sync_type_desc: str
    ) -> str:
        prefix = f"[{sync_type_desc}] " if self.SYNC_MODE == "history" else ""
        return (
            f"{prefix}Synced {total_count} records "
            f"({result['success']}/{result['total']} {self.ITEM_LABEL})"
        )

    # ── 模板方法 ────────────────────────────────────────────────────────────
    async def collect(self) -> Dict[str, Any]:
        latest_trade_date, _ = await data_source_manager.get_latest_trade_date()

        if self.REQUIRE_LATEST and not latest_trade_date:
            return {"count": 0, "message": "Cannot get latest trade date"}

        if await mongo_manager.is_synced(self.name, latest_trade_date):
            self.logger.info(f"{self.SKIP_LABEL} {latest_trade_date} already synced, skipping")
            return {
                "count": 0,
                "message": f"Already synced {latest_trade_date}",
                "skipped": True,
            }

        if self.SYNC_MODE == "history":
            sync_info: Optional[Tuple[Any, ...]] = await self._determine_sync_range(latest_trade_date)
        else:
            sync_info = await self._determine_sync_range_simple(latest_trade_date)

        if sync_info is None:
            return {
                "count": 0,
                "message": f"Already synced {latest_trade_date}",
                "skipped": True,
            }

        start_date, end_date = sync_info[:2]
        is_history_sync = bool(sync_info[2]) if len(sync_info) > 2 else False
        sync_type_desc = "历史同步" if is_history_sync else "增量同步"

        items = await self._get_items(start_date, end_date, is_history_sync)
        if not items:
            return {"count": 0, "message": self.NO_ITEMS_MESSAGE}

        self._log_start(start_date, end_date, items, sync_type_desc)

        total_count = 0

        async def collect_one(item: Any) -> int:
            nonlocal total_count
            records = await self._fetch_records(item, start_date, end_date)
            count = await self._persist(records, item, start_date, end_date)
            total_count += count
            if self.API_INTERVAL:
                await asyncio.sleep(self.API_INTERVAL)
            return count

        result = await self._parallel_collect(
            items=items,
            collect_func=collect_one,
            max_concurrent=self.MAX_CONCURRENT,
            retry_failures=True,
            item_id_func=self._item_id,
        )

        await mongo_manager.record_sync(
            sync_type=self.name,
            sync_date=end_date,
            count=total_count,
        )

        out: Dict[str, Any] = {
            "count": total_count,
            "start_date": start_date,
            "end_date": end_date,
        }
        if self.SYNC_MODE == "history":
            out["sync_type"] = sync_type_desc
        out[self.SUCCESS_KEY] = result["success"]
        out[self.FAILED_KEY] = result["failed"]
        out["message"] = self._message(total_count, result, sync_type_desc)
        return out
