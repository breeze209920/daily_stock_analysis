from fastapi import APIRouter
from typing import Dict, Any
import random

router = APIRouter()

@router.get("/current")
async def get_current_weather() -> Dict[str, Any]:
    # Mocking real market weather logic
    statuses = ["sunny", "cloudy", "rain", "storm"]
    status = random.choice(statuses)
    
    desc_map = {
        "sunny": "市场情绪高涨，百股涨停",
        "cloudy": "市场震荡分化，资金观望",
        "rain": "市场普跌，资金流出显著",
        "storm": "恐慌情绪蔓延，泥沙俱下"
    }
    
    return {
        "status": status,
        "description": desc_map[status],
        "temperature": random.randint(20, 95),
        "factors": {
            "up_down_ratio": round(random.uniform(0.5, 3.5), 2),
            "net_inflow": f"{random.randint(-200, 200)}亿"
        }
    }
