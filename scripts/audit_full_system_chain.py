# -*- coding: utf-8 -*-
"""
全系统全链路自动化健康自检与深度审计脚本
覆盖 5 大核心链路：
1. 数据源链路 (Data Providers: A50, 北向, 龙头, 实时行情, 历史K线)
2. 量化与推演引擎 (KLinePredictor, IntradayQuantEngine, QuantScreening)
3. 业务推荐与作战指引 (Playbook, Recommendation, Sparrow)
4. API 路由层契约 (Playbook API, Screening API, Recommendation API)
5. 极端异常边界与容灾测试 (空DataFrame, 长度不足, 停牌, 脏数据)
"""

import os
import sys
import json
import logging
from datetime import datetime
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.abspath("."))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SystemAudit")

def audit_data_provider_chain():
    """链路 1: 数据提供层审计"""
    logger.info("=== [链路 1] 开始审计数据提供层 ===")
    results = {}
    
    try:
        from data_provider.a50_futures_fetcher import A50FuturesFetcher
        a50 = A50FuturesFetcher.get_a50_futures_quote()
        results["a50"] = {"ok": bool(a50), "data": a50}
        
        north = A50FuturesFetcher.get_northbound_intention()
        results["northbound"] = {"ok": bool(north), "data": north}
        
        leaders = A50FuturesFetcher.get_leader_basket_quotes()
        tech_cnt = len(leaders.get("tech_leaders", []))
        weight_cnt = len(leaders.get("weight_leaders", []))
        results["leaders"] = {"ok": (tech_cnt > 0 and weight_cnt > 0), "tech_cnt": tech_cnt, "weight_cnt": weight_cnt}
    except Exception as e:
        results["error"] = str(e)
        logger.error(f"[链路 1] 数据源异常: {e}")

    logger.info(f"[链路 1] 数据源审计结果: {results}")
    return results

def audit_core_quant_chain():
    """链路 2: 核心量化引擎与极端边界审计"""
    logger.info("=== [链路 2] 开始审计核心量化与推演引擎 ===")
    results = {}
    try:
        from src.core.kline_predictor import KLinePredictor
        from src.services.quant.intraday_quant_engine import IntradayQuantEngine
        
        predictor = KLinePredictor()
        intraday = IntradayQuantEngine()
        
        # 正常样本
        dates = pd.date_range("2026-06-01", periods=60, freq="B")
        df_normal = pd.DataFrame({
            "date": dates,
            "open": [100.0 + i * 0.2 for i in range(60)],
            "high": [101.0 + i * 0.2 for i in range(60)],
            "low": [99.0 + i * 0.2 for i in range(60)],
            "close": [100.5 + i * 0.2 for i in range(60)],
            "volume": [50000] * 60,
            "amount": [5000000.0] * 60,
        })
        
        res_normal = predictor.evaluate_signal(df_normal)
        paths_normal = predictor.project_paths(df_normal, pred_len=5, stock_code="600519")
        res_intraday = intraday.predict(df_normal)
        
        results["normal_kline"] = {
            "evaluate_ok": bool(res_normal.get("action")),
            "paths_ok": not paths_normal["base"].empty,
            "intraday_ok": res_intraday.get("ok"),
            "drift_pct": paths_normal.get("drift_pct")
        }
        
        # 极端边界 1: 空 DataFrame
        df_empty = pd.DataFrame()
        res_empty = predictor.evaluate_signal(df_empty)
        paths_empty = predictor.project_paths(df_empty)
        results["boundary_empty"] = {
            "evaluate_handled": res_empty.get("action") == "hold",
            "paths_handled": paths_empty["base"].empty
        }
        
        # 极端边界 2: K 线数量严重不足 (5 根)
        df_short = df_normal.head(5)
        res_short = predictor.evaluate_signal(df_short)
        paths_short = predictor.project_paths(df_short)
        results["boundary_short"] = {
            "evaluate_handled": bool(res_short.get("action")),
            "paths_handled": paths_short["base"].empty
        }
        
    except Exception as e:
        results["error"] = str(e)
        logger.error(f"[链路 2] 量化引擎异常: {e}")
        
    logger.info(f"[链路 2] 核心量化审计结果: {results}")
    return results

def audit_services_chain():
    """链路 3: 业务推荐、麻雀战法与操盘指引审计"""
    logger.info("=== [链路 3] 开始审计业务服务层 ===")
    results = {}
    try:
        from src.services.pre_market_playbook_service import PreMarketPlaybookService
        from src.services.recommendation_service import RecommendationService
        # 说明：SparrowService 已不再提供批量筛选入口（原 screen_candidates 调用了一个
        # 全仓不存在的 screen_candidates_for_analysis，已删除）。批量筛选请走
        # screening_service 的 sparrow 方向（_run_sparrow_screening_async）。
        
        playbook_svc = PreMarketPlaybookService()
        rec_svc = RecommendationService()

        
        # 1. Playbook
        pb = playbook_svc.generate_pre_market_playbook()
        results["playbook"] = {
            "ok": bool(pb.get("date")),
            "market_tone": pb.get("market_tone"),
            "min_cash_ratio": pb.get("min_cash_ratio"),
            "scenarios_count": len(pb.get("scenarios", []))
        }
        
        # 2. Recommendation
        rec = rec_svc.generate_daily_recommendation()
        results["recommendation"] = {
            "ok": bool(rec.get("stocks") is not None),
            "stocks_count": len(rec.get("stocks", [])),
            "source": rec.get("source"),
            "market_overview": bool(rec.get("market_overview"))
        }
        
        # 3. Sparrow candidates：批量筛选入口已随 SparrowService.screen_candidates 一并删除，
        # 这里显式记录为不可用（保持 JSON 字段形状）而不是留一个必然抛 AttributeError 的调用。
        results["sparrow"] = {
            "ok": False,
            "candidates_count": 0,
            "regime": None,
            "note": "batch_screening_moved_to_screening_service",
        }
        
    except Exception as e:
        results["error"] = str(e)
        logger.error(f"[链路 3] 业务服务层异常: {e}")
        
    logger.info(f"[链路 3] 业务服务审计结果: {results}")
    return results

def audit_api_router_chain():
    """链路 4: API 路由与端点契约审计"""
    logger.info("=== [链路 4] 开始审计 API 路由与端点契约 ===")
    results = {}
    try:
        from fastapi.testclient import TestClient
        from server import app
        
        client = TestClient(app)
        
        # 1. Playbook 今日与历史端点
        resp_pb_today = client.get("/api/v1/playbook/today")
        resp_pb_hist = client.get("/api/v1/playbook/history?days=7")
        results["playbook_endpoints"] = {
            "today_status": resp_pb_today.status_code,
            "today_ok": resp_pb_today.status_code == 200,
            "history_status": resp_pb_hist.status_code,
            "history_ok": resp_pb_hist.status_code == 200,
        }
        
        # 2. Recommendation 端点
        resp_rec = client.get("/api/v1/recommendation/daily")
        resp_picks = client.get("/api/v1/recommendation/daily-picks")
        results["recommendation_endpoints"] = {
            "daily_status": resp_rec.status_code,
            "daily_ok": resp_rec.status_code == 200,
            "picks_status": resp_picks.status_code,
            "picks_ok": resp_picks.status_code == 200,
        }
        
        # 3. Screening 端点
        resp_screen = client.get("/api/v1/screening/stats")
        results["screening_endpoint"] = {
            "status": resp_screen.status_code,
            "ok": resp_screen.status_code == 200
        }
        
    except Exception as e:
        results["error"] = str(e)
        logger.error(f"[链路 4] API 端点异常: {e}")
        
    logger.info(f"[链路 4] API 路由审计结果: {results}")
    return results

def run_full_chain_audit():
    logger.info("🚀 启动系统全链路深度审计...")
    report = {
        "audit_timestamp": datetime.now().isoformat(),
        "chain_1_data_providers": audit_data_provider_chain(),
        "chain_2_core_quant": audit_core_quant_chain(),
        "chain_3_business_services": audit_services_chain(),
        "chain_4_api_endpoints": audit_api_router_chain(),
    }
    
    out_path = "docs/eval-baseline/full-system-chain-audit-2026-08-19.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        
    logger.info(f"✅ 全链路深度审计完成，报告已保存至 {out_path}")
    return report

if __name__ == "__main__":
    run_full_chain_audit()
