# -*- coding: utf-8 -*-
"""
市场统计口径对齐（大盘复盘数据源修复）
======================================

大盘复盘的市场统计（上涨/下跌/平盘、涨跌停、两市成交额）来自实时 provider
（TickFlow / tushare daily / akshare spot / efinance），历史回测（§10.28）发现
其与日线仓库（warehouse.duckdb daily_bars）在宽度/涨跌停/成交额上多份矛盾。

本模块以日线仓库为锚点，提供：
- compute_warehouse_market_stats：从 daily_bars 计算指定交易日的全市场统计
  （口径：pct_chg 符号定宽度；按板块阈值定涨跌停并豁免新上市无涨跌幅期；
  amount 覆盖率足时定成交额）；
- align_market_stats：非交易时段且仓库含目标日期时，以仓库口径覆盖 live 统计
  （成交额同时修复 provider 单位不一致问题），并保留交叉核验信息供观测。

口径单一来源：limit_count_sql() 供本模块与历史命中回测脚本共用，保证
运行时对齐与回测验证使用完全相同的涨跌停判定。

涨跌停豁免（新股无涨跌幅期）按「真实上市日」判定，锚点是仓库里的
market_calendar / stock_listing_dates 两张辅助表（由 scripts/sync_listing_dates.py
随日线刷新维护）：老股不再因为「在仓库里 K 线少」而被误判成上市初期；
辅助表缺失时自动退回旧口径（按仓库首根 K 线）并打 warning。
"""

from __future__ import annotations

import logging
from bisect import bisect_left
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"

# 涨跌停近似阈值（%）：
# 主板（60/00）±10%；创业板（30/301）与科创板（68/689）±20%；
# 北交所（43/83/87/88/92）±30%。使用 9.9 / 19.9 / 29.9 吸收四舍五入与精度误差。
BOARD_LIMIT_PCT = {
    "gem_star": (19.9, -19.9),   # 创业板/科创板
    "bj": (29.9, -29.9),         # 北交所
    "main": (9.9, -9.9),         # 主板及其余
}

# 北交所股票代码前缀，与 data_provider.base.is_bse_code 的股票类前缀一致
# （其另含 81x 转债 / 82x 优先股，不出现于股票日线，故不入列）。
_BSE_PREFIXES = ("43", "83", "87", "88", "92")
def _board_prefix_sql(column: str) -> Tuple[str, str]:
    """按代码列表达式生成 (创业板/科创板, 北交所) 板块判定 SQL 片段。

    column 传 daily_bars 的列名或辅助表别名（如 "ld.code"），保证外层豁免判定
    与上市日豁免子查询使用同一套板块口径。
    """
    gem_star = f"{column} LIKE '30%' OR {column} LIKE '68%'"
    bse = " OR ".join(f"{column} LIKE '{p}%'" for p in _BSE_PREFIXES)
    return gem_star, bse


_GEM_STAR_SQL, _BSE_SQL = _board_prefix_sql("code")

# 新上市无涨跌幅期（新股上市初期不设涨跌幅，不应计为涨停/跌停）：
# - 创业板/科创板（30/68 开头）上市后前 5 个交易日无涨跌幅；
# - 北交所（43/83/87/88/92 开头）仅上市首日无涨跌幅；
# - 沪深主板首日为 ±44%/-36%，按现行板块阈值口径统计（不豁免）。
GEM_STAR_NO_LIMIT_DAYS = 5
BSE_NO_LIMIT_DAYS = 1

# 上市日辅助表（豁免口径锚点，由 scripts/sync_listing_dates.py 维护）：
# - market_calendar(ordinal, trade_date)：仓库里出现过行情的交易日 → 序号（1 起）；
# - stock_listing_dates(code, listing_date, listing_ordinal, source, updated_at)：
#   真实上市日，以及「上市日当天或之后第一个交易日」在 market_calendar 里的序号。
MARKET_CALENDAR_TABLE = "market_calendar"
STOCK_LISTING_DATES_TABLE = "stock_listing_dates"
LISTING_TABLES = (MARKET_CALENDAR_TABLE, STOCK_LISTING_DATES_TABLE)
# 上市日早于仓库起点时的哨兵序号：保证「上市以来第几个交易日」必然超出豁免窗口
OLD_LISTING_ORDINAL = 1 - max(GEM_STAR_NO_LIMIT_DAYS, BSE_NO_LIMIT_DAYS)
# 上市日距仓库起点超过该自然日数时无需精确回溯（交易日数必然 > 豁免窗口）
_LISTING_ORDINAL_LOOKBACK_DAYS = 40


def limit_pct_for_code(code: str):
    """按代码返回 (涨停阈值, 跌停阈值)（近似口径）。"""
    c = str(code or "")
    if c.startswith(("30", "68")):
        return BOARD_LIMIT_PCT["gem_star"]
    if c.startswith(_BSE_PREFIXES):
        return BOARD_LIMIT_PCT["bj"]
    return BOARD_LIMIT_PCT["main"]


def _legacy_exempt_sql() -> str:
    """旧口径豁免判定：按「该股在仓库里的第几根 K 线」（仓库覆盖不足时会误豁免老股）。

    用一次与外表无关的窗口子查询算出每根 K 线的序号，再由 EXISTS 半连接匹配到行，
    DuckDB 只物化一次窗口结果（依赖主键 (code, trade_date) 唯一）。
    """
    ranked = (
        "(SELECT code AS c, trade_date AS d, "
        "row_number() OVER (PARTITION BY code ORDER BY trade_date) AS rn "
        "FROM daily_bars)"
    )
    return (
        f"EXISTS (SELECT 1 FROM {ranked} s "
        "WHERE s.c = daily_bars.code AND s.d = daily_bars.trade_date "
        f"AND ((({_GEM_STAR_SQL}) AND s.rn <= {GEM_STAR_NO_LIMIT_DAYS}) "
        f"OR (({_BSE_SQL}) AND s.rn <= {BSE_NO_LIMIT_DAYS})))"
    )


def _listing_date_exempt_sql() -> str:
    """新口径豁免判定：按真实上市日（stock_listing_dates × market_calendar）。

    「上市以来第几个交易日」= cal.ordinal - ld.listing_ordinal + 1，只依赖市场日历，
    不受停牌/缺行影响；pairs 子查询只引用两张小辅助表（不含 daily_bars），
    DuckDB 只物化一次，再由 EXISTS 半连接到当前行。

    取舍：上市日未知（stock_listing_dates 里没有该 code）时不产生配对 → 不豁免。
    宁可少豁免（新股的 +20% 被多计一次涨停），也不因为仓库起点把老股误豁免。
    """
    gem_star, bse = _board_prefix_sql("ld.code")
    window = (
        f"CASE WHEN {gem_star} THEN {GEM_STAR_NO_LIMIT_DAYS} "
        f"WHEN {bse} THEN {BSE_NO_LIMIT_DAYS} ELSE 0 END"
    )
    pairs = (
        f"(SELECT ld.code AS c, cal.trade_date AS d "
        f"FROM {STOCK_LISTING_DATES_TABLE} ld "
        f"JOIN {MARKET_CALENDAR_TABLE} cal "
        "ON cal.ordinal >= ld.listing_ordinal "
        f"AND cal.ordinal - ld.listing_ordinal + 1 <= {window})"
    )
    return (
        f"EXISTS (SELECT 1 FROM {pairs} e "
        "WHERE e.c = daily_bars.code AND e.d = daily_bars.trade_date)"
    )


def limit_count_sql(align_listing_dates: bool = True) -> str:
    """返回 DuckDB 兼容的涨跌停计数 SQL 片段（与 limit_pct_for_code 同口径）。

    除按板块阈值判定外，还豁免新上市无涨跌幅期：创业板/科创板上市后前
    GEM_STAR_NO_LIMIT_DAYS 个交易日、北交所上市首日的涨跌幅不计入涨/跌停。

    align_listing_dates=True（默认）：按**真实上市日**判定豁免窗口，交易日序号来自
    market_calendar（市场日历）而非该股自身的 K 线根数，老股不会因为仓库起点被误豁免。
    实测本机 data/warehouse.duckdb（1762890 行 / 4955 只 / 370 个交易日，同一物理库
    交替计时 5 轮取最小值）：全表 GROUP BY trade_date 0.48s、单日查询 0.04s；
    旧口径同库对照为 0.58s / 0.12s——新口径更快（豁免表只有约 1.7 万个 (code, 交易日)
    配对，比旧口径物化整张 176 万行窗口结果便宜）。

    align_listing_dates=False：退回旧口径（按仓库首根 K 线序号），仅在
    market_calendar / stock_listing_dates 不存在时使用（见 listing_tables_available）。

    注意：EXISTS 里引用了外层 daily_bars 的列，调用方需保持 FROM daily_bars
    （不得改别名），现有调用方（compute_warehouse_market_stats 与历史回测脚本）均如此。
    """
    exempt = _listing_date_exempt_sql() if align_listing_dates else _legacy_exempt_sql()
    return f"""
      sum(CASE
        WHEN ({_GEM_STAR_SQL}) AND {exempt} THEN 0
        WHEN ({_BSE_SQL}) AND {exempt} THEN 0
        WHEN ({_GEM_STAR_SQL}) THEN (pct_chg >= 19.9)::INT
        WHEN ({_BSE_SQL}) THEN (pct_chg >= 29.9)::INT
        ELSE (pct_chg >= 9.9)::INT END) AS limit_up,
      sum(CASE
        WHEN ({_GEM_STAR_SQL}) AND {exempt} THEN 0
        WHEN ({_BSE_SQL}) AND {exempt} THEN 0
        WHEN ({_GEM_STAR_SQL}) THEN (pct_chg <= -19.9)::INT
        WHEN ({_BSE_SQL}) THEN (pct_chg <= -29.9)::INT
        ELSE (pct_chg <= -9.9)::INT END) AS limit_dn"""


def listing_tables_available(con) -> bool:
    """探测 market_calendar / stock_listing_dates 两张辅助表是否都已建表。"""
    try:
        rows = con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE table_name IN (?, ?)",
            [MARKET_CALENDAR_TABLE, STOCK_LISTING_DATES_TABLE],
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - 探测失败一律按「不可用」处理
        logger.debug("[MarketStatsAlign] 上市日辅助表探测失败: %s", exc)
        return False
    return {str(row[0]) for row in rows} >= set(LISTING_TABLES)


def load_listing_elapsed_days(con) -> Dict[str, int]:
    """各标的「上市以来第几个交易日」（含上市首日），来自真实上市日 × 市场日历。

    这是与新股系统同源的权威口径，供系统个股统一套用「新股/次新」判断，
    替代「仓库 K 线根数」这一近似——仓库覆盖不足时按根数会把老股误判成次新
    （例如只入库 1~2 根 K 线、实际已上市多年的标的）。

    上市日未知的 code 不会出现在结果里，调用方应按「未知」处理，不要用 K 线根数猜。
    早于仓库起点的老股取哨兵序号（OLD_LISTING_ORDINAL），算出的天数很大，天然不会被判成次新。
    """
    try:
        rows = con.execute(
            f"SELECT ld.code, "
            f"CAST((SELECT MAX(ordinal) FROM {MARKET_CALENDAR_TABLE}) - ld.listing_ordinal + 1 AS INTEGER) "
            f"FROM {STOCK_LISTING_DATES_TABLE} ld"
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - 辅助表不可用时按「未知」处理
        logger.warning("[MarketStatsAlign] 上市交易日数读取失败: %s", exc)
        return {}
    return {
        str(row[0]): int(row[1])
        for row in rows
        if row and row[0] is not None and row[1] is not None
    }


def load_listing_dates(con) -> Dict[str, date]:
    """各标的真实上市日（stock_listing_dates.listing_date）；辅助表不可用返回空表。"""
    try:
        rows = con.execute(
            f"SELECT code, listing_date FROM {STOCK_LISTING_DATES_TABLE}"
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - 辅助表不可用时按「未知」处理
        logger.warning("[MarketStatsAlign] 上市日读取失败: %s", exc)
        return {}
    out: Dict[str, date] = {}
    for row in rows:
        if not row or row[0] is None:
            continue
        parsed = _as_date(row[1])
        if parsed is not None:
            out[str(row[0])] = parsed
    return out


def _as_date(value: Any) -> Optional[date]:
    """把名录/仓库返回的日期值统一转换为 date。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _rebuild_market_calendar(con) -> int:
    """重建 market_calendar（仓库里任何股票有行情的日期即交易日），返回交易日数。"""
    con.execute(
        f"CREATE TABLE IF NOT EXISTS {MARKET_CALENDAR_TABLE} "
        "(ordinal INTEGER PRIMARY KEY, trade_date DATE UNIQUE)"
    )
    con.execute(f"DELETE FROM {MARKET_CALENDAR_TABLE}")
    con.execute(
        f"INSERT INTO {MARKET_CALENDAR_TABLE} (ordinal, trade_date) "
        "SELECT CAST(row_number() OVER (ORDER BY trade_date) AS INTEGER), trade_date "
        "FROM (SELECT DISTINCT trade_date FROM daily_bars)"
    )
    return int(con.execute(f"SELECT count(*) FROM {MARKET_CALENDAR_TABLE}").fetchone()[0])


def _listing_ordinal(first_trading_date: date, cal_dates: List[date]) -> int:
    """真实上市首个交易日在 market_calendar 里的序号（上市日不是交易日时取其后的交易日）。

    首尾都在日历覆盖内时取等值序号；上市早于仓库起点时，临近起点（<= 40 自然日）
    用交易日历精确回溯得到负序号，更早的直接给哨兵 OLD_LISTING_ORDINAL
    （早于起点 1 个月以上，交易日数必然超过豁免窗口，无需精确）。
    """
    if not cal_dates:
        return OLD_LISTING_ORDINAL
    if first_trading_date <= cal_dates[0]:
        if first_trading_date == cal_dates[0]:
            return 1
        if (cal_dates[0] - first_trading_date).days > 30:
            return OLD_LISTING_ORDINAL
        from src.core.trading_calendar import count_trading_days

        # 含首尾计数：起点前一交易日的序号为 0、再前一交易日为 -1……
        return 2 - count_trading_days("cn", first_trading_date, cal_dates[0])
    idx = bisect_left(cal_dates, first_trading_date)
    if idx >= len(cal_dates):
        # 上市日晚于仓库最后一个交易日：仓库里还没有该股行情，序号给一个「未来」值
        return len(cal_dates) + 1
    return idx + 1


def _build_listing_rows(
    listings: List[Dict[str, Any]], cal_dates: List[date]
) -> List[Tuple[str, date, int, str, datetime]]:
    """把交易所名录转换为 stock_listing_dates 行（真实上市日 + 交易日序号）。"""
    from src.core.trading_calendar import nth_trading_day

    now = datetime.now()
    rows: List[Tuple[str, date, int, str, datetime]] = []
    for item in listings or []:
        code = str(item.get("code") or "").strip()
        listing_date = _as_date(item.get("listing_date"))
        if not code or listing_date is None:
            continue
        if cal_dates and listing_date < cal_dates[0] - timedelta(
            days=_LISTING_ORDINAL_LOOKBACK_DAYS
        ):
            # 早于仓库起点一个月以上：老股，无需走交易日历（也避免频繁日历告警）
            ordinal = OLD_LISTING_ORDINAL
        else:
            first_trading_date = nth_trading_day("cn", listing_date, 1)
            ordinal = _listing_ordinal(first_trading_date, cal_dates)
        rows.append((code, listing_date, ordinal, "exchange", now))
    return rows


def _upsert_listing_rows(con, rows: List[Tuple[str, date, int, str, datetime]]) -> int:
    """建表并 upsert 上市日行，返回新增/更新条数（跳过未变化的行）。"""
    con.execute(
        f"CREATE TABLE IF NOT EXISTS {STOCK_LISTING_DATES_TABLE} "
        "(code VARCHAR PRIMARY KEY, listing_date DATE, listing_ordinal INTEGER, "
        "source VARCHAR, updated_at TIMESTAMP)"
    )
    existing = {
        str(row[0]): (row[1], int(row[2]) if row[2] is not None else None)
        for row in con.execute(
            f"SELECT code, listing_date, listing_ordinal FROM {STOCK_LISTING_DATES_TABLE}"
        ).fetchall()
    }
    changed = sum(
        1
        for code, listing_date, ordinal, _source, _ts in rows
        if existing.get(code) != (listing_date, ordinal)
    )
    if rows:
        con.executemany(
            f"INSERT INTO {STOCK_LISTING_DATES_TABLE} "
            "(code, listing_date, listing_ordinal, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (code) DO UPDATE SET "
            "listing_date = excluded.listing_date, "
            "listing_ordinal = excluded.listing_ordinal, "
            "source = excluded.source, updated_at = excluded.updated_at",
            rows,
        )
    return changed


def _load_exchange_listings() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """拉取交易所全量名录（复用 new_stock_service，不新增网络接口）。"""
    try:
        from src.services.new_stock_service import load_full_exchange_listings

        return load_full_exchange_listings()
    except Exception as exc:  # noqa: BLE001 - 名录失败只降级
        logger.warning("[MarketStatsAlign] 交易所名录加载失败: %s", exc)
        return [], {"error": str(exc)}


def sync_listing_dates(
    warehouse_path: Optional[Path] = None,
    listings: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """重建 market_calendar 并刷新 stock_listing_dates（幂等）。

    - market_calendar 由 daily_bars 的 DISTINCT trade_date 生成，随时可重建；
    - stock_listing_dates 来自交易所全量名录（akshare），上市日 → 交易日序号；
      名录不可用/为空时**保留既有数据**（只 warning，不清空），因为仓库起点口径下
      缺失上市日会退化为「不豁免」，清空会让所有新股都被计成涨跌停。
    - listings 可显式传入（测试用），None 时自行拉取。

    返回 {"calendar_days", "listing_rows", "changed", "listings_ok"}。
    """
    path = Path(warehouse_path) if warehouse_path is not None else DEFAULT_WAREHOUSE_PATH
    import duckdb

    con = duckdb.connect(str(path))
    try:
        calendar_days = _rebuild_market_calendar(con)
        listings_ok = True
        if listings is None:
            listings, state = _load_exchange_listings()
            listings_ok = bool(listings)
            if not listings_ok:
                logger.warning(
                    "[MarketStatsAlign] 交易所名录不可用或为空（%s），"
                    "保留 stock_listing_dates 既有数据不清理",
                    state,
                )
        cal_dates = [
            row[0]
            for row in con.execute(
                f"SELECT trade_date FROM {MARKET_CALENDAR_TABLE} ORDER BY ordinal"
            ).fetchall()
        ]
        rows = _build_listing_rows(listings or [], cal_dates)
        changed = _upsert_listing_rows(con, rows)
        total = int(
            con.execute(f"SELECT count(*) FROM {STOCK_LISTING_DATES_TABLE}").fetchone()[0]
        )
    finally:
        con.close()
    logger.info(
        "[MarketStatsAlign] 上市日同步完成：日历 %d 个交易日、上市日 %d 条（新增/更新 %d 条）",
        calendar_days,
        total,
        changed,
    )
    return {
        "calendar_days": calendar_days,
        "listing_rows": total,
        "changed": changed,
        "listings_ok": listings_ok,
    }


def compute_warehouse_market_stats(
    trade_date: Optional[str] = None,
    warehouse_path: Optional[Path] = None,
    align_listing_dates: bool = True,
) -> Optional[Dict[str, Any]]:
    """从 warehouse.duckdb daily_bars 计算全市场统计（指定日期，缺省取最新）。

    返回：{date, n, up, down, flat, up_ratio, limit_up, limit_down, limit_diff,
           total_amount_yi, amount_coverage}；
    amount 覆盖率 <99% 时 total_amount_yi 为 None（早期日期 amount 缺失不可用）。
    仓库不可用/无数据返回 None。

    align_listing_dates=True（默认）且 market_calendar / stock_listing_dates 都在时，
    涨跌停豁免按真实上市日判定；辅助表缺失（未跑 scripts/sync_listing_dates.py）
    时自动退回「按仓库首根 K 线」的旧口径并打一条 warning，不影响其它统计。
    """
    path = Path(warehouse_path) if warehouse_path is not None else DEFAULT_WAREHOUSE_PATH
    if not path.is_file():
        return None
    try:
        con = open_duckdb_readonly(str(path))
        try:
            align = bool(align_listing_dates) and listing_tables_available(con)
            if align_listing_dates and not align:
                logger.warning(
                    "[MarketStatsAlign] 缺 %s / %s 辅助表，新股豁免退回旧口径"
                    "（按仓库首根 K 线，仓库起点附近的老股可能被误豁免）；"
                    "请运行 scripts/sync_listing_dates.py",
                    MARKET_CALENDAR_TABLE,
                    STOCK_LISTING_DATES_TABLE,
                )
            sql = f"""
                SELECT trade_date,
                       count(*) AS n,
                       sum(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) AS up,
                       sum(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) AS dn,
                       sum(CASE WHEN pct_chg = 0 THEN 1 ELSE 0 END) AS flat,
                       {limit_count_sql(align_listing_dates=align)},
                       sum(amount) AS total_amount,
                       count(amount) AS amount_n
                FROM daily_bars
            """
            params: list = []
            if trade_date:
                sql += " WHERE trade_date = ?"
                params.append(trade_date)
            sql += " GROUP BY trade_date ORDER BY trade_date DESC LIMIT 1"
            row = con.execute(sql, params).fetchone()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MarketStatsAlign] warehouse read failed: %s", exc)
        return None
    if not row:
        return None
    d, n, up, dn, flat, lu, ld, total_amount, amount_n = row
    up = int(up or 0)
    dn = int(dn or 0)
    flat = int(flat or 0)
    coverage = (float(amount_n or 0) / float(n)) if n else 0.0
    stats = {
        "date": str(d),
        "n": int(n),
        "up": up,
        "down": dn,
        "flat": flat,
        "up_ratio": (up / (up + dn)) if (up + dn) else None,
        "limit_up": int(lu or 0),
        "limit_down": int(ld or 0),
        "limit_diff": int((lu or 0) - (ld or 0)),
        "total_amount_yi": (float(total_amount) / 1e8) if (total_amount is not None and coverage >= 0.99) else None,
        "amount_coverage": coverage,
    }
    return stats


def align_market_stats(
    live_stats: Dict[str, Any],
    *,
    trade_date: Optional[str] = None,
    trading_session: bool = False,
    warehouse_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """以日线仓库对齐 live 市场统计。

    规则：
    - 盘中（trading_session=True）或仓库缺目标日期 → 保留 live，标注来源；
    - 仓库含目标日期 → 以仓库口径覆盖 宽度/涨跌停/成交额（成交额同时修复 provider
      单位不一致），标注 stats_source=warehouse 与交叉核验信息；
    - 任何异常降级为 live，不阻断调用方。
    """
    out = dict(live_stats or {})
    out.setdefault("stats_source", "live")
    out["stats_consistency"] = "trading" if trading_session else "live_no_warehouse"

    if trading_session:
        return out

    wh = compute_warehouse_market_stats(trade_date, warehouse_path=warehouse_path)
    if wh is None and trade_date is not None:
        # 指定日期仓库无数据（周末/盘前补跑）：回退最近交易日。
        # 与大盘复盘路径（trade_date=None 取 max）口径一致，避免 live 快照失真
        # （非交易日 provider 常返回累计/异常宽度）；comparable 仍按目标日期判定。
        wh = compute_warehouse_market_stats(None, warehouse_path=warehouse_path)
    if wh is None:
        out["stats_consistency"] = "live_no_warehouse"
        return out

    live_ratio = None
    live_denom = (live_stats or {}).get("up_count", 0) + (live_stats or {}).get("down_count", 0)
    if live_denom:
        live_ratio = (live_stats or {}).get("up_count", 0) / live_denom
    live_limit_diff = ((live_stats or {}).get("limit_up_count", 0)
                       - (live_stats or {}).get("limit_down_count", 0))

    out.update({
        "up_count": wh["up"],
        "down_count": wh["down"],
        "flat_count": wh["flat"],
        "limit_up_count": wh["limit_up"],
        "limit_down_count": wh["limit_down"],
    })
    if wh["total_amount_yi"] is not None:
        out["total_amount"] = wh["total_amount_yi"]
    out["stats_source"] = "warehouse"
    out["stats_consistency"] = "aligned"
    # comparable：仓库数据日期与目标/当日一致才可比（周末/补数据日的 live 快照
    # 与仓库最后交易日不对应，宽度差距不可作为数据源冲突信号）
    comparable = str(wh["date"]) == str(trade_date or datetime.now().strftime("%Y-%m-%d"))
    out["stats_cross_check"] = {
        "date": wh["date"],
        "comparable": comparable,
        "n": wh["n"],
        "live_up_ratio": live_ratio,
        "warehouse_up_ratio": wh["up_ratio"],
        "breadth_gap_pp": round((live_ratio - wh["up_ratio"]) * 100, 1)
        if live_ratio is not None and wh["up_ratio"] is not None else None,
        "live_limit_diff": live_limit_diff,
        "warehouse_limit_diff": wh["limit_diff"],
    }
    return out
