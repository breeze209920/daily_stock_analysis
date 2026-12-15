# -*- coding: utf-8 -*-
"""数据层 · 多维强弱评分与动态标的池（按登录用户隔离，可跨设备同步）。

阶段一落地（2026-12-15 · 短线智能化全链路方案 §1）

设计目标
    在 ``ledger_four_price_rank.rank()`` 的「综合强度」之上构建**五维强弱评分**，
    并做噪音剔除，产出可驱动的「动态标的池」。评分所需字段**全部来自 rank() 的
    现成输出**，零额外 IO、零重复请求——这是相对重造轮子最关键的优化。

五维评分（0~100，权重和为 1）
    S1 预测强度   w=0.30  composite_score（三口径全样本百分位均值，rank 现成）
    S2 趋势动量   w=0.20  rel_strength_pct（相对强度百分位）+ pct_expected_pct 兜底
    S3 预测一致性 w=0.15  prob_up 归一 × 方向一致性（expected 与 low→close 同号）
    S4 量能可成交 w=0.15  fill_prob（低点挂单成交概率，作为"拿得到货"的代理）
    S5 质量可信   w=0.20  recent_accurate_pct × 已核对期数置信折扣

关键不变量
    - 与 ``temp_holdings`` 完全一致的 per-user 落库（UserDataBase + SyncEventHub）；
    - 幂等：同一交易日重复 ensure_today 不重复生成；
    - 只读台账：数据源来自 rank()（只读），缺榜返回可解释空结果，绝不伪造；
    - 纯函数：``score_item`` / ``noise_check`` 无 IO、无 now()，可供回测同源调用。
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    inspect,
    select,
    text,
)

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import PlatformUserDatabaseManager, UserDataBase

logger = logging.getLogger("CandidatePool")

#: 五维权重（和为 1）
WEIGHTS = {
    "prediction": 0.30,
    "momentum": 0.20,
    "consistency": 0.15,
    "liquidity": 0.15,
    "quality": 0.20,
}

#: 标的池默认容量（阶段一取前 20，供后续 L2 精算）
POOL_SIZE = 20
KEEP_DAYS = 120

# ── 噪音剔除阈值（集中一处，便于回测调参） ──
MAX_AMPLITUDE_PCT = 20.0     # 预测振幅 >20% 视为噪音（波动过大、难控风险）
MIN_PROB_UP = 5.0            # 上涨概率 <5% 直接剔除（方向极弱）
MIN_PRICE = 2.0              # 股价 <2 元的低价噪音
MAX_PRICE = 3000.0           # 极端价格（数据错位保护）
ST_KEYWORDS = ("ST", "*ST", "退")  # 风险警示标的


class UserCandidateRow(UserDataBase):
    """标的池快照行（每行 = 一只候选，含五维评分与剔除原因）。"""

    __tablename__ = "user_candidate_pool"
    __table_args__ = (
        UniqueConstraint("trade_date", "code", name="uq_candidate_pool_day_code"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_date = Column(String(10), nullable=False, index=True)
    target_date = Column(String(10), default="")
    code = Column(String(16), nullable=False, index=True)
    name = Column(String(64), default="")
    rank = Column(Integer, default=0)
    #: 五维强弱总分（0~100）
    strength_score = Column(Float)
    #: 各维度分（JSON: {prediction,momentum,consistency,liquidity,quality}）
    dimensions = Column(Text, default="")
    #: 是否保留（False = 命中噪音规则被剔除）
    kept = Column(Integer, default=1)
    #: 剔除原因（kept=0 时有值）
    excluded_reason = Column(String(64), default="")
    #: 入选理由（各维度 top 贡献的中文简述，JSON 数组）
    reasons = Column(Text, default="")
    # ── 随行保存的关键字段（供前端展示与后续 L2 复用，零额外请求） ──
    composite_score = Column(Float)
    prob_up = Column(Float)
    fill_prob = Column(Float)
    amplitude_pct = Column(Float)
    expected_pct = Column(Float)
    rel_strength_pct = Column(Float)
    recent_accurate_pct = Column(Float)
    pred_high = Column(Float)
    pred_low = Column(Float)
    pred_close = Column(Float)
    created_at = Column(DateTime, default=utcnow_naive)


def _effective_trade_date() -> str:
    """当前 A 股有效交易日（YYYY-MM-DD）；日历不可用时回落最近工作日。"""
    try:
        from src.core.trading_calendar import get_effective_trading_date

        result = get_effective_trading_date("cn", datetime.now())
        if result is not None:
            return str(result)[:10]
    except Exception as exc:  # noqa: BLE001 - 日历不可用不阻断功能
        logger.debug("[candidate-pool] 交易日历不可用，回落本地日期: %s", exc)
    fallback = date.today()
    while fallback.weekday() >= 5:  # 5=周六 6=周日
        fallback = date.fromordinal(fallback.toordinal() - 1)
    return fallback.isoformat()


def _ensure_columns(engine) -> None:
    """老库补列：与 temp_holdings._ensure_decision_columns 同款幂等 ALTER。"""
    try:
        inspector = inspect(engine)
        table = UserCandidateRow.__tablename__
        if table not in inspector.get_table_names():
            return  # 表不存在，create_all 会用完整模型建表
        existing = {c["name"] for c in inspector.get_columns(table)}
        wanted = {
            "strength_score": "FLOAT",
            "dimensions": "TEXT",
            "kept": "INTEGER",
            "excluded_reason": "VARCHAR(64)",
            "reasons": "TEXT",
            "composite_score": "FLOAT",
            "prob_up": "FLOAT",
            "fill_prob": "FLOAT",
            "amplitude_pct": "FLOAT",
            "expected_pct": "FLOAT",
            "rel_strength_pct": "FLOAT",
            "recent_accurate_pct": "FLOAT",
            "pred_high": "FLOAT",
            "pred_low": "FLOAT",
            "pred_close": "FLOAT",
            "created_at": "DATETIME",
        }
        missing = [(name, ddl) for name, ddl in wanted.items() if name not in existing]
        if not missing:
            return
        with engine.begin() as conn:
            for name, ddl in missing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        logger.info("[candidate-pool] 老库补列完成: %s", [n for n, _ in missing])
    except Exception as exc:  # noqa: BLE001 - 补列失败只记日志
        logger.warning("[candidate-pool] 老库补列失败: %s", exc)


def _num(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and value == value:  # 排除 NaN
        return float(value)
    return None


def _accuracy_of(item: Dict[str, Any]) -> Tuple[Optional[float], int]:
    """从强度榜行的 ``recent_accuracy`` 提取 (准确率%, 已核对期数)。

    rank() 默认输出把准确率放在嵌套 dict（CSV 导出才展开成平铺列），
    这里统一取值，供 S5 评分与落库共用，避免恒为 0。
    """
    acc = item.get("recent_accuracy") or {}
    verified = int(acc.get("verified") or 0)
    grades = acc.get("grades") or {}
    precise = int(grades.get("精准") or 0)
    standard = int(grades.get("标准") or 0)
    accurate_pct = round((precise + standard) / verified * 100.0, 1) if verified else None
    return accurate_pct, verified


def _clip01(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return max(0.0, min(1.0, value))


def noise_check(item: Dict[str, Any]) -> Tuple[bool, str]:
    """噪音剔除（纯函数）：返回 (是否保留, 剔除原因)。"""
    code = str(item.get("stock_code") or "")
    name = str(item.get("stock_name") or "")
    if len(code) != 6 or not code.isdigit():
        return False, "非个股代码"
    if any(k in name for k in ST_KEYWORDS):
        return False, "ST/退市风险"
    close = _num(item.get("close")) or _num(item.get("expected_close"))
    if close is not None and (close < MIN_PRICE or close > MAX_PRICE):
        return False, "价格异常"
    amp = _num(item.get("amplitude_pct"))
    if amp is not None and amp > MAX_AMPLITUDE_PCT:
        return False, "振幅过大"
    prob = _num(item.get("prob_up"))
    if prob is not None and prob < MIN_PROB_UP:
        return False, "方向概率过低"
    return True, ""


def score_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """五维评分（纯函数）：返回 {total, dimensions, reasons}。

    所有维度基于 rank() 现成字段；缺失维度按 0 处理并同步显示，绝不伪造。
    """
    dims: Dict[str, float] = {}
    reasons: List[str] = []

    # S1 预测强度：composite_score 已是 0~100
    comp = _num(item.get("composite_score"))
    s1 = max(0.0, min(100.0, comp)) if comp is not None else 0.0
    dims["prediction"] = round(s1, 2)

    # S2 趋势动量：rel_strength_pct（相对强度百分位）优先，
    #   兜底用 rank() 现成的 pct_prev_close（= 三口径百分位之一，字段名以 rank 实测为准）。
    rel = _num(item.get("rel_strength_pct"))
    pct_prev = _num(item.get("pct_prev_close"))
    base = rel if rel is not None else pct_prev
    s2 = max(0.0, min(100.0, base)) if base is not None else 0.0
    dims["momentum"] = round(s2, 2)

    # S3 预测一致性：prob_up 归一 × 方向一致性（expected 与 low→close 同号）
    prob = _num(item.get("prob_up"))
    prob_score = max(0.0, min(100.0, prob)) if prob is not None else 50.0
    exp_pct = _num(item.get("expected_pct"))
    lc_pct = _num(item.get("low_to_close_pct"))
    if exp_pct is not None and lc_pct is not None:
        consistency = 1.0 if (exp_pct >= 0) == (lc_pct >= 0) else 0.5
    else:
        consistency = 0.7  # 数据不全时中性折扣
    s3 = prob_score * consistency
    dims["consistency"] = round(s3, 2)

    # S4 量能可成交：fill_prob(0~1) × 100
    fill = _clip01(_num(item.get("fill_prob")))
    s4 = (fill * 100.0) if fill is not None else 0.0
    dims["liquidity"] = round(s4, 2)

    # S5 质量可信：准确率 × 已核对期数置信折扣（准确率取自 recent_accuracy）
    acc, verified = _accuracy_of(item)
    confidence = min(1.0, verified / 3.0)  # 核对 0/1/2/3 期 → 0/.33/.67/1
    s5 = (acc * confidence) if acc is not None else 0.0
    dims["quality"] = round(s5, 2)

    total = sum(dims[k] * WEIGHTS[k] for k in WEIGHTS)

    # 入选理由：取贡献最高的两个维度（贡献 = 维度分 × 权重）
    label = {
        "prediction": "综合强度领先",
        "momentum": "相对强度居前",
        "consistency": "上涨概率占优",
        "liquidity": "低吸易成交",
        "quality": "历史命中率高",
    }
    contrib = sorted(
        ((label[k], dims[k] * WEIGHTS[k]) for k in WEIGHTS),
        key=lambda p: p[1],
        reverse=True,
    )
    for text_value, _ in contrib[:2]:
        if text_value not in reasons:
            reasons.append(text_value)

    return {"total": round(total, 2), "dimensions": dims, "reasons": reasons}


def _serialize(row: UserCandidateRow) -> Dict[str, Any]:
    try:
        dims = json.loads(row.dimensions or "{}")
    except Exception:  # noqa: BLE001
        dims = {}
    try:
        reasons = json.loads(row.reasons or "[]")
    except Exception:  # noqa: BLE001
        reasons = []
    return {
        "code": row.code,
        "name": row.name,
        "rank": row.rank,
        "strengthScore": row.strength_score,
        "dimensions": dims,
        "reasons": reasons,
        "kept": bool(row.kept),
        "excludedReason": row.excluded_reason or "",
        "compositeScore": row.composite_score,
        "probUp": row.prob_up,
        "fillProb": row.fill_prob,
        "amplitudePct": row.amplitude_pct,
        "expectedPct": row.expected_pct,
        "relStrengthPct": row.rel_strength_pct,
        "recentAccuratePct": row.recent_accurate_pct,
        "predHigh": row.pred_high,
        "predLow": row.pred_low,
        "predClose": row.pred_close,
    }


class PlatformUserCandidatePoolService:
    """标的池服务：所有读写带 user_id，天然按账号隔离。"""

    def __init__(self, database: Optional[PlatformUserDatabaseManager] = None) -> None:
        self.db = database or PlatformUserDatabaseManager.get_instance()

    def _publish(self, user_id: int) -> None:
        try:
            SyncEventHub.get_instance().publish(
                SyncEvent(domain="candidate_pool", user_id=int(user_id))
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[candidate-pool] 同步事件推送失败: %s", exc)

    def version(self, user_id: int) -> str:
        with self.db.session(int(user_id)) as session:
            n = session.scalar(
                select(UserCandidateRow).where(UserCandidateRow.trade_date == _effective_trade_date())
            )
        return f"candidate_pool:{user_id}:{n.id if n else 0}"

    def ensure_today(self, user_id: int) -> Dict[str, Any]:
        """幂等生成当日标的池；跨日裁剪历史。"""
        uid = int(user_id)
        today = _effective_trade_date()

        # 补列必须在 immediate 写事务之前（避免 WAL 写锁冲突）
        with self.db.session(uid) as probe:
            _ensure_columns(probe.get_bind())

        error_code: Optional[str] = None
        error: Optional[str] = None
        generated = 0
        target_date = ""

        with self.db.transaction(uid, immediate=True) as session:
            existing = list(
                session.scalars(
                    select(UserCandidateRow).where(UserCandidateRow.trade_date == today)
                ).all()
            )
            if not existing:
                try:
                    from src.services.ledger_four_price_rank import rank

                    payload = rank(limit=POOL_SIZE, basis="composite", accuracy="high")
                    if payload.get("error_code"):
                        error_code = payload["error_code"]
                        error = str(payload.get("error") or "强度榜数据源不可用")
                    else:
                        target_date = str(payload.get("target_date") or "")
                        for position, item in enumerate(payload.get("gainers") or [], 1):
                            kept, reason = noise_check(item)
                            score = score_item(item)
                            session.add(
                                UserCandidateRow(
                                    trade_date=today,
                                    target_date=target_date,
                                    code=str(item.get("stock_code") or ""),
                                    name=str(item.get("stock_name") or "") or None,
                                    rank=int(position),
                                    strength_score=score["total"] if kept else None,
                                    dimensions=json.dumps(score["dimensions"], ensure_ascii=False),
                                    reasons=json.dumps(score["reasons"], ensure_ascii=False),
                                    kept=1 if kept else 0,
                                    excluded_reason=reason,
                                    composite_score=_num(item.get("composite_score")),
                                    prob_up=_num(item.get("prob_up")),
                                    fill_prob=_num(item.get("fill_prob")),
                                    amplitude_pct=_num(item.get("amplitude_pct")),
                                    expected_pct=_num(item.get("expected_pct")),
                                    rel_strength_pct=_num(item.get("rel_strength_pct")),
                                    recent_accurate_pct=_accuracy_of(item)[0],
                                    pred_high=_num(item.get("high")),
                                    pred_low=_num(item.get("low")),
                                    pred_close=_num(item.get("close")),
                                )
                            )
                            generated += 1
                        if not (payload.get("gainers") or []):
                            error = "强度榜当日无可用候选"
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[candidate-pool] 生成标的池失败: %s", exc)
                    error_code = "rank_failed"
                    error = str(exc)[:300]
            else:
                target_date = existing[0].target_date or ""

            self._prune(session, today)

        if generated:
            self._publish(uid)

        with self.db.session(uid) as session:
            rows = list(
                session.scalars(
                    select(UserCandidateRow).where(UserCandidateRow.trade_date == today).order_by(
                        UserCandidateRow.kept.desc(), UserCandidateRow.rank.asc()
                    )
                ).all()
            )
            items = [_serialize(r) for r in rows]

        kept_n = sum(1 for i in items if i["kept"])
        return {
            "tradeDate": today,
            "targetDate": target_date,
            "items": items,
            "total": len(items),
            "kept": kept_n,
            "excluded": len(items) - kept_n,
            "generated": generated,
            "errorCode": error_code,
            "error": error,
        }

    def _prune(self, session, today: str) -> None:
        cutoff = date.fromisoformat(today).toordinal() - KEEP_DAYS
        stale = [
            r for r in session.scalars(select(UserCandidateRow)).all()
            if date.fromisoformat(r.trade_date).toordinal() < cutoff
        ]
        for row in stale:
            session.delete(row)

    def refresh(self, user_id: int) -> Dict[str, Any]:
        """强制重建当日标的池（删除当日行后重新生成）。"""
        uid = int(user_id)
        today = _effective_trade_date()
        with self.db.transaction(uid, immediate=True) as session:
            rows = list(
                session.scalars(
                    select(UserCandidateRow).where(UserCandidateRow.trade_date == today)
                ).all()
            )
            for row in rows:
                session.delete(row)
        return self.ensure_today(uid)
