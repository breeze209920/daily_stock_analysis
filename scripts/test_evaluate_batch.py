import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.quant.quant_data_engine import QuantDataEngine  # noqa: E402


def create_fake_data(num_stocks=200, days=130):
    dates = pd.date_range("2023-01-01", periods=days)
    data = []
    for i in range(num_stocks):
        code = f"{i:06d}"
        close = np.linspace(10, 20, days) + np.random.normal(0, 0.5, days)
        high = close + 0.5
        low = close - 0.5
        vol = np.random.randint(1000, 5000, days)
        df = pd.DataFrame({
            "code": code,
            "name": f"Stock_{code}",
            "date": dates,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol
        })
        data.append(df)
    return pd.concat(data, ignore_index=True)

if __name__ == "__main__":
    df_multi = create_fake_data(50, 130)
    engine = QuantDataEngine({})
    
    t0 = time.time()
    results = []
    for code, group in df_multi.groupby("code"):
        name = group["name"].iloc[0]
        res = engine.evaluate_stock(code, name, group.copy())
        results.append(res)
    print(f"Original single evaluation (50 stocks): {time.time() - t0:.4f}s")
