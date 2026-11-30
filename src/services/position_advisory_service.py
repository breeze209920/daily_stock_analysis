# -*- coding: utf-8 -*-
"""
持仓操盘建议服务

针对全仓持有 + 矛盾信号（系统评"值得入手"但同时触发"赶紧离场"告警）
的场景，综合分析持仓状态、决策信号、告警历史、实时行情，
生成分阶段操盘建议。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# 冲突矩阵：(决策信号action, 告警严重度) -> (紧迫级别, 冲突说明)
# ------------------------------------------------------------------
_CONFLICT_MATRIX: Dict[Tuple[str, str], Tuple[str, str]] = {
    ("buy",  "critical"): ("critical", "短期技术面急速恶化，中期逻辑尚未证伪，但须优先控制下行风险"),
    ("add",  "critical"): ("critical", "加仓信号与紧急离场告警严重冲突，禁止加仓，立即减仓"),
    ("hold", "critical"): ("high",     "持有信号叠加紧急离场告警，建议减仓自救、降低风险敞口"),
    ("buy",  "warning"):  ("medium",   "中期看多但短期出现警示信号，可维持底仓、暂停加仓"),
    ("add",  "warning"):  ("medium",   "加仓信号与警示告警冲突，建议观望，等待短期信号解除"),
    ("hold", "warning"):  ("low",      "持有为主，关注告警触发条件是否持续恶化"),
    ("watch","critical"): ("high",     "观察信号叠加紧急告警，建议减仓至轻仓或清仓"),
}

# 紧迫级别 -> 中文描述
_URGENCY_LABELS = {
    "critical": "极紧迫",
    "high":     "高紧迫",
    "medium":   "中等",
    "low":      "较低",
}

# 决策信号action -> 中文
_ACTION_LABELS = {
    "buy":    "买入",
    "add":    "加仓",
    "hold":   "持有",
    "reduce": "减仓",
    "sell":   "卖出",
    "watch":  "观察",
    "avoid":  "回避",
    "alert":  "预警",
}


class PositionAdvisoryService:
    """持仓操盘建议服务（矛盾信号 + 全仓亏损场景）。"""

    def __init__(self) -> None:
        pass

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def get_advisory(
        self,
        symbol: str,
        *,
        account_id: Optional[int] = None,
        cost_method: str = "fifo",
    ) -> Dict[str, Any]:
        """
        综合生成持仓操盘建议。
        返回包含：持仓信息、信号冲突分析、分阶段操盘方案、图表数据。
        """
        # 1. 持仓快照
        position = self._get_position(symbol, account_id=account_id, cost_method=cost_method)

        # 2. 最新决策信号（中长期，来自分析报告）
        buy_signal = self._get_latest_decision_signal(symbol)

        # 3. 最近告警触发记录（短期技术面）
        alert_signal = self._get_latest_alert_trigger(symbol)

        # 4. 实时行情
        quote = self._get_realtime_quote(symbol)

        # 5. 分析信号冲突
        conflict = self._analyze_conflict(buy_signal, alert_signal, position, quote)

        # 6. 生成分阶段操盘方案
        phases = self._build_advisory_phases(conflict, position, quote)

        # 7. 价格支撑/压力位（简单估算）
        support, resistance = self._estimate_levels(position, quote)

        # 8. 组装响应
        return self._compose_response(
            symbol=symbol,
            position=position,
            conflict=conflict,
            phases=phases,
            quote=quote,
            buy_signal=buy_signal,
            alert_signal=alert_signal,
            support_levels=support,
            resistance_levels=resistance,
        )

    # ------------------------------------------------------------------
    # 数据拉取（轻量封装，不阻断主流程）
    # ------------------------------------------------------------------
    def _get_position(
        self,
        symbol: str,
        *,
        account_id: Optional[int],
        cost_method: str,
    ) -> Dict[str, Any]:
        """从持仓快照取目标标的数据。"""
        try:
            from src.services.portfolio_service import PortfolioService
            svc = PortfolioService()
            snapshot = svc.get_portfolio_snapshot(
                account_id=account_id,
                cost_method=cost_method,
                include_realtime=True,
            )
            target_norm = symbol.strip().upper()
            total_mv = float(snapshot.get("total_market_value") or 0)
            for account in snapshot.get("accounts") or []:
                for pos in account.get("positions") or []:
                    pos_sym = str(pos.get("symbol") or "").strip().upper()
                    if pos_sym == target_norm or pos_sym.replace(".", "") == target_norm.replace(".", ""):
                        qty = float(pos.get("quantity") or 0)
                        avg_cost = float(pos.get("avg_cost") or 0)
                        last_price = float(pos.get("last_price") or 0)
                        mv = float(pos.get("market_value_base") or last_price * qty)
                        pnl = float(pos.get("unrealized_pnl_base") or 0)
                        pnl_pct = float(pos.get("unrealized_pnl_pct") or 0) if pos.get("unrealized_pnl_pct") is not None else (
                            (last_price - avg_cost) / avg_cost * 100 if avg_cost > 0 else 0.0
                        )
                        is_full = (total_mv > 0 and mv / total_mv >= 0.85)
                        return {
                            "symbol": pos_sym,
                            "stock_name": "",
                            "quantity": qty,
                            "avg_cost": avg_cost,
                            "current_price": last_price,
                            "market_value": mv,
                            "unrealized_pnl": pnl,
                            "unrealized_pnl_pct": pnl_pct,
                            "is_full_position": is_full,
                            "total_portfolio_mv": total_mv,
                            "found": True,
                        }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("get_position failed for %s: %s", symbol, exc)
        return {
            "symbol": symbol, "stock_name": "", "quantity": 0,
            "avg_cost": 0, "current_price": 0, "market_value": 0,
            "unrealized_pnl": 0, "unrealized_pnl_pct": 0,
            "is_full_position": False, "total_portfolio_mv": 0, "found": False,
        }

    def _get_latest_decision_signal(self, symbol: str) -> Optional[Dict[str, Any]]:
        """获取最新活跃的决策信号。"""
        try:
            from src.services.decision_signal_service import DecisionSignalService
            svc = DecisionSignalService()
            result = svc.get_latest_active(stock_code=symbol, limit=1)
            items = result.get("items") or []
            return items[0] if items else None
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("get_latest_decision_signal failed for %s: %s", symbol, exc)
            return None

    def _get_latest_alert_trigger(self, symbol: str) -> Optional[Dict[str, Any]]:
        """获取最近触发的告警记录。"""
        try:
            from src.storage import DatabaseManager
            db = DatabaseManager.get_instance()
            # 查询最近3天内针对该标的触发的告警
            cutoff = (datetime.utcnow() - timedelta(days=3)).isoformat()
            rows = db.session.execute(
                "SELECT * FROM alert_trigger_records "
                "WHERE stock_code = :code AND triggered_at > :cutoff "
                # 同一轮告警轮询会批量写入同刻记录，需 id 兜底，
                # 否则引用的「最近告警」可能不是最近那条。
                "ORDER BY triggered_at DESC, id DESC LIMIT 1",
                {"code": symbol.strip().upper(), "cutoff": cutoff},
            ).fetchall()
            if rows:
                row = rows[0]
                return dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("get_latest_alert_trigger failed for %s: %s", symbol, exc)
        return None

    def _get_realtime_quote(self, symbol: str) -> Dict[str, Any]:
        """获取实时行情。"""
        try:
            from data_provider import DataFetcherManager
            mgr = DataFetcherManager()
            quote_obj = mgr.get_realtime_quote(symbol)
            if quote_obj is None:
                return {}
            if isinstance(quote_obj, dict):
                return quote_obj
            return {
                "price": float(getattr(quote_obj, "price", 0) or 0),
                "change_pct": float(getattr(quote_obj, "change_pct", 0) or 0),
                "volume": float(getattr(quote_obj, "volume", 0) or 0),
                "name": getattr(quote_obj, "name", ""),
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("get_realtime_quote failed for %s: %s", symbol, exc)
            return {}

    # ------------------------------------------------------------------
    # 冲突分析
    # ------------------------------------------------------------------
    def _analyze_conflict(
        self,
        buy_signal: Optional[Dict[str, Any]],
        alert_signal: Optional[Dict[str, Any]],
        position: Dict[str, Any],
        quote: Dict[str, Any],
    ) -> Dict[str, Any]:
        """判断信号冲突类型并计算紧迫程度。"""
        has_crisis = bool(buy_signal and alert_signal)
        buy_action = str((buy_signal or {}).get("action") or "").lower()
        alert_severity = self._infer_alert_severity(alert_signal)

        urgency = "low"
        conflict_reason = ""
        timeframe_gap = ""

        if has_crisis:
            key = (buy_action, alert_severity)
            urgency, conflict_reason = _CONFLICT_MATRIX.get(
                key,
                ("medium", f"决策信号「{buy_action}」与短期告警冲突，需综合研判"),
            )
            timeframe_gap = "短期看空（告警触发），中期看多（分析信号）"
        elif alert_signal and not buy_signal:
            urgency = "high" if alert_severity == "critical" else "medium"
            conflict_reason = "无中期决策信号，但短期出现告警，以告警为准"
            timeframe_gap = "仅有短期告警信号"
        elif buy_signal and not alert_signal:
            urgency = "low"
            conflict_reason = "仅有中期买入信号，无短期告警，信号一致"
            timeframe_gap = "中期看多，无短期风险信号"

        pnl_pct = float(position.get("unrealized_pnl_pct") or 0)
        is_full = bool(position.get("is_full_position"))

        # 亏损 + 全仓 -> 提升紧迫度
        if pnl_pct <= -5 and is_full and urgency in ("medium", "low"):
            urgency = "high"
            conflict_reason += "；当前全仓且亏损超5%，风险加重"
        if pnl_pct <= -10 and is_full:
            urgency = "critical"
            conflict_reason += "；全仓亏损已超10%，风控优先"

        conflict_score = {"critical": 90, "high": 70, "medium": 45, "low": 20}.get(urgency, 30)

        return {
            "has_crisis": has_crisis,
            "buy_action": buy_action,
            "buy_action_label": _ACTION_LABELS.get(buy_action, buy_action),
            "alert_severity": alert_severity,
            "urgency_level": urgency,
            "urgency_label": _URGENCY_LABELS.get(urgency, urgency),
            "conflict_reason": conflict_reason,
            "conflict_score": conflict_score,
            "timeframe_gap": timeframe_gap,
            "is_full_position": is_full,
            "pnl_pct": pnl_pct,
        }

    def _infer_alert_severity(self, alert_signal: Optional[Dict[str, Any]]) -> str:
        """从告警记录推断严重度。"""
        if not alert_signal:
            return "none"
        sev = str((alert_signal.get("severity") or alert_signal.get("alert_type") or "")).lower()
        if sev in ("critical", "urgent_exit", "price_cross"):
            return "critical"
        if sev in ("warning", "price_change_percent", "volume_spike", "macd_cross"):
            return "warning"
        # 默认告警触发即 warning
        return "warning" if alert_signal else "none"

    # ------------------------------------------------------------------
    # 分阶段操盘方案
    # ------------------------------------------------------------------
    def _build_advisory_phases(
        self,
        conflict: Dict[str, Any],
        position: Dict[str, Any],
        quote: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """根据冲突紧迫度 + 持仓状态生成分阶段操作建议。"""
        urgency = conflict.get("urgency_level", "low")
        current_price = float(
            quote.get("price") or position.get("current_price") or 0
        )
        qty = float(position.get("quantity") or 0)
        avg_cost = float(position.get("avg_cost") or 0)

        stop_loss_price = round(current_price * 0.97, 2) if current_price > 0 else None
        target_price = round(avg_cost * 1.05, 2) if avg_cost > 0 else None  # 5%收回成本目标

        if urgency == "critical":
            return [
                {
                    "phase": 1,
                    "priority": "immediate",
                    "action": "reduce",
                    "ratio": 0.5,
                    "quantity_hint": round(qty * 0.5) if qty > 0 else None,
                    "target_price": None,
                    "condition": "立即执行（下一个可操作时机）",
                    "description": (
                        f"先减仓 50%（约{round(qty*0.5)}股），立即降低风险敞口。"
                        "全仓情况下须优先止血，不应等待反弹。"
                    ),
                },
                {
                    "phase": 2,
                    "priority": "conditional",
                    "action": "sell",
                    "ratio": 0.5,
                    "quantity_hint": round(qty * 0.5) if qty > 0 else None,
                    "target_price": stop_loss_price,
                    "condition": f"若价格跌至 {stop_loss_price} 以下，或次日低开超2%",
                    "description": (
                        f"触及止损价 {stop_loss_price}，清仓剩余底仓，"
                        "执行止损纪律，不带侥幸心理。"
                    ),
                },
                {
                    "phase": 3,
                    "priority": "optional",
                    "action": "monitor",
                    "ratio": 0,
                    "quantity_hint": None,
                    "target_price": None,
                    "condition": "3~5个交易日后复盘，趋势重新确立再评估",
                    "description": (
                        "离场后保持观察，等待中期分析逻辑重新得到市场确认"
                        "（如放量突破均线）再考虑重新介入，切勿追涨。"
                    ),
                },
            ]

        if urgency == "high":
            return [
                {
                    "phase": 1,
                    "priority": "immediate",
                    "action": "reduce",
                    "ratio": 0.3,
                    "quantity_hint": round(qty * 0.3) if qty > 0 else None,
                    "target_price": None,
                    "condition": "今日收盘前或明日早盘",
                    "description": (
                        f"减仓约 30%（约{round(qty*0.3)}股），"
                        "由全仓降至七成仓，缓解信号冲突带来的集中风险。"
                    ),
                },
                {
                    "phase": 2,
                    "priority": "conditional",
                    "action": "reduce",
                    "ratio": 0.4,
                    "quantity_hint": round(qty * 0.4) if qty > 0 else None,
                    "target_price": stop_loss_price,
                    "condition": f"若明日跌幅 > 2% 或价格跌破 {stop_loss_price}",
                    "description": (
                        "再减仓40%，保留三成底仓观察，"
                        "底仓作为重新介入的基础，不做T的前提是趋势未继续恶化。"
                    ),
                },
                {
                    "phase": 3,
                    "priority": "conditional",
                    "action": "add",
                    "ratio": 0.3,
                    "quantity_hint": round(qty * 0.3) if qty > 0 else None,
                    "target_price": target_price,
                    "condition": "短期告警解除（价格回到均线上方）且大盘无系统性风险",
                    "description": (
                        "信号恢复一致后，可择机分批加回至原有仓位，"
                        "目标收回成本并争取盈利。"
                    ),
                },
            ]

        if urgency == "medium":
            return [
                {
                    "phase": 1,
                    "priority": "conditional",
                    "action": "hold",
                    "ratio": 1.0,
                    "quantity_hint": None,
                    "target_price": None,
                    "condition": "维持当前仓位，但设置好止损价",
                    "description": (
                        f"暂维持持仓，但须在 {stop_loss_price} 设置硬止损。"
                        "若告警连续2日触发则升级为高紧迫操作。"
                    ),
                },
                {
                    "phase": 2,
                    "priority": "optional",
                    "action": "monitor",
                    "ratio": 0,
                    "quantity_hint": None,
                    "target_price": None,
                    "condition": "每日收盘后复盘告警状态",
                    "description": (
                        "持续追踪短期告警是否解除，"
                        "如连续触发需立即升级操作方案。"
                    ),
                },
            ]

        # low urgency
        return [
            {
                "phase": 1,
                "priority": "optional",
                "action": "hold",
                "ratio": 1.0,
                "quantity_hint": None,
                "target_price": target_price,
                "condition": "按中期分析信号操作，设置动态止盈",
                "description": (
                    "信号一致性较好，按中期买入逻辑持有。"
                    f"目标价 {target_price}，同时在 {stop_loss_price} 设置保护性止损。"
                ),
            },
        ]

    # ------------------------------------------------------------------
    # 辅助：支撑/压力位估算
    # ------------------------------------------------------------------
    def _estimate_levels(
        self,
        position: Dict[str, Any],
        quote: Dict[str, Any],
    ) -> Tuple[List[float], List[float]]:
        """简单估算支撑位和压力位（可后续接入技术指标服务）。"""
        current = float(quote.get("price") or position.get("current_price") or 0)
        avg_cost = float(position.get("avg_cost") or 0)
        if current <= 0:
            return [], []
        support = sorted({round(current * 0.97, 2), round(current * 0.95, 2)})
        resistance = sorted({
            round(avg_cost, 2) if avg_cost > current else round(current * 1.03, 2),
            round(current * 1.05, 2),
        })
        return support, resistance

    # ------------------------------------------------------------------
    # 组装最终响应
    # ------------------------------------------------------------------
    def _compose_response(
        self,
        *,
        symbol: str,
        position: Dict[str, Any],
        conflict: Dict[str, Any],
        phases: List[Dict[str, Any]],
        quote: Dict[str, Any],
        buy_signal: Optional[Dict[str, Any]],
        alert_signal: Optional[Dict[str, Any]],
        support_levels: List[float],
        resistance_levels: List[float],
    ) -> Dict[str, Any]:
        urgency = conflict.get("urgency_level", "low")
        current_price = float(quote.get("price") or position.get("current_price") or 0)
        avg_cost = float(position.get("avg_cost") or 0)
        stop_loss = round(current_price * 0.97, 2) if current_price > 0 else None
        stop_gain = round(avg_cost * 1.08, 2) if avg_cost > 0 else None

        # 跟踪频率建议
        tracking_freq_map = {
            "critical": "每5分钟监测一次，盘中实时关注",
            "high":     "每15分钟监测，收盘前必须复盘",
            "medium":   "每小时巡检，每日收盘后分析",
            "low":      "每日收盘后复盘即可",
        }

        # 一句话操盘总结
        headline_map = {
            "critical": "⚡ 信号严重冲突！建议立即减仓50%止血，并设置止损价强制离场",
            "high":     "🔴 信号冲突较强，今日减仓30%降低全仓风险，密切追踪",
            "medium":   "🟡 存在信号分歧，维持底仓但须严格执行止损纪律",
            "low":      "🟢 信号基本一致，按中期逻辑持有，设好动态止盈止损",
        }

        # 风险提示
        risk_warnings = []
        if conflict.get("is_full_position"):
            risk_warnings.append("⚠️ 当前处于全仓状态，任何反向波动将放大亏损，建议适度降低仓位")
        pnl_pct = float(conflict.get("pnl_pct") or 0)
        if pnl_pct <= -5:
            risk_warnings.append(f"⚠️ 当前浮亏 {abs(pnl_pct):.1f}%，超过5%警戒线，需防止亏损扩大")
        if conflict.get("has_crisis"):
            risk_warnings.append("⚠️ 系统出现矛盾信号（中期看多 vs 短期告警），请以短期告警为优先止损依据")
        risk_warnings.append("⚠️ 本建议基于技术面分析，不构成投资建议，请结合自身风险承受能力决策")

        return {
            "symbol": symbol,
            "stock_name": quote.get("name") or position.get("stock_name") or symbol,
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "position": {
                "quantity": position.get("quantity", 0),
                "avg_cost": position.get("avg_cost", 0),
                "current_price": current_price,
                "unrealized_pnl": position.get("unrealized_pnl", 0),
                "unrealized_pnl_pct": position.get("unrealized_pnl_pct", 0),
                "market_value": position.get("market_value", 0),
                "is_full_position": conflict.get("is_full_position", False),
            },
            "signal_conflict": {
                "has_crisis": conflict.get("has_crisis", False),
                "buy_signal_action": conflict.get("buy_action"),
                "buy_signal_action_label": conflict.get("buy_action_label"),
                "buy_signal_summary": (buy_signal or {}).get("reason") or (buy_signal or {}).get("risk_summary"),
                "buy_signal_created_at": (buy_signal or {}).get("createdAt") or (buy_signal or {}).get("created_at"),
                "alert_severity": conflict.get("alert_severity", "none"),
                "alert_trigger_at": (alert_signal or {}).get("triggered_at"),
                "alert_message": (alert_signal or {}).get("message") or (alert_signal or {}).get("reason"),
                "conflict_reason": conflict.get("conflict_reason", ""),
                "conflict_score": conflict.get("conflict_score", 0),
                "timeframe_gap": conflict.get("timeframe_gap", ""),
                "urgency_level": urgency,
                "urgency_label": conflict.get("urgency_label", ""),
            },
            "advisory": {
                "urgency_level": urgency,
                "urgency_label": conflict.get("urgency_label", ""),
                "headline": headline_map.get(urgency, ""),
                "phases": phases,
                "stop_loss": stop_loss,
                "stop_gain": stop_gain,
                "t0_feasible": urgency not in ("critical",) and current_price > 0,
                "tracking_frequency": tracking_freq_map.get(urgency, "每日复盘"),
                "risk_warnings": risk_warnings,
            },
            "chart_data": {
                "support_levels": support_levels,
                "resistance_levels": resistance_levels,
                "avg_cost_line": avg_cost if avg_cost > 0 else None,
                "stop_loss_line": stop_loss,
            },
        }
