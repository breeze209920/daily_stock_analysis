# -*- coding: utf-8 -*-
"""新股票池（含北交所）范围一致性回归。

覆盖池子扩到沪深京之后各脚本的口径一致性：
- market_scan 候选清洗纳入北交所（与 _load_a_share_codes 口径一致，沪深京三市统一）；
- 换手率×量比四条铁律的回测样本覆盖沪深京三市（含北交所，仍排除 900xxx 沪 B 股）；
- generate_index_from_csv 的 akshare 输入路径必须按 ts_code 后缀写 market（否则北交所被标 CN）。
"""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from src.services.market_scan_service import _is_scan_candidate  # noqa: E402

BSE_CODES = ["430047", "830799", "870204", "880001", "920748"]
SH_SZ_CODES = ["600519", "601318", "000001", "002594", "300750", "688001"]


def test_scan_candidate_includes_bse() -> None:
    """沪深京三市统一进入扫描候选（北交所不再刻意剔除）。"""
    for code in [*SH_SZ_CODES, *BSE_CODES]:
        assert _is_scan_candidate(code) is True, code


def test_scan_candidate_rejects_non_code_text() -> None:
    """候选清洗仍要挡掉非代码字符，带后缀的合法代码字符保持通过。"""
    assert _is_scan_candidate("600000; DROP TABLE daily_bars") is False
    assert _is_scan_candidate("") is False
    assert _is_scan_candidate("000001.SZ") is True
    assert _is_scan_candidate("920748.BJ") is True  # 带后缀的北交所同样通过


def test_turnover_backtest_scope_covers_bse() -> None:
    """四条铁律的样本口径覆盖沪深京三市，仅排除 900xxx 沪 B 股。"""
    from backtest_turnover_volume_rules import A_SHARE_RE

    for code in [*SH_SZ_CODES, *BSE_CODES]:
        assert re.match(A_SHARE_RE, code), code
    for code in ["900901", "900906"]:
        assert re.match(A_SHARE_RE, code) is None, code


def test_akshare_index_input_marks_bse_market(tmp_path: Path) -> None:
    """akshare CSV 输入路径必须按 ts_code 后缀写 market，否则北交所被标成 CN。"""
    from generate_index_from_csv import load_akshare_data

    csv_path = tmp_path / "stock_basic_20260925.csv"
    fields = ["ts_code", "symbol", "name", "area", "industry", "list_date"]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerow({
            "ts_code": "920748.BJ", "symbol": "920748", "name": "示例北交所",
            "area": "", "industry": "", "list_date": "20240101",
        })
        writer.writerow({
            "ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行",
            "area": "", "industry": "", "list_date": "19910403",
        })

    stocks = load_akshare_data(tmp_path)

    assert {s["symbol"]: s["market"] for s in stocks} == {"920748": "BSE", "000001": "CN"}


@pytest.mark.parametrize("code,expected", [("920201", "BSE"), ("430047", "BSE"), ("600519", "CN")])
def test_akshare_input_market_matches_index_builder(code: str, expected: str) -> None:
    """akshare 路径解析出的 market 与 Tushare 路径（parse_stock_row）保持一致。"""
    from generate_index_from_csv import determine_market

    suffix = ".BJ" if expected == "BSE" else ".SH"
    assert determine_market(f"{code}{suffix}") == expected


# ----------------------------------------------------------------------
# 第二轮：量化/推荐链路与文本抽码的口径
# ----------------------------------------------------------------------
def test_market_quant_name_table_includes_bse(tmp_path: Path) -> None:
    """名称表必须收录北交所（索引里北交所 market 已是 BSE），否则名称退化为裸码、ST 过滤失效。"""
    from src.services.market_quant_service import _load_stock_names

    index = tmp_path / "stocks.index.json"
    index.write_text(
        json.dumps(
            [
                ["000001.SZ", "000001", "平安银行", "pinganyinhang", "payh", [], "CN", "stock", True, 100],
                ["920748.BJ", "920748", "示例北交所", "shilibj", "slbj", [], "BSE", "stock", True, 100],
                ["AAPL", "AAPL", "APPLE", "apple", "apple", [], "US", "stock", True, 100],
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    names = _load_stock_names(str(index))

    assert names["920748"] == "示例北交所"
    assert names["000001"] == "平安银行"
    assert "AAPL" not in names  # 非 A 股仍不收录


def test_risk_level_scales_with_board_limit() -> None:
    """风险等级阈值随板块日涨跌幅上限缩放：北交所 +12% 属正常波动，不应判成高风险。"""
    import pandas as pd

    from src.services.market_quant_service import _risk_level

    def row(code: str, change: float) -> "pd.Series":
        return pd.Series(
            {
                "code": code,
                "amount": 5e8,
                "volatility_20d": 1.0,
                "amplitude_pct": 5.0,
                "pct_chg": change,
            }
        )

    assert _risk_level(row("600519", 10.0), "贵州茅台") == "高"  # 主板 ±10%：+10% 已到顶
    assert _risk_level(row("920748", 12.0), "示例北交所") == "低"  # 北交所 ±30%：+12% 属正常


def test_news_code_patterns_cover_bse() -> None:
    """资讯抽码正则必须覆盖北交所（此前 [036] 前缀完全匹配不到 43/83/87/88/92）。"""
    from src.services.news_stock_link import _CODE_RE, _PREFIXED_CODE_RE

    assert _CODE_RE.findall("920748 与 430047 均涨停") == ["920748", "430047"]
    assert _PREFIXED_CODE_RE.findall("920748.BJ 领涨，600519.SH 跟涨") == [
        ("920748", "BJ"),
        ("600519", "SH"),
    ]


def test_screening_fallback_pattern_covers_bse_and_new_prefixes() -> None:
    """筛选兜底正则需覆盖北交所，并补齐此前漏掉的 301xxx / 605xxx / 689xxx。"""
    from src.services.screening_service import AGG_JSON_CODE_PATTERN

    for code in [
        "600519", "601318", "605100", "688001", "689009",
        "000001", "002594", "300750", "301686",
        "430047", "831010", "870204", "880001", "920748",
    ]:
        assert AGG_JSON_CODE_PATTERN.search(code), code


def test_image_extractor_strips_bj_suffix() -> None:
    """图片识股代码归一化需剥离 .BJ 后缀。"""
    from src.services.image_stock_extractor import _normalize_code

    assert _normalize_code("920748.BJ") == "920748"
    assert _normalize_code("600519.SH") == "600519"


def test_baostock_code_conversion_rejects_bse() -> None:
    """Baostock 无北交所行情：不得兜底成 sz.920xxx 假代码。"""
    from types import SimpleNamespace

    from data_provider.baostock_fetcher import BaostockFetcher
    from data_provider.base import DataFetchError

    with pytest.raises(DataFetchError):
        BaostockFetcher._convert_stock_code(SimpleNamespace(), "920748")

    assert BaostockFetcher._convert_stock_code(SimpleNamespace(), "600519") == "sh.600519"


def test_high_momentum_query_includes_bse(tmp_path: Path) -> None:
    """高动量直查覆盖沪深京三市（含北交所），仍挡掉 900xxx 沪 B 股。"""
    import duckdb

    from src.data.data_warehouse_sync import DataWarehouseSyncEngine

    db = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db))
    try:
        con.execute(
            "CREATE TABLE daily_bars (code VARCHAR, trade_date DATE, close DOUBLE, pct_chg DOUBLE, "
            "volume_ratio DOUBLE, amount DOUBLE, ma5 DOUBLE, ma10 DOUBLE, ma20 DOUBLE)"
        )
        con.executemany(
            "INSERT INTO daily_bars VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("600519", "2026-09-25", 10.0, 5.0, 2.0, 5e8, 9.0, 8.0, 7.0),
                ("920748", "2026-09-25", 10.0, 5.0, 2.0, 5e8, 9.0, 8.0, 7.0),
                ("900901", "2026-09-25", 10.0, 5.0, 2.0, 5e8, 9.0, 8.0, 7.0),
            ],
        )
    finally:
        con.close()

    df = DataWarehouseSyncEngine(str(db)).query_high_momentum_stocks(min_vol_ratio=1.5)

    assert df is not None
    assert sorted(df["code"]) == ["600519", "920748"]


def test_load_listing_elapsed_days_uses_real_listing_date(tmp_path: Path) -> None:
    """上市交易日数按「市场日历最大序号 - 上市日序号 + 1」计算，与仓库 K 线根数无关。"""
    import duckdb

    from src.services.market_stats_alignment import load_listing_elapsed_days

    db = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db))
    try:
        con.execute("CREATE TABLE market_calendar (ordinal INTEGER, trade_date DATE)")
        con.execute(
            "INSERT INTO market_calendar VALUES (1, DATE '2026-04-01'), (100, DATE '2026-09-03')"
        )
        con.execute(
            "CREATE TABLE stock_listing_dates "
            "(code VARCHAR, listing_date DATE, listing_ordinal INTEGER)"
        )
        con.execute(
            "INSERT INTO stock_listing_dates VALUES "
            "('301686', DATE '2026-09-03', 100), "   # 当日上市
            "('300009', DATE '2009-10-30', -4)"      # 早于仓库起点的老股（哨兵序号）
        )
    finally:
        con.close()

    con = duckdb.connect(str(db), read_only=True)
    try:
        elapsed = load_listing_elapsed_days(con)
    finally:
        con.close()

    assert elapsed["301686"] == 1  # 上市首日
    assert elapsed["300009"] == 105  # 哨兵序号 => 天数很大，不会被判成次新/无涨跌幅


def test_forward_adjustment_gap_threshold_is_15pct_for_a_share() -> None:
    """A 股复权缺口阈值应为 15%（get_market_for_stock 返回 "cn"，原写法 sh/sz/bj 永不命中）。"""
    from types import SimpleNamespace

    import pandas as pd

    from data_provider.base import BaseFetcher
    from src.core.trading_calendar import get_market_for_stock

    assert get_market_for_stock("600519") == "cn"  # 前提：A 股返回 cn 而非 sh/sz/bj

    def frame(code: str) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "code": [code, code],
                "date": [pd.Timestamp("2026-09-01"), pd.Timestamp("2026-09-02")],
                "open": [100.0, 80.0],
                "high": [100.0, 80.0],
                "low": [100.0, 80.0],
                "close": [100.0, 80.0],
                # 反推前收 = 80 / 0.95 = 84.21，与昨收 100 偏差 18.75%
                "pct_chg": [0.0, -5.0],
            }
        )

    stub = SimpleNamespace(name="stub")
    a_share = BaseFetcher._fix_forward_adjustment_gap(stub, frame("600519"))
    assert a_share.loc[0, "close"] != 100.0  # 18.75% > 15% -> 判定为复权缺口并修复

    overseas = BaseFetcher._fix_forward_adjustment_gap(stub, frame("AAPL"))
    assert overseas.loc[0, "close"] == 100.0  # 非 A 股仍按 30% 容忍度，不触发
