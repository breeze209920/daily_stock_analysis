"""
涨跌停数据采集器

使用日期同步策略：
- 如果没有同步记录，从前30天开始同步
- 增量同步：从上次同步日期的下一天同步到今天
- 已同步：如果今天已同步则跳过
- 支持失败自动重试

数据来源: 每日涨跌停统计 (limit_list_d)

调度时间:
- 可通过 SYNC_LIMIT_LIST_SCHEDULE 环境变量配置
- 默认: 每个交易日 16:10 (收盘后)
"""
from typing import Any

from src.agent_core.managers import data_source_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector


class LimitListCollector(TemplateStockCollector):
    """采集每日涨跌停统计数据。"""

    name = "limit_list"
    description = "采集涨跌停统计数据"
    default_schedule = "10 16 * * 1-5"
    SCHEDULE_ATTR = "limit_list_schedule"

    LOG_LABEL = "limit list"
    SKIP_LABEL = "Limit list"
    COLLECTION = "limit_list"
    INITIAL_SYNC_DAYS = 30
    WRITE_BATCH_SIZE = 1000
    MAX_CONCURRENT = 3
    API_INTERVAL = 0.5

    async def _fetch_records(self, item: str, start_date: str, end_date: str) -> Any:
        records, _ = await data_source_manager.get_limit_list(trade_date=item)
        return records
