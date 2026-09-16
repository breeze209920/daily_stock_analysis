# -*- coding: utf-8 -*-
"""回测实验与参数扫描服务。

职责：
1. 把「参数网格」展开成受校验的参数组合（校验统一委托 ``src/core/strategy`` 的契约，
   本模块不重复实现类型/范围/枚举校验）；
2. 逐个组合调用扫描执行器（``src/services/backtest_experiment_runners.py``），
   把指标写入实验台账；
3. 汇总最优参数，并把策略级绩效回传给 ``BacktestService.get_skill_summary``。

设计取舍：

- **增量可续跑**：``run_experiment`` 每次只执行 ``max_runs`` 个未完成组合，已完成的
  组合直接跳过。组合较多时可在多次调用中分批跑完，无需引入新的队列设施；
- **只写自己的台账**：不写 ``backtest_results``，避免参数扫描污染生产回测台账；
- **不伪造指标**：回传学习摘要时，组合策略没有的字段（方向命中率、单笔平均收益）
  一律留空，由下游取中性默认值；组合级指标以独立键暴露。
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core.strategy import (
    StrategyRegistry,
    StrategyScope,
    build_strategy_config,
    load_builtin_strategies,
)
from src.repositories.backtest_experiment_repo import BacktestExperimentRepository
from src.services.backtest_experiment_runners import (
    ExperimentRunner,
    get_runner,
    supported_strategy_names,
)

logger = logging.getLogger(__name__)

# 单个实验允许的最大组合数：防止网格写错导致组合爆炸
MAX_GRID_COMBINATIONS = 200
# 单次 run_experiment 调用的默认/最大执行组合数（可分批续跑）
DEFAULT_RUNS_PER_CALL = 5
HARD_MAX_RUNS_PER_CALL = 50

DEFAULT_OBJECTIVE_METRIC = "sharpe_ratio"
OBJECTIVE_DIRECTIONS = ("max", "min")


def _params_hash(params: Dict[str, Any]) -> str:
    """参数组合指纹：排序后取 md5，保证同一组合稳定唯一。"""
    payload = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def _extract_objective(metrics: Dict[str, Any], metric: str) -> Optional[float]:
    try:
        return float(metrics.get(metric))
    except (TypeError, ValueError):
        return None


class BacktestExperimentService:
    """参数扫描实验的编排服务。"""

    def __init__(
        self,
        *,
        repo: Optional[BacktestExperimentRepository] = None,
        runner_resolver: Callable[[str], ExperimentRunner] = get_runner,
    ):
        self.repo = repo or BacktestExperimentRepository()
        self._runner_resolver = runner_resolver
        load_builtin_strategies()

    # ------------------------------------------------------------------
    # 能力查询
    # ------------------------------------------------------------------

    def supported_targets(self) -> List[Dict[str, Any]]:
        """列出可扫描目标及其参数面与可用指标。"""
        targets: List[Dict[str, Any]] = []
        for name in supported_strategy_names():
            spec = StrategyRegistry.get(name)
            if spec is None:
                logger.warning("扫描执行器 %s 在策略注册表中不存在，已跳过", name)
                continue
            runner = self._runner_resolver(name)
            targets.append({
                "strategy_name": name,
                "display_name": spec.display_name,
                "description": spec.description,
                "scope": spec.scope.value,
                "params": spec.to_dict()["params"],
                "default_factors": list(spec.factors),
                "metrics": runner.metrics_documentation,
                "default_objective_metric": DEFAULT_OBJECTIVE_METRIC,
                "objective_directions": list(OBJECTIVE_DIRECTIONS),
                "max_combinations": MAX_GRID_COMBINATIONS,
                "max_runs_per_call": HARD_MAX_RUNS_PER_CALL,
            })
        return targets

    # ------------------------------------------------------------------
    # 网格展开
    # ------------------------------------------------------------------

    def expand_grid(
        self,
        strategy_name: str,
        base_params: Optional[Dict[str, Any]] = None,
        grid: Optional[Dict[str, Any]] = None,
    ) -> List[Tuple[Dict[str, Any], str]]:
        """把参数网格展开为去重后的 (完整参数, 指纹) 列表。

        每个组合都会走一次 ``StrategyRegistry.resolve_params``，
        因此类型转换、范围与枚举校验、默认值补齐全部复用策略契约。
        """
        spec = StrategyRegistry.require(strategy_name)
        declared = {param.name for param in spec.params}

        base = dict(base_params or {})
        axes_raw = dict(grid or {})
        unknown = sorted((set(base) | set(axes_raw)) - declared)
        if unknown:
            raise ValueError(
                f"策略 {strategy_name} 不支持的参数 {unknown}；可扫描参数：{sorted(declared)}"
            )
        if not axes_raw:
            raise ValueError("参数网格不能为空：至少声明一个维度的候选值")

        axis_names = sorted(axes_raw)
        axis_values = [self._normalize_axis(strategy_name, key, axes_raw[key]) for key in axis_names]

        combinations: List[Tuple[Dict[str, Any], str]] = []
        seen: set[str] = set()
        for combo in itertools.product(*axis_values):
            params = dict(base)
            params.update(dict(zip(axis_names, combo, strict=True)))
            resolved = StrategyRegistry.resolve_params(strategy_name, params)
            digest = _params_hash(resolved)
            if digest in seen:
                continue
            seen.add(digest)
            combinations.append((resolved, digest))

        if len(combinations) > MAX_GRID_COMBINATIONS:
            raise ValueError(
                f"参数组合数 {len(combinations)} 超过上限 {MAX_GRID_COMBINATIONS}；"
                "请减少维度或候选值"
            )
        return combinations

    def _normalize_axis(self, strategy_name: str, key: str, raw: Any) -> List[Any]:
        """归一化单个维度的候选值，并逐个提前校验（避免跑到一半才发现非法值）。"""
        values = list(raw) if isinstance(raw, (list, tuple, set)) else [raw]
        if not values:
            raise ValueError(f"维度 {key} 的候选值为空")
        for value in values:
            StrategyRegistry.resolve_params(strategy_name, {key: value})
        return values

    # ------------------------------------------------------------------
    # 实验生命周期
    # ------------------------------------------------------------------

    def create_experiment(
        self,
        *,
        name: str,
        strategy_name: str,
        start_date: str,
        end_date: str,
        grid: Dict[str, Any],
        base_params: Optional[Dict[str, Any]] = None,
        context: Optional[Dict[str, Any]] = None,
        objective_metric: str = DEFAULT_OBJECTIVE_METRIC,
        objective_direction: str = "max",
        description: Optional[str] = None,
        created_by: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建实验并落库全部参数组合（此时不执行任何回测）。"""
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("实验名称不能为空")
        if objective_direction not in OBJECTIVE_DIRECTIONS:
            raise ValueError(
                f"objective_direction 必须是 {list(OBJECTIVE_DIRECTIONS)} 之一，收到 {objective_direction!r}"
            )
        if not start_date or not end_date:
            raise ValueError("必须提供 start_date 与 end_date")
        if str(start_date) > str(end_date):
            raise ValueError("start_date 不能晚于 end_date")

        runner = self._runner_resolver(strategy_name)
        if objective_metric not in runner.metrics_documentation:
            raise ValueError(
                f"目标指标 {objective_metric!r} 不在 {strategy_name} 的可选指标内："
                f"{sorted(runner.metrics_documentation)}"
            )

        combinations = self.expand_grid(strategy_name, base_params, grid)

        # 试组装一次配置：把因子名等「非参数上下文」的合法性提前到创建阶段暴露，
        # 避免因一个笔误耗尽整轮扫描后才发现。
        if StrategyRegistry.require(strategy_name).scope == StrategyScope.CROSS_SECTION:
            build_strategy_config(
                strategy_name,
                {
                    **(context or {}),
                    "start_date": str(start_date),
                    "end_date": str(end_date),
                    **combinations[0][0],
                },
            )

        experiment = self.repo.create_experiment(
            name=clean_name,
            strategy_name=str(strategy_name),
            description=description,
            created_by=created_by,
            start_date=str(start_date),
            end_date=str(end_date),
            base_params_json=json.dumps(base_params or {}, ensure_ascii=False, sort_keys=True),
            grid_json=json.dumps(grid, ensure_ascii=False, sort_keys=True, default=str),
            context_json=json.dumps(context or {}, ensure_ascii=False, sort_keys=True, default=str),
            objective_metric=str(objective_metric),
            objective_direction=str(objective_direction),
            status="pending",
            total_runs=len(combinations),
        )
        self.repo.bulk_create_runs(
            experiment.id,
            [
                {
                    "run_index": index,
                    "params_json": json.dumps(params, ensure_ascii=False, sort_keys=True, default=str),
                    "params_hash": digest,
                }
                for index, (params, digest) in enumerate(combinations)
            ],
        )
        logger.info(
            "创建回测实验 #%s「%s」：策略=%s 组合数=%s 目标=%s(%s)",
            experiment.id, clean_name, strategy_name, len(combinations),
            objective_metric, objective_direction,
        )
        return self.get_experiment(experiment.id, with_runs=False)

    async def run_experiment(
        self,
        experiment_id: int,
        *,
        max_runs: Optional[int] = None,
        runner: Optional[ExperimentRunner] = None,
    ) -> Dict[str, Any]:
        """分批执行未完成的参数组合，并刷新实验汇总。"""
        experiment = self.repo.get_experiment(experiment_id)
        if experiment is None:
            raise ValueError(f"实验 {experiment_id} 不存在")
        if experiment.status == "running":
            raise RuntimeError(f"实验 {experiment_id} 正在执行中，请勿重复触发")

        runner = runner or self._runner_resolver(experiment.strategy_name)

        limit = DEFAULT_RUNS_PER_CALL if max_runs is None else int(max_runs)
        if limit <= 0:
            raise ValueError("max_runs 必须为正整数")
        limit = min(limit, HARD_MAX_RUNS_PER_CALL)

        # 上下文 = 实验级非参数输入（如因子集）+ 回测区间；区间以列字段为准
        context = {
            **json.loads(experiment.context_json or "{}"),
            "start_date": experiment.start_date,
            "end_date": experiment.end_date,
        }
        runs = self.repo.get_runs(experiment_id)
        pending = [row for row in runs if row.status != "completed"]
        batch = pending[:limit]

        self.repo.update_experiment(
            experiment_id,
            status="running",
            started_at=experiment.started_at or datetime.now(),
            error=None,
        )

        executed = 0
        for row in batch:
            params = json.loads(row.params_json or "{}")
            self.repo.update_run(row.id, status="running", started_at=datetime.now(), error=None)
            try:
                metrics = await runner(params, context)
                objective = _extract_objective(metrics, experiment.objective_metric)
                if objective is None:
                    logger.warning(
                        "实验 %s 组合 %s 未产出目标指标 %s",
                        experiment_id, row.params_hash, experiment.objective_metric,
                    )
                self.repo.update_run(
                    row.id,
                    status="completed",
                    metrics_json=json.dumps(metrics, ensure_ascii=False, default=str),
                    objective_value=objective,
                    error=None,
                    finished_at=datetime.now(),
                )
            except Exception as exc:  # noqa: BLE001 - 单组合失败不应中断整个实验
                logger.warning(
                    "实验 %s 组合 %s 执行失败: %s", experiment_id, row.params_hash, exc
                )
                self.repo.update_run(
                    row.id, status="failed", error=str(exc), finished_at=datetime.now()
                )
            executed += 1

        summary = self._refresh_experiment_state(experiment_id)
        return {
            "experiment": summary,
            "executed_runs": executed,
            "remaining_runs": max(0, len(pending) - executed),
        }

    def _refresh_experiment_state(self, experiment_id: int) -> Dict[str, Any]:
        """重算计数器与最优组合，并回收实验状态。"""
        experiment = self.repo.get_experiment(experiment_id)
        if experiment is None:
            raise ValueError(f"实验 {experiment_id} 不存在")

        runs = self.repo.get_runs(experiment_id)
        completed = [row for row in runs if row.status == "completed"]
        failed = [row for row in runs if row.status == "failed"]
        pending = [row for row in runs if row.status not in ("completed", "failed")]

        scored = [row for row in completed if row.objective_value is not None]
        best = None
        if scored:
            pick = max if experiment.objective_direction == "max" else min
            best = pick(scored, key=lambda row: row.objective_value)

        # running 只表示「正在执行」，用于并发保护；尚有未完成组合但当前未在执行时为
        # partial（可续跑）。若两者混用，分批续跑会被并发保护误拦。
        terminal = len(completed) + len(failed)
        if pending:
            status = "partial" if terminal else "pending"
        elif completed:
            status = "completed"
        else:
            status = "failed"

        fields: Dict[str, Any] = {
            "status": status,
            "total_runs": len(runs),
            "completed_runs": len(completed),
            "failed_runs": len(failed),
            "best_run_id": best.id if best else None,
            "best_objective_value": best.objective_value if best else None,
            "best_params_json": best.params_json if best else None,
        }
        if not pending:
            fields["finished_at"] = experiment.finished_at or datetime.now()
        if status == "failed" and not fields.get("error"):
            fields["error"] = "全部参数组合均执行失败"
        elif status != "failed":
            fields["error"] = None
        self.repo.update_experiment(experiment_id, **fields)
        return self.get_experiment(experiment_id, with_runs=False)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------

    def get_experiment(self, experiment_id: int, *, with_runs: bool = False) -> Dict[str, Any]:
        experiment = self.repo.get_experiment(experiment_id)
        if experiment is None:
            raise ValueError(f"实验 {experiment_id} 不存在")
        payload = experiment.to_dict()
        if with_runs:
            payload["runs"] = [row.to_dict() for row in self.repo.get_runs(experiment_id)]
        return payload

    def list_experiments(
        self,
        *,
        strategy_name: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        rows = self.repo.list_experiments(
            strategy_name=strategy_name, status=status, limit=limit, offset=offset
        )
        return {
            "total": self.repo.count_experiments(strategy_name=strategy_name),
            "items": [row.to_dict() for row in rows],
        }

    def delete_experiment(self, experiment_id: int) -> bool:
        return self.repo.delete_experiment(experiment_id)

    def best_params(self, strategy_name: str) -> Optional[Dict[str, Any]]:
        """取某策略最近一次完成实验的最优参数。"""
        experiment = self.repo.find_latest_completed_experiment(strategy_name)
        if experiment is None or not experiment.best_params_json:
            return None
        return {
            "strategy_name": strategy_name,
            "experiment_id": experiment.id,
            "experiment_name": experiment.name,
            "objective_metric": experiment.objective_metric,
            "objective_value": experiment.best_objective_value,
            "params": json.loads(experiment.best_params_json),
        }

    def get_learning_summary(self, strategy_name: str) -> Optional[Dict[str, Any]]:
        """把实验最优组合的绩效转成下游学习摘要形状。

        刻意只填充**真实存在**的字段：组合策略没有「方向命中率」与「单笔平均收益」
        的概念，因此这两项留空（由 ``BacktestService._pct_to_ratio`` 回落到中性值），
        组合级指标以独立键给出，避免把不存在的东西伪装成策略绩效。
        """
        experiment = self.repo.find_latest_completed_experiment(strategy_name)
        if experiment is None or not experiment.best_run_id:
            return None
        best = self.repo.get_run(experiment.best_run_id)
        if best is None or not best.metrics_json:
            return None

        metrics = json.loads(best.metrics_json)
        return {
            "strategy_id": strategy_name,
            "source": "backtest_experiment",
            "experiment_id": experiment.id,
            "experiment_name": experiment.name,
            "objective_metric": experiment.objective_metric,
            "objective_value": experiment.best_objective_value,
            "params": json.loads(best.params_json or "{}"),
            "computed_at": experiment.finished_at.isoformat() if experiment.finished_at else None,
            # 真实可得
            "win_rate_pct": metrics.get("win_rate"),
            # 组合策略不适用：留空让下游取中性默认值，而不是编造等价指标
            "direction_accuracy_pct": None,
            "avg_simulated_return_pct": None,
            "avg_stock_return_pct": None,
            # 组合级指标（独立键，避免被误读为单笔统计）
            "total_return_pct": metrics.get("total_return"),
            "annual_return_pct": metrics.get("annual_return"),
            "max_drawdown_pct": metrics.get("max_drawdown"),
            "sharpe_ratio": metrics.get("sharpe_ratio"),
            "trade_days": metrics.get("trade_days"),
        }
