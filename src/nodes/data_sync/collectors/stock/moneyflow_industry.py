"""
行业资金流向采集器

使用日期同步策略，支持并行采集和失败重试。
数据来源: 同花顺行业资金流向 (moneyflow_ind_ths)

调度时间:
- 可通过 SYNC_MONEYFLOW_INDUSTRY_SCHEDULE 环境变量配置
- 默认: 每个交易日 16:00 (收盘后)
"""
from typing import Any

from src.agent_core.managers import data_source_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector


class MoneyflowIndustryCollector(TemplateStockCollector):
    """采集同花顺行业资金流向数据。"""

    name = "moneyflow_industry"
    description = "采集行业资金流向数据"
    default_schedule = "0 16 * * 1-5"
    SCHEDULE_ATTR = "moneyflow_industry_schedule"

    LOG_LABEL = "moneyflow industry"
    SKIP_LABEL = "Moneyflow industry"
    COLLECTION = "moneyflow_industry"
    INITIAL_SYNC_DAYS = 30
    WRITE_BATCH_SIZE = 1000
    MAX_CONCURRENT = 5
    API_INTERVAL = 0.2

    async def _fetch_records(self, item: str, start_date: str, end_date: str) -> Any:
        records, _ = await data_source_manager.get_moneyflow_industry(trade_date=item)
        return records
