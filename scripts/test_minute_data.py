"""分钟数据获取冒烟脚本（可直接以 python scripts/test_minute_data.py 运行）。"""
import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from data_provider.base import DataFetcherManager


def test_minute_data():
    dm = DataFetcherManager()
    df, name = dm.get_minute_data('600519', days=1, interval='1m')
    print(f'Provider: {name}')
    if df is not None:
        print(f'Rows: {len(df)}')
        print(df.tail(3))
    else:
        print('No data returned.')

if __name__ == '__main__':
    test_minute_data()
