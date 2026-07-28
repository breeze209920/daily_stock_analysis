import os
import re

files = [
    "data_provider/akshare_fetcher.py",
    "data_provider/alphavantage_fetcher.py",
    "data_provider/efinance_fetcher.py",
    "data_provider/finnhub_fetcher.py",
    "data_provider/longbridge_fetcher.py",
    "data_provider/pytdx_fetcher.py",
    "data_provider/tickflow_fetcher.py",
    "data_provider/tushare_fetcher.py",
    "data_provider/yfinance_fetcher.py",
]

for file in files:
    with open(file, 'r') as f:
        content = f.read()

    # match: def get_realtime_quote(self, stock_code: str...) -> ...:
    # replace by adding `force_refresh: bool = False, **kwargs`
    content = re.sub(
        r'def get_realtime_quote\(self,\s*stock_code:\s*str(?:,\s*source:\s*str\s*=\s*"em")?\)([\s\S]*?):',
        lambda m: m.group(0).replace(')', ', force_refresh: bool = False, **kwargs)'),
        content
    )
    with open(file, 'w') as f:
        f.write(content)

