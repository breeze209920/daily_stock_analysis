"""
概念板块资金流向采集器

使用日期同步策略，支持并行采集和失败重试。
数据来源: 同花顺概念板块资金流向 (moneyflow_cnt_ths)

调度时间:
- 可通过 SYNC_MONEYFLOW_CONCEPT_SCHEDULE 环境变量配置
- 默认: 每个交易日 16:05 (收盘后)
"""
from typing import Any

from src.agent_core.managers import data_source_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector


class MoneyflowConceptCollector(TemplateStockCollector):
    """采集同花顺概念板块资金流向数据。"""

    name = "moneyflow_concept"
    description = "采集概念板块资金流向数据"
    default_schedule = "5 16 * * 1-5"
    SCHEDULE_ATTR = "moneyflow_concept_schedule"

    LOG_LABEL = "moneyflow concept"
    SKIP_LABEL = "Moneyflow concept"
    COLLECTION = "moneyflow_concept"
    INITIAL_SYNC_DAYS = 30
    WRITE_BATCH_SIZE = 1000
    MAX_CONCURRENT = 5
    API_INTERVAL = 0.2

    async def _fetch_records(self, item: str, start_date: str, end_date: str) -> Any:
        records, _ = await data_source_manager.get_moneyflow_concept(trade_date=item)
        return records
