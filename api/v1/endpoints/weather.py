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

@router.get("/current")
async def get_current_weather(
    config_service: SystemConfigService = Depends(get_system_config_service)
) -> Dict[str, Any]:
    now = time.time()
    if _weather_cache["data"] and (now - _weather_cache["timestamp"] < CACHE_TTL):
        return _weather_cache["data"]

    # Mocking real market weather logic
    statuses = ["sunny", "cloudy", "rain", "storm"]
    status = random.choice(statuses)
    
    desc_map = {
        "sunny": "市场情绪高涨，百股涨停",
        "cloudy": "市场震荡分化，资金观望",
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
        
    selected_stocks = []
    for item in target_stocks:
        quote = stock_service.get_realtime_quote(item["code"])
        
        # 组装返回给前端的数据结构
        if quote:
            selected_stocks.append({
                "code": quote.get("stock_code", item["code"]),
                "name": quote.get("stock_name") or item["code"],
                "price": quote.get("current_price", 0.0),
                "change_amount": quote.get("change", 0.0),
                "change_pct": quote.get("change_percent", 0.0),
                "type": item["type"]
            })
        else:
            # 获取不到真实数据时的默认mock
            selected_stocks.append({
                "code": item["code"],
                "name": item["code"],
                "price": round(random.uniform(50, 2000), 2),
                "change_amount": round(random.uniform(-5, 5), 2),
                "change_pct": round(random.uniform(-5, 5), 2),
                "type": item["type"]
            })
    
    result = {
        "status": status,
        "description": desc_map[status],
        "temperature": random.randint(20, 95),
        "factors": {
            "up_down_ratio": round(random.uniform(0.5, 3.5), 2),
            "net_inflow": f"{random.randint(-200, 200)}亿"
        },
        "selected_stocks": selected_stocks
    }
    
    _weather_cache["data"] = result
    _weather_cache["timestamp"] = time.time()
    
    return result
