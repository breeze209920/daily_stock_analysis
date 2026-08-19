import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.quant.quant_data_engine import QuantDataEngine  # noqa: E402


def test_vectorize():
    # Create fake data for 2 stocks
    dates = pd.date_range("2023-01-01", periods=100)
    
    data = []
    for code in ["000001", "000002"]:
        close = np.linspace(10, 20, 100) + np.random.normal(0, 0.5, 100)
        high = close + 0.5
        low = close - 0.5
        vol = np.random.randint(1000, 5000, 100)
        df = pd.DataFrame({
            "code": code,
            "date": dates,
            "open": close,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol
        })
        data.append(df)
        
    df_multi = pd.concat(data)
    
    engine = QuantDataEngine({})
    
    print("Start single evaluation:")
    t0 = time.time()
    for code, group in df_multi.groupby("code"):
        engine.evaluate_stock(code, "Test", group.copy())
    print(f"Single took {time.time() - t0:.4f}s")
    
if __name__ == "__main__":
    test_vectorize()
