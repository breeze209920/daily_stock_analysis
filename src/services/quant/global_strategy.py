# -*- coding: utf-8 -*-
"""全局最优策略层：多因子选股 → 持仓盯盘 → 动态止盈止损 → 闭环编排。

定位（为什么新建本模块，而不是改 screening / exit_policy / Alert Center）
------------------------------------------------------------------------
本仓库已具备四类底层零件，但缺少把它们串联成**确定性、可解释、可回测**的
全局策略内核的一层：

    · OHLC 预测        ── src/services/kronos/service.py、sim_trading/prediction_levels.py
    · 四价强弱榜/精度   ── src/services/ledger_four_price_rank.py（含 accuracy=high）
    · 盯盘提醒基础设施   ── Alert Center（rules/triggers/notifications + cooldown + severity）
    · 止盈止损决策       ── src/sim_trading/exit_policy.py（固定/移动止盈、目标位止盈）

现有 ``api/v1/endpoints/screening.py`` 是 **LLM prompt 驱动**的叙事式选股，
不是量化多因子加权；``exit_policy`` 只做单笔决策、无「动态线状态」与手动调参。
本模块补齐这一层，并严格遵循仓库约束：

    · 复用 ``exit_policy.evaluate_exit_decision`` 的语义，不重写止盈止损规则；
    · 纯逻辑 + 依赖注入（数据由调用方传入），不碰 DB / 网络 / 时钟 IO，便于单测与回测；
    · 所有阈值集中在可序列化的 dataclass 配置里，默认值来自实盘口径但不写死在判断分支；
    · **不静默降级**：任何数据缺失/口径不一致都在输出里给出明确 ``status``/``reason``；
    · 输出逐票 ``trace``（入选理由 / 触发条件 / 因子分），供人工复核与迭代审计。

四个可独立使用的入口
--------------------
1. :func:`select_pool`            —— 多因子加权选股，输出标的池（含触发条件/阈值/数量控制）
2. :func:`evaluate_monitor_signals` —— 持仓全维度盯盘信号（价格异动/量能异常/趋势拐点/区间突破）
3. :func:`evaluate_dynamic_exit`   —— 基于 HLC 的动态止盈止损线 + 移动止盈/回撤止损/关键位突破
4. :func:`run_pipeline`            —— 选股→盯盘→止盈止损的闭环编排 + 校验标准 + 迭代度量

风控与合规边界
--------------
本模块只输出**决策与信号**，不直接下单；下单仍由 auto_trader / exit_policy 的执行侧负责，
保持「决策—执行」职责分离，避免与现有交易链路产生平行实现。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.utils.numbers import finite_float_or

# 复用现有止盈止损语义（仓库硬规则：优先复用，不新增平行实现）
try:
    from src.sim_trading.exit_policy import evaluate_exit_decision as _legacy_exit_decision
except ImportError:  # pragma: no cover - 独立单测/脚本环境兜底
    _legacy_exit_decision = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# 通用数值工具
# ---------------------------------------------------------------------------

def _num(value: Any, default: float = 0.0) -> float:
    # 薄委托：历史语义（非法/NaN/Inf -> float(default)）由公共 finite_float_or 承载，
    # 保留 _num 名称以兼容 external import（global_strategy_state.py）。
    return finite_float_or(value, default)


def _opt_num(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _prob_0_1(value: Any) -> Optional[float]:
    """概率统一归一化到 0~1。

    仓库存在两种口径：评分快照 ``prob_up`` 是 0~1，四价榜导出是百分数（如 68.8）。
    这里按值域自动判别（>1 视为百分数），避免门槛比较与因子打分口径错位。
    """
    raw = _opt_num(value)
    if raw is None:
        return None
    return _clamp(raw / 100.0 if raw > 1.0 else raw, 0.0, 1.0)


def _percentile_rank(values: Sequence[float], value: float) -> float:
    """全样本百分位（0~100）；并列取平均秩，样本不足返回 50。"""
    if not values:
        return 50.0
    lower = sum(1 for v in values if v < value)
    equal = sum(1 for v in values if v == value)
    if equal == 0:
        return round(100.0 * lower / len(values), 2)
    return round(100.0 * (lower + (equal - 1) / 2.0) / len(values), 2)


# ---------------------------------------------------------------------------
# 配置：所有阈值集中、可序列化（对应需求「明确筛选阈值/标的数量控制/分级」）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SelectionConfig:
    """选股策略配置。默认值是实盘起点，调用方可用 ``dataclasses.replace`` 调整。"""

    # 多因子权重（内部自动归一化，无需手工加总为 1）
    weight_strength: float = 0.35     # 强弱：四价综合分 / 预期涨幅全市场百分位
    weight_direction: float = 0.20   # 方向：上涨概率 prob_up
    weight_fillability: float = 0.15 # 可成交：预测低点可成交概率 fill_prob
    weight_accuracy: float = 0.20    # 精度：近 3 期准确率/精准率
    weight_low_risk: float = 0.10    # 低风险：振幅越小越高分（反向因子）

    # 硬门槛（触发条件）
    min_expected_pct: float = 1.0       # 预期收盘涨幅下限（%）
    min_prob_up: float = 0.55           # 上涨概率下限
    min_fill_prob: float = 0.50         # 可成交概率下限（过滤虚高不可成交涨幅）
    min_rr_ratio: float = 1.5           # 风险收益比下限
    require_high_accuracy: bool = True  # 精度门槛：近3期准确率≥2/3 且精准率≥1/2
    min_accuracy_rate: float = 2.0 / 3.0
    min_precise_rate: float = 1.0 / 2.0
    min_recent_verified: int = 3        # 参与精度判定的最小已核验期数
    exclude_degraded: bool = True       # 剔除降级/兜底档（无全市场量化快照）

    # 数量与仓位控制
    max_symbols: int = 10
    max_weight_per_symbol: float = 0.15  # 单票权重上限（15%）
    max_weight_total: float = 0.80       # 标的池总仓位上限（留 20% 现金）


@dataclass(frozen=True)
class MonitorConfig:
    """盯盘分级阈值。severity 与 Alert Center 的 info/warning/critical 对齐。"""

    price_move_warn_pct: float = 5.0     # 日内异动 warning（|涨跌幅|%）
    price_move_critical_pct: float = 8.0 # 日内异动 critical
    volume_ratio_warn: float = 2.0       # 量比 warning
    volume_ratio_critical: float = 3.5   # 量比 critical
    ma_fast: int = 5                     # 趋势拐点：快线
    ma_slow: int = 20                    # 趋势拐点：慢线
    band_break_pct: float = 0.3          # 触及预测区间上/下沿的提示阈值（%）


@dataclass(frozen=True)
class ExitConfig:
    """动态止盈止损配置。与 exit_policy 默认值一致，便于无缝复用。"""

    stop_loss_pct: float = 0.05          # 固定止损 5%
    take_profit_pct: float = 0.12        # 固定止盈 12%
    pred_target_enabled: bool = True     # 目标位（预测高位）止盈
    pred_target_min_profit_pct: float = 0.0
    trailing_enabled: bool = True        # 移动止盈
    trailing_trigger_pct: float = 0.05   # 浮盈达 5% 后启用（2026-12-19 收紧，原 8% 对日内冲高回落过宽）
    trailing_drawdown_pct: float = 0.025  # 从高点回撤 2.5% 触发（原 4%）
    chandelier_stop_pct: float = 0.06    # 吊灯止损：从持仓期最高价回撤 6%（只上移不下移）
    break_low_stop: bool = True          # 跌破预测低点 → 止损
    break_high_hold: bool = True         # 突破预测高位 → 持有并上移止损线


# ---------------------------------------------------------------------------
# 1) 多因子选股引擎
# ---------------------------------------------------------------------------

@dataclass
class CandidateVerdict:
    """单只候选的判定结果（可解释、可审计）。"""

    stock_code: str
    stock_name: str = ""
    status: str = "rejected"            # selected / rejected
    total_score: float = 0.0
    factors: dict[str, float] = field(default_factory=dict)
    gates: dict[str, bool] = field(default_factory=dict)
    rr_ratio: Optional[float] = None
    weight: float = 0.0
    reasons: list[str] = field(default_factory=list)
    target_date: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SelectionResult:
    """选股输出：标的池 + 元信息 + 剔除统计。"""

    target_date: Optional[str]
    status: str                          # ok / no_candidates / invalid_input
    pool: list[CandidateVerdict] = field(default_factory=list)
    evaluated: int = 0
    rejected_by_gate: dict[str, int] = field(default_factory=dict)
    config: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_date": self.target_date,
            "status": self.status,
            "pool": [v.to_dict() for v in self.pool],
            "evaluated": self.evaluated,
            "rejected_by_gate": self.rejected_by_gate,
            "config": self.config,
            "note": self.note,
        }


def _high_accuracy(c: Mapping[str, Any], cfg: SelectionConfig) -> tuple[bool, str]:
    """精度门槛：近 3 期已核验、准确率与精准率均达标；缺失按不达标处理（不静默放行）。"""
    verified = int(_num(c.get("recent_verified")))
    acc = _opt_num(c.get("recent_accurate_pct"))
    prec = _opt_num(c.get("recent_precise_pct"))
    if verified < cfg.min_recent_verified or acc is None or prec is None:
        return False, f"精度样本不足(verified={verified},acc={acc},precise={prec})"
    # 字段口径：百分数（如 66.67 表示 2/3）。兼容 0~1 小数口径。
    acc_rate = acc / 100.0 if acc > 1.0 else acc
    prec_rate = prec / 100.0 if prec > 1.0 else prec
    if acc_rate + 1e-9 < cfg.min_accuracy_rate or prec_rate + 1e-9 < cfg.min_precise_rate:
        return False, f"精度不达标(acc={acc_rate:.2%},precise={prec_rate:.2%})"
    return True, ""


def select_pool(
    candidates: Sequence[Mapping[str, Any]],
    config: Optional[SelectionConfig] = None,
    *,
    target_date: Optional[str] = None,
) -> SelectionResult:
    """多因子加权选股。

    输入 ``candidates`` 是四价榜/评分快照的行字典，至少包含 ``stock_code``；
    其余字段（expected_pct / prob_up / fill_prob / composite_score /
    recent_verified / recent_accurate_pct / recent_precise_pct / amplitude_pct /
    predicted_high / predicted_low / anchor_close / degraded / engine_tier）缺失时
    按「门槛不通过」处理，**不静默放行**。

    流程：数据完整性 → 硬门槛（gates）→ 多因子打分（全市场百分位）→ 风险收益比
    → 按总分排序取 top-N → 仓位分配（单票/总量上限）。
    """
    cfg = config or SelectionConfig()
    if not candidates:
        return SelectionResult(target_date=target_date, status="no_candidates", config=asdict(cfg))

    usable = [c for c in candidates if str(c.get("stock_code") or "").strip()]
    if not usable:
        return SelectionResult(
            target_date=target_date, status="invalid_input", evaluated=len(candidates),
            config=asdict(cfg), note="无任何有效 stock_code")

    # 全市场百分位基准（用门槛前的全量样本，保证「同一份全量样本上归一」）
    expected_vals = [_num(c.get("expected_pct")) for c in usable]
    strength_raw = [
        _num(c.get("composite_score")) if c.get("composite_score") is not None
        else _num(c.get("expected_pct"))
        for c in usable
    ]
    amp_vals = [_num(c.get("amplitude_pct")) for c in usable]

    wsum = sum([
        cfg.weight_strength, cfg.weight_direction, cfg.weight_fillability,
        cfg.weight_accuracy, cfg.weight_low_risk,
    ]) or 1.0

    verdicts: list[CandidateVerdict] = []
    rejected: dict[str, int] = {}

    for c, exp, st_raw, amp in zip(usable, expected_vals, strength_raw, amp_vals, strict=False):
        code = str(c.get("stock_code") or "").strip()
        v = CandidateVerdict(
            stock_code=code,
            stock_name=str(c.get("stock_name") or ""),
            target_date=str(c.get("target_date") or target_date or "") or None,
        )

        # ---- 数据完整性 ----
        anchor = _opt_num(c.get("anchor_close"))
        pred_high = _opt_num(c.get("predicted_high"))
        pred_low = _opt_num(c.get("predicted_low"))
        has_ohlc = anchor is not None and anchor > 0 and pred_high is not None and pred_low is not None
        degraded = _as_bool(c.get("degraded"))
        data_ok = has_ohlc and not (cfg.exclude_degraded and degraded)
        v.gates["data_available"] = data_ok
        if not data_ok:
            key = "degraded_tier" if degraded else "incomplete_ohlc"
            rejected[key] = rejected.get(key, 0) + 1
            v.reasons.append(f"数据不可用({key})")
            verdicts.append(v)
            continue

        # ---- 硬门槛 ----
        prob_up = _prob_0_1(c.get("prob_up"))
        fill_prob = _prob_0_1(c.get("fill_prob"))
        gates = {
            "expected_pct": exp >= cfg.min_expected_pct,
            "prob_up": prob_up is not None and prob_up >= cfg.min_prob_up,
            "fill_prob": fill_prob is not None and fill_prob >= cfg.min_fill_prob,
        }
        if cfg.require_high_accuracy:
            acc_ok, acc_reason = _high_accuracy(c, cfg)
            gates["accuracy"] = acc_ok
            if not acc_ok:
                v.reasons.append(acc_reason)
        v.gates.update(gates)
        failed = [name for name, ok in gates.items() if not ok]
        if failed:
            for name in failed:
                rejected[name] = rejected.get(name, 0) + 1
            v.reasons.append("门槛未过:" + ",".join(failed))
            verdicts.append(v)
            continue

        # ---- 风险收益比 ----
        # reward = 预期收盘涨幅（%）；risk = 锚点到预测低点的下行空间（%）。
        # 二者同为百分比、口径可比；下行空间为 0 时用振幅代理，避免除零导致 rr 虚高。
        downside_pct = (_num(anchor) - _num(pred_low)) / _num(anchor) * 100.0
        risk_pct = downside_pct if downside_pct > 0 else max(amp, 0.01)
        rr = exp / risk_pct if risk_pct > 0 else 0.0
        v.rr_ratio = round(rr, 3)
        v.gates["rr_ratio"] = rr >= cfg.min_rr_ratio
        if rr < cfg.min_rr_ratio:
            rejected["rr_ratio"] = rejected.get("rr_ratio", 0) + 1
            v.reasons.append(f"风险收益比不足({rr:.2f}<{cfg.min_rr_ratio})")
            verdicts.append(v)
            continue

        # ---- 多因子打分（全市场百分位归一）----
        f_strength = _percentile_rank(strength_raw, st_raw)
        f_direction = _clamp(_num(prob_up) * 100.0, 0.0, 100.0)  # prob_up/fill_prob 已在上方归一到 0~1
        f_fill = _clamp(_num(fill_prob) * 100.0, 0.0, 100.0)
        acc = _opt_num(c.get("recent_accurate_pct")) or 0.0
        prec = _opt_num(c.get("recent_precise_pct")) or 0.0
        acc = acc / 100.0 if acc > 1.0 else acc
        prec = prec / 100.0 if prec > 1.0 else prec
        f_accuracy = _clamp((acc + prec) / 2.0 * 100.0, 0.0, 100.0)
        f_lowrisk = _percentile_rank([-x for x in amp_vals], -amp)  # 振幅越小分越高
        v.factors = {
            "strength": round(f_strength, 2),
            "direction": round(f_direction, 2),
            "fillability": round(f_fill, 2),
            "accuracy": round(f_accuracy, 2),
            "low_risk": round(f_lowrisk, 2),
        }
        v.total_score = round((
            cfg.weight_strength * f_strength
            + cfg.weight_direction * f_direction
            + cfg.weight_fillability * f_fill
            + cfg.weight_accuracy * f_accuracy
            + cfg.weight_low_risk * f_lowrisk
        ) / wsum, 2)
        v.status = "selected"
        v.reasons.append(
            f"五因子综合{v.total_score:.1f}、风险收益比{rr:.2f}、"
            f"预期涨幅{exp:.2f}%达门槛"
        )
        verdicts.append(v)

    selected = sorted(
        (v for v in verdicts if v.status == "selected"),
        key=lambda v: (-v.total_score, -(_num(v.rr_ratio)), v.stock_code),
    )[: max(0, cfg.max_symbols)]

    # 仓位分配：等权基准，受单票上限与总量上限约束
    if selected:
        cap = min(cfg.max_weight_per_symbol, cfg.max_weight_total / len(selected))
        weight = round(cap, 4)
        for v in selected:
            v.weight = weight

    note = ""
    if len(usable) < len(candidates):
        note = f"输入 {len(candidates)} 条，{len(candidates) - len(usable)} 条因无 stock_code 丢弃"
    return SelectionResult(
        target_date=target_date or next((v.target_date for v in selected if v.target_date), None),
        status="ok" if selected else "no_candidates",
        pool=selected,
        evaluated=len(usable),
        rejected_by_gate=rejected,
        config=asdict(cfg),
        note=note,
    )


# ---------------------------------------------------------------------------
# 2) 盯盘信号引擎
# ---------------------------------------------------------------------------

@dataclass
class MonitorSignal:
    stock_code: str
    scenario: str        # price_move / volume_spike / trend_pivot / band_break
    severity: str        # info / warning / critical
    observed: Optional[float]
    threshold: Optional[float]
    direction: str       # up / down / flat
    message: str
    data_timestamp: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_monitor_signals(
    positions: Sequence[Mapping[str, Any]],
    config: Optional[MonitorConfig] = None,
) -> list[MonitorSignal]:
    """持仓全维度盯盘信号。

    每只持仓 ``position`` 字段：``stock_code``、``change_pct``（日内涨跌幅%）、
    ``volume_ratio``（量比）、``ma_fast``/``ma_slow`` 或 ``ma_series``（均线值/序列）、
    ``last_price``、``predicted_high``/``predicted_low``、``data_timestamp``。
    缺失字段不产生信号（视为「无证据」，不静默报警）。
    """
    cfg = config or MonitorConfig()
    out: list[MonitorSignal] = []

    for p in positions:
        code = str(p.get("stock_code") or "").strip()
        if not code:
            continue
        ts = p.get("data_timestamp")

        # 价格异动
        change = _opt_num(p.get("change_pct"))
        if change is not None:
            magnitude = abs(change)
            if magnitude >= cfg.price_move_critical_pct:
                sev = "critical"
            elif magnitude >= cfg.price_move_warn_pct:
                sev = "warning"
            else:
                sev = ""
            if sev:
                out.append(MonitorSignal(
                    code, "price_move", sev, round(change, 2),
                    cfg.price_move_critical_pct if sev == "critical" else cfg.price_move_warn_pct,
                    "up" if change > 0 else "down",
                    f"价格异动 {change:+.2f}%（{'上' if change > 0 else '下'}行）", ts))

        # 量能异常
        vr = _opt_num(p.get("volume_ratio"))
        if vr is not None:
            if vr >= cfg.volume_ratio_critical:
                sev = "critical"
            elif vr >= cfg.volume_ratio_warn:
                sev = "warning"
            else:
                sev = ""
            if sev:
                out.append(MonitorSignal(
                    code, "volume_spike", sev, round(vr, 2),
                    cfg.volume_ratio_critical if sev == "critical" else cfg.volume_ratio_warn,
                    "up", f"量比 {vr:.2f} 倍，成交异常放大", ts))

        # 趋势拐点（快线上穿/下穿慢线）
        ma_f = _opt_num(p.get("ma_fast"))
        ma_s = _opt_num(p.get("ma_slow"))
        prev_f = _opt_num(p.get("prev_ma_fast"))
        prev_s = _opt_num(p.get("prev_ma_slow"))
        if None not in (ma_f, ma_s, prev_f, prev_s):
            prev_diff = _num(prev_f) - _num(prev_s)
            cur_diff = _num(ma_f) - _num(ma_s)
            if prev_diff <= 0 < cur_diff:
                out.append(MonitorSignal(code, "trend_pivot", "warning", round(cur_diff, 4), 0.0,
                                         "up", f"MA{cfg.ma_fast} 上穿 MA{cfg.ma_slow}，趋势转强", ts))
            elif prev_diff >= 0 > cur_diff:
                out.append(MonitorSignal(code, "trend_pivot", "warning", round(cur_diff, 4), 0.0,
                                         "down", f"MA{cfg.ma_fast} 下穿 MA{cfg.ma_slow}，趋势转弱", ts))

        # 预测区间突破
        last = _opt_num(p.get("last_price"))
        high = _opt_num(p.get("predicted_high"))
        low = _opt_num(p.get("predicted_low"))
        if last is not None and high is not None and last >= high * (1 - cfg.band_break_pct / 100.0):
            out.append(MonitorSignal(code, "band_break", "info", round(last, 3), round(high, 3),
                                     "up", "逼近/突破预测高位，关注兑现", ts))
        if last is not None and low is not None and last <= low * (1 + cfg.band_break_pct / 100.0):
            out.append(MonitorSignal(code, "band_break", "info", round(last, 3), round(low, 3),
                                     "down", "逼近/跌破预测低位，关注止损", ts))

    return out


# ---------------------------------------------------------------------------
# 3) 动态止盈止损引擎（复用 exit_policy + 动态线状态机）
# ---------------------------------------------------------------------------

@dataclass
class ExitDecision:
    stock_code: str
    action: str                        # hold / reduce / exit
    condition: str                     # stop_loss / take_profit / trailing / chandelier / break_low / ...
    reason: str
    pnl_pct: Optional[float]
    dynamic_stop: Optional[float]      # 当前动态止损线
    dynamic_target: Optional[float]    # 当前动态止盈线（预测高位）
    peak_price: Optional[float]
    manual_override: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_dynamic_exit(
    position: Mapping[str, Any],
    config: Optional[ExitConfig] = None,
    *,
    frame: Optional[Any] = None,
) -> ExitDecision:
    """基于 HLC 的动态止盈止损。

    ``position`` 字段：``stock_code``、``avg_cost``、``last_price``、``high``、``low``、
    ``predicted_high``/``predicted_low``、``peak_price``（历史最高，可由调用方持久化）、
    以及逐票手动覆盖参数 ``params``（dict，键名同 :class:`ExitConfig`）。

    动态线：
        · 止损线 = 成本×(1-stop_loss) 与 吊灯线 max(peak×(1-chandelier), 前止损线) 取高者（只上移）；
        · 止盈线 = 预测高位（OHLC 预测），随新批次动态刷新；
        · 移动止盈：浮盈≥trigger 后从近 N 日高点回撤 drawdown 触发；
        · 关键位：跌破预测低点→止损，突破预测高位→持有并上移止损线。

    止盈止损的**决策语义复用** ``exit_policy.evaluate_exit_decision``；本函数只负责
    动态线计算、关键位规则与手动调参覆盖，绝不重写固定/移动止盈判定。
    """
    cfg = config or ExitConfig()
    code = str(position.get("stock_code") or "").strip()
    cost = _opt_num(position.get("avg_cost"))
    last = _opt_num(position.get("last_price"))
    high = _opt_num(position.get("high")) or last
    pred_high = _opt_num(position.get("predicted_high"))
    pred_low = _opt_num(position.get("predicted_low"))

    # 手动覆盖：逐票 params 可覆盖全部阈值，标注 source
    manual = dict(position.get("params") or {})
    manual_override = bool(manual)
    stop_pct = _num(manual.get("stop_loss_pct", cfg.stop_loss_pct), cfg.stop_loss_pct)
    take_pct = _num(manual.get("take_profit_pct", cfg.take_profit_pct), cfg.take_profit_pct)
    chandelier = _num(manual.get("chandelier_stop_pct", cfg.chandelier_stop_pct), cfg.chandelier_stop_pct)
    break_low = _as_bool(manual.get("break_low_stop", cfg.break_low_stop), cfg.break_low_stop)
    break_high = _as_bool(manual.get("break_high_hold", cfg.break_high_hold), cfg.break_high_hold)

    if cost is None or cost <= 0 or last is None or last <= 0:
        return ExitDecision(code, "hold", "invalid_input", "成本或现价缺失", None, None, None, manual_override)

    pnl = last / cost - 1.0
    peak = max(_num(position.get("peak_price")), _num(high), last)

    # —— 动态止损线：固定止损 与 吊灯线取高（吊灯线只上移）——
    fixed_stop = cost * (1.0 - stop_pct)
    chandelier_stop = peak * (1.0 - chandelier)
    dynamic_stop = max(fixed_stop, chandelier_stop)

    # 预测高位作为动态止盈目标（可被逐票覆盖）
    dynamic_target = pred_high if pred_high is not None and pred_high > 0 else None

    # —— 关键位规则（优先于通用止盈止损，语义最明确）——
    if break_low and pred_low is not None and pred_low > 0 and last <= pred_low:
        return ExitDecision(code, "exit", "break_low", f"跌破预测低位 {pred_low:.2f}", round(pnl * 100, 4),
                            round(dynamic_stop, 3),
                            round(dynamic_target, 3) if dynamic_target else None,
                            round(peak, 3), manual_override)
    if break_high and pred_high is not None and pred_high > 0 and last >= pred_high:
        # 突破高位：先把止损上移到成本上方锁定本金，再**继续**走下方 exit_policy
        # 的目标位止盈（现有系统语义：触及预测高位=目标位止盈卖出，不在这里改成持有）。
        # 若调用方关闭了目标位止盈，则最终落到 hold，但止损线已锁本。
        dynamic_stop = max(dynamic_stop, cost)

    # —— 吊灯止损：从持仓期最高价回撤，只上移不下移 ——
    if last <= chandelier_stop and peak > cost:
        return ExitDecision(code, "exit", "chandelier",
                            f"自高点 {peak:.2f} 回撤至吊灯止损 {chandelier_stop:.2f}",
                            round(pnl * 100, 4), round(dynamic_stop, 3),
                            round(dynamic_target, 3) if dynamic_target else None,
                            round(peak, 3), manual_override)

    # —— 固定止损 ——
    if last <= fixed_stop:
        return ExitDecision(code, "exit", "stop_loss", f"触发固定止损 {fixed_stop:.2f}",
                            round(pnl * 100, 4), round(dynamic_stop, 3),
                            round(dynamic_target, 3) if dynamic_target else None,
                            round(peak, 3), manual_override)

    # —— 复用现有 exit_policy 做固定止盈/移动止盈/目标位止盈 ——
    if _legacy_exit_decision is not None:
        legacy_params = {
            "pred_high": pred_high,
            "pred_high_source": position.get("pred_high_source") or "panel",
            "pred_target_take_profit_enabled": _as_bool(
                manual.get("pred_target_enabled", cfg.pred_target_enabled), cfg.pred_target_enabled),
            "pred_target_min_profit_pct": _num(
                manual.get("pred_target_min_profit_pct", cfg.pred_target_min_profit_pct),
                cfg.pred_target_min_profit_pct),
            "trailing_take_profit_enabled": _as_bool(
                manual.get("trailing_enabled", cfg.trailing_enabled), cfg.trailing_enabled),
            "trailing_take_profit_trigger_pct": _num(
                manual.get("trailing_trigger_pct", cfg.trailing_trigger_pct), cfg.trailing_trigger_pct),
            "trailing_take_profit_drawdown_pct": _num(
                manual.get("trailing_drawdown_pct", cfg.trailing_drawdown_pct), cfg.trailing_drawdown_pct),
        }
        try:
            legacy = _legacy_exit_decision(
                frame=frame, avg_cost=cost, current_price=last,
                stop_loss_pct=stop_pct, take_profit_pct=take_pct, params=legacy_params)
            if legacy.get("triggered"):
                condition = str(legacy.get("condition") or "exit")
                action = "reduce" if condition in {"take_profit", "pred_target_take_profit"} else "exit"
                return ExitDecision(code, action, condition, str(legacy.get("reason") or ""),
                                    round(pnl * 100, 4), round(dynamic_stop, 3),
                                    round(dynamic_target, 3) if dynamic_target else None,
                                    round(peak, 3), manual_override)
        except Exception:  # noqa: BLE001 - 决策异常按持有处理并留痕，不中断盯盘循环
            return ExitDecision(code, "hold", "exit_policy_error", "止盈止损复用层异常，按持有处理",
                                round(pnl * 100, 4), round(dynamic_stop, 3),
                                round(dynamic_target, 3) if dynamic_target else None,
                                round(peak, 3), manual_override)

    return ExitDecision(code, "hold", "none", "未触发任何止盈止损条件", round(pnl * 100, 4),
                        round(dynamic_stop, 3),
                        round(dynamic_target, 3) if dynamic_target else None,
                        round(peak, 3), manual_override)


# ---------------------------------------------------------------------------
# 4) 闭环编排 + 校验标准 + 迭代度量
# ---------------------------------------------------------------------------

@dataclass
class ValidationIssue:
    code: str          # 校验码
    severity: str      # error / warning
    detail: str


@dataclass
class PipelineResult:
    status: str                       # ok / degraded / invalid
    selection: SelectionResult
    monitor_signals: list[MonitorSignal]
    exit_decisions: list[ExitDecision]
    validation: list[ValidationIssue]
    iteration: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "selection": self.selection.to_dict(),
            "monitor_signals": [s.to_dict() for s in self.monitor_signals],
            "exit_decisions": [d.to_dict() for d in self.exit_decisions],
            "validation": [asdict(v) for v in self.validation],
            "iteration": self.iteration,
        }


def validate_inputs(
    candidates: Sequence[Mapping[str, Any]],
    positions: Sequence[Mapping[str, Any]],
) -> list[ValidationIssue]:
    """校验标准：数据完整、口径一致、无重复标的、关键字段可追溯。"""
    issues: list[ValidationIssue] = []

    codes = [str(c.get("stock_code") or "").strip() for c in candidates]
    if any(not x for x in codes):
        issues.append(ValidationIssue("missing_symbol", "error", "候选存在空 stock_code"))
    dup = {x for x in codes if x and codes.count(x) > 1}
    if dup:
        issues.append(ValidationIssue("duplicate_candidate", "warning", f"候选重复: {sorted(dup)[:5]}"))

    dates = {str(c.get("target_date")) for c in candidates if c.get("target_date")}
    if len(dates) > 1:
        issues.append(ValidationIssue("mixed_target_date", "error", f"候选目标日不一致: {sorted(dates)[:5]}"))

    for p in positions:
        code = str(p.get("stock_code") or "").strip()
        if not code:
            issues.append(ValidationIssue("invalid_position", "error", "持仓缺少 stock_code"))
            continue
        if _opt_num(p.get("avg_cost")) is None or _opt_num(p.get("last_price")) is None:
            issues.append(ValidationIssue("incomplete_position_price", "warning", f"{code} 缺成本或现价"))
        if p.get("data_timestamp") is None:
            issues.append(ValidationIssue("missing_timestamp", "warning", f"{code} 信号缺数据时间戳"))
    return issues


def run_pipeline(
    candidates: Sequence[Mapping[str, Any]],
    positions: Sequence[Mapping[str, Any]],
    *,
    selection_config: Optional[SelectionConfig] = None,
    monitor_config: Optional[MonitorConfig] = None,
    exit_config: Optional[ExitConfig] = None,
    target_date: Optional[str] = None,
    frames: Optional[Mapping[str, Any]] = None,
) -> PipelineResult:
    """选股→盯盘→止盈止损闭环编排。

    ``positions`` 为已建仓标的；``frames`` 可选（code→DataFrame），供移动止盈复用 exit_policy。
    """
    validation = validate_inputs(candidates, positions)
    selection = select_pool(candidates, selection_config, target_date=target_date)
    signals = evaluate_monitor_signals(positions, monitor_config)

    frames = frames or {}
    decisions = [
        evaluate_dynamic_exit(p, exit_config, frame=frames.get(str(p.get("stock_code") or "").strip()))
        for p in positions if str(p.get("stock_code") or "").strip()
    ]

    errors = [v for v in validation if v.severity == "error"]
    status = "invalid" if errors else ("degraded" if validation else "ok")

    # 迭代度量：可解释、可审计（供后续 accuracy 评估与误报漏报复盘）
    iteration = {
        "candidate_count": len(candidates),
        "selected_count": len(selection.pool),
        "coverage_pct": round(100.0 * len(selection.pool) / len(candidates), 2) if candidates else 0.0,
        "rejected_by_gate": selection.rejected_by_gate,
        "signal_count": len(signals),
        "signal_by_severity": {
            sev: sum(1 for s in signals if s.severity == sev)
            for sev in ("info", "warning", "critical")
        },
        "exit_action_count": {
            act: sum(1 for d in decisions if d.action == act)
            for act in ("hold", "reduce", "exit")
        },
        "manual_override_count": sum(1 for d in decisions if d.manual_override),
        "validation_error_count": len(errors),
        "explainability": {
            "selection_with_reason": sum(1 for v in selection.pool if v.reasons),
            "signals_with_threshold": sum(1 for s in signals if s.threshold is not None or s.scenario in {"trend_pivot"}),
        },
    }
    return PipelineResult(status, selection, signals, decisions, validation, iteration)


__all__ = [
    "SelectionConfig", "MonitorConfig", "ExitConfig",
    "CandidateVerdict", "SelectionResult", "MonitorSignal", "ExitDecision", "ValidationIssue", "PipelineResult",
    "select_pool", "evaluate_monitor_signals", "evaluate_dynamic_exit", "validate_inputs", "run_pipeline",
]
