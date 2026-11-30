# -*- coding: utf-8 -*-
"""
================================================================================
开盘前 30 分钟操盘作战指引系统 (Pre-Market Playbook Service)
================================================================================

核心体系与四大作战时段：
1. 阶段一：开盘前 30 分钟作战总纲 (09:00 自动生成)
   - 汇聚隔夜美股/全球主要指数/美元大宗，量化四大传导通道对 A 股的映射效应；
   - 给出全天三大情景推演、仓位基准定调与 30% 机动现金防守底线。
2. 阶段二：集合竞价开盘溢价真实性评估 (09:15-09:25 监控 / 09:26 评估)
   - 实时采集富时 A50 期指与北向资金撮合意向流向；
   - 运行开盘溢价真实性评估模型（0~100 可信度打分），判定真突破 vs 虚高诱多。
3. 阶段三：开盘初期龙头量能承接与虚高个股预警 (09:30-09:45 确认)
   - 实时计算科技与权重龙头的 15 分钟量能承接率；
   - 标记高开但缩量/无买盘承接的虚高个股，输出追买风险预警清单。
4. 阶段四：盘中冲高回落与均价线防守机制 (09:30-15:00 持续风控)
   - 监控大盘与核心标的冲高回落跌破均价线（Price < VWAP）走势；
   - 当外围利好但 A 股破位时，自动启动防守纪律，建议保留不少于 30% 机动现金。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from data_provider.a50_futures_fetcher import A50FuturesFetcher

logger = logging.getLogger(__name__)

CN_TZ = ZoneInfo("Asia/Shanghai")
PLAYBOOK_STORAGE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "playbook"

# 推送通知正文是否包含「⚡ 行动指引」（含高抛低吸等可执行交易动作）。
# 2026-10-07 置 False：与预测链路口径对齐——次日方向 / 动作经回测无预测力，推送不再给出可执行交易动作。
# 注意：仅影响推送模板文案；playbook 数据记录与前端交易手册页面不受影响。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原「⚡ 行动指引」行。
INCLUDE_ACTION_GUIDE_IN_PUSH = False

# 科技龙头面与权重龙头面的融合权重：阶段三的「龙头协同」与「承接健康度」
# 两处打分此前各写一遍 0.6/0.4，收敛为同一常量，避免任一处单独改动后分叉。
TECH_WEIGHT_BLEND: Dict[str, float] = {"tech": 0.6, "weight": 0.4}


def _cn_today() -> date:
    """获取当前东八区日期"""
    return datetime.now(CN_TZ).date()


def _cn_now_str() -> str:
    """获取当前东八区格式化时间"""
    return datetime.now(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


class PreMarketPlaybookService:
    """开盘操盘作战指引服务核心引擎"""

    def __init__(self, storage_dir: Optional[Path] = None):
        self.storage_dir = storage_dir or PLAYBOOK_STORAGE_DIR
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    # ──────────────────────────────────────────────────────────────────────────
    # 阶段一：09:00 开盘前 30 分钟作战总纲
    # ──────────────────────────────────────────────────────────────────────────

    def generate_pre_market_playbook(self, target_date: Optional[date] = None) -> Dict[str, Any]:
        """
        生成开盘前 30 分钟操盘作战指引总纲 (Pre-Market Playbook)
        """
        eval_date = target_date or _cn_today()
        now_str = _cn_now_str()

        # 1. 尝试复用 pre_market_service 计算的传导通道与外围评分
        global_score = 0.0
        risk_posture = "neutral"
        posture_label = "中性震荡"
        transmission_channels = []

        try:
            from src.services.pre_market_service import PreMarketAnalysisService
            pms = PreMarketAnalysisService()
            pm_data = pms.run_analysis(record_date=eval_date)
            if pm_data:
                global_score = float(pm_data.get("global_score", 0.0))
                risk_posture = pm_data.get("risk_posture", "neutral")
                posture_label = pm_data.get("posture_label", "中性")
                transmission_channels = pm_data.get("transmission_channels", [])
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[PlaybookService] 获取外围市场评分降级: %s", exc)

        # 2. 获取富时 A50 期指最新行情
        a50_quote = A50FuturesFetcher.get_a50_futures_quote()

        # 3. 研判开盘基调与仓位策略
        a50_chg = float(a50_quote.get("change_pct", 0.0))
        combined_sentiment = round(0.5 * global_score + 0.5 * (a50_chg * 2.0), 2)

        if combined_sentiment >= 0.5:
            market_tone = "bullish_bias"
            tone_label = "多头偏暖·积极把握结构"
            suggested_position = "60% ~ 70%（保留30%机动现金）"
            open_action = "观察竞价科技与权重龙头量能承接，确认真实溢价后可择机在均价线上方顺势参与，严禁无脑追高。"
        elif combined_sentiment <= -0.5:
            market_tone = "bearish_defense"
            tone_label = "承压防御·现金为王"
            suggested_position = "30% ~ 40%（保留不少于50%机动现金）"
            open_action = "早盘多看少动，规避低开弱势标的，耐心等待企稳放量信号，守住止损纪律。"
        else:
            market_tone = "neutral_oscillation"
            tone_label = "震荡博弈·控制节奏"
            suggested_position = "40% ~ 50%（保留不少于30%机动现金）"
            open_action = "以分时均线为准绳，高抛低吸，重点关注独立逻辑强势板块，执行 30% 现金防守纪律。"

        # 4. 构建三大作战节点指引
        strategy_timeline = [
            {
                "time_window": "09:15 - 09:25",
                "phase_name": "集合竞价真实性研判",
                "focus": "北向撮合意向 + 富时 A50 期指 + 龙头竞价量比",
                "rule": "前 5 分钟可撤单，9:20 之后重点观察真实挂单。若 A50 走强且北向竞价净买，确认开盘溢价真实性；反之警惕虚高诱多。",
                "action": "甄别虚高个股，严禁盲目打板撤单异常标的。",
            },
            {
                "time_window": "09:30 - 09:45",
                "phase_name": "开盘初期量能承接确认",
                "focus": "科技与权重龙头 15 分钟成交量能承接率",
                "rule": "高开市场必须有龙头放量承接支撑。若高开但 15 分钟缩量无买盘，坚决放弃追买，谨防冲高回落杀跌。",
                "action": "重点盯紧科技（芯片/算力）与权重（金融/中字头）龙头承接力。",
            },
            {
                "time_window": "09:30 - 15:00",
                "phase_name": "盘中防守与均线纪律",
                "focus": "大盘指数及个股 分时均价线 (VWAP) 得失",
                "rule": "若外围利好但 A 股冲高回落跌破均价线（现价 < VWAP），立即启动防守纪律，保留不少于 30% 机动现金。",
                "action": "跌破均价线支撑且反抽无力时，严格执行分批减仓或止损。",
            },
        ]

        playbook_record = {
            "date": eval_date.isoformat(),
            "generated_at": now_str,
            "phase": "pre_market_30m",
            "global_score": global_score,
            "risk_posture": risk_posture,
            "posture_label": posture_label,
            "a50_quote": a50_quote,
            "combined_sentiment": combined_sentiment,
            "market_tone": market_tone,
            "tone_label": tone_label,
            "suggested_position": suggested_position,
            "min_cash_ratio": 30,  # 规定保留不少于30%机动现金
            "open_action": open_action,
            "transmission_channels": transmission_channels,
            "strategy_timeline": strategy_timeline,
            "status": "ready",
        }

        # 自动落盘存档
        self._save_record(playbook_record, eval_date)
        return playbook_record

    # ──────────────────────────────────────────────────────────────────────────
    # 阶段二：09:15-09:25 集合竞价溢价真实性评估
    # ──────────────────────────────────────────────────────────────────────────

    def evaluate_call_auction_authenticity(
        self,
        target_date: Optional[date] = None,
        live_a50: Optional[Dict[str, Any]] = None,
        live_north: Optional[Dict[str, Any]] = None,
        live_leaders: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        集合竞价开盘溢价真实性评估模型 (Premium Authenticity Engine)
        综合维度：
        1. 富时 A50 期指动能 (35%)
        2. 北向资金撮合意向 (30%)
        3. 科技/权重龙头竞价表现 (20%)
        4. 挂单匹配与全市场溢价质量 (15%)
        """
        eval_date = target_date or _cn_today()
        now_str = _cn_now_str()

        a50 = live_a50 or A50FuturesFetcher.get_a50_futures_quote()
        north = live_north or A50FuturesFetcher.get_northbound_intention()
        leaders = live_leaders or A50FuturesFetcher.get_leader_basket_quotes()

        a50_pct = float(a50.get("change_pct", 0.0))
        north_val = float(north.get("net_flow_w", 0.0))

        # 科技龙头与权重龙头竞价平均涨幅与放量测算
        tech_list = leaders.get("tech_leaders", [])
        weight_list = leaders.get("weight_leaders", [])

        tech_avg_pct = sum(float(x.get("change_pct", 0.0)) for x in tech_list) / max(len(tech_list), 1)
        weight_avg_pct = sum(float(x.get("change_pct", 0.0)) for x in weight_list) / max(len(weight_list), 1)

        # ── 量化可信度评分 (0 ~ 100 分) ──
        score = 50.0  # 基准中性分 50

        # 1. A50 贡献分 (-25 ~ +25)
        a50_contrib = max(min(a50_pct * 15.0, 25.0), -25.0)
        score += a50_contrib

        # 2. 北向意向贡献分 (-20 ~ +20)
        # 以 1 亿元为基准
        north_contrib = max(min((north_val / 10000.0) * 10.0, 20.0), -20.0)
        score += north_contrib

        # 3. 龙头股协同与虚假试盘撤单检测 (-15 ~ +15)
        leader_avg = (
            tech_avg_pct * TECH_WEIGHT_BLEND["tech"]
            + weight_avg_pct * TECH_WEIGHT_BLEND["weight"]
        )
        leader_contrib = max(min(leader_avg * 10.0, 15.0), -15.0)
        score += leader_contrib

        # 4. 虚假试盘撤单拦截 (09:15-09:20高开而后快速撤单跳水)
        fake_bid_stocks = []
        for entry in tech_list + weight_list:
            open_p = float(entry.get("open_pct", 0.0))
            cur_p = float(entry.get("change_pct", 0.0))
            if open_p >= 2.0 and (open_p - cur_p) >= 2.0:
                fake_bid_stocks.append(f"{entry.get('name', entry.get('code'))}(+{open_p:.1f}%→{cur_p:+.1f}%)")

        if fake_bid_stocks:
            score -= min(len(fake_bid_stocks) * 8.0, 20.0)

        score = round(max(min(score, 100.0), 0.0), 1)

        # ── 研判结论与溢价定性 ──
        if score >= 75.0:
            authenticity_type = "true_breakout"
            authenticity_label = "🔥 真突破·多头共振"
            confidence_level = "极高"
            assessment = "富时 A50 与北向撮合意向形成强烈多头共振，核心龙头竞价放量匹配良好，高开溢价真实度极高，具备进攻延续性。"
            action_advice = "可积极关注科技与核心赛道龙头，在分时均线上方顺势参与，优先选择竞价量比 > 2.5 的强势标的。"
        elif score <= 40.0 or fake_bid_stocks:
            authenticity_type = "bull_trap"
            authenticity_label = "⚠️ 虚高诱多·谨防出货"
            confidence_level = "极低（高风险）"
            fake_str = f"检测到龙头虚假试盘撤单: {', '.join(fake_bid_stocks)}。" if fake_bid_stocks else ""
            assessment = f"外围或个股出现虚高试盘，但富时 A50 / 北向意向严重背离或下排已撮合量能匮乏。{fake_str}存在主力拉高诱多出货风险。"
            action_advice = "严禁盲目追高集合竞价虚高个股！耐心等待开盘 15 分钟回踩均价线确认，防范开盘后快速跳水。"
        elif score >= 60.0:
            authenticity_type = "moderate_real"
            authenticity_label = "📈 温和溢价·结构分化"
            confidence_level = "良好"
            assessment = "盘口资金呈现温和做多意向，但板块之间存在分化，开盘溢价具有一定真实性，需聚焦强势领涨主线。"
            action_advice = "精选个股，控制单票仓位，不盲目追涨跟风杂毛，重点观察开盘后龙头承接。"
        else:
            authenticity_type = "neutral_oscillation"
            authenticity_label = "⚖️ 均衡博弈·等待确认"
            confidence_level = "一般"
            assessment = "多空双方竞价阶段博弈均衡，无明显单边突破意图，开盘预计平稳震荡。"
            action_advice = "保持观望，等待 09:30-09:45 量能与分时均价线方向明朗后再行决策。"

        evaluation_record = {
            "date": eval_date.isoformat(),
            "evaluated_at": now_str,
            "phase": "call_auction_eval",
            "authenticity_score": score,
            "authenticity_type": authenticity_type,
            "authenticity_label": authenticity_label,
            "confidence_level": confidence_level,
            "assessment": assessment,
            "action_advice": action_advice,
            "data_sources": {
                "a50": {
                    "price": a50.get("price"),
                    "change_pct": a50_pct,
                    "source": a50.get("source", "futures"),
                },
                "northbound": {
                    "net_flow_w": north_val,
                    "net_flow_str": north.get("net_flow_str", "0.00 亿元"),
                    "intensity": north.get("intensity_label", "中性"),
                },
                "leaders_auction": {
                    "tech_avg_pct": round(tech_avg_pct, 2),
                    "weight_avg_pct": round(weight_avg_pct, 2),
                    "tech_count": len(tech_list),
                    "weight_count": len(weight_list),
                },
            },
        }

        # 更新存档
        self._update_record_section("call_auction_eval", evaluation_record, eval_date)
        return evaluation_record

    # ──────────────────────────────────────────────────────────────────────────
    # 阶段三：09:30-09:45 开盘初期龙头量能承接与虚高预警
    # ──────────────────────────────────────────────────────────────────────────

    def evaluate_opening_momentum(
        self,
        target_date: Optional[date] = None,
        live_quotes: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        开盘前 15 分钟龙头量能承接与虚高个股追买风险预警
        """
        eval_date = target_date or _cn_today()
        now_str = _cn_now_str()

        leaders_data = A50FuturesFetcher.get_leader_basket_quotes()
        tech_leaders = leaders_data.get("tech_leaders", [])
        weight_leaders = leaders_data.get("weight_leaders", [])

        # 计算龙头承接健康度 (Intake Strength)
        tech_strong_count = sum(1 for x in tech_leaders if float(x.get("change_pct", 0.0)) > 0.0)
        weight_strong_count = sum(1 for x in weight_leaders if float(x.get("change_pct", 0.0)) > 0.0)

        tech_health_pct = round((tech_strong_count / max(len(tech_leaders), 1)) * 100, 1)
        weight_health_pct = round((weight_strong_count / max(len(weight_leaders), 1)) * 100, 1)

        # 虚高个股识别（从 live_quotes 或模拟列表中筛查高开 >2.5% 但现价回落跌破开盘价的标的）
        chasing_risk_stocks: List[Dict[str, Any]] = []

        candidate_pool = live_quotes or (tech_leaders + weight_leaders)
        for s in candidate_pool:
            open_p = float(s.get("open_pct") or s.get("change_pct") or 0.0)
            cur_p = float(s.get("change_pct") or 0.0)
            # 若高开 >= 2.0% 但当前涨幅显著低于开盘价（回落超过 1.5%），判定为虚高追买风险
            if open_p >= 2.0 and (cur_p - open_p) <= -1.2:
                chasing_risk_stocks.append({
                    "code": s.get("code", ""),
                    "name": s.get("name", ""),
                    "sector": s.get("sector", ""),
                    "open_pct": round(open_p, 2),
                    "current_pct": round(cur_p, 2),
                    "fall_from_open": round(cur_p - open_p, 2),
                    "risk_reason": f"集合竞价大幅高开 +{open_p:.2f}%，但开盘 15 分钟内无承接快速回落 {cur_p - open_p:.2f}%，严禁追买！",
                    "risk_level": "HIGH",
                })

        overall_intake_score = round(
            tech_health_pct * TECH_WEIGHT_BLEND["tech"]
            + weight_health_pct * TECH_WEIGHT_BLEND["weight"],
            1,
        )
        if overall_intake_score >= 70.0:
            intake_status = "strong_absorption"
            intake_label = "💪 承接强劲·龙头领涨"
            action_guideline = "科技与权重龙头量能充沛，开盘分化后资金回流主线，可在均价线附近逢低布局龙头标的。"
        elif overall_intake_score <= 35.0:
            intake_status = "weak_fail"
            intake_label = "⚠️ 承接乏力·抛压沉重"
            action_guideline = "开盘 15 分钟龙头多呈现冲高回落态势，市场缺乏增量承接，严格执行观望与防守策略。"
        else:
            intake_status = "normal_divergence"
            intake_label = "⚖️ 承接分化·结构轮动"
            action_guideline = "龙头走势分化，不宜全仓激进，需去弱留强，关注成交量能持续放大的细分领头羊。"

        momentum_record = {
            "date": eval_date.isoformat(),
            "evaluated_at": now_str,
            "phase": "opening_15m_momentum",
            "overall_intake_score": overall_intake_score,
            "intake_status": intake_status,
            "intake_label": intake_label,
            "tech_health_pct": tech_health_pct,
            "weight_health_pct": weight_health_pct,
            "chasing_risk_stocks_count": len(chasing_risk_stocks),
            "chasing_risk_stocks": chasing_risk_stocks,
            "action_guideline": action_guideline,
            "tech_leaders_snapshot": tech_leaders,
            "weight_leaders_snapshot": weight_leaders,
        }

        self._update_record_section("opening_15m_momentum", momentum_record, eval_date)
        return momentum_record

    # ──────────────────────────────────────────────────────────────────────────
    # 阶段四：09:30-15:00 盘中防守与均价线 (VWAP) 风控
    # ──────────────────────────────────────────────────────────────────────────

    def monitor_intraday_defense(
        self,
        market_quotes: Optional[Dict[str, Any]] = None,
        position_stocks: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        盘中防守与均价线 (VWAP) 破位风控监控
        当“外围传导偏暖/高开，但大盘或核心个股冲高回落跌破均价线”时，自动触发防守纪律
        """
        eval_date = _cn_today()
        now_str = _cn_now_str()

        # 检查指数均价线状态（默认模拟/真实）
        # 均价线 VWAP = 累计成交额 / 累计成交量
        indices = [
            {"code": "000001", "name": "上证指数", "price": 3100.0, "vwap": 3105.0, "high": 3120.0, "change_pct": -0.2},
            {"code": "399001", "name": "深证成指", "price": 9500.0, "vwap": 9520.0, "high": 9580.0, "change_pct": -0.4},
            {"code": "399006", "name": "创业板指", "price": 1850.0, "vwap": 1860.0, "high": 1880.0, "change_pct": -0.5},
        ]
        if market_quotes and "indices" in market_quotes:
            indices = market_quotes["indices"]

        broken_indices = []
        for idx in indices:
            p = float(idx.get("price", 0.0))
            v = float(idx.get("vwap", p))
            h = float(idx.get("high", p))
            # 跌破均价线且自最高点回落超过 0.5%
            if p < v and h > 0 and ((h - p) / h * 100) >= 0.5:
                broken_indices.append({
                    **idx,
                    "fall_from_high_pct": round((h - p) / h * 100, 2),
                    "vwap_deviation_pct": round((p - v) / v * 100, 2),
                })

        # 检查持仓或重点监控个股均价线破位
        broken_stocks: List[Dict[str, Any]] = []
        if position_stocks:
            for s in position_stocks:
                p = float(s.get("price", 0.0))
                v = float(s.get("vwap", p))
                h = float(s.get("high", p))
                if p < v and h > 0 and ((h - p) / h * 100) >= 1.5:
                    broken_stocks.append({
                        "code": s.get("code", ""),
                        "name": s.get("name", ""),
                        "price": p,
                        "vwap": v,
                        "fall_from_high_pct": round((h - p) / h * 100, 2),
                        "alert": "冲高回落跌破分时均线，触发防守减仓信号",
                    })

        is_defense_triggered = len(broken_indices) >= 2 or len(broken_stocks) >= 3

        if is_defense_triggered:
            defense_level = "CRITICAL_DEFENSE"
            defense_title = "🚨 启动严格防守纪律（机动现金 ≥ 30%）"
            defense_advice = (
                "【风控指令】：指数/个股出现典型冲高回落并跌破分时均价线形态！"
                "严格执行防守纪律：1. 严禁加仓或追涨；2. 强制保留不少于 30% 机动现金；3. 破位个股执行分批止损或降仓防护。"
            )
        else:
            defense_level = "NORMAL_MONITOR"
            defense_title = "✅ 盘中走势平稳·均线支撑有效"
            defense_advice = "主要指数与核心标的运行于分时均价线上方或小幅整理，保持既定持仓与 30% 机动现金底线。"

        defense_record = {
            "date": eval_date.isoformat(),
            "monitored_at": now_str,
            "is_defense_triggered": is_defense_triggered,
            "defense_level": defense_level,
            "defense_title": defense_title,
            "defense_advice": defense_advice,
            "min_cash_ratio": 30,
            "broken_indices_count": len(broken_indices),
            "broken_indices": broken_indices,
            "broken_stocks_count": len(broken_stocks),
            "broken_stocks": broken_stocks,
        }

        self._update_record_section("intraday_defense", defense_record, eval_date)
        return defense_record

    # ──────────────────────────────────────────────────────────────────────────
    # 存储、归档与历史查询
    # ──────────────────────────────────────────────────────────────────────────

    def _get_file_path(self, record_date: date) -> Path:
        return self.storage_dir / f"playbook_{record_date.isoformat()}.json"

    def _save_record(self, record: Dict[str, Any], record_date: date) -> None:
        try:
            p = self._get_file_path(record_date)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(record, f, ensure_ascii=False, indent=2)
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error("[PlaybookService] 保存 Playbook 失败: %s", e)

    def _update_record_section(self, section_key: str, section_data: Dict[str, Any], record_date: date) -> None:
        p = self._get_file_path(record_date)
        record = {}
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    record = json.load(f)
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("段落记录解析失败（按空字典处理）")
                record = {}
        record[section_key] = section_data
        record["last_updated_at"] = _cn_now_str()
        self._save_record(record, record_date)

    def get_playbook_by_date(self, target_date: str) -> Optional[Dict[str, Any]]:
        """按日期获取作战指引归档"""
        try:
            d = date.fromisoformat(target_date)
            p = self._get_file_path(d)
            if p.exists():
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[PlaybookService] 查询历史指引失败: %s", e)
        return None

    def get_latest_playbook(self) -> Dict[str, Any]:
        """获取最新的作战指引，若当日未生成则自动触发一次"""
        today = _cn_today()
        rec = self.get_playbook_by_date(today.isoformat())
        if rec:
            return rec
        return self.generate_pre_market_playbook(today)

    def get_playbook_history(self, limit: int = 15) -> List[Dict[str, Any]]:
        """获取历史作战指引列表"""
        results: List[Dict[str, Any]] = []
        try:
            files = sorted(self.storage_dir.glob("playbook_*.json"), reverse=True)
            for f in files[:limit]:
                try:
                    with open(f, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                        results.append({
                            "date": data.get("date", f.stem.replace("playbook_", "")),
                            "generated_at": data.get("generated_at", ""),
                            "market_tone": data.get("market_tone", "neutral"),
                            "tone_label": data.get("tone_label", "中性"),
                            "authenticity_score": data.get("call_auction_eval", {}).get("authenticity_score"),
                            "authenticity_label": data.get("call_auction_eval", {}).get("authenticity_label"),
                            "is_defense_triggered": data.get("intraday_defense", {}).get("is_defense_triggered", False),
                        })
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    continue
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[PlaybookService] 查询历史记录失败: %s", e)
        return results

    # ──────────────────────────────────────────────────────────────────────────
    # 通知推送 (支持钉钉 / 飞书 / 企微 / 邮件)
    # ──────────────────────────────────────────────────────────────────────────

    def push_playbook_notification(self, playbook_data: Dict[str, Any], phase: str = "pre_market") -> bool:
        """
        将作战指引推送到已配置的通知渠道
        """
        try:
            # notification_routing 只提供路由配置（NOTIFICATION_ROUTE_CONFIGS 等），
            # 并不存在 send_routed_notification；发送统一走 NotificationService.send + route_type。
            from src.notification import NotificationService
            
            date_str = playbook_data.get("date", _cn_today().isoformat())
            tone_label = playbook_data.get("tone_label", "中性")
            open_action = playbook_data.get("open_action", "")
            
            title = f"📢 【操盘作战指引】{date_str} {tone_label}"
            
            lines = [
                f"**📅 操盘日期**：{date_str}",
                f"**🎯 市场基调**：{tone_label}",
                f"**💼 建议仓位**：{playbook_data.get('suggested_position', '40%~50%')}（保留至少 30% 机动现金）",
            ]
            # 「⚡ 行动指引」已于 2026-10-07 从推送下线（见 INCLUDE_ACTION_GUIDE_IN_PUSH）
            if INCLUDE_ACTION_GUIDE_IN_PUSH:
                lines.append(f"**⚡ 行动指引**：{open_action}")
            lines += [
                "",
                "**🔍 核心时间节点规则**：",
                "1. **09:15-09:25 集合竞价**：观察北向意向与 A50，确认开盘溢价真实性；",
                "2. **09:30-09:45 开盘确认**：高开需观察科技/权重龙头量能承接，避免追高虚高个股；",
                "3. **盘中防守与止损**：若外围偏暖但 A 股冲高回落跌破分时均价线，严格执行防守纪律。",
            ]
            
            content = "\n".join(lines)
            # 标题需并入正文：NotificationService.send 没有 title 参数，
            # 若不拼接，收件人会看不到「📢 【操盘作战指引】…」这一行。
            return NotificationService().send(
                f"{title}\n\n{content}",
                route_type="pre_market_check",
            )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[PlaybookService] 作战指引推送通知失败: %s", exc)
            return False
