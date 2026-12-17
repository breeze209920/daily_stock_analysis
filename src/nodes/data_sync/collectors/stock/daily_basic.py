"""
每日指标数据采集器

采集每日指标数据（PE/PB/换手率/市值等），用于因子选股回测。
支持并行采集和失败自动重试。

字段说明：
- ts_code: 股票代码
- trade_date: 交易日期
- close: 收盘价
- turnover_rate: 换手率（%）
- turnover_rate_f: 换手率（自由流通股）
- volume_ratio: 量比
- pe: 市盈率（总市值/净利润，亏损为空）
- pe_ttm: 市盈率TTM（总市值/滚动净利润）
- pb: 市净率
- ps: 市销率
- ps_ttm: 市销率TTM
- dv_ratio: 股息率（%）
- dv_ttm: 股息率TTM
- total_share: 总股本（万股）
- float_share: 流通股本（万股）
- free_share: 自由流通股本（万股）
- total_mv: 总市值（亿元，已转换）
- circ_mv: 流通市值（亿元，已转换）

调度时间:
- 可通过 SYNC_DAILY_BASIC_SCHEDULE 环境变量配置
- 默认: 每个交易日 16:00 (收盘后)
"""
from datetime import datetime
from typing import Any, Dict

from src.agent_core.managers import data_source_manager
from src.nodes.data_sync.collectors.stock.base import TemplateStockCollector


def _clean_daily_basic_record(record: Dict) -> Dict:
    """
    清洗 daily_basic 记录

    参考 stock_basic.py 的 _add_financial_metrics 逻辑:
    - 市值：从万元转换为亿元
    - 估值：过滤 NaN/None，亏损公司保留 None
    - 交易指标：过滤 NaN
    """
    cleaned = {
        "ts_code": record.get("ts_code"),
        "trade_date": record.get("trade_date"),
    }

    if "close" in record and record["close"] is not None:
        try:
            value = float(record["close"])
            if value == value:  # 非 NaN
                cleaned["close"] = value
        except (ValueError, TypeError):
            pass

    for field in ["total_mv", "circ_mv"]:
        if field in record and record[field] is not None:
            try:
                value = float(record[field])
                if value == value:
                    cleaned[field] = value / 10000
            except (ValueError, TypeError):
                pass

    for field in ["pe", "pb", "pe_ttm", "ps", "ps_ttm", "dv_ratio", "dv_ttm"]:
        if field in record:
            val = record[field]
            if val is None:
                cleaned[field] = None
            else:
                try:
                    value = float(val)
                    if value == value:
                        cleaned[field] = value
                    else:
                        cleaned[field] = None
                except (ValueError, TypeError):
                    cleaned[field] = None

    for field in ["turnover_rate", "turnover_rate_f", "volume_ratio"]:
        if field in record and record[field] is not None:
            try:
                value = float(record[field])
                if value == value:
                    cleaned[field] = value
            except (ValueError, TypeError):
                pass

    for field in ["total_share", "float_share", "free_share"]:
        if field in record and record[field] is not None:
            try:
                value = float(record[field])
                if value == value:
                    cleaned[field] = value
            except (ValueError, TypeError):
                pass

    return cleaned


class DailyBasicCollector(TemplateStockCollector):
    """采集所有股票的每日指标数据（PE/PB/换手率/市值等）。"""

    name = "daily_basic"
    description = "采集股票每日指标数据（PE/PB/换手率/市值等）"
    default_schedule = "0 16 * * 1-5"
    SCHEDULE_ATTR = "daily_basic_schedule"

    LOG_LABEL = "daily_basic"
    SKIP_LABEL = "Daily basic"
    COLLECTION = "daily_basic"
    SYNC_MODE = "history"
    REQUIRE_LATEST = True
    NO_ITEMS_MESSAGE = "No trade dates found in range"
    MAX_CONCURRENT = 3

    HISTORY_START_DATE = "20180101"
    HISTORY_SYNC_DAYS_THRESHOLD = 30
    WRITE_BATCH_SIZE = 5000

    async def _fetch_records(self, item: str, start_date: str, end_date: str) -> Any:
        records, _ = await data_source_manager.get_daily_basic(trade_date=item)
        return records

    async def _persist(self, records: Any, item: Any, start_date: str, end_date: str) -> int:
        if not records:
            return 0
        cleaned_records = []
        for record in records:
            cleaned = _clean_daily_basic_record(record)
            cleaned["updated_at"] = datetime.utcnow()
            cleaned_records.append(cleaned)
        return await self._write_buffer(
            buffer=cleaned_records,
            collection=self.COLLECTION,
            key_fields=self.KEY_FIELDS,
        )
