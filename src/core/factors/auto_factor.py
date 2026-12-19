# -*- coding: utf-8 -*-
"""
LLM 驱动因子自提自评闭环（原型，opt-in）
=========================================================

借鉴 ``microsoft/RD-Agent`` 的 RD-Agent(Q) 思路：LLM 提出因子假设 →
生成表达式 → 计算因子值 → IC 评估 → 反馈迭代。做成**依赖注入 + 受限 DSL**
的安全原型：

安全边界（关键）：
- LLM 只能产出**受限表达式 DSL**，绝不允许任意 Python。用 ``ast.parse`` +
  节点白名单校验，仅允许数值常量、算术运算、预置函数名与字段名；
- 禁止属性访问、下标、lambda、推导式、调用非白名单函数等；
- 表达式在受控命名空间求值，函数全部来自 ``alpha101_ops``，不含副作用。

Type signature::

    llm_fn(prompt: str) -> str   # 注入任意 LLM 客户端（测试可用 lambda）

模块不主动调用网络/数据库；由调用方决定是否接入真实 LLM。默认关闭
（``AGENT_AUTO_FACTOR_ENABLED``），不进入主分析流程。

参考：RD-Agent (MIT), arXiv:2505.15155。
"""

from __future__ import annotations

import ast
import logging
import operator
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from src.core.factors.alpha101_ops import (
    delta,
    delay,
    returns_of,
    sanitize_factor_series,
    ts_argmax,
    ts_corr,
    ts_decay_linear,
    ts_max,
    ts_min,
    ts_rank,
    ts_sum,
    volume_of,
)
from src.core.factors.factor_evaluation import evaluate_factor

logger = logging.getLogger(__name__)

LLMFn = Callable[[str], str]


# ---------------------------------------------------------------------------
# 受限表达式 DSL
# ---------------------------------------------------------------------------

_ALLOWED_FUNCS: Dict[str, Callable] = {
    "ts_rank": ts_rank,
    "ts_argmax": ts_argmax,
    "ts_sum": ts_sum,
    "ts_decay_linear": ts_decay_linear,
    "ts_corr": ts_corr,
    "ts_max": ts_max,
    "ts_min": ts_min,
    "delta": delta,
    "delay": delay,
    # 标量与 Series 双向兼容：DSL 校验器允许数值常量作参数（如 ``log(20)``），
    # 若算子只认 Series，求值阶段抛 AttributeError 会击穿整个迭代闭环。
    "abs": lambda s: s.abs() if hasattr(s, "abs") else abs(s),
    "sign": lambda s: np.sign(s),
    "log": (
        lambda s: np.log(s.clip(lower=1e-9))
        if hasattr(s, "clip")
        else np.log(max(float(s), 1e-9))
    ),
}

_ALLOWED_FIELDS = {"open", "high", "low", "close", "vol", "returns", "vwap"}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class UnsafeExpressionError(ValueError):
    """LLM 生成的表达式越过了 DSL 白名单。"""


class _Validator(ast.NodeVisitor):
    def visit_Expression(self, node: ast.Expression) -> None:  # noqa: N802
        self.visit(node.body)

    def visit_Constant(self, node: ast.Constant) -> None:  # noqa: N802
        if not isinstance(node.value, (int, float)):
            raise UnsafeExpressionError(f"仅允许数值常量，收到 {type(node.value).__name__}")

    def visit_Name(self, node: ast.Name) -> None:  # noqa: N802
        if node.id not in _ALLOWED_FIELDS and node.id not in _ALLOWED_FUNCS:
            raise UnsafeExpressionError(f"未知标识符: {node.id}")

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise UnsafeExpressionError("仅允许调用白名单函数")
        for arg in node.args:
            self.visit(arg)
        if node.keywords:
            raise UnsafeExpressionError("不允许关键字参数")

    def visit_BinOp(self, node: ast.BinOp) -> None:  # noqa: N802
        if type(node.op) not in _BIN_OPS:
            raise UnsafeExpressionError(f"不支持的二元运算: {type(node.op).__name__}")
        self.visit(node.left)
        self.visit(node.right)

    def visit_UnaryOp(self, node: ast.UnaryOp) -> None:  # noqa: N802
        if type(node.op) not in _UNARY_OPS:
            raise UnsafeExpressionError(f"不支持的一元运算: {type(node.op).__name__}")
        self.visit(node.operand)

    def generic_visit(self, node: ast.AST) -> None:
        raise UnsafeExpressionError(f"不支持的语法节点: {type(node).__name__}")


def validate_expression(expr: str) -> ast.Expression:
    """校验表达式合法性；不合法抛出 ``UnsafeExpressionError``。"""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpressionError(f"表达式语法错误: {exc}") from exc
    _Validator().visit(tree)
    return tree


def _eval_node(node: ast.AST, env: Dict[str, pd.Series]):
    """求值节点：常量保持标量 float（供 rolling window 等使用），字段为 Series。"""
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in _ALLOWED_FUNCS:
            raise UnsafeExpressionError("函数不能作为值使用")
        return env[node.id]
    if isinstance(node, ast.Call):
        fn = _ALLOWED_FUNCS[node.func.id]
        args = [_eval_node(a, env) for a in node.args]
        # 数字型函数参数（如 window）必须是 int，不要把 float 传进 rolling。
        args = [int(a) if isinstance(a, float) and a.is_integer() and i > 0 else a
                for i, a in enumerate(args)]
        return fn(*args)
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, env)
        right = _eval_node(node.right, env)
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp):
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand, env))
    raise UnsafeExpressionError(f"无法求值节点: {type(node).__name__}")


def compute_expression(expr: str, panel: pd.DataFrame) -> pd.Series:
    """在单只股票 df 上求值受限表达式，返回与 index 对齐的因子值。

    列名约定：优先读取 open/high/low/close/vol；若 df 只有一列（如宽表
    ``panel[[code]]`` 取出的单股票收盘价），把该列视作 close。
    """
    tree = validate_expression(expr)
    frame = panel
    if "close" not in frame.columns and frame.shape[1] >= 1:
        frame = frame.rename(columns={frame.columns[0]: "close"})

    env: Dict[str, pd.Series] = {
        col: frame[col].astype(float) for col in _ALLOWED_FIELDS if col in frame.columns
    }
    if "close" not in env:
        raise UnsafeExpressionError("面板缺少 close 列且无法推断")
    if "returns" not in env:
        env["returns"] = returns_of(env["close"])
    if "vwap" not in env:
        high = env.get("high", env["close"])
        low = env.get("low", env["close"])
        env["vwap"] = (high + low + env["close"]) / 3.0
    if "vol" not in env:
        env["vol"] = volume_of(frame) if "vol" in frame.columns or "volume" in frame.columns else pd.Series(1.0, index=frame.index)
    result = _eval_node(tree.body, env)
    if not isinstance(result, pd.Series):
        result = pd.Series(result, index=frame.index)
    return sanitize_factor_series(result)


# ---------------------------------------------------------------------------
# 迭代闭环
# ---------------------------------------------------------------------------


@dataclass
class FactorProposal:
    """一次因子提案评估结果。"""

    expression: str
    accepted: bool
    ic_mean: float = 0.0
    rank_ic_mean: float = 0.0
    error: str = ""


@dataclass
class AutoFactorResult:
    """一轮自提自评闭环的完整结果。"""

    proposals: List[FactorProposal] = field(default_factory=list)
    best_expression: str = ""
    best_ic: float = 0.0
    iterations: int = 0

    def summary(self) -> str:
        lines = [f"AutoFactor: {len(self.proposals)} 提案, {self.iterations} 轮迭代"]
        for p in self.proposals:
            status = "接受" if p.accepted else "拒绝"
            lines.append(f"  [{status}] IC={p.ic_mean:+.3f} RankIC={p.rank_ic_mean:+.3f} {p.expression[:70]}")
        if self.best_expression:
            lines.append(f"  最优: {self.best_expression} (IC={self.best_ic:+.3f})")
        return "\n".join(lines)


_DEFAULT_PROMPT = """你是量化因子研究助手。请提出一个用于 A 股选股的时序因子表达式。
只能使用这些函数: {funcs}
只能使用这些字段: {fields}
只输出一行表达式，不要解释。例如: ts_rank(close, 20) - ts_rank(close, 60)
"""


def run_auto_factor(
    llm_fn: LLMFn,
    factor_panel: pd.DataFrame,
    forward_returns: pd.DataFrame,
    *,
    max_iterations: int = 3,
    min_ic: float = 0.02,
    prompt_template: str = _DEFAULT_PROMPT,
) -> AutoFactorResult:
    """运行 LLM 因子自提自评闭环。

    Args:
        llm_fn: 注入的 LLM 函数，输入 prompt 返回表达式字符串。
        factor_panel: 宽表，index=trade_date，columns=ts_code，values=因子输入
                      （至少含 close；high/low/open/vol/returns 可选）。
        forward_returns: ``compute_forward_returns`` 产出的 long-format 前瞻收益。
        max_iterations: 迭代轮数。
        min_ic: 接受因子的 IC 绝对阈值（避免噪声）。

    每轮：让 LLM 基于上一轮反馈提新表达式 → 校验 → 在多只股票上计算因子值 →
    组装 long-format 面板 → 评估 IC → 记录接受/拒绝并把反馈写进下一轮 prompt。
    """
    result = AutoFactorResult()
    feedback = ""

    # 用少量代表性股票做因子计算（避免全市场求值成本），再与前瞻收益对齐。
    sample_codes = list(factor_panel.columns[:30])

    for iteration in range(max_iterations):
        result.iterations = iteration + 1
        prompt = prompt_template.format(
            funcs=", ".join(sorted(_ALLOWED_FUNCS)),
            fields=", ".join(sorted(_ALLOWED_FIELDS)),
        )
        if feedback:
            prompt += f"\n上一轮反馈（请据此改进）:\n{feedback}"

        try:
            raw = llm_fn(prompt) or ""
            # 取第一行、剥离代码块标记
            expr = raw.strip().splitlines()[0].strip().strip("`").strip()
        except Exception as exc:  # noqa: BLE001
            result.proposals.append(FactorProposal("", False, error=f"LLM 调用失败: {exc}"))
            feedback = f"上一轮 LLM 调用失败，请重新提出表达式。"
            continue

        try:
            validate_expression(expr)
        except UnsafeExpressionError as exc:
            result.proposals.append(FactorProposal(expr, False, error=f"不安全表达式: {exc}"))
            feedback = f"表达式 {expr!r} 不安全/非法: {exc}。请只用白名单函数与字段。"
            continue

        # 在样本股票上计算因子值，组装 long-format。
        # DSL 校验只保证语法白名单，运行时类型错误（如 ts_corr(close, 5, 3) 把标量
        # 当序列、rolling 窗口为 0）仍可能在求值/评估阶段抛出。这里必须逐轮兜底：
        # 把坏表达式降级为"拒绝 + 反馈"，否则单条坏表达式会击穿整个迭代闭环，
        # 后续轮次根本不执行（与"反馈迭代"的设计目标直接冲突）。
        factor_rows: List[pd.DataFrame] = []
        runtime_error: Optional[str] = None
        for code in sample_codes:
            if code not in factor_panel.columns:
                continue
            single = factor_panel[[code]].copy()
            try:
                factor_values = compute_expression(expr, single)
            except Exception as exc:  # noqa: BLE001 - 任意求值异常都降级为拒绝
                runtime_error = f"{type(exc).__name__}: {exc}"
                break
            factor_rows.append(
                pd.DataFrame(
                    {"trade_date": factor_panel.index, "ts_code": code, "factor": factor_values}
                )
            )
        if runtime_error is not None:
            result.proposals.append(
                FactorProposal(expr, False, error=f"表达式求值失败: {runtime_error}")
            )
            feedback = (
                f"表达式 {expr!r} 运行时求值失败: {runtime_error}；"
                "请检查函数参数类型（序列函数须传字段、窗口须为正整数）并重新提出。"
            )
            continue
        if not factor_rows:
            result.proposals.append(FactorProposal(expr, False, error="无可用股票数据"))
            continue

        factor_long = pd.concat(factor_rows, ignore_index=True)
        merged = factor_long.merge(forward_returns, on=["trade_date", "ts_code"], how="inner")
        if merged.empty:
            result.proposals.append(FactorProposal(expr, False, error="因子与前瞻收益无交集"))
            continue

        try:
            report = evaluate_factor(merged)
            ic_mean = float(report["ic"]["ic_mean"])
            ric_mean = float(report["rank_ic"]["ic_mean"])
        except Exception as exc:  # noqa: BLE001 - 评估异常同样降级为拒绝，不中断闭环
            result.proposals.append(
                FactorProposal(expr, False, error=f"因子评估失败: {type(exc).__name__}: {exc}")
            )
            feedback = f"表达式 {expr!r} 评估失败: {exc}；请换一个可评估的表达式。"
            continue
        accepted = abs(ic_mean) >= min_ic
        result.proposals.append(
            FactorProposal(expr, accepted, ic_mean=ic_mean, rank_ic_mean=ric_mean)
        )
        if accepted and abs(ic_mean) > abs(result.best_ic):
            result.best_expression = expr
            result.best_ic = ic_mean
        feedback = (
            f"表达式 {expr!r} 得到 IC={ic_mean:+.4f}, RankIC={ric_mean:+.4f}；"
            + ("已达标。" if accepted else f"未达阈值 {min_ic}，请提出更强的因子。")
        )

    return result


__all__ = [
    "UnsafeExpressionError",
    "validate_expression",
    "compute_expression",
    "FactorProposal",
    "AutoFactorResult",
    "run_auto_factor",
]
