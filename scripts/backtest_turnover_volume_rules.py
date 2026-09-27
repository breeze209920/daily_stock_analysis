#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四条铁律历史命中回测：换手率×量比交叉判定在日线仓库上的后验验证。

背景：四条铁律（§intraday-quant-standard 10.30）已贯穿个股分析、盘中执行与
选股门禁。本脚本用 warehouse.duckdb 日线全市场数据回测各交叉场景的后验方向
命中率与平均期望收益，验证规则是否有真实边际（台账兜底，不靠拍脑袋）。

用法：
  python scripts/backtest_turnover_volume_rules.py                          # 全市场
  python scripts/backtest_turnover_volume_rules.py --limit-stocks 200 --min-date 2025-10-01
  python scripts/backtest_turnover_volume_rules.py --write reports/turnover_volume_rules_backtest.md

输出：每场景桶的样本数、1/3/5 日后平均收益、方向命中率，以及与全样本基线的增益。
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WAREHOUSE = ROOT / "data" / "warehouse.duckdb"
# 沪深京 A 股口径：600/601/603/605、000/001/002/003、300/301、688/689，
# 以及北交所 43x/83x/87x/88x/92x（±30% 涨跌幅，2026 起纳入统一全市场口径）。
# 仍不含 900xxx 沪 B 股（外币计价、与 A 股口径不可比）。
# 原正则 "^(60|00|30|68|8|4|9)[0-9]+$" 的 8/4/9 分支会把 900xxx 沪 B 与非 A 股一并纳入。
A_SHARE_RE = "^(60|00|30|68|43|83|87|88|92)[0-9]+$"
HORIZONS = (1, 3, 5)


def load_samples(db_path: Path, limit_stocks: int | None = None,
                 min_date: str | None = None) -> pd.DataFrame:
    """拉取沪深京 A 股日线样本（含 120 日位置与前瞻收益，无未来函数）。"""
    con = duckdb.connect(str(db_path), read_only=True)
    cond = f"code ~ '{A_SHARE_RE}'"
    if min_date:
        cond += f" AND trade_date >= DATE '{min_date}'"
    if limit_stocks:
        codes = con.execute(
            f"SELECT DISTINCT code FROM daily_bars WHERE {cond} ORDER BY random() LIMIT ?",
            [int(limit_stocks)],
        ).fetchdf()
        cond += " AND code IN (SELECT code FROM codes)"
        con.register("codes", codes)
    sql = f"""
    WITH base AS (
        SELECT code, trade_date, close,
               MIN(low)  OVER w120 AS lo120,
               MAX(high) OVER w120 AS hi120,
               turnover_rate, volume_ratio
        FROM daily_bars
        WHERE {cond}
        WINDOW w120 AS (PARTITION BY code ORDER BY trade_date ROWS BETWEEN 119 PRECEDING AND CURRENT ROW)
    ), priced AS (
        SELECT *,
               CASE WHEN hi120 > lo120 THEN (close - lo120) / (hi120 - lo120) END AS pos120,
               LEAD(close, 1) OVER p / close - 1 AS ret1,
               LEAD(close, 3) OVER p / close - 1 AS ret3,
               LEAD(close, 5) OVER p / close - 1 AS ret5
        FROM base
        WINDOW p AS (PARTITION BY code ORDER BY trade_date)
    )
    SELECT code, trade_date, close, pos120, turnover_rate, volume_ratio, ret1, ret3, ret5
    FROM priced
    WHERE turnover_rate IS NOT NULL
      AND NOT isnan(turnover_rate)
      AND volume_ratio IS NOT NULL
      AND NOT isnan(volume_ratio)
      AND pos120 IS NOT NULL
    """
    df = con.execute(sql).fetchdf()
    con.close()
    return df


def bucket(df: pd.DataFrame) -> pd.DataFrame:
    """按四条铁律交叉场景分桶（向量化，口径与 judge_turnover_volume_cross 一致）。"""
    tr = pd.to_numeric(df["turnover_rate"], errors="coerce").to_numpy()
    vr = pd.to_numeric(df["volume_ratio"], errors="coerce").to_numpy()
    pos = pd.to_numeric(df["pos120"], errors="coerce").to_numpy()
    out = np.full(len(df), "未命中", dtype=object)
    active = (tr >= 5.0) & (vr > 0)
    # 铁律四：换手>5% 且量比<2
    out[active & (vr < 2.0)] = "高换手低量比（资金撤退）"
    # 铁律三：换手>10% 且量比>5，位置分流
    out[active & (tr > 10.0) & (vr > 5.0) & (pos < 0.5)] = "低位高换手大放量（主力吸筹）"
    out[active & (tr > 10.0) & (vr > 5.0) & (pos >= 0.5)] = "高位高换手大放量（出货风险）"
    # 高位护栏：位置>0.8 不输出追涨型铁律一/二
    not_high = active & ~(pos > 0.8)
    # 铁律二：量比3-5
    out[not_high & (vr >= 3.0) & (vr < 5.0)] = "高换手持续放量（主升浪酝酿）"
    # 铁律一：量比2-3
    out[not_high & (vr >= 2.0) & (vr < 3.0)] = "换手量比齐升（标准启动）"
    df = df.copy()
    df["scenario"] = out
    return df


def aggregate(df: pd.DataFrame) -> pd.DataFrame:
    """按场景桶聚合命中率与平均收益。"""
    out = []
    total = len(df)
    for scenario, g in df.groupby("scenario", sort=False):
        row = {"scenario": scenario, "n": len(g), "share_pct": len(g) / total * 100}
        for h in HORIZONS:
            col = f"ret{h}"
            vals = pd.to_numeric(g[col], errors="coerce").dropna()
            row[f"avg_ret{h}"] = vals.mean() * 100 if len(vals) else float("nan")
            row[f"hit{h}"] = (vals > 0).mean() * 100 if len(vals) else float("nan")
        out.append(row)
    base = {"scenario": "全样本基线", "n": total, "share_pct": 100.0}
    for h in HORIZONS:
        vals = pd.to_numeric(df[f"ret{h}"], errors="coerce").dropna()
        base[f"avg_ret{h}"] = vals.mean() * 100
        base[f"hit{h}"] = (vals > 0).mean() * 100
    out.append(base)
    return pd.DataFrame(out).sort_values("n", ascending=False)


def render_md(res: pd.DataFrame) -> str:
    lines = [
        "# 换手率×量比交叉（四条铁律）历史命中回测",
        "",
        "- 数据源：`data/warehouse.duckdb` daily_bars（沪深京 A 股，含北交所，120 日位置窗口）",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- 样本：{int(res[res['scenario'] == '全样本基线']['n'].iloc[0])} 条日线观测（stock×date）",
        "- 口径：`turnover_rate`（Baostock 覆盖）+ `volume_ratio`（当日量/前5日均量 shift1）+ 120 日高低位置",
        "- 收益：T+1/T+3/T+5 收盘相对收益（%）；命中率 = 正向收益占比",
        "",
        "| 场景 | 样本数 | 占比 | T+1均值 | T+3均值 | T+5均值 | T+1命中 | T+3命中 | T+5命中 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for _, r in res.iterrows():
        def f(v, suffix=""):
            return f"{v:.2f}{suffix}" if pd.notna(v) else "—"

        lines.append(
            f"| {r['scenario']} | {int(r['n']):,} | {f(r['share_pct'], '%')} | "
            f"{f(r['avg_ret1'], '%')} | {f(r['avg_ret3'], '%')} | {f(r['avg_ret5'], '%')} | "
            f"{f(r['hit1'], '%')} | {f(r['hit3'], '%')} | {f(r['hit5'], '%')} |"
        )
    lines.append("")
    lines.append("> 命中率相对全样本基线的增益见下（pp = 百分点）。")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(WAREHOUSE))
    ap.add_argument("--limit-stocks", type=int, default=None)
    ap.add_argument("--min-date", default=None)
    ap.add_argument("--write", default=None)
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"仓库不存在: {db_path}")
        return 1
    print(f"加载样本（limit_stocks={args.limit_stocks}, min_date={args.min_date}）...")
    df = load_samples(db_path, limit_stocks=args.limit_stocks, min_date=args.min_date)
    print(f"样本 {len(df):,} 行，开始分桶...")
    df = bucket(df)
    res = aggregate(df)
    md = render_md(res)
    print(md)
    if args.write:
        out = Path(args.write)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"\n已写入: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
