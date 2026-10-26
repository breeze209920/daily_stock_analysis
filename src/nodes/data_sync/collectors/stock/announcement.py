# -*- coding: utf-8 -*-
"""全市场公告采集器（东财公告接口，经 akshare 封装）。

背景：仓库此前没有任何公告采集，个股分析里的「公告/减持/业绩预告」只能靠 LLM 联网搜索，
结果不落库、无法回溯。线上实测 `ak.stock_notice_report(symbol="全部", date=YYYYMMDD)`
单日可返回 1800+ 条（代码/名称/公告标题/公告类型/公告日期/网址），来源稳定，故独立成任务。

存储：MongoDB `announcements` 集合，幂等键 `code_date_title`。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, List

from src.agent_core.base import BaseCollector
from src.agent_core.managers import mongo_manager
from src.agent_core.settings import settings


class AnnouncementCollector(BaseCollector):
    """采集当日全市场公告并落库（按 code+date+title 幂等）。"""

    name = "announcement"
    description = "采集全市场公告（东财公告接口）"
    default_schedule = "40 18 * * 1-5"  # 工作日 18:40，晚于复盘数据、早于 20:30 四价构建

    MAX_ROWS = 6000

    @property
    def schedule(self) -> str:
        return getattr(settings.data_sync, "announcement_schedule", None) or self.default_schedule

    async def collect(self) -> Dict[str, Any]:
        trade_date = datetime.now().strftime("%Y%m%d")
        if await mongo_manager.is_synced(self.name, trade_date):
            self.logger.info("Announcements %s already synced, skipping", trade_date)
            return {"count": 0, "message": f"Already synced {trade_date}", "skipped": True}

        records = await asyncio.to_thread(self._fetch_rows, trade_date)
        if not records:
            return {"count": 0, "message": f"No announcements for {trade_date}"}

        saved = await mongo_manager.bulk_upsert(
            collection="announcements",
            documents=records,
            key_fields=["_key"],
        )
        count = int(saved.get("upserted", 0)) + int(saved.get("modified", 0))
        await mongo_manager.record_sync(self.name, trade_date, count)
        self.logger.info("Announcements %s synced: %d rows", trade_date, count)
        return {"count": count, "trade_date": trade_date, "rows": len(records)}

    def _fetch_rows(self, trade_date: str) -> List[Dict[str, Any]]:
        """同步抓取（在线程池里跑，避免阻塞事件循环）。"""
        try:
            import akshare as ak

            frame = ak.stock_notice_report(symbol="全部", date=trade_date)
        except Exception as exc:  # noqa: BLE001 - 上游不可用时本轮跳过，下轮重试
            self.logger.warning("公告抓取失败 %s: %s", trade_date, exc)
            return []
        if frame is None or getattr(frame, "empty", True):
            return []

        rows: List[Dict[str, Any]] = []
        seen = set()
        for record in frame.head(self.MAX_ROWS).to_dict("records"):
            code = str(record.get("代码") or "").strip()
            title = str(record.get("公告标题") or "").strip()
            if not code or not title:
                continue
            day = str(record.get("公告日期") or "")[:10]
            key = f"{code}_{day}_{title[:60]}"
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "_key": key,
                    "ts_code": code,
                    "name": str(record.get("名称") or "").strip(),
                    "title": title,
                    "category": str(record.get("公告类型") or "").strip(),
                    "trade_date": day,
                    "url": str(record.get("网址") or "").strip(),
                    "source": "eastmoney_notice",
                    "created_at": datetime.utcnow(),
                }
            )
        return rows
