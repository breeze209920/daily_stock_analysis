import pandas as pd
import numpy as np
from typing import Dict, Any, List

class RiskEvaluationService:
    """
    多维度风险评估引擎 (Alpha-Robust)
    提供: Beta 剥离、特质性风险计算、拥挤度监控等风控指标
    """

    @staticmethod
    def calculate_beta(stock_returns: pd.Series, benchmark_returns: pd.Series) -> float:
        """
        计算个股相对于基准的 Beta。
        Beta = Cov(Rs, Rb) / Var(Rb)
        """
        if len(stock_returns) < 20 or len(benchmark_returns) < 20:
            return 1.0 # 默认 Beta 为 1.0
        
        # 确保数据对齐
        aligned = pd.concat([stock_returns, benchmark_returns], axis=1).dropna()
        if len(aligned) < 20:
            return 1.0

        cov = aligned.cov().iloc[0, 1]
        var = aligned.iloc[:, 1].var()
        
        if var == 0:
            return 1.0
            
        return float(cov / var)

    @staticmethod
    def calculate_idiosyncratic_risk(stock_returns: pd.Series, benchmark_returns: pd.Series, beta: float) -> float:
        """
        计算特质性风险 (Idiosyncratic Risk)，即无法被市场解释的波动率。
        """
        aligned = pd.concat([stock_returns, benchmark_returns], axis=1).dropna()
        if len(aligned) < 20:
            return float(stock_returns.std() * np.sqrt(252))

        # Rs = alpha + beta * Rb + epsilon
        # 特质性风险 = std(epsilon)
        expected_returns = beta * aligned.iloc[:, 1]
        residuals = aligned.iloc[:, 0] - expected_returns
        return float(residuals.std() * np.sqrt(252))

    @staticmethod
    def calculate_crowdedness(volumes: pd.Series, window: int = 20) -> float:
        """
        拥挤度指标计算。
        当前成交量相对于过去 N 天平均成交量的偏离度。如果偏离过高，说明交易拥挤，有反转风险。
        """
        if len(volumes) < window:
            return 0.0
            
        current_vol = volumes.iloc[-1]
        mean_vol = volumes.iloc[-window:-1].mean()
        std_vol = volumes.iloc[-window:-1].std()
        
        if std_vol == 0 or mean_vol == 0:
            return 0.0
            
        z_score = (current_vol - mean_vol) / std_vol
        return float(z_score)

    @staticmethod
    def evaluate_fundamental_risk(stock_data: Dict[str, Any]) -> List[str]:
        """
        基本面排雷，根据输入的数据快照检查是否有硬性红线被触发。
        """
        warnings = []
        
        # 示例：假设我们传入的 stock_data 包含特定的基本面字段
        if stock_data.get('pe_ratio', 0) > 150 or stock_data.get('pe_ratio', 1) < 0:
            warnings.append("高估值或亏损预警 (PE < 0 或 PE > 150)")
            
        if stock_data.get('pledge_ratio', 0) > 0.4:
            warnings.append("大股东高比例股权质押预警 (>40%)")
            
        if stock_data.get('goodwill_to_asset', 0) > 0.2:
            warnings.append("高商誉占比预警 (>20%)")
            
        return warnings

    @classmethod
    def get_comprehensive_risk_profile(cls, stock_returns: pd.Series, benchmark_returns: pd.Series, volumes: pd.Series, stock_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        获取多维综合风险画像
        """
        beta = cls.calculate_beta(stock_returns, benchmark_returns)
        idio_risk = cls.calculate_idiosyncratic_risk(stock_returns, benchmark_returns, beta)
        crowdedness = cls.calculate_crowdedness(volumes)
        fund_warnings = cls.evaluate_fundamental_risk(stock_data)
        
        risk_score = 0.0
        # 风险评分体系 (0-100, 越高风险越大)
        if beta > 1.5: risk_score += 20
        if crowdedness > 2.5: risk_score += 30 # 高度拥挤，极易被砸盘
        if idio_risk > 0.6: risk_score += 20   # 个股波动远超大盘
        risk_score += min(30, len(fund_warnings) * 10)
        
        return {
            "beta": beta,
            "idiosyncratic_risk": idio_risk,
            "crowdedness_zscore": crowdedness,
            "fundamental_warnings": fund_warnings,
            "overall_risk_score": min(100.0, risk_score),
            "is_high_risk": risk_score >= 60.0
        }
