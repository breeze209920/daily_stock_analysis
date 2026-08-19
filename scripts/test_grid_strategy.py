import json
import logging

import numpy as np
import pandas as pd

from src.services.grid_strategy import GridStrategyService

logging.basicConfig(level=logging.INFO)

def main():
    print("初始化 GridStrategyService 测试...\n")
    service = GridStrategyService()
    
    # 模拟过去 30 天的价格数据
    dates = pd.date_range("2024-01-01", periods=30)
    # 生成一个波动率比较大的随机数据
    np.random.seed(42)
    closes = 100 + np.random.randn(30).cumsum() * 2
    highs = closes + np.random.rand(30) * 3
    lows = closes - np.random.rand(30) * 3
    
    df = pd.DataFrame({
        "date": dates,
        "close": closes,
        "high": highs,
        "low": lows
    })
    
    current_price = df['close'].iloc[-1]
    
    print(f"当前模拟股价: {current_price:.2f}\n")
    
    print("--- 1. 网格策略测试 ---")
    grid_plan = service.generate_grid_strategy("600519", df, current_price, total_investment=100000)
    print(json.dumps(grid_plan, indent=2, ensure_ascii=False))
    print("\n")
    
    print("--- 2. 解套建议测试 (深套场景) ---")
    # 假设成本价 120 (套了近 15%)
    cost_price = 120.0
    holding_shares = 2000
    unwinding_plan = service.generate_unwinding_advice("600519", df, cost_price, current_price, holding_shares)
    print(json.dumps(unwinding_plan, indent=2, ensure_ascii=False))
    print("\n")

if __name__ == "__main__":
    main()
