# -*- coding: utf-8 -*-
import logging
from typing import Any, Dict

from sqlalchemy import desc, select

from src.core.trading_costs import COMMISSION_RATE, ROUND_TRIP_FEE_RATE
from src.storage import (
    DatabaseManager,
    LockedStock,
    LockedStockReconciliation,
    LockedStockTransaction,
    TrackedPrediction,
)

logger = logging.getLogger(__name__)


class ShadowTradingService:
    """
    暗盘模拟交易服务 (P2: Shadow Trading)
    
    基于凯利公式与预测台账（TrackedPrediction）自动建立虚拟持仓，
    并绘制/模拟整个 AI 策略的资金曲线。
    """
    
    def __init__(self, initial_capital: float = 1_000_000.0):
        self.db = DatabaseManager.get_instance()
        self.initial_capital = initial_capital
        
    def calculate_kelly_fraction(self, win_rate: float, win_loss_ratio: float) -> float:
        """
        计算凯利公式最优仓位比例
        f* = p - q / b
        其中 p 为胜率, q = 1 - p 为败率, b 为赔率（盈亏比）。
        """
        if win_rate <= 0 or win_loss_ratio <= 0:
            return 0.0
            
        p = win_rate
        q = 1.0 - p
        b = win_loss_ratio
        
        f = p - (q / b)
        # 凯利公式常常过于激进，实战中通常采用半凯利（Half-Kelly）或更保守的仓位
        safe_f = max(0.0, f * 0.5) 
        # 设置单笔最大仓位为 20%
        return min(0.2, safe_f)

    def sync_shadow_trades_from_predictions(self):
        """
        将 prediction_ledger 中的新增看多记录转化为模拟交易（SHADOW）。
        """
        try:
            with self.db.get_session() as session:
                # 获取尚未转化过模拟仓位的预测记录
                # 这里简单通过判断是否已经在 locked_stocks 中存在同 code 且未平仓的影子记录
                predictions = session.execute(
                    select(TrackedPrediction)
                    .where(TrackedPrediction.hit_status == "pending")
                    .where(TrackedPrediction.short_term_prediction.in_(["看多", "强推", "strong_buy", "buy"]))
                ).scalars().all()
                
                for pred in predictions:
                    # 检查是否已在影子仓位中
                    existing_shadow = session.execute(
                        select(LockedStock)
                        .where(LockedStock.code == pred.code)
                        .where(LockedStock.priority == "SHADOW")
                        .where(LockedStock.status == "active")
                    ).scalars().first()
                    
                    if existing_shadow:
                        continue
                        
                    # 模拟胜率评估 (可以对接实际的历史胜率服务)
                    # 此处假设基础 AI 预测有 65% 胜率，盈亏比假设为 2:1
                    win_rate = 0.65 
                    if pred.prediction_score and pred.prediction_score > 85:
                        win_rate = 0.70
                        
                    win_loss_ratio = 2.0
                    kelly_f = self.calculate_kelly_fraction(win_rate, win_loss_ratio)
                    
                    if kelly_f <= 0:
                        continue
                        
                    # 计算可分配资金
                    # 简化处理：固定仓位或动态读取，这里假设每个标的直接用基础资金算
                    alloc_capital = self.initial_capital * kelly_f
                    price = pred.prediction_price
                    if price <= 0:
                        continue
                        
                    volume = int((alloc_capital / price) // 100 * 100) # 取整手
                    if volume <= 0:
                        continue
                        
                    logger.info(f"[ShadowTrade] 开仓 {pred.name}({pred.code}), 预测价={price:.2f}, 仓位比例={kelly_f:.1%}, 股数={volume}")
                    
                    shadow_stock = LockedStock(
                        code=pred.code,
                        name=pred.name,
                        locked_at=pred.prediction_date,
                        lock_price=price,
                        buy_price=price,
                        volume=volume,
                        status="active",
                        priority="SHADOW",
                        value_level="simulated",
                        is_today=True
                    )
                    session.add(shadow_stock)
                    session.flush() # 获取 id
                    
                    tx = LockedStockTransaction(
                        locked_stock_id=shadow_stock.id,
                        transaction_type="buy",
                        trade_date=pred.prediction_date,
                        price=price,
                        volume=volume,
                        fee=alloc_capital * COMMISSION_RATE,  # 万三佣金模拟
                        realized_pnl=0.0,
                        notes="[暗盘] 凯利公式开仓"
                    )
                    session.add(tx)
                
                session.commit()
        except Exception as e:
            logger.error(f"[ShadowTrade] 同步模拟开仓异常: {e}")

    def sync_shadow_sells_from_predictions(self):
        """
        同步卖出：当 prediction_ledger 中的状态从 pending 变为 hit 或 miss 时，自动平仓。
        """
        try:
            with self.db.get_session() as session:
                # 获取所有处于 active 状态的 SHADOW 仓位
                active_shadows = session.execute(
                    select(LockedStock)
                    .where(LockedStock.priority == "SHADOW")
                    .where(LockedStock.status == "active")
                ).scalars().all()
                
                for shadow in active_shadows:
                    # 查找对应的预测验证结果（根据 code，且已验证）
                    # 简化逻辑：匹配同 code 最近一次已出结果的预测
                    pred = session.execute(
                        select(TrackedPrediction)
                        .where(TrackedPrediction.code == shadow.code)
                        .where(TrackedPrediction.hit_status.in_(["hit", "miss"]))
                        # 必须带 id 兜底：verification_date 由批量验证循环逐条写入，
                        # 同批多值并列时 limit(1) 取到哪条未定义，而它直接决定卖出价
                        # 与写入 total_realized_pnl 的已实现盈亏。
                        .order_by(
                            desc(TrackedPrediction.verification_date),
                            desc(TrackedPrediction.id),
                        )
                        .limit(1)
                    ).scalars().first()
                    
                    if not pred or not pred.verification_date or not pred.verification_price:
                        continue
                        
                    sell_price = pred.verification_price
                    sell_volume = shadow.volume
                    sell_date = pred.verification_date
                    
                    sell_value = sell_price * sell_volume
                    buy_value = shadow.buy_price * shadow.volume
                    realized_pnl = sell_value - buy_value
                    fee = sell_value * ROUND_TRIP_FEE_RATE  # 卖出印花税千一 + 万三
                    realized_pnl -= fee
                    
                    # 生成卖出流水
                    tx = LockedStockTransaction(
                        locked_stock_id=shadow.id,
                        transaction_type="sell",
                        trade_date=sell_date,
                        price=sell_price,
                        volume=sell_volume,
                        fee=fee,
                        realized_pnl=realized_pnl,
                        notes=f"[暗盘] 预测结果 {pred.hit_status} 触发平仓"
                    )
                    session.add(tx)
                    
                    # 更新主表状态
                    shadow.status = "unlocked"
                    shadow.total_realized_pnl += realized_pnl
                    shadow.total_fee += fee
                    
                    logger.info(f"[ShadowTrade] 平仓 {shadow.name}({shadow.code}), 卖出价={sell_price:.2f}, 盈亏={realized_pnl:.2f}")
                    
                session.commit()
        except Exception as e:
            logger.error(f"[ShadowTrade] 同步模拟平仓异常: {e}")

    def simulate_equity_curve(self) -> Dict[str, Any]:
        """
        计算并返回暗盘的资金曲线 (Equity Curve)。
        基于每日 LockedStockReconciliation 以及已平仓的总盈亏进行推算。
        """
        curve_data = []
        try:
            with self.db.get_session() as session:
                # 提取有每日清算的日期
                dates = session.execute(
                    select(LockedStockReconciliation.record_date)
                    .join(LockedStock, LockedStock.id == LockedStockReconciliation.locked_stock_id)
                    .where(LockedStock.priority == "SHADOW")
                    .distinct()
                    .order_by(LockedStockReconciliation.record_date)
                ).scalars().all()
                
                for dt in dates:
                    # 当日持仓的总盈亏
                    daily_floating_pnl = session.execute(
                        select(LockedStockReconciliation.pnl_value)
                        .join(LockedStock, LockedStock.id == LockedStockReconciliation.locked_stock_id)
                        .where(LockedStock.priority == "SHADOW")
                        .where(LockedStockReconciliation.record_date == dt)
                    ).scalars().all()
                    
                    # 当日及之前已平仓的总落袋盈亏 (非常粗略的累计)
                    # 生产环境中需精确按交易流水 trade_date 统计
                    realized_pnl = sum(
                        session.execute(
                            select(LockedStockTransaction.realized_pnl)
                            .join(LockedStock, LockedStock.id == LockedStockTransaction.locked_stock_id)
                            .where(LockedStock.priority == "SHADOW")
                            .where(LockedStockTransaction.trade_date <= dt)
                        ).scalars().all()
                    )
                    
                    total_equity = self.initial_capital + sum(daily_floating_pnl) + realized_pnl
                    curve_data.append({
                        "date": dt.isoformat() if hasattr(dt, 'isoformat') else str(dt),
                        "equity": total_equity,
                        "floating_pnl": sum(daily_floating_pnl),
                        "realized_pnl": realized_pnl
                    })
        except Exception as e:
            logger.error(f"[ShadowTrade] 生成资金曲线异常: {e}")
            
        return {"curve": curve_data, "initial_capital": self.initial_capital}
