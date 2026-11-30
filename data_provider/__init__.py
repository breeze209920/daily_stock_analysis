# -*- coding: utf-8 -*-
"""
===================================
数据源策略层 - 包初始化
===================================

本包实现策略模式管理多个数据源，实现：
1. 统一的数据获取接口
2. 自动故障切换
3. 防封禁流控策略

数据源优先级（默认值，均可通过 *_PRIORITY 环境变量覆盖；数字越小越优先，
同优先级按初始化顺序排列）：
- WarehouseFetcher (Priority -10) - 本地数仓（已构建时绝对最高）
- TushareFetcher (Priority -1，动态) - 配置 TUSHARE_TOKEN 且 API 初始化成功时提升；
  否则回落默认 Priority 2
- EfinanceFetcher (Priority 0)
- TencentFetcher (Priority 0) - 腾讯行情
- AkshareFetcher (Priority 1) - akshare 库
- PytdxFetcher (Priority 2) - pytdx 库（通达信）
- FinnhubFetcher (Priority 2) - 美股/港股
- BaostockFetcher (Priority 3) - baostock 库
- AlphaVantageFetcher (Priority 3) - 美股/港股
- YfinanceFetcher (Priority 4) - yfinance 库
- LongbridgeFetcher (Priority 5) - 长桥 OpenAPI（美股/港股兜底）

提示：未配置的可选数据源不实例化；实际生效顺序以 DataFetcherManager
初始化日志"已初始化 N 个数据源（按优先级）"为准。
"""

from importlib import import_module

__all__ = [
    'BaseFetcher',
    'DataFetcherManager',
    'EfinanceFetcher',
    'TencentFetcher',
    'AkshareFetcher',
    'TushareFetcher',
    'PytdxFetcher',
    'BaostockFetcher',
    'YfinanceFetcher',
    'LongbridgeFetcher',
    'FinnhubFetcher',
    'AlphaVantageFetcher',
    'is_us_index_code',
    'is_us_stock_code',
    'is_hk_stock_code',
    'get_us_index_yf_symbol',
    'US_INDEX_MAPPING',
]

_LAZY_EXPORTS = {
    'BaseFetcher': ('.base', 'BaseFetcher'),
    'DataFetcherManager': ('.base', 'DataFetcherManager'),
    'EfinanceFetcher': ('.efinance_fetcher', 'EfinanceFetcher'),
    'TencentFetcher': ('.tencent_fetcher', 'TencentFetcher'),
    'AkshareFetcher': ('.akshare_fetcher', 'AkshareFetcher'),
    'TushareFetcher': ('.tushare_fetcher', 'TushareFetcher'),
    'PytdxFetcher': ('.pytdx_fetcher', 'PytdxFetcher'),
    'BaostockFetcher': ('.baostock_fetcher', 'BaostockFetcher'),
    'YfinanceFetcher': ('.yfinance_fetcher', 'YfinanceFetcher'),
    'LongbridgeFetcher': ('.longbridge_fetcher', 'LongbridgeFetcher'),
    'FinnhubFetcher': ('.finnhub_fetcher', 'FinnhubFetcher'),
    'AlphaVantageFetcher': ('.alphavantage_fetcher', 'AlphaVantageFetcher'),
    'is_us_index_code': ('.us_index_mapping', 'is_us_index_code'),
    'is_us_stock_code': ('.us_index_mapping', 'is_us_stock_code'),
    'is_hk_stock_code': ('.akshare_fetcher', 'is_hk_stock_code'),
    'get_us_index_yf_symbol': ('.us_index_mapping', 'get_us_index_yf_symbol'),
    'US_INDEX_MAPPING': ('.us_index_mapping', 'US_INDEX_MAPPING'),
}


def __getattr__(name: str):
    export = _LAZY_EXPORTS.get(name)
    if export is None:
        raise AttributeError(name)
    module_name, attribute = export
    value = getattr(import_module(module_name, package=__name__), attribute)
    globals()[name] = value
    return value
