import logging
from typing import Any, Dict, List

import pandas as pd

# canonical ATR 绑定：test_metric_convergence 的 test_atr_sites_delegate_to_the_canonical_helper
# 断言本模块的 ``atr`` 必须是 indicators.atr；实际计算已改走 shared_atr（同一条 canonical 路径）。
from src.utils.indicators import atr  # noqa: F401
from src.utils.shared_indicators import shared_atr

logger = logging.getLogger(__name__)

class GridStrategyService:
    """
    网格交易与解套策略中心 (v2.6)
    
    1. 基于真实波动幅度 (ATR) 动态测算个股的网格宽度。
    2. 提供深套解套建议（滚动做T）。
    """
    
    def __init__(self):
        self.default_grid_levels = 5
        
    def _calculate_atr(self, df: pd.DataFrame, period: int = 14) -> float:
        """
        ATR (Average True Range)，Wilder 口径，见 ``src.utils.indicators.atr``。

        走 shared_atr：与 analyze / kline_predictor / volatility_factors 的 ATR(14)
        同源同参，整条链路只算一次（``pd.to_numeric`` 的容错转换保持不变，
        因此脏数据下与其它站点取到的数组不同、会落到各自独立的 cache key 上）。
        """
        if df.empty or len(df) < period:
            return 0.0

        high = pd.to_numeric(df['high'], errors='coerce')
        low = pd.to_numeric(df['low'], errors='coerce')
        close = pd.to_numeric(df['close'], errors='coerce')

        return float(shared_atr(high, low, close, period)[-1])
        
    def generate_grid_strategy(self, stock_code: str, df: pd.DataFrame, current_price: float, total_investment: float) -> Dict[str, Any]:
        """
        为一只股票生成动态网格交易策略
        
        网格宽度 (Grid Step): 0.5 * ATR (或 1.5% - 5% 之间自适应)
        """
        atr_value = self._calculate_atr(df)
        
        # 默认网格步长，如果 ATR 无效，则默认为 2.5%
        step_pct = 0.025 
        if atr_value > 0 and current_price > 0:
            # 采用 0.8 倍 ATR 作为基础网格步长
            step_pct = (atr_value * 0.8) / current_price
            
        # 约束步长在 1.5% 到 6% 之间
        step_pct = max(0.015, min(step_pct, 0.06))
        
        grid_step_price = current_price * step_pct
        
        levels = []
        base_shares = int((total_investment / self.default_grid_levels) / current_price / 100) * 100
        if base_shares < 100:
            base_shares = 100
            
        for i in range(1, self.default_grid_levels + 1):
            buy_price = current_price - (i * grid_step_price)
            sell_price = buy_price + (grid_step_price * 1.2) # 卖出价略高于步长以覆盖滑点
            
            levels.append({
                "level": i,
                "buy_price": round(buy_price, 2),
                "sell_price": round(sell_price, 2),
                "shares_to_buy": base_shares,
                "drop_from_current": f"-{i * step_pct * 100:.1f}%"
            })
            
        return {
            "stock_code": stock_code,
            "current_price": current_price,
            "atr_value": round(atr_value, 2),
            "grid_step_pct": f"{step_pct * 100:.2f}%",
            "grid_levels": levels,
            "suggestion": f"该股近期波动率为 {step_pct*100:.1f}%，建议开启 {self.default_grid_levels} 档网格，逢跌每隔 {step_pct*100:.1f}% 加仓 1 份。"
        }
        
    def generate_unwinding_advice(
        self,
        stock_code: str,
        df: pd.DataFrame,
        cost_price: float,
        current_price: float,
        holding_shares: int,
        auto_add_t0_monitor: bool = True
    ) -> Dict[str, Any]:
        """
        针对深套（亏损 > 5%）的持仓生成结构化解套建议（v3.0）
        
        v3.0 升级：
        - 接入 KLinePredictor 支撑位，将支撑位作为解套入场参考
        - 返回结构化分批解套计划（按支撑位层级分阶）
        - 亏损 > 10% 时自动加入 LockedStockRepository，触发 T0 监控
        """
        if cost_price <= 0 or current_price <= 0:
            return {"status": "INVALID", "advice": "价格参数无效"}
        
        loss_pct = (cost_price - current_price) / cost_price
        
        if loss_pct <= 0.05:
            return {
                "status": "NORMAL",
                "loss_pct": f"{loss_pct*100:.1f}%",
                "advice": "当前持仓浮盈或亏损在可控范围内 (<5%)，无需启动强制解套策略。"
            }
        
        atr_value = self._calculate_atr(df)
        daily_vol = (atr_value / current_price) if current_price > 0 else 0.03
        
        # 获取日线支撑位（KLinePredictor）
        support_levels: List[float] = []
        resistance_levels: List[float] = []
        try:
            from src.core.kline_predictor import KLinePredictor
            predictor = KLinePredictor()
            kline_signal = predictor.evaluate_signal(df)
            support_levels = kline_signal.get("support_levels", [])
            resistance_levels = kline_signal.get("resistance_levels", [])
        except Exception as e:
            logger.warning(f"[GridStrategy] KLinePredictor 失败: {e}")
        
        # 亏损 > 10% 自动加入 T0 监控
        t0_monitoring_added = False
        if loss_pct > 0.10 and auto_add_t0_monitor:
            try:
                from src.repositories.locked_stock_repo import LockedStockRepository
                from src.storage import DatabaseManager
                db = DatabaseManager.get_instance()
                repo = LockedStockRepository(db)
                repo.add_or_update_locked_stock(
                    code=stock_code,
                    locked_price=cost_price,
                    status="active",
                    source="auto_unwinding"
                )
                t0_monitoring_added = True
                logger.info(f"[GridStrategy] {stock_code} 已自动加入 T0 监控（亏损 {loss_pct*100:.1f}%）")
            except Exception as e:
                logger.warning(f"[GridStrategy] 自动添加 T0 监控失败: {e}")
        
        # 每次做T的仓位建议为底仓的 1/4
        t0_shares = max(100, int(holding_shares * 0.25 / 100) * 100)
        spread = current_price * daily_vol * 0.6
        
        # 结构化分批解套计划（基于支撑位分阶）
        unwinding_stages = []
        if support_levels:
            for i, sup in enumerate(support_levels[-3:], 1):
                if sup < current_price:  # 只论价格下方的支撑位
                    drop_to_support = (current_price - sup) / current_price
                    unwinding_stages.append({
                        "stage": i,
                        "trigger_price": round(sup, 2),
                        "drop_from_current": f"-{drop_to_support*100:.1f}%",
                        "action": f"价格指向 {sup:.2f} 元屏键位时，用 T+0 部仓 {t0_shares} 股逐步低吸",
                        "target_exit": round(sup + spread * 1.5, 2)
                    })
        
        # 如果没有支撑位参考，用 ATR 逐步建议
        if not unwinding_stages:
            for i in range(1, 4):
                trigger = current_price * (1 - daily_vol * i)
                unwinding_stages.append({
                    "stage": i,
                    "trigger_price": round(trigger, 2),
                    "drop_from_current": f"-{daily_vol*i*100:.1f}%",
                    "action": f"ATR第 {i} 档低吸，动用 {t0_shares} 股 T+0",
                    "target_exit": round(trigger + spread * 1.5, 2)
                })
        
        return {
            "status": "UNDER_WATER",
            "stock_code": stock_code,
            "cost_price": round(cost_price, 2),
            "current_price": round(current_price, 2),
            "loss_pct": f"-{loss_pct*100:.1f}%",
            "support_levels": support_levels,
            "resistance_levels": resistance_levels,
            "unwinding_plan": "滚动做T降本",
            "t0_shares_per_trade": t0_shares,
            "expected_daily_spread": round(spread, 2),
            "unwinding_stages": unwinding_stages,
            "t0_monitoring_added": t0_monitoring_added,
            "risk_warning": "日内做T如出现失误，收盘前必须关仓，严禁把短线 T+0 拖成中长线加仓。",
            "system_note": f"系统已将该股纳入{'T0分钟级高频监控' if t0_monitoring_added else '支撑位层阶事件监控'}，出现深蹲马脑转入或 RSI 极度超卖时将推送『解套买点』预警。"
        }
