# -*- coding: utf-8 -*-
"""滚动窗口式权重微调服务（长期路线图：可解释、有界、不做黑盒）。

目标：按近 N 个交易日（默认 60）的 walk-forward 台账，量化各信号维度
（trend / pattern / divergence / weekly / macd2d / candle_bias）相对整体基线
的方向命中差异——1 日命中率校准「短期」权重、5 日命中率校准「中期」权重；
将差异（delta_pp）映射为有界整数权重步进（±1 / ±2，单维度封顶 ±2、
合计封顶 ±6），并提供样本量 / 命中率 / 相邻窗口稳定性依据。

落地方式（保持可解释、可回滚）：
- 默认 dry-run：仅输出结构化报告与可读建议，不改任何引擎行为；
- `--apply`：将非零步进原子写入状态文件（默认 data/weight_calibration.json，
  可用 WEIGHT_CALIBRATION_FILE 覆盖）；
- KLinePredictor 构造时读取该文件做有界应用（短期 1 日口径），
  无文件时行为与历史完全一致。

CLI：python -m src.services.weight_calibration_service --window-days 60 --apply
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import tempfile
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Dict, Optional, Sequence, Tuple

if TYPE_CHECKING:  # 仅类型标注；运行期按需惰性导入，避免热路径首次加载 ~1s 重依赖
    from src.storage import DatabaseManager

logger = logging.getLogger(__name__)


def _today_cn() -> date:
    """惰性获取北京时间今天（避免模块导入时级联 pre_market_service / storage）。"""
    from src.services.pre_market_service import today_cn

    return today_cn()

# 滚动窗口与保守门槛（样本不足 / 差异不足时不提案）
DEFAULT_WINDOW_DAYS = 60
MIN_SAMPLES = int(os.getenv("WEIGHT_CAL_MIN_SAMPLES", "40"))
MIN_DELTA_PP = float(os.getenv("WEIGHT_CAL_MIN_DELTA_PP", "3.5"))  # 原值5.0，降低灵敏度门槛
STEP_LARGE_PP = 8.0
DIMENSION_CAP = 2
TOTAL_CAP = 6
# 自动落地（env 开关 + 样本门槛）：WEIGHT_CALIBRATION_AUTO_APPLY=1 时，
# 方向样本 >= MIN_TOTAL_SAMPLES 且存在非零提案才原子写入状态文件
AUTO_APPLY_ENV = "WEIGHT_CALIBRATION_AUTO_APPLY"
# 原值200（约1个月），降至80（约2周）加速响应短期市场风格切换
MIN_TOTAL_SAMPLES = int(os.getenv("WEIGHT_CAL_MIN_TOTAL_SAMPLES", "200"))
# 参与权重微调的信号维度（climax 相关维度仅监控、不进权重提案）
DIMENSIONS: Tuple[str, ...] = ("trend", "pattern", "divergence", "weekly", "macd2d", "candle_bias")
# 短期（1 日）与中期（5 日）口径
HORIZON_1D = "1d"
HORIZON_5D = "5d"


def _default_state_file() -> str:
    return os.getenv(
        "WEIGHT_CALIBRATION_FILE",
        os.path.join(os.getcwd(), "data", "weight_calibration.json"),
    )


def _step_for_delta(delta_pp: Optional[float]) -> int:
    """delta_pp → 有界整数步进：>=+8pp → +2、+5~8 → +1、<=-8 → -2、-8~-5 → -1。"""
    if delta_pp is None:
        return 0
    if delta_pp >= STEP_LARGE_PP:
        return 2
    if delta_pp >= MIN_DELTA_PP:
        return 1
    if delta_pp <= -STEP_LARGE_PP:
        return -2
    if delta_pp <= -MIN_DELTA_PP:
        return -1
    return 0


_CALIBRATION_CACHE: Dict[str, Any] = {"entry": (None, {})}


def load_calibration(path: Optional[str] = None) -> Dict[str, Dict[str, int]]:
    """读取已落地的权重校准（{1d: {维度: 步进}, 5d: {...}}）；无文件返回空。

    按「路径 + mtime_ns + size」缓存解析结果：``KLinePredictor`` 每只票构造时都会读一次
    （全市场扫描 1900+ 只 → 1900+ 次磁盘打开，Windows 上单次 0.1~0.7ms），而校准文件只在
    CLI/自动落地时原子替换。文件被替换（mtime/size 变化）或删除时自动失效；返回值始终是
    新字典，避免调用方原地修改污染缓存。缓存项用单次元组赋值写入（多线程扫描下无撕裂）。
    """
    p = path or _default_state_file()
    try:
        stat = os.stat(p)
        key: Any = (p, stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (p, 0, 0)
    cached_key, cached_value = _CALIBRATION_CACHE["entry"]
    if cached_key == key:
        return {horizon: dict(mapping) for horizon, mapping in cached_value.items()}
    out: Dict[str, Dict[str, int]] = {}
    if key[1]:
        try:
            with open(p, encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = None
        if isinstance(raw, dict):
            for horizon in (HORIZON_1D, HORIZON_5D):
                mapping = raw.get(horizon) or {}
                out[horizon] = {
                    str(k): int(v)
                    for k, v in mapping.items()
                    if str(k) in DIMENSIONS and isinstance(v, (int, float))
                }
    _CALIBRATION_CACHE["entry"] = (key, out)
    return {horizon: dict(mapping) for horizon, mapping in out.items()}


class WeightCalibrationService:
    """基于滚动台账窗口的权重微调（报告 + 可选落地）。"""

    def __init__(self, db_manager: Optional["DatabaseManager"] = None):
        if db_manager is None:
            from src.storage import DatabaseManager

            db_manager = DatabaseManager.get_instance()
        self.db = db_manager

    # ------------------------------------------------------------------
    # 台账聚合（与 recalibration_advice 同口径，另累计 5 日命中）
    # ------------------------------------------------------------------
    @staticmethod
    def _pool_sub_signals(rows: Sequence[Any]) -> Tuple[Dict[str, Dict[str, int]], int, int, int, int]:
        """池化 sub_signals 与整体基线：
        返回 (key -> {samples, directional, hit_1d, hit_5d}, 1日方向/命中, 5日方向/命中)。
        基线取台账 horizons.1/.5 的总量口径（权威），避免与子信号双重计数。
        """
        agg: Dict[str, Dict[str, int]] = {}
        total_directional = 0
        total_hit_1d = 0
        total_directional_5d = 0
        total_hit_5d = 0
        for row in rows:
            payload = row.to_dict().get("payload") or {}
            for key, g in (payload.get("sub_signals") or {}).items():
                sig = agg.setdefault(key, {"samples": 0, "directional": 0, "hit_1d": 0, "hit_5d": 0})
                sig["samples"] += int(g.get("samples") or 0)
                d = int(g.get("directional") or 0)
                sig["directional"] += d
                if g.get("hit_rate_1d") is not None:
                    sig["hit_1d"] += round(d * float(g["hit_rate_1d"]) / 100)
                if g.get("hit_rate_5d") is not None:
                    sig["hit_5d"] += round(d * float(g["hit_rate_5d"]) / 100)
            for h_key, m in (payload.get("horizons") or {}).items():
                if h_key == "1":
                    total_directional += int(m.get("directional") or 0)
                    total_hit_1d += int(m.get("hit") or 0)
                elif h_key == "5":
                    total_directional_5d += int(m.get("directional") or 0)
                    total_hit_5d += int(m.get("hit") or 0)
        return agg, total_directional, total_hit_1d, total_directional_5d, total_hit_5d

    # ------------------------------------------------------------------
    # 核心校准
    # ------------------------------------------------------------------
    def calibrate(
        self,
        window_days: int = DEFAULT_WINDOW_DAYS,
        until: Optional[date] = None,
        min_samples: int = MIN_SAMPLES,
        min_delta_pp: float = MIN_DELTA_PP,
    ) -> Dict[str, Any]:
        """滚动窗口权重校准：短期（1 日）/ 中期（5 日）分维度提案。"""
        from sqlalchemy import select

        from src.storage import TrendEvalRecord

        until_date = until or _today_cn()
        window_days = max(1, int(window_days))
        start = until_date - timedelta(days=window_days)
        with self.db.get_session() as session:
            rows = list(
                session.execute(
                    select(TrendEvalRecord).where(
                        TrendEvalRecord.record_date >= start,
                        TrendEvalRecord.record_date <= until_date,
                    )
                ).scalars().all()
            )
        if not rows:
            return self._empty_report(window_days, until_date, start)

        agg, total_directional, total_hit_1d, total_d_5d, total_hit_5d = self._pool_sub_signals(rows)
        baseline_1d = round(total_hit_1d / total_directional * 100, 1) if total_directional else None
        baseline_5d = round(total_hit_5d / total_d_5d * 100, 1) if total_d_5d else None

        # 相邻上一窗口（用于稳定性判定：方向翻转 → 暂不提案）
        prev_start = start - timedelta(days=window_days)
        with self.db.get_session() as session:
            prev_rows = list(
                session.execute(
                    select(TrendEvalRecord).where(
                        TrendEvalRecord.record_date >= prev_start,
                        TrendEvalRecord.record_date < start,
                    )
                ).scalars().all()
            )
        prev_dim_delta: Dict[str, Dict[str, Optional[float]]] = {}
        if prev_rows:
            prev_agg, prev_d1, prev_h1, prev_d5, prev_h5 = self._pool_sub_signals(prev_rows)
            prev_base_1d = round(prev_h1 / prev_d1 * 100, 1) if prev_d1 else None
            prev_base_5d = round(prev_h5 / prev_d5 * 100, 1) if prev_d5 else None
            for dim in DIMENSIONS:
                _delta_dim(prev_agg, dim, prev_base_1d, "hit_1d", prev_dim_delta.setdefault(dim, {}), "1d")
                _delta_dim(prev_agg, dim, prev_base_5d, "hit_5d", prev_dim_delta[dim], "5d")

        report: Dict[str, Any] = {
            "window_days": window_days,
            "until": until_date.isoformat(),
            "start": start.isoformat(),
            "baseline_1d": baseline_1d,
            "baseline_5d": baseline_5d,
            "directional_1d": total_directional,
            "directional_5d": total_d_5d,
            "dimensions": {},
            "short_term": {},
            "medium_term": {},
            "applied": False,
        }
        proposal: Dict[str, Dict[str, int]] = {HORIZON_1D: {}, HORIZON_5D: {}}

        for dim in DIMENSIONS:
            for horizon, rate_key, hit_key, base in (
                (HORIZON_1D, "rate_1d", "hit_1d", baseline_1d),
                (HORIZON_5D, "rate_5d", "hit_5d", baseline_5d),
            ):
                entry = self._dimension_entry(
                    dim, agg, horizon, rate_key, hit_key, base,
                    min_samples, min_delta_pp,
                    prev_dim_delta.get(dim, {}).get(horizon),
                )
                report["dimensions"].setdefault(dim, {})[rate_key] = entry[rate_key]
                term_key = "short_term" if horizon == HORIZON_1D else "medium_term"
                report[term_key][dim] = entry
                if entry["proposed_delta"]:
                    proposal[horizon][dim] = entry["proposed_delta"]

        # 合计封顶：超出 ±TOTAL_CAP 时按绝对步进排序保留，其余提案置 0 并注明
        for horizon, term_key in ((HORIZON_1D, "short_term"), (HORIZON_5D, "medium_term")):
            total = sum(proposal[horizon].values())
            if total > TOTAL_CAP or total < -TOTAL_CAP:
                keep = _clip_sorted(proposal[horizon], TOTAL_CAP if total > TOTAL_CAP else -TOTAL_CAP)
                for dim in set(proposal[horizon]) - set(keep):
                    entry = report[term_key][dim]
                    entry["proposed_delta"] = 0
                    entry["rationale"] += f"（合计已达上限 {TOTAL_CAP:+d}，暂缓）"
                proposal[horizon] = keep

        report["short_term"]["_summary"] = {
            "proposed_total": sum(proposal[HORIZON_1D].values()),
            "proposal": proposal[HORIZON_1D],
        }
        report["medium_term"]["_summary"] = {
            "proposed_total": sum(proposal[HORIZON_5D].values()),
            "proposal": proposal[HORIZON_5D],
        }
        report["weight_proposal"] = self._proposal_lines(report)
        return report

    def _dimension_entry(
        self,
        dim: str,
        agg: Dict[str, Dict[str, int]],
        horizon: str,
        rate_key: str,
        hit_key: str,
        base: Optional[float],
        min_samples: int,
        min_delta_pp: float,
        prev_delta: Optional[float],
    ) -> Dict[str, Any]:
        """单维度单口径条目：命中率 / 相对基线 / 提案步进 / 稳定性 / 依据。"""
        label = DIMENSION_LABELS.get(dim, dim)
        prefix = dim + ":"
        d_total = 0
        d_hit = 0
        for key, sig in agg.items():
            if key.startswith(prefix):
                d_total += sig["directional"]
                d_hit += sig[hit_key]
        if d_total < min_samples:
            return {
                "samples": d_total,
                "directional": d_total,
                rate_key: None,
                "delta_pp": None,
                "proposed_delta": 0,
                "unstable": False,
                "rationale": f"{label} 方向样本 {d_total}<{min_samples}，样本不足暂不提案",
            }
        rate = round(d_hit / d_total * 100, 1) if d_total else None
        delta = round(rate - base, 1) if (rate is not None and base is not None) else None
        step = _step_for_delta(delta) if (delta is not None and abs(delta) >= min_delta_pp) else 0
        unstable = False
        if step and prev_delta is not None and abs(prev_delta) >= min_delta_pp and (prev_delta > 0) != (delta > 0):
            unstable = True
            step = 0
        if unstable:
            rationale = (
                f"{label} 命中率 {rate}% 相对基线 {'+' if delta > 0 else ''}{delta}pp，"
                f"但相邻窗口方向翻转，稳定性不足暂不提案"
            )
        elif step:
            direction = "高于" if delta > 0 else "低于"
            rationale = (
                f"{label} 命中率 {rate}%{direction}基线 {base}%（{abs(delta):.1f}pp），"
                f"权重{'放大' if step > 0 else '收紧'}{abs(step)} 档"
            )
        else:
            rationale = f"{label} 命中率 {rate}% 相对基线无显著差异（{delta if delta is not None else '基线缺失'}），保持现有权重"
        return {
            "samples": d_total,
            "directional": d_total,
            rate_key: rate,
            "delta_pp": delta,
            "proposed_delta": step,
            "unstable": unstable,
            "rationale": rationale,
        }

    def _proposal_lines(self, report: Dict[str, Any]) -> list:
        lines: list = []
        for _horizon, term_key, name in ((HORIZON_1D, "short_term", "短期(1日)"), (HORIZON_5D, "medium_term", "中期(5日)")):
            summary = report[term_key]["_summary"]
            if summary["proposal"]:
                parts = "、".join(f"{DIMENSION_LABELS.get(k, k)}{v:+d}" for k, v in summary["proposal"].items())
                lines.append(f"滚动窗口权重微调（{name}）：{parts}，合计 {summary['proposed_total']:+d}")
            else:
                lines.append(f"滚动窗口权重微调（{name}）：无显著差异，保持现有权重")
        return lines

    def _empty_report(self, window_days: int, until_date: date, start: date) -> Dict[str, Any]:
        return {
            "window_days": window_days,
            "until": until_date.isoformat(),
            "start": start.isoformat(),
            "baseline_1d": None,
            "baseline_5d": None,
            "directional_1d": 0,
            "directional_5d": 0,
            "dimensions": {},
            "short_term": {},
            "medium_term": {},
            "applied": False,
            "weight_proposal": ["滚动窗口内暂无台账样本，无法校准（需积累 1-2 个交易日）"],
        }

    # ------------------------------------------------------------------
    # 落地：原子写入状态文件
    # ------------------------------------------------------------------
    @staticmethod
    def save_calibration(report: Dict[str, Any], path: Optional[str] = None) -> str:
        """将报告中的非零提案写入状态文件（原子替换），返回写入路径。"""
        p = path or _default_state_file()
        state: Dict[str, Any] = {
            HORIZON_1D: report["short_term"]["_summary"]["proposal"],
            HORIZON_5D: report["medium_term"]["_summary"]["proposal"],
            "meta": {
                "applied_at": date.today().isoformat(),
                "window_days": report["window_days"],
                "until": report["until"],
                "start": report["start"],
                "baseline_1d": report["baseline_1d"],
                "baseline_5d": report["baseline_5d"],
            },
        }
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".weight_calibration.", dir=os.path.dirname(p) or ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        logger.info("[WeightCalibration] 权重校准已落地 %s：1d=%s 5d=%s", p, state[HORIZON_1D], state[HORIZON_5D])
        return p

    def maybe_auto_apply(
        self,
        window_days: int = DEFAULT_WINDOW_DAYS,
        until: Optional[date] = None,
        min_total_samples: int = MIN_TOTAL_SAMPLES,
    ) -> Optional[str]:
        """自动落地（env 开关 + 样本门槛 + 稳定性门槛）：返回写入路径或 None。

        - 仅当 WEIGHT_CALIBRATION_AUTO_APPLY 开启（1/true/yes/on）时执行；
        - 滚动窗口方向样本 < min_total_samples 不落地（样本不足）；
        - 无非零提案不落地（保持现有权重）；
        - 稳定性判定已内置于 calibrate（相邻窗口方向翻转 -> 提案为 0）。
        """
        flag = os.getenv(AUTO_APPLY_ENV, "").strip().lower()
        if flag not in {"1", "true", "yes", "on"}:
            logger.info("[WeightCalibration] 自动落地未开启（%s=%s），跳过", AUTO_APPLY_ENV, flag or "未设置")
            return None
        report = self.calibrate(window_days=window_days, until=until)
        directional_1d = int(report.get("directional_1d") or 0)
        if directional_1d < min_total_samples:
            logger.info(
                "[WeightCalibration] 方向样本 %s < %s，样本不足暂不自动落地",
                directional_1d, min_total_samples,
            )
            return None
        proposals = {
            **report["short_term"].get("_summary", {}).get("proposal", {}),
            **report["medium_term"].get("_summary", {}).get("proposal", {}),
        }
        if not proposals:
            logger.info("[WeightCalibration] 无显著提案，保持现有权重，不落地")
            return None
        return self.save_calibration(report)


def _delta_dim(
    agg: Dict[str, Dict[str, int]],
    dim: str,
    base: Optional[float],
    hit_key: str,
    out: Dict[str, Any],
    horizon: str,
) -> None:
    """计算维度相对基线的 delta_pp（写入 out[horizon]）。"""
    if base is None:
        out[horizon] = None
        return
    prefix = dim + ":"
    d_total = sum(sig["directional"] for k, sig in agg.items() if k.startswith(prefix))
    d_hit = sum(sig[hit_key] for k, sig in agg.items() if k.startswith(prefix))
    if not d_total:
        out[horizon] = None
        return
    rate = d_hit / d_total * 100.0
    out[horizon] = round(rate - base, 1)


def _clip_sorted(mapping: Dict[str, int], cap: int) -> Dict[str, int]:
    """合计超上限时按 |步进| 降序保留，直到合计不超过 cap。"""
    keep: Dict[str, int] = {}
    total = 0
    for k, v in sorted(mapping.items(), key=lambda kv: -abs(kv[1])):
        if cap >= 0:
            if total + v <= cap:
                keep[k] = v
                total += v
        else:
            if total + v >= cap:
                keep[k] = v
                total += v
    return keep


DIMENSION_LABELS = {
    "trend": "趋势状态",
    "pattern": "K线形态",
    "divergence": "背离",
    "weekly": "周线共振",
    "macd2d": "MACD连续翻色",
    "candle_bias": "形态偏置",
}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="滚动窗口式权重微调（dry-run 默认，--apply 落地）")
    parser.add_argument("--window-days", type=int, default=DEFAULT_WINDOW_DAYS, help="滚动窗口（自然日，约等于交易日 x1.4）")
    parser.add_argument("--until", default="", help="截止日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--min-samples", type=int, default=MIN_SAMPLES)
    parser.add_argument("--min-delta-pp", type=float, default=MIN_DELTA_PP)
    parser.add_argument("--apply", action="store_true", help="将提案写入状态文件（默认 dry-run）")
    parser.add_argument("--file", default="", help="状态文件路径（默认 data/weight_calibration.json）")
    args = parser.parse_args()

    until = date.fromisoformat(args.until) if args.until else _today_cn()
    service = WeightCalibrationService()
    report = service.calibrate(
        window_days=args.window_days,
        until=until,
        min_samples=args.min_samples,
        min_delta_pp=args.min_delta_pp,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if args.apply:
        path = service.save_calibration(report, args.file or None)
        print(f"[WeightCalibration] 已落地 -> {path}")
    else:
        print("[WeightCalibration] dry-run：未写入任何文件（--apply 落地）")


if __name__ == "__main__":
    main()
