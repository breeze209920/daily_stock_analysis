# -*- coding: utf-8 -*-
"""人工下单的智能推荐与合法性校验（纯函数，接口与前端共用同一套规则）。

设计要点：
    - **不臆造**：所有结论都由传入的实时快照（现价/前收/可用资金/持仓）算出，
      缺哪个字段就把对应检查标为 ``unknown`` 并降级，不做"默认可以买"的假设。
    - **可解释**：``reasons`` 逐条给出推荐委托类型的依据，``warnings`` 给出风险提示，
      前端可直接展示，无需再猜。
    - **整手语义**：A 股按 100 股整手；买入数量必须是整手，卖出允许零股（持仓可能含零股）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, List, Optional

LOT_SIZE_CN = 100
#: 限价与现价偏离在该比例内时，优先推荐限价单（成本可控、大概率成交）
LIMIT_PREFERRED_TOLERANCE = 0.003
#: 现价相对昨收波动超过该比例时，提示市价单滑点风险
SLIPPAGE_RISK_PCT = 0.02
#: 单笔金额占可用资金超过该比例时，提示集中度风险
CONCENTRATION_WARN_PCT = 0.30


def snap_price(value: float, tick: float = 0.01) -> float:
    """按交易所口径（半值向上）吸附到报价网格。"""
    step = Decimal(repr(float(tick)))
    units = (Decimal(repr(float(value))) / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return float(units * step)


def board_limit_rate(symbol: str, name: str = "") -> float:
    """板块涨跌停比例（ST/创业板/科创板/北交所自适应，失败按 10% 兜底）。"""
    try:
        from src.core.price_limit import board_limit_rate as _rate

        rate = _rate(str(symbol or "").strip().upper().split(".")[0], name)
        if rate:
            return float(rate)
    except Exception:  # noqa: BLE001 - 兜底用代码前缀近似
        pass
    bare = str(symbol or "").strip().split(".")[0]
    if bare.startswith(("300", "301", "688", "689")):
        return 0.20
    if bare.startswith(("43", "83", "87", "88", "92")):
        return 0.30
    return 0.10


@dataclass(frozen=True)
class OrderIntent:
    """一次人工下单意图 + 下单时可见的实时快照。"""

    symbol: str
    side: str
    quantity: float
    reference_price: float
    order_type: str = "market"
    name: str = ""
    limit_price: Optional[float] = None
    prev_close: Optional[float] = None
    available_cash: float = 0.0
    position_quantity: float = 0.0
    fee_bps: float = 3.0
    lot_size: int = LOT_SIZE_CN


@dataclass(frozen=True)
class OrderAdvice:
    ok: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    recommended_order_type: str = "market"
    recommended_quantity: Optional[int] = None
    reasons: List[str] = field(default_factory=list)
    estimated_notional: float = 0.0
    estimated_fee: float = 0.0
    reference_price: Optional[float] = None
    limit_band: Dict[str, Optional[float]] = field(default_factory=dict)
    checks: Dict[str, Any] = field(default_factory=dict)


def is_a_share_symbol(symbol: str) -> bool:
    bare = str(symbol or "").strip().split(".")[0]
    return len(bare) == 6 and bare.isdigit()


def evaluate_order(intent: OrderIntent) -> OrderAdvice:
    """校验一次下单并给出委托类型推荐（纯函数，无 IO）。"""
    errors: List[str] = []
    warnings: List[str] = []
    reasons: List[str] = []
    checks: Dict[str, Any] = {}

    symbol = str(intent.symbol or "").strip()
    side = str(intent.side or "").strip().lower()
    order_type = str(intent.order_type or "market").strip().lower()
    quantity = float(intent.quantity or 0)
    reference = float(intent.reference_price or 0)
    lot = max(1, int(intent.lot_size or LOT_SIZE_CN))

    if not is_a_share_symbol(symbol):
        errors.append("标的代码需为 6 位 A 股代码（如 600519 / 000001）")
    if side not in {"buy", "sell"}:
        errors.append("方向必须是买入或卖出")
    if order_type not in {"market", "limit"}:
        errors.append("委托类型必须是市价或限价")
    if reference <= 0:
        errors.append("缺少该标的的实时行情，无法校验价格与资金")
    if quantity <= 0:
        errors.append("数量必须大于 0")
    elif side == "buy" and quantity % lot != 0:
        errors.append(f"买入数量须为 {lot} 股整数倍（当前 {quantity:g} 股）")
    elif side == "sell" and quantity > max(0.0, float(intent.position_quantity or 0)) + 1e-9:
        errors.append(f"卖出数量超过持仓（持仓 {float(intent.position_quantity or 0):g} 股）")

    rate = board_limit_rate(symbol, intent.name)
    band: Dict[str, Optional[float]] = {
        "limit_rate": rate,
        "upper": None,
        "lower": None,
        "basis": "reference",
    }
    # ⚠️ 涨跌停价以**昨收**为基准（交易所口径：涨停价 = 昨收 ×(1+比例) 吸附到分），
    # 用现价当基准会在盘中已涨/跌时把区间整体抬高/压低，导致"越界"误判与漏判。
    band_basis = float(intent.prev_close) if (intent.prev_close and float(intent.prev_close) > 0) else reference
    if band_basis > 0:
        band["basis"] = "prev_close" if band_basis != reference else "reference"
        band["upper"] = round(snap_price(band_basis * (1.0 + rate)), 2)
        band["lower"] = round(snap_price(band_basis * (1.0 - rate)), 2)

    price = reference
    limit_price_value: Optional[float] = None
    if order_type == "limit":
        raw_limit = intent.limit_price
        if raw_limit is None or float(raw_limit) <= 0:
            errors.append("限价单必须填写委托价")
        else:
            limit_price_value = snap_price(float(raw_limit))
            price = limit_price_value
            checks["limit_snapped_price"] = limit_price_value
            if band["upper"] is not None and band["lower"] is not None:
                if limit_price_value > band["upper"] or limit_price_value < band["lower"]:
                    errors.append(
                        f"委托价 {limit_price_value:.2f} 超出该板块涨跌停区间 "
                        f"[{band['lower']:.2f}, {band['upper']:.2f}]"
                    )
    elif reference > 0:
        checks["market_reference_price"] = reference

    available_cash = max(0.0, float(intent.available_cash or 0))
    fee_bps = max(0.0, float(intent.fee_bps or 0))
    notional = price * quantity if price > 0 and quantity > 0 else 0.0
    fee = notional * fee_bps / 10000.0
    required = notional + fee
    checks["required_cash"] = round(required, 2)

    if side == "buy" and price > 0 and quantity > 0:
        if required > available_cash + 1e-6:
            max_lots = math.floor(available_cash / (price * (1 + fee_bps / 10000.0)) / lot)
            errors.append(f"可用资金不足：需要 {required:.2f} 元，可用 {available_cash:.2f} 元")
            if max_lots > 0:
                warnings.append(f"按当前价格最多可买 {int(max_lots * lot)} 股（整手）")
        ratio = required / available_cash if available_cash > 0 else 0.0
        checks["cash_usage_pct"] = round(ratio * 100, 1)
        if ratio >= CONCENTRATION_WARN_PCT:
            warnings.append(f"本单将占用可用资金 {ratio * 100:.0f}%，注意单一标的集中度")

    if order_type == "market" and reference > 0 and intent.prev_close:
        prev_close = float(intent.prev_close)
        if prev_close > 0:
            change = abs(reference - prev_close) / prev_close
            checks["intraday_move_pct"] = round(change * 100, 2)
            if change >= SLIPPAGE_RISK_PCT:
                warnings.append(
                    f"现价相对昨收已波动 {change * 100:.1f}%，市价单可能承受较大滑点，建议改用限价单"
                )
            if band["upper"] and abs(reference - band["upper"]) < 0.01:
                warnings.append("现价已接近涨停价，市价买入可能以涨停价成交且难以撤单")
            if band["lower"] and abs(reference - band["lower"]) < 0.01:
                warnings.append("现价已接近跌停价，市价卖出可能以跌停价成交")

    recommend = order_type if order_type in {"market", "limit"} else "market"
    if reference > 0:
        if order_type == "limit" and limit_price_value is not None:
            gap = abs(limit_price_value - reference) / reference
            if gap <= LIMIT_PREFERRED_TOLERANCE:
                recommend = "limit"
                reasons.append(f"委托价贴近现价（偏离 {gap * 100:.2f}%），限价单可控制成本且大概率即时成交")
            elif side == "buy" and limit_price_value < reference:
                recommend = "limit"
                reasons.append("限价低于现价：属于挂单等待回踩，接受可能不成交的代价即可用限价单")
            else:
                reasons.append(f"委托价偏离现价 {gap * 100:.2f}%，若追求即时成交市价单更合适")
        else:
            volatile = False
            if intent.prev_close and float(intent.prev_close) > 0:
                volatile = abs(reference - float(intent.prev_close)) / float(intent.prev_close) >= SLIPPAGE_RISK_PCT
            if volatile:
                recommend = "limit"
                reasons.append("当日波动较大，推荐限价单以控制成交价（避免市价单追高/砍低）")
            elif side == "buy" and available_cash > 0 and notional > available_cash * 0.5:
                recommend = "limit"
                reasons.append("本单金额占可用资金比例较高，推荐限价单以锁定成本")
            else:
                recommend = "market"
                reasons.append("波动温和且金额占比正常，市价单可保证即时成交")

    recommended_quantity: Optional[int] = None
    if price > 0 and lot > 0:
        if side == "buy":
            if available_cash > 0:
                max_lots = math.floor(available_cash / (price * (1 + fee_bps / 10000.0)) / lot)
                recommended_quantity = int(max(0, max_lots) * lot)
        else:
            recommended_quantity = int(max(0.0, float(intent.position_quantity or 0)))

    return OrderAdvice(
        ok=not errors,
        errors=errors,
        warnings=warnings,
        recommended_order_type=recommend,
        recommended_quantity=recommended_quantity,
        reasons=reasons,
        estimated_notional=round(notional, 2),
        estimated_fee=round(fee, 2),
        reference_price=round(reference, 4) if reference > 0 else None,
        limit_band=band,
        checks=checks,
    )
