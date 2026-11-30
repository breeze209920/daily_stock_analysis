# -*- coding: utf-8 -*-
"""
===================================
今日推荐服务 (Recommendation Service)
===================================

职责：
1. 三路动态候选池
   - 来源 A：用户当前持仓（PortfolioService）
   - 来源 B：当日 market_scan 精品扫描结果（daily_picks.json）
   - 来源 C：DuckDB 高动量股（dw_engine）
2. 合并去重后按 composite_score 排序，持仓股同分时优先
3. 从 KLinePredictor 获取 3 日/5 日推演数据
4. 提供生成结构化数据（供 API 使用）和发送 Markdown 通知的功能
"""

import logging
from typing import Any, Dict, List

from data_provider.base import DataFetcherManager
from src.core.kline_predictor import KLinePredictor
from src.notification import NotificationService
from src.services.quant_screening_service import QuantScreeningService
from src.services.recommendation_ledger import backfill_recommendation_outcomes, persist_recommendations

logger = logging.getLogger(__name__)


# ─────────────────────── 候选池构建 ───────────────────────

def _get_portfolio_codes() -> List[Dict[str, str]]:
    """
    来源 A：从用户当前持仓获取股票代码。
    返回格式：[{"code": "600519", "name": "贵州茅台", "is_holding": True}]
    """
    try:
        from src.services.portfolio_service import PortfolioService
        svc = PortfolioService()
        snapshot = svc.get_portfolio_snapshot(include_realtime=False)
        codes = []
        for account in snapshot.get("accounts", []):
            for pos in account.get("positions", []):
                qty = pos.get("quantity", 0)
                if qty <= 0:
                    continue
                raw_code = pos.get("symbol", "")
                # 标准化：去掉市场后缀（.SH/.SZ）
                code = raw_code.split(".")[0].upper()
                if not code:
                    continue
                codes.append({
                    "code": code,
                    "name": pos.get("name", code),
                    "is_holding": True,
                })
        if codes:
            logger.info(f"[Recommendation] 持仓候选池: {len(codes)} 只")
        return codes
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning(f"[Recommendation] 获取持仓失败，跳过: {e}")
        return []


def _get_scan_codes() -> List[Dict[str, Any]]:
    """
    来源 B：读取当日 market_scan 精品扫描结果。
    返回格式含已有评分，可直接复用。
    """
    try:
        from src.services.market_scan_service import get_cached_picks
        picks = get_cached_picks()
        if not picks:
            return []
        all_picks = picks.get("yaogu", []) + picks.get("steady", [])
        result = []
        for p in all_picks:
            code = str(p.get("code", "")).split(".")[0].upper()
            if not code:
                continue
            result.append({
                "code": code,
                "name": p.get("name", code),
                "is_holding": False,
                # 直接带入已有评分
                "prefetch_score": p.get("score", 0),
                "prefetch_reason": p.get("pick_reason", p.get("reason", "")),
                "prefetch_price": p.get("price", 0.0),
                "prefetch_pick_type": p.get("pick_type", ""),
            })
        if result:
            logger.info(f"[Recommendation] market_scan 候选池: {len(result)} 只")
        return result
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning(f"[Recommendation] 读取 market_scan 缓存失败，跳过: {e}")
        return []


def _get_duckdb_codes(data_manager: DataFetcherManager) -> List[Dict[str, str]]:
    """
    来源 C：DuckDB 高动量股。
    """
    try:
        from src.data.data_warehouse_sync import dw_engine
        df_pool = dw_engine.query_high_momentum_stocks(min_vol_ratio=1.5)
        if df_pool is not None and not df_pool.empty:
            codes = []
            for code in df_pool["code"].tolist():
                code_str = str(code).split(".")[0].upper()
                name = data_manager.get_stock_name(code_str, allow_realtime=False) or code_str
                codes.append({"code": code_str, "name": name, "is_holding": False})
            if codes:
                logger.info(f"[Recommendation] DuckDB 候选池: {len(codes)} 只")
            return codes
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning(f"[Recommendation] DuckDB 候选池不可用，跳过: {e}")
    return []


def _build_candidate_pool(data_manager: DataFetcherManager) -> List[Dict[str, Any]]:
    """
    合并三路候选池，去重，持仓股打标。
    持仓股优先：持仓状态会在评分后排序时给予加权。
    """
    portfolio = _get_portfolio_codes()
    scan = _get_scan_codes()
    duckdb = _get_duckdb_codes(data_manager)

    # 以 code 为 key 合并，持仓标记不能被覆盖
    seen: Dict[str, Dict[str, Any]] = {}

    for item in portfolio:
        code = item["code"]
        seen[code] = {**item, "is_holding": True}

    for item in scan:
        code = item["code"]
        if code in seen:
            # 保留持仓状态，补充预扫描评分
            seen[code].update({
                k: v for k, v in item.items()
                if k.startswith("prefetch_") and k not in seen[code]
            })
        else:
            seen[code] = item

    for item in duckdb:
        code = item["code"]
        if code not in seen:
            seen[code] = item

    result = list(seen.values())
    logger.info(f"[Recommendation] 合并候选池共 {len(result)} 只（去重后）")
    return result


# ─────────────────────── 主服务 ───────────────────────

class RecommendationService:
    def __init__(self):
        self.screening_service = QuantScreeningService()
        self.predictor = KLinePredictor()
        self.data_manager = DataFetcherManager()

    def generate_daily_recommendation(self) -> Dict[str, Any]:
        """
        生成今日股票推荐的结构化字典。

        候选池 = 用户持仓 + market_scan 精品扫描 + DuckDB 高动量，
        经量化评分后取 Top 3，持仓股同分时优先。
        """
        # ── 1. 构建候选池 ──
        candidates = _build_candidate_pool(self.data_manager)

        # ── 1.1 获取大盘与 Playbook 环境定调 ──
        # 1.1 大盘极度弱势门禁（v3.7 引入）：若大盘情绪分极低，降低推荐期望
        market_sentiment_score = None
        is_extreme_bear = False
        is_market_defensive = False
        try:
            from src.services.pre_market_playbook_service import PreMarketPlaybookService
            pb_data = PreMarketPlaybookService().get_latest_playbook()
            pb_tone = pb_data.get("market_tone", "")
            if pb_tone in ["bearish", "cautious", "extreme_bearish"] or pb_data.get("min_cash_ratio", 30) >= 40:
                is_market_defensive = True
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("日历获取失败（跳过）")
            pass

        # 读取大盘情绪分（用于推荐风险标注和概率折减）
        try:
            from src.services.stock_value_service import StockValueService
            market_sentiment_score = StockValueService.get_latest_market_sentiment()
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("日历获取失败（跳过）")
            pass

        # 大盘极弱势门禁：情绪分 < 35 时推荐数量上限降为 1 并强制风险标注
        _MARKET_BEAR_GATE = float(__import__("os").getenv("MARKET_GATE_BEAR_THRESHOLD", "35.0"))
        is_extreme_bear = (market_sentiment_score is not None and market_sentiment_score < _MARKET_BEAR_GATE)

        # ── 2. 评分 ──
        scored: List[Dict[str, Any]] = []
        for cand in candidates:
            code = cand["code"]
            is_holding = cand.get("is_holding", False)

            # market_scan 预扫描评分：仅当评分足够新鲜（< 6小时）时复用，
            # 否则强制重新评分——避免盘中行情大幅变化后仍使用过时的历史评分
            _PREFETCH_STALE_SECONDS = 6 * 3600
            prefetch_score = cand.get("prefetch_score", 0)
            prefetch_ts = cand.get("prefetch_ts")  # market_scan 写入时间戳（可选）
            import time as _time
            prefetch_fresh = (
                prefetch_score > 0
                and prefetch_ts is not None
                and (_time.time() - float(prefetch_ts)) < _PREFETCH_STALE_SECONDS
            )
            if prefetch_fresh:
                c_score = float(prefetch_score)
                scored.append({
                    "code": code,
                    "name": cand.get("name", code),
                    "composite_score": c_score,
                    "price": float(cand.get("prefetch_price", 0.0)),
                    "reason": cand.get("prefetch_reason", ""),
                    "is_holding": is_holding,
                })
                continue

            # 其余候选走量化评分
            try:
                score_data = self.screening_service._evaluate_stock_4d(code)
                _rec_threshold = float(__import__("os").getenv("QUANT_COMPOSITE_THRESHOLD", "68")) - 10
                if score_data and score_data["composite_score"] > _rec_threshold:
                    scored.append({
                        **score_data,
                        "is_holding": is_holding,
                    })
                elif is_holding:
                    # 持仓股即使分数未达阈值，也保留（但以较低分入池）
                    scored.append({
                        "code": code,
                        "name": cand.get("name", code),
                        "composite_score": score_data["composite_score"] if score_data else 50.0,
                        "price": cand.get("prefetch_price", 0.0),
                        "reason": "当前持仓标的，建议结合行情决策。",
                        "is_holding": True,
                    })
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug(f"[Recommendation] {code} 评分失败: {e}")
                if is_holding:
                    scored.append({
                        "code": code,
                        "name": cand.get("name", code),
                        "composite_score": 50.0,
                        "price": 0.0,
                        "reason": "当前持仓标的，评分数据暂时不可用。",
                        "is_holding": True,
                    })

        if not scored:
            logger.warning("[Recommendation] 候选池为空，无法生成推荐")
            return {
                "market_overview": "当前无法获取有效候选标的，建议稍后刷新或配置持仓数据。",
                "stocks": [],
                "risk_warning": "股市有风险，投资需谨慎。",
                "candidate_pool_size": 0,
                "source": "empty",
            }

        # ── 3. 排序与弱势市防御自适应加权 ──
        def _compute_ranking_score(item: Dict[str, Any]) -> float:
            base_score = float(item.get("composite_score", 50.0))
            if item.get("is_holding"):
                base_score += 3.0
            # 弱势防御市：高股息/电力/银行/中字头防御品种给予自适应加权 (+6.0)
            if is_market_defensive:
                name = item.get("name", "")
                if any(k in name for k in ["银行", "电力", "石油", "石化", "平安", "电信", "移动", "中特估", "煤炭", "红利", "长江", "国投"]):
                    base_score += 6.0
            return base_score

        scored.sort(key=_compute_ranking_score, reverse=True)
        # 极熊市门禁：大盘情绪分 < 阈值时最多保留 1 只推荐
        max_recs = 1 if is_extreme_bear else 3
        top_candidates = scored[:max_recs]

        # 尝试从 PredictionVerificationService 获取真实命中率（3日口径）
        _real_hit_rates: Dict[str, float] = {}
        try:
            from src.services.prediction_verification_service import PredictionVerificationService
            pv_svc = PredictionVerificationService()
            for cand in top_candidates:
                hr = pv_svc.get_stock_hit_rate(cand["code"], horizon=3)
                if hr is not None:
                    _real_hit_rates[cand["code"]] = float(hr)
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("市场状态读取失败（跳过）")
            pass  # 台账未就绪时降级

        # ── 4. 拉 K 线，计算预测 ──
        from src.services.trend_forecast_service import _compute_up_probability
        _mkt_sent = market_sentiment_score  # 已在步骤 1.1 读取
        stocks = []
        for _i, cand in enumerate(top_candidates):
            code = cand["code"]
            try:
                klines, _ = self.data_manager.get_daily_data(code, days=60)
            except Exception as e:  # noqa: BLE001 - 注释说明：回退为有意设计（审计 H3 第五批）
                # 单只标的取数失败不能拖垮整单推荐：本函数评分循环与预测块都按标的兜底，
                # 唯独这处取数此前没有 try，任一只（如 603116 / 603937）全部数据源失败都会
                # 冒泡到 API 层变成 HTTP 500，整单推荐丢失。改为跳过该标的并告警。
                logger.warning(f"[Recommendation] {code} K 线获取失败，跳过该标的: {e}")
                continue

            prob_3d = 0.5
            prob_5d = 0.5
            inc_3d = "+0.0%"
            inc_5d = "+0.0%"
            # acc_rate 优先使用真实台账命中率，回退到置信度，最后降级为中性 0.6
            real_hr = _real_hit_rates.get(code)
            acc_rate = real_hr if real_hr is not None else 0.6
            reason = cand.get("reason", "")
            name = cand.get("name", code)
            price = float(cand.get("price", 0.0))

            if klines is not None and not klines.empty:
                price = float(klines["close"].iloc[-1])

            if klines is not None and not klines.empty and len(klines) >= 30:
                try:
                    # 5 天预测
                    paths_5d = self.predictor.project_paths(
                        klines, pred_len=5, apply_price_limit=True, stock_code=code
                    )
                    base_5d = paths_5d.get("base")
                    sig = paths_5d.get("signal", {})
                    if base_5d is not None and not base_5d.empty:
                        close_val = base_5d["close"].iloc[-1]
                        pct_5d = ((close_val / (price or 1)) - 1.0) * 100
                        inc_5d = f"{'+' if pct_5d > 0 else ''}{pct_5d:.1f}%"
                        # 使用新版概率公式（含大盘情绪折减）
                        prob_5d = _compute_up_probability(
                            score=float(sig.get("score", 50)),
                            action=sig.get("action", "hold"),
                            trade_mode=sig.get("trade_mode", "range_bound"),
                            rr_ratio=float(sig.get("rr_ratio") or 0.0),
                            base_change_pct=pct_5d,
                            market_sentiment=_mkt_sent,
                        ) / 100.0
                        # acc_rate 仅在无台账时使用置信度（有台账优先台账）
                        if real_hr is None:
                            acc_rate = sig.get("confidence", 60.0) / 100.0

                    # 3 天预测
                    paths_3d = self.predictor.project_paths(
                        klines, pred_len=3, apply_price_limit=True, stock_code=code
                    )
                    base_3d = paths_3d.get("base")
                    if base_3d is not None and not base_3d.empty:
                        close_val_3d = base_3d["close"].iloc[-1]
                        pct_3d = ((close_val_3d / (price or 1)) - 1.0) * 100
                        inc_3d = f"{'+' if pct_3d > 0 else ''}{pct_3d:.1f}%"
                        sig3 = paths_3d.get("signal", sig)
                        prob_3d = _compute_up_probability(
                            score=float(sig3.get("score", 50)),
                            action=sig3.get("action", "hold"),
                            trade_mode=sig3.get("trade_mode", "range_bound"),
                            rr_ratio=float(sig3.get("rr_ratio") or 0.0),
                            base_change_pct=pct_3d,
                            market_sentiment=_mkt_sent,
                        ) / 100.0

                    if sig.get("reason"):
                        reason = sig["reason"]
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug(f"[Recommendation] {code} K 线预测失败: {e}")

            stocks.append({
                "code": code,
                "name": name,
                "current_price": round(price, 2),
                "is_top_pick": False,          # 下方重新标记
                "predicted_3d_up_prob": prob_3d,
                "predicted_3d_increase": inc_3d,
                "predicted_5d_up_prob": prob_5d,
                "predicted_5d_increase": inc_5d,
                "confidence_interval": "90%",
                "accuracy_rate": round(min(0.95, max(0.05, acc_rate)), 3),
                "accuracy_rate_source": "ledger" if real_hr is not None else "model",
                "reason": reason or "综合技术面及量化评分优异。",
                "is_holding": cand.get("is_holding", False),
                "bear_market_warning": is_extreme_bear,  # 极熊市标记
            })

        # 按 3d 胜率二次排序，并标记最佳
        stocks.sort(key=lambda x: x["predicted_3d_up_prob"], reverse=True)
        if stocks:
            stocks[0]["is_top_pick"] = True


        # ── 5. 生成行情概览 ──
        top_score = top_candidates[0]["composite_score"] if top_candidates else 0
        holding_count = sum(1 for s in stocks if s.get("is_holding"))
        if top_score >= 75:
            market_context = "今日行情存在明显的高动量板块机会，量化模型筛选出综合评分优异的标的。"
        elif top_score >= 65:
            market_context = "今日行情显示出较强的分化特征，资金偏好向具备业绩确定性和高动量共振的板块集中。"
        else:
            market_context = "当前市场整体缺乏明显主线，建议控制仓位，关注具备防御属性的个股。"

        if holding_count > 0:
            market_context += f"（含 {holding_count} 只持仓股，可考虑加仓或持有）"

        result = {
            "market_overview": market_context,
            "stocks": stocks,
            "risk_warning": (
                "股市有风险，投资需谨慎。"
                "本推荐基于历史数据和量化模型生成，不构成绝对投资建议。"
                "请结合自身风险承受能力独立决策。"
            ),
            "candidate_pool_size": len(scored),
            "source": "portfolio+scan" if holding_count > 0 else "scan",
        }
        # 推荐-命中台账：当日落库（幂等），到期后由 backfill 结算验证
        try:
            persist_recommendations(result)
        except Exception as exc:  # noqa: BLE001 - 台账失败不影响推荐主流程
            logger.warning("[Recommendation] 台账落库失败: %s", exc)
        return result

    def push_daily_recommendation_scheduled(self, notify: bool = True) -> Dict[str, Any]:
        """
        供定时任务调用的方法：获取推荐，格式化成 Markdown，并通过通知系统推送。
        """
        logger.info("[RecommendationService] 开始执行自动推荐推送...")
        try:
            backfill_recommendation_outcomes()
        except Exception as exc:  # noqa: BLE001 - 台账结算失败不阻断推送
            logger.warning("[Recommendation] 台账结算失败: %s", exc)
        result = self.generate_daily_recommendation()

        if not notify:
            return result

        lines = ["# 👑 今日最佳买入推荐", "", f"**行情概览**：{result['market_overview']}", ""]

        for stock in result["stocks"]:
            is_top = stock.get("is_top_pick", False)
            is_holding = stock.get("is_holding", False)
            icon = "👑 " if is_top else "🔹 "
            holding_tag = " 🏠持仓" if is_holding else ""
            lines.append(f"### {icon}{stock['name']}{holding_tag} ({stock['code']})")
            lines.append(f"- **现价**: ¥{stock['current_price']:.2f}")
            p3 = stock["predicted_3d_up_prob"] * 100
            p5 = stock["predicted_5d_up_prob"] * 100
            acc = stock["accuracy_rate"] * 100
            lines.append(f"- **3日预测**: {stock['predicted_3d_increase']} (胜率: {p3:.0f}%)")
            lines.append(f"- **5日预测**: {stock['predicted_5d_increase']} (胜率: {p5:.0f}%)")
            lines.append(f"- **模型信心**: {acc:.1f}%")
            lines.append(f"- **推荐逻辑**: {stock['reason']}")
            lines.append("")

        lines += ["---", f"*{result['risk_warning']}*"]
        markdown_text = "\n".join(lines)

        notifier = NotificationService(source_message="RECOMMENDATION_SCHEDULE")
        if notifier.is_available():
            sent = notifier.send(markdown_text, route_type="report")
            logger.info("[RecommendationService] 推送%s" % ("成功" if sent else "失败"))
        else:
            logger.info("[RecommendationService] 通知通道不可用，跳过推送。")

        return result


def run_recommendation_push_scheduled(notify: bool = True):
    svc = RecommendationService()
    svc.push_daily_recommendation_scheduled(notify=notify)
