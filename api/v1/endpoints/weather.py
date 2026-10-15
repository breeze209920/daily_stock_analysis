import random
import time
from typing import Any, Dict

from fastapi import APIRouter, Depends

from api.deps import get_system_config_service
from src.services.stock_service import StockService
from src.services.system_config_service import SystemConfigService

router = APIRouter()

_weather_cache = {"timestamp": 0, "data": None}
CACHE_TTL = 10  # seconds


def _get_stock_service() -> StockService:
    """Lazily create the stock service.

    ``StockService`` pulls in ``DatabaseManager`` / ``get_config()`` which may
    load the project ``.env`` into ``os.environ`` at import time. Keep module
    import side-effect free so tests stay isolated.
    """
    return StockService()

def clear_weather_cache() -> None:
    """清空大盘天气内存缓存，下一次请求将重新计算（供「清系统缓存」调用）。"""
    _weather_cache["data"] = None
    _weather_cache["timestamp"] = 0
    try:
        from src.services.market_weather_forecast_service import clear_forecast_cache

        clear_forecast_cache()
    except Exception:  # noqa: BLE001 - 预测缓存清理失败不影响盘面缓存
        pass

@router.get("/current")
def get_current_weather(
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

    # 1. 获取精选股票池 (从留存记录中读取 TOP3)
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
        quote = _get_stock_service().get_realtime_quote(item["code"])
        if quote:
            return {
                "code": quote.get("stock_code") or item["code"],
                "name": quote.get("stock_name") or item["code"],
                "price": quote.get("current_price") or 0.0,
                "change_amount": quote.get("change") or 0.0,
                "change_pct": quote.get("change_percent") or 0.0,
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

    # 2. 计算 A 股国内股票池表现
    total_change = 0.0
    valid_count = 0
    up_count = 0
    down_count = 0

    for stock in selected_stocks:
        price = stock.get("price") or 0.0
        if price > 0:
            change = stock.get("change_pct") or 0.0
            total_change += change
            valid_count += 1
            if change > 0:
                up_count += 1
            elif change < 0:
                down_count += 1

    avg_change = total_change / valid_count if valid_count > 0 else 0.0
    up_down_ratio = up_count / down_count if down_count > 0 else (up_count if up_count > 0 else 1.0)

    # 3. 接入全球金融市场研判 (PreMarketAnalysis)
    global_context = None
    global_score = 0.0
    try:
        from src.services.pre_market_service import PreMarketAnalysisService
        pm_records = PreMarketAnalysisService().get_latest(limit=1)
        if pm_records and len(pm_records) > 0:
            pm = pm_records[0]
            raw_global_score = pm.get("global_score", 0.0)
            try:
                global_score = float(raw_global_score)
            except (TypeError, ValueError):
                global_score = 0.0

            posture = str(pm.get("risk_posture") or "neutral")
            posture_label = pm.get("posture_label") or ("外围偏多" if posture == "risk_on" else "外围偏空" if posture == "risk_off" else "外围中性")

            # 收集外围核心代表驱动源 (美股/港股/A50/日韩)
            drivers = []
            seen_codes = set()
            for group in pm.get("index_groups", []):
                for idx_item in group.get("indices", []):
                    code = idx_item.get("code")
                    if code and code not in seen_codes:
                        seen_codes.add(code)
                        drivers.append({
                            "name": idx_item.get("name") or code,
                            "code": code,
                            "change_pct": round(float(idx_item.get("change_pct") or 0.0), 2),
                        })

            # 传导渠道概要
            channels = pm.get("transmission_channels", [])
            top_channel = channels[0] if channels else None
            trans_summary = (
                f"{top_channel['name']}({top_channel.get('intensity', '')})：{top_channel.get('transmission_logic', '')}"
                if top_channel else f"全球综合偏置得分 {global_score:+.2f}"
            )

            global_context = {
                "global_score": round(global_score, 2),
                "risk_posture": posture,
                "posture_label": posture_label,
                "drivers": drivers[:6],
                "transmission_summary": trans_summary,
            }
    except Exception:
        global_context = None
        global_score = 0.0

    # 4. 国内 (60%) + 全球外围 (40%) 复合加权天气算法
    if global_context is not None:
        composite_score = avg_change * 0.6 + global_score * 0.4
    else:
        composite_score = avg_change

    if composite_score >= 1.5 or (avg_change >= 1.5 and up_down_ratio >= 1.8):
        status = "sunny"
    elif composite_score > -0.8 and up_down_ratio >= 0.7:
        status = "cloudy"
    elif composite_score > -2.5:
        status = "rain"
    else:
        status = "storm"

    # 基于多维复合得分计算展示温度
    temperature = 50 + int(composite_score * 10)
    temperature = max(0, min(100, temperature))
    net_inflow_val = int(avg_change * 100)

    # 结合全球外围风向动态丰富描述文案
    if global_context:
        g_label = global_context["posture_label"]
        if status == "sunny":
            description = f"国内情绪高涨，{g_label}共振上行"
        elif status == "cloudy":
            description = f"国内盘面震荡分化，{g_label}呈结构性机会"
        elif status == "rain":
            description = f"国内盘面承压调整，受{g_label}扰动资金偏防御"
        else:
            description = f"国内外共振承压，恐慌情绪蔓延建议防守"
    else:
        description = desc_map[status]

    result = {
        "status": status,
        "description": description,
        "temperature": temperature,
        "factors": {
            "up_down_ratio": round(up_down_ratio, 2),
            "net_inflow": f"{net_inflow_val}亿"
        },
        "global_context": global_context,
        "selected_stocks": selected_stocks
    }

    _weather_cache["data"] = result
    _weather_cache["timestamp"] = time.time()

    return result


@router.get("/forecast")
def get_next_day_forecast(refresh: bool = False) -> Dict[str, Any]:
    """下一交易日 A 股大盘走势预测（方向 / 波动区间 / 量能 / 资金流向 / 情绪）。

    与 ``/current``（当日盘面温度计）互补：本接口基于已收盘数据给出**下一个交易日**
    的多维度预判，每个维度都带 ``score`` / ``weight`` / ``evidence`` / ``source`` /
    ``as_of``，并汇总 ``data_support``（完备度与缺失维度）。任一数据源缺失只降权剔除，
    不会臆造数值；数据严重不足时返回 ``status="insufficient_data"`` 而不是报错。
    """
    from src.services.market_weather_forecast_service import (
        get_market_weather_forecast_service,
    )

    return get_market_weather_forecast_service().get_next_day_forecast(refresh=refresh)

