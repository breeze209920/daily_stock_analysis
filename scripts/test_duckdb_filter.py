import time
from datetime import timedelta

import duckdb


def test_prefilter():
    t0 = time.time()
    con = duckdb.connect("data/warehouse.duckdb")
    latest_date = con.execute("SELECT MAX(trade_date) FROM daily_bars").fetchone()[0]
    start_date = latest_date - timedelta(days=90)
    
    query = f"""
    WITH ranked AS (
        SELECT *,
               ROW_NUMBER() OVER (PARTITION BY code ORDER BY trade_date DESC) as rn,
               MIN(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as trough20,
               MAX(close) OVER (PARTITION BY code ORDER BY trade_date DESC ROWS BETWEEN CURRENT ROW AND 19 FOLLOWING) as peak20
        FROM daily_bars
        WHERE trade_date >= '{start_date}'
    ),
    latest AS (
        SELECT * FROM ranked WHERE rn = 1
    ),
    prev_5 AS (
        SELECT code, close as close_prev5 FROM ranked WHERE rn = 6
    ),
    stats AS (
        SELECT l.code, l.close, l.ma5, l.ma10, l.ma20, l.volume_ratio,
               (l.close - p.close_prev5) / p.close_prev5 * 100 AS momentum5,
               (l.peak20 - l.trough20) / l.peak20 * 100 AS max_drawdown_20
        FROM latest l
        LEFT JOIN prev_5 p ON l.code = p.code
        WHERE p.close_prev5 IS NOT NULL
    )
    SELECT * FROM stats
    WHERE 
       (momentum5 >= 12 AND volume_ratio >= 1.5)  -- Yaogu relaxed threshold
       OR
       (ma5 > ma10 AND ma10 > ma20 AND max_drawdown_20 <= 15) -- Steady relaxed threshold
    """
    df_filtered = con.execute(query).df()
    print(f"Filtered down to {len(df_filtered)} stocks in {time.time() - t0:.2f}s")
    con.close()

if __name__ == "__main__":
    test_prefilter()
