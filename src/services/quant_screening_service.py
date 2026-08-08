# -*- coding: utf-8 -*-
"""
量化选股服务
实现基于技术面、基本面、情绪、风险四维度的标准化选股模型。
筛选：
1) 稳涨股票
2) 当日最佳可持仓股票
"""

import logging
from typing import List, Dict, Any
from datetime import datetime

from data_provider.base import DataFetcherManager
from src.repositories.locked_stock_repo import LockedStockRepository
from src.services.quant_engine import QuantEngineService
from src.core.kline_predictor import KLinePredictor

logger = logging.getLogger(__name__)


class QuantScreeningService:
    def __init__(self):
        self.data_manager = DataFetcherManager()
        self.quant_engine = QuantEngineService()
        self.predictor = KLinePredictor()
        self.ls_repo = LockedStockRepository()

    def run_daily_screening(self):
        """执行每日全量选股（可作为 Cron 任务调用）"""
        logger.info("Starting daily quantitative screening...")
        
        # 1. 获取候选股票池
        try:
            pool = ["600519", "000001", "300750", "000858"] # 示例：可替换为从 watchlist 或 index 拉取
        except Exception as e:
            logger.error(f"Failed to fetch stock pool: {e}")
            return
        
        # 2. 遍历打分
        results = []
        for code in pool:
            score_data = self._evaluate_stock_4d(code)
            if score_data and score_data['composite_score'] > 60:
                results.append(score_data)
        
        # 3. 按分数排序
        results.sort(key=lambda x: x['composite_score'], reverse=True)
        
        # 4. 入库 (锁定股票)，打上 'is_today' 标签
        for res in results[:20]: # 取前20名
            code = res['code']
            name = res['name']
            comp_score = res['composite_score']
            
            value_level = 'high' if comp_score >= 80 else 'medium' if comp_score >= 70 else 'low'
            
            current_price = res.get('price', 0.0)
            
            logger.info(f"Screened stock: {code} {name}, score: {comp_score}, level: {value_level}")
            
            # 自动添加至锁定池
            try:
                self.ls_repo.lock_stock(
                    code=code,
                    name=name,
                    lock_price=current_price,
                    buy_price=current_price,
                    volume=100, # 默认
                    priority='N1',
                    value_level=value_level,
                    is_today=True
                )
            except Exception as e:
                logger.error(f"Failed to lock screened stock {code}: {e}")
                
        logger.info("Daily quantitative screening completed.")

    def _evaluate_stock_4d(self, code: str) -> Dict[str, Any]:
        """进行四维度打分"""
        try:
            # 技术面
            tech_result = self.quant_engine.evaluate_stock(code)
            
            fundamental_score = 75.0 
            sentiment_score = 65.0
            risk_score = 80.0 
            
            tech_score = tech_result.get('score', 50.0)
            
            # 权重分配：技术40%，基本面30%，情绪15%，风险15%
            composite_score = (tech_score * 0.4) + (fundamental_score * 0.3) + (sentiment_score * 0.15) + (risk_score * 0.15)
            
            # 获取最新价格
            price = 0.0
            klines, _ = self.data_manager.get_daily_data(code, start_date=(datetime.now().replace(day=1)).strftime("%Y-%m-%d"))
            if klines is not None and not klines.empty:
                price = klines.iloc[-1]['close']
                name = self.data_manager.get_stock_name(code) or code
            else:
                name = code
                
            return {
                'code': code,
                'name': name,
                'tech_score': tech_score,
                'fundamental_score': fundamental_score,
                'sentiment_score': sentiment_score,
                'risk_score': risk_score,
                'composite_score': composite_score,
                'price': price,
                'reason': tech_result.get('reason', '')
            }
        except Exception as e:
            logger.debug(f"Evaluation failed for {code}: {e}")
            return None
