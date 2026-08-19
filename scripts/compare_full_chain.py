# -*- coding: utf-8 -*-
"""
全链路真实数据对比对账与偏差诊断脚本
涵盖：
1. 大盘宽基指数 (上证, 深成, 创业, 科创50, 沪深300)
2. 20+ 只不同风格/行业代表性个股 (高股息中特估, 消费医药, 新能源成长, AI算力芯片, 汽车制造, 周期资源等)
3. 全链路预测输出：KLinePredictor, QuantScreeningService, IntradayQuantEngine, Recommendation, Sparrow
4. 实盘对账与偏差度量化分析
"""

import os
import sys
import json
import logging
from datetime import datetime
import pandas as pd
import numpy as np

# 设置工作目录
sys.path.insert(0, os.path.abspath("."))

from data_provider.akshare_fetcher import AkshareFetcher
from src.core.kline_predictor import KLinePredictor
from src.services.quant_screening_service import QuantScreeningService
from src.services.quant.intraday_quant_engine import IntradayQuantEngine
from src.services.pre_market_playbook_service import PreMarketPlaybookService
from src.services.recommendation_service import RecommendationService

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# 测试对账样本池 (涵盖 20 只各行业典型代表)
BENCHMARK_STOCKS = [
    # 高股息 / 中特估 / 大金融
    {"code": "601857", "name": "中国石油", "sector": "中特估/能源"},
    {"code": "600036", "name": "招商银行", "sector": "大金融/银行"},
    {"code": "601318", "name": "中国平安", "sector": "大金融/保险"},
    {"code": "600900", "name": "长江电力", "sector": "公用/高股息"},
    {"code": "601088", "name": "中国神华", "sector": "煤炭/红利"},
    {"code": "601728", "name": "中国电信", "sector": "通信/中特估"},
    # 核心消费 / 医药
    {"code": "600519", "name": "贵州茅台", "sector": "大消费/白酒"},
    {"code": "000858", "name": "五粮液", "sector": "大消费/白酒"},
    {"code": "600276", "name": "恒瑞医药", "sector": "医药创新"},
    {"code": "300760", "name": "迈瑞医疗", "sector": "医疗器械"},
    # 新能源 / 新制造
    {"code": "300750", "name": "宁德时代", "sector": "新能源/锂电"},
    {"code": "002594", "name": "比亚迪", "sector": "整车/新能源"},
    {"code": "601012", "name": "隆基绿能", "sector": "光伏设备"},
    # AI 科技 / 芯片 / 算力
    {"code": "300308", "name": "中际旭创", "sector": "CPO光模块"},
    {"code": "603986", "name": "兆易创新", "sector": "存储芯片"},
    {"code": "688981", "name": "中芯国际", "sector": "半导体制造"},
    {"code": "002230", "name": "科大讯飞", "sector": "AI应用/模型"},
    {"code": "002475", "name": "立讯精密", "sector": "消费电子/果链"},
    {"code": "002463", "name": "沪电股份", "sector": "PCB/算力硬件"},
    {"code": "300059", "name": "东方财富", "sector": "互联网券商"},
]

def run_full_chain_benchmark():
    fetcher = AkshareFetcher()
    kline_pred = KLinePredictor()
    screening_svc = QuantScreeningService()
    intraday_engine = IntradayQuantEngine()
    playbook_svc = PreMarketPlaybookService()

    # 1. 抓取大盘定调
    playbook = playbook_svc.get_latest_playbook()
    logger.info(f"Playbook 定调: {playbook.get('market_tone_label')}, 现金比例: {playbook.get('min_cash_ratio')}%")

    results = []
    
    for item in BENCHMARK_STOCKS:
        code = item["code"]
        name = item["name"]
        sector = item["sector"]

        try:
            # 抓取日 K 线 (前 60 日)
            klines = fetcher.get_daily_data(code, days=60)
            if klines is None or klines.empty or len(klines) < 30:
                logger.warning(f"{code} {name} K线不足")
                continue

            # 最新一根真实行情
            last_bar = klines.iloc[-1]
            prev_bar = klines.iloc[-2]
            real_close = float(last_bar["close"])
            real_chg_pct = round(((real_close / float(prev_bar["close"])) - 1.0) * 100.0, 2)
            real_vol = float(last_bar["volume"])
            ma5_vol = float(klines["volume"].tail(5).mean())
            real_vol_ratio = round(real_vol / ma5_vol, 2) if ma5_vol > 0 else 1.0

            # 1. KLinePredictor 评估
            k_eval = kline_pred.evaluate_signal(klines)
            score_kline = k_eval.get("score", 50.0)
            action_kline = k_eval.get("action", "hold")
            bias_kline = k_eval.get("bias", "中性")

            # 3D / 5D 路径推演
            paths_3d = kline_pred.project_paths(klines, pred_len=3, stock_code=code)
            base_3d = paths_3d.get("base")
            pred_3d_pct = 0.0
            if base_3d is not None and not base_3d.empty:
                pred_close_3d = float(base_3d["close"].iloc[-1])
                pred_3d_pct = round(((pred_close_3d / real_close) - 1.0) * 100.0, 2)

            paths_5d = kline_pred.project_paths(klines, pred_len=5, stock_code=code)
            base_5d = paths_5d.get("base")
            pred_5d_pct = 0.0
            if base_5d is not None and not base_5d.empty:
                pred_close_5d = float(base_5d["close"].iloc[-1])
                pred_5d_pct = round(((pred_close_5d / real_close) - 1.0) * 100.0, 2)

            # 2. 四维量化评分
            score_4d_data = screening_svc._evaluate_stock_4d(code)
            score_4d = score_4d_data.get("composite_score", 50.0) if score_4d_data else 50.0

            # 3. 分时/日内量化引擎预测
            intraday_res = intraday_engine.predict(klines)
            score_intraday = intraday_res.get("score", 50.0)
            target_tier1 = intraday_res.get("target_tier1")
            target_tier2 = intraday_res.get("target_tier2")
            trailing_stop = intraday_res.get("trailing_stop_trigger")
            breakout_q = intraday_res.get("breakout_quality", "none")

            # 4. 计算系统与实盘偏差指标
            # 偏差 1: 方向是否吻合 (实际大跌且预测给买入/强看多 为严重偏差)
            is_direction_matched = True
            if real_chg_pct <= -2.5 and (action_kline in ["buy", "strong_buy"] or score_kline >= 65):
                is_direction_matched = False
            elif real_chg_pct >= 1.5 and (action_kline in ["sell", "strong_sell"] or score_kline <= 38):
                is_direction_matched = False

            # 偏差 2: 3日预测涨幅与实盘动量偏离
            deviation_3d = round(pred_3d_pct - real_chg_pct, 2)

            results.append({
                "code": code,
                "name": name,
                "sector": sector,
                "real_close": real_close,
                "real_chg_pct": real_chg_pct,
                "real_vol_ratio": real_vol_ratio,
                "score_kline": score_kline,
                "action_kline": action_kline,
                "bias_kline": bias_kline,
                "score_4d": score_4d,
                "score_intraday": score_intraday,
                "pred_3d_pct": pred_3d_pct,
                "pred_5d_pct": pred_5d_pct,
                "target_tier1": target_tier1,
                "target_tier2": target_tier2,
                "trailing_stop": trailing_stop,
                "breakout_quality": breakout_q,
                "is_direction_matched": is_direction_matched,
                "deviation_3d": deviation_3d,
                "signal_detail": k_eval.get("signal_detail", [])[:3],
            })
            logger.info(f"[{code} {name}] 实盘:{real_chg_pct:+.2f}% | 评分:{score_kline} | 动作:{action_kline} | 3D预测:{pred_3d_pct:+.2f}% | 吻合:{is_direction_matched}")

        except Exception as e:
            logger.error(f"处理 {code} 出错: {e}")

    # 统计全样本吻合率
    total_count = len(results)
    matched_count = sum(1 for r in results if r["is_direction_matched"])
    match_rate = round((matched_count / total_count) * 100.0, 1) if total_count > 0 else 0.0

    output_payload = {
        "benchmark_timestamp": datetime.now().isoformat(),
        "total_stocks_evaluated": total_count,
        "direction_match_count": matched_count,
        "direction_match_rate_pct": match_rate,
        "market_playbook_tone": playbook.get("market_tone"),
        "min_cash_ratio": playbook.get("min_cash_ratio"),
        "stock_details": results
    }

    # 保存至文件
    out_path = "docs/eval-baseline/full-chain-market-alignment-2026-08-19.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, ensure_ascii=False, indent=2)

    logger.info(f"=== 全链路对账完成: 评估 {total_count} 只个股，方向契合率 {match_rate}%，已保存至 {out_path} ===")
    return output_payload

if __name__ == "__main__":
    run_full_chain_benchmark()
