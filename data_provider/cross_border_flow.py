# -*- coding: utf-8 -*-
"""
===================================
Cross Border Flow Fetcher
===================================

用于获取跨境资金流向（如沪深港通、北向资金等）及相关宏观指标。
"""

import logging
from typing import Any, Dict, Optional

import akshare as ak

logger = logging.getLogger(__name__)

class CrossBorderFlowFetcher:
    """
    跨境资金流向数据抓取器
    使用 AKShare 获取东方财富的北向/南向资金流向。
    """
    
    @staticmethod
    def get_northbound_flow() -> Optional[Dict[str, Any]]:
        """获取北向资金实时/最近一天的净流入数据（万元）"""
        try:
            # 使用 akshare 获取沪深港通资金流向
            # stock_hsgt_north_net_flow_in_em
            df = ak.stock_hsgt_north_net_flow_in_em(symbol="北向净流入")
            if df is not None and not df.empty:
                latest = df.iloc[-1]
                return {
                    "date": str(latest["date"])[0:10],
                    "value_w": float(latest["value"]),
                    "label": "北向资金"
                }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"[CrossBorderFlow] 获取北向资金流向失败: {e}")
        return None

    @staticmethod
    def get_southbound_flow() -> Optional[Dict[str, Any]]:
        """获取南向资金实时/最近一天的净流入数据（万元）"""
        try:
            df = ak.stock_hsgt_south_net_flow_in_em(symbol="南向净流入")
            if df is not None and not df.empty:
                latest = df.iloc[-1]
                return {
                    "date": str(latest["date"])[0:10],
                    "value_w": float(latest["value"]),
                    "label": "南向资金"
                }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning(f"[CrossBorderFlow] 获取南向资金流向失败: {e}")
        return None

    @staticmethod
    def get_latest_flow_summary() -> Dict[str, Any]:
        """获取最新跨境资金流向摘要"""
        north = CrossBorderFlowFetcher.get_northbound_flow()
        south = CrossBorderFlowFetcher.get_southbound_flow()
        
        return {
            "northbound": north,
            "southbound": south,
        }
