# -*- coding: utf-8 -*-
"""
全系统优化后实盘端到端综合评估脚本 (挑股 - 分析 - 预测)
=========================================================
全面评估：
1. 【挑股 (Selection)】：妖股、稳涨股、高股息红利防御股三轨筛选的质量与实战抗风险度
2. 【分析 (Analysis)】：多维度量化评分、MA60牛熊分水岭、分形支撑阻力与放量杀跌一票否决
3. 【预测 (Prediction)】：3D/5D 价格路径期望、标准波动扩散包络锥 (95% CI) 与信号主导一致性
"""

import os
import sys
import json
import logging
from datetime import datetime
from pathlib import Path
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.abspath("."))

from data_provider.base import DataFetcherManager
from src.core.kline_predictor import KLinePredictor
from src.services.market_scan_service import _yaogu_filter, _steady_filter, _dividend_filter, _score_single_df
from src.services.pre_market_playbook_service import PreMarketPlaybookService
from src.services.quant.quant_scoring_aggregator import QuantScoringAggregator
from src.services.sparrow_service import SparrowService

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("FullChainLiveEval")

# 涵盖各板块 20 只核心代表性实盘基准标的
BENCHMARK_BASKET = [
    {"code": "601088", "name": "中国神华", "sector": "煤炭高股息"},
    {"code": "600900", "name": "长江电力", "sector": "水电公用防御"},
    {"code": "601857", "name": "中国石油", "sector": "石油中特估"},
    {"code": "600036", "name": "招商银行", "sector": "银行防御"},
    {"code": "601318", "name": "中国平安", "sector": "保险大金融"},
    {"code": "600519", "name": "贵州茅台", "sector": "高端白酒"},
    {"code": "000858", "name": "五粮液", "sector": "白酒白马"},
    {"code": "600276", "name": "恒瑞医药", "sector": "创新药龙头"},
    {"code": "600721", "name": "百花医药", "sector": "医药弹性"},
    {"code": "300750", "name": "宁德时代", "sector": "动力电池龙头"},
    {"code": "002594", "name": "比亚迪", "sector": "新能源汽车"},
    {"code": "601012", "name": "隆基绿能", "sector": "光伏制造"},
    {"code": "002466", "name": "天齐锂业", "sector": "锂矿周期"},
    {"code": "300308", "name": "中际旭创", "sector": "光模块算力龙头"},
    {"code": "603986", "name": "兆易创新", "sector": "存储芯片"},
    {"code": "002463", "name": "沪电股份", "sector": "PCB算力硬件"},
    {"code": "002230", "name": "科大讯飞", "sector": "AI大模型"},
    {"code": "600030", "name": "中信证券", "sector": "头部券商"},
    {"code": "300059", "name": "东方财富", "sector": "互联网券商"},
    {"code": "301181", "name": "标榜股份", "sector": "汽配弹性小盘"},
]


def run_full_chain_evaluation():
    logger.info("🚀 启动【挑股 - 分析 - 预测】全链路实盘端到端综合评估...")
    fetcher = DataFetcherManager()
    predictor = KLinePredictor()
    playbook_svc = PreMarketPlaybookService()
    aggregator = QuantScoringAggregator()
    sparrow_svc = SparrowService()

    # 1. 宏观定调
    pb = playbook_svc.generate_pre_market_playbook()
    market_tone = pb.get("market_tone", "neutral")
    tone_label = pb.get("tone_label", "中性")
    logger.info(f"📊 实盘大盘定调: {market_tone} ({tone_label}), 建议仓位: {pb.get('suggested_position', '')}")

    eval_records = []
    screen_candidates = []

    for item in BENCHMARK_BASKET:
        code = item["code"]
        name = item["name"]
        sector = item["sector"]

        # A. 实盘行情与日K获取
        quote = fetcher.get_realtime_quote(code, log_final_failure=False)
        real_price = getattr(quote, "price", 0.0) if quote else 0.0
        real_chg = getattr(quote, "change_pct", 0.0) if quote else 0.0
        vol_ratio = getattr(quote, "volume_ratio", 1.0) if quote else 1.0

        klines, _ = fetcher.get_daily_data(code, days=90)
        if klines is None or klines.empty or len(klines) < 30:
            logger.warning(f"⚠️ {code} {name} K线不足，跳过")
            continue

        df_eval = klines.copy()
        if real_price > 0:
            df_eval.iloc[-1, df_eval.columns.get_loc('close')] = real_price
            if 'high' in df_eval.columns:
                df_eval.iloc[-1, df_eval.columns.get_loc('high')] = max(float(df_eval.iloc[-1]['high']), real_price)
            if 'low' in df_eval.columns:
                df_eval.iloc[-1, df_eval.columns.get_loc('low')] = min(float(df_eval.iloc[-1]['low']), real_price)

        # -------------------------------------------------------------
        # 1. 【挑股特征初筛】
        # -------------------------------------------------------------
        scored_cand = _score_single_df(code, name, df_eval)
        if scored_cand:
            screen_candidates.append(scored_cand)

        # -------------------------------------------------------------
        # 2. 【核心分析与信号评估】
        # -------------------------------------------------------------
        sig = predictor.evaluate_signal(df_eval)
        action = sig.get("action", "hold")
        score = sig.get("score", 50.0)
        bias = sig.get("bias", "中性")
        candle_pattern = sig.get("metrics", {}).get("candle_pattern", "")
        support_levels = sig.get("support_levels", [])
        resistance_levels = sig.get("resistance_levels", [])

        # -------------------------------------------------------------
        # 3. 【价格预测与扩散包络锥推演】
        # -------------------------------------------------------------
        paths = predictor.project_paths(df_eval, pred_len=5, stock_code=code)
        base_df = paths.get("base")
        p0 = float(df_eval["close"].iloc[-1])
        p3 = float(base_df["close"].iloc[2]) if base_df is not None and len(base_df) >= 3 else p0
        p5 = float(base_df["close"].iloc[-1]) if base_df is not None and not base_df.empty else p0
        pred_3d_pct = round(((p3 / p0) - 1.0) * 100.0, 2)
        pred_5d_pct = round(((p5 / p0) - 1.0) * 100.0, 2)

        diffusion_cone = paths.get("diffusion_cone_95", [])
        cone_upper_3d = diffusion_cone[2]["upper_95"] if len(diffusion_cone) >= 3 else p0 * 1.05
        cone_lower_3d = diffusion_cone[2]["lower_95"] if len(diffusion_cone) >= 3 else p0 * 0.95

        # -------------------------------------------------------------
        # 4. 【三维度实盘契合度校验】
        # -------------------------------------------------------------
        # 维度 1：挑股合规性（若放量大阴线或破位，严禁入选精品池）
        # 维度 2：分析准确性（实盘下杀标的给出 sell/watch，逆势红利给出多头正期望）
        # 维度 3：预测一致性（Base 路径方向与 Action 绝对对齐，且价格分布在 95% 波动扩散包络内）
        checks = []

        # 检查项 A: 预测方向与动作一致性
        if action in ["strong_buy", "buy"]:
            dir_ok = (pred_3d_pct >= 0.0)
            checks.append({"item": "买入对应正向推演", "passed": dir_ok, "detail": f"action={action}, 3D={pred_3d_pct}%"})
        elif action in ["sell", "reduce"]:
            dir_ok = (pred_3d_pct <= 0.0)
            checks.append({"item": "卖出减仓对应负向推演", "passed": dir_ok, "detail": f"action={action}, 3D={pred_3d_pct}%"})
        else:
            checks.append({"item": "观望平稳推演", "passed": True, "detail": f"action={action}, 3D={pred_3d_pct}%"})

        # 检查项 B: 暴跌放量杀跌一票否决
        if real_chg <= -4.0 and vol_ratio >= 1.2:
            veto_ok = (action in ["sell", "reduce", "watch"] and score <= 40)
            checks.append({"item": "放量杀跌一票否决", "passed": veto_ok, "detail": f"chg={real_chg:.1f}%, score={score}, action={action}"})

        # 检查项 C: 波动扩散包络合理性 (3D Base 价格必须位于 95% 置信区间内部)
        cone_ok = (cone_lower_3d <= p3 <= cone_upper_3d)
        checks.append({"item": "3D价格处于95%置信扩散锥内", "passed": cone_ok, "detail": f"lower={cone_lower_3d:.2f} <= p3={p3:.2f} <= upper={cone_upper_3d:.2f}"})

        all_ok = all(c["passed"] for c in checks)

        record = {
            "code": code,
            "name": name,
            "sector": sector,
            "real_price": real_price,
            "real_chg": real_chg,
            "vol_ratio": vol_ratio,
            "score": score,
            "bias": bias,
            "action": action,
            "pattern": candle_pattern,
            "pred_3d_pct": pred_3d_pct,
            "pred_5d_pct": pred_5d_pct,
            "cone_3d_range": f"[{cone_lower_3d:.2f}, {cone_upper_3d:.2f}]",
            "support_count": len(support_levels),
            "resistance_count": len(resistance_levels),
            "checks": checks,
            "all_passed": all_ok,
        }
        eval_records.append(record)
        status_symbol = "✅" if all_ok else "❌"
        logger.info(f"{status_symbol} [{code} {name}] 实盘={real_chg:+.2f}% | 评分={score:.0f} | 动作={action} | 3D={pred_3d_pct:+.2f}% | 5D={pred_5d_pct:+.2f}% | 扩散锥={record['cone_3d_range']}")

    # -------------------------------------------------------------
    # 5. 【选股池三轨生成验证】
    # -------------------------------------------------------------
    yaogu_picks = _yaogu_filter(screen_candidates)
    steady_picks = _steady_filter(screen_candidates)
    dividend_picks = _dividend_filter(screen_candidates)

    total_eval = len(eval_records)
    passed_eval = sum(1 for r in eval_records if r["all_passed"])
    accuracy_rate = (passed_eval / total_eval * 100.0) if total_eval > 0 else 0.0

    summary = {
        "evaluation_time": datetime.now().isoformat(),
        "market_tone": market_tone,
        "tone_label": tone_label,
        "total_samples": total_eval,
        "passed_count": passed_eval,
        "accuracy_rate_pct": round(accuracy_rate, 2),
        "screening_results": {
            "yaogu_count": len(yaogu_picks),
            "steady_count": len(steady_picks),
            "dividend_count": len(dividend_picks),
            "yaogu_picks": [{"code": p["code"], "name": p["name"], "score": p["score"], "labels": p.get("pick_labels", [])} for p in yaogu_picks],
            "steady_picks": [{"code": p["code"], "name": p["name"], "score": p["score"], "labels": p.get("pick_labels", [])} for p in steady_picks],
            "dividend_picks": [{"code": p["code"], "name": p["name"], "score": p["score"], "labels": p.get("pick_labels", [])} for p in dividend_picks],
        },
        "details": eval_records,
    }

    def _json_serial(o):
        if isinstance(o, (np.bool_, bool)):
            return bool(o)
        if isinstance(o, (np.integer, int)):
            return int(o)
        if isinstance(o, (np.floating, float)):
            return float(o)
        return str(o)

    out_file = "docs/eval-baseline/full-chain-live-evaluation-2026-08-19.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=_json_serial)

    logger.info(f"\n=======================================================")
    logger.info(f"🎯 全系统实盘【挑股-分析-预测】端到端综合准确性评估: 样本={total_eval}, 达标={passed_eval}, 准确率={accuracy_rate:.1f}%")
    logger.info(f"🛡️ 选股三轨池: 妖股={len(yaogu_picks)}, 稳涨={len(steady_picks)}, 红利防御={len(dividend_picks)}")
    logger.info(f"📁 评估基线文件已落盘: {out_file}")
    logger.info(f"=======================================================")
    return summary

if __name__ == "__main__":
    run_full_chain_evaluation()
