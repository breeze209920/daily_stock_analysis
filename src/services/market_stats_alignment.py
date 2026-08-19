# -*- coding: utf-8 -*-
"""
市场统计口径对齐（大盘复盘数据源修复）
======================================

大盘复盘的市场统计（上涨/下跌/平盘、涨跌停、两市成交额）来自实时 provider
（TickFlow / tushare daily / akshare spot / efinance），历史回测（§10.28）发现
其与日线仓库（warehouse.duckdb daily_bars）在宽度/涨跌停/成交额上多份矛盾。

本模块以日线仓库为锚点，提供：
- compute_warehouse_market_stats：从 daily_bars 计算指定交易日的全市场统计
  （口径：pct_chg 符号定宽度；按板块阈值定涨跌停；amount 覆盖率足时定成交额）；
- align_market_stats：非交易时段且仓库含目标日期时，以仓库口径覆盖 live 统计
  （成交额同时修复 provider 单位不一致问题），并保留交叉核验信息供观测。

口径单一来源：limit_count_sql() 供本模块与历史命中回测脚本共用，保证
运行时对齐与回测验证使用完全相同的涨跌停判定。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"

# 涨跌停近似阈值（%）：
# 主板（60/00）±10%；创业板（30）与科创板（68）±20%；北交所（4/8/92）±30%。
# 使用 9.9 / 19.9 / 29.9 吸收四舍五入与精度误差。
BOARD_LIMIT_PCT = {
    "gem_star": (19.9, -19.9),   # 创业板/科创板
    "bj": (29.9, -29.9),         # 北交所
    "main": (9.9, -9.9),         # 主板及其余
}


def limit_pct_for_code(code: str):
    """按代码返回 (涨停阈值, 跌停阈值)（近似口径）。"""
    c = str(code or "")
    if c.startswith(("30", "68")):
        return BOARD_LIMIT_PCT["gem_star"]
    if c.startswith(("4", "8", "92")):
        return BOARD_LIMIT_PCT["bj"]
    return BOARD_LIMIT_PCT["main"]


def limit_count_sql() -> str:
    """返回 DuckDB 兼容的涨跌停计数 SQL 片段（与 limit_pct_for_code 同口径）。"""
    return """
      sum(CASE
        WHEN code LIKE '30%' OR code LIKE '68%' THEN (pct_chg >= 19.9)::INT
        WHEN code LIKE '4%' OR code LIKE '8%' OR code LIKE '92%' THEN (pct_chg >= 29.9)::INT
        ELSE (pct_chg >= 9.9)::INT END) AS limit_up,
      sum(CASE
        WHEN code LIKE '30%' OR code LIKE '68%' THEN (pct_chg <= -19.9)::INT
        WHEN code LIKE '4%' OR code LIKE '8%' OR code LIKE '92%' THEN (pct_chg <= -29.9)::INT
        ELSE (pct_chg <= -9.9)::INT END) AS limit_dn"""


def compute_warehouse_market_stats(
    trade_date: Optional[str] = None,
    warehouse_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """从 warehouse.duckdb daily_bars 计算全市场统计（指定日期，缺省取最新）。

    返回：{date, n, up, down, flat, up_ratio, limit_up, limit_down, limit_diff,
           total_amount_yi, amount_coverage}；
    amount 覆盖率 <99% 时 total_amount_yi 为 None（早期日期 amount 缺失不可用）。
    仓库不可用/无数据返回 None。
    """
    path = Path(warehouse_path) if warehouse_path is not None else DEFAULT_WAREHOUSE_PATH
    if not path.is_file():
        return None
    import duckdb
    try:
        con = duckdb.connect(str(path), read_only=True)
        try:
            sql = f"""
                SELECT trade_date,
                       count(*) AS n,
                       sum(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) AS up,
                       sum(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) AS dn,
                       sum(CASE WHEN pct_chg = 0 THEN 1 ELSE 0 END) AS flat,
                       {limit_count_sql()},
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
