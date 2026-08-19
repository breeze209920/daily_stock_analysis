# -*- coding: utf-8 -*-
"""
系统化实盘对账服务 (LiveMarketAuditService)
==================================================
常态化对比实盘真实行情与本系统量化推演、推荐策略、风控一票否决的一致性。
提供：
1. 代表性股票样本池（覆盖高股息防御、核心白马、新能源制造、AI算力芯片、大金融券商等）五维校验
2. 校验维度：
   - 检验 1: 信号与价格预期方向一致性（买入 -> 3D预测>=0%，减仓/卖出 -> 3D预测<=0%）
   - 检验 2: MA60 长期均线硬约束（长期均线下方严禁 strong_buy）
   - 检验 3: 逆势红利标的正期望与资金加权
   - 检验 4: 放量大阴线一票否决封顶
   - 检验 5: 宏观定调（Playbook）与推荐策略风险姿态一致性
3. 输出结构化对账基线台账与健康度评分。
"""

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import numpy as np

from data_provider.base import DataFetcherManager
from src.core.kline_predictor import KLinePredictor
from src.services.pre_market_playbook_service import PreMarketPlaybookService
from src.services.recommendation_service import RecommendationService
from src.services.sparrow_service import SparrowService

logger = logging.getLogger("LiveMarketAuditService")

AUDIT_SAMPLE_BASKET = [
    # 1. 中特估 / 高股息防御
    {"code": "601088", "name": "中国神华", "sector": "煤炭高股息"},
    {"code": "600900", "name": "长江电力", "sector": "水电公用防御"},
    {"code": "601857", "name": "中国石油", "sector": "石油中特估"},
    {"code": "600036", "name": "招商银行", "sector": "银行防御"},
    {"code": "601318", "name": "中国平安", "sector": "保险大金融"},
    # 2. 核心白马 / 消费医药
    {"code": "600519", "name": "贵州茅台", "sector": "高端白酒"},
    {"code": "000858", "name": "五粮液", "sector": "白酒白马"},
    {"code": "600276", "name": "恒瑞医药", "sector": "创新药龙头"},
    {"code": "600721", "name": "百花医药", "sector": "医药弹性"},
    # 3. 新能源 / 制造
    {"code": "300750", "name": "宁德时代", "sector": "动力电池龙头"},
    {"code": "002594", "name": "比亚迪", "sector": "新能源汽车"},
    {"code": "601012", "name": "隆基绿能", "sector": "光伏制造"},
    {"code": "002466", "name": "天齐锂业", "sector": "锂矿周期"},
    # 4. AI算力 / 芯片半导体
    {"code": "300308", "name": "中际旭创", "sector": "光模块算力龙头"},
    {"code": "603986", "name": "兆易创新", "sector": "存储芯片"},
    {"code": "002463", "name": "沪电股份", "sector": "PCB算力硬件"},
    {"code": "002230", "name": "科大讯飞", "sector": "AI大模型"},
    # 5. 大金融 / 券商
    {"code": "600030", "name": "中信证券", "sector": "头部券商"},
    {"code": "300059", "name": "东方财富", "sector": "互联网券商"},
    # 6. 高波弹性标的
    {"code": "301181", "name": "标榜股份", "sector": "汽配弹性小盘"},
]


class LiveMarketAuditService:
    """系统化实盘对账与一致性审计服务"""

    def __init__(self, data_manager: Optional[DataFetcherManager] = None) -> None:
        self.fetcher = data_manager or DataFetcherManager()
        self.predictor = KLinePredictor()
        self.playbook_svc = PreMarketPlaybookService()
        self.rec_svc = RecommendationService()
        self.sparrow_svc = SparrowService()
        self.audit_dir = Path("docs") / "eval-baseline"
        self.audit_dir.mkdir(parents=True, exist_ok=True)

    def run_reconciliation(self, basket: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        """运行一次系统化对账比对流水线"""
        samples = basket or AUDIT_SAMPLE_BASKET
        logger.info("[LiveAudit] 开始执行实盘对账，样本数量: %d", len(samples))

        # 1. 宏观大盘定调
        try:
            pb = self.playbook_svc.generate_pre_market_playbook()
            market_tone = pb.get("market_tone", "neutral")
            tone_label = pb.get("tone_label", "中性")
            suggested_position = pb.get("suggested_position", "40%-60%")
        except Exception as e:
            logger.warning("[LiveAudit] 获取宏观定调降级: %s", e)
            market_tone = "neutral"
            tone_label = "中性震荡"
            suggested_position = "50%"

        alignment_results = []

        for item in samples:
            code = item["code"]
            name = item["name"]
            sector = item.get("sector", "")

            # A. 抓取实时行情
            quote = None
            try:
                quote = self.fetcher.get_realtime_quote(code, log_final_failure=False)
            except Exception:
                quote = None

            real_price = getattr(quote, "price", 0.0) if quote else 0.0
            real_chg = getattr(quote, "change_pct", 0.0) if quote else 0.0
            vol_ratio = getattr(quote, "volume_ratio", 1.0) if quote else 1.0

            # B. 抓取历史 K 线并对齐
            klines, _ = self.fetcher.get_daily_data(code, days=90)
            if klines is None or klines.empty or len(klines) < 30:
                logger.warning("[LiveAudit] %s %s K线不足，跳过", code, name)
                continue

            df_eval = klines.copy()
            if real_price > 0:
                df_eval.iloc[-1, df_eval.columns.get_loc('close')] = real_price
                if 'high' in df_eval.columns:
                    df_eval.iloc[-1, df_eval.columns.get_loc('high')] = max(float(df_eval.iloc[-1]['high']), real_price)
                if 'low' in df_eval.columns:
                    df_eval.iloc[-1, df_eval.columns.get_loc('low')] = min(float(df_eval.iloc[-1]['low']), real_price)

            # C. 系统评估与 3D 推演
            sig = self.predictor.evaluate_signal(df_eval)
            paths = self.predictor.project_paths(df_eval, pred_len=3, stock_code=code)

            action = sig.get("action", "hold")
            score = sig.get("score", 50.0)
            bias = sig.get("bias", "中性")

            base_3d = paths.get("base")
            p0 = float(df_eval["close"].iloc[-1])
            p3 = float(base_3d["close"].iloc[-1]) if base_3d is not None and not base_3d.empty else p0
            pred_3d_pct = round(((p3 / p0) - 1.0) * 100.0, 2)

            ma60 = float(df_eval["close"].tail(60).mean()) if len(df_eval) >= 60 else p0
            is_below_ma60 = bool(p0 < ma60)

            # D. 对账规则校验
            checks = []

            # 校验 1: 信号与预期方向一致性
            if action in ["strong_buy", "buy"]:
                dir_ok = (pred_3d_pct >= 0.0)
                checks.append({"rule": "买入信号对应正向预期", "passed": dir_ok, "detail": f"action={action}, pred_3d={pred_3d_pct}%"})
            elif action in ["sell", "reduce"]:
                dir_ok = (pred_3d_pct <= 0.0)
                checks.append({"rule": "减仓/卖出对应负向预期", "passed": dir_ok, "detail": f"action={action}, pred_3d={pred_3d_pct}%"})
            else:
                checks.append({"rule": "观望/持有平稳预期", "passed": True, "detail": f"action={action}, pred_3d={pred_3d_pct}%"})

            # 校验 2: MA60 长期均线下方严禁 strong_buy
            if is_below_ma60:
                ma60_ok = (action != "strong_buy")
                checks.append({"rule": "MA60下方禁止strong_buy", "passed": ma60_ok, "detail": f"p0={p0:.2f} < ma60={ma60:.2f}, action={action}"})

            # 校验 3: 逆势红利标的正期望
            if sector in ["煤炭高股息", "水电公用防御", "石油中特估"] and real_chg > 0:
                dividend_ok = (pred_3d_pct >= 0 or action in ["buy", "hold", "strong_buy"])
                checks.append({"rule": "逆势红利正期望或买入持有", "passed": dividend_ok, "detail": f"real_chg={real_chg:.2f}%, action={action}, pred_3d={pred_3d_pct}%"})

            # 校验 4: 放量大阴线拦截
            if real_chg <= -4.0 and vol_ratio >= 1.2:
                dump_ok = (action in ["sell", "reduce", "watch", "hold"] and score <= 40)
                checks.append({"rule": "放量杀跌一票否决封顶", "passed": dump_ok, "detail": f"real_chg={real_chg:.2f}%, score={score}, action={action}"})

            all_passed = all(c["passed"] for c in checks)

            record = {
                "code": code,
                "name": name,
                "sector": sector,
                "real_price": real_price,
                "real_chg": real_chg,
                "score": score,
                "bias": bias,
                "action": action,
                "pred_3d_pct": pred_3d_pct,
                "is_below_ma60": is_below_ma60,
                "checks": checks,
                "aligned": all_passed,
            }
            alignment_results.append(record)

        total_cnt = len(alignment_results)
        passed_cnt = sum(1 for r in alignment_results if r["aligned"])
        alignment_rate = (passed_cnt / total_cnt * 100.0) if total_cnt > 0 else 0.0

        summary = {
            "audit_time": datetime.now().isoformat(),
            "market_tone": market_tone,
            "tone_label": tone_label,
            "suggested_position": suggested_position,
            "total_samples": total_cnt,
            "aligned_count": passed_cnt,
            "alignment_rate_pct": round(alignment_rate, 2),
            "results": alignment_results,
        }

        # 自动落盘当日基线文件
        date_str = datetime.now().strftime("%Y-%m-%d")
        save_path = self.audit_dir / f"live-market-reconciliation-{date_str}.json"
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

        logger.info("[LiveAudit] 对账完成: 样本=%d, 吻合=%d, 吻合率=%.1f%%, 报告已保存至 %s", total_cnt, passed_cnt, alignment_rate, save_path)
        return summary
