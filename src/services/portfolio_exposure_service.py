import logging
from collections import defaultdict
from typing import Any, Dict

from sqlalchemy import select

from src.services.risk_history_service import get_stock_industry
from src.storage import DatabaseManager, LockedStock

logger = logging.getLogger(__name__)

class PortfolioExposureService:
    """
    P5: 投资组合多空/行业风险敞口服务
    计算当前持仓（暗盘或实盘）在各行业、市值的集中度与风险暴露。
    """
    
    def __init__(self):
        self.db = DatabaseManager.get_instance()
        
    def calculate_exposure(self, priority_filter: str = None) -> Dict[str, Any]:
        """
        计算敞口分布。
        priority_filter: 可选 "SHADOW" (暗盘) 或 "N1"/"N2" (实盘)
        """
        exposure_data = {
            "total_value": 0.0,
            "sector_exposure": {},
            "top_holdings": []
        }
        
        try:
            with self.db.get_session() as session:
                query = select(LockedStock).where(LockedStock.status == "active")
                if priority_filter:
                    query = query.where(LockedStock.priority == priority_filter)
                    
                stocks = session.execute(query).scalars().all()
                
                sector_values = defaultdict(float)
                
                for s in stocks:
                    # 获取最新市值 (粗略使用买入价计算)
                    # 生产环境应该拉取最新 quote
                    current_val = s.buy_price * s.volume 
                    exposure_data["total_value"] += current_val
                    
                    # 取行业信息
                    sector_info = get_stock_industry(s.code)
                    sector_name = sector_info.get("industry", "未知行业") if sector_info else "未知行业"
                    
                    sector_values[sector_name] += current_val
                    
                    exposure_data["top_holdings"].append({
                        "code": s.code,
                        "name": s.name,
                        "value": current_val,
                        "sector": sector_name
                    })
                    
                # 排序并计算百分比
                exposure_data["top_holdings"].sort(key=lambda x: x["value"], reverse=True)
                exposure_data["top_holdings"] = exposure_data["top_holdings"][:10]
                
                if exposure_data["total_value"] > 0:
                    for sector, val in sector_values.items():
                        exposure_data["sector_exposure"][sector] = {
                            "value": val,
                            "percentage": (val / exposure_data["total_value"]) * 100
                        }
                        
        except Exception as e:
            logger.error(f"敞口计算异常: {e}")
            
        return exposure_data
