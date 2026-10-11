# -*- coding: utf-8 -*-
"""
企业级前置风控与黑名单拦截引擎
"""
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

from src.services.quant.turnover_volume_rules import (
    TURNOVER_PANIC,
    TURNOVER_ULTRA_HIGH,
)
from src.utils.data_processing import flatten_fundamental_context

logger = logging.getLogger(__name__)

@dataclass
class RiskCheckResult:
    passed: bool
    risk_level: str  # 'PASS', 'WARN', 'REJECT'
    reason: str

class RiskControlService:
    """
    风控服务：在调用大模型或深度分析前拦截高风险或无效标的。
    """
    
    def __init__(self, config=None):
        self.config = config
        
    def check_stock(
        self, 
        code: str, 
        stock_name: str, 
        realtime_quote: Optional[Any] = None, 
        fundamental_context: Optional[Dict[str, Any]] = None
    ) -> RiskCheckResult:
        """
        执行全面的风险排查
        """
        # 1. 基础名称与黑名单拦截
        if stock_name:
            if "ST" in stock_name.upper():
                return RiskCheckResult(False, 'REJECT', f"触发名称拦截规则: 包含 ST 风险 ({stock_name})")
            if "退" in stock_name:
                return RiskCheckResult(False, 'REJECT', f"触发名称拦截规则: 退市股 ({stock_name})")
            
        # 2. 停牌检测 (通过实时行情)
        if realtime_quote:
            volume = getattr(realtime_quote, 'volume', None)
            if volume is not None and volume == 0:
                return RiskCheckResult(False, 'REJECT', "触发交易状态规则: 股票当前无成交量 (疑似停牌)")
                
        # 3. 极值过滤 (基于基本面数据，市值/PE等)
        if fundamental_context:
            # 入参为 pipeline 的「嵌套分块」结构，必须先展平，否则下面两个 get 恒为 None
            # （市值过滤与 PE 异常预警此前实际从未生效）。
            fundamental_context = flatten_fundamental_context(fundamental_context) or fundamental_context
            # 市值过滤 (假设单位是亿)
            market_cap = fundamental_context.get('market_cap')
            if market_cap is not None:
                try:
                    cap_val = float(market_cap)
                    # 拦截市值小于 10 亿的微盘股
                    if cap_val > 0 and cap_val < 10.0:
                        return RiskCheckResult(False, 'REJECT', f"触发行情规则: 市值过低 ({cap_val}亿 < 10亿)")
                except (ValueError, TypeError):
                    pass
            
            # 市盈率异常过滤（pe 为实时行情「市盈率-动态」；pe_ttm 兼容历史扁平入参）
            pe_ttm = fundamental_context.get('pe_ttm')
            if pe_ttm is None:
                pe_ttm = fundamental_context.get('pe')
            if pe_ttm is not None:
                try:
                    pe_val = float(pe_ttm)
                    if pe_val < 0 or pe_val > 300:
                        logger.warning(f"{stock_name}({code}) PE_TTM 异常 ({pe_val})，标为 WARN")
                        # 仅警告，不直接拒绝
                        return RiskCheckResult(True, 'WARN', f"PE异常({pe_val})")
                except (ValueError, TypeError):
                    pass

        # 4. 换手率超高风险预警（>50% 为恐慌出逃级，提示果断离场；阈值与
        #    turnover_volume_rules 共享，避免与个股分析/盘中执行口径漂移）
        if realtime_quote:
            try:
                turnover_raw = getattr(realtime_quote, 'turnover_rate', None)
                turnover = float(turnover_raw) if turnover_raw is not None else None
            except (TypeError, ValueError):
                turnover = None  # 字段缺失/非数值：跳过换手率预警，不阻断分析（fail-open）
            if turnover is not None and turnover > TURNOVER_PANIC:
                logger.warning(f"{stock_name}({code}) 换手率出逃级 ({turnover}%)，标为 WARN")
                return RiskCheckResult(True, 'WARN', f"换手率>50% ({turnover}%)，恐慌出逃区间，果断卖出不存侥幸")
            if turnover is not None and turnover > TURNOVER_ULTRA_HIGH:
                logger.warning(f"{stock_name}({code}) 换手率超高 ({turnover}%)，处于超高风险区间，标为 WARN")
                return RiskCheckResult(True, 'WARN', f"换手率>25% ({turnover}%)，处于超高风险区间，警惕高位套牢风险")

        return RiskCheckResult(True, 'PASS', "风控检查通过")

risk_control_service = RiskControlService()
