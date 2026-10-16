# -*- coding: utf-8 -*-
"""
================================================================================
全链路权重评分涨跌趋势与迭代日志分析服务
================================================================================

追踪并深度分析全链路 6 大环节权重评分的时序迭代与涨跌趋势：
1. global_sentiment: 全球主要市场与大盘情绪因子 (0~100)
2. sector_momentum: 所属板块动量与轮动梯队因子 (0~100)
3. call_auction: 早盘集合竞价量能与不可撤单真挂单 (-30~+25)
4. quant_technical: 多因子技术面与均线多头动量 (0~100)
5. order_flow_vwap: 分时均价偏离与主力承接 (0~100)
6. composite_score: 全链路综合决策评分 (0~100)

并支持实时监控持仓止盈/止损与高优先级异动提醒。
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore

logger = logging.getLogger(__name__)

_BEIJING_TZ = ZoneInfo("Asia/Shanghai") if ZoneInfo else None


def _get_beijing_now() -> datetime:
    if _BEIJING_TZ:
        return datetime.now(_BEIJING_TZ)
    return datetime.now()


def _get_beijing_now_str(dt: Optional[datetime] = None) -> str:
    target = dt or _get_beijing_now()
    return target.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class WeightScoreItem:
    """单个环节的评分项"""
    dimension_key: str  # global_sentiment / sector_momentum / call_auction / quant_technical / order_flow_vwap / composite_score
    dimension_name: str  # 中文名
    icon: str  # Emoji 图标
    score: float  # 最新分值
    prev_score: float  # 前值
    delta_score: float  # 变化差值 (+/-)
    trend: str  # up / down / flat
    weight_pct: float  # 权重占比 (%)
    reason: str  # 量化依据与驱动原因


@dataclass
class WeightTrendLogEntry:
    """单条权重趋势时序日志"""
    log_id: str
    stock_code: str
    stock_name: str
    timestamp: str
    time_label: str  # 格式如 "10:15:30" 或 "08-18 14:30"
    current_price: float
    cost_price: Optional[float]
    profit_pct: Optional[float]
    is_holding: bool
    alert_type: Optional[str]  # take_profit / stop_loss / auction_surge / sector_breakthrough / none
    alert_title: Optional[str]  # 如 "💰 持仓股 [触及止盈线] 赶紧可离场"
    alert_message: Optional[str]  # 如 "浮盈达到 +10.00%。关注量价配合，赶紧可离场。"
    composite_score: float
    composite_delta: float
    dimension_scores: List[WeightScoreItem]
    action_advice: str  # 买入建仓 / 触及止盈 / 风控止损 / 震荡做T / 观望防守


class WeightTrendLogService:
    """全链路权重评分趋势分析服务"""

    DIMENSIONS_META = {
        "global_sentiment": {"name": "全球大盘情绪", "icon": "🌐", "weight": 15.0},
        "sector_momentum": {"name": "板块轮动动量", "icon": "📊", "weight": 20.0},
        "call_auction": {"name": "早盘竞价量能", "icon": "⚡", "weight": 15.0},
        "quant_technical": {"name": "多因子技术面", "icon": "📈", "weight": 25.0},
        "order_flow_vwap": {"name": "主力分时承接", "icon": "💧", "weight": 25.0},
        "composite_score": {"name": "综合决策总分", "icon": "🏆", "weight": 100.0},
    }

    # 模拟与代表性全链路时序数据（含用户图示代表股：一鸣食品 605179 等）
    def _build_sample_logs(self) -> List[WeightTrendLogEntry]:
        now = _get_beijing_now()
        logs: List[WeightTrendLogEntry] = []

        # 标的 1：一鸣食品 (605179) —— 用户图示中的触及止盈案例
        times_605179 = [
            (now - timedelta(minutes=5), 38.61, 35.1, 10.00, "take_profit", "💰 持仓股 [触及止盈线] 赶紧可离场", "浮盈达到 +10.00%。关注量价配合，赶紧可离场。"),
            (now - timedelta(minutes=35), 37.80, 35.1, 7.69, None, None, "主力分时持续大单推升，技术面维持强势多头。"),
            (now - timedelta(hours=1, minutes=15), 36.95, 35.1, 5.27, None, None, "板块梯队共振领涨，早盘竞价稳步增量 +18分。"),
            (now - timedelta(days=1), 35.50, 35.1, 1.14, None, None, "突破回踩确认，多因子量化建仓评分 78.5分。"),
        ]

        scores_history_605179 = [
            # 最新一轮（触及止盈，综合 89.5分）
            {
                "global_sentiment": (72.0, 70.0, "美股亚太共振偏多，大盘情绪稳定"),
                "sector_momentum": (88.0, 85.0, "所属消费/乳制品领涨前列，梯队共振"),
                "call_auction": (20.0, 18.0, "不可撤单窗口大买单锁定，竞价抢筹"),
                "quant_technical": (86.0, 84.0, "MA5/MA10多头排列，量比突破 2.1"),
                "order_flow_vwap": (92.0, 88.0, "VWAP均价线上方密集主动买盘托底"),
                "composite": (89.5, 85.0, "浮盈达+10.00%触及止盈警戒线，建议分批止盈锁定利润"),
            },
            # 轮次 2
            {
                "global_sentiment": (70.0, 68.0, "外围市场震荡，A股情绪平稳"),
                "sector_momentum": (85.0, 80.0, "板块放量突破前高"),
                "call_auction": (18.0, 15.0, "量能稳增形态"),
                "quant_technical": (84.0, 80.0, "日K线大阳线突破压力位"),
                "order_flow_vwap": (88.0, 82.0, "主力资金净流入超 3500 万元"),
                "composite": (85.0, 79.5, "持仓顺势做多，设置浮动止盈线"),
            },
            # 轮次 3
            {
                "global_sentiment": (68.0, 68.0, "中性震荡"),
                "sector_momentum": (80.0, 75.0, "板块轮动加速"),
                "call_auction": (15.0, 10.0, "开盘竞价放量"),
                "quant_technical": (80.0, 78.0, "突破20日均线"),
                "order_flow_vwap": (82.0, 76.0, "回踩分时均线获支撑"),
                "composite": (79.5, 75.0, "持仓继续持有"),
            },
            # 轮次 4
            {
                "global_sentiment": (68.0, 65.0, "中性偏多"),
                "sector_momentum": (75.0, 70.0, "行业资金小幅流入"),
                "call_auction": (10.0, 8.0, "温和竞价"),
                "quant_technical": (78.0, 75.0, "MACD金叉初现"),
                "order_flow_vwap": (76.0, 72.0, "震荡筑底完成"),
                "composite": (75.0, 70.0, "建仓试仓信号发出"),
            },
        ]

        for idx, (t, p, c, prof, a_type, a_title, a_msg) in enumerate(times_605179):
            s_map = scores_history_605179[idx]
            dim_items: List[WeightScoreItem] = []

            for k, meta in self.DIMENSIONS_META.items():
                if k == "composite_score":
                    continue
                cur_s, prev_s, r = s_map[k]
                d = round(cur_s - prev_s, 1)
                trend = "up" if d > 0 else ("down" if d < 0 else "flat")
                dim_items.append(WeightScoreItem(
                    dimension_key=k,
                    dimension_name=meta["name"],
                    icon=meta["icon"],
                    score=cur_s,
                    prev_score=prev_s,
                    delta_score=d,
                    trend=trend,
                    weight_pct=meta["weight"],
                    reason=r,
                ))

            comp_cur, comp_prev, comp_r = s_map["composite"]
            comp_d = round(comp_cur - comp_prev, 1)

            entry = WeightTrendLogEntry(
                log_id=f"log_605179_{idx+1}",
                stock_code="605179",
                stock_name="一鸣食品",
                timestamp=_get_beijing_now_str(t),
                time_label=t.strftime("%H:%M:%S") if t.date() == now.date() else t.strftime("%m-%d %H:%M"),
                current_price=p,
                cost_price=c,
                profit_pct=prof,
                is_holding=True,
                alert_type=a_type,
                alert_title=a_title,
                alert_message=a_msg,
                composite_score=comp_cur,
                composite_delta=comp_d,
                dimension_scores=dim_items,
                action_advice="触及止盈·及时离场" if a_type == "take_profit" else "持仓观望·量价配合",
            )
            logs.append(entry)

        # 标的 2：科大讯飞 (002230) —— 算力人工智能龙头
        times_002230 = [
            (now - timedelta(minutes=12), 34.80, None, None, "sector_breakthrough", "🚀 板块共振突破 [算力龙头]", "所属人工智能板块梯队大涨+4.2%，早盘竞价+25分涨停抢筹。"),
            (now - timedelta(hours=2), 33.50, None, None, None, None, "早盘集合竞价未匹配红单剧增，主力资金密集抢筹。"),
            (now - timedelta(days=2), 32.10, None, None, None, None, "多因子技术面突破平台，MA5上行角度>25°。"),
        ]
        scores_history_002230 = [
            {
                "global_sentiment": (85.0, 80.0, "纳斯达克科技股大涨传导算力"),
                "sector_momentum": (94.0, 86.0, "AI算力服务器掀起涨停潮"),
                "call_auction": (25.0, 15.0, "不可撤单窗口巨额买单抢筹"),
                "quant_technical": (90.0, 85.0, "放量突破前期箱体阻力"),
                "order_flow_vwap": (95.0, 88.0, "大单净流入突破 1.2 亿元"),
                "composite": (92.0, 82.5, "极强进攻做多龙头，建议积极建仓/加仓"),
            },
            {
                "global_sentiment": (80.0, 75.0, "科技外围传导良好"),
                "sector_momentum": (86.0, 80.0, "板块资金流入前2"),
                "call_auction": (15.0, 10.0, "竞价稳步增长"),
                "quant_technical": (85.0, 80.0, "突破20日均线"),
                "order_flow_vwap": (88.0, 80.0, "分时均线稳健上移"),
                "composite": (82.5, 76.0, "放量突破，加入首板擒龙关注池"),
            },
            {
                "global_sentiment": (75.0, 75.0, "大盘中性偏强"),
                "sector_momentum": (80.0, 75.0, "行业温和放量"),
                "call_auction": (10.0, 5.0, "常规竞价"),
                "quant_technical": (80.0, 76.0, "均线多头初成"),
                "order_flow_vwap": (80.0, 75.0, "主力小幅加仓"),
                "composite": (76.0, 70.0, "底部分批建仓"),
            },
        ]

        for idx, (t, p, c, prof, a_type, a_title, a_msg) in enumerate(times_002230):
            s_map = scores_history_002230[idx]
            dim_items = []
            for k, meta in self.DIMENSIONS_META.items():
                if k == "composite_score":
                    continue
                cur_s, prev_s, r = s_map[k]
                d = round(cur_s - prev_s, 1)
                dim_items.append(WeightScoreItem(
                    dimension_key=k,
                    dimension_name=meta["name"],
                    icon=meta["icon"],
                    score=cur_s,
                    prev_score=prev_s,
                    delta_score=d,
                    trend="up" if d > 0 else ("down" if d < 0 else "flat"),
                    weight_pct=meta["weight"],
                    reason=r,
                ))
            comp_cur, comp_prev, comp_r = s_map["composite"]
            logs.append(WeightTrendLogEntry(
                log_id=f"log_002230_{idx+1}",
                stock_code="002230",
                stock_name="科大讯飞",
                timestamp=_get_beijing_now_str(t),
                time_label=t.strftime("%H:%M:%S") if t.date() == now.date() else t.strftime("%m-%d %H:%M"),
                current_price=p,
                cost_price=c,
                profit_pct=prof,
                is_holding=False,
                alert_type=a_type,
                alert_title=a_title,
                alert_message=a_msg,
                composite_score=comp_cur,
                composite_delta=round(comp_cur - comp_prev, 1),
                dimension_scores=dim_items,
                action_advice="强力进攻·突破加仓",
            ))

        return logs

    def get_logs(
        self,
        stock_code: Optional[str] = None,
        dimension_key: Optional[str] = None,
        time_range: str = "today",  # today / 3d / 7d / all
        only_alerts: bool = False,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """获取全链路权重趋势日志列表与时序聚合"""
        raw_logs = self._build_sample_logs()
        filtered = raw_logs

        # 1. 股票代码过滤
        if stock_code and stock_code.strip() and stock_code != "all":
            clean_code = stock_code.strip()
            filtered = [log for log in filtered if log.stock_code == clean_code]

        # 2. 仅预警过滤
        if only_alerts:
            filtered = [log for log in filtered if log.alert_title is not None]

        # 3. 维度筛选与时序趋势对齐
        trend_series: List[Dict[str, Any]] = []
        for log in filtered:
            trend_series.append({
                "timestamp": log.timestamp,
                "time_label": log.time_label,
                "stock_code": log.stock_code,
                "stock_name": log.stock_name,
                "composite_score": log.composite_score,
                "composite_delta": log.composite_delta,
                "dimensions": {d.dimension_key: d.score for d in log.dimension_scores},
            })

        # 按时间倒序排序
        filtered.sort(key=lambda x: x.timestamp, reverse=True)
        res_logs = filtered[:limit]

        # 提取高优先级即时预警卡片（如一鸣食品触及止盈）
        active_alert = None
        for log in raw_logs:
            if log.alert_title and log.alert_type in ("take_profit", "stop_loss", "sector_breakthrough"):
                active_alert = {
                    "stock_code": log.stock_code,
                    "stock_name": log.stock_name,
                    "current_price": log.current_price,
                    "cost_price": log.cost_price,
                    "profit_pct": log.profit_pct,
                    "alert_title": log.alert_title,
                    "alert_message": log.alert_message,
                    "action_advice": log.action_advice,
                    "timestamp": log.timestamp,
                }
                break

        return {
            "evaluated_at": _get_beijing_now_str(),
            "time_range": time_range,
            "total_count": len(filtered),
            "active_alert": active_alert,
            "logs": [asdict(log) for log in res_logs],
            "trend_series": trend_series,
            "dimensions_meta": self.DIMENSIONS_META,
        }
