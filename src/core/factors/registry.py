# -*- coding: utf-8 -*-
"""因子与指标的统一注册表（Factor / Indicator Registry）。

本模块统一索引仓库里两个既有的因子目录，使「新增因子」在一处声明即可被
特征链路与横截面选股链路共同引用：

- 特征型因子（``FactorKind.FEATURE``）：
  ``src/core/factors/{trend,volatility,volume_price}_factors.py`` 与 ``pattern_recognizer.py``。
  输入单标的 OHLCV，输出多维特征字典，供批量引擎与本地研报消费。
- 横截面因子（``FactorKind.CROSS_SECTION``）：
  ``src/nodes/backtest_engine/factor_selection/factor_library.py`` 的 ``FactorDefinition``。
  输入单标的 OHLCV，输出可横向排序的标量，供因子选股组合回测消费。

设计约束（防止再次出现平行实现）：

1. 本模块**不做第二次定义**，只做「投影 + 索引」。FEATURE 规格读取各 Provider 类上声明的
   元数据，CROSS_SECTION 规格由 ``FactorLibrary`` 已注册的 ``FactorDefinition`` 转换而来；
   两个原始目录仍是各自领域的唯一真源。
2. 注册时强制 ``isinstance(provider, IFactorProvider)``，把
   ``src/core/engine_contracts.py`` 中此前无人实现的协议变成真实约束；
   不合规的 Provider 直接报错，而不是被静默跳过。
3. 因子的 ``required_fields`` / ``lookback_days`` 会被 ``FactorEngine`` 真正消费
   （缺字段跳过、按声明放大回溯窗口）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.core.engine_contracts import IFactorProvider

logger = logging.getLogger(__name__)


class FactorKind(str, Enum):
    """因子类型。"""

    FEATURE = "feature"                # 单标的多维特征（compute 输出 dict）
    CROSS_SECTION = "cross_section"    # 横截面可排序标量（compute_func 输出 Series/标量）


@dataclass(frozen=True)
class FactorSpec:
    """因子声明式规格（统一元数据载体）。"""

    name: str
    display_name: str
    kind: FactorKind
    category: str
    description: str
    provider: str                                  # 提供者标识：Provider 类名或来源库
    direction: str = "asc"                         # asc=越大越好；desc=越小越好
    data_source: str = "daily"                     # daily / daily_basic / fina
    required_fields: Tuple[str, ...] = ("close",)
    lookback_days: int = 0
    version: str = "1"

    def missing_fields(self, columns: Iterable[str]) -> List[str]:
        """返回传入数据缺失的必需字段（保持声明顺序，便于日志定位）。"""
        present = set(columns)
        return [field for field in self.required_fields if field not in present]

    def to_dict(self) -> Dict[str, Any]:
        """输出给 API / 前端的可序列化描述。"""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "kind": self.kind.value,
            "category": self.category,
            "description": self.description,
            "provider": self.provider,
            "direction": self.direction,
            "data_source": self.data_source,
            "required_fields": list(self.required_fields),
            "lookback_days": self.lookback_days,
            "version": self.version,
        }


class FactorRegistry:
    """因子注册表（类级单例，进程内共享）。"""

    _specs: Dict[str, FactorSpec] = {}
    _builtins_loaded: bool = False

    # ------------------------------------------------------------------
    # 注册 / 读取
    # ------------------------------------------------------------------

    @classmethod
    def register(cls, spec: FactorSpec, *, replace: bool = False) -> FactorSpec:
        """注册一个因子规格。

        同名冲突默认报错而不是覆盖：静默覆盖会让「两个 Provider 抢同一个因子名」
        这种问题在运行期完全不可见。
        """
        if spec.kind == FactorKind.FEATURE and not spec.required_fields:
            raise ValueError(f"FEATURE 因子 {spec.name} 必须声明 required_fields")

        existing = cls._specs.get(spec.name)
        if existing is not None and not replace:
            raise ValueError(
                f"因子名冲突：{spec.name} 已由 {existing.provider} 注册，"
                f"当前提供者为 {spec.provider}；确需覆盖请显式传 replace=True"
            )
        cls._specs[spec.name] = spec
        return spec

    @classmethod
    def get(cls, name: str) -> Optional[FactorSpec]:
        return cls._specs.get(name)

    @classmethod
    def require(cls, name: str) -> FactorSpec:
        """按名字取因子规格，不存在时显式报错并给出可用名字提示。"""
        spec = cls._specs.get(name)
        if spec is None:
            raise KeyError(
                f"未注册的因子 {name!r}；可用因子：{sorted(cls._specs)}"
            )
        return spec

    @classmethod
    def resolve(cls, names: Sequence[str]) -> List[FactorSpec]:
        """批量解析因子名（任一不存在即报错，不做静默跳过）。"""
        return [cls.require(name) for name in names]

    @classmethod
    def names(cls) -> List[str]:
        return sorted(cls._specs)

    @classmethod
    def list_specs(
        cls,
        *,
        kind: Optional[FactorKind] = None,
        category: Optional[str] = None,
    ) -> List[FactorSpec]:
        specs = list(cls._specs.values())
        if kind is not None:
            specs = [s for s in specs if s.kind == kind]
        if category is not None:
            specs = [s for s in specs if s.category == category]
        return sorted(specs, key=lambda s: s.name)

    @classmethod
    def describe(cls) -> List[Dict[str, Any]]:
        """列出全部因子的可序列化描述。"""
        return [spec.to_dict() for spec in cls.list_specs()]

    @classmethod
    def max_lookback_days(cls, names: Optional[Sequence[str]] = None) -> int:
        """返回给定因子集（默认全部）所需的回溯天数上限。"""
        specs = cls.resolve(names) if names else list(cls._specs.values())
        return max((spec.lookback_days for spec in specs), default=0)

    @classmethod
    def clear(cls) -> None:
        """清空注册表（仅供测试与显式重建）。"""
        cls._specs.clear()
        cls._builtins_loaded = False

    # ------------------------------------------------------------------
    # 内置因子投影
    # ------------------------------------------------------------------

    @classmethod
    def load_builtin_specs(cls, *, force: bool = False) -> "FactorRegistry":
        """把两个既有因子目录投影进注册表（幂等）。"""
        if cls._builtins_loaded and not force:
            return cls

        for provider in _builtin_feature_providers():
            cls.register(spec_from_provider(provider), replace=force)

        for spec in _cross_section_specs():
            cls.register(spec, replace=force)

        cls._builtins_loaded = True
        logger.debug(
            "FactorRegistry 已加载 %d 个因子（feature=%d / cross_section=%d）",
            len(cls._specs),
            len(cls.list_specs(kind=FactorKind.FEATURE)),
            len(cls.list_specs(kind=FactorKind.CROSS_SECTION)),
        )
        return cls


def load_builtin_specs(*, force: bool = False) -> FactorRegistry:
    """模块级便捷入口，语义等同于 ``FactorRegistry.load_builtin_specs``。"""
    return FactorRegistry.load_builtin_specs(force=force)


def _builtin_feature_providers() -> List[Any]:
    """实例化内置特征型因子 Provider。

    只导入 ``src/core/factors`` 内部模块与 pandas，不触碰数据库与网络，
    因此可以在注册表初始化阶段安全调用。
    """
    from src.core.factors.pattern_recognizer import PatternRecognizer
    from src.core.factors.trend_factors import TrendFactorProvider
    from src.core.factors.volatility_factors import VolatilityFactorProvider
    from src.core.factors.volume_price_factors import VolumePriceFactorProvider

    return [
        TrendFactorProvider(),
        VolatilityFactorProvider(),
        VolumePriceFactorProvider(),
        PatternRecognizer(),
    ]


def spec_from_provider(provider: Any) -> FactorSpec:
    """把 Provider 投影为 FactorSpec，并强制校验 IFactorProvider 协议。

    公开此函数是给第三方 / 插件式 Provider 的注册入口：自定义 Provider 只需满足
    ``IFactorProvider`` 并声明元数据，即可 ``FactorRegistry.register(spec_from_provider(p))``。
    """
    if not isinstance(provider, IFactorProvider):
        raise TypeError(
            f"因子提供者 {type(provider).__name__} 不满足 IFactorProvider 协议："
            "需要 name / category 属性与 compute(df, **kwargs) -> Dict"
        )

    return FactorSpec(
        name=provider.name,
        display_name=provider.display_name,
        kind=FactorKind.FEATURE,
        category=provider.category,
        description=provider.description,
        provider=type(provider).__name__,
        direction="asc",
        data_source="daily",
        required_fields=tuple(provider.required_fields),
        lookback_days=int(provider.lookback_days),
    )


def _cross_section_specs() -> List[FactorSpec]:
    """由 FactorLibrary 已注册的 FactorDefinition 投影出横截面因子规格。

    注意：导入 ``factor_selection`` 包会连带导入 ``FactorEngine`` /
    ``PortfolioBacktester`` 及其 ``mongo_manager`` 依赖（只构造管理器单例，不建立连接）。
    因此 ``load_builtin_specs()`` 并非纯内存操作，但在无 Mongo 环境下可安全调用。
    """
    from src.nodes.backtest_engine.factor_selection.factor_library import FactorLibrary

    return [
        FactorSpec(
            name=definition.name,
            display_name=definition.display_name,
            kind=FactorKind.CROSS_SECTION,
            category=str(definition.category.value),
            description=definition.description,
            provider="FactorLibrary",
            direction=definition.direction,
            data_source=definition.data_source,
            required_fields=tuple(definition.required_fields),
            lookback_days=int(definition.lookback_days),
        )
        for definition in FactorLibrary.all()
    ]
