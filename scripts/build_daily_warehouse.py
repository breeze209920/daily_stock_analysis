#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全市场日K数据仓构建脚本（P0：数据与台账先行）
=================================================

目标：把全市场沪深京 A 股日K数据批量入库 warehouse.duckdb（daily_bars 表），
替代「逐只实时拉取」，为 market_scan / duckdb 全市场筛选 / 回测提供本地数据底座。

特性：
- 扫描池清洗：指数基线（static/stocks.index.json）∪ 交易所全量名录（akshare SH/SZ/BJ，
  含北交所 430/83x/87x/88x/920 与近期新股）→ 沪深京个股池（排除 ST/退市/指数/基金），
  缓存到 data/a_share_pool.json（默认 12 小时过期自动重建）；
- 分片并发拉取：DataFetcherManager 多源自动 fallback，线程池并发 + 片间限速防限流；
- 断点续传：已有足够样本（>= min_bars 且距最新交易日 <= 10 天）的标的自动跳过；
- 入库即算指标：pct_chg / ma5 / ma10 / ma20 / volume_ratio 预计算，供 DuckDB 筛选直接使用。

用法：
  python scripts/build_daily_warehouse.py --status                 # 查看当前进度
  python scripts/build_daily_warehouse.py --limit 30 --workers 4   # 小批量试跑
  python scripts/build_daily_warehouse.py --days 250               # 全量（约 5200 只）
  python scripts/build_daily_warehouse.py --reset                  # 清空重建
  python scripts/build_daily_warehouse.py --refresh-pool           # 强制重建股票池
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("build_daily_warehouse")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

INDEX_PATH = ROOT / "static" / "stocks.index.json"
POOL_PATH = ROOT / "data" / "a_share_pool.json"
POOL_META_PATH = ROOT / "data" / "a_share_pool.meta.json"
# 允许把整轮刷新写到副本（``DSA_WAREHOUSE_DB_PATH``），成功后再由调度侧原子换回线上库。
# DuckDB 的写连接会独占文件锁：刷新跑多久，API 侧所有仓库读取就失败多久 —— 2026-10-12
# 实测 18:30 那轮补跑期间，K 线预测面板直接报「无法获取 600623 的历史数据」。
# 不设该变量时行为完全不变（仍直接写线上库）。
WAREHOUSE_PATH = Path(
    os.getenv("DSA_WAREHOUSE_DB_PATH") or (ROOT / "data" / "warehouse.duckdb")
)
# 刷新完成率自检留痕：DuckDB 被占用/中断导致静默留缺口时，运维与健康检查可据此告警（C-02）。
REFRESH_STATUS_PATH = Path(
    os.getenv("WAREHOUSE_REFRESH_STATUS_PATH")
    or (ROOT / "data" / "warehouse_refresh_status.json")
)

# 沪深京 A 股代码前缀白名单（3 位前缀）：
#   沪市：600/601/603/605（主板）、688/689（科创板）
#   深市：000/001/002/003（主板）、300/301（创业板）
#   北交所：430、920（前缀连续的 83x/87x/88x 另见 _BJ_PREFIX_RANGES）
CODE_PREFIX_WHITELIST = (
    "600", "601", "603", "605", "688", "689",
    "000", "001", "002", "003", "300", "301",
    "430", "920",
)
# 北交所三位前缀区间：830~839、870~879、880~889
_BJ_PREFIX_RANGES = ((830, 839), (870, 879), (880, 889))
INCREMENTAL_DAYS = 15  # 盘后增量刷新窗口（自然日）
DEFAULT_POOL_TTL_HOURS = 12  # 股票池缓存有效期（小时），DSA_WAREHOUSE_POOL_TTL_HOURS 可覆盖


MIN_BARS = 120          # 已入库样本足够且覆盖目标交易日后跳过（断点续传）
# 仓库写连接遇 DuckDB 文件锁冲突时的重试（见 _duck_connect_with_retry）
DUCK_LOCK_RETRY_ATTEMPTS = int(os.getenv("WAREHOUSE_LOCK_RETRY_ATTEMPTS", "8") or 8)
DUCK_LOCK_RETRY_BASE_DELAY = float(
    os.getenv("WAREHOUSE_LOCK_RETRY_BASE_DELAY", "0.5") or 0.5
)

DEFAULT_RETRY_ATTEMPTS = 2
DEFAULT_RETRY_BASE_DELAY = 2.0
COMPLETE_COVERAGE_RATIO = 0.8
_WAREHOUSE_REPAIRED_PATHS: set[str] = set()


def _is_st_or_delisted(name: Any) -> bool:
    """名称含 ST（风险警示）或 退（退市）即排除。"""
    text = str(name or "").upper()
    return "ST" in text or "退" in text


def _is_supported_code(code: str) -> bool:
    """6 位纯数字且落在沪深京 A 股前缀白名单内（含北交所 430/83x/87x/88x/920）。"""
    raw = str(code or "").strip()
    if len(raw) != 6 or not raw.isdigit():
        return False
    if raw.startswith(CODE_PREFIX_WHITELIST):
        return True
    prefix = int(raw[:3])
    return any(low <= prefix <= high for low, high in _BJ_PREFIX_RANGES)


def _is_bse_code(code: str) -> bool:
    """北交所代码判定（Baostock 不覆盖北交所，换手率回填须排除以免无效请求）。"""
    raw = str(code or "").strip()
    if len(raw) != 6 or not raw.isdigit():
        return False
    if raw.startswith(("430", "920")):
        return True
    prefix = int(raw[:3])
    return any(low <= prefix <= high for low, high in _BJ_PREFIX_RANGES)


def _pool_ttl_hours() -> float:
    """股票池缓存有效期（小时）；非法值回落默认 12 小时。"""
    raw = os.getenv("DSA_WAREHOUSE_POOL_TTL_HOURS", "")
    try:
        value = float(str(raw).strip()) if str(raw).strip() else DEFAULT_POOL_TTL_HOURS
    except (TypeError, ValueError):
        value = DEFAULT_POOL_TTL_HOURS
    return max(0.0, float(value))


def _pool_cache_fresh() -> bool:
    """缓存池与元数据都存在且未过期时返回 True。"""
    if not (POOL_PATH.exists() and POOL_META_PATH.exists()):
        return False
    try:
        meta = json.loads(POOL_META_PATH.read_text(encoding="utf-8"))
        generated_at = datetime.fromisoformat(str(meta.get("generatedAt")))
    except (TypeError, ValueError, OSError, json.JSONDecodeError):
        return False
    return datetime.now() - generated_at < timedelta(hours=_pool_ttl_hours())


def _write_pool_meta() -> None:
    """写入缓存池生成时间（TTL 判断依据）。"""
    try:
        POOL_META_PATH.parent.mkdir(parents=True, exist_ok=True)
        POOL_META_PATH.write_text(
            json.dumps(
                {"generatedAt": datetime.now().isoformat(timespec="seconds")},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001 - 元数据写失败不阻断
        logger.warning("写入股票池元数据失败: %s", exc)


def _merge_exchange_listings(pool: Dict[str, Dict[str, str]]) -> int:
    """把交易所全量名录中不在基线池里的标的追加进池，返回新增数量。

    名录不可用 / 拉取失败时只记 warning 并返回 0，不影响 index 基线池。
    ts_code 后缀按市场补：沪 .SH / 深 .SZ / 北 .BJ。
    """
    try:
        from src.services import new_stock_service

        listings, _state = new_stock_service.load_full_exchange_listings()
    except Exception as exc:  # noqa: BLE001 - 名录失败不阻断池构建
        logger.warning("交易所名录加载失败，股票池仅使用 index 基线: %s", exc)
        return 0
    if not listings:
        logger.warning("交易所名录为空（akshare 不可用或接口失败），股票池仅使用 index 基线")
        return 0
    suffix_map = {"sh": ".SH", "sz": ".SZ", "bj": ".BJ"}
    added = 0
    for item in listings:
        code = str(item.get("code") or "").strip()
        if not code or code in pool or not _is_supported_code(code):
            continue
        name = item.get("name")
        if _is_st_or_delisted(name):
            continue
        suffix = suffix_map.get(str(item.get("market") or "").lower(), "")
        pool[code] = {
            "code": code,
            "ts_code": f"{code}{suffix}" if suffix else code,
            "name": str(name).strip() if name else code,
        }
        added += 1
    return added


def build_a_share_pool(force: bool = False) -> List[Dict[str, str]]:
    """构建沪深京 A 股个股池（缓存 data/a_share_pool.json）。

    池 = 指数基线（static/stocks.index.json，排除非 CN / ST 退市）
    ∪ 交易所全量名录（akshare SH/SZ/BJ，含北交所与近期新股）。
    缓存默认 12 小时过期（DSA_WAREHOUSE_POOL_TTL_HOURS 可覆盖），过期或 force=True
    时重建，这样盘后增量刷新会自动纳入新上市个股。
    """
    if POOL_PATH.exists() and not force and _pool_cache_fresh():
        try:
            return json.loads(POOL_PATH.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取缓存池失败，重新清洗: %s", exc)

    if not INDEX_PATH.exists():
        raise FileNotFoundError(f"缺少股票代码表: {INDEX_PATH}")
    raw = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    pool: Dict[str, Dict[str, str]] = {}
    skip_st = 0
    skip_market = 0
    for item in raw:
        # 结构：[ts_code, code, name, pinyin, abbr, aliases, market, type, is_active, priority]
        try:
            ts_code, code, name, market = str(item[0]), str(item[1]), str(item[2]), str(item[6])
        except (IndexError, TypeError):
            continue
        if market not in ("CN", "BSE"):  # 仅沪深京 A 股（北交所条目标记为 BSE）
            skip_market += 1
            continue
        if not _is_supported_code(code):
            continue
        if _is_st_or_delisted(name):
            skip_st += 1
            continue
        pool.setdefault(code, {"code": code, "ts_code": ts_code, "name": name})

    index_count = len(pool)
    added = _merge_exchange_listings(pool)
    dedup = list(pool.values())
    POOL_PATH.parent.mkdir(parents=True, exist_ok=True)
    POOL_PATH.write_text(json.dumps(dedup, ensure_ascii=False, indent=1), encoding="utf-8")
    _write_pool_meta()
    logger.info("A股个股池: %d 只（跳过非沪深京 %d / ST或退市 %d）→ %s", len(dedup), skip_market, skip_st, POOL_PATH)
    logger.info(
        "池重建完成: index %d 只 + 交易所名录新增 %d 只 = 共 %d 只",
        index_count,
        added,
        len(dedup),
    )
    return dedup


def _is_duck_lock_conflict(exc: Exception) -> bool:
    """是否 DuckDB 文件锁冲突（单写多读：其它进程持有读连接时会挡住写连接）。

    2026-12-30 实测：Windows 中文系统报的是
    ``IO Error: Cannot open file "...": 另一个程序正在使用此文件，进程无法访问。``，
    不含英文 "Conflicting lock"，导致有界重试直接失效、整轮刷新立即崩溃。
    """
    text = str(exc).lower()
    markers = (
        "conflicting lock", "could not set lock",
        "另一个程序正在使用此文件", "另一个程序正在使用",
        "another program is using this file", "being used by another process",
        "file is locked", "lock is held",
    )
    return any(marker in text for marker in markers)


def _duck_connect_with_retry():
    """建立仓库写连接；被其它进程占用时按指数退避有界重试。

    DuckDB 是「单写多读」的文件级锁：任何进程只要持有读连接（如预测校验器
    15:05-23:59 每 300s 读仓库，窗口与 15:35 的刷新写入重叠），写连接就会抛
    ``IOException("Conflicting lock is held in ...")``。刷新每 100 只落库一次、
    落库点极多，实测 2026-10-08 补跑因此在 4700/4771 处整轮崩溃。
    """
    import duckdb

    attempts = max(1, DUCK_LOCK_RETRY_ATTEMPTS)
    for attempt in range(attempts):
        try:
            return duckdb.connect(str(WAREHOUSE_PATH))
        except Exception as exc:  # noqa: BLE001
            if not _is_duck_lock_conflict(exc) or attempt == attempts - 1:
                raise
            delay = DUCK_LOCK_RETRY_BASE_DELAY * (2 ** attempt)
            logger.warning(
                "仓库写锁被其它进程占用，%.1fs 后重试（第 %d/%d 次）: %s",
                delay,
                attempt + 1,
                attempts,
                exc,
            )
            time.sleep(delay)
    raise RuntimeError("unreachable")  # pragma: no cover


def _duck_conn():
    os.makedirs(WAREHOUSE_PATH.parent, exist_ok=True)
    con = _duck_connect_with_retry()
    con.execute("""
        CREATE TABLE IF NOT EXISTS daily_bars (
            code VARCHAR, trade_date DATE,
            open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
            volume DOUBLE, amount DOUBLE, pct_chg DOUBLE, turnover_rate DOUBLE,
            ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE, volume_ratio DOUBLE,
            PRIMARY KEY (code, trade_date)
        )
    """)
    # 存量库升级：补 turnover_rate 列（老库无此列）
    try:
        cols = [r[0] for r in con.execute("DESCRIBE daily_bars").fetchall()]
        if "turnover_rate" not in cols:
            con.execute("ALTER TABLE daily_bars ADD COLUMN turnover_rate DOUBLE")
            logger.info("已为 daily_bars 增加 turnover_rate 列")
    except Exception as e:  # noqa: BLE001
        logger.warning("daily_bars 列检查失败: %s", e)
    path_key = str(WAREHOUSE_PATH.resolve())
    if path_key not in _WAREHOUSE_REPAIRED_PATHS:
        _backfill_missing_amounts(con)
        _recompute_indicators(con)
        _WAREHOUSE_REPAIRED_PATHS.add(path_key)
    return con


def _backfill_missing_amounts(con) -> int:
    """Backfill legacy rows where the daily source omitted currency turnover."""
    try:
        missing = con.execute(
            """
            SELECT COUNT(*)
            FROM daily_bars
            WHERE (amount IS NULL OR amount <= 0)
              AND volume > 0
              AND close > 0
            """
        ).fetchone()[0]
        if not missing:
            return 0
        con.execute(
            """
            UPDATE daily_bars
            SET amount = volume * (
                COALESCE(open, close) + COALESCE(high, close)
                + COALESCE(low, close) + close
            ) / 4.0
            WHERE (amount IS NULL OR amount <= 0)
              AND volume > 0
              AND close > 0
            """
        )
        logger.info("已回填缺失成交额 %d 行", int(missing))
        return int(missing)
    except Exception as exc:  # noqa: BLE001 - 迁移失败不阻断采集
        logger.warning("成交额历史回填失败: %s", exc)
        return 0


def _recompute_indicators(con, code: Optional[str] = None) -> None:
    """Recompute moving averages and volume ratio over each stock's full history."""
    params = [code] if code else []
    where_clause = "WHERE code = ?" if code else ""
    con.execute(
        f"""
        WITH indicators AS (
            SELECT
                code,
                trade_date,
                CASE WHEN COUNT(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 4 PRECEDING AND CURRENT ROW
                ) = 5 THEN AVG(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 4 PRECEDING AND CURRENT ROW
                ) END AS ma5,
                CASE WHEN COUNT(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 9 PRECEDING AND CURRENT ROW
                ) = 10 THEN AVG(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 9 PRECEDING AND CURRENT ROW
                ) END AS ma10,
                CASE WHEN COUNT(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) = 20 THEN AVG(close) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                ) END AS ma20,
                CASE WHEN COUNT(volume) OVER (
                    PARTITION BY code ORDER BY trade_date
                    ROWS BETWEEN 5 PRECEDING AND 1 PRECEDING
                ) = 5 THEN volume / NULLIF(
                    AVG(volume) OVER (
                        PARTITION BY code ORDER BY trade_date
                        ROWS BETWEEN 5 PRECEDING AND 1 PRECEDING
                    ),
                    0
                ) END AS volume_ratio
            FROM daily_bars
            {where_clause}
        )
        UPDATE daily_bars AS target
        SET
            ma5 = source.ma5,
            ma10 = source.ma10,
            ma20 = source.ma20,
            volume_ratio = source.volume_ratio
        FROM indicators AS source
        WHERE target.code = source.code
          AND target.trade_date = source.trade_date
        """,
        params,
    )


def _expected_trade_date() -> date:
    """返回当前应已完整入库的最新交易日。"""
    try:
        from src.core.trading_calendar import get_effective_trading_date

        resolved = get_effective_trading_date("cn")
        if isinstance(resolved, date):
            return resolved
    except Exception as exc:  # noqa: BLE001 - 日历失败时按工作日兜底
        logger.debug("交易日历不可用，按工作日推断目标日期: %s", exc)

    cursor = date.today()
    while cursor.weekday() >= 5:
        cursor -= timedelta(days=1)
    return cursor


def _latest_complete_trade_date(con) -> tuple[Optional[date], Optional[int], int]:
    """返回达到全市场覆盖阈值的最近交易日及覆盖率。"""
    rows = con.execute(
        """
        SELECT trade_date, COUNT(*) AS row_count
        FROM daily_bars
        GROUP BY trade_date
        ORDER BY trade_date DESC
        LIMIT 30
        """
    ).fetchall()
    if not rows:
        return None, None, 0
    max_coverage = max(int(row[1] or 0) for row in rows)
    coverage_floor = max(1, int(max_coverage * COMPLETE_COVERAGE_RATIO))
    for trade_date, row_count in rows:
        if int(row_count or 0) >= coverage_floor:
            return trade_date, int(row_count or 0), coverage_floor
    return None, None, coverage_floor


def warehouse_status() -> Dict[str, Any]:
    expected = _expected_trade_date()
    if not WAREHOUSE_PATH.is_file():
        return {
            "codes": 0,
            "bars": 0,
            "max_date": None,
            "latest_complete_date": None,
            "latest_complete_coverage": None,
            "coverage_floor": 0,
            "expected_trade_date": expected.isoformat(),
            "refresh_required": True,
            "lag_days": None,
        }

    import duckdb

    con = duckdb.connect(str(WAREHOUSE_PATH), read_only=True)
    try:
        row = con.execute("""
            SELECT COUNT(DISTINCT code), COUNT(*), MAX(trade_date)
            FROM daily_bars
        """).fetchone()
        latest_complete, coverage, coverage_floor = _latest_complete_trade_date(con)
        latest_complete_text = latest_complete.isoformat() if latest_complete else None
        refresh_required = latest_complete is None or latest_complete < expected
        return {
            "codes": row[0],
            "bars": row[1],
            "max_date": str(row[2]) if row[2] else None,
            "latest_complete_date": latest_complete_text,
            "latest_complete_coverage": coverage,
            "coverage_floor": coverage_floor,
            "expected_trade_date": expected.isoformat(),
            "refresh_required": refresh_required,
            "lag_days": (
                max(0, (expected - latest_complete).days) if latest_complete else None
            ),
        }
    finally:
        con.close()


def get_warehouse_freshness() -> Dict[str, Any]:
    """兼容运行时启动补跑探测的语义化入口。"""
    return warehouse_status()


def _write_refresh_status(**fields: Any) -> None:
    """原子写刷新状态文件（失败静默，绝不影响刷新主流程）。"""
    try:
        path = Path(REFRESH_STATUS_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"updated_at": datetime.now().isoformat(timespec="seconds"), **fields}
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001 - 状态留痕不得阻断刷新
        logger.debug("刷新状态留痕失败: %s", exc)


def warehouse_completion_check(status: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """刷新完成率自检：目标交易日覆盖率是否达到全市场阈值。

    2026-12-30 04:59 事故：增量刷新因 DuckDB 被占用中断，12-29 只入库 2198/5411 行
    （约 40.6%），而 CLI 仅记 warning 且退出码 0，缺口静默留到次日盘前。
    本检查把「未达标 / 文件占用中断」显式升级为 error 日志 + 状态文件标记。
    """
    st = status or warehouse_status()
    expected = st.get("expected_trade_date")
    latest_complete = st.get("latest_complete_date")
    coverage = int(st.get("latest_complete_coverage") or 0)
    floor = int(st.get("coverage_floor") or 0)
    pool_size = max(1, int(st.get("codes") or 0))
    coverage_pct = round(coverage / pool_size * 100.0, 1)
    ok = not bool(st.get("refresh_required")) and latest_complete is not None
    reason = (
        "目标交易日 %s 已达全市场覆盖线 %d/%d（%.1f%%）" % (expected, coverage, floor, coverage_pct)
        if ok else
        "最新完整交易日 %s 落后于目标 %s，覆盖 %d/%d（%.1f%%，覆盖线 %d）"
        % (latest_complete, expected, coverage, pool_size, coverage_pct, floor)
    )
    check = {
        "ok": ok,
        "level": "info" if ok else "error",
        "reason": reason,
        "expected_trade_date": expected,
        "latest_complete_date": latest_complete,
        "coverage": coverage,
        "coverage_floor": floor,
        "pool_size": pool_size,
        "coverage_pct": coverage_pct,
        "refresh_required": bool(st.get("refresh_required")),
    }
    if ok:
        logger.info("[WarehouseCheck] %s", reason)
    else:
        logger.error("[WarehouseCheck] 数据仓刷新未完成：%s；需独占 DuckDB 后续传", reason)
    return check


def _existing_progress(con) -> Dict[str, Dict[str, Any]]:
    rows = con.execute("""
        SELECT code, COUNT(*), MAX(trade_date)
        FROM daily_bars GROUP BY code
    """).fetchall()
    return {r[0]: {"bars": r[1], "max_date": r[2]} for r in rows}


def _guard_volume_amount(con, code: str, d: pd.DataFrame) -> pd.DataFrame:
    """写入前互校 volume / amount，拦住 ±100 倍量纲坏行（2026-10-10 新增）。

    不变量：均价 ``amount / volume`` 应接近 ``close``。单看该比值无法区分
    「amount 偏大」与「volume 偏小」，故用该股**库内近期成交量/额中位数**做量级参照。
    - 量级差约 100 倍 -> 就地修正并 WARNING（打印修正前后值，可审计）
    - 修正后仍不自洽 -> ERROR 并丢弃这些行（宁可不写，也不写坏数据）
    可用 ``WAREHOUSE_VOLUME_GUARD_ENABLED=false`` 关闭。

    事故背景：2026-10-09 排查发现 3.4 万行 volume/amount 存在 ±100 倍量纲错误
    （组 L 偏大 29,334 行、组 S 偏小 4,242 行），全部来自数据源且此前无任何校验。
    """
    if os.getenv("WAREHOUSE_VOLUME_GUARD_ENABLED", "true").strip().lower() in {
        "0", "false", "no", "off",
    }:
        return d
    if d is None or d.empty:
        return d

    vol = pd.to_numeric(d["volume"], errors="coerce").fillna(0.0)
    amt = pd.to_numeric(d["amount"], errors="coerce").fillna(0.0)
    close = pd.to_numeric(d["close"], errors="coerce")
    usable = (vol > 0) & (amt > 0) & (close > 0)
    if not bool(usable.any()):
        return d
    px_ratio = (amt / vol) / close
    bad_mask = usable & ((px_ratio < 0.5) | (px_ratio > 2))
    if not bool(bad_mask.any()):
        return d

    ref_vol = ref_amt = None
    try:
        row = con.execute(
            "SELECT median(volume), median(amount) FROM ("
            " SELECT volume, amount FROM daily_bars"
            " WHERE code = ? AND volume > 0 ORDER BY trade_date DESC LIMIT 20)",
            [code],
        ).fetchone()
        if row:
            ref_vol = float(row[0]) if row[0] else None
            ref_amt = float(row[1]) if row[1] else None
    except Exception:  # noqa: BLE001 - 参照取不到时退化为「丢弃不自洽行」
        logger.debug("[量纲互校] %s 取量级参照失败", code)

    vol_fixed = list(vol)
    amt_fixed = list(amt)
    positions = list(d.index)
    drop_vals = []
    for pos, idx in enumerate(positions):
        if not bool(bad_mask.iloc[pos]):
            continue
        v, a, c = float(vol.iloc[pos]), float(amt.iloc[pos]), float(close.iloc[pos])
        nv, na = v, a
        fixed = False
        # 主判据用「均价 = amount/volume ≈ close」不变量，枚举常见的 ±100 倍口径差：
        # 成交量「手→股」、成交额「万元→元」。旧实现要求「当日量 / 库内量中位数」落在
        # [0.005, 0.02] 才判「volume 偏小 100 倍」，放量日（当日量是平时的数倍）比值会跑出
        # 该区间，于是把合法行按「不自洽」丢弃 —— 2026-11-06 全市场补跑实测 002390 的
        # 10-30 / 11-02 / 11-03 三行就是这样丢的，补跑后仍有单日缺口。
        for cand_v, cand_a in ((v * 100, a), (v / 100, a), (v, a * 100), (v, a / 100)):
            if cand_v > 0 and cand_a > 0 and 0.5 <= (cand_a / cand_v) / c <= 2:
                nv, na, fixed = cand_v, cand_a, True
                break
        if fixed:
            vol_fixed[pos], amt_fixed[pos] = nv, na
            logger.warning(
                "[量纲互校] %s %s 修正 volume %.0f->%.0f, amount %.0f->%.0f"
                "（库内量中位=%s，额中位=%s）",
                code, d["trade_date"].iloc[pos], v, nv, a, na,
                ("%.0f" % ref_vol) if ref_vol else "无",
                ("%.0f" % ref_amt) if ref_amt else "无",
            )
        else:
            drop_vals.append(idx)

    if any(vol_fixed[i] != float(vol.iloc[i]) or amt_fixed[i] != float(amt.iloc[i]) for i in range(len(positions))):
        d = d.copy()
        d["volume"] = vol_fixed
        d["amount"] = amt_fixed
    if drop_vals:
        logger.error(
            "[量纲互校] %s 丢弃 %d 行无法自洽的数据（volume/amount 与 close 量级不符，来源需排查）",
            code, len(drop_vals),
        )
        d = d.drop(index=drop_vals)
    return d


def _upsert_batch(con, df: pd.DataFrame, code: str) -> int:
    if df is None or df.empty:
        return 0
    d = df.copy()
    d["code"] = code
    d["trade_date"] = pd.to_datetime(d["date"]).dt.date
    # 批内去重（2026-10-10 新增）：数据源可能对同一交易日重复返回（例如实时 bar 与收盘 bar
    # 同日期），而 DuckDB 的 ON CONFLICT 只判定「表内已有行」，**同一批次内的重复键不会
    # 互相消解**，会被原样插入，形成 (code, trade_date) 完全相同、字段一模一样的重复记录。
    # 实测 2026-10-10：300267/300265/002830/002629/300284/300303 共 138 行重复即由此产生，
    # 并进而把 volume_ratio 的 5 日窗口算歪（177 行偏差）。
    # 保留每个交易日的最后一条（通常是最接近收盘的版本）。
    _before = len(d)
    d = d.drop_duplicates(subset=["trade_date"], keep="last").reset_index(drop=True)
    if len(d) != _before:
        logger.warning(
            "[批内去重] %s 同批次出现 %d 行重复交易日期，已按日期保留最后一条（丢弃 %d 行）",
            code, _before - len(d), _before - len(d),
        )
    
    # ---------------------------------------------------------
    # 修复全量建仓的数据对齐问题 (QFQ Basis Shift Alignment)
    # 如果该股票曾发生过除权，新拉取的 250 天 qfq 价格会整体下移，
    # 导致数据库中比这 250 天更早的旧数据（按旧 qfq 存储）出现极大的断层假阴跌。
    # 这里通过比对重叠日期（本次拉取的最早一天）的价格，计算复权偏移率，
    # 并平滑调整数据库里更早的所有历史记录，保证时间序列的完美平滑。
    # ---------------------------------------------------------
    oldest_new_date = d["trade_date"].min()
    oldest_new_close = float(d[d["trade_date"] == oldest_new_date]["close"].iloc[0])
    
    try:
        if not re.fullmatch(r"(?:[0-9]{6}|[0-9]{6}\.(?:SH|SZ|BJ))", str(code)):
            raise ValueError("非法股票代码: %r" % (code,))
        db_row = con.execute(f"SELECT close FROM daily_bars WHERE code='{code}' AND trade_date='{oldest_new_date}'").fetchone()
        if db_row and db_row[0]:
            db_close = float(db_row[0])
            ratio = oldest_new_close / db_close
            # 容差 0.5%，超过则说明发生了除权复权基准变化
            if abs(ratio - 1.0) > 0.005:
                logger.warning(f"[{code}] 检测到除权基准偏移 (新={oldest_new_close:.2f}, 旧={db_close:.2f}, ratio={ratio:.4f})，正在平滑对齐更早的历史数据...")
                con.execute(f"""
                    UPDATE daily_bars 
                    SET open = open * {ratio},
                        high = high * {ratio},
                        low = low * {ratio},
                        close = close * {ratio}
                    WHERE code = '{code}' AND trade_date < '{oldest_new_date}'
                """)
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        logger.debug(f"[{code}] 复权偏移检查失败: {e}")

    for col in ("open", "high", "low", "close", "volume", "amount", "pct_chg", "turnover_rate"):
        if col not in d.columns:
            d[col] = np.nan
    # 写入前量纲互校：拦住数据源带来的 ±100 倍 volume/amount 坏行（必须在算指标之前）
    d = _guard_volume_amount(con, code, d)
    if d.empty:
        logger.warning("[量纲互校] %s 全部行被丢弃，跳过本次写入", code)
        return 0
    # 指标预计算（DuckDB 筛选依赖）
    close = pd.to_numeric(d["close"], errors="coerce")
    d["ma5"] = close.rolling(5).mean()
    d["ma10"] = close.rolling(10).mean()
    d["ma20"] = close.rolling(20).mean()
    vol = pd.to_numeric(d["volume"], errors="coerce").fillna(0.0)
    d["volume_ratio"] = vol / vol.shift(1).rolling(5).mean().replace(0, np.nan)
    d["pct_chg"] = pd.to_numeric(d.get("pct_chg"), errors="coerce")
    amount = pd.to_numeric(d.get("amount"), errors="coerce")
    typical_price = sum(
        pd.to_numeric(d[column], errors="coerce")
        for column in ("open", "high", "low", "close")
    ) / 4.0
    d["amount"] = amount.where(amount > 0, vol * typical_price.where(typical_price > 0))
    cols = ["code", "trade_date", "open", "high", "low", "close", "volume",
            "amount", "pct_chg", "turnover_rate", "ma5", "ma10", "ma20", "volume_ratio"]
    sub = d[cols].replace([np.inf, -np.inf], np.nan)
    con.execute("""
        INSERT INTO daily_bars (
            code, trade_date, open, high, low, close, volume, amount, pct_chg,
            turnover_rate, ma5, ma10, ma20, volume_ratio
        )
        SELECT
            code, trade_date, open, high, low, close, volume, amount, pct_chg,
            turnover_rate, ma5, ma10, ma20, volume_ratio
        FROM sub
        ON CONFLICT (code, trade_date) DO UPDATE SET
            open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
            volume=excluded.volume, amount=excluded.amount, pct_chg=excluded.pct_chg,
            turnover_rate=excluded.turnover_rate,
            ma5=excluded.ma5, ma10=excluded.ma10, ma20=excluded.ma20,
            volume_ratio=excluded.volume_ratio
    """)
    _recompute_indicators(con, code)
    return len(sub)


# ----------------------------------------------------------------------
# 换手率覆盖（Baostock 官方口径）
#
# 口径说明：daily_bars.turnover_rate 以 Baostock 官方 turn 字段（交易所口径，单位 %）为准。
# efinance/腾讯日线换手率存在口径偏差（茅台实测放大~3.5倍、最新日 bar 偶发 x100 毛刺），
# 因此统一用 Baostock 覆盖写入；Baostock 不可用（网络/熔断）时保留主源原始值（如有）
# 或留 NULL，绝不用偏差值覆盖。
# 真实 0 与缺失的区分：停牌日 volume=0 且 Baostock turn 给出 "0.000000"（真实值，可写 0）；
# turnover_rate IS NULL 才是缺失（待补），见 _missing_turnover_codes() 的停牌排除逻辑。
#
# 成本控制：Baostock 客户端非线程安全 → 全局串行（见 data_provider/baostock_fetcher.py 的
# 进程级会话复用 + 请求间隔节流）；本脚本再叠加「单次运行请求预算」与「黑名单熔断即停」，
# 避免对剩余几千只标的逐只重试把服务端限流进一步放大。
# ----------------------------------------------------------------------
_BAOSTOCK_RUN_LOCK = threading.Lock()
DEFAULT_BAOSTOCK_MAX_REQUESTS = 3000
# 登录失败/黑名单熔断属致命错误：应立即停止本次运行剩余请求
_BAOSTOCK_FATAL_MARKERS = ("登录", "熔断", "冷却", "黑名单")

_BAOSTOCK_RUN: Dict[str, Any] = {
    "budget": DEFAULT_BAOSTOCK_MAX_REQUESTS,
    "used": 0,
    "success": 0,
    "failed": 0,
    "skipped_budget": 0,
    "skipped_disabled": 0,
    "rows": 0,
    "stopped": False,
    "stop_reason": "",
    "warned_budget": False,
}


def _baostock_request_budget() -> int:
    """本次运行的请求预算；DSA_BAOSTOCK_MAX_REQUESTS 可覆盖，非法值回落默认 3000。"""
    raw = str(os.getenv("DSA_BAOSTOCK_MAX_REQUESTS", "") or "").strip()
    try:
        value = int(float(raw)) if raw else DEFAULT_BAOSTOCK_MAX_REQUESTS
    except (TypeError, ValueError):
        value = DEFAULT_BAOSTOCK_MAX_REQUESTS
    return max(0, value)


def _begin_baostock_run(budget: Optional[int] = None) -> None:
    """重置本次运行的 Baostock 计数器与请求预算。"""
    with _BAOSTOCK_RUN_LOCK:
        _BAOSTOCK_RUN.update(
            {
                "budget": max(0, int(budget)) if budget is not None else _baostock_request_budget(),
                "used": 0,
                "success": 0,
                "failed": 0,
                "skipped_budget": 0,
                "skipped_disabled": 0,
                "rows": 0,
                "stopped": False,
                "stop_reason": "",
                "warned_budget": False,
            }
        )


def _baostock_run_snapshot() -> Dict[str, Any]:
    """读取本次运行计数器快照。"""
    with _BAOSTOCK_RUN_LOCK:
        return dict(_BAOSTOCK_RUN)


def _mark_baostock_stopped(reason: str) -> None:
    """停止本次运行剩余的全部 Baostock 请求（预算用尽 / 熔断）。"""
    with _BAOSTOCK_RUN_LOCK:
        _BAOSTOCK_RUN["stopped"] = True
        _BAOSTOCK_RUN["stop_reason"] = reason


def _record_baostock_success() -> None:
    """记一次成功请求。"""
    with _BAOSTOCK_RUN_LOCK:
        _BAOSTOCK_RUN["success"] += 1


def _record_baostock_failure() -> None:
    """记一次失败请求。"""
    with _BAOSTOCK_RUN_LOCK:
        _BAOSTOCK_RUN["failed"] += 1


def _baostock_request_slot() -> bool:
    """申请一次 Baostock 请求配额；预算用尽/熔断冷却时返回 False 并停止本次运行。"""
    from data_provider import baostock_fetcher as bs_mod

    with _BAOSTOCK_RUN_LOCK:
        run = _BAOSTOCK_RUN
        if run["stopped"]:
            return False
        if not bs_mod.is_baostock_available():
            run["skipped_disabled"] += 1
            run["stopped"] = True
            run["stop_reason"] = bs_mod.baostock_disabled_reason() or "Baostock 不可用"
            logger.warning("Baostock 熔断/冷却中，停止本次运行剩余换手率覆盖: %s", run["stop_reason"])
            return False
        if run["used"] >= int(run["budget"]):
            run["skipped_budget"] += 1
            run["stopped"] = True
            run["stop_reason"] = f"请求预算用尽（{run['budget']}）"
            if not run["warned_budget"]:
                run["warned_budget"] = True
                logger.warning(
                    "Baostock 请求预算用尽（%d），停止本次运行剩余覆盖，剩余留待下次运行续跑",
                    run["budget"],
                )
            return False
        run["used"] += 1
        return True


def _is_fatal_baostock_error(exc: BaseException) -> bool:
    """登录失败/黑名单熔断属致命错误：应立即停止本次运行的全部 Baostock 请求。"""
    text = str(exc)
    return any(marker in text for marker in _BAOSTOCK_FATAL_MARKERS)


def _log_turnover_coverage(con) -> None:
    """打印换手率覆盖度指标（换手率覆盖结束后调用）。"""
    try:
        cov = turnover_coverage(con)
    except Exception as exc:  # noqa: BLE001 - 覆盖度统计失败不影响主流程
        logger.warning("换手率覆盖度统计失败: %s", exc)
        return
    worst = ", ".join(
        f"{item['trade_date']}({item['null_rows']}/{item['rows']})" for item in cov["worst_days"]
    ) or "无"
    logger.info(
        "换手率覆盖度: 总行数 %d / 缺失 %d（%.2f%%）/ 近%d交易日缺失 %d（%.2f%%）"
        "/ 缺失最多 TOP5 %s / 需补数 %s",
        cov["total_rows"],
        cov["null_rows"],
        cov["null_ratio"] * 100,
        cov["recent_days"],
        cov["recent_null_rows"],
        cov["recent_null_ratio"] * 100,
        worst,
        "是" if cov["needs_backfill"] else "否",
    )


def _log_baostock_summary(elapsed: float, con=None) -> None:
    """Baostock 换手率覆盖汇总日志（中文）。

    输出：请求数 / 成功 / 失败 / 跳过（预算或熔断）/ 覆盖行数 / 本次耗时，并附带覆盖度指标。
    """
    run = _baostock_run_snapshot()
    skipped = int(run["skipped_budget"]) + int(run["skipped_disabled"])
    logger.info(
        "Baostock 换手率覆盖汇总: 请求 %d / 成功 %d / 失败 %d / 跳过 %d（预算 %d + 熔断 %d）"
        "/ 覆盖 %d 行 / 耗时 %.0fs%s",
        run["used"],
        run["success"],
        run["failed"],
        skipped,
        run["skipped_budget"],
        run["skipped_disabled"],
        run["rows"],
        elapsed,
        f"；停止原因: {run['stop_reason']}" if run["stop_reason"] else "",
    )
    if con is None and int(run["used"]) == 0 and int(run["rows"]) == 0:
        return
    owns_con = con is None
    if owns_con:
        try:
            import duckdb

            con = duckdb.connect(str(WAREHOUSE_PATH), read_only=True)
        except Exception as exc:  # noqa: BLE001 - 无法只读打开数据仓时跳过覆盖度
            logger.warning("换手率覆盖度统计跳过（无法只读打开数据仓）: %s", exc)
            return
    try:
        _log_turnover_coverage(con)
    finally:
        if owns_con:
            con.close()


def _apply_baostock_socket_timeout() -> None:
    """给 Baostock 当前会话 socket 加 20s 超时，避免会话挂死后 recv 永久阻塞卡死回填。

    注意：socket 在 bs.login() 时由 SocketUtil.connect() 新建并挂在
    ``baostock.common.context.default_socket``（模块级 socketutil.default_socket 不存在）。
    """
    try:
        import socket
        import struct

        from baostock.common import context as _bs_ctx
        sock = getattr(_bs_ctx, "default_socket", None)
        if sock is not None:
            sock.settimeout(20)
            # 内核级收/发超时：Python settimeout 只作用于 select，服务端
            # 中途停发时 select 先就绪、随后的 recvfrom 仍可能无限阻塞；
            # macOS 要求 SO_RCVTIMEO/SO_SNDTIMEO 传 struct timeval
            tval = struct.pack("ll", 20, 0)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVTIMEO, tval)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, tval)
    except Exception:  # noqa: BLE001 - 超时设置失败不阻断
        pass


def _ensure_baostock() -> bool:
    """确保 Baostock 可用（复用进程级会话，仅登录一次并设置 socket 超时）。

    与旧实现的差别：不再每次查询后重置登录态重登；会话由
    data_provider.baostock_fetcher 托管，空闲超时/进程退出时才登出。
    """
    from data_provider import baostock_fetcher as bs_mod

    if not bs_mod.is_baostock_available():
        logger.warning("Baostock 熔断/冷却中，换手率覆盖跳过: %s", bs_mod.baostock_disabled_reason())
        return False
    try:
        with bs_mod.baostock_session():
            _apply_baostock_socket_timeout()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Baostock 登录失败，换手率覆盖跳过: %s", exc)
        return False


def _fetch_baostock_turnover(code: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
    """串行拉取单只股票日线换手率（Baostock turn 字段，%）。

    复用 data_provider.baostock_fetcher 的进程级会话：登录一次 + 全局锁串行 + 请求间隔
    节流，单次请求由 `_call_with_deadline` 兜底限时；并受本次运行请求预算与黑名单熔断约束。
    空的 turn 保留 NaN（不再 fillna(0.0)），由 `_overlay_turnover` 按「空值不写」处理。
    北交所（430/83x/87x/88x/920）Baostock 无覆盖，直接返回 None（见 `_backfill_turnover_fallback`）。
    """
    from data_provider import baostock_fetcher as bs_mod

    if _is_bse_code(code):
        # Baostock 不提供北交所行情。此前这里会用 "sh" if code.startswith("6") else "sz" 把
        # 920xxx 拼成假代码 sz.920xxx：既拿不到数据，又白耗请求预算、把「源不覆盖」记成
        # 「失败」，极端情况下黑名单熔断还会中止整轮覆盖。北交所改走运行时探测的备用源。
        return None
    if not _baostock_request_slot():
        return None
    prefix = "sh" if code.startswith("6") else "sz"
    try:
        with bs_mod.baostock_session() as bs:
            rs = bs.query_history_k_data_plus(
                f"{prefix}.{code}",
                "date,turn",
                start_date=start_date, end_date=end_date,
                frequency="d", adjustflag="3",
            )
            if rs.error_code != '0':
                kind = bs_mod.note_baostock_error(rs.error_code, rs.error_msg)
                if kind == "blacklist":
                    _mark_baostock_stopped(f"黑名单熔断（{rs.error_msg}）")
                    logger.warning("[%s] Baostock 命中黑名单，停止本次运行剩余换手率覆盖", code)
                elif kind == "session_lost":
                    logger.warning("[%s] baostock 会话掉线（%s），下一只自动重登", code, rs.error_msg)
                else:
                    logger.warning("[%s] baostock 换手率查询失败: %s", code, rs.error_msg)
                _record_baostock_failure()
                return None
            rows: List[List[str]] = []
            while rs.next():
                rows.append(rs.get_row_data())
    except ImportError as exc:
        _mark_baostock_stopped(f"baostock 模块不可用: {exc}")
        _record_baostock_failure()
        return None
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_baostock_error(exc):
            # 登录失败/黑名单熔断：立即停止本次运行剩余请求，不对剩余几千只逐只重试
            _mark_baostock_stopped(str(exc))
            logger.warning("Baostock 登录/熔断失败，停止本次运行剩余换手率覆盖: %s", exc)
        else:
            bs_mod.invalidate_baostock_session()
            logger.warning("[%s] baostock 换手率拉取异常: %s", code, exc)
        _record_baostock_failure()
        return None

    if not rows:
        _record_baostock_failure()
        return None
    tdf = pd.DataFrame(rows, columns=["date", "turn"])
    tdf["trade_date"] = pd.to_datetime(tdf["date"]).dt.date
    tdf["turnover_rate"] = pd.to_numeric(tdf["turn"], errors="coerce")
    tdf = tdf[["trade_date", "turnover_rate"]].dropna(subset=["turnover_rate"])
    if tdf.empty:
        _record_baostock_failure()
        return None
    _record_baostock_success()
    return tdf


# ---------------------------------------------------------------------------
# 换手率备用源：Baostock 不覆盖北交所（430/83x/87x/88x/920），需另一路公开行情补齐
# ---------------------------------------------------------------------------
# 候选源按序在运行时探测：取仓库最近有 Baostock 参照值的非北交所标的，用候选源拉同一
# 区间逐日比对，只有口径一致才采用 —— 源、参照标的、数值全部运行时决定，不写死。
TURNOVER_FALLBACK_CANDIDATES = ("sina", "tencent")
DEFAULT_TURNOVER_FALLBACK_INTERVAL = 0.35  # 备用源请求间隔秒数（防限流）
TURNOVER_SOURCE_TOLERANCE = 0.01  # 口径一致性相对误差上限
TURNOVER_PROBE_MIN_DAYS = 3  # 探测所需的最少可比对交易日


def _turnover_fallback_interval() -> float:
    """备用源请求间隔秒数（DSA_TURNOVER_FALLBACK_INTERVAL_SECONDS 可覆盖，0 为不限速）。"""
    raw = (os.getenv("DSA_TURNOVER_FALLBACK_INTERVAL_SECONDS") or "").strip()
    if not raw:
        return DEFAULT_TURNOVER_FALLBACK_INTERVAL
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_TURNOVER_FALLBACK_INTERVAL


def _turnover_symbol(code: str) -> str:
    """行情接口代码前缀：沪 sh / 深 sz / 北交所 bj。"""
    if code.startswith("6"):
        return f"sh{code}"
    if _is_bse_code(code):
        return f"bj{code}"
    return f"sz{code}"


def _fetch_turnover_sina(code: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
    """新浪日线换手率（akshare stock_zh_a_daily）。

    该接口的 turnover 是「成交量 / 流通股」的小数比率，×100 后与 Baostock turn（百分数）
    逐位一致（已用仓库中沪深既有值交叉校验）；口径仍由探测阶段复核后才采用。
    """
    import akshare as ak

    df = ak.stock_zh_a_daily(
        symbol=_turnover_symbol(code),
        start_date=start_date.replace("-", ""),
        end_date=end_date.replace("-", ""),
        adjust="",
    )
    if df is None or df.empty or "turnover" not in df.columns:
        return None
    out = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(df["date"]).dt.date,
            "turnover_rate": pd.to_numeric(df["turnover"], errors="coerce") * 100.0,
        }
    )
    return out.dropna(subset=["turnover_rate"])


def _fetch_turnover_tencent(code: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
    """腾讯日线换手率（akshare stock_zh_a_hist_tx），数值口径交由探测阶段校验。"""
    import akshare as ak

    df = ak.stock_zh_a_hist_tx(
        symbol=_turnover_symbol(code),
        start_date=start_date.replace("-", ""),
        end_date=end_date.replace("-", ""),
        adjust="",
    )
    if df is None or df.empty or "turnover" not in df.columns:
        return None
    out = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(df["date"]).dt.date,
            "turnover_rate": pd.to_numeric(df["turnover"], errors="coerce"),
        }
    )
    return out.dropna(subset=["turnover_rate"])


TURNOVER_FALLBACK_FETCHERS = {
    "sina": _fetch_turnover_sina,
    "tencent": _fetch_turnover_tencent,
}


def _probe_turnover_fallback(con) -> Optional[tuple]:
    """运行时探测可用的换手率备用源，返回 (源名, 取数函数)；全部不可用返回 None。"""
    row = con.execute(
        """
        SELECT code, MIN(trade_date), MAX(trade_date), COUNT(*)
        FROM daily_bars
        WHERE turnover_rate IS NOT NULL
          AND trade_date >= (SELECT MAX(trade_date) FROM daily_bars) - INTERVAL 30 DAY
          AND NOT (code LIKE '43%' OR code LIKE '83%' OR code LIKE '87%'
                   OR code LIKE '88%' OR code LIKE '92%')
        GROUP BY code
        HAVING COUNT(*) >= ?
        ORDER BY code
        LIMIT 1
        """,
        [TURNOVER_PROBE_MIN_DAYS],
    ).fetchone()
    if not row:
        logger.warning("换手率备用源探测跳过：仓库缺少可用的 Baostock 参照样本")
        return None
    ref_code, d0, d1 = str(row[0]), str(row[1]), str(row[2])
    ref = dict(
        con.execute(
            "SELECT trade_date, turnover_rate FROM daily_bars "
            "WHERE code = ? AND turnover_rate IS NOT NULL",
            [ref_code],
        ).fetchall()
    )
    for name in TURNOVER_FALLBACK_CANDIDATES:
        fetcher = TURNOVER_FALLBACK_FETCHERS.get(name)
        if fetcher is None:
            continue
        try:
            df = fetcher(ref_code, d0, d1)
        except Exception as exc:  # noqa: BLE001 - 单个候选不可用不影响其它候选
            logger.info("换手率备用源 %s 探测异常（忽略）: %s", name, exc)
            continue
        if df is None or df.empty:
            logger.info("换手率备用源 %s 探测无数据（忽略）", name)
            continue
        matched = total = 0
        for trade_date, value in zip(df["trade_date"], df["turnover_rate"], strict=False):
            base = ref.get(trade_date)
            if base is None:
                continue
            total += 1
            base_f = float(base)
            if base_f == 0:
                continue
            if abs(float(value) - base_f) / abs(base_f) <= TURNOVER_SOURCE_TOLERANCE:
                matched += 1
        if total >= TURNOVER_PROBE_MIN_DAYS and matched >= total * 0.8:
            logger.info(
                "换手率备用源 %s 探测通过（参照 %s：%d/%d 天口径一致）",
                name, ref_code, matched, total,
            )
            return name, fetcher
        logger.info(
            "换手率备用源 %s 口径不符（参照 %s：%d/%d 天一致），弃用", name, ref_code, matched, total
        )
    return None


def _backfill_turnover_fallback(
    con, targets: Dict[str, Dict[str, Any]], codes: List[str], limit: int = 0
) -> None:
    """用运行时探测到的备用源回补 Baostock 不覆盖的标的（北交所）。"""
    probe = _probe_turnover_fallback(con)
    if probe is None:
        logger.warning(
            "换手率备用源探测失败（候选 %s 均不可用或口径不符），%d 只北交所标的本次跳过",
            "/".join(TURNOVER_FALLBACK_CANDIDATES),
            len(codes),
        )
        return
    name, fetcher = probe
    todo = codes[:limit] if limit > 0 else codes
    interval = _turnover_fallback_interval()
    logger.info("备用源(%s)回填开始: 待补 %d 只", name, len(todo))
    ok = rows = 0
    t0 = time.time()
    for index, code in enumerate(todo, 1):
        item = targets[code]
        written = _overlay_turnover(
            con, code, item["start"], item["end"], fetcher=fetcher, track_baostock=False
        )
        if written > 0:
            ok += 1
            rows += written
        if interval:
            time.sleep(interval)
        if index % 100 == 0:
            logger.info(
                "备用源回填进度 %d/%d 成功 %d 累计覆盖 %d 行 耗时 %.0fs",
                index, len(todo), ok, rows, time.time() - t0,
            )
    logger.info(
        "备用源(%s)回填完成: 成功 %d / 待补 %d / 覆盖 %d 行，耗时 %.0fs",
        name, ok, len(todo), rows, time.time() - t0,
    )


def _overlay_turnover(
    con,
    code: str,
    start_date: str,
    end_date: str,
    fetcher=None,
    track_baostock: bool = True,
) -> int:
    """把换手率覆盖写入 daily_bars，返回写入行数。

    fetcher 缺省走 Baostock；track_baostock=False 时不计入 Baostock 运行汇总（备用源用）。
    只写有值的行（``t.turnover_rate IS NOT NULL``）：缺失的行跳过写库，
    保留主源原始值（如有）或 NULL —— 不把「缺失」伪造成 0（停牌等真实 0 由数据源给值）。
    """
    tdf = (fetcher or _fetch_baostock_turnover)(code, start_date, end_date)
    if tdf is None or tdf.empty:
        return 0
    con.register("_turn_tmp", tdf)
    try:
        # 必须消费结果集，否则部分 duckdb 版本会在 unregister 时抛
        # ResourceInUseException（结果仍挂在临时表上）。
        con.execute(
            "UPDATE daily_bars d SET turnover_rate = t.turnover_rate "
            "FROM _turn_tmp t "
            "WHERE d.code = ? AND d.trade_date = t.trade_date "
            "AND t.turnover_rate IS NOT NULL "
            "AND (d.turnover_rate IS NULL OR d.turnover_rate != t.turnover_rate)",
            [code],
        ).fetchall()
        # 写入行数 = 有值行数。不再单发 COUNT 查询：duckdb 2.x 的 fetchone()
        # 同样会留下未消费结果，卡住后面的 unregister。
        written = int(tdf["turnover_rate"].notna().sum())
        if track_baostock:
            with _BAOSTOCK_RUN_LOCK:
                _BAOSTOCK_RUN["rows"] += written
        return written
    except Exception as exc:  # noqa: BLE001
        logger.warning("[%s] 换手率覆盖写入失败: %s", code, exc)
        return 0
    finally:
        con.unregister("_turn_tmp")


def turnover_coverage(con, recent_days: int = 5) -> Dict[str, Any]:
    """换手率覆盖度指标（只读，可传只读连接）。

    返回字段：
    - total_rows / null_rows / null_ratio：全表行数、turnover_rate 为 NULL 的行数与占比
    - recent_days / recent_rows / recent_null_rows / recent_null_ratio：近 N 个交易日窗口
    - worst_days：缺失最多的前 5 个交易日 [{trade_date, rows, null_rows}]
    - needs_backfill：是否需要补数（近窗口仍有 NULL）
    """
    total_rows = int(con.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] or 0)
    null_rows = int(
        con.execute("SELECT COUNT(*) FROM daily_bars WHERE turnover_rate IS NULL").fetchone()[0] or 0
    )
    recent = con.execute(
        """
        SELECT trade_date, COUNT(*) AS rows,
               SUM(CASE WHEN turnover_rate IS NULL THEN 1 ELSE 0 END) AS null_rows
        FROM daily_bars
        WHERE trade_date IN (
            SELECT DISTINCT trade_date FROM daily_bars ORDER BY trade_date DESC LIMIT ?
        )
        GROUP BY trade_date
        ORDER BY trade_date
        """,
        [int(recent_days)],
    ).fetchall()
    worst = con.execute(
        """
        SELECT trade_date, COUNT(*) AS rows,
               SUM(CASE WHEN turnover_rate IS NULL THEN 1 ELSE 0 END) AS null_rows
        FROM daily_bars
        GROUP BY trade_date
        HAVING SUM(CASE WHEN turnover_rate IS NULL THEN 1 ELSE 0 END) > 0
        ORDER BY null_rows DESC, trade_date DESC
        LIMIT 5
        """
    ).fetchall()
    recent_rows = sum(int(row[1] or 0) for row in recent)
    recent_null = sum(int(row[2] or 0) for row in recent)
    return {
        "total_rows": total_rows,
        "null_rows": null_rows,
        "null_ratio": (null_rows / total_rows) if total_rows else 0.0,
        "recent_days": int(recent_days),
        "recent_rows": recent_rows,
        "recent_null_rows": recent_null,
        "recent_null_ratio": (recent_null / recent_rows) if recent_rows else 0.0,
        "worst_days": [
            {"trade_date": str(row[0]), "rows": int(row[1] or 0), "null_rows": int(row[2] or 0)}
            for row in worst
        ],
        "needs_backfill": recent_null > 0,
    }


def _fetch_daily_frame(
    code: str,
    days: int,
    end_date: Optional[str] = None,
    exclude_sources: Optional[set] = None,
) -> tuple[Optional[pd.DataFrame], Optional[str]]:
    """并发阶段只做网络取数，不打开 DuckDB 写连接。"""
    try:
        from data_provider.base import DataFetcherManager
        dm = DataFetcherManager()
        df, _source = dm.get_daily_data(
            code,
            days=days,
            end_date=end_date,
            require_end_date=bool(end_date),
            bulk_mode=True,
            exclude_sources=exclude_sources,
        )
        if df is None or df.empty:
            return None, "empty daily data"
        return df, None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def _write_daily_frame(con, code: str, df: pd.DataFrame) -> int:
    """在单写连接内落库并覆盖换手率。"""
    n = _upsert_batch(con, df, code)
    if n > 0 and "date" in df.columns:
        start = str(df["date"].min())[:10]
        end = str(df["date"].max())[:10]
        _overlay_turnover(con, code, start, end)
    return n


def _flush_daily_frames(
    frames: List[tuple[str, pd.DataFrame]],
) -> tuple[set[str], int, List[str]]:
    """批量落库，缩短 DuckDB 写锁持有时间。"""
    success_codes: set[str] = set()
    failed_codes: List[str] = []
    total_bars = 0
    if not frames:
        return success_codes, total_bars, failed_codes
    con = _duck_conn()
    try:
        for code, df in frames:
            try:
                n = _write_daily_frame(con, code, df)
            except Exception as exc:  # noqa: BLE001 - 单股写失败继续其他标的
                logger.warning("写入 %s 失败: %s", code, exc)
                n = 0
            if n > 0:
                success_codes.add(code)
                total_bars += n
            else:
                failed_codes.append(code)
    finally:
        con.close()
    return success_codes, total_bars, failed_codes


def fetch_one(code: str, days: int, end_date: Optional[str] = None) -> int:
    """拉取单只股票日K并入库，返回写入行数。"""
    df, error = _fetch_daily_frame(code, days, end_date)
    if error or df is None:
        logger.warning("拉取 %s 失败: %s", code, error or "empty daily data")
        return -1
    con = _duck_conn()
    try:
        return _write_daily_frame(con, code, df)
    finally:
        con.close()


def _missing_turnover_codes(con) -> set:
    """最新一根换手率缺失/为 0 且当日有成交的标的代码集。

    换手率 0 + 当日无量（volume=0/空）为停牌常态而非数据缺失，
    排除后可避免每次增量刷新强制重拉停牌股。
    """
    return {
        r[0] for r in con.execute(
            "SELECT code FROM daily_bars d WHERE trade_date = "
            "(SELECT MAX(trade_date) FROM daily_bars WHERE code = d.code) "
            "AND (turnover_rate IS NULL OR turnover_rate = 0) "
            "AND COALESCE(volume, 0) > 0"
        ).fetchall()
    }


def _missing_turnover_targets(con, since: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """待补换手率的标的：``turnover_rate IS NULL`` 的行（可用 ``--since`` 限定日期之后）。

    返回 code -> {start, end, missing_rows}，start/end 是缺失行的日期范围（不重拉整段历史）。
    """
    where = "turnover_rate IS NULL"
    params: List[Any] = []
    if since:
        where += " AND trade_date >= CAST(? AS DATE)"
        params.append(str(since))
    rows = con.execute(
        f"""
        SELECT code, MIN(trade_date), MAX(trade_date), COUNT(*)
        FROM daily_bars
        WHERE {where}
        GROUP BY code
        """,
        params,
    ).fetchall()
    return {
        r[0]: {"start": str(r[1]), "end": str(r[2]), "missing_rows": int(r[3] or 0)}
        for r in rows
    }


def _backfill_turnover_main(args) -> int:
    """全市场换手率回填：对缺失标的用 Baostock 官方口径覆盖（有界、可断点续传）。

    - ``--since YYYY-MM-DD``：只补该日期之后的缺失；
    - ``--budget N``：本次最多 N 次请求（未给/0 → DSA_BAOSTOCK_MAX_REQUESTS，默认 3000）；
    - ``--dry-run``：只统计待补标的与预计请求数，不发请求。
    断点续传：只选 ``turnover_rate IS NULL`` 的标的，已补好的天然跳过；黑名单熔断或预算
    用尽即停止本次运行剩余请求（记一条 warning，剩余留待下次运行续跑，不报错）。
    """
    since = str(getattr(args, "since", "") or "").strip()
    if since:
        try:
            date.fromisoformat(since)
        except ValueError:
            logger.error("--since 需要 YYYY-MM-DD 格式，收到: %s", since)
            return 2
    budget = int(getattr(args, "budget", 0) or 0)
    dry_run = bool(getattr(args, "dry_run", False))
    limit = int(getattr(args, "limit", 0) or 0)

    con = _duck_conn()
    t0 = time.time()
    try:
        targets = _missing_turnover_targets(con, since or None)
        if dry_run:
            bse = [code for code in targets if _is_bse_code(code)]
            shsz = [code for code in targets if not _is_bse_code(code)]
            bse_rows = sum(targets[code]["missing_rows"] for code in bse)
            shsz_rows = sum(targets[code]["missing_rows"] for code in shsz)
            logger.info(
                "[dry-run] 待补标的 %d 只 / 缺失行 %d 行 / 预计请求 %d 次（每只 1 次），未发起任何请求",
                len(shsz),
                shsz_rows,
                len(shsz),
            )
            if bse:
                logger.info(
                    "[dry-run] 北交所 %d 只 / %d 行 Baostock 不覆盖，改由运行时探测的备用源回补（候选 %s）",
                    len(bse),
                    bse_rows,
                    "/".join(TURNOVER_FALLBACK_CANDIDATES),
                )
            return 0
        if not targets:
            logger.info("换手率无需补数（缺失行 0 行%s）", f"，since={since}" if since else "")
            return 0

        pool = build_a_share_pool()
        pool_codes = {s["code"] for s in pool}
        in_pool = [code for code in sorted(targets) if code in pool_codes]
        skipped_pool = len(targets) - len(in_pool)
        # Baostock 不提供北交所行情，剔除以免每轮白跑无效请求（计入「源不覆盖」而非失败）
        bse_codes = [code for code in in_pool if _is_bse_code(code)]
        in_pool = [code for code in in_pool if not _is_bse_code(code)]
        if limit > 0:
            in_pool = in_pool[:limit]
        _begin_baostock_run(budget or None)
        logger.info(
            "换手率回填开始: 待补 %d 只（不在股票池跳过 %d 只，北交所待补 %d 只，请求预算 %d，since=%s）",
            len(in_pool),
            skipped_pool,
            len(bse_codes),
            _baostock_run_snapshot()["budget"],
            since or "-",
        )

        ok = updated = skipped = 0
        if not in_pool:
            logger.info("Baostock 侧无待补标的")
        elif not _ensure_baostock():
            logger.warning("Baostock 不可用，本次跳过 %d 只沪深标的（备用源不受影响）", len(in_pool))
        else:
            for index, code in enumerate(in_pool, 1):
                item = targets[code]
                written = _overlay_turnover(con, code, item["start"], item["end"])
                if written > 0:
                    ok += 1
                    updated += written
                run = _baostock_run_snapshot()
                if run["stopped"]:
                    skipped = len(in_pool) - index
                    logger.warning(
                        "Baostock 已停止（%s），本次跳过剩余 %d 只，留待下次运行续跑",
                        run["stop_reason"],
                        skipped,
                    )
                    break
                if index % 200 == 0:
                    logger.info(
                        "回填进度 %d/%d 成功 %d 累计覆盖 %d 行 耗时 %.0fs",
                        index,
                        len(in_pool),
                        ok,
                        updated,
                        time.time() - t0,
                    )
            logger.info(
                "换手率回填完成: 成功 %d / 待补 %d / 跳过 %d / 覆盖 %d 行，耗时 %.0fs",
                ok,
                len(in_pool),
                skipped,
                updated,
                time.time() - t0,
            )

        # Baostock 不覆盖的标的（北交所）：改用运行时探测通过的备用源
        if bse_codes:
            _backfill_turnover_fallback(con, targets, bse_codes, limit)

        _log_baostock_summary(time.time() - t0, con)
    finally:
        con.close()
    return 0


def _recent_internal_gap_codes(con, lookback: int = 3) -> set:
    """最近 lookback 个交易日内存在内部缺日的代码集合（C-02）。

    2026-12-30 补跑仅看 `max_date >= target_date`，12-30 补齐 5413 根后
    12-29 的 2198/5411 缺口被判「已达标跳过」，导致决策辅助仍因 12-28→12-30
    跳日降级。按交易日历而非覆盖率界定应有交易日（否则 40% 覆盖的 12-29 会被
    误排除），把缺日标的纳入重拉（幂等覆盖，停牌股也会重拉）。
    """
    from src.core.trading_calendar import is_market_open

    expected_days: List[date] = []
    cursor = _expected_trade_date()
    while len(expected_days) < lookback:
        try:
            open_day = is_market_open("cn", cursor)
        except Exception:  # noqa: BLE001 - 日历异常时按工作日兜底
            open_day = cursor.weekday() < 5
        if open_day:
            expected_days.append(cursor)
        cursor -= timedelta(days=1)
    if not expected_days:
        return set()
    placeholders = ",".join(["?"] * len(expected_days))
    rows = con.execute(
        "SELECT code, COUNT(DISTINCT trade_date) AS c FROM daily_bars"
        " WHERE trade_date IN (%s) GROUP BY code" % placeholders,
        expected_days,
    ).fetchall()
    return {str(r[0]) for r in rows if int(r[1] or 0) < len(expected_days)}


def _compute_todo(
    pool: List[Dict[str, str]],
    progress: Dict[str, Dict[str, Any]],
    missing_turn: set,
    target_date: Optional[date] = None,
    internal_gap_codes: Optional[set] = None,
) -> tuple:
    """按“足够样本 + 最新日期新鲜 + 无内部缺日 + 有换手率”规则筛选需拉取的标的。"""
    target_date = target_date or _expected_trade_date()
    gap_codes = internal_gap_codes or set()
    todo: List[Dict[str, str]] = []
    skipped = 0
    for stk in pool:
        p = progress.get(stk["code"])
        if p and p["bars"] >= MIN_BARS:
            last = p["max_date"]
            fresh = last is not None and last >= target_date
            if (fresh and stk["code"] not in missing_turn
                    and stk["code"] not in gap_codes):
                skipped += 1
                continue
        todo.append(stk)
    return todo, skipped


def _fetch_loop(
    todo: List[Dict[str, str]],
    days: int,
    workers: int,
    shard_gap: float,
    end_date: Optional[str] = None,
    exclude_sources: Optional[set] = None,
) -> Dict[str, Any]:
    """并发拉取并入库（含换手率覆盖），返回统计。"""
    ok = fail = total_bars = 0
    success_codes = set()
    failed_codes: List[str] = []
    t0 = time.time()
    if not todo:
        return {
            "ok": 0,
            "fail": 0,
            "bars": 0,
            "elapsed": 0.0,
            "success_codes": success_codes,
            "failed_codes": failed_codes,
        }
    fetched: List[tuple[str, pd.DataFrame]] = []
    total = len(todo)
    # 分批「先取数、后落库」：落库会打开 DuckDB 写连接，而 WarehouseFetcher 等数据源会在
    # 取数线程内打开同一文件的只读连接；两者并发时 DuckDB 报「different configuration」/
    # 「Unique file handle conflict」，整轮刷新会被打断（2026-11-24 实测：5400 只拉完但只
    # 写入 94 行）。分批还能限制同时驻留内存的 DataFrame 数量。
    for base in range(0, total, FETCH_WRITE_CHUNK):
        chunk_todo = todo[base : base + FETCH_WRITE_CHUNK]
        fetched.clear()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {}
            for stk in chunk_todo:
                if exclude_sources:
                    fut = ex.submit(_fetch_daily_frame, stk["code"], days, end_date,
                                    exclude_sources)
                else:
                    fut = ex.submit(_fetch_daily_frame, stk["code"], days, end_date)
                futures[fut] = stk
                time.sleep(shard_gap)
            for i, fut in enumerate(as_completed(futures), 1):
                stk = futures[fut]
                df, error = fut.result()
                code = stk["code"]
                if error or df is None:
                    logger.warning("拉取 %s 失败: %s", code, error or "empty daily data")
                    fail += 1
                    failed_codes.append(code)
                else:
                    fetched.append((code, df))
                if i % 100 == 0 or i == len(futures):
                    logger.info(
                        "取数进度 %d/%d 待落库 %d 失败 %d 耗时 %.0fs",
                        base + i,
                        total,
                        len(fetched),
                        fail,
                        time.time() - t0,
                    )
        for start in range(0, len(fetched), 100):
            batch = fetched[start : start + 100]
            written, bars, write_failed = _flush_daily_frames(batch)
            ok += len(written)
            success_codes.update(written)
            total_bars += bars
            fail += len(write_failed)
            failed_codes.extend(write_failed)
            logger.info(
                "落库进度 %d/%d 成功 %d 失败 %d 累计K线 %d 耗时 %.0fs",
                base + min(start + 100, len(fetched)),
                total,
                ok,
                fail,
                total_bars,
                time.time() - t0,
            )
    return {
        "ok": ok,
        "fail": fail,
        "bars": total_bars,
        "elapsed": time.time() - t0,
        "success_codes": success_codes,
        "failed_codes": failed_codes,
    }


#: 重试轮失败率超过该比例 → 收紧并发（防数据源 WAF / 限流）。
#: 2026-10-08 事故：workers=16 + 高频提交把腾讯/东财打成 501，六源全失败、整轮零行入库。
RETRY_THROTTLE_FAIL_RATIO = float(os.getenv("WAREHOUSE_RETRY_THROTTLE_RATIO", "0.25"))
#: 收紧后的下界/上界：workers 不低于 2；shard-gap 不超过 2s
RETRY_MIN_WORKERS = 2
RETRY_MAX_SHARD_GAP = 2.0
#: 分批「取数 → 落库」的批大小：限制内存驻留，并避免写连接与取数线程的只读连接并发
FETCH_WRITE_CHUNK = max(100, int(os.getenv("WAREHOUSE_FETCH_WRITE_CHUNK", "500") or 500))


def _next_retry_budget(
    workers: int,
    shard_gap: float,
    attempted: int,
    failed: int,
) -> tuple[int, float]:
    """按上一轮失败率决定下一轮并发与提交间隔（只收紧、不放大）。

    失败率超过阈值时：并发减半（下限 ``RETRY_MIN_WORKERS``）、提交间隔翻倍（上限 2s）。
    失败率正常时保持原参数，避免把偶发 1-2 只失败误判成限流。
    """
    if attempted <= 0:
        return int(workers), float(shard_gap)
    if failed / attempted <= RETRY_THROTTLE_FAIL_RATIO:
        return int(workers), float(shard_gap)
    return (
        max(RETRY_MIN_WORKERS, int(workers) // 2),
        min(RETRY_MAX_SHARD_GAP, max(float(shard_gap), 0.2) * 2),
    )


def _fetch_with_retries(
    todo: List[Dict[str, str]],
    days: int,
    workers: int,
    shard_gap: float,
    *,
    retry_attempts: int,
    retry_base_delay: float,
    end_date: Optional[str] = None,
    exclude_sources: Optional[set] = None,
) -> Dict[str, Any]:
    """执行首轮拉取，并仅对失败股票做有界指数退避重试。

    失败率过高（>``RETRY_THROTTLE_FAIL_RATIO``）时，下一轮**自动收紧**并发与提交节奏：
    workers 减半（下限 2）、shard-gap 翻倍（上限 2s）。这是数据源 WAF/限流的保险丝——
    宁可多花几分钟，也不要把整轮打成六源全失败、零行入库（2026-10-08 事故）。
    """
    pending = list(todo)
    success_codes = set()
    total_bars = 0
    elapsed = 0.0
    rounds = 0
    first_round_ok = 0
    max_attempts = max(1, int(retry_attempts) + 1)
    for round_index in range(max_attempts):
        attempted = len(pending)
        round_started = time.time()
        if exclude_sources:
            stats = _fetch_loop(pending, days, workers, shard_gap, end_date, exclude_sources)
        else:
            stats = _fetch_loop(pending, days, workers, shard_gap, end_date)
        rounds += 1
        if round_index == 0:
            first_round_ok = int(stats["ok"])
        success_codes.update(stats["success_codes"])
        total_bars += int(stats["bars"])
        elapsed += float(stats["elapsed"])
        failed = set(stats["failed_codes"])
        pending = [stk for stk in todo if stk["code"] in failed]
        logger.info(
            "[增量] 第 %d 轮：尝试 %d / 失败 %d / 耗时 %.0fs（workers=%d, gap=%.2fs）",
            round_index + 1,
            attempted,
            len(failed),
            time.time() - round_started,
            workers,
            shard_gap,
        )
        if not pending or round_index >= max_attempts - 1:
            break
        next_workers, next_gap = _next_retry_budget(workers, shard_gap, attempted, len(failed))
        if (next_workers, next_gap) != (workers, shard_gap):
            logger.warning(
                "[增量] 失败率 %d/%d 超过 %.0f%%，收紧并发：workers %d→%d，shard-gap %.2fs→%.2fs",
                len(failed),
                attempted,
                RETRY_THROTTLE_FAIL_RATIO * 100,
                workers,
                next_workers,
                shard_gap,
                next_gap,
            )
            workers, shard_gap = next_workers, next_gap
        delay = max(0.0, float(retry_base_delay)) * (2 ** round_index)
        logger.info(
            "[增量] 第 %d 轮失败 %d 只，%.1fs 后重试",
            round_index + 1,
            len(pending),
            delay,
        )
        if delay:
            time.sleep(delay)

    final_failed = [stk["code"] for stk in todo if stk["code"] not in success_codes]
    return {
        "ok": len(success_codes),
        "fail": len(final_failed),
        "bars": total_bars,
        "elapsed": elapsed,
        "rounds": rounds,
        "retry_ok": max(0, len(success_codes) - first_round_ok),
        "failed_codes": final_failed,
    }


def _merge_fetch_stats(parts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """合并多批次 _fetch_with_retries 统计（零 K 线新标的 + 存量标的双窗口）。"""
    merged: Dict[str, Any] = {
        "ok": 0,
        "fail": 0,
        "bars": 0,
        "elapsed": 0.0,
        "rounds": 0,
        "retry_ok": 0,
        "success_codes": set(),
        "failed_codes": [],
    }
    for part in parts:
        merged["ok"] += int(part.get("ok") or 0)
        merged["fail"] += int(part.get("fail") or 0)
        merged["bars"] += int(part.get("bars") or 0)
        merged["elapsed"] += float(part.get("elapsed") or 0.0)
        merged["rounds"] += int(part.get("rounds") or 0)
        merged["retry_ok"] += int(part.get("retry_ok") or 0)
        merged["success_codes"].update(part.get("success_codes") or set())
        merged["failed_codes"].extend(part.get("failed_codes") or [])
    return merged


def _sync_listing_calendar() -> None:
    """增量刷新后同步真实上市日 / 仓库交易日日历（涨跌停豁免口径的锚点）。

    复用 src.services.market_stats_alignment.sync_listing_dates（其内部复用
    new_stock_service 的交易所全量名录，不新增网络接口）；同步失败只 warning，
    不影响日线刷新结果。幂等，可重复执行。
    """
    try:
        from src.services.market_stats_alignment import sync_listing_dates

        result = sync_listing_dates(WAREHOUSE_PATH)
        logger.info(
            "[增量] 上市日/交易日日历已同步: 日历 %d 个交易日 / 上市日 %d 条（新增/更新 %d 条）",
            result["calendar_days"],
            result["listing_rows"],
            result["changed"],
        )
    except Exception as exc:  # noqa: BLE001 - 同步失败不影响日线刷新
        logger.warning("[增量] 上市日/交易日日历同步失败: %s", exc)


def _run_incremental_refresh_impl(
    days: int = INCREMENTAL_DAYS,
    workers: int = 8,
    shard_gap: float = 0.02,
    *,
    retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    limit: int = 0,
) -> Dict[str, Any]:
    """盘后增量刷新实现：只拉过期标的短窗口，并对失败股票分批重试。"""
    pool = build_a_share_pool()
    if limit > 0:
        pool = pool[:limit]
    con = _duck_conn()
    progress = _existing_progress(con)
    missing_turn = _missing_turnover_codes(con)
    internal_gaps = _recent_internal_gap_codes(con)
    con.close()
    target_date = _expected_trade_date()
    refresh_days = days
    if not progress:
        refresh_days = max(days, 250)
        logger.warning("数据仓为空，启动补跑自动升级为 %d 日历史建仓", refresh_days)
    if internal_gaps:
        logger.info("[增量] 检测到 %d 只标的近 3 个完整交易日存在内部缺口，纳入重拉", len(internal_gaps))
    todo, skipped = _compute_todo(pool, progress, missing_turn, target_date, internal_gaps)
    # 仓库里零 K 线记录的新标的（新纳入股票池的新股）必须用大窗口回补，
    # 否则短窗口只拉到最近 15 天、丢掉上市初期 K 线，会被误判成与交易所名录冲突。
    new_todo = [stk for stk in todo if stk["code"] not in progress]
    existing_todo = [stk for stk in todo if stk["code"] in progress]
    # 补历史缺口的标的必须绕开 WarehouseFetcher（否则从仓库读回同样的缺口，恒不自愈）
    gap_todo = [stk for stk in existing_todo if stk["code"] in internal_gaps]
    normal_todo = [stk for stk in existing_todo if stk["code"] not in internal_gaps]
    new_days = max(days, 250) if new_todo else refresh_days
    logger.info(
        "[增量] 目标交易日 %s，需拉取 %d 只（零K线新标的 %d 只按 %d 天窗口，"
        "内部缺口 %d 只走联网源，常规存量 %d 只按 %d 天窗口；workers=%d，重试 %d 次），已达标跳过 %d 只",
        target_date,
        len(todo),
        len(new_todo),
        new_days,
        len(gap_todo),
        len(normal_todo),
        refresh_days,
        workers,
        max(0, int(retry_attempts)),
        skipped,
    )

    _begin_baostock_run()
    stats_parts: List[Dict[str, Any]] = []
    for batch, batch_days, exclude in (
        (new_todo, new_days, None),
        (gap_todo, refresh_days, {"WarehouseFetcher"}),
        (normal_todo, refresh_days, None),
    ):
        if not batch:
            continue
        stats_parts.append(
            _fetch_with_retries(
                batch,
                batch_days,
                workers,
                shard_gap,
                retry_attempts=retry_attempts,
                retry_base_delay=retry_base_delay,
                end_date=target_date.isoformat(),
                exclude_sources=exclude,
            )
        )
    stats = _merge_fetch_stats(stats_parts)
    _log_baostock_summary(float(stats["elapsed"]))

    # 换手率随日线一起刷新（腾讯批量口径，替代已被服务端拉黑的 Baostock）。
    # 只补最近 TURNOVER_INCREMENTAL_LOOKBACK_DAYS 天以控制单轮请求量（每 60 只 1 次请求）；
    # 更早的历史缺口交给 `--backfill-turnover` 单独跑。失败不影响日线结果。
    try:
        _since = (target_date - timedelta(days=TURNOVER_INCREMENTAL_LOOKBACK_DAYS)).isoformat()
        _run_turnover_tencent_backfill(since=_since)
    except Exception as exc:  # noqa: BLE001
        logger.warning("腾讯换手率增量回填失败（不影响日线结果）: %s", exc)

    st = warehouse_status()
    logger.info(
        "[增量] 完成: 成功 %d / 失败 %d / 重试成功 %d / 轮次 %d，累计K线 %d，耗时 %.0fs；"
        "数据仓 %s 只 / %s 根 / 最新完整交易日 %s",
        stats["ok"],
        stats["fail"],
        stats["retry_ok"],
        stats["rounds"],
        stats["bars"],
        stats["elapsed"],
        st["codes"],
        st["bars"],
        st["latest_complete_date"],
    )
    _sync_listing_calendar()
    return {
        **stats,
        "skipped": skipped,
        "target_date": target_date.isoformat(),
        "days": refresh_days,
        "warehouse": st,
    }


def run_incremental_refresh(
    days: int = INCREMENTAL_DAYS,
    workers: int = 8,
    shard_gap: float = 0.02,
    *,
    retry_attempts: int = DEFAULT_RETRY_ATTEMPTS,
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    limit: int = 0,
) -> Dict[str, Any]:
    """增量刷新公开入口：包裹完成率自检与异常留痕（不破坏断点续传语义）。"""
    _write_refresh_status(status="running", started_at=datetime.now().isoformat(timespec="seconds"))
    try:
        result = _run_incremental_refresh_impl(
            days=days, workers=workers, shard_gap=shard_gap,
            retry_attempts=retry_attempts, retry_base_delay=retry_base_delay,
            limit=limit,
        )
    except Exception as exc:  # noqa: BLE001 - 先把失败原因留痕，再原样抛出
        _write_refresh_status(
            status="failed",
            finished_at=datetime.now().isoformat(timespec="seconds"),
            error="%s: %s" % (type(exc).__name__, str(exc)[:300]),
        )
        logger.error("[WarehouseCheck] 增量刷新异常中断（常见原因：DuckDB 被其他进程占用）: %s", exc)
        raise
    check = warehouse_completion_check(result.get("warehouse"))
    _write_refresh_status(
        status="ok" if check["ok"] else "incomplete",
        finished_at=datetime.now().isoformat(timespec="seconds"),
        target_date=result.get("target_date"),
        ok=result.get("ok"),
        fail=result.get("fail"),
        retry_ok=result.get("retry_ok"),
        coverage_check=check,
    )
    return {**result, "completion_check": check}


# ---------------------------------------------------------------------------
# 换手率主源（腾讯实时行情 · 批量 · 流通股本口径）
# ---------------------------------------------------------------------------
# 2026-10-09：Baostock 把本机 IP 拉黑（error_code=10001011 黑名单用户），换手率主源失效
# （实测近 5 交易日仅 ~10% 有值）。改接腾讯行情接口：
#   * ``qt.gtimg.cn/q=`` 支持逗号批量（实测一次上百只），请求数比逐只源少两个数量级；
#   * 字段 3=最新价、38=换手率(%)、44=流通市值(亿) -> 流通股本 = 44*1e8/3；
#   * 用「日成交量 / 流通股本」反推逐日换手率，已用仓库既有 Baostock 值交叉校验：
#     000932 / 000938 / 600062 等 6 个样本**逐位吻合到小数点后 4 位**，口径一致。
# 说明：反推用的是「当前」流通股本，若缺失日之后发生增发/解禁会有微小偏差，因此
# 只回补 turnover_rate IS NULL 的行、绝不覆盖已有值；最新交易日则直接用字段 38（最准）。
TENCENT_QUOTE_ENDPOINT = "http://qt.gtimg.cn/q="
TENCENT_TURNOVER_BATCH = 60
# 增量刷新时向前回补的换手率天数（覆盖节假日与偶发缺口，同时限制单轮请求量）
TURNOVER_INCREMENTAL_LOOKBACK_DAYS = 30


def _to_float(value: object, default: float = 0.0) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _fetch_tencent_circ_shares(codes: List[str]) -> tuple:
    """批量取 (流通股本{code:股}, 最新换手率{code:%})。失败批次跳过，不中断整轮。"""
    import urllib.request

    circ: Dict[str, float] = {}
    latest: Dict[str, float] = {}
    interval = _turnover_fallback_interval()
    for start in range(0, len(codes), TENCENT_TURNOVER_BATCH):
        batch = [str(c) for c in codes[start : start + TENCENT_TURNOVER_BATCH]]
        url = TENCENT_QUOTE_ENDPOINT + ",".join(_turnover_symbol(c) for c in batch)
        try:
            raw = urllib.request.urlopen(url, timeout=10).read().decode("gbk", "replace")
        except Exception as exc:  # noqa: BLE001 - 单批次失败不影响其余批次
            logger.warning("腾讯换手率批量取数失败（%d 只，跳过该批）: %s", len(batch), exc)
            continue
        for line in raw.split(";"):
            line = line.strip()
            if not line.startswith("v_") or '"' not in line:
                continue
            fields = line.split('"')[1].split("~")
            if len(fields) < 4:
                continue
            code = str(fields[2]).strip()
            if not code:
                continue
            price = _to_float(fields[3])
            circ_mv_yi = _to_float(fields[44]) if len(fields) > 44 else 0.0
            if price > 0 and circ_mv_yi > 0:
                circ[code] = circ_mv_yi * 1e8 / price
            if len(fields) > 38:
                tr = _to_float(fields[38])
                if tr > 0:
                    latest[code] = tr
        if interval > 0:
            time.sleep(interval)
    return circ, latest


def _run_turnover_tencent_backfill(since: str = "", limit: int = 0, dry_run: bool = False) -> int:
    """供增量刷新内部调用：不依赖 argparse.Namespace 的薄封装。"""
    from types import SimpleNamespace

    return _backfill_turnover_tencent_main(
        SimpleNamespace(since=since, limit=limit, dry_run=dry_run)
    )


def _backfill_turnover_tencent_main(args) -> int:

    """腾讯口径换手率回填：批量取流通股本后，按「成交量/流通股本」逐日回补缺失行。

    - ``--since``：只补该日期之后的缺失；``--limit``：只处理前 N 只（测试用）；
    - ``--dry-run``：只统计待补标的与行数，不发请求。
    断点续传：只选 ``turnover_rate IS NULL`` 的行，已补好的天然跳过。
    """
    since = str(getattr(args, "since", "") or "").strip()
    if since:
        try:
            date.fromisoformat(since)
        except ValueError:
            logger.error("--since 需要 YYYY-MM-DD 格式，收到: %s", since)
            return 2
    limit = int(getattr(args, "limit", 0) or 0)
    dry_run = bool(getattr(args, "dry_run", False))

    con = _duck_conn()
    t0 = time.time()
    try:
        targets = _missing_turnover_targets(con, since or None)
        codes = sorted(targets)
        if limit > 0:
            codes = codes[:limit]
        missing_rows = sum(int(targets[c].get("missing_rows", 0)) for c in codes) if codes else 0

        if dry_run:
            logger.info(
                "[dry-run] 腾讯口径待补 %d 只 / 缺失 %d 行 / 预计请求 %d 次（每批 %d 只），未发起任何请求",
                len(codes),
                missing_rows,
                (len(codes) + TENCENT_TURNOVER_BATCH - 1) // TENCENT_TURNOVER_BATCH if codes else 0,
                TENCENT_TURNOVER_BATCH,
            )
            return 0
        if not codes:
            logger.info("换手率无需补数（缺失行 0 行%s）", f"，since={since}" if since else "")
            return 0

        circ, latest = _fetch_tencent_circ_shares(codes)
        logger.info(
            "腾讯换手率：取到流通股本 %d 只 / 最新换手率 %d 只（分 %d 批）",
            len(circ),
            len(latest),
            (len(codes) + TENCENT_TURNOVER_BATCH - 1) // TENCENT_TURNOVER_BATCH,
        )

        updates: List[tuple] = []
        no_ref = 0
        for code in codes:
            base = circ.get(code)
            if not base:
                no_ref += 1
                continue
            sql = (
                "SELECT trade_date, volume FROM daily_bars "
                "WHERE code = ? AND turnover_rate IS NULL AND volume > 0"
            )
            params: List[object] = [code]
            if since:
                sql += " AND trade_date >= ?"
                params.append(since)
            fetched = con.execute(sql, params).fetchall()
            if not fetched:
                continue
            max_date = max((r[0] for r in fetched), default=None)
            tr_latest = latest.get(code)
            for trade_date, volume in fetched:
                if tr_latest and trade_date == max_date:
                    value = float(tr_latest)  # 最新交易日：直接用交易所口径字段
                else:
                    value = float(volume or 0.0) / base * 100.0
                updates.append((value, code, trade_date))

        if not updates:
            logger.info(
                "换手率无需补数（取到行情 %d 只，无缺失行可写%s）",
                len(circ),
                f"，{no_ref} 只未取到流通股本" if no_ref else "",
            )
            return 0

        con.execute("CREATE OR REPLACE TEMP TABLE _turnover_updates (turnover_rate DOUBLE, code VARCHAR, trade_date DATE)")
        con.executemany("INSERT INTO _turnover_updates VALUES (?, ?, ?)", updates)
        con.execute(
            "UPDATE daily_bars AS d SET turnover_rate = u.turnover_rate "
            "FROM _turnover_updates AS u "
            "WHERE d.code = u.code AND d.trade_date = u.trade_date"
        )
        con.execute("DROP TABLE _turnover_updates")
        logger.info(
            "腾讯换手率回填完成：写入 %d 行 / 覆盖 %d 只，耗时 %.0fs%s",
            len(updates),
            len({u[1] for u in updates}),
            time.time() - t0,
            f"（{no_ref} 只未取到流通股本）" if no_ref else "",
        )
        _log_turnover_coverage(con)
        return 0
    finally:
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="全市场日K数据仓构建")
    parser.add_argument("--days", type=int, default=250, help="每只股票拉取自然日窗口（默认250）")
    parser.add_argument("--limit", type=int, default=0, help="仅处理前 N 只（测试用，0=全量）")
    parser.add_argument("--workers", type=int, default=8, help="并发线程数（默认8，注意数据源限流）")
    parser.add_argument("--shard-gap", type=float, default=0.02, help="每只任务提交间隔秒（防限流）")
    parser.add_argument("--reset", action="store_true", help="清空 daily_bars 重建")
    parser.add_argument("--status", action="store_true", help="仅查看进度")
    parser.add_argument("--backfill-turnover", action="store_true",
                        help="全市场换手率回填（Baostock 官方口径覆盖，不重拉日K）")
    parser.add_argument("--since", type=str, default="",
                        help="换手率回填起始日期 YYYY-MM-DD（只补该日之后的缺失）")
    parser.add_argument("--budget", type=int, default=0,
                        help="本次最多 Baostock 请求数（0=DSA_BAOSTOCK_MAX_REQUESTS，默认3000）")
    parser.add_argument("--turnover-source", choices=["tencent", "baostock"], default="tencent",
                        help="换手率回填数据源（默认 tencent；Baostock 已被服务端拉黑，仅作回滚保留）")
    parser.add_argument("--dry-run", action="store_true",
                        help="换手率回填只统计待补标的与预计请求数，不发请求")
    parser.add_argument("--incremental", action="store_true",
                        help="盘后增量刷新：仅拉取过期标的短窗口K线 + 换手率覆盖")
    parser.add_argument("--refresh-pool", action="store_true",
                        help="强制重建股票池（指数基线 ∪ 交易所名录，含北交所）后退出")
    parser.add_argument("--retry-attempts", type=int, default=DEFAULT_RETRY_ATTEMPTS,
                        help="失败股票重试轮数（默认2）")
    parser.add_argument("--retry-delay", type=float, default=DEFAULT_RETRY_BASE_DELAY,
                        help="重试基础退避秒数（默认2，指数递增）")
    args = parser.parse_args()

    if args.status:
        st = warehouse_status()
        logger.info(
            "数据仓进度: 标的 %s / K线 %s / 最新交易日 %s / 最新完整交易日 %s / 目标 %s / 需刷新 %s",
            st["codes"],
            st["bars"],
            st["max_date"],
            st["latest_complete_date"],
            st["expected_trade_date"],
            st["refresh_required"],
        )
        return 0

    if args.backfill_turnover:
        # 默认走腾讯批量口径；Baostock 已被服务端拉黑（10001011），保留仅为可回滚
        if str(getattr(args, "turnover_source", "tencent")) == "baostock":
            return _backfill_turnover_main(args)
        return _backfill_turnover_tencent_main(args)

    if args.refresh_pool:
        pool = build_a_share_pool(force=True)
        logger.info("股票池已刷新: %d 只", len(pool))
        return 0

    if args.incremental:
        logger.info("增量刷新模式：每只拉取最近 %d 个自然日（更新最新K线 + 换手率）", INCREMENTAL_DAYS)
        result = run_incremental_refresh(
            days=INCREMENTAL_DAYS,
            workers=args.workers,
            shard_gap=args.shard_gap,
            retry_attempts=args.retry_attempts,
            retry_base_delay=args.retry_delay,
            limit=args.limit,
        )
        # 退出码语义修正（2026-10-09）：本模式是「幂等 + 断点续传」，timer 每天跑
        # 15:35 / 18:30 两轮，而 15:35 那轮 EOD 往往尚未发布；只要本轮确实取到了数据，
        # 就不该判失败 —— 否则 systemctl 长期红着，真故障反而被淹没。
        # 实测 2026-10-09：成功 3397 只 / 失败 1986 只（数据源全熔断所致），数据仓已刷到
        # 最新完整交易日，却仍被判 FAILED；而 10-09 当天的 3397/5383 少于 80% 覆盖线
        # 4300，所以 refresh_required 会长期为真。
        # 故只在「本轮颗粒无收 且 仓库仍未达标」时判失败，即 2026-10-08「0 行入库」
        # 那类事故特征；其余情况返回 0，余下由下一轮 timer 续传。
        st = result.get("warehouse") or {}
        # 「颗粒无收」只有在**确实有待办**时才是故障信号：todo=0（全部已达标）属正常空跑，
        # 此时 ok=0 但不该判失败（实测 2026-10-09 --limit 20 全部已达标即误报 FAILED）。
        attempted = int(result.get("ok") or 0) + int(result.get("fail") or 0)
        if st.get("refresh_required") and attempted > 0 and not result.get("ok"):
            logger.error(
                "本轮有待办 %d 只但颗粒无收，且数据仓未达标（最新完整交易日=%s / 期望=%s），判定为失败",
                attempted,
                st.get("latest_complete_date"),
                st.get("expected_trade_date"),
            )
            return 1
        if st.get("refresh_required"):
            check = result.get("completion_check") or warehouse_completion_check(st)
            logger.error(
                "数据仓尚未达标（最新完整交易日=%s / 期望=%s / 覆盖率=%.1f%%），本轮已产出 %s 只，"
                "余下由下一轮 timer 续传；详见 %s",
                st.get("latest_complete_date"),
                st.get("expected_trade_date"),
                float(check.get("coverage_pct") or 0.0),
                result.get("ok"),
                REFRESH_STATUS_PATH,
            )
        return 0

    pool = build_a_share_pool()
    if args.limit > 0:
        pool = pool[: args.limit]
    logger.info("待处理标的: %d 只（days=%d, workers=%d）", len(pool), args.days, args.workers)

    con = _duck_conn()
    if args.reset:
        con.execute("DELETE FROM daily_bars")
        logger.info("已清空 daily_bars")
    progress = _existing_progress(con)
    # 老库回填：最新一根换手率缺失且有成交的标的视为未达标，本次强制重拉补齐（停牌股除外）
    missing_turn = _missing_turnover_codes(con)
    internal_gaps = _recent_internal_gap_codes(con)
    con.close()
    if missing_turn:
        logger.info("检测到 %d 只标的缺换手率（老库回填），本次将强制刷新", len(missing_turn))
    if internal_gaps:
        logger.info("检测到 %d 只标的近 3 个完整交易日存在内部缺口，本次将重拉", len(internal_gaps))

    todo, skipped = _compute_todo(pool, progress, missing_turn,
                                  internal_gap_codes=internal_gaps)
    logger.info("需拉取 %d 只，已达标跳过 %d 只", len(todo), skipped)

    _begin_baostock_run()
    stats = _fetch_with_retries(
        todo,
        args.days,
        args.workers,
        args.shard_gap,
        retry_attempts=args.retry_attempts,
        retry_base_delay=args.retry_delay,
        end_date=_expected_trade_date().isoformat(),
    )
    ok, fail, total_bars = stats["ok"], stats["fail"], stats["bars"]

    st = warehouse_status()
    logger.info("完成: 成功 %d / 失败 %d / 跳过 %d，累计新增K线 %d，耗时 %.0fs",
                ok, fail, skipped, total_bars, stats["elapsed"])
    logger.info("数据仓现状: 标的 %s / K线 %s / 最新交易日 %s", st["codes"], st["bars"], st["max_date"])
    _log_baostock_summary(float(stats["elapsed"]))
    if fail:
        logger.warning("有 %d 只失败，重跑本脚本会自动续传（成功部分断点跳过）", fail)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
