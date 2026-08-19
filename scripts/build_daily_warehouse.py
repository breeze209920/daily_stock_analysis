#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全市场日K数据仓构建脚本（P0：数据与台账先行）
=================================================

目标：把全市场沪深 A 股日K数据批量入库 warehouse.duckdb（daily_bars 表），
替代「逐只实时拉取」，为 market_scan / duckdb 全市场筛选 / 回测提供本地数据底座。

特性：
- 扫描池清洗：static/stocks.index.json → 沪深 A 股个股池（排除 ST/北交所/指数/基金），
  缓存到 data/a_share_pool.json；
- 分片并发拉取：DataFetcherManager 多源自动 fallback，线程池并发 + 片间限速防限流；
- 断点续传：已有足够样本（>= min_bars 且距最新交易日 <= 10 天）的标的自动跳过；
- 入库即算指标：pct_chg / ma5 / ma10 / ma20 / volume_ratio 预计算，供 DuckDB 筛选直接使用。

用法：
  python scripts/build_daily_warehouse.py --status                 # 查看当前进度
  python scripts/build_daily_warehouse.py --limit 30 --workers 4   # 小批量试跑
  python scripts/build_daily_warehouse.py --days 250               # 全量（约 5200 只）
  python scripts/build_daily_warehouse.py --reset                  # 清空重建
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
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
WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"

# 沪深 A 股代码前缀白名单：沪主板 60x / 深主板 00x / 创业板 30x / 科创板 688,689
CODE_PREFIX_WHITELIST = ("600", "601", "603", "605", "688", "689", "000", "001", "002", "003", "300", "301")
INCREMENTAL_DAYS = 15  # 盘后增量刷新窗口（自然日）


MIN_BARS = 120          # 已入库样本足够则跳过（断点续传）
STALE_DAYS = 0          # 距最新交易日超过该天数视为过期需重拉（设为0强制每日更新，保障 pre-market 扫描的准确性）


def build_a_share_pool(force: bool = False) -> List[Dict[str, str]]:
    """清洗 static/stocks.index.json → 沪深 A 股个股池（缓存 data/a_share_pool.json）。"""
    if POOL_PATH.exists() and not force:
        try:
            return json.loads(POOL_PATH.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("读取缓存池失败，重新清洗: %s", exc)

    if not INDEX_PATH.exists():
        raise FileNotFoundError(f"缺少股票代码表: {INDEX_PATH}")
    raw = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    pool: List[Dict[str, str]] = []
    skip_st = 0
    skip_market = 0
    for item in raw:
        # 结构：[ts_code, code, name, pinyin, abbr, aliases, market, type, is_active, priority]
        try:
            ts_code, code, name, market = str(item[0]), str(item[1]), str(item[2]), str(item[6])
        except (IndexError, TypeError):
            continue
        if market != "CN":            # 仅沪深 A 股
            skip_market += 1
            continue
        if not (len(code) == 6 and code.isdigit() and code.startswith(CODE_PREFIX_WHITELIST)):
            continue
        if "ST" in name.upper() or "退" in name:
            skip_st += 1
            continue
        pool.append({"code": code, "ts_code": ts_code, "name": name})

    # 去重
    seen = set()
    dedup = []
    for x in pool:
        if x["code"] not in seen:
            seen.add(x["code"])
            dedup.append(x)
    POOL_PATH.parent.mkdir(parents=True, exist_ok=True)
    POOL_PATH.write_text(json.dumps(dedup, ensure_ascii=False, indent=1), encoding="utf-8")
    logger.info("A股个股池: %d 只（跳过非CN %d / ST或退市 %d）→ %s", len(dedup), skip_market, skip_st, POOL_PATH)
    return dedup


def _duck_conn():
    import duckdb
    os.makedirs(WAREHOUSE_PATH.parent, exist_ok=True)
    con = duckdb.connect(str(WAREHOUSE_PATH))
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
    return con


def warehouse_status() -> Dict[str, Any]:
    con = _duck_conn()
    try:
        row = con.execute("""
            SELECT COUNT(DISTINCT code), COUNT(*), MAX(trade_date)
            FROM daily_bars
        """).fetchone()
        return {"codes": row[0], "bars": row[1], "max_date": str(row[2]) if row[2] else None}
    finally:
        con.close()


def _existing_progress(con) -> Dict[str, Dict[str, Any]]:
    rows = con.execute("""
        SELECT code, COUNT(*), MAX(trade_date)
        FROM daily_bars GROUP BY code
    """).fetchall()
    return {r[0]: {"bars": r[1], "max_date": r[2]} for r in rows}


def _upsert_batch(con, df: pd.DataFrame, code: str) -> int:
    if df is None or df.empty:
        return 0
    d = df.copy()
    d["code"] = code
    d["trade_date"] = pd.to_datetime(d["date"]).dt.date
    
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
    except Exception as e:
        logger.debug(f"[{code}] 复权偏移检查失败: {e}")

    for col in ("open", "high", "low", "close", "volume", "amount", "pct_chg", "turnover_rate"):
        if col not in d.columns:
            d[col] = np.nan
    # 指标预计算（DuckDB 筛选依赖）
    close = pd.to_numeric(d["close"], errors="coerce")
    d["ma5"] = close.rolling(5).mean()
    d["ma10"] = close.rolling(10).mean()
    d["ma20"] = close.rolling(20).mean()
    vol = pd.to_numeric(d["volume"], errors="coerce").fillna(0.0)
    d["volume_ratio"] = vol / vol.shift(1).rolling(5).mean().replace(0, np.nan)
    d["pct_chg"] = pd.to_numeric(d.get("pct_chg"), errors="coerce")
    d["amount"] = pd.to_numeric(d.get("amount"), errors="coerce")
    cols = ["code", "trade_date", "open", "high", "low", "close", "volume",
            "amount", "pct_chg", "turnover_rate", "ma5", "ma10", "ma20", "volume_ratio"]
    sub = d[cols].replace([np.inf, -np.inf], np.nan)
    con.execute("""
        INSERT INTO daily_bars
        SELECT * FROM sub
        ON CONFLICT (code, trade_date) DO UPDATE SET
            open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close,
            volume=excluded.volume, amount=excluded.amount, pct_chg=excluded.pct_chg,
            turnover_rate=excluded.turnover_rate,
            ma5=excluded.ma5, ma10=excluded.ma10, ma20=excluded.ma20,
            volume_ratio=excluded.volume_ratio
    """)
    return len(sub)


# ----------------------------------------------------------------------
# 换手率覆盖（Baostock 官方口径）
# efinance/腾讯日线换手率存在口径偏差（茅台实测放大~3.5倍、最新日bar偶发x100毛刺），
# 统一用 Baostock turn 字段（交易所口径）覆盖写入 daily_bars.turnover_rate。
# Baostock 客户端非线程安全，全局串行化。
# ----------------------------------------------------------------------
_BAOSTOCK_LOCK = threading.Lock()
_BAOSTOCK_READY = False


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
    global _BAOSTOCK_READY
    if _BAOSTOCK_READY:
        return True
    try:
        import baostock as bs  # noqa: F401
        lg = bs.login()
        if lg and lg.error_code == '0':
            _apply_baostock_socket_timeout()
            _BAOSTOCK_READY = True
            return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Baostock 登录失败，换手率覆盖跳过: %s", exc)
    return False


def _fetch_baostock_turnover(code: str, start_date: str, end_date: str) -> Optional[pd.DataFrame]:
    """串行拉取单只股票日线换手率（Baostock turn 字段，%）。"""
    global _BAOSTOCK_READY
    if not _ensure_baostock():
        return None
    import baostock as bs
    prefix = "sh" if code.startswith("6") else "sz"
    rows: List[List[str]] = []
    for attempt in range(2):
        try:
            with _BAOSTOCK_LOCK:
                if not _BAOSTOCK_READY and not _ensure_baostock():
                    return None
                rs = bs.query_history_k_data_plus(
                    f"{prefix}.{code}",
                    "date,turn",
                    start_date=start_date, end_date=end_date,
                    frequency="d", adjustflag="3",
                )
                if rs.error_code != '0':
                    err = rs.error_msg or ""
                    if "登录" in err or "login" in err.lower():
                        # 会话掉线：重置登录态，下一轮自动重登
                        _BAOSTOCK_READY = False
                        logger.warning("[%s] baostock 会话掉线，重置登录态重试", code)
                        continue
                    logger.warning("[%s] baostock 换手率查询失败: %s", code, err)
                    return None
                while rs.next():
                    rows.append(rs.get_row_data())
                if not rows:
                    return None
                tdf = pd.DataFrame(rows, columns=["date", "turn"])
                tdf["trade_date"] = pd.to_datetime(tdf["date"]).dt.date
                tdf["turnover_rate"] = pd.to_numeric(tdf["turn"], errors="coerce").fillna(0.0)
                return tdf[["trade_date", "turnover_rate"]]
        except Exception as exc:  # noqa: BLE001
            _BAOSTOCK_READY = False
            logger.warning("[%s] baostock 换手率拉取异常(第%d次): %s", code, attempt + 1, exc)
            continue
    return None


def _overlay_turnover(con, code: str, start_date: str, end_date: str) -> int:
    """把 Baostock 换手率覆盖写入 daily_bars，返回覆盖行数。"""
    tdf = _fetch_baostock_turnover(code, start_date, end_date)
    if tdf is None or tdf.empty:
        return 0
    con.register("_turn_tmp", tdf)
    try:
        con.execute(
            "UPDATE daily_bars d SET turnover_rate = t.turnover_rate "
            "FROM _turn_tmp t "
            "WHERE d.code = ? AND d.trade_date = t.trade_date "
            "AND (d.turnover_rate IS NULL OR d.turnover_rate != t.turnover_rate)",
            [code],
        )
        return con.execute("SELECT COUNT(*) FROM _turn_tmp").fetchone()[0]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[%s] 换手率覆盖写入失败: %s", code, exc)
        return 0
    finally:
        con.unregister("_turn_tmp")


def fetch_one(code: str, days: int) -> int:
    """拉取单只股票日K并入库，返回写入行数。"""
    try:
        from data_provider.base import DataFetcherManager
        dm = DataFetcherManager()
        df, _source = dm.get_daily_data(code, days=days)
        if df is None or df.empty:
            return 0
        con = _duck_conn()
        try:
            n = _upsert_batch(con, df, code)
            if n > 0 and "date" in df.columns:
                start = str(df["date"].min())[:10]
                end = str(df["date"].max())[:10]
                _overlay_turnover(con, code, start, end)
            return n
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("拉取 %s 失败: %s", code, exc)
        return -1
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


def _backfill_turnover_main(args) -> int:
    """全市场换手率回填：对每只已入库标的使用 Baostock 官方口径覆盖。"""
    pool = build_a_share_pool()
    if args.limit > 0:
        pool = pool[: args.limit]
    con = _duck_conn()
    try:
        ranges = {
            r[0]: (str(r[1]), str(r[2]))
            for r in con.execute(
                "SELECT code, MIN(trade_date), MAX(trade_date) FROM daily_bars GROUP BY code"
            ).fetchall()
        }
        # 断点续传：最新一根换手率已非空（且非0）的标的视为已完成，跳过
        done = {
            r[0] for r in con.execute(
                "SELECT code FROM daily_bars d WHERE trade_date = "
                "(SELECT MAX(trade_date) FROM daily_bars WHERE code = d.code) "
                "AND turnover_rate IS NOT NULL AND turnover_rate > 0"
            ).fetchall()
        }
    finally:
        con.close()
    todo = [s["code"] for s in pool if s["code"] in ranges and s["code"] not in done]
    if not todo:
        logger.info("换手率已全部回填（%d 只），无需处理", len(pool))
        return 0
    logger.info("换手率回填开始: 待处理 %d 只（已完成跳过 %d 只，Baostock 串行，预计 %d 分钟）",
                len(todo), len(done), int(len(todo) * 0.15 / 60) + 1)
    ok = updated = 0
    t0 = time.time()
    for i, code in enumerate(todo, 1):
        start, end = ranges[code]
        try:
            con = _duck_conn()
            try:
                n = _overlay_turnover(con, code, start, end)
                if n > 0:
                    ok += 1
                    updated += n
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[%s] 换手率回填失败: %s", code, exc)
        if i % 200 == 0 or i == len(todo):
            logger.info("回填进度 %d/%d 成功 %d 累计覆盖 %d 行 耗时 %.0fs",
                        i, len(todo), ok, updated, time.time() - t0)
    logger.info("换手率回填完成: 成功 %d / 总 %d / 覆盖 %d 行，耗时 %.0fs", ok, len(todo), updated, time.time() - t0)
    return 0


def _compute_todo(pool: List[Dict[str, str]], progress: Dict[str, Dict[str, Any]], missing_turn: set) -> tuple:
    """按“足够样本 + 最新日期新鲜 + 有换手率”规则筛选需拉取的标的。"""
    todo: List[Dict[str, str]] = []
    skipped = 0
    for stk in pool:
        p = progress.get(stk["code"])
        if p and p["bars"] >= MIN_BARS:
            last = p["max_date"]
            fresh = last and (date.today() - last).days <= STALE_DAYS
            if fresh and stk["code"] not in missing_turn:
                skipped += 1
                continue
        todo.append(stk)
    return todo, skipped


def _fetch_loop(todo: List[Dict[str, str]], days: int, workers: int, shard_gap: float) -> Dict[str, int]:
    """并发拉取并入库（含换手率覆盖），返回统计。"""
    ok = fail = total_bars = 0
    t0 = time.time()
    if not todo:
        return {"ok": 0, "fail": 0, "bars": 0, "elapsed": 0.0}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {}
        for stk in todo:
            fut = ex.submit(fetch_one, stk["code"], days)
            futures[fut] = stk
            time.sleep(shard_gap)
        for i, fut in enumerate(as_completed(futures), 1):
            stk = futures[fut]
            n = fut.result()
            if n > 0:
                ok += 1
                total_bars += n
            else:
                fail += 1
            if i % 100 == 0 or i == len(futures):
                logger.info("进度 %d/%d 成功 %d 失败 %d 累计K线 %d 耗时 %.0fs",
                            i, len(futures), ok, fail, total_bars, time.time() - t0)
    return {"ok": ok, "fail": fail, "bars": total_bars, "elapsed": time.time() - t0}


def run_incremental_refresh(days: int = INCREMENTAL_DAYS, workers: int = 8, shard_gap: float = 0.02) -> Dict[str, Any]:
    """盘后增量刷新入口（供运行时调度器调用）：只拉过期标的短窗口 + 换手率覆盖。"""
    pool = build_a_share_pool()
    con = _duck_conn()
    progress = _existing_progress(con)
    missing_turn = _missing_turnover_codes(con)
    con.close()
    todo, skipped = _compute_todo(pool, progress, missing_turn)
    logger.info("[增量] 需拉取 %d 只（days=%d, workers=%d），已达标跳过 %d 只",
                len(todo), days, workers, skipped)
    stats = _fetch_loop(todo, days, workers, shard_gap)
    st = warehouse_status()
    logger.info("[增量] 完成: 成功 %d / 失败 %d，累计K线 %d，耗时 %.0fs；数据仓 %s 只 / %s 根 / 最新 %s",
                stats["ok"], stats["fail"], stats["bars"], stats["elapsed"], st["codes"], st["bars"], st["max_date"])
    return {**stats, "skipped": skipped, "warehouse": st}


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
    parser.add_argument("--incremental", action="store_true",
                        help="盘后增量刷新：仅拉取过期标的短窗口K线 + 换手率覆盖")
    args = parser.parse_args()

    if args.status:
        st = warehouse_status()
        logger.info("数据仓进度: 标的 %s / K线 %s / 最新交易日 %s", st["codes"], st["bars"], st["max_date"])
        return 0

    if args.backfill_turnover:
        return _backfill_turnover_main(args)

    if args.incremental:
        args.days = INCREMENTAL_DAYS
        logger.info("增量刷新模式：每只拉取最近 %d 个自然日（更新最新K线 + 换手率）", args.days)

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
    con.close()
    if missing_turn:
        logger.info("检测到 %d 只标的缺换手率（老库回填），本次将强制刷新", len(missing_turn))

    todo, skipped = _compute_todo(pool, progress, missing_turn)
    logger.info("需拉取 %d 只，已达标跳过 %d 只", len(todo), skipped)

    stats = _fetch_loop(todo, args.days, args.workers, args.shard_gap)
    ok, fail, total_bars = stats["ok"], stats["fail"], stats["bars"]

    st = warehouse_status()
    logger.info("完成: 成功 %d / 失败 %d / 跳过 %d，累计新增K线 %d，耗时 %.0fs",
                ok, fail, skipped, total_bars, stats["elapsed"])
    logger.info("数据仓现状: 标的 %s / K线 %s / 最新交易日 %s", st["codes"], st["bars"], st["max_date"])
    if fail:
        logger.warning("有 %d 只失败，重跑本脚本会自动续传（成功部分断点跳过）", fail)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
