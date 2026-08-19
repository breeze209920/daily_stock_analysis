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
