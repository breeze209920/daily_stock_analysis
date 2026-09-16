# -*- coding: utf-8 -*-
"""策略声明式契约与注册表。

背景：仓库此前的「策略」有三种互不兼容的形态，且 ``src/core/engine_contracts.py``
声明的 ``IStrategyEvaluator`` 协议**全仓无任何实现**（grep 仅命中定义处）：

- ``src/nodes/backtest_engine/factor_selection/portfolio_backtest.py``：接收裸 dict，
  无参数档位声明、无因子名校验，因子名写错只会静默算出空组合；
- ``src/services/grid_strategy.py``、``src/services/quant/intraday_quant_engine.py``：
  各自定义入参与出参，无法按名字统一调用；
- ``src/agent/strategies/``：Prompt 级策略，与量化执行无关（边界见
  ``docs/module-registry.md``，本模块不与其重叠）。

本模块给出统一契约：

- ``StrategySpec`` 声明策略身份、作用域、消费的因子（引用 ``FactorRegistry`` 的因子名）
  与参数档位（类型 / 默认值 / 范围 / 枚举）；
- 单标的策略的 ``evaluator`` 必须是 ``IStrategyEvaluator`` 的实例，注册时即校验，
  使该协议成为真实约束而非死代码；
- ``resolve_params`` / ``build_config`` 把「裸 dict 入参」变成受校验的契约：
  越界参数、非法枚举、未知因子名全部显式报错，不再静默降级。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core.engine_contracts import IStrategyEvaluator

logger = logging.getLogger(__name__)


class StrategyScope(str, Enum):
    """策略作用域。"""

    SINGLE_STOCK = "single_stock"      # 单标的方向/点位计划，实现 IStrategyEvaluator
    CROSS_SECTION = "cross_section"    # 横截面选股与调仓配置，产出组合回测配置


@dataclass(frozen=True)
class StrategyParam:
    """策略参数档位声明。"""

    name: str
    type: str                      # int / float / str / str_list
    default: Any
    description: str
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    choices: Tuple[str, ...] = ()


@dataclass(frozen=True)
class StrategySpec:
    """策略声明式规格。"""

    name: str
    display_name: str
    scope: StrategyScope
    description: str
    factors: Tuple[str, ...] = ()              # 消费的因子名（须存在于 FactorRegistry）
    params: Tuple[StrategyParam, ...] = ()
    evaluator: Any = None                      # SINGLE_STOCK：IStrategyEvaluator 实例
    config_builder: Optional[Callable[..., Dict[str, Any]]] = None  # CROSS_SECTION
    version: str = "1"

    def to_dict(self) -> Dict[str, Any]:
        """输出给 API / 前端的可序列化描述。"""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "scope": self.scope.value,
            "description": self.description,
            "factors": list(self.factors),
            "params": [
                {
                    "name": p.name,
                    "type": p.type,
                    "default": p.default,
                    "description": p.description,
                    "minimum": p.minimum,
                    "maximum": p.maximum,
                    "choices": list(p.choices),
                }
                for p in self.params
            ],
            "version": self.version,
        }


class StrategyRegistry:
    """策略注册表（类级单例，进程内共享）。"""

    _specs: Dict[str, StrategySpec] = {}
    _builtins_loaded: bool = False

    # ------------------------------------------------------------------
    # 注册 / 读取
    # ------------------------------------------------------------------

    @classmethod
    def register(cls, spec: StrategySpec, *, replace: bool = False) -> StrategySpec:
        """注册策略；作用域与实现形态不一致时直接报错。"""
        cls._validate_spec(spec)

        existing = cls._specs.get(spec.name)
        if existing is not None and not replace:
            raise ValueError(f"策略名冲突：{spec.name} 已注册，确需覆盖请显式传 replace=True")
        cls._specs[spec.name] = spec
        return spec

    @classmethod
    def get(cls, name: str) -> Optional[StrategySpec]:
        return cls._specs.get(name)

    @classmethod
    def require(cls, name: str) -> StrategySpec:
        spec = cls._specs.get(name)
        if spec is None:
            raise KeyError(f"未注册的策略 {name!r}；可用策略：{sorted(cls._specs)}")
        return spec

    @classmethod
    def names(cls) -> List[str]:
        return sorted(cls._specs)

    @classmethod
    def list_specs(cls, *, scope: Optional[StrategyScope] = None) -> List[StrategySpec]:
        specs = list(cls._specs.values())
        if scope is not None:
            specs = [s for s in specs if s.scope == scope]
        return sorted(specs, key=lambda s: s.name)

    @classmethod
    def describe(cls) -> List[Dict[str, Any]]:
        return [spec.to_dict() for spec in cls.list_specs()]

    @classmethod
    def clear(cls) -> None:
        """清空注册表（仅供测试与显式重建）。"""
        cls._specs.clear()
        cls._builtins_loaded = False

    # ------------------------------------------------------------------
    # 参数解析 / 执行
    # ------------------------------------------------------------------

    @classmethod
    def resolve_params(cls, name: str, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按声明档位解析参数：补默认值 + 类型转换 + 范围/枚举校验。

        未知参数名**直接报错**（而不是忽略），避免把参数名写错变成「静默用默认值」。
        RPC 信封中的非策略键请走 ``build_config``，不要把整个信封喂给本方法。
        """
        spec = cls.require(name)
        declared = {param.name: param for param in spec.params}

        unknown = sorted(set(overrides or {}) - set(declared))
        if unknown:
            raise ValueError(
                f"策略 {name} 不支持的参数 {unknown}；已声明参数：{sorted(declared)}"
            )

        # 默认值同样过一遍校验：声明本身写错（越界/非法枚举）时立即暴露，
        # 而不是等到运行期才发现默认配置不可用。
        resolved = {
            param.name: _coerce_param(name, param, param.default) for param in spec.params
        }
        for key, value in (overrides or {}).items():
            resolved[key] = _coerce_param(name, declared[key], value)
        return resolved

    @classmethod
    def evaluate(
        cls,
        name: str,
        code: str,
        price: float,
        prediction: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """按名字执行单标的策略（委托给 IStrategyEvaluator 实现）。"""
        spec = cls.require(name)
        if spec.scope != StrategyScope.SINGLE_STOCK:
            raise ValueError(
                f"策略 {name} 作用域为 {spec.scope.value}，不能按单标的评估调用；"
                "横截面策略请使用 build_config"
            )
        return spec.evaluator.generate_plan(code, float(price), prediction or {}, **kwargs)

    @classmethod
    def build_config(cls, name: str, envelope: Dict[str, Any]) -> Dict[str, Any]:
        """按名字构建横截面策略配置。

        入参是 RPC 信封（含 task_id / user_id 等非策略键），因此这里先按策略声明的
        参数名从信封中取值并校验，未声明的信封键原样透传给 config_builder。
        """
        spec = cls.require(name)
        if spec.scope != StrategyScope.CROSS_SECTION:
            raise ValueError(
                f"策略 {name} 作用域为 {spec.scope.value}，不能构建横截面配置"
            )

        declared = {param.name for param in spec.params}
        overrides = {k: v for k, v in envelope.items() if k in declared}
        params = cls.resolve_params(name, overrides)
        return spec.config_builder(envelope, params)

    # ------------------------------------------------------------------
    # 内置策略装载
    # ------------------------------------------------------------------

    @classmethod
    def load_builtin_strategies(cls, *, force: bool = False) -> "StrategyRegistry":
        """注册内置策略（幂等）。"""
        if cls._builtins_loaded and not force:
            return cls

        from src.core.strategy.adapters import (
            DEFAULT_ROTATION_FACTORS,
            FactorRotationStrategy,
            GridRepairStrategy,
            IntradayT0Strategy,
        )

        cls.register(
            StrategySpec(
                name="grid_repair",
                display_name="网格/解套策略",
                scope=StrategyScope.SINGLE_STOCK,
                description="按 ATR 自适应网格步长生成分档加仓与解套计划",
                evaluator=GridRepairStrategy(),
                params=(
                    StrategyParam(
                        name="total_investment",
                        type="float",
                        default=50000.0,
                        description="网格基础仓位总投入（元）",
                        minimum=1000.0,
                    ),
                ),
            ),
            replace=force,
        )

        cls.register(
            StrategySpec(
                name="intraday_t0",
                display_name="盘中做T策略",
                scope=StrategyScope.SINGLE_STOCK,
                description="分钟级 EMA/VWAP/RSI/MACD 打分并给出做T动作与点位",
                evaluator=IntradayT0Strategy(),
                params=(
                    StrategyParam(
                        name="horizon",
                        type="int",
                        default=5,
                        description="预测未来多少根K线",
                        minimum=1,
                        maximum=240,
                    ),
                ),
            ),
            replace=force,
        )

        rotation = FactorRotationStrategy()
        cls.register(
            StrategySpec(
                name="factor_rotation",
                display_name="因子轮动选股",
                scope=StrategyScope.CROSS_SECTION,
                description="按因子综合得分选 TopN 并定期调仓的组合回测配置",
                factors=DEFAULT_ROTATION_FACTORS,
                config_builder=rotation.build_config,
                params=(
                    StrategyParam(
                        name="universe",
                        type="str",
                        default="all_a",
                        description="股票池类型",
                        choices=("all_a",),
                    ),
                    StrategyParam(
                        name="initial_cash",
                        type="float",
                        default=1000000.0,
                        description="初始资金（元）",
                        minimum=100000.0,
                        maximum=100000000.0,
                    ),
                    StrategyParam(
                        name="rebalance_freq",
                        type="str",
                        default="monthly",
                        description="调仓频率",
                        choices=("daily", "weekly", "monthly", "quarterly"),
                    ),
                    StrategyParam(
                        name="top_n",
                        type="int",
                        default=20,
                        description="每期选股数量",
                        minimum=1,
                        maximum=100,
                    ),
                    StrategyParam(
                        name="weight_method",
                        type="str",
                        default="equal",
                        description="权重方法",
                        choices=("equal", "factor_weighted"),
                    ),
                    StrategyParam(
                        name="exclude",
                        type="str_list",
                        default=("st", "new_stock"),
                        description="排除规则",
                        choices=("st", "new_stock", "limit_up", "limit_down"),
                    ),
                    StrategyParam(
                        name="benchmark",
                        type="str",
                        default="000300.SH",
                        description="基准指数代码",
                    ),
                ),
            ),
            replace=force,
        )

        cls._builtins_loaded = True
        logger.debug("StrategyRegistry 已注册 %d 个内置策略：%s", len(cls._specs), cls.names())
        return cls

    # ------------------------------------------------------------------

    @staticmethod
    def _validate_spec(spec: StrategySpec) -> None:
        """校验作用域与实现形态一致，且引用的因子确实存在。"""
        if spec.scope == StrategyScope.SINGLE_STOCK:
            if spec.config_builder is not None:
                raise ValueError(f"单标的策略 {spec.name} 不应声明 config_builder")
            if not isinstance(spec.evaluator, IStrategyEvaluator):
                raise TypeError(
                    f"单标的策略 {spec.name} 的 evaluator 必须满足 IStrategyEvaluator 协议"
                    "（需要 name 属性与 generate_plan(code, price, prediction, **kwargs) 方法）"
                )
        else:
            if spec.evaluator is not None:
                raise ValueError(f"横截面策略 {spec.name} 不应声明 evaluator")
            if spec.config_builder is None:
                raise ValueError(f"横截面策略 {spec.name} 必须声明 config_builder")

        if spec.factors:
            from src.core.factors.registry import FactorRegistry, load_builtin_specs

            load_builtin_specs()
            FactorRegistry.resolve(spec.factors)


def _coerce_param(strategy: str, param: StrategyParam, value: Any) -> Any:
    """按声明类型转换并校验单个参数。"""
    if param.type == "int":
        try:
            coerced: Any = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"策略 {strategy} 参数 {param.name} 需要整数，收到 {value!r}") from None
    elif param.type == "float":
        try:
            coerced = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"策略 {strategy} 参数 {param.name} 需要数值，收到 {value!r}") from None
    elif param.type == "str":
        coerced = str(value)
    elif param.type == "str_list":
        if isinstance(value, str):
            coerced = [item.strip() for item in value.split(",") if item.strip()]
        elif isinstance(value, (list, tuple, set)):
            coerced = [str(item) for item in value]
        else:
            raise ValueError(
                f"策略 {strategy} 参数 {param.name} 需要字符串列表，收到 {value!r}"
            )
    else:
        raise ValueError(f"策略 {strategy} 参数 {param.name} 声明了未知类型 {param.type!r}")

    if param.choices:
        invalid = [item for item in _as_items(coerced) if item not in param.choices]
        if invalid:
            raise ValueError(
                f"策略 {strategy} 参数 {param.name} 取值必须是 {list(param.choices)} 之一，"
                f"收到非法值 {invalid}"
            )

    if param.minimum is not None and coerced < param.minimum:
        raise ValueError(f"策略 {strategy} 参数 {param.name} 不得小于 {param.minimum}，收到 {coerced}")
    if param.maximum is not None and coerced > param.maximum:
        raise ValueError(f"策略 {strategy} 参数 {param.name} 不得大于 {param.maximum}，收到 {coerced}")
    return coerced


def _as_items(value: Any) -> List[Any]:
    """把标量或序列统一成可枚举的列表，用于 choices 校验。"""
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def load_builtin_strategies(*, force: bool = False) -> StrategyRegistry:
    """模块级便捷入口，语义等同于 ``StrategyRegistry.load_builtin_strategies``。"""
    return StrategyRegistry.load_builtin_strategies(force=force)
