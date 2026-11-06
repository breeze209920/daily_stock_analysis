"""
===================================
次日四价前置类目影响评估 (Category Impact Assessment)
===================================

职责：
1. 在生成下一交易日 OHLC 之前，汇总外盘外围市场表现与类目联动模型，形成可持久化的评估报告；
2. 为每只股票解析所属类目的影响权重、方向与受限偏置，作为 OHLC 生成的必要输入；
3. 提供评估闸门（整体缺失时阻断生成）与生成后的一致性校验。

设计约束：
- 数据来源只复用现有盘前分析（PreMarketAnalysisService）与类目动量（StockCategoryService），
  不新增外部网络请求。
- 评估文件默认写入 data/category_impact_assessment.json，可用
  NEXT_DAY_CATEGORY_ASSESSMENT_PATH 覆盖。
- 单个类目缺失时降级为中性；只有外盘整体快照缺失时才判定为 missing 并阻断生成。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

CATEGORY_NAMES: Dict[str, str] = {
    "tech": "科技",
    "computer": "计算机",
    "comm": "通信",
    "consumer": "消费",
    "finance": "金融",
    "energy": "能源",
    "manufacturing": "制造",
    "medical": "医药",
    "construct": "基建",
    "agri": "农业",
    "uncategorized": "未分类",
}

# 与 KRONOS_NEXT_DAY_GRADE_FLAT_PCT 的默认口径保持一致
_DEFAULT_FLAT_PCT = 0.05
_DEFAULT_BIAS_SLOPE = 0.30
_DEFAULT_BIAS_MAX_PCT = 1.5
_DEFAULT_MAX_AGE_HOURS = 24.0
_DEFAULT_CONSISTENCY_MIN = 0.70

_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"path": None, "mtime": None, "payload": None}


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.warning("[category_impact] %s=%r 非法，回退默认值 %s", name, raw, default)
        return default
    return max(minimum, min(maximum, value))


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def gate_enabled() -> bool:
    return _env_flag("NEXT_DAY_CATEGORY_ASSESSMENT_GATE", True)


def bias_enabled() -> bool:
    return _env_flag("NEXT_DAY_CATEGORY_BIAS_ENABLED", True)


def bias_slope() -> float:
    return _env_float(
        "NEXT_DAY_CATEGORY_BIAS_SLOPE",
        _DEFAULT_BIAS_SLOPE,
        minimum=0.0,
        maximum=5.0,
    )


def bias_max_pct() -> float:
    return _env_float(
        "NEXT_DAY_CATEGORY_BIAS_MAX_PCT",
        _DEFAULT_BIAS_MAX_PCT,
        minimum=0.0,
        maximum=10.0,
    )


def max_age_hours() -> float:
    return _env_float(
        "NEXT_DAY_CATEGORY_ASSESSMENT_MAX_AGE_HOURS",
        _DEFAULT_MAX_AGE_HOURS,
        minimum=0.0,
        maximum=24.0 * 7,
    )


def consistency_min() -> float:
    return _env_float(
        "NEXT_DAY_CATEGORY_ASSESSMENT_CONSISTENCY_MIN",
        _DEFAULT_CONSISTENCY_MIN,
        minimum=0.0,
        maximum=1.0,
    )


def flat_pct() -> float:
    return _env_float(
        "KRONOS_NEXT_DAY_GRADE_FLAT_PCT",
        _DEFAULT_FLAT_PCT,
        minimum=0.0,
        maximum=5.0,
    )


def assessment_path() -> Path:
    override = os.getenv("NEXT_DAY_CATEGORY_ASSESSMENT_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[3] / "data" / "category_impact_assessment.json"


def _atomic_write(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_pre_market_snapshot() -> Dict[str, Any]:
    """读取最近一次盘前分析（只读数据库，不发外部请求）。"""
    try:
        from src.services.pre_market_service import PreMarketAnalysisService

        rows = PreMarketAnalysisService().get_latest(limit=1)
    except Exception as exc:  # noqa: BLE001 - 数据不可用时由上层判定 missing
        logger.warning("[category_impact] 读取盘前分析失败: %s", exc)
        return {}
    if not rows:
        return {}

    row = rows[0]
    indices: Dict[str, float] = {}
    for group in row.get("index_groups") or []:
        # 盘前分析的 payload 用 `indices` 存分组明细；兼容历史 `items` 键。
        entries = group.get("indices") or group.get("items") or []
        for item in entries:
            code = str(item.get("code") or "").strip().upper()
            pct = item.get("change_pct")
            if code and isinstance(pct, (int, float)):
                indices[code] = float(pct)
    for item in (row.get("macro") or {}).get("items") or []:
        code = str(item.get("code") or "").strip().upper()
        pct = item.get("change_pct")
        if code and isinstance(pct, (int, float)):
            indices[code] = float(pct)

    return {
        "record_date": row.get("record_date"),
        "generated_at": row.get("created_at") or row.get("generated_at"),
        "risk_posture": row.get("risk_posture"),
        "global_score": row.get("global_score"),
        "data_status": row.get("data_status"),
        "indices": indices,
    }


def _load_category_trends() -> Dict[str, Dict[str, Any]]:
    try:
        from src.services.stock_category_service import StockCategoryService

        trends = StockCategoryService().get_category_market_trends()
    except Exception as exc:  # noqa: BLE001 - 单类目整体缺失时降级
        logger.warning("[category_impact] 读取类目动量失败: %s", exc)
        return {}
    return trends if isinstance(trends, dict) else {}


def _load_stock_categories() -> Dict[str, str]:
    try:
        from data_provider.base import normalize_stock_code
        from src.repositories.stock_category_repo import StockCategoryRepository

        mappings = StockCategoryRepository().get_all_mappings()
    except Exception as exc:  # noqa: BLE001 - 映射缺失时按未分类处理
        logger.warning("[category_impact] 读取股票类目映射失败: %s", exc)
        return {}

    result: Dict[str, str] = {}
    for mapping in mappings:
        code = getattr(mapping, "stock_code", None)
        category = getattr(mapping, "category_code", None)
        if not code or not category:
            continue
        try:
            normalized = normalize_stock_code(str(code))
        except Exception:  # noqa: BLE001
            normalized = str(code).strip().upper()
        result[normalized] = str(category)
    return result


def _next_trading_date(record_date: Any) -> str:
    try:
        from datetime import date

        from src.sim_trading.prediction_levels import next_trading_date

        if record_date:
            base = date.fromisoformat(str(record_date)[:10])
        else:
            base = date.today()
        result = next_trading_date(base)
        return str(result) if result else ""
    except Exception:  # noqa: BLE001
        return ""


def _direction_from_score(score: float, threshold: float) -> str:
    if score >= threshold:
        return "up"
    if score <= -threshold:
        return "down"
    return "flat"


def _build_report(
    *,
    pre_market: Dict[str, Any],
    categories: Dict[str, Dict[str, Any]],
    exposure: Dict[str, float],
    overall_score: float,
    target_date: str,
) -> Dict[str, Any]:
    ordered = sorted(
        categories.values(),
        key=lambda item: abs(float(item.get("bias_pct") or 0.0)),
        reverse=True,
    )
    focus = [item for item in ordered if item["direction"] != "flat"][:3]
    if focus:
        parts = [
            f"{item['category_name']}{'偏多' if item['direction'] == 'up' else '偏空'}"
            f"（动量{item['momentum_score']:+.2f}，权重{item['impact_weight']:.2f}，"
            f"偏置{item['bias_pct']:+.2f}%）"
            for item in focus
        ]
    else:
        parts = ["各类目动量均处于中性区间"]

    headline = (
        f"{str(pre_market.get('record_date') or '')[:10]} 外盘评估："
        + "；".join(parts)
        + f"；目标交易日 {target_date or '未知'}"
    )
    return {
        "headline": headline,
        "market_direction": _direction_from_score(overall_score, flat_pct()),
        "overall_score": round(overall_score, 4),
        "focus_categories": [item["category_code"] for item in focus],
        "methodology": (
            "外盘指数涨跌按类目联动权重合成动量分；影响权重 = 0.5×类目股票占比(归一) + "
            "0.5×动量强度(归一)；方向偏置 = clip(动量×斜率, ±上限)×影响权重。"
        ),
        "exposure": exposure,
    }


def build_assessment(*, persist: bool = True) -> Dict[str, Any]:
    """构建最新一期类目影响评估；无外盘整体快照时返回 status=missing。"""
    generated_at = datetime.now()
    pre_market = _load_pre_market_snapshot()
    trends = _load_category_trends()
    stock_categories = _load_stock_categories()

    indices = pre_market.get("indices") or {}
    if not indices:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "assessment_id": f"missing-{generated_at.strftime('%Y%m%d%H%M%S')}",
            "status": "missing",
            "missing_reason": "external_market_snapshot_unavailable",
            "generated_at": generated_at.isoformat(timespec="seconds"),
            "as_of_date": str(pre_market.get("record_date") or "")[:10],
            "target_date": _next_trading_date(pre_market.get("record_date")),
            "source": {"pre_market": pre_market, "category_trends": trends},
            "categories": {},
            "stock_categories": stock_categories,
            "report": {
                "headline": "外盘整体快照缺失，未完成前置类目影响评估",
                "market_direction": "unknown",
                "methodology": "",
            },
        }
        if persist:
            try:
                _atomic_write(assessment_path(), payload)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[category_impact] 写入缺失评估失败: %s", exc)
        return payload

    counts: Dict[str, int] = {}
    for category in stock_categories.values():
        counts[category] = counts.get(category, 0) + 1
    mapped_total = sum(counts.values()) or 1
    exposure = {code: count / mapped_total for code, count in counts.items()}
    max_exposure = max(exposure.values()) if exposure else 1.0

    max_abs_momentum = max(
        (abs(float(item.get("momentum_score") or 0.0)) for item in trends.values()),
        default=0.0,
    ) or 1.0

    slope = bias_slope()
    cap = bias_max_pct()
    threshold = flat_pct()

    categories: Dict[str, Dict[str, Any]] = {}
    overall_score = 0.0
    for code, trend in trends.items():
        momentum = float(trend.get("momentum_score") or 0.0)
        weight = 0.5 * (exposure.get(code, 0.0) / max_exposure) + 0.5 * (
            abs(momentum) / max_abs_momentum
        )
        weight = max(0.0, min(1.0, weight))
        direction = str(trend.get("trend_direction") or _direction_from_score(momentum, threshold))
        raw_bias = max(-cap, min(cap, momentum * slope))
        bias_pct = 0.0 if direction == "flat" else raw_bias * weight
        overall_score += momentum * exposure.get(code, 0.0)

        categories[code] = {
            "category_code": code,
            "category_name": CATEGORY_NAMES.get(code, trend.get("category_name") or code),
            "momentum_score": round(momentum, 4),
            "direction": direction,
            "trend_status": trend.get("trend_status"),
            "trend_label": trend.get("trend_label"),
            "trend_reason": trend.get("trend_reason"),
            "exposure": round(exposure.get(code, 0.0), 6),
            "impact_weight": round(weight, 4),
            "bias_pct": round(bias_pct, 4),
        }

    # 未在动量模型中出现的类目补充为中性，保证映射到的股票也能拿到明确结论
    for code in counts:
        if code in categories:
            continue
        categories[code] = {
            "category_code": code,
            "category_name": CATEGORY_NAMES.get(code, code),
            "momentum_score": 0.0,
            "direction": "flat",
            "trend_status": "neutral_divergent",
            "trend_label": "⚖️ 震荡分化",
            "trend_reason": "类目动量模型未覆盖，按中性处理",
            "exposure": round(exposure.get(code, 0.0), 6),
            "impact_weight": round(0.5 * (exposure.get(code, 0.0) / max_exposure), 4),
            "bias_pct": 0.0,
        }

    payload = {
        "schema_version": SCHEMA_VERSION,
        "assessment_id": f"{str(pre_market.get('record_date') or '')[:10]}-"
        f"{generated_at.strftime('%Y%m%d%H%M%S')}",
        "status": "ready",
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "as_of_date": str(pre_market.get("record_date") or "")[:10],
        "target_date": _next_trading_date(pre_market.get("record_date")),
        "source": {
            "pre_market": pre_market,
            "category_trends": trends,
        },
        "config": {
            "bias_slope": slope,
            "bias_max_pct": cap,
            "flat_pct": threshold,
        },
        "categories": categories,
        "stock_categories": stock_categories,
        "report": _build_report(
            pre_market=pre_market,
            categories=categories,
            exposure={code: round(value, 6) for code, value in exposure.items()},
            overall_score=overall_score,
            target_date=_next_trading_date(pre_market.get("record_date")),
        ),
    }

    if persist:
        try:
            _atomic_write(assessment_path(), payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[category_impact] 写入评估报告失败: %s", exc)
    return payload


def load_assessment(*, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """读取已持久化的评估报告；文件不存在或损坏时返回 None。"""
    target = path or assessment_path()
    try:
        stat = target.stat()
    except OSError:
        return None

    cache_path = str(target)
    if (
        _CACHE.get("payload") is not None
        and _CACHE.get("path") == cache_path
        and _CACHE.get("mtime") == stat.st_mtime
    ):
        return dict(_CACHE["payload"])

    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("[category_impact] 读取评估报告失败: %s", exc)
        return None
    if not isinstance(payload, dict):
        return None

    _CACHE.update({"path": cache_path, "mtime": stat.st_mtime, "payload": payload})
    return dict(payload)


def _is_fresh(payload: Dict[str, Any]) -> bool:
    generated_at = payload.get("generated_at")
    if not generated_at:
        return False
    try:
        generated = datetime.fromisoformat(str(generated_at))
    except ValueError:
        return False
    return datetime.now() - generated <= timedelta(hours=max_age_hours())


def ensure_assessment(
    *, refresh: bool = False, persist: bool = True
) -> Tuple[Optional[Dict[str, Any]], str]:
    """获取可用评估；返回 (assessment, error_reason)。

    只有外盘整体快照缺失（status=missing）才返回 None，由调用方阻断生成；
    个别类目缺失会降级为中性并继续。
    """
    if not refresh:
        cached = load_assessment()
        if cached and cached.get("status") == "ready" and _is_fresh(cached):
            return cached, ""

    with _LOCK:
        if not refresh:
            cached = load_assessment()
            if cached and cached.get("status") == "ready" and _is_fresh(cached):
                return cached, ""

        payload = build_assessment(persist=persist)
        if payload.get("status") != "ready":
            reason = str(payload.get("missing_reason") or "assessment_unavailable")
            return None, reason
        return payload, ""


def resolve_category_impact(
    assessment: Optional[Dict[str, Any]], stock_code: str
) -> Optional[Dict[str, Any]]:
    """解析某只股票所属类目的评估结论。"""
    if not assessment or assessment.get("status") != "ready":
        return None
    try:
        from data_provider.base import normalize_stock_code

        normalized = normalize_stock_code(str(stock_code))
    except Exception:  # noqa: BLE001
        normalized = str(stock_code).strip().upper()

    category_code = (assessment.get("stock_categories") or {}).get(normalized)
    if not category_code:
        return None
    category = (assessment.get("categories") or {}).get(category_code)
    if not isinstance(category, dict):
        return None
    return dict(category)


def category_bias_pct(assessment: Optional[Dict[str, Any]], stock_code: str) -> float:
    if not bias_enabled():
        return 0.0
    impact = resolve_category_impact(assessment, stock_code)
    if not impact:
        return 0.0
    try:
        value = float(impact.get("bias_pct") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(-bias_max_pct(), min(bias_max_pct(), value))


def consistency_for_change(
    change_pct: Optional[float],
    impact: Optional[Dict[str, Any]],
    *,
    threshold: Optional[float] = None,
) -> Dict[str, Any]:
    """校验单只股票预测方向与类目评估方向是否一致。

    - 类目中性：预测方向不构成冲突，记 consistent；
    - 方向一致：consistent；
    - 方向相反但预测幅度已超过偏置上限：说明模型强信号覆盖了受限偏置，
      记 ``overridden``（可解释，不计入失败率）；
    - 其余相反：inconsistent。
    """
    if not impact:
        return {"status": "skipped", "reason": "no_category_assessment"}
    if change_pct is None:
        return {"status": "skipped", "reason": "no_predicted_change"}

    dead_zone = flat_pct() if threshold is None else threshold
    try:
        change = float(change_pct)
    except (TypeError, ValueError):
        return {"status": "skipped", "reason": "invalid_predicted_change"}

    predicted_direction = _direction_from_score(change, dead_zone)
    category_direction = str(impact.get("direction") or "flat")
    base = {
        "predicted_direction": predicted_direction,
        "category_direction": category_direction,
        "category_code": impact.get("category_code"),
        "bias_pct": impact.get("bias_pct"),
    }

    if category_direction == "flat":
        return {"status": "consistent", "reason": "neutral_category", **base}
    if predicted_direction == category_direction:
        return {"status": "consistent", **base}
    if abs(change) > bias_max_pct() + dead_zone:
        return {"status": "overridden", "reason": "model_signal_exceeds_bias_cap", **base}
    return {"status": "inconsistent", **base}


def summarize_consistency(items: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """汇总一批产物的方向一致性；无评估信息时返回 skipped。"""
    consistent = 0
    inconsistent = 0
    overridden = 0
    skipped = 0
    mismatches = []

    for code, item in (items or {}).items():
        check = item.get("category_consistency") or {}
        status = check.get("status")
        if status == "consistent":
            consistent += 1
        elif status == "overridden":
            overridden += 1
        elif status == "inconsistent":
            inconsistent += 1
            if len(mismatches) < 20:
                mismatches.append(
                    {
                        "code": code,
                        "predicted_direction": check.get("predicted_direction"),
                        "category_direction": check.get("category_direction"),
                        "category_code": check.get("category_code"),
                    }
                )
        else:
            skipped += 1

    total = consistent + inconsistent
    ratio = (consistent / total) if total else None
    if not total:
        return {
            "status": "skipped",
            "reason": "no_assessed_items",
            "consistent": 0,
            "inconsistent": 0,
            "overridden": overridden,
            "skipped": skipped,
            "ratio": None,
            "threshold": consistency_min(),
        }

    passed = ratio is not None and ratio >= consistency_min()
    return {
        "status": "passed" if passed else "failed",
        "consistent": consistent,
        "inconsistent": inconsistent,
        "overridden": overridden,
        "skipped": skipped,
        "ratio": round(ratio, 4) if ratio is not None else None,
        "threshold": consistency_min(),
        "mismatches": mismatches,
    }
