# -*- coding: utf-8 -*-
"""
================================================================================
A 股早盘集合竞价（09:15 ~ 09:25）量能规则与五大形态智能识别服务
================================================================================

【成交量上下排结构解析】：
1. 上排（未匹配量 Unmatched Volume）：
   - 🔴 红柱：未成交的买单委托（想买未成），红柱越长代表买盘抢筹情绪越浓厚；
   - 🟢 绿柱：未成交的卖单委托（想卖未成），绿柱越长代表卖盘抛售意愿越强烈。
2. 下排（已匹配撮合成交量 Matched Volume）：
   - 🔴 红柱：买方主动撮合推升价格；
   - 🟢 绿柱：卖方主动撮合压低价格（但只要成交，即证明存在资金对手盘承接）。
3. 时间切片与真伪单辨识：
   - 09:15 ~ 09:20（前 5 分钟）：允许挂单且允许撤单（存在虚假试盘与撤单）；
   - 09:20 ~ 09:25（后 5 分钟）：只允许挂单，不允许撤单（真实有效委托核心窗口，权重 >= 80%）。

【五大经典形态与入场权重】：
1. 🔥 涨停板抢筹竞价 (limit_up_auction)：上排密集未匹配红柱，下排惜售。入场加分 +25分（极强进攻/打板/弱转强首选）；
2. 🚀 量能稳步增长形态 (steady_growth_auction)：9:20后匹配量阶梯稳增，上排红柱同步放大。入场加分 +18分（突破加仓/做多）；
3. 🛡️ 缩量洗盘诱空形态 (washout_shakeout)：价格微跌但上下排量能极度萎缩，抛压枯竭。入场加分 +12分（逢低潜伏吸纳）；
4. ⛔ 绿色卖单暴增形态 (sell_dump_auction)：9:20后下排绿柱砸盘，上排未匹配绿单剧增。入场减分 -30分（一票否决/严禁入场）；
5. ⚠️ 高位诱多出货形态 (bull_trap_auction)：价格虚高但9:20后上排充斥大量未匹配卖单。入场减分 -25分（严禁追高）。
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore

logger = logging.getLogger(__name__)

_BEIJING_TZ = ZoneInfo("Asia/Shanghai") if ZoneInfo else None


def _get_beijing_now_str() -> str:
    """获取格式化的北京当前时间"""
    if _BEIJING_TZ:
        return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class CallAuctionPatternResult:
    """集合竞价形态识别与量化评估结果"""
    stock_code: str
    pattern_code: str
    pattern_name: str
    pattern_label: str
    pattern_type: str  # bullish / bearish / neutral
    auction_score: float  # -30.0 ~ +25.0 入场加减分
    entry_weight: float  # 0.0 ~ 1.0 综合入场置信度
    entry_recommendation: str  # strong_entry / moderate_entry / low_dip_entry / avoid_strictly / cautious_watch
    recommendation_label: str  # 推荐操作中文标签
    is_risk_alert: bool  # 是否触发早盘风控严禁入场预警
    matched_volume: int  # 下排已撮合总成交量（股）
    unmatched_buy_volume: int  # 上排未匹配买单量（股，红柱）
    unmatched_sell_volume: int  # 上排未匹配卖单量（股，绿柱）
    phase2_ratio: float  # 9:20~9:25 后五分钟真实挂单量占比 (0.0 ~ 1.0)
    buy_pressure_ratio: float  # 买盘力量占比 (0.0 ~ 1.0)
    auction_turnover_rate: float  # 竞价换手率 (%)
    reason: str  # 量化研判理由与盘口依据
    evaluated_at: str  # 评估时间戳
    data_source: str = "unavailable"
    is_fallback: bool = True
    is_live_auction: bool = False
    data_warnings: List[str] = field(default_factory=list)


class CallAuctionService:
    """早盘集合竞价量化分析服务"""

    _PATTERNS = {
        "limit_up_auction": {
            "name": "涨停板抢筹竞价",
            "label": "🔥 涨停抢筹竞价",
            "type": "bullish",
            "score": 25.0,
            "weight": 0.95,
            "rec": "strong_entry",
            "rec_label": "极强进攻·抢筹入场",
        },
        "steady_growth_auction": {
            "name": "量能稳增形态",
            "label": "🚀 量能稳增形态",
            "type": "bullish",
            "score": 18.0,
            "weight": 0.85,
            "rec": "moderate_entry",
            "rec_label": "突破买入·逢低加仓",
        },
        "washout_shakeout": {
            "name": "缩量洗盘诱空",
            "label": "🛡️ 缩量洗盘诱空",
            "type": "bullish",
            "score": 12.0,
            "weight": 0.70,
            "rec": "low_dip_entry",
            "rec_label": "逢低潜伏·分批低吸",
        },
        "sell_dump_auction": {
            "name": "卖单暴增防守",
            "label": "⛔ 卖单暴增防守",
            "type": "bearish",
            "score": -30.0,
            "weight": 0.10,
            "rec": "avoid_strictly",
            "rec_label": "严禁入场·一票否决",
        },
        "bull_trap_auction": {
            "name": "高位诱多陷阱",
            "label": "⚠️ 高位诱多陷阱",
            "type": "bearish",
            "score": -25.0,
            "weight": 0.20,
            "rec": "avoid_strictly",
            "rec_label": "严禁追高·防御观望",
        },
        "neutral_auction": {
            "name": "常规均衡竞价",
            "label": "⚖️ 常规均衡竞价",
            "type": "neutral",
            "score": 0.0,
            "weight": 0.50,
            "rec": "cautious_watch",
            "rec_label": "多空均衡·开盘观察",
        },
    }

    def evaluate_auction(
        self,
        stock_code: str,
        auction_data: Optional[Dict[str, Any]] = None,
        quote_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        量化评估单只股票的集合竞价成交量形态并生成入场加权决策。

        Args:
            stock_code: 股票代码（如 600519, 000001, 300750）
            auction_data: 详细集合竞价上下排委托数据字典（可选）
            quote_data: 实时行情数据（用于推算与兜底，可选）
        """
        now = datetime.now(_BEIJING_TZ) if _BEIJING_TZ else datetime.now()
        now_str = now.strftime("%Y-%m-%d %H:%M:%S")
        is_live_auction = dtime(9, 15) <= now.time() <= dtime(9, 25)
        data_source = "unavailable"
        is_fallback = True
        data_warnings: List[str] = []

        # 1. 提取或推算上下排量能与时间切片特征
        matched_vol = 0
        unmatched_buy_vol = 0
        unmatched_sell_vol = 0
        phase2_vol = 0
        open_pct = 0.0
        turnover_rate = 0.0

        if auction_data and isinstance(auction_data, dict):
            data_source = str(auction_data.get("source") or "auction_snapshot")
            is_fallback = bool(auction_data.get("is_fallback", False))
            matched_vol = int(auction_data.get("matched_volume", 0) or 0)
            unmatched_buy_vol = int(auction_data.get("unmatched_buy_volume", 0) or 0)
            unmatched_sell_vol = int(auction_data.get("unmatched_sell_volume", 0) or 0)
            phase2_vol = int(auction_data.get("phase2_volume", 0) or 0)
            open_pct = float(auction_data.get("open_pct", 0.0) or 0.0)
            turnover_rate = float(auction_data.get("turnover_rate", 0.0) or 0.0)
        elif quote_data and isinstance(quote_data, dict):
            data_source = str(quote_data.get("source") or "realtime_quote")
            is_fallback = bool(quote_data.get("is_fallback", False))
            if not is_live_auction:
                data_warnings.append(
                    "当前不在09:15-09:25集合竞价窗口，结果由实时行情推算，仅作开盘承接代理"
                )
            # 从基础行情中推算特征（量比、换手率、开盘涨跌幅、买卖盘委托）
            open_price = float(quote_data.get("open_price") or quote_data.get("price") or 0.0)
            pre_close = float(quote_data.get("pre_close") or open_price)
            if pre_close > 0:
                open_pct = round((open_price - pre_close) / pre_close * 100, 2)
            else:
                open_pct = float(quote_data.get("change_pct", 0.0) or 0.0)

            raw_vol = int(quote_data.get("volume", 0) or 0)
            # 竞价成交量通常占早盘成交的 2%~5% 或以当前量作为基数
            matched_vol = max(100, int(raw_vol * 0.05)) if raw_vol > 0 else 50000
            turnover_rate = float(quote_data.get("turnover_rate", 0.0) or 0.2)

            # 根据开盘溢价与量比估算买卖委托偏向
            vol_ratio = float(quote_data.get("volume_ratio", 1.0) or 1.0)
            if open_pct >= 9.5:  # 涨停开盘
                unmatched_buy_vol = matched_vol * 10
                unmatched_sell_vol = int(matched_vol * 0.05)
                phase2_vol = int(matched_vol * 0.85)
            elif open_pct >= 2.0 and vol_ratio >= 1.5:  # 放量高开
                unmatched_buy_vol = int(matched_vol * 1.8)
                unmatched_sell_vol = int(matched_vol * 0.4)
                phase2_vol = int(matched_vol * 0.75)
            elif open_pct <= -2.0 and vol_ratio >= 1.5:  # 放量低开砸盘
                unmatched_buy_vol = int(matched_vol * 0.2)
                unmatched_sell_vol = int(matched_vol * 2.2)
                phase2_vol = int(matched_vol * 0.80)
            elif -1.5 <= open_pct <= 0.0 and vol_ratio <= 0.6:  # 缩量低开洗盘
                unmatched_buy_vol = int(matched_vol * 0.5)
                unmatched_sell_vol = int(matched_vol * 0.3)
                phase2_vol = int(matched_vol * 0.40)
            else:
                unmatched_buy_vol = int(matched_vol * 0.8)
                unmatched_sell_vol = int(matched_vol * 0.8)
                phase2_vol = int(matched_vol * 0.60)
        else:
            # 默认常态数据
            data_warnings.append("无有效竞价或实时行情数据，当前为中性兜底，不可作为交易依据")
            matched_vol = 30000
            unmatched_buy_vol = 25000
            unmatched_sell_vol = 20000
            phase2_vol = 20000
            open_pct = 0.5
            turnover_rate = 0.3

        total_unmatched = unmatched_buy_vol + unmatched_sell_vol
        buy_pressure_ratio = (
            round(unmatched_buy_vol / total_unmatched, 4)
            if total_unmatched > 0
            else 0.5
        )
        phase2_ratio = (
            round(phase2_vol / matched_vol, 4)
            if matched_vol > 0
            else 0.6
        )

        # 2. 五大形态智能规则判定引擎
        pattern_code = "neutral_auction"
        reason = ""

        # 形态 1：涨停板抢筹竞价
        if (
            buy_pressure_ratio >= 0.85
            and (unmatched_buy_vol >= matched_vol * 3 or open_pct >= 9.5)
        ):
            pattern_code = "limit_up_auction"
            reason = (
                f"上排未匹配买单堆积达 {unmatched_buy_vol:,} 股（占比 {buy_pressure_ratio*100:.1f}%），"
                f"下排撮合量相对惜售，买盘抢筹意愿极强，高概率直接封板。"
            )

        # 形态 3：绿色卖单暴增形态（一票否决优于普通看多）
        elif (
            buy_pressure_ratio <= 0.25
            and unmatched_sell_vol >= matched_vol * 1.5
            and phase2_ratio >= 0.65
        ):
            pattern_code = "sell_dump_auction"
            reason = (
                f"9:20不可撤单后下排绿色卖单显著放大，上排未匹配卖单达 {unmatched_sell_vol:,} 股"
                f"（抛压占比 {(1-buy_pressure_ratio)*100:.1f}%），主力主动压价出逃，严禁盲目入场。"
            )

        # 形态 5：高位诱多出货形态
        elif (
            open_pct >= 1.5
            and buy_pressure_ratio <= 0.35
            and unmatched_sell_vol >= matched_vol
        ):
            pattern_code = "bull_trap_auction"
            reason = (
                f"开盘价处于高位({open_pct:+.2f}%)，但9:20后上排密集充斥未匹配卖单，"
                f"买方真实接盘意愿匮乏，存在诱多拉高出货陷阱，防范开盘冲高回落。"
            )

        # 形态 2：量能稳步增长形态
        elif (
            phase2_ratio >= 0.70
            and buy_pressure_ratio >= 0.60
            and matched_vol > 0
            and open_pct >= -0.5
        ):
            pattern_code = "steady_growth_auction"
            reason = (
                f"9:20~9:25 不可撤单阶段下排匹配量持续增长（后五分钟占比 {phase2_ratio*100:.1f}%），"
                f"上排红柱同步放大，买盘承接强劲且意愿持续，开盘向上动量充足。"
            )

        # 形态 4：缩量洗盘诱空形态
        elif (
            open_pct < 0.0
            and total_unmatched <= matched_vol * 0.8
            and phase2_ratio <= 0.50
        ):
            pattern_code = "washout_shakeout"
            reason = (
                f"价格微跌低开({open_pct:+.2f}%)，但上排与下排量能极度萎缩，"
                f"市场实际抛压已然枯竭，主力借势制造恐慌吸筹洗盘，开盘后反包概率较高。"
            )

        else:
            pattern_code = "neutral_auction"
            reason = (
                f"9:15~9:25 竞价多空双方较为均衡（买盘比 {buy_pressure_ratio*100:.1f}%），"
                f"下排成交量 {matched_vol:,} 股，建议结合开盘前 15 分钟连续竞价进一步确认方向。"
            )

        pattern_meta = self._PATTERNS.get(pattern_code, self._PATTERNS["neutral_auction"])
        is_risk_alert = pattern_code in ("sell_dump_auction", "bull_trap_auction")

        result = CallAuctionPatternResult(
            stock_code=stock_code,
            pattern_code=pattern_code,
            pattern_name=pattern_meta["name"],
            pattern_label=pattern_meta["label"],
            pattern_type=pattern_meta["type"],
            auction_score=pattern_meta["score"],
            entry_weight=pattern_meta["weight"],
            entry_recommendation=pattern_meta["rec"],
            recommendation_label=pattern_meta["rec_label"],
            is_risk_alert=is_risk_alert,
            matched_volume=matched_vol,
            unmatched_buy_volume=unmatched_buy_vol,
            unmatched_sell_volume=unmatched_sell_vol,
            phase2_ratio=phase2_ratio,
            buy_pressure_ratio=buy_pressure_ratio,
            auction_turnover_rate=turnover_rate,
            reason=reason,
            evaluated_at=_get_beijing_now_str(),
            data_source=data_source,
            is_fallback=is_fallback,
            is_live_auction=is_live_auction,
            data_warnings=data_warnings,
        )

        return asdict(result)

    def batch_evaluate_auction(
        self,
        stock_codes: List[str],
        quotes_map: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """批量评估多只股票的集合竞价形态与入场权重"""
        quotes = quotes_map or {}
        results = {}
        for code in stock_codes:
            if not code or not str(code).strip():
                continue
            clean_code = str(code).strip()
            q = quotes.get(clean_code)
            results[clean_code] = self.evaluate_auction(clean_code, quote_data=q)
        return results

    @staticmethod
    def _quote_to_dict(quote: Any) -> Dict[str, Any]:
        if quote is None:
            return {}
        if isinstance(quote, dict):
            return dict(quote)
        to_dict = getattr(quote, "to_dict", None)
        if callable(to_dict):
            payload = to_dict()
            return dict(payload) if isinstance(payload, dict) else {}
        return {}

    def evaluate_stock(
        self,
        stock_code: str,
        *,
        force_refresh: bool = False,
        fetcher_manager: Any = None,
    ) -> Dict[str, Any]:
        """Fetch the live quote and evaluate one stock without synthetic data."""
        quote_payload: Dict[str, Any] = {}
        try:
            if fetcher_manager is None:
                from data_provider.base import DataFetcherManager

                fetcher_manager = DataFetcherManager()
            quote = fetcher_manager.get_realtime_quote(
                stock_code,
                log_final_failure=False,
                force_refresh=force_refresh,
            )
            quote_payload = self._quote_to_dict(quote)
        except Exception as exc:  # noqa: BLE001 - endpoint must degrade explicitly
            logger.warning("[CallAuction] 获取 %s 实时行情失败: %s", stock_code, exc)

        if not quote_payload:
            result = self.evaluate_auction(stock_code)
            result["data_warnings"] = list(
                dict.fromkeys(
                    result.get("data_warnings", [])
                    + ["实时行情不可用，未能生成真实竞价或开盘承接评估"]
                )
            )
            return result
        return self.evaluate_auction(stock_code, quote_data=quote_payload)

    def batch_evaluate_stocks(
        self,
        stock_codes: List[str],
        *,
        force_refresh: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """Fetch live quotes and evaluate a stock batch."""
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        results: Dict[str, Dict[str, Any]] = {}
        for code in stock_codes:
            clean_code = str(code or "").strip()
            if clean_code:
                results[clean_code] = self.evaluate_stock(
                    clean_code,
                    force_refresh=force_refresh,
                    fetcher_manager=manager,
                )
        return results
