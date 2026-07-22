from typing import Dict, Any
from src.core.celery_app import celery_app
from src.core.backtest.factors.macd_cross import MACDCrossStrategy
from src.core.backtest.factors.boll_reversion import BOLLReversionStrategy
from src.core.backtest.factors.kdj_rebound import KDJReboundStrategy

STRATEGY_MAP = {
    "macd": MACDCrossStrategy,
    "boll": BOLLReversionStrategy,
    "kdj": KDJReboundStrategy
}

@celery_app.task(bind=True)
def run_backtest_task(self, strategy_name: str, code: str, start_date: str, end_date: str, params: Dict[str, Any] = None) -> Dict[str, Any]:
    """
    异步执行回测任务
    """
    if strategy_name not in STRATEGY_MAP:
        return {"error": f"Unknown strategy: {strategy_name}"}
        
    strategy_cls = STRATEGY_MAP[strategy_name]
    
    # 将参数解包传入构造函数
    if params:
        strategy_instance = strategy_cls(**params)
    else:
        strategy_instance = strategy_cls()
        
    result = strategy_instance.run(code, start_date, end_date)
    
    return result
