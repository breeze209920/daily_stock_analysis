"""计划买入价与最新现价的触发判断。

跟随计划在清单里给出的 ``buy_price`` 是「预测最低 + 容差」算出来的计划价。
下单瞬间如果现价已经更低，继续按计划价挂限价会让实际成交价白白高出这段差价，
因此这里先做一次价格比对：

- 现价 < 计划价且偏离在阈值内 → 用更低的现价作为执行价；
- 现价 ≥ 计划价 → 沿用计划价（限价单不会追高）；
- 现价低于计划价超过阈值 → 视为瞬时异常跳水，放弃替换、沿用计划价。

阈值只影响「是否采用更低现价」，不改变跟随计划自身的资金、整手、目标日等校验。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

logger = logging.getLogger(__name__)

#: 现价低于计划价超过该百分比时判定为异常低价，不触发替换
DEFAULT_GUARD_PCT = float(os.getenv("SIM_FOLLOW_PRICE_GUARD_PCT", "5.0") or 5.0)
#: 价格比较的容差，避免浮点误差把「相等」判成「更低」
_EPS = 1e-6


@dataclass(frozen=True)
class BuyPriceDecision:
    """一次买入价比对的结果，可直接序列化进跟随快照。"""

    planned_price: float
    market_price: float
    executed_price: float
    adjusted: bool
    guarded: bool
    deviation_pct: float
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "planned_price": round(self.planned_price, 2),
            "market_price": round(self.market_price, 2),
            "executed_price": round(self.executed_price, 2),
            "adjusted": self.adjusted,
            "guarded": self.guarded,
            "deviation_pct": round(self.deviation_pct, 2),
            "reason": self.reason,
        }


def resolve_buy_price(
    planned_price: float,
    market_price: float,
    guard_pct: float | None = None,
) -> BuyPriceDecision:
    """对比计划价与现价，返回最终执行价及判断依据。"""
    planned = float(planned_price or 0.0)
    market = float(market_price or 0.0)
    guard = DEFAULT_GUARD_PCT if guard_pct is None else float(guard_pct)

    if planned <= 0:
        return BuyPriceDecision(planned, market, planned, False, False, 0.0, "缺少有效计划价")

    deviation = (planned - market) / planned * 100.0 if market > 0 else 0.0

    if market <= 0:
        return BuyPriceDecision(planned, market, planned, False, False, 0.0, "缺少有效现价，沿用计划价")

    if market >= planned - _EPS:
        return BuyPriceDecision(
            planned, market, planned, False, False, deviation, "现价不低于计划价，按计划价挂单"
        )

    if guard > 0 and market < planned * (1.0 - guard / 100.0):
        return BuyPriceDecision(
            planned,
            market,
            planned,
            False,
            True,
            deviation,
            f"现价低于计划价 {deviation:.2f}%，超过 {guard:g}% 阈值，判定异常低价",
        )

    return BuyPriceDecision(
        planned,
        market,
        round(market, 2),
        True,
        False,
        deviation,
        f"现价低于计划价 {deviation:.2f}%，按更低现价执行",
    )
