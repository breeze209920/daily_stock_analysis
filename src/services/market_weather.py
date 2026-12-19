# -*- coding: utf-8 -*-
"""大盘天气计算公共服务（唯一实现）。

背景（架构重构 2026-12-19）：
    ``_compute_market_weather`` / ``clear_weather_cache`` 原定义在
    ``api/v1/endpoints/weather.py``，但 ``nodes/web/websocket.py`` 与
    ``services/system_cache_service.py`` 跨层反向引用——接口层的私有函数事实成了
    公共服务，构成分层倒置。本模块把这些**纯计算逻辑**（仅依赖 services / storage /
    data_provider，无 api、无 FastAPI 依赖）作为唯一实现下沉；weather.py 保留别名转发，
    websocket / system_cache_service 直接依赖本模块。

职责：
    - ``compute_market_weather``：市场级大盘天气（不含用户输入），公共池存的那一份。
    - ``clear_weather_cache``：清天气/预报缓存池快照（清系统缓存时调用）。
    - ``fetch_quotes`` / ``compute_selected_stocks`` 等：行情抓取与展示条构造，供
      weather.py 的 endpoint 复用（endpoint 仍负责响应包装与 Depends 注入）。

依赖方向：
    仅依赖 src.services.* / src.storage / stdlib，不 import api/，因此无循环依赖。
    计算逻辑与原实现逐字一致，行为零偏差。
"""
from __future__ import annotations

import concurrent.futures
import logging
import random
from typing import Any, Callable, Dict, List

logger = logging.getLogger(__name__)


def _get_stock_service():
    """延迟创建 StockService：避免模块 import 时加载 .env（保持测试隔离）。"""
    from src.services.stock_service import StockService

    return StockService()


def clear_weather_cache() -> None:
    """清「大盘天气 / 次日预报」的缓存池快照（供「清系统缓存」调用）。

    公共池化之后语义：删掉池内快照，下一次读会重算并写回池子 —— 用户点刷新 =
    把最新结果写进全站共用的那一份，而不是让每个人重算。
    """
    try:
        from src.services import weather_pool

        weather_pool.invalidate(*weather_pool.DEFAULT_KEYS)
    except Exception:  # noqa: BLE001 - 清池失败不影响其余缓存清理
        pass
    try:
        from src.services.market_weather_forecast_service import clear_forecast_cache

        clear_forecast_cache()
    except Exception:  # noqa: BLE001 - 预测缓存清理失败不影响盘面缓存
        pass


def compute_market_weather() -> Dict[str, Any]:
    """**市场级**大盘天气（不含任何用户输入）——公共池里存的就是这一份。

    只留共享输入（留存台账里的 TOP 票 + 全球外围研判）；自选那部分只在
    ``selected_stocks`` 里作为展示返回（见 ``compute_selected_stocks``）。
    """
    desc_map = {
        "sunny": "市场情绪高涨，资金流入显著",
        "cloudy": "市场震荡分化，资金观望情绪浓",
        "rain": "市场普跌，资金流出显著",
        "storm": "恐慌情绪蔓延，泥沙俱下",
    }

    # 1. 获取精选股票池 (从留存记录中读取 TOP3)
    from src.storage import get_db

    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=3)
        top_stocks = [p["code"] for p in predictions]
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug("追踪预测 Top3 获取失败（按空列表处理）: %s", exc)
        top_stocks = []

    if not top_stocks:
        top_stocks = ["600519", "300750", "002594"]

    target_stocks = [{"code": code, "type": "top"} for code in top_stocks]
    selected_stocks = fetch_quotes(target_stocks)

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
            posture_label = pm.get("posture_label") or (
                "外围偏多" if posture == "risk_on" else "外围偏空" if posture == "risk_off" else "外围中性"
            )

            # 收集外围核心代表驱动源 (美股/港股/A50/日韩)
            drivers = []
            seen_codes = set()
            for group in pm.get("index_groups", []):
                for idx_item in group.get("indices", []):
                    code = idx_item.get("code")
                    if code and code not in seen_codes:
                        seen_codes.add(code)
                        drivers.append(
                            {
                                "name": idx_item.get("name") or code,
                                "code": code,
                                "change_pct": round(float(idx_item.get("change_pct") or 0.0), 2),
                            }
                        )

            # 传导渠道概要
            channels = pm.get("transmission_channels", [])
            top_channel = channels[0] if channels else None
            trans_summary = (
                f"{top_channel['name']}({top_channel.get('intensity', '')})：{top_channel.get('transmission_logic', '')}"
                if top_channel
                else f"全球综合偏置得分 {global_score:+.2f}"
            )

            global_context = {
                "global_score": round(global_score, 2),
                "risk_posture": posture,
                "posture_label": posture_label,
                "drivers": drivers[:6],
                "transmission_summary": trans_summary,
            }
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug("全球市场上下文构建失败（按 None 处理）: %s", exc)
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
            description = "国内外共振承压，恐慌情绪蔓延建议防守"
    else:
        description = desc_map[status]

    return {
        "status": status,
        "description": description,
        "temperature": temperature,
        "factors": {
            "up_down_ratio": round(up_down_ratio, 2),
            "net_inflow": f"{net_inflow_val}亿",
        },
        "global_context": global_context,
    }


def fetch_quotes(targets: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """并发取行情；单只取不到就用占位数值（保持旧展示行为）。"""

    def fetch_stock_data(item: Dict[str, str]) -> Dict[str, Any]:
        quote = _get_stock_service().get_realtime_quote(item["code"])
        if quote:
            return {
                "code": quote.get("stock_code") or item["code"],
                "name": quote.get("stock_name") or item["code"],
                "price": quote.get("current_price") or 0.0,
                "change_amount": quote.get("change") or 0.0,
                "change_pct": quote.get("change_percent") or 0.0,
                "type": item["type"],
            }
        return {
            "code": item["code"],
            "name": item["code"],
            "price": round(random.uniform(50, 2000), 2),
            "change_amount": round(random.uniform(-5, 5), 2),
            "change_pct": round(random.uniform(-5, 5), 2),
            "type": item["type"],
        }

    if not targets:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(5, len(targets)))) as executor:
        return list(executor.map(fetch_stock_data, targets))


def tracked_top_codes(limit: int = 3) -> List[str]:
    """留存台账里的 TOP 票（共享数据，不是某个用户的自选）。"""
    from src.storage import get_db

    try:
        db = get_db()
        predictions = db.get_tracked_predictions(limit=limit)
        return [p["code"] for p in predictions if p.get("code")]
    except Exception:  # noqa: BLE001 - 台账读不到就用默认样本
        return []


def compute_selected_stocks(config_service) -> List[Dict[str, Any]]:
    """每用户的展示条：留存台账 TOP3 + 该用户自选（**不写进公共池**）。"""
    top_stocks = tracked_top_codes(limit=3) or ["600519", "300750", "002594"]

    config = config_service.get_config(include_schema=False)
    stock_list_item = next((item for item in config.get("items", []) if item.get("key") == "STOCK_LIST"), None)
    watchlist_str = str(stock_list_item.get("value", "")) if stock_list_item else ""
    favorite_stocks = [s.strip() for s in watchlist_str.split(",") if s.strip()]
    favorite_stocks = [s for s in favorite_stocks if s not in top_stocks]
    if not favorite_stocks and len(top_stocks) <= 3:
        favorite_stocks = ["601318", "000858"]
    favorite_stocks = favorite_stocks[:2]

    targets = [{"code": code, "type": "top"} for code in top_stocks]
    targets += [{"code": code, "type": "favorite"} for code in favorite_stocks]
    return fetch_quotes(targets)
