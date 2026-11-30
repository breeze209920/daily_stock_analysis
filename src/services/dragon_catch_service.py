# -*- coding: utf-8 -*-
"""
================================================================================
首板定龙头 · 绝密三招擒龙选股与次日集合竞价接力决策系统
================================================================================

【第一阶段：基础五步严格筛选剔除法】：
1. 价格筛选：股价 <= 35 元（小资金操作注重弹性，剔除 >35 元高价股）；
2. 市值筛选：流通市值 <= 200 亿元（剔除机构大盘股，偏好游资合力推动）；
3. 股性筛选：近半年内涨停次数 >= 3 次（具备涨停基因与活跃度，吸引主力）；
4. 历史走势排查：排除一年内出现过 >= 4 连板或大幅透支标的（避免上方密集套牢盘）；
5. 板块效应筛选：所属板块必须有梯队支撑（板块涨停 >= 2 只或领涨，剔除孤立板）。

【第二阶段：绝密三招擒龙法精选 Top 3 龙头】：
1. 涨停时间分析：排除一字涨停板（缺乏市场合力，接力难），优先 9:30~10:30 早盘快速放量大阳线首封；
2. 封板质量评估：剔除反复炸板（炸板次数 > 1 一票否决），选择一次封死且封后抛压极小标的；
3. 盘口强度分析：首板封死时封单金额占当日成交额 >= 10%，综合评分锁定当日最强 3 只龙头。

【第三阶段：次日集合竞价与开盘接力决策】：
1. 集合竞价监控：竞价放量抢筹，竞价换手率达前一日 10%~15%；
2. 开盘确认操作：高开放量冲高首笔试仓 1 成，即将封死涨停瞬间加仓（总仓位 <= 3 成）；
3. 风控纪律：炸板未回封次日坚决止损，浮亏严禁补仓，仅做 1 进 2 成功标的。
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


@dataclass
class DragonCatchCandidate:
    """擒龙战法候选个股结构"""
    stock_code: str
    stock_name: str
    price: float
    circ_mv: float  # 流通市值（亿元）
    limit_up_count_6m: int  # 近半年涨停次数
    max_continuous_limit_1y: int  # 近一年最大连板数
    sector_name: str  # 所属板块
    sector_limit_count: int  # 板块内涨停家数
    first_limit_time: str  # 首次涨停时间（如 "09:35:20"）
    is_one_word_limit: bool  # 是否一字板
    break_limit_count: int  # 炸板开板次数
    seal_amount: float  # 封单金额（万元）
    day_amount: float  # 当日总成交额（万元）
    seal_to_turnover_ratio: float  # 封单金额占成交额比例 (%)
    passed_five_steps: bool  # 是否通过基础五步筛选
    dragon_score: float  # 擒龙综合量化评分 (0~100)
    is_dragon_top3: bool  # 是否入选当日 Top3 最强龙头
    rank: int  # 当日排名
    eliminated_reasons: List[str]  # 未通过五步法的被淘汰理由
    next_day_auction_hint: str  # 次日集合竞价与接力操作指引


class DragonCatchService:
    """擒龙选股与投资决策服务"""

    # 默认标准参数门槛（与总纲完全一致）
    MAX_PRICE = 35.0  # 股价上限（元）
    MAX_CIRC_MV = 200.0  # 流通市值上限（亿元）
    MIN_LIMIT_COUNT_6M = 3  # 近半年涨停次数下限
    MAX_HIST_CONTINUOUS_LIMIT = 3  # 近一年最大连板数上限（>=4 排除）
    MIN_SECTOR_LIMIT_COUNT = 2  # 板块内涨停家数下限
    MIN_SEAL_RATIO = 10.0  # 封单占成交额比例下限 (%)

    def evaluate_candidate(
        self,
        stock_code: str,
        stock_name: str,
        price: float,
        circ_mv: float,
        limit_up_count_6m: int,
        max_continuous_limit_1y: int,
        sector_name: str,
        sector_limit_count: int,
        first_limit_time: str,
        is_one_word_limit: bool,
        break_limit_count: int,
        seal_amount: float,
        day_amount: float,
    ) -> DragonCatchCandidate:
        """对单只首板股票执行五步严格筛选与绝密三招打分"""
        eliminated_reasons: List[str] = []

        # ── 阶段 1：基础五步筛选 ──
        # 1. 价格筛选
        if price > self.MAX_PRICE:
            eliminated_reasons.append(f"股价({price:.2f}元)超过35元上限，小资金弹性不足")

        # 2. 市值筛选
        if circ_mv > self.MAX_CIRC_MV:
            eliminated_reasons.append(f"流通市值({circ_mv:.1f}亿)超过200亿上限，机构大盘股游资难以拉动")

        # 3. 股性筛选
        if limit_up_count_6m < self.MIN_LIMIT_COUNT_6M:
            eliminated_reasons.append(f"近半年涨停次数({limit_up_count_6m}次)不足3次，缺乏涨停基因与活跃度")

        # 4. 历史走势排查
        if max_continuous_limit_1y > self.MAX_HIST_CONTINUOUS_LIMIT:
            eliminated_reasons.append(f"近一年出现过{max_continuous_limit_1y}连板，前期涨幅透支存在上方套牢盘")

        # 5. 板块效应筛选
        if sector_limit_count < self.MIN_SECTOR_LIMIT_COUNT:
            eliminated_reasons.append(f"所属板块【{sector_name}】涨停仅{sector_limit_count}只，无板块梯队效应支撑")

        passed_five_steps = len(eliminated_reasons) == 0

        # 计算封单占成交额比例
        seal_to_turnover_ratio = (
            round((seal_amount / day_amount) * 100, 2)
            if day_amount > 0
            else 0.0
        )

        # ── 阶段 2：绝密三招打分 (0 ~ 100 分) ──
        dragon_score = 0.0
        if passed_five_steps:
            # 招式 1：涨停时间与分时结构 (权重 35分)
            time_score = 0.0
            if is_one_word_limit:
                time_score = 0.0  # 排除一字板
                eliminated_reasons.append("一字板涨停控盘度过高缺乏市场合力，后续接力难度大")
            else:
                # 解析时间：09:30~10:00 (35分), 10:00~10:30 (28分), 10:30~11:30 (20分), 午后 (10分)
                t_str = first_limit_time.replace(":", "")
                try:
                    t_val = int(t_str[:4])
                    if t_val <= 1000:
                        time_score = 35.0
                    elif t_val <= 1030:
                        time_score = 28.0
                    elif t_val <= 1130:
                        time_score = 20.0
                    else:
                        time_score = 10.0
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("时间因子计算失败（按默认 20.0）")
                    time_score = 20.0

            # 招式 2：封板质量评估 (权重 35分)
            quality_score = 0.0
            if break_limit_count == 0:
                quality_score = 35.0  # 一次封死零炸板
            elif break_limit_count == 1:
                quality_score = 18.0  # 仅炸板一次但成功回封
            else:
                quality_score = 0.0  # 反复炸板一票否决
                eliminated_reasons.append(f"反复炸板{break_limit_count}次，主力封板决心不足资金实力有限")

            # 招式 3：盘口封死强度分析 (权重 30分)
            strength_score = 0.0
            if seal_to_turnover_ratio >= 20.0:
                strength_score = 30.0
            elif seal_to_turnover_ratio >= 15.0:
                strength_score = 25.0
            elif seal_to_turnover_ratio >= self.MIN_SEAL_RATIO:
                strength_score = 20.0
            else:
                strength_score = 5.0
                eliminated_reasons.append(f"封单额占比({seal_to_turnover_ratio:.1f}%)不足10%标准")

            dragon_score = round(time_score + quality_score + strength_score, 1)

        # ── 阶段 3：次日操作指引 ──
        next_day_hint = (
            "【次日集合竞价】重点监控9:20~9:25成交量突增，竞价换手率达前日10%~15%视为抢筹信号；"
            "【开盘确认】高开放量冲高首笔试仓1成，即将封死涨停板瞬间加仓（总仓位<=3成）；"
            "【风控纪律】炸板未回封次日坚决止损，浮亏严禁补仓，仅做1进2成功标的。"
        )

        return DragonCatchCandidate(
            stock_code=stock_code,
            stock_name=stock_name,
            price=price,
            circ_mv=circ_mv,
            limit_up_count_6m=limit_up_count_6m,
            max_continuous_limit_1y=max_continuous_limit_1y,
            sector_name=sector_name,
            sector_limit_count=sector_limit_count,
            first_limit_time=first_limit_time,
            is_one_word_limit=is_one_word_limit,
            break_limit_count=break_limit_count,
            seal_amount=seal_amount,
            day_amount=day_amount,
            seal_to_turnover_ratio=seal_to_turnover_ratio,
            passed_five_steps=passed_five_steps and len(eliminated_reasons) == 0,
            dragon_score=dragon_score,
            is_dragon_top3=False,
            rank=0,
            eliminated_reasons=eliminated_reasons,
            next_day_auction_hint=next_day_hint,
        )

    def screen_dragon_top3(
        self,
        pool: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        从当日首板候选股票池中，执行五步筛选与三招打分，精选出最强 Top 3 只龙头标的。
        """
        candidates: List[DragonCatchCandidate] = []
        def _up_day_gate(items):
            """选股前置开关（默认开）：仅保留「预测收盘 > 预测开盘」的票。"""
            import os as _os

            if str(_os.getenv("QUANT_REQUIRE_PREDICTED_UP", "true")).strip().lower() not in {"1", "true", "yes", "on"}:
                return list(items), 0
            from src.services.stock_pool import is_predicted_up_day as _up

            kept = [c for c in items if _up(str(getattr(c, "stock_code", "") or "")) is True]
            return kept, len(items) - len(kept)

        for raw in pool:
            cand = self.evaluate_candidate(
                stock_code=str(raw.get("code") or raw.get("stock_code") or ""),
                stock_name=str(raw.get("name") or raw.get("stock_name") or ""),
                price=float(raw.get("price", 0.0) or 0.0),
                circ_mv=float(raw.get("circ_mv", 0.0) or 0.0),
                limit_up_count_6m=int(raw.get("limit_up_count_6m", 0) or 0),
                max_continuous_limit_1y=int(raw.get("max_continuous_limit_1y", 0) or 0),
                sector_name=str(raw.get("sector_name") or raw.get("industry") or "核心资产"),
                sector_limit_count=int(raw.get("sector_limit_count", 0) or 1),
                first_limit_time=str(raw.get("first_limit_time") or "09:45:00"),
                is_one_word_limit=bool(raw.get("is_one_word_limit", False)),
                break_limit_count=int(raw.get("break_limit_count", 0) or 0),
                seal_amount=float(raw.get("seal_amount", 0.0) or 0.0),
                day_amount=float(raw.get("day_amount", 0.0) or 1.0),
            )
            candidates.append(cand)

        # 仅通过所有筛选条件且得分大于 60 分的候选者参与 Top3 竞争
        passed_candidates = [c for c in candidates if c.passed_five_steps and c.dragon_score >= 60.0]
        passed_candidates, _dropped = _up_day_gate(passed_candidates)
        if _dropped:
            logger.info("[dragon_catch] 预测收阳门槛剔除 %s 只", _dropped)
        passed_candidates.sort(key=lambda x: x.dragon_score, reverse=True)

        for idx, cand in enumerate(passed_candidates):
            cand.rank = idx + 1
            if idx < 3:
                cand.is_dragon_top3 = True

        top3 = passed_candidates[:3]

        return {
            "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_screened": len(candidates),
            "passed_count": len(passed_candidates),
            "top3_dragons": [asdict(c) for c in top3],
            "all_candidates": [asdict(c) for c in candidates],
        }
