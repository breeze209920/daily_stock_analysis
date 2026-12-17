from .enhanced_ml_engine import EnhancedMLEngine
from .local_ml_engine import LocalMLEngine
from .quant_data_engine import QuantDataEngine
from .quant_scoring_aggregator import QuantScoringAggregator

__all__ = [
    "QuantDataEngine",
    "QuantScoringAggregator",
    "LocalMLEngine",
    "EnhancedMLEngine",
    "IntradayQuantEngine",
    "MarketRegimeService",
    "MarketSentimentService",
    "StockHistoryPatternEngine",
    "calibrate_probability",
    "judge_turnover_volume_cross",
    "classify_turnover",
    "is_panic_turnover",
]

# 盘中/regime/情绪/形态/校准/铁律等模块此前只能由调用方写深路径 import，包契约不完整。
# 这里用 PEP 562 惰性补全导出，既补齐契约，又避免在包初始化阶段急切导入重依赖
# 模块而引入循环导入。
_LAZY_EXPORTS = {
    "IntradayQuantEngine": "src.services.quant.intraday_quant_engine",
    "MarketRegimeService": "src.services.quant.market_regime",
    "MarketSentimentService": "src.services.quant.market_sentiment",
    "StockHistoryPatternEngine": "src.services.quant.stock_history_pattern_engine",
    "calibrate_probability": "src.services.quant.prob_calibration",
    "judge_turnover_volume_cross": "src.services.quant.turnover_volume_rules",
    "classify_turnover": "src.services.quant.turnover_volume_rules",
    "is_panic_turnover": "src.services.quant.turnover_volume_rules",
}


def __getattr__(name: str):
    # 惰性导入仓库内工具，避免包初始化阶段产生副作用（见 lazy_module_proxy 说明）。
    from src.utils.lazy_module_proxy import resolve_lazy_export

    return resolve_lazy_export(_LAZY_EXPORTS, globals(), __name__, name)


def __dir__():
    from src.utils.lazy_module_proxy import lazy_dir

    return lazy_dir(_LAZY_EXPORTS, globals())
