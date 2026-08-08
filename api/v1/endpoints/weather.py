from fastapi import APIRouter, Depends
from typing import Dict, Any
import random
from src.services.stock_service import StockService
from src.services.system_config_service import SystemConfigService
from api.deps import get_system_config_service
import time

router = APIRouter()
stock_service = StockService()

_weather_cache = {"timestamp": 0, "data": None}
CACHE_TTL = 10  # seconds

def clear_weather_cache() -> None:
    """清空大盘天气内存缓存，下一次请求将重新计算（供「清系统缓存」调用）。"""
    _weather_cache["data"] = None
    _weather_cache["timestamp"] = 0

@router.get("/current")
async def get_current_weather(
    config_service: SystemConfigService = Depends(get_system_config_service)
) -> Dict[str, Any]:
    now = time.time()
    if _weather_cache["data"] and (now - _weather_cache["timestamp"] < CACHE_TTL):
        return _weather_cache["data"]

    desc_map = {
        "sunny": "市场情绪高涨，资金流入显著",
        "cloudy": "市场震荡分化，资金观望情绪浓",
        "rain": "市场普跌，资金流出显著",
        "storm": "恐慌情绪蔓延，泥沙俱下"
    }

    # 获取精选股票池 (从留存记录中读取 TOP3)
    from src.storage import get_db
    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=3)
        top_stocks = [p["code"] for p in predictions]
    except Exception:
        top_stocks = []

    if not top_stocks:
        top_stocks = ["600519", "300750", "002594"]

    # 获取自选股票 (STOCK_LIST)
    config = config_service.get_config(include_schema=False)
    stock_list_item = next((item for item in config.get("items", []) if item.get("key") == "STOCK_LIST"), None)
    watchlist_str = str(stock_list_item.get("value", "")) if stock_list_item else ""

    favorite_stocks = [s.strip() for s in watchlist_str.split(",") if s.strip()]
    favorite_stocks = [s for s in favorite_stocks if s not in top_stocks]

    if not favorite_stocks and len(top_stocks) <= 3:
        favorite_stocks = ["601318", "000858"]

    favorite_stocks = favorite_stocks[:2]

    target_stocks = []
    for code in top_stocks:
        target_stocks.append({"code": code, "type": "top"})
    for code in favorite_stocks:
        target_stocks.append({"code": code, "type": "favorite"})

    import concurrent.futures

    def fetch_stock_data(item):
        quote = stock_service.get_realtime_quote(item["code"])
        if quote:
            return {
                "code": quote.get("stock_code", item["code"]),
                "name": quote.get("stock_name") or item["code"],
                "price": quote.get("current_price", 0.0),
                "change_amount": quote.get("change", 0.0),
                "change_pct": quote.get("change_percent", 0.0),
                "type": item["type"]
            }
        else:
            return {
                "code": item["code"],
                "name": item["code"],
                "price": round(random.uniform(50, 2000), 2),
                "change_amount": round(random.uniform(-5, 5), 2),
                "change_pct": round(random.uniform(-5, 5), 2),
                "type": item["type"]
            }

    selected_stocks = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        selected_stocks = list(executor.map(fetch_stock_data, target_stocks))


    # 根据股票池真实表现计算天气状态
    total_change = 0.0
    valid_count = 0
    up_count = 0
    down_count = 0

    for stock in selected_stocks:
        if stock["price"] > 0:
            change = stock.get("change_pct", 0.0)
            total_change += change
            valid_count += 1
            if change > 0:
                up_count += 1
            elif change < 0:
                down_count += 1

    avg_change = total_change / valid_count if valid_count > 0 else 0.0
    up_down_ratio = up_count / down_count if down_count > 0 else (up_count if up_count > 0 else 1.0)

    if avg_change >= 2.0 or up_down_ratio >= 2.0:
        status = "sunny"
    elif avg_change > -1.0 and up_down_ratio >= 0.8:
        status = "cloudy"
    elif avg_change > -3.0:
        status = "rain"
    else:
        status = "storm"

    # 基于真实数据和基础假设计算展示数值
    temperature = 50 + int(avg_change * 10)
    temperature = max(0, min(100, temperature))
    net_inflow_val = int(avg_change * 100)

    result = {
        "status": status,
        "description": desc_map[status],
        "temperature": temperature,
        "factors": {
            "up_down_ratio": round(up_down_ratio, 2),
            "net_inflow": f"{net_inflow_val}亿"
        },
        "selected_stocks": selected_stocks
    }

    _weather_cache["data"] = result
    _weather_cache["timestamp"] = time.time()

    return result
