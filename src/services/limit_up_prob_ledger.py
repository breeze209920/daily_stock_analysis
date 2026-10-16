# -*- coding: utf-8 -*-
"""打板「次日涨停概率」台账（独立 SQLite：首次留存不可修改 + 次日回填 + 校准汇总）。

为什么需要
    打板表的次日涨停概率 = 「同日同高度晋级率」× 四组**启发式倍率**（封单强度 / 首封时间 /
    炸板 / 板块合力）。倍率至今是经验取值、未经拟合，要拟合就必须先有「概率 + 因子 + 实际
    晋级」的历史样本；而梯队快照只在被访问时写 30 分钟缓存，天然留不住。本台账把它变成
    每天自动累积的结构化数据。

设计（与 ``kronos/next_day_ledger.py`` 一致）
    1. 独立文件 ``data/limit_up_prob_ledger.db``，不与主库耦合；
    2. **首次留存不可修改**：``UNIQUE(stock_code, target_date)`` + ``INSERT OR IGNORE``，
       同一天重复 ingest 只保留首条，日后核对的是「当时到底给了什么」；
    3. 目标交易日收盘后从仓库 ``daily_bars`` 回填实际封板结果，只写一次；
    4. 滚动保留（默认 120 天，够做倍率回归）。

CLI（便于核对与校准）::

    .venv/bin/python -m src.services.limit_up_prob_ledger ingest
    .venv/bin/python -m src.services.limit_up_prob_ledger verify
    .venv/bin/python -m src.services.limit_up_prob_ledger stats --days 60
    .venv/bin/python -m src.services.limit_up_prob_ledger list --days 7
    .venv/bin/python -m src.services.limit_up_prob_ledger prune
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger("LimitUpProbLedger")

_KEEP_DAYS = int(os.getenv("LIMIT_UP_PROB_LEDGER_DAYS", "120") or 120)

#: 概率公式版本。**换公式必须改这个值**：同一 (股票, 目标日) 只留首条，
#: 若不同代际的样本混在一起拟合倍率，得到的"实测倍率"就是脏的。
#:   arith-90cap-v1 —— 2026-10-11 之前：基准 × 倍率（算术），`min(90.0, p)` 硬封顶
#:   odds-v2        —— 2026-10-11 起：基准 × 倍率在**几率尺度**相乘（p' = o'/(1+o')），不封顶
#:                     同时基准由「只按连板高度」升级为「高度 × 换手档」（细档缺失回退高度）
PROB_VERSION = os.getenv("LIMIT_UP_PROB_VERSION", "odds-v2").strip() or "odds-v2"

#: 历史遗留行（没有版本戳）统一视为初代公式。
LEGACY_PROB_VERSION = "arith-90cap-v1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS limit_up_prob (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_code    TEXT    NOT NULL,
    stock_name    TEXT,
    as_of_date    TEXT    NOT NULL,
    target_date   TEXT    NOT NULL,
    predicted_at  TEXT    NOT NULL,
    prob_version  TEXT,
    board_count   INTEGER,
    limit_up_prob REAL,
    base_prob     REAL,
    prior         TEXT,
    seal_strength_pct REAL,
    seal_amount_yi REAL,
    first_seal_time TEXT,
    broken_count  INTEGER,
    sector_zt_count INTEGER,
    turnover_rate REAL,
    factors       TEXT,
    reasons       TEXT,
    actual_high   REAL,
    actual_close  REAL,
    actual_pct_chg REAL,
    promoted      INTEGER,
    verified_at   TEXT,
    created_at    TEXT    NOT NULL,
    UNIQUE(stock_code, target_date)
);
CREATE INDEX IF NOT EXISTS idx_lup_as_of ON limit_up_prob(as_of_date);
"""


def _ledger_path() -> Path:
    override = os.getenv("LIMIT_UP_PROB_LEDGER_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[2] / "data" / "limit_up_prob_ledger.db"


def _warehouse_path() -> Path:
    override = os.getenv("MARKET_QUANT_WAREHOUSE_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[2] / "data" / "warehouse.duckdb"


def _connect() -> sqlite3.Connection:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(_SCHEMA)
    _ensure_columns(conn)
    return conn


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """老库补列：``CREATE TABLE IF NOT EXISTS`` 不会给已存在的表加列。"""
    existing = {row[1] for row in conn.execute("PRAGMA table_info(limit_up_prob)")}
    for name, col_type in (("prob_version", "TEXT"),):
        if name not in existing:
            conn.execute(f"ALTER TABLE limit_up_prob ADD COLUMN {name} {col_type}")
    conn.commit()


def _round(value: Any, digits: int = 4) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return round(f, digits)


def next_trading_day(day: date) -> date:
    """``day`` 之后的下一个交易日（日历不可用时退化为自然日 +1）。"""
    try:
        from src.core.trading_calendar import is_market_open

        cur = day + timedelta(days=1)
        for _ in range(15):
            if is_market_open("cn", cur):
                return cur
            cur += timedelta(days=1)
    except Exception as exc:  # noqa: BLE001 - 日历不可用时按自然日兜底
        logger.warning("[LUP] 交易日历不可用，按自然日 +1: %s", exc)
    return day + timedelta(days=1)


def _normalize_day(value: Any, fallback: date) -> str:
    raw = str(value or "")[:10].replace("/", "-")
    if len(raw) == 8 and raw.isdigit():
        raw = f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        return fallback.isoformat()


def record_ladder(
    ladder: Dict[str, Any],
    *,
    as_of_date: Optional[str] = None,
    target_date: Optional[str] = None,
) -> int:
    """把一份涨停梯队（``_calc_limit_up_ladder`` 输出）留存进台账；返回新增条数。

    ``as_of_date`` 缺省取当日有效交易日；``target_date`` 缺省取其后第一个交易日。
    """
    rows = (ladder or {}).get("board_stocks") or []
    if not rows:
        return 0

    fallback_as_of = date.today()
    try:
        from src.core.trading_calendar import get_effective_trading_date

        fallback_as_of = get_effective_trading_date("cn")
    except Exception:  # noqa: BLE001 - 取不到就按自然日
        pass
    as_of = _normalize_day(as_of_date or ladder.get("date"), fallback_as_of)
    target = _normalize_day(target_date, next_trading_day(date.fromisoformat(as_of)))

    now = datetime.now().isoformat(timespec="seconds")
    payload = []
    for stock in rows:
        code = str(stock.get("code") or "").strip().upper()
        if not code:
            continue
        payload.append((
            code,
            stock.get("name"),
            as_of,
            target,
            now,
            PROB_VERSION,
            int(stock.get("board_count") or 0) or None,
            _round(stock.get("limit_up_prob"), 2),
            _round(stock.get("limit_up_prob_base"), 2),
            str(stock.get("limit_up_prob_prior") or "") or None,
            _round(stock.get("seal_strength_pct"), 3),
            _round(stock.get("seal_amount_yi"), 3),
            str(stock.get("first_seal_time") or "") or None,
            int(stock.get("broken_count") or 0),
            int(stock.get("sector_zt_count") or 0),
            _round(stock.get("turnover_rate"), 3),
            json.dumps(stock.get("limit_up_prob_factors") or [], ensure_ascii=False),
            json.dumps(stock.get("limit_up_prob_reasons") or [], ensure_ascii=False),
            now,
        ))
    if not payload:
        return 0

    conn = _connect()
    try:
        cur = conn.executemany(
            """
            INSERT OR IGNORE INTO limit_up_prob (
                stock_code, stock_name, as_of_date, target_date, predicted_at, prob_version,
                board_count, limit_up_prob, base_prob, prior,
                seal_strength_pct, seal_amount_yi, first_seal_time,
                broken_count, sector_zt_count, turnover_rate,
                factors, reasons, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            payload,
        )
        conn.commit()
        inserted = cur.rowcount or 0
    finally:
        prune(conn=conn)
        conn.close()
    return inserted


def _load_actual(code: str, target_day: str) -> Optional[Dict[str, Any]]:
    """从仓库读取目标交易日的实际行情（缺数据返回 None）。测试可 monkeypatch。"""
    try:

        bare = str(code).strip().upper().split(".")[0]
        path = _warehouse_path()
        if not path.is_file():
            return None
        con = open_duckdb_readonly(str(path))
        try:
            row = con.execute(
                "select high, close, pct_chg from daily_bars where code = ? and trade_date = ?",
                (bare, target_day),
            ).fetchone()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 回填失败不阻断，下次再试
        logger.warning("[LUP] 读取实际行情失败 %s %s: %s", code, target_day, exc)
        return None
    if not row:
        return None
    return {"high": row[0], "close": row[1], "pct_chg": row[2]}


def verify_pending(*, limit: int = 3000, today: Optional[date] = None) -> int:
    """为已到期（target_date <= today）的行回填实际封板结果；返回回填条数。"""
    from src.core.price_limit import is_limit_up_close

    cutoff = (today or date.today()).isoformat()
    conn = _connect()
    filled = 0
    try:
        rows = conn.execute(
            """
            SELECT id, stock_code, stock_name, target_date FROM limit_up_prob
            WHERE promoted IS NULL AND target_date <= ?
            ORDER BY target_date DESC LIMIT ?
            """,
            (cutoff, int(limit)),
        ).fetchall()
        for r in rows:
            actual = _load_actual(r["stock_code"], r["target_date"])
            if not actual or not actual.get("close"):
                continue
            promoted = is_limit_up_close(
                code=r["stock_code"],
                high=actual.get("high"),
                close=actual.get("close"),
                pct_chg=actual.get("pct_chg"),
                name=str(r["stock_name"] or ""),
            )
            cur = conn.execute(
                """
                UPDATE limit_up_prob SET
                    actual_high = ?, actual_close = ?, actual_pct_chg = ?,
                    promoted = ?, verified_at = ?
                WHERE id = ? AND promoted IS NULL
                """,
                (
                    _round(actual.get("high"), 3),
                    _round(actual.get("close"), 3),
                    _round(actual.get("pct_chg"), 3),
                    1 if promoted else 0,
                    datetime.now().isoformat(timespec="seconds"),
                    r["id"],
                ),
            )
            filled += cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return filled


def ingest(*, verify: bool = True) -> Dict[str, Any]:
    """盘后入口：抓取当日涨停梯队 → 留存概率与因子 → 回填历史待核对行。"""
    from data_provider.short_term_sentiment_fetcher import ShortTermSentimentFetcher
    from src.services.short_term_review_service import ShortTermReviewService

    raw = ShortTermSentimentFetcher().fetch_all_raw()
    ladder = ShortTermReviewService()._calc_limit_up_ladder(raw)
    inserted = record_ladder(ladder)
    filled = verify_pending() if verify else 0
    return {"inserted": inserted, "verified": filled, "as_of": ladder.get("date")}


def prune(*, keep_days: Optional[int] = None, conn: Optional[sqlite3.Connection] = None) -> int:
    days = _KEEP_DAYS if keep_days is None else int(keep_days)
    if days <= 0:
        return 0
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    own = conn is None
    conn = conn or _connect()
    try:
        cur = conn.execute("DELETE FROM limit_up_prob WHERE as_of_date < ?", (cutoff,))
        conn.commit()
        return cur.rowcount or 0
    finally:
        if own:
            conn.close()


def list_recent(*, days: Optional[int] = None, limit: int = 200) -> List[Dict[str, Any]]:
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM limit_up_prob WHERE as_of_date >= ? ORDER BY target_date DESC, id DESC LIMIT ?",
                (cutoff, int(limit)),
            ).fetchall()
        ]
    finally:
        conn.close()


def _rate(rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rows:
        return None
    promoted = sum(int(r.get("promoted") or 0) for r in rows)
    return {
        "n": len(rows),
        "promoted": promoted,
        "rate_pct": round(promoted / len(rows) * 100.0, 1),
    }


def _verified_rows(
    conn: sqlite3.Connection,
    cutoff: str,
    *,
    version: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """窗口内已核对的行；``version`` 给定时只取该公式版本（历史遗留行按初代版本计）。"""
    sql = (
        "SELECT *, COALESCE(prob_version, ?) AS prob_version_resolved "
        "FROM limit_up_prob WHERE as_of_date >= ? AND promoted IS NOT NULL"
    )
    params: List[Any] = [LEGACY_PROB_VERSION, cutoff]
    if version:
        sql += " AND COALESCE(prob_version, ?) = ?"
        params += [LEGACY_PROB_VERSION, version]
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def version_counts(*, days: Optional[int] = None) -> Dict[str, int]:
    """各公式版本的已核对样本数（用于发现"跨代混拟合"风险）。"""
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT COALESCE(prob_version, ?) v, COUNT(*) n FROM limit_up_prob "
            "WHERE as_of_date >= ? AND promoted IS NOT NULL GROUP BY 1",
            (LEGACY_PROB_VERSION, cutoff),
        ).fetchall()
    finally:
        conn.close()
    return {str(r["v"]): int(r["n"]) for r in rows}


# ── 倍率拟合：把「经验倍率」换成「实测倍率」────────────────────────────────────
#: 每个因子：台账字段、分档规则（与 ``_limit_up_prob`` 的启发式档位一一对应）、当前经验倍率。
#: 分档必须与启发式一致，拟合结果才能无缝替换，缺样本时回退原值。
def _time_bucket(value: Any) -> Optional[str]:
    text = str(value or "")
    if len(text) < 5:
        return None
    hhmm = text[:5].replace(":", "")
    if not hhmm.isdigit():
        return None
    if hhmm <= "0925":
        return "le0925"
    if hhmm <= "1000":
        return "le1000"
    if hhmm <= "1130":
        return "le1130"
    if hhmm <= "1400":
        return "le1400"
    return "gt1400"


def _num_bucket(value: Any, thresholds: Sequence[float]) -> Optional[str]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    for threshold in thresholds:
        if v >= threshold:
            return f"ge{threshold:g}"
    return f"lt{thresholds[-1]:g}"


FACTOR_BUCKETS: Dict[str, Dict[str, Any]] = {
    "封单强度": {
        "field": "seal_strength_pct",
        "bucket_of": lambda row: _num_bucket(row.get("seal_strength_pct"), (20.0, 10.0, 5.0, 2.0)),
        "heuristic": {"ge20": 1.6, "ge10": 1.35, "ge5": 1.15, "ge2": 1.0, "lt2": 0.8},
    },
    "首封时间": {
        "field": "first_seal_time",
        "bucket_of": lambda row: _time_bucket(row.get("first_seal_time")),
        "heuristic": {"le0925": 1.35, "le1000": 1.15, "le1130": 1.0, "le1400": 0.9, "gt1400": 0.75},
    },
    "炸板": {
        "field": "broken_count",
        "bucket_of": lambda row: _num_bucket(row.get("broken_count"), (2.0, 1.0)),
        "heuristic": {"ge2": 0.55, "ge1": 0.75, "lt1": 1.0},
    },
    "板块合力": {
        "field": "sector_zt_count",
        "bucket_of": lambda row: _num_bucket(row.get("sector_zt_count"), (5.0, 3.0, 2.0)),
        "heuristic": {"ge5": 1.25, "ge3": 1.1, "ge2": 1.0, "lt2": 0.9},
    },
}


def factor_bucket(name: str, row: Dict[str, Any]) -> Optional[str]:
    """某只票在指定因子上落在哪个档位（无有效值返回 None）。供台账拟合与服务复用。"""
    spec = FACTOR_BUCKETS.get(name)
    if not spec:
        return None
    try:
        return spec["bucket_of"](row)  # type: ignore[index]
    except Exception:  # noqa: BLE001 - 脏数据按无档位处理
        return None


def fit_factors(
    *,
    days: Optional[int] = None,
    min_samples: int = 30,
    version: Optional[str] = PROB_VERSION,
) -> Dict[str, Any]:
    """按已核对样本拟合各因子档位的实测倍率。

    倍率 = 该档实测晋级率 ÷ 全体实测晋级率（截断在 [0.5, 2.0]，避免小样本极端值）。
    只有 ``n >= min_samples`` 的档位才标记 ``applied=True``，服务端只采信这些档位，
    其余继续用经验值——即「证据够了才自动接管，不够就保持原样」。

    ``version`` 默认只取**当前概率公式版本**的样本：同一 (股票, 目标日) 只留首条，
    不同代际的公式混在一起拟合，得到的"实测倍率"就是脏的。传 ``version=None`` 可看全量。
    """
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        rows = _verified_rows(conn, cutoff, version=version)
    finally:
        conn.close()

    overall = _rate(rows)
    if not overall or not overall["rate_pct"]:
        return {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "window_days": days, "min_samples": min_samples, "samples": len(rows),
            "version": version or "all", "current_prob_version": PROB_VERSION,
            "versions": version_counts(days=days),
            "overall_rate_pct": overall["rate_pct"] if overall else None,
            "factors": {}, "note": "样本不足或全体晋级率为 0，暂不产出拟合倍率",
        }
    base = float(overall["rate_pct"])
    factors: Dict[str, Any] = {}
    for name, spec in FACTOR_BUCKETS.items():
        buckets: Dict[str, Any] = {}
        for key, heuristic in (spec["heuristic"] or {}).items():
            group = [r for r in rows if factor_bucket(name, r) == key]
            entry: Dict[str, Any] = {"heuristic": heuristic}
            if group:
                stat = _rate(group) or {}
                rate_pct = float(stat.get("rate_pct") or 0.0)
                entry.update({
                    "n": stat.get("n"),
                    "promoted": stat.get("promoted"),
                    "rate_pct": stat.get("rate_pct"),
                    "multiplier": round(min(2.0, max(0.5, rate_pct / base)), 3) if base else None,
                    "applied": bool(stat.get("n", 0) >= min_samples),
                })
            else:
                entry.update({"n": 0, "applied": False})
            buckets[key] = entry
        factors[name] = buckets
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "window_days": days,
        "min_samples": min_samples,
        "samples": len(rows),
        "version": version or "all",
        "current_prob_version": PROB_VERSION,
        "versions": version_counts(days=days),
        "overall_rate_pct": overall["rate_pct"],
        "factors": factors,
    }


def _factor_fit_path() -> Path:
    override = os.getenv("LIMIT_UP_FACTOR_FIT_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[2] / "data" / "limit_up_factor_fit.json"


def write_factor_fit(
    *,
    days: Optional[int] = None,
    min_samples: int = 30,
    version: Optional[str] = PROB_VERSION,
) -> Dict[str, Any]:
    """拟合并把结果落到 ``data/limit_up_factor_fit.json``（服务端按 mtime 读取）。"""
    payload = fit_factors(days=days, min_samples=min_samples, version=version)
    path = _factor_fit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    payload["path"] = str(path)
    return payload


def _prob_bucket(prob: Optional[float]) -> str:
    if prob is None:
        return "无概率"
    if prob < 30:
        return "<30（偏弱）"
    if prob < 60:
        return "30~60（中性）"
    return ">=60（偏强）"


def stats(*, days: Optional[int] = None, version: Optional[str] = None) -> Dict[str, Any]:
    """校准汇总：整体、概率分档、连板高度、四组倍率区分度，以及各公式版本样本数。"""
    days = _KEEP_DAYS if days is None else int(days)
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    conn = _connect()
    try:
        rows = _verified_rows(conn, cutoff, version=version)
        versions = {
            str(r["v"]): int(r["n"])
            for r in conn.execute(
                "SELECT COALESCE(prob_version, ?) v, COUNT(*) n FROM limit_up_prob "
                "WHERE as_of_date >= ? AND promoted IS NOT NULL GROUP BY 1",
                (LEGACY_PROB_VERSION, cutoff),
            ).fetchall()
        }
    finally:
        conn.close()
    if not rows:
        return {
            "verified": 0,
            "versions": versions,
            "note": "暂无已核对样本（等待目标交易日收盘后回填）",
        }

    by_prob: Dict[str, Any] = {}
    for key in ("<30（偏弱）", "30~60（中性）", ">=60（偏强）", "无概率"):
        bucket_rows = [r for r in rows if _prob_bucket(r.get("limit_up_prob")) == key]
        if bucket_rows:
            by_prob[key] = _rate(bucket_rows)

    by_height: Dict[str, Any] = {}
    for height in sorted({int(r.get("board_count") or 0) for r in rows}):
        group = [r for r in rows if int(r.get("board_count") or 0) == height]
        by_height[str(height)] = _rate(group)

    # 倍率区分度：还原每只票的因子倍率，比较「放大组（>1.0）」与「中性/缩小组（<=1.0）」。
    factor_buckets: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for r in rows:
        try:
            factors = json.loads(r.get("factors") or "[]")
        except Exception:  # noqa: BLE001 - 脏数据按无因子处理
            factors = []
        for f in factors if isinstance(factors, list) else []:
            name = str((f or {}).get("name") or "")
            if not name:
                continue
            try:
                multiplier = float((f or {}).get("multiplier"))
            except (TypeError, ValueError):
                continue
            bucket = factor_buckets.setdefault(name, {"boost": [], "cut": []})
            bucket["boost" if multiplier > 1.0 else "cut"].append(r)
    by_factor = {
        name: {
            "boost_gt1": _rate(bucket["boost"]),
            "neutral_or_cut_le1": _rate(bucket["cut"]),
        }
        for name, bucket in factor_buckets.items()
    }

    return {
        "verified": len(rows),
        "version": version or "all",
        "versions": versions,
        "current_prob_version": PROB_VERSION,
        "overall": _rate(rows),
        "by_prob": by_prob,
        "by_height": by_height,
        "by_factor": by_factor,
    }


def _main() -> int:
    ap = argparse.ArgumentParser(description="打板次日涨停概率台账")
    ap.add_argument("cmd", choices=["ingest", "verify", "prune", "list", "stats", "fit"])
    ap.add_argument("--days", type=int, default=None)
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--min-samples", type=int, default=30, help="档位自动接管所需的最小样本数")
    ap.add_argument("--dry-run", action="store_true", help="fit 时只打印，不落盘")
    ap.add_argument("--version", default=None, help="只统计该概率公式版本（stats 用；缺省全量）")
    ap.add_argument("--all-versions", action="store_true", help="fit 时跨公式版本拟合（默认只用当前版本）")
    args = ap.parse_args()

    if args.cmd == "ingest":
        print(json.dumps(ingest(), ensure_ascii=False))
    elif args.cmd == "verify":
        print(f"回填 {verify_pending(limit=args.limit)} 条")
    elif args.cmd == "prune":
        print(f"清理 {prune(keep_days=args.days)} 条")
    elif args.cmd == "list":
        for row in list_recent(days=args.days, limit=args.limit):
            print(json.dumps(row, ensure_ascii=False))
    elif args.cmd == "fit":
        version = None if args.all_versions else PROB_VERSION
        if args.dry_run:
            print(json.dumps(
                fit_factors(days=args.days, min_samples=args.min_samples, version=version),
                ensure_ascii=False, indent=2,
            ))
        else:
            result = write_factor_fit(days=args.days, min_samples=args.min_samples, version=version)
            summary = {
                "path": result.get("path"),
                "samples": result.get("samples"),
                "version": result.get("version"),
                "versions": result.get("versions"),
                "overall_rate_pct": result.get("overall_rate_pct"),
                "applied_buckets": sum(
                    1
                    for buckets in (result.get("factors") or {}).values()
                    for entry in buckets.values()
                    if entry.get("applied")
                ),
            }
            print(json.dumps(summary, ensure_ascii=False))
    else:
        print(json.dumps(stats(days=args.days, version=args.version), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
