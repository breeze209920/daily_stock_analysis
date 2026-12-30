# -*- coding: utf-8 -*-
"""每日强度前5「临时待确认持仓」（按登录用户隔离，可跨设备同步）。

业务语义（用户 2026-12-15 需求）
    1. 每个交易日自动取「高精度 · 综合强度前5」临时挂入持仓，状态 = 待确认；
    2. 用户逐只填「计划金额 + 股数」并确认 → 状态 = 已确认（**仅标记，不下单、不接账户**）；
    3. 当日未确认的临时候选，在**下一交易日**自动失效（status = expired）；
    4. 下一交易日重新生成当日新的强度前5，循环往复。

设计口径（与 ``notepad.py`` 完全一致的 per-user 落库方式）
    - 数据行落在该用户独立 SQLite（``UserDataBase`` / ``<storage_key>.db``）；
    - 变更通过既有 ``SyncEventHub``（``domain="temp_holdings"``）推给同账号其它设备；
    - ``UserDataBase.metadata.create_all`` 建引擎时自动补齐新表，老库无需手工迁移。

关键不变量
    - **每天每个用户只有一组当日候选**：``UNIQUE(user_id 隐含, trade_date, code)``，
      per-user 库本身已隔离用户，故唯一键用 ``(trade_date, code)``；
    - **幂等**：同一交易日重复调用 ``ensure_today`` 不会重复生成（已存在即返回）；
    - **失效只针对待确认**：已确认（confirmed）是用户已决策的结果，**不随次日失效**，
      永久保留在「已确认」列表里可追溯；只有 pending 在跨日时置 expired；
    - **数据源只读**：强度榜来自 ``ledger_four_price_rank.rank``（只读台账），
      台账缺失/空榜时返回可解释的空结果与 error_code，绝不伪造候选。

交易日口径
    “今日”取 A 股「自然交易日」（``_effective_trade_date``）：交易日 0 点起即为今日，
    次日一刷新即失效昨日 pending 并生成新 TOP5（不等收盘）；非交易日沿用最近交易日，
    保证周末/节假日不误触发；失效判定按 ``trade_date < 今日``。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
    inspect,
    select,
    text,
)

from src.stock_platform.models import utcnow_naive
from src.stock_platform.sync_event_hub import SyncEvent, SyncEventHub
from src.stock_platform.user_data import PlatformUserDatabaseManager, UserDataBase

logger = logging.getLogger("TempHoldings")

#: 状态常量（与前端契约一致）
STATUS_PENDING = "pending"
STATUS_CONFIRMED = "confirmed"
STATUS_EXPIRED = "expired"
STATUS_IGNORED = "ignored"

#: 每次生成取前几名（与截图「强度前5」一致）
TOP_N = 5

#: 单用户最多保留多少个历史交易日的候选（超出裁剪，避免无限增长）
KEEP_DAYS = 120


class UserDailyCandidate(UserDataBase):
    """当日强度前5临时候选行（每行 = 一只待确认/已确认标的）。"""

    __tablename__ = "user_daily_candidates"
    __table_args__ = (
        UniqueConstraint("trade_date", "code", name="uq_daily_candidate_day_code"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    #: 生成候选的交易日（YYYY-MM-DD，A 股有效交易日）
    trade_date = Column(String(10), nullable=False, index=True)
    #: 强度榜目标交易日（台账口径，可能与生成日不同）
    target_date = Column(String(10), default="")
    #: 裸 6 位股票代码
    code = Column(String(16), nullable=False, index=True)
    name = Column(String(64), default="")
    #: 当日强度名次（1~5）
    rank = Column(Integer, default=0)
    #: 综合强度分（三口径百分位均值 0~100）
    composite_score = Column(Float)
    #: 低→收涨幅（%）
    low_to_close_pct = Column(Float)
    #: 近 3 期准确率（0~100）
    recent_accurate_pct = Column(Float)
    #: 近 3 期已核对期数
    recent_verified = Column(Integer)
    #: 档位/精度标签（如 3期1标1）
    accuracy_label = Column(String(32), default="")

    # ── 选股决策字段（2026-12-15 扩展，直接来自强度榜台账，零额外请求） ──
    #: 预测四价（与强度榜同口径，非 dashboard 二次推断）
    pred_open = Column(Float)
    pred_high = Column(Float)
    pred_low = Column(Float)
    pred_close = Column(Float)
    #: 预期收盘涨幅（%）：(预测收 - 锚定前收)/锚定前收
    expected_pct = Column(Float)
    #: 低点挂单成交概率（0~1）
    fill_prob = Column(Float)
    #: 上涨概率（0~100）
    prob_up = Column(Float)
    #: 预测振幅（%）
    amplitude_pct = Column(Float)
    #: 预测波动带（低/高，来自台账区间）
    range_low = Column(Float)
    range_high = Column(Float)
    #: 低→收调整后空间（%，曲线标定后可捕获）
    low_to_close_adj_pct = Column(Float)
    #: 预测来源档（kronos/engine/...）
    engine_tier = Column(String(24), default="")
    #: 状态：pending / confirmed / expired / ignored
    status = Column(String(16), nullable=False, default=STATUS_PENDING, index=True)
    #: 用户确认的计划金额（元）
    amount = Column(Float)
    #: 用户确认的计划股数
    quantity = Column(Float)
    #: 用户确认时间
    confirmed_at = Column(DateTime)
    #: 失效/忽略原因
    note = Column(String(128), default="")
    #: 确认后联动写入的真实持仓 trade event id（撤销时精确删除；无联动则 None）
    real_trade_id = Column(Integer)
    #: 联动写入的真实持仓账户 id
    real_account_id = Column(Integer)
    #: 真实持仓联动状态: none / linked / failed
    real_link_status = Column(String(16), default="none")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(
        DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False, index=True
    )


def _effective_trade_date() -> str:
    """当前 A 股「自然交易日」（YYYY-MM-DD）——交易日 0 点起即为今日。

    口径（用户 2026-12-16 需求）：
        - 交易日当天（含凌晨/开盘/盘中）均返回当日：次日一刷新即失效昨日未确认
          候选并生成当日新 TOP5，无需等到收盘；
        - 非交易日（周末/节假日）沿用最近一个交易日，避免节假日误触发失效；
        - 与全局 ``get_effective_trading_date``（盘后=当日、盘中=上一完整交易日）刻意
          不同：本模块是「每日任务归属日」语义，与台账 target_date 无关。

    实现：``cal.date_to_session(当日, direction="previous")`` —— 当日是交易日时
    返回当日，否则返回之前最近一个交易日。日历不可用时回落本地日期（仅跳周末）。
    """
    try:
        import exchange_calendars as xcals

        cal = xcals.get_calendar("XSHG")  # 上交所 ≈ A 股交易日
        session = cal.date_to_session(date.today(), direction="previous")
        traded = getattr(session, "date", None)
        return (traded() if callable(traded) else traded).isoformat()[:10]
    except Exception as exc:  # noqa: BLE001 - 日历不可用不阻断功能
        logger.debug("[temp-holdings] 交易日历不可用，回落本地日期: %s", exc)
    from datetime import timedelta

    fallback = date.today()
    while fallback.weekday() >= 5:  # 5=周六 6=周日
        fallback -= timedelta(days=1)
    return fallback.isoformat()


def _ensure_decision_columns(engine) -> None:
    """老库补列：模型新增的选股决策字段在已存在的 per-user 库里可能缺失。

    ``create_all`` 只建新表、不给已有表加列；这里用 SQLAlchemy inspect + ALTER
    做幂等补列（同时兼容 SQLite / PostgreSQL）。补列失败只记日志，不阻断主流程。
    """
    try:
        inspector = inspect(engine)
        table = UserDailyCandidate.__tablename__
        if table not in inspector.get_table_names():
            return  # 表还不存在，create_all 会用完整模型建表
        existing = {c["name"] for c in inspector.get_columns(table)}
        # 与模型字段一一对应；DDL 用通用的 DOUBLE PRECISION 兼容 PG，SQLite 亦接受
        wanted = {
            "pred_open": "FLOAT",
            "pred_high": "FLOAT",
            "pred_low": "FLOAT",
            "pred_close": "FLOAT",
            "expected_pct": "FLOAT",
            "fill_prob": "FLOAT",
            "prob_up": "FLOAT",
            "amplitude_pct": "FLOAT",
            "range_low": "FLOAT",
            "range_high": "FLOAT",
            "low_to_close_adj_pct": "FLOAT",
            "engine_tier": "VARCHAR(24)",
            # 真实持仓联动字段（确认后写入 portfolio，撤销时精确删除）
            "real_trade_id": "INTEGER",
            "real_account_id": "INTEGER",
            "real_link_status": "VARCHAR(16)",
        }
        missing = [(name, ddl) for name, ddl in wanted.items() if name not in existing]
        if not missing:
            return
        with engine.begin() as conn:
            for name, ddl in missing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        logger.info("[temp-holdings] 已补决策字段: %s", [n for n, _ in missing])
    except Exception as exc:  # noqa: BLE001 - 迁移失败不影响读取旧数据
        logger.warning("[temp-holdings] 决策字段补列跳过: %s", exc)


def _accuracy_label(item: Dict[str, Any]) -> Tuple[str, Optional[float], Optional[int]]:
    """从强度榜行的 recent_accuracy 提取「X期Y标Z」标签与准确率高亮值。"""
    acc = item.get("recent_accuracy") or {}
    verified = int(acc.get("verified") or 0)
    grades = acc.get("grades") or {}
    precise = int(grades.get("精准") or 0)
    standard = int(grades.get("标准") or 0)
    label = f"{verified}期{precise}标{standard}" if verified else ""
    accurate_pct: Optional[float] = None
    if verified > 0:
        accurate_pct = round((precise + standard) / verified * 100.0, 1)
    return label, accurate_pct, (verified or None)


def _serialize(row: UserDailyCandidate) -> Dict[str, Any]:
    return {
        "id": row.id,
        "tradeDate": row.trade_date,
        "targetDate": row.target_date or "",
        "code": row.code,
        "name": row.name or row.code,
        "rank": row.rank,
        "compositeScore": row.composite_score,
        "lowToClosePct": row.low_to_close_pct,
        "recentAccuratePct": row.recent_accurate_pct,
        "recentVerified": row.recent_verified,
        "accuracyLabel": row.accuracy_label or "",
        # 选股决策字段（HLC四价 + 入手信号）
        "predOpen": row.pred_open,
        "predHigh": row.pred_high,
        "predLow": row.pred_low,
        "predClose": row.pred_close,
        "expectedPct": row.expected_pct,
        "fillProb": row.fill_prob,
        "probUp": row.prob_up,
        "amplitudePct": row.amplitude_pct,
        "rangeLow": row.range_low,
        "rangeHigh": row.range_high,
        "lowToCloseAdjPct": row.low_to_close_adj_pct,
        "engineTier": row.engine_tier or "",
        "status": row.status,
        "amount": row.amount,
        "quantity": row.quantity,
        "confirmedAt": row.confirmed_at.isoformat(timespec="seconds") if row.confirmed_at else None,
        "note": row.note or "",
        # 真实持仓联动：linked=已登记真实持仓 / failed=联动失败仅标记 / none=无
        "realTradeId": row.real_trade_id,
        "realAccountId": row.real_account_id,
        "realLinkStatus": row.real_link_status or "none",
    }


def _decision_fields(item: Dict[str, Any]) -> Dict[str, Any]:
    """从强度榜行提取选股决策字段（四价 + 入手信号），类型容错、缺失留 None。"""
    def f(key: str) -> Optional[float]:
        value = item.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    return {
        "pred_open": f("open"),
        "pred_high": f("high"),
        "pred_low": f("low"),
        "pred_close": f("close"),
        "expected_pct": f("expected_pct"),
        "fill_prob": f("fill_prob"),
        "prob_up": f("prob_up"),
        "amplitude_pct": f("amplitude_pct"),
        "range_low": f("range_low"),
        "range_high": f("range_high"),
        "low_to_close_adj_pct": f("low_to_close_adj_pct"),
        "engine_tier": str(item.get("engine_tier") or "")[:24] or None,
    }


class PlatformUserTempHoldingsService:
    """每日强度前5临时持仓服务：所有读写都带 user_id，天然按账号隔离。"""

    domain = "temp_holdings"

    def __init__(
        self,
        database: Optional[PlatformUserDatabaseManager] = None,
        portfolio_service: Optional[Any] = None,
    ):
        self.db = database or PlatformUserDatabaseManager.get_instance()
        # 真实持仓记账器：默认延迟创建 PortfolioService（主库），测试可注入假实现。
        # 不用在 import 期实例化，避免与主库初始化的循环依赖。
        self._portfolio_service = portfolio_service

    def _get_portfolio_service(self):
        if self._portfolio_service is None:
            from src.services.portfolio_service import PortfolioService

            self._portfolio_service = PortfolioService()
        return self._portfolio_service

    # ── 真实持仓联动（跨库：per-user 候选库 ↔ 主库 portfolio）────────────────
    def _link_real_holding(
        self, code: str, name: str, trade_date: str, amount: float, quantity: float
    ) -> Tuple[Optional[int], Optional[int], str]:
        """确认后按计划均价写入真实持仓，返回 (trade_id, account_id, status)。

        均价 = amount / quantity。账户取第一个 active 的 portfolio 账户。
        任何异常都降级为 failed（仅标记候选、不阻断确认），由 note 记录原因。
        """
        if quantity <= 0 or amount <= 0:
            return None, None, "failed"
        try:
            svc = self._get_portfolio_service()
            accounts = svc.list_accounts(include_inactive=False) or []
            if not accounts:
                return None, None, "failed"
            account_id = int(accounts[0]["id"])
            price = float(amount) / float(quantity)
            if price <= 0:
                return None, None, "failed"
            from datetime import date as _date

            try:
                trade_day = _date.fromisoformat(trade_date)
            except (ValueError, TypeError):
                trade_day = _date.today()
            result = svc.record_trade(
                account_id=account_id,
                symbol=code,
                trade_date=trade_day,
                side="buy",
                quantity=float(quantity),
                price=price,
                market="cn",
                note=f"强度前5选股确认 · {name or code}（临时持仓联动）",
            )
            trade_id = int(result.get("id")) if result and result.get("id") else None
            return trade_id, account_id, ("linked" if trade_id else "failed")
        except Exception as exc:  # noqa: BLE001 - 真实持仓登记失败不阻断候选确认
            logger.warning("[temp-holdings] 真实持仓联动失败(code=%s): %s", code, exc)
            return None, None, "failed"

    def _unlink_real_holding(self, trade_id: Optional[int]) -> bool:
        """撤销确认时删除对应那笔真实持仓；无 trade_id 或删除失败返回 False。"""
        if not trade_id:
            return False
        try:
            svc = self._get_portfolio_service()
            return bool(svc.delete_trade_event(int(trade_id)))
        except Exception as exc:  # noqa: BLE001 - 删除失败不阻断候选撤销
            logger.warning("[temp-holdings] 真实持仓撤销失败(trade_id=%s): %s", trade_id, exc)
            return False

    # ── 同步 ────────────────────────────────────────────────────────────────
    def _publish(self, user_id: int) -> None:
        try:
            SyncEventHub.get_instance().publish(
                int(user_id), SyncEvent(self.domain, self.version(user_id))
            )
        except Exception as exc:  # noqa: BLE001 - 同步失败不影响主流程
            logger.debug("[temp-holdings] 同步事件推送失败: %s", exc)

    def version(self, user_id: int) -> str:
        with self.db.session(int(user_id)) as session:
            record = session.scalar(
                select(UserDailyCandidate)
                .order_by(UserDailyCandidate.updated_at.desc())
                .limit(1)
            )
        if record is None or record.updated_at is None:
            return ""
        return record.updated_at.isoformat()

    # ── 核心：确保当日候选 ────────────────────────────────────────────────────
    def ensure_today(self, user_id: int) -> Dict[str, Any]:
        """获取当日候选：先跨日失效未确认项，再按需生成当日强度前5（幂等）。

        返回 ``{tradeDate, items, generated, expired, error, errorCode}``。
        """
        uid = int(user_id)
        today = _effective_trade_date()

        # 0) 老库幂等补列：必须在开启 immediate 写事务之前做。
        #    SQLite WAL 下 immediate 事务持写锁，若补列放到事务内用独立连接 ALTER
        #    会因锁冲突失败；且 ORM SELECT 已按新模型列生成，缺列会直接报错。
        #    用普通 session 取 bind（未持锁），补列走独立短事务，随后关闭。
        with self.db.session(uid) as probe:
            _ensure_decision_columns(probe.get_bind())

        with self.db.transaction(uid, immediate=True) as session:
            # 1) 跨日失效：所有 trade_date < 今日 且仍 pending 的候选 → expired
            stale = list(
                session.scalars(
                    select(UserDailyCandidate).where(
                        UserDailyCandidate.trade_date < today,
                        UserDailyCandidate.status == STATUS_PENDING,
                    )
                ).all()
            )
            expired_count = 0
            for row in stale:
                row.status = STATUS_EXPIRED
                row.note = "当日未确认，次日自动失效"
                expired_count += 1

            # 2) 当日是否已有候选（幂等）
            existing = list(
                session.scalars(
                    select(UserDailyCandidate)
                    .where(UserDailyCandidate.trade_date == today)
                    .order_by(UserDailyCandidate.rank.asc(), UserDailyCandidate.id.asc())
                ).all()
            )
            generated = 0
            error = None
            error_code = None
            # 3) 生成当日强度前5；或对已有行回填决策字段（老库升级场景）。
            #    两种情况都需要榜单数据，故统一取一次：无候选时不发多余请求。
            #    另外，同一「自然交易日」内台账目标日仍可能推进（例：盘后全量批次
            #    把 target_date 从 T 推到 T+1）；未确认候选必须跟着刷新，否则卡片
            #    会拿旧预测四价和最新个股卡对不上。已确认行保留当时决策快照，不回写。
            need_rank = not existing or any(
                r.pred_high is None or r.pred_low is None or r.pred_close is None
                or r.expected_pct is None for r in existing
            )
            if existing and not need_rank:
                try:
                    from src.services.ledger_four_price_rank import resolve_universe

                    current_target = str(resolve_universe().get("target_date") or "")
                except Exception as exc:  # noqa: BLE001 - 探测失败沿用原幂等行为
                    logger.debug("[temp-holdings] 目标日探测失败，跳过刷新检查: %s", exc)
                    current_target = ""
                need_rank = bool(current_target) and any(
                    r.status == STATUS_PENDING and r.target_date != current_target
                    for r in existing
                )
            if need_rank:
                try:
                    from src.services.ledger_four_price_rank import rank

                    payload = rank(limit=TOP_N, basis="composite", accuracy="high")
                    if payload.get("error_code"):
                        error_code = payload["error_code"]
                        error = str(payload.get("error") or "强度榜数据源不可用")
                    else:
                        target_date = str(payload.get("target_date") or "")
                        gainers = list(payload.get("gainers") or [])
                        by_code = {str(it.get("stock_code") or ""): it for it in gainers}

                        if not existing:
                            # 3a) 首次生成
                            for position, item in enumerate(gainers, 1):
                                label, acc_pct, verified = _accuracy_label(item)
                                session.add(
                                    UserDailyCandidate(
                                        trade_date=today,
                                        target_date=target_date,
                                        code=str(item.get("stock_code") or ""),
                                        name=str(item.get("stock_name") or "") or None,
                                        rank=int(position),
                                        composite_score=item.get("composite_score"),
                                        low_to_close_pct=item.get("low_to_close_pct"),
                                        recent_accurate_pct=acc_pct,
                                        recent_verified=verified,
                                        accuracy_label=label,
                                        status=STATUS_PENDING,
                                        **_decision_fields(item),
                                    )
                                )
                                generated += 1
                        else:
                            # 3b) 回填：只补决策字段/未确认行的目标日快照，
                            #     绝不动 status / amount / confirmed_at。
                            rank_by_code = {
                                str(it.get("stock_code") or ""): position
                                for position, it in enumerate(gainers, 1)
                            }
                            target_refresh = bool(target_date) and any(
                                r.status == STATUS_PENDING and r.target_date != target_date
                                for r in existing
                            )
                            if target_refresh:
                                # 目标日推进后，未入选新榜单的 pending 行必须退出当日候选，
                                # 否则会带着旧四价混在“强度前5”里。
                                for row in existing:
                                    if row.status == STATUS_PENDING and row.code not in by_code:
                                        row.status = STATUS_EXPIRED
                                        row.note = "目标日更新，未进入新强度榜"
                                        expired_count += 1
                            for row in existing:
                                item = by_code.get(row.code)
                                if not item:
                                    continue
                                # 已确认行是用户当时的决策依据：缺字段的历史库仍允许补列，
                                # 但不跟随目标日刷新；只有 pending 行才换目标日快照。
                                target_changed = bool(
                                    target_refresh
                                    and row.status == STATUS_PENDING
                                    and row.target_date != target_date
                                )
                                if target_changed:
                                    label, acc_pct, verified = _accuracy_label(item)
                                    row.target_date = target_date
                                    row.rank = int(rank_by_code.get(row.code) or row.rank or 0)
                                    row.composite_score = item.get("composite_score")
                                    row.low_to_close_pct = item.get("low_to_close_pct")
                                    row.recent_accurate_pct = acc_pct
                                    row.recent_verified = verified
                                    row.accuracy_label = label
                                    row.note = ""
                                for field, value in _decision_fields(item).items():
                                    if target_changed or (getattr(row, field) is None and value is not None):
                                        setattr(row, field, value)
                            if target_refresh:
                                existing_codes = {r.code for r in existing}
                                for position, item in enumerate(gainers, 1):
                                    code = str(item.get("stock_code") or "")
                                    if not code or code in existing_codes:
                                        continue
                                    label, acc_pct, verified = _accuracy_label(item)
                                    session.add(
                                        UserDailyCandidate(
                                            trade_date=today,
                                            target_date=target_date,
                                            code=code,
                                            name=str(item.get("stock_name") or "") or None,
                                            rank=int(position),
                                            composite_score=item.get("composite_score"),
                                            low_to_close_pct=item.get("low_to_close_pct"),
                                            recent_accurate_pct=acc_pct,
                                            recent_verified=verified,
                                            accuracy_label=label,
                                            status=STATUS_PENDING,
                                            **_decision_fields(item),
                                        )
                                    )
                                    generated += 1

                        if not gainers:
                            error = "强度榜当日无可用候选（台账未生成或高精度过滤后为空）"
                except Exception as exc:  # noqa: BLE001 - 榜单异常返回可解释空结果
                    logger.warning("[temp-holdings] 生成强度前5失败: %s", exc)
                    error_code = "rank_failed"
                    error = str(exc)[:300]

            # 4) 历史裁剪（仅删极老记录，不动已确认的当日数据）
            self._prune(session, today)

            items = list(
                session.scalars(
                    select(UserDailyCandidate)
                    .where(UserDailyCandidate.trade_date == today)
                    .order_by(UserDailyCandidate.rank.asc(), UserDailyCandidate.id.asc())
                ).all()
            )
            result = {
                "tradeDate": today,
                "items": [_serialize(r) for r in items],
                "generated": generated,
                "expired": expired_count,
                "error": error,
                "errorCode": error_code,
            }
        if generated or expired_count:
            self._publish(uid)
        return result

    def _prune(self, session, today: str) -> None:
        """保留最近 KEEP_DAYS 个交易日的候选行（纯字符串日期按字典序即时间序）。"""
        try:
            cutoff_rows = session.execute(
                select(UserDailyCandidate.trade_date)
                .distinct()
                .order_by(UserDailyCandidate.trade_date.desc())
                .limit(KEEP_DAYS)
            ).scalars().all()
            cutoff = min(cutoff_rows) if cutoff_rows else today
            session.query(UserDailyCandidate).filter(
                UserDailyCandidate.trade_date < cutoff,
                UserDailyCandidate.status.in_([STATUS_EXPIRED, STATUS_IGNORED]),
            ).delete(synchronize_session=False)
        except Exception as exc:  # noqa: BLE001 - 裁剪失败不影响主流程
            logger.debug("[temp-holdings] 历史裁剪跳过: %s", exc)

    # ── 用户操作 ────────────────────────────────────────────────────────────
    def confirm(
        self, user_id: int, code: str, amount: float, quantity: float
    ) -> Optional[Dict[str, Any]]:
        """确认一只当日候选，并按计划均价联动写入真实持仓。

        金额/股数必须为正。跨库（候选 per-user 库 ↔ 主库 portfolio）无法同事务，
        采用补偿式顺序：先校验 pending 并取回标的名 → 写真实持仓拿 trade_id →
        进 immediate 事务标记 confirmed 并落关联字段；若期间状态被并发改变，
        回删刚写的真实持仓，避免重复登记。真实持仓写入失败时降级为「仅标记」，
        real_link_status=failed，不阻断用户确认。
        """
        uid = int(user_id)
        today = _effective_trade_date()
        norm_code = str(code or "").strip().upper()
        amount = float(amount)
        quantity = float(quantity)
        if amount <= 0 or quantity <= 0:
            raise ValueError("金额与数量必须大于 0")

        # 1) 预校验：是否仍为待确认（不在写事务内，避免跨库长锁）
        with self.db.session(uid) as probe:
            pre = probe.scalar(
                select(UserDailyCandidate).where(
                    UserDailyCandidate.trade_date == today,
                    UserDailyCandidate.code == norm_code,
                )
            )
            if pre is None or pre.status != STATUS_PENDING:
                return None
            pre_name = pre.name or norm_code

        # 2) 跨库写真实持仓（失败降级，不阻断）
        trade_id, account_id, link_status = self._link_real_holding(
            norm_code, pre_name, today, amount, quantity
        )

        # 3) immediate 事务标记候选；二次检查防并发重复登记
        orphan_trade_id: Optional[int] = None
        with self.db.transaction(uid, immediate=True) as session:
            row = session.scalar(
                select(UserDailyCandidate).where(
                    UserDailyCandidate.trade_date == today,
                    UserDailyCandidate.code == norm_code,
                )
            )
            if row is None or row.status != STATUS_PENDING:
                orphan_trade_id = trade_id  # 已被并发处理，回删刚写的真实持仓
            else:
                row.status = STATUS_CONFIRMED
                row.amount = amount
                row.quantity = quantity
                row.confirmed_at = datetime.now()
                row.real_trade_id = trade_id
                row.real_account_id = account_id
                row.real_link_status = link_status
                if link_status == "linked":
                    row.note = "已确认，并登记真实持仓"
                elif link_status == "failed":
                    row.note = "已确认；真实持仓登记失败，仅标记"
                else:
                    row.note = "已确认（未联动真实持仓）"
                payload = _serialize(row)

        if orphan_trade_id:
            self._unlink_real_holding(orphan_trade_id)
            return None
        self._publish(uid)
        return payload

    def undo_confirm(self, user_id: int, code: str) -> Optional[Dict[str, Any]]:
        """撤销确认：恢复 pending，并同步删除对应那笔真实持仓。

        先删真实持仓再清候选关联，避免「候选已恢复但真实持仓残留」。
        删除失败时仍恢复候选，但以 note 标注需人工处理，不留静默坏账。
        """
        uid = int(user_id)
        today = _effective_trade_date()
        norm_code = str(code or "").strip().upper()

        with self.db.transaction(uid, immediate=True) as session:
            row = session.scalar(
                select(UserDailyCandidate).where(
                    UserDailyCandidate.trade_date == today,
                    UserDailyCandidate.code == norm_code,
                )
            )
            if row is None or row.status != STATUS_CONFIRMED:
                return None
            linked_trade_id = row.real_trade_id
            # 先删真实持仓（跨库），拿到结果后再定候选 note
            unlinked = self._unlink_real_holding(linked_trade_id) if linked_trade_id else True
            row.status = STATUS_PENDING
            row.amount = None
            row.quantity = None
            row.confirmed_at = None
            row.real_trade_id = None
            row.real_account_id = None
            row.real_link_status = "none"
            if linked_trade_id and not unlinked:
                row.note = f"已撤销；真实持仓 #{linked_trade_id} 删除失败，请手动核对"
            else:
                row.note = ""
            payload = _serialize(row)
        self._publish(uid)
        return payload

    def ignore(self, user_id: int, code: str) -> Optional[Dict[str, Any]]:
        """忽略一只当日候选（主动放弃，不进入正式持仓）。"""
        uid = int(user_id)
        today = _effective_trade_date()
        norm_code = str(code or "").strip().upper()
        with self.db.transaction(uid, immediate=True) as session:
            row = session.scalar(
                select(UserDailyCandidate).where(
                    UserDailyCandidate.trade_date == today,
                    UserDailyCandidate.code == norm_code,
                )
            )
            if row is None or row.status != STATUS_PENDING:
                return None
            row.status = STATUS_IGNORED
            row.note = "用户主动忽略"
            payload = _serialize(row)
        self._publish(uid)
        return payload

    # ── 查询 ────────────────────────────────────────────────────────────────
    def get_by_code(self, user_id: int, code: str) -> Optional[Dict[str, Any]]:
        """按代码取该用户最近一条候选（任意状态），供个股中控详情页直接用 code 定位。"""
        norm_code = str(code or "").strip().upper()
        with self.db.session(int(user_id)) as session:
            row = session.scalar(
                select(UserDailyCandidate)
                .where(UserDailyCandidate.code == norm_code)
                .order_by(UserDailyCandidate.trade_date.desc(), UserDailyCandidate.id.desc())
                .limit(1)
            )
            return _serialize(row) if row else None

    def confirmed_holdings(self, user_id: int, *, limit: int = 100) -> List[Dict[str, Any]]:
        """所有已确认（跨日保留）的候选，按确认时间倒序。"""
        with self.db.session(int(user_id)) as session:
            rows = list(
                session.scalars(
                    select(UserDailyCandidate)
                    .where(UserDailyCandidate.status == STATUS_CONFIRMED)
                    .order_by(UserDailyCandidate.confirmed_at.desc(), UserDailyCandidate.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
        return [_serialize(r) for r in rows]

    def history(
        self, user_id: int, *, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """失效/忽略历史（可追溯），按交易日倒序。"""
        with self.db.session(int(user_id)) as session:
            rows = list(
                session.scalars(
                    select(UserDailyCandidate)
                    .where(
                        UserDailyCandidate.status.in_([STATUS_EXPIRED, STATUS_IGNORED])
                    )
                    .order_by(UserDailyCandidate.trade_date.desc(), UserDailyCandidate.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
        return [_serialize(r) for r in rows]
