# -*- coding: utf-8 -*-
"""内置策略实现：把既有引擎适配到统一策略契约上。

这里的类**不实现新的交易逻辑**，只做两件事：

1. 让既有引擎满足 ``IStrategyEvaluator`` 协议（``name`` + ``generate_plan``），
   使 ``src/core/engine_contracts.py`` 的协议从死代码变成可注册的真实约束；
2. 把各引擎互不相同的入参/出参规范化为统一的计划结构
   （``strategy / code / ok / action / plan / reason``），便于上层按名字统一消费。

底层引擎均采用惰性导入，避免注册策略时把数据库、网络等重依赖一并拉起。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


class GridRepairStrategy:
    """网格/解套策略：委托 ``GridStrategyService``（IStrategyEvaluator 实现）。"""

    name = "grid_repair"

    def __init__(self, service: Optional[Any] = None):
        self._service = service

    @property
    def service(self) -> Any:
        if self._service is None:
            from src.services.grid_strategy import GridStrategyService

            self._service = GridStrategyService()
        return self._service

    def generate_plan(
        self,
        code: str,
        price: float,
        prediction: Dict[str, Any],
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """生成网格分档计划。

        kwargs:
            df: 必填，标的日K（网格步长依赖 ATR）
            total_investment: 网格总投入，缺省 50000
        """
        df = kwargs.get("df")
        if df is None or len(df) == 0:
            raise ValueError("grid_repair 需要非空 kwargs['df'] 才能计算 ATR 网格步长")

        total_investment = float(kwargs.get("total_investment") or 50000.0)
        plan = self.service.generate_grid_strategy(code, df, float(price), total_investment)

        return {
            "strategy": self.name,
            "code": code,
            "ok": True,
            "action": "grid",
            "plan": plan,
            "reason": plan.get("suggestion", ""),
        }


class IntradayT0Strategy:
    """盘中做T策略：委托 ``IntradayQuantEngine``（IStrategyEvaluator 实现）。"""

    name = "intraday_t0"

    def __init__(self, engine: Optional[Any] = None):
        self._engine = engine

    @property
    def engine(self) -> Any:
        if self._engine is None:
            from src.services.quant.intraday_quant_engine import IntradayQuantEngine

            self._engine = IntradayQuantEngine()
        return self._engine

    def generate_plan(
        self,
        code: str,
        price: float,
        prediction: Dict[str, Any],
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """生成做T动作与点位计划。

        kwargs:
            df: 必填，标的分钟或日K
            horizon: 预测跨度（根），缺省走引擎默认
            regime / regime_score: 市场环境，缺省从 prediction 读取
        """
        df = kwargs.get("df")
        if df is None or len(df) == 0:
            raise ValueError("intraday_t0 需要非空 kwargs['df'] 才能计算指标")

        plan = self.engine.predict(
            df,
            horizon=kwargs.get("horizon"),
            regime=kwargs.get("regime") or (prediction or {}).get("regime"),
            regime_score=kwargs.get("regime_score"),
        )

        return {
            "strategy": self.name,
            "code": code,
            "ok": bool(plan.get("ok")),
            "action": plan.get("action"),
            "plan": plan,
            "reason": plan.get("reason", ""),
        }


# 默认因子集：与 StrategySpec.factors 共用同一常量，既是注册期校验对象，
# 也是 envelope 未显式给出 factors 时的回落值（声明必须真正生效）。
DEFAULT_ROTATION_FACTORS: Tuple[str, ...] = ("momentum_20d", "pb", "roe")


class FactorRotationStrategy:
    """横截面因子轮动选股：为 ``PortfolioBacktester`` 生成受校验的配置。

    与单标的策略不同，本类不实现 ``generate_plan``：它的产物是组合回测配置，
    因此以 ``build_config(envelope, params)`` 的形式接入 ``StrategyRegistry.build_config``。
    """

    name = "factor_rotation"

    def build_config(self, envelope: Dict[str, Any], params: Dict[str, Any]) -> Dict[str, Any]:
        """构建并校验 ``PortfolioBacktester.run`` 所需的配置。

        校验重点：因子名必须已注册、且必须是横截面因子；参数范围/枚举由
        ``StrategyRegistry.resolve_params`` 负责，本方法只负责组装与因子校验。
        """
        for required in ("start_date", "end_date"):
            if not envelope.get(required):
                raise ValueError(f"{self.name} 缺少必填入参 {required}")

        factors = self._resolve_factors(envelope.get("factors"))

        return {
            "universe": params["universe"],
            "start_date": envelope["start_date"],
            "end_date": envelope["end_date"],
            "initial_cash": params["initial_cash"],
            "rebalance_freq": params["rebalance_freq"],
            "top_n": params["top_n"],
            "weight_method": params["weight_method"],
            "factors": factors,
            "exclude": list(params["exclude"]),
            "benchmark": params["benchmark"],
        }

    def _resolve_factors(self, raw_factors: Any) -> List[Dict[str, Any]]:
        """把信封中的因子配置规范化为 [{"name","weight"}] 并校验因子名。"""
        from src.core.factors.registry import FactorKind, FactorRegistry, load_builtin_specs

        load_builtin_specs()

        if not raw_factors:
            # 回落策略声明的默认因子集：声明即生效，调用方无需重复传一遍
            raw_factors = list(DEFAULT_ROTATION_FACTORS)

        resolved: List[Dict[str, Any]] = []
        for item in raw_factors:
            if isinstance(item, dict):
                factor_name = item.get("name")
                weight = float(item.get("weight", 1.0))
            else:
                factor_name = str(item)
                weight = 1.0

            if not factor_name:
                raise ValueError(f"{self.name} 的因子配置缺少 name：{item!r}")

            spec = FactorRegistry.require(factor_name)
            if spec.kind != FactorKind.CROSS_SECTION:
                raise ValueError(
                    f"因子 {factor_name} 属于 {spec.kind.value} 类型，"
                    "不能用于横截面选股（请使用 FactorLibrary 中注册的因子）"
                )
            resolved.append({"name": factor_name, "weight": weight})

        return resolved
