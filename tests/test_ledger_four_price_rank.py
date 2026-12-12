# -*- coding: utf-8 -*-
"""「四价强弱榜」的选股口径回归（不触网）。"""
from __future__ import annotations

import sqlite3

import pytest

from src.services import ledger_four_price_rank as rank_mod


@pytest.fixture(autouse=True)
def _isolate_full_price_file(tmp_path, monkeypatch):
    """默认隔离本机 ``data/next_day_four_price_all.json``。

    不隔离时，开发机上只要跑过全量四价，榜单就会把该文件并进样本——测试结果会随
    机器状态漂移。需要覆盖合并行为的用例自行把该环境变量指到临时文件。
    """
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(tmp_path / "missing_four_price.json"))


@pytest.fixture()
def ledger(tmp_path, monkeypatch):
    path = tmp_path / "ledger.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    rows = [
        # 目标日 10-19：涨幅递减（含一只"同一票两次写入"→ 只认最新那次）
        ("600001", "甲", "2026-10-19", "2026-10-16T20:31:00", 10.0, 10.1, 10.4, 9.8, 11.0, 3.0, 70.0, "engine", None, None, None, None),
        ("600002", "乙", "2026-10-19", "2026-10-16T20:31:00", 10.0, 10.0, 10.3, 9.7, 10.5, 3.0, 60.0, "engine", None, None, None, None),
        ("600003", "丙", "2026-10-19", "2026-10-16T20:31:00", 20.0, 20.0, 20.4, 19.5, 19.0, 4.0, 40.0, "engine", None, None, None, None),
        ("600004", "丁", "2026-10-19", "2026-10-16T20:31:00", 30.0, 30.0, 30.2, 29.0, 27.0, 4.0, 30.0, "engine", None, None, None, None),
        # 旧批次（应被淘汰）：同一只 600004 早前写过一个更乐观的价
        ("600004", "丁", "2026-10-19", "2026-10-16T18:00:00", 30.0, 30.0, 33.0, 29.0, 33.0, 4.0, 80.0, "engine", None, None, None, None),
        # 不可用行（应被剔除）
        ("600005", "戊", "2026-10-19", "2026-10-16T20:31:00", 0.0, 0.0, 0.0, 0.0, 0.0, None, None, "engine", "insufficient", None, None, None),
        ("600006", "己", "2026-10-19", "2026-10-16T20:31:00", 10.0, 10.0, 10.0, 9.0, 9.5, 2.0, None, "engine", "no_data", None, None, None),
        # 更早的目标日（默认不该被选进来）
        ("600007", "庚", "2026-10-16", "2026-10-15T20:31:00", 10.0, 10.0, 15.0, 9.0, 15.0, 5.0, 90.0, "engine", None, -1.0, 0.2, 0.1),
    ]
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    yield path


def test_rank_uses_latest_target_date_and_newest_cohort(ledger):
    out = rank_mod.rank()

    assert out["target_date"] == "2026-10-19"      # 默认取最新目标日，不混历史日
    assert out["cohort_size"] == 4                 # 5 行里去掉旧批次与两行不可用
    assert [it["stock_code"] for it in out["gainers"]][:2] == ["600001", "600002"]
    assert [it["stock_code"] for it in out["losers"]][:2] == ["600004", "600003"]
    # 600004 用的是**最新那批**的 27.0（-10%），不是旧批次的 33.0（+10%）
    assert out["losers"][0]["expected_close"] == 27.0
    assert out["losers"][0]["expected_pct"] == -10.0
    assert out["gainers"][0]["expected_pct"] == 10.0


def test_snapshot_cache_reuses_same_ledger_version_and_invalidates_on_write(ledger, monkeypatch):
    """同一版台账只解析一次；文件被写入后缓存必须失效并重新扫描。"""
    first = rank_mod.rank(limit=2, basis="prev_close")
    assert first["cohort_size"] == 4

    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        raise AssertionError("同一版本台账不应重复扫描")

    original = rank_mod._load_usable_rows
    monkeypatch.setattr(rank_mod, "_load_usable_rows", boom)
    cached = rank_mod.rank(limit=2, basis="open_to_close")
    assert cached["cohort_size"] == 4
    assert calls["n"] == 0
    # 只还原这一个补丁，保留 fixture 注入的台账路径
    monkeypatch.setattr(rank_mod, "_load_usable_rows", original)

    conn = sqlite3.connect(ledger)
    conn.execute(
        "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("600009", "壬", "2026-10-19", "2026-10-17T20:31:00", 10.0, 10.0, 10.2, 9.6, 10.8,
         3.0, 55.0, "engine", None, None, None, None),
    )
    conn.commit()
    conn.close()

    refreshed = rank_mod.rank(limit=2, basis="prev_close")
    assert refreshed["cohort_size"] == 5


def test_rank_limit_and_explicit_target_date(ledger):
    out = rank_mod.rank(target_date="2026-10-19", limit=1)
    assert len(out["gainers"]) == 1 and len(out["losers"]) == 1
    assert out["gainers"][0]["stock_code"] == "600001"
    assert out["losers"][0]["stock_code"] == "600004"
    # 显式回看历史目标日：只有一只有效行，且带上事后偏差
    old = rank_mod.rank(target_date="2026-10-16", limit=5)
    assert old["cohort_size"] == 1
    assert old["gainers"][0]["dev_close_pct"] == -1.0


def test_rank_fails_open_when_ledger_missing(monkeypatch, tmp_path):
    """库文件不存在 → 失败降级，且语义码必须是「尚未生成」而不是笼统的读取失败。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "missing.db"))
    out = rank_mod.rank()
    assert out["cohort_size"] == 0 and out["gainers"] == [] and "error" in out
    assert out["error_code"] == rank_mod.LEDGER_MISSING
    assert rank_mod._classify_ledger_error(FileNotFoundError("x")) == rank_mod.LEDGER_MISSING


def _accuracy_ledger(tmp_path, monkeypatch):
    """最近 3 期精度摘要用的台账：3 个最新目标日 + 1 个窗口外日期。"""
    path = tmp_path / "recent_accuracy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL,
            actual_close REAL, range_low REAL, range_high REAL, actual_quality_reason TEXT
        );
        """
    )
    columns = (
        "stock_code, stock_name, target_date, predicted_at, anchor_close,"
        " pred_open, pred_high, pred_low, pred_close, model_raw_amplitude_pct, prob_up,"
        " engine_tier, unavailable_reason, dev_close_pct, dev_high_pct, dev_low_pct,"
        " actual_close, range_low, range_high, actual_quality_reason"
    )
    rows = [
        # 10-21：最新一批还没回填实际值 → 待核对
        ("600001", "甲", "2026-10-21", "2026-10-20T20:31:00", 10.0, 10.0, 10.5, 9.5, 10.0,
         3.0, 70.0, "engine", None, None, None, None, None, 9.5, 10.5, None),
        # 10-20：预测 10 / 实际 10.05（-0.50%）→ 精准，且落在区间内
        ("600001", "甲", "2026-10-20", "2026-10-19T20:31:00", 10.0, 10.0, 10.2, 9.9, 10.0,
         3.0, 70.0, "engine", None, -0.498, None, None, 10.05, 9.9, 10.2, None),
        # 10-19：预测 10 / 实际 9.0（+11.11%）→ 错误，且落在区间外
        ("600001", "甲", "2026-10-19", "2026-10-18T20:31:00", 10.0, 10.0, 10.5, 9.5, 10.0,
         3.0, 70.0, "engine", None, 11.111, None, None, 9.0, 9.5, 10.5, None),
        # 10-18：窗口外，不应进入最近 3 期
        ("600001", "甲", "2026-10-18", "2026-10-17T20:31:00", 10.0, 10.0, 10.5, 9.5, 10.0,
         3.0, 70.0, "engine", None, -0.1, None, None, 10.01, 9.5, 10.5, None),
        # 只有最新一批，历史两个目标日无记录：periods 仍按全市场 3 期口径
        ("600002", "乙", "2026-10-21", "2026-10-20T20:31:00", 20.0, 20.0, 20.5, 19.5, 20.0,
         3.0, 60.0, "engine", None, None, None, None, None, 19.5, 20.5, None),
    ]
    conn.executemany(f"INSERT INTO next_day_forecasts ({columns}) VALUES ({','.join('?' * 20)})", rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    return path


def test_recent_accuracy_summarizes_latest_three_target_days(tmp_path, monkeypatch):
    _accuracy_ledger(tmp_path, monkeypatch)
    from src.services.kronos.next_day_ledger import recent_accuracy_by_code

    item = recent_accuracy_by_code(["600001"])["600001"]
    assert item["periods"] == 3
    assert item["target_dates"] == ["2026-10-21", "2026-10-20", "2026-10-19"]
    assert item["pending"] == 1
    assert item["verified"] == 2
    assert item["grades"] == {"精准": 1, "标准": 0, "偏离": 0, "错误": 1}
    assert item["mape_close_pct"] == pytest.approx((0.498 + 11.111) / 2, abs=0.01)
    assert item["hit_1pct"] == 50.0
    assert item["range_coverage_pct"] == 50.0
    # 窗口内只有最新一批的票：仍标 3 期，未记录的两个目标日不算待核对
    only_latest = recent_accuracy_by_code(["600002"])["600002"]
    assert only_latest["periods"] == 3 and only_latest["pending"] == 1
    assert only_latest["verified"] == 0 and only_latest["mape_close_pct"] is None


def _high_accuracy_ledger(tmp_path, monkeypatch):
    """高精度过滤用台账：3 只梯度不同的票 + 1 只样本不足的票，同一 3 个目标日。

    预测收盘与锚点都取 10.0（中性死区），因此定级只看收盘偏离：
      · 600011：0.5% / 0.5% / 2% → 精准 / 精准 / 标准 → 准确率 100%、精准率 66.7%
      · 600012：2% × 3 → 标准 ×3 → 准确率 100%、精准率 0%（幅度可用但从不「精准」）
      · 600013：0.5% / 10% / 10% → 精准 / 错误 / 错误 → 两个率都只有 33.3%
      · 600014：仅 1 期可核对 → 样本不足
    """
    path = tmp_path / "high_accuracy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL,
            actual_close REAL, range_low REAL, range_high REAL, actual_quality_reason TEXT
        );
        """
    )
    columns = (
        "stock_code, stock_name, target_date, predicted_at, anchor_close,"
        " pred_open, pred_high, pred_low, pred_close, model_raw_amplitude_pct, prob_up,"
        " engine_tier, unavailable_reason, dev_close_pct, dev_high_pct, dev_low_pct,"
        " actual_close, range_low, range_high, actual_quality_reason"
    )

    def row(code: str, day: str, actual: float) -> tuple:
        return (
            code, code, day, f"{day}T20:31:00", 10.0, 10.0, 10.5, 9.5, 10.0,
            3.0, 70.0, "engine", None, (actual - 10.0) / 10.0 * 100.0, None, None,
            actual, 9.5, 10.5, None,
        )

    days = ("2026-10-21", "2026-10-20", "2026-10-19")
    rows = [
        row("600011", days[0], 9.95), row("600011", days[1], 9.95), row("600011", days[2], 10.2),
        row("600012", days[0], 10.2), row("600012", days[1], 10.2), row("600012", days[2], 10.2),
        row("600013", days[0], 9.95), row("600013", days[1], 11.0), row("600013", days[2], 11.0),
        row("600014", days[0], 9.95),
    ]
    conn.executemany(f"INSERT INTO next_day_forecasts ({columns}) VALUES ({','.join('?' * 20)})", rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    return path


def test_rank_high_accuracy_filters_full_pool(tmp_path, monkeypatch):
    """accuracy=high：在全量样本上判「近 3 期准确率 + 精准率」，而不是只筛榜单前 N。"""
    _high_accuracy_ledger(tmp_path, monkeypatch)

    out = rank_mod.rank(target_date="2026-10-21", limit=5, accuracy="high")

    assert out["accuracy"] == "high"
    assert out["accuracy_rule"] == rank_mod.HIGH_ACCURACY_RULE
    # 只有 600011 同时满足「已核对 ≥2 期 + 准确率 ≥2/3 + 精准率 ≥1/2」
    assert {it["stock_code"] for it in (*out["gainers"], *out["losers"])} == {"600011"}
    assert out["accuracy_filtered_size"] == 1
    assert out["accuracy_excluded"] == 3
    # ranked_size / stats 仍是**未过滤**的全量口径：名次与「全市场分布」不能偷偷变成子集
    assert out["ranked_size"] == 4
    assert out["stats"]["n"] == 4
    assert out["gainers"][0]["recent_accuracy"]["grades"] == {"精准": 2, "标准": 1, "偏离": 0, "错误": 0}

    base = rank_mod.rank(target_date="2026-10-21", limit=5)
    assert base["accuracy"] == "all"
    assert {it["stock_code"] for it in (*base["gainers"], *base["losers"])} == {
        "600011", "600012", "600013", "600014",
    }
    assert base["accuracy_filtered_size"] == 4


def test_rank_attaches_recent_accuracy_to_each_row(tmp_path, monkeypatch):
    _accuracy_ledger(tmp_path, monkeypatch)
    out = rank_mod.rank(target_date="2026-10-20", limit=5)

    assert out["gainers"][0]["stock_code"] == "600001"
    acc = out["gainers"][0]["recent_accuracy"]
    # 以榜单目标日为锚点向前取 3 期：不会把更新的 10-21 盘中批次算进来
    assert acc["target_dates"] == ["2026-10-20", "2026-10-19", "2026-10-18"]
    assert acc["periods"] == 3 and acc["verified"] == 3
    assert acc["grades"]["精准"] == 2 and acc["grades"]["错误"] == 1


def test_rank_reports_missing_when_schema_not_initialized(monkeypatch, tmp_path):
    """文件在但表还没建（空库）→ 同样属于「尚未生成」，不能落到读取失败。"""
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(empty))
    out = rank_mod.rank()
    assert out["error_code"] == rank_mod.LEDGER_MISSING
    assert out["cohort_size"] == 0


def test_export_rows_returns_full_cohort_with_board_caliber(ledger):
    """导出全量：与榜单**同一段 SQL / 同一个字段映射**，只是不再受 limit=50 限制。"""
    out = rank_mod.export_rows()

    assert out["target_date"] == "2026-10-19"
    assert out["cohort_size"] == 4
    assert [it["stock_code"] for it in out["rows"]] == ["600001", "600002", "600003", "600004"]
    assert out["rows"][0]["expected_pct"] == 10.0          # 涨幅从高到低
    assert out["rows"][-1]["expected_pct"] == -10.0
    # 与榜单逐字段一致：同一口径，不能"导出用另一套算法"
    board = rank_mod.rank(limit=50)
    assert out["rows"][0] == board["gainers"][0]
    assert out["rows"][-1] == board["losers"][0]
    assert out["as_of"] == board["as_of"] == "2026-10-16T20:31:00"


def test_export_rows_fails_open_when_ledger_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "missing.db"))
    out = rank_mod.export_rows()
    assert out["cohort_size"] == 0 and out["rows"] == [] and "error" in out
    assert out["error_code"] == rank_mod.LEDGER_MISSING


def test_rank_reports_corrupt_ledger(monkeypatch, tmp_path):
    """文件损坏 → 必须与「尚未生成」区分开，前端才能提示排查而不是等自动刷新。"""
    bad = tmp_path / "corrupt.db"
    bad.write_bytes(b"this is definitely not a sqlite database")
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(bad))
    out = rank_mod.rank()
    assert out["error_code"] == rank_mod.LEDGER_CORRUPT
    assert out["cohort_size"] == 0


def test_render_csv_covers_every_exported_row(ledger):
    rows = rank_mod.export_rows()["rows"]
    lines = rank_mod.render_csv(rows).strip().splitlines()

    assert lines[0].split(",")[:5] == [
        "stock_code", "stock_name", "target_date", "predicted_at", "engine_tier",
    ]
    assert len(lines) == 1 + len(rows)
    assert lines[1].split(",")[0] == "600001"
    assert lines[1].split(",")[10] == "10.0"               # expected_pct 列
    # 开→收 / 低→收 独立成列，导出后可在 Excel 里分别排序复核
    columns = lines[0].split(",")
    assert columns[11] == "open_to_close_pct"
    assert columns[12] == "low_to_close_pct"


def test_export_rows_supports_independent_basis_sorting(ledger):
    """导出支持三种排序口径；开→收 / 低→收 两列同时存在，互不覆盖。"""
    out = rank_mod.export_rows(basis="low_to_close")

    assert out["basis"] == "low_to_close"
    assert out["cohort_size"] == 4
    low_values = [it["low_to_close_pct"] for it in out["rows"]]
    assert low_values == sorted(low_values, reverse=True)
    top = out["rows"][0]
    assert top["stock_code"] == "600001"
    assert top["low_to_close_pct"] == pytest.approx(12.24, abs=1e-2)
    assert top["open_to_close_pct"] == pytest.approx(8.91, abs=1e-2)

    # 同一份全量样本，仅排序键不同
    open_out = rank_mod.export_rows(basis="open_to_close")
    assert open_out["basis"] == "open_to_close"
    assert open_out["cohort_size"] == out["cohort_size"]
    assert [it["open_to_close_pct"] for it in open_out["rows"]] == sorted(
        [it["open_to_close_pct"] for it in open_out["rows"]], reverse=True,
    )


def test_csv_endpoint_streams_full_board_as_attachment(ledger):
    """``GET /jiayi-score/four-price-rank.csv``：全量 + BOM + 附件文件名（同 next-day-history.csv）。"""
    import asyncio

    from api.v1.endpoints import jiayi_score as ep

    response = asyncio.run(ep.export_four_price_rank_csv(target_date=None))

    body = response.body.decode("utf-8")
    assert response.media_type == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        'attachment; filename="four_price_rank_2026-10-19.csv"'
    )
    assert body.startswith("\ufeff")                      # Excel 直接打开不乱码
    assert len(body.strip().splitlines()) == 5            # 表头 + 4 只全量

    # 导出排序口径可切换，且与列表接口共用同一份全量样本
    low = asyncio.run(ep.export_four_price_rank_csv(target_date=None, basis="low_to_close"))
    assert low.status_code == 200
    assert len(low.body.decode("utf-8").strip().splitlines()) == 5


def test_self_check_quantifies_sample_and_ledger(ledger, monkeypatch):
    """自检块：逐条给出 level + 可读细节，且不受真实时钟影响（冻结 now）。"""
    import datetime as dt

    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 10, 16, 21, 30, 0))
    out = rank_mod.rank()
    sc = out["self_check"]

    assert sc["status"] == "fail"                 # 样本 4 只 << 下限 4000，必须判 fail
    # 该 fixture 全是引擎档：概率/振幅"无从核验"→ 字段完整性记 warn（而不是误报缺失率）
    assert sc["summary"] == "10 项：8 通过 / 1 告警 / 1 未通过"
    # 样本量按**可用票**统计（与 rank 的 cohort_size 同义），不可用的 600005/600006 不算
    assert sc["cohort_size"] == 4 and sc["raw_rows"] == 7
    assert sc["usable_rows"] == 5          # 600004 两次写入都可用，计入行数（排名只认最新一次）
    assert sc["prev_target_date"] == "2026-10-16" and sc["prev_cohort_size"] == 1

    by_key = {c["key"]: c for c in sc["checks"]}
    assert set(by_key) == {
        "cohort", "sequence", "freshness", "span", "dedupe",
        "fields", "path", "price", "extreme", "tier",
    }
    assert by_key["cohort"]["level"] == "fail" and "低于下限" in by_key["cohort"]["detail"]
    assert by_key["sequence"]["level"] == "ok" and "未晚于目标日 2026-10-19" in by_key["sequence"]["detail"]
    assert by_key["freshness"]["level"] == "ok" and "1.0 小时" in by_key["freshness"]["detail"]
    assert by_key["span"]["level"] == "ok"        # 18:00 → 20:31 = 2.5h，未超 12h
    assert by_key["dedupe"]["level"] == "ok" and "原始 7 行 → 去重 6 只" in by_key["dedupe"]["detail"]
    assert by_key["fields"]["level"] == "warn" and "没有面板档" in by_key["fields"]["detail"]
    # 开收/低收完整性：以全量可用行为基数，fixture 里开盘/最低价齐全 → ok
    assert by_key["path"]["level"] == "ok"
    assert "全量 5 行" in by_key["path"]["detail"]
    assert "预测开盘缺失 0 只" in by_key["path"]["detail"]
    assert "预测最低缺失 0 只" in by_key["path"]["detail"]
    assert by_key["price"]["level"] == "ok"       # 锚定价 <1 元的行不可用，已被剔除
    assert by_key["extreme"]["level"] == "ok"
    assert "引擎档 5 只" in by_key["tier"]["detail"]
    assert all(c["label"] and c["detail"] for c in sc["checks"])


def test_self_check_freshness_ignores_weekend_gap(ledger, monkeypatch):
    """周五收盘后写入、周一开盘前查看：跨周末不算台账过期。"""
    import datetime as dt

    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 10, 18, 20, 0, 0))
    sc = rank_mod.rank()["self_check"]
    freshness = {c["key"]: c for c in sc["checks"]}["freshness"]

    assert freshness["level"] == "ok"
    assert "无缺失交易日" in freshness["detail"]
    assert "跨非交易日" in freshness["detail"]


def _anchor_ledger(tmp_path, monkeypatch, rows):
    """带 ``as_of_date`` 的台账 fixture：写入跨度判定需要锚点日。"""
    path = tmp_path / "anchor.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, as_of_date TEXT, target_date TEXT,
            predicted_at TEXT, anchor_close REAL, pred_open REAL, pred_high REAL,
            pred_low REAL, pred_close REAL, model_raw_amplitude_pct REAL, prob_up REAL,
            engine_tier TEXT, unavailable_reason TEXT, dev_close_pct REAL, dev_high_pct REAL,
            dev_low_pct REAL
        );
        """
    )
    conn.executemany(
        "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))


def test_self_check_write_span_tolerates_two_pipelines_with_same_anchor(tmp_path, monkeypatch):
    """引擎档晚间写入 + 面板档隔天上午写入：相隔 19.1h，但锚点日一致 → 不应告警。

    线上 2026-10-30→10-31 的「写入跨度 19.1 小时」就是这种正常的多链路分批写入。
    """
    import datetime as dt

    _anchor_ledger(tmp_path, monkeypatch, [
        ("600101", "面板甲", "2026-10-30", "2026-11-02", "2026-10-30T15:03:00",
         10.0, 10.1, 10.4, 9.8, 10.6, 3.0, 70.0, "kronos", None, None, None, None),
        ("600102", "引擎乙", "2026-10-30", "2026-11-02", "2026-10-31T10:07:00",
         12.0, 12.1, 12.4, 11.8, 12.3, 3.0, None, "engine", None, None, None, None),
    ])
    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 10, 31, 11, 37, 0))

    span = {c["key"]: c for c in rank_mod.rank()["self_check"]["checks"]}["span"]
    assert span["level"] == "ok"
    assert "19.1 小时" in span["detail"]
    assert "锚点日一致 2026-10-30" in span["detail"]


def test_self_check_write_span_warns_on_mixed_anchor_days(tmp_path, monkeypatch):
    """同一目标日混入两个锚点日 → 排名基准不一致，必须告警。"""
    _anchor_ledger(tmp_path, monkeypatch, [
        ("600201", "新锚甲", "2026-10-30", "2026-11-02", "2026-10-30T19:10:00",
         10.0, 10.1, 10.4, 9.8, 10.6, 3.0, None, "engine", None, None, None, None),
        ("600202", "旧锚乙", "2026-10-29", "2026-11-02", "2026-10-30T15:09:41",
         20.0, 20.1, 20.4, 19.8, 20.6, 3.0, 60.0, "kronos", None, None, None, None),
    ])

    span = {c["key"]: c for c in rank_mod.rank()["self_check"]["checks"]}["span"]
    assert span["level"] == "warn"
    assert "混入 2 个锚点日" in span["detail"]
    assert "2026-10-30（1 只）、2026-10-29（1 只）" in span["detail"]


def test_self_check_sequence_allows_same_day_write(tmp_path, monkeypatch):
    """跨零点完成的全市场批次仍是有效预测：写入日 = 目标日不应误报。"""
    import datetime as dt

    _anchor_ledger(tmp_path, monkeypatch, [
        ("600301", "前日写入", "2026-11-12", "2026-11-13", "2026-11-12T15:00:05",
         10.0, 10.1, 10.4, 9.8, 10.6, 3.0, None, "engine", None, None, None, None),
        ("600302", "零点写入", "2026-11-12", "2026-11-13", "2026-11-13T00:21:36",
         12.0, 12.1, 12.4, 11.8, 12.3, 3.0, None, "engine", None, None, None, None),
    ])
    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 11, 13, 3, 46, 0))

    sequence = {c["key"]: c for c in rank_mod.rank()["self_check"]["checks"]}["sequence"]
    assert sequence["level"] == "ok"
    assert "2026-11-12 → 2026-11-13" in sequence["detail"]
    assert "未晚于目标日 2026-11-13" in sequence["detail"]


def test_self_check_sequence_rejects_write_after_target_day(tmp_path, monkeypatch):
    """真正需要拦截的是目标日已过才写入的事后补写批次。"""
    import datetime as dt

    _anchor_ledger(tmp_path, monkeypatch, [
        ("600303", "事后补写", "2026-11-12", "2026-11-13", "2026-11-14T00:21:36",
         10.0, 10.1, 10.4, 9.8, 10.6, 3.0, None, "engine", None, None, None, None),
    ])
    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 11, 14, 3, 46, 0))

    sequence = {c["key"]: c for c in rank_mod.rank()["self_check"]["checks"]}["sequence"]
    assert sequence["level"] == "fail"
    assert "晚于目标日 2026-11-13" in sequence["detail"]
    assert "事后补写" in sequence["detail"]


def test_self_check_field_completeness_is_tier_aware(tmp_path, monkeypatch):
    """概率/振幅只有面板档(kronos)会写：缺失率必须在"应该有的那一档"里算。

    否则引擎档几千行会把缺失率顶到 98%，自检天天误报（2026-10-16 上线首日实测踩到）。
    """
    import datetime as dt

    path = tmp_path / "tier.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    base = ("2026-10-19", "2026-10-16T20:31:00", 10.0, 10.0, 10.5, 9.8, 10.4)
    rows = [
        # 面板档 ×2：一只齐全、一只缺概率（缺 50% → 应判 fail）
        ("600101", "面板甲", *base, 4.0, 80.0, "kronos", None, None, None, None),
        ("600102", "面板乙", *base, 4.0, None, "kronos", None, None, None, None),
        # 引擎档 ×3：按设计不写概率/振幅，不应影响判定
        ("600201", "引擎甲", *base, None, None, "engine", None, None, None, None),
        ("600202", "引擎乙", *base, None, None, "engine", None, None, None, None),
        ("600203", "引擎丙", *base, None, None, "engine", None, None, None, None),
    ]
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 10, 16, 21, 30, 0))

    sc = rank_mod.rank()["self_check"]
    by_key = {c["key"]: c for c in sc["checks"]}
    assert sc["usable_rows"] == 5 and by_key["tier"]["detail"].count("面板档 2 只") == 1
    assert by_key["fields"]["level"] == "fail"
    assert "面板档(kronos) 2 只：概率缺失 50.0%" in by_key["fields"]["detail"]
    assert "引擎档 3 只按设计不写这两项" in by_key["fields"]["detail"]


def test_self_check_fails_loudly_on_empty_ledger(tmp_path, monkeypatch):
    """台账为空时不能静默：自检必须直接给出 fail 与原因。"""
    path = tmp_path / "empty.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))

    out = rank_mod.rank()
    assert out["gainers"] == [] and out["losers"] == []
    assert out["self_check"]["status"] == "fail"
    assert "台账为空" in out["self_check"]["summary"]


@pytest.fixture()
def ledger_with_index_and_fallback(tmp_path, monkeypatch):
    """台账里混进"非个股代码"（指数）与"兜底档"（没有量化快照的次新/北交所）时该怎么算。"""
    path = tmp_path / "ledger_mixed.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    rows = [
        # 正常引擎档
        ("600001", "甲", "2026-10-19", "2026-10-16T19:42:00", 10.0, 10.0, 10.3, 9.8, 10.2, 3.0, None, "engine", None, None, None, None),
        # 指数：有预测、但不是个股，不该进榜、也不该计入样本
        ("SH000001", "上证指数", "2026-10-19", "2026-10-16T19:42:00", 3000.0, 3000.0, 3020.0, 2990.0, 3018.0, 1.0, None, "kronos", None, None, None, None),
        # 兜底档：跌得最凶，但连量化快照都没有
        ("301697", "贝特利", "2026-10-19", "2026-10-16T19:07:00", 22.74, 22.0, 23.0, 19.5, 19.54, None, None, "fallback", None, None, None, None),
    ]
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    yield path


def test_rank_skips_non_stock_codes(ledger_with_index_and_fallback):
    """`SH000001` 这类指数代码不算候选：不进榜、也不进样本量（否则会污染档位统计）。"""
    out = rank_mod.rank(limit=5)

    assert out["cohort_size"] == 2                       # 引擎档 1 + 兜底档 1，指数不算
    codes = [it["stock_code"] for it in out["gainers"] + out["losers"]]
    assert "SH000001" not in codes
    assert out["self_check"]["cohort_size"] == 2          # 自检与榜单同一口径

    exported = rank_mod.export_rows()
    assert "SH000001" not in [it["stock_code"] for it in exported["rows"]]


def test_rank_strict_tier_excludes_fallback_rows(ledger_with_index_and_fallback):
    """`tier=strict`：兜底/未标档不进榜，并回报被排除的只数（前端据此说明"为什么少了几行"）。"""
    loose = rank_mod.rank(limit=5)
    assert loose["tier"] == "all"
    assert loose["excluded_fallback"] == 1
    # 默认兜底档照收（小样本里 gainers/losers 会重叠，这里只断言"它在里面"）
    assert "301697" in [it["stock_code"] for it in loose["losers"]]
    strict = rank_mod.rank(limit=5, tier="strict")
    assert strict["tier"] == "strict"
    assert strict["cohort_size"] == 1
    assert [it["stock_code"] for it in strict["gainers"]] == ["600001"]
    # 兜底档被剔除（样本只剩一只时 gainers/losers 会重叠，这里只看"谁不在"）
    assert "301697" not in [it["stock_code"] for it in strict["gainers"] + strict["losers"]]
    assert strict["excluded_fallback"] == 1

    strict_export = rank_mod.export_rows(tier="strict")
    assert [it["stock_code"] for it in strict_export["rows"]] == ["600001"]
    assert strict_export["tier"] == "strict"
    # 非法的档位值一律回落到 all（不做静默过滤）
    assert rank_mod.rank(tier="engine")["tier"] == "all"


def test_csv_endpoint_passes_tier_filter(ledger_with_index_and_fallback):
    import asyncio

    from api.v1.endpoints import jiayi_score as ep

    response = asyncio.run(ep.export_four_price_rank_csv(target_date=None, tier="strict"))
    body = response.body.decode("utf-8")

    assert len(body.strip().splitlines()) == 2            # 表头 + 引擎档 1 只
    assert "600001" in body and "301697" not in body


def _write_ledger(path, rows):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE next_day_forecasts (
            stock_code TEXT, stock_name TEXT, target_date TEXT, predicted_at TEXT,
            anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
            model_raw_amplitude_pct REAL, prob_up REAL, engine_tier TEXT, unavailable_reason TEXT,
            dev_close_pct REAL, dev_high_pct REAL, dev_low_pct REAL
        );
        """
    )
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()


def test_rank_basis_matches_displayed_column(tmp_path, monkeypatch):
    """排名口径必须与展示列一致：开→收 榜不能按前收→收 排序。

    构造两只票，让两种口径的首名相反：
      · 600101：前收→收 +2%，开→收 +10%（低开高走）
      · 600102：前收→收 +9%，开→收 +1%（高开整理）
    """
    path = tmp_path / "basis.db"
    _write_ledger(path, [
        ("600101", "低开高走", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 9.3, 10.3, 9.2, 10.2, 3.0, 60.0, "engine", None, None, None, None),
        ("600102", "高开整理", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.8, 11.0, 10.7, 10.9, 3.0, 70.0, "engine", None, None, None, None),
    ])
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))

    prev = rank_mod.rank(limit=2, basis="prev_close")
    assert prev["basis"] == "prev_close"
    assert [it["stock_code"] for it in prev["gainers"]] == ["600102", "600101"]

    day = rank_mod.rank(limit=2, basis="open_to_close")
    assert day["basis"] == "open_to_close"
    assert [it["stock_code"] for it in day["gainers"]] == ["600101", "600102"]
    assert day["gainers"][0]["open_to_close_pct"] == 9.68
    # 非法口径回落到默认，不静默改成别的排序
    assert rank_mod.rank(basis="whatever")["basis"] == "prev_close"


def test_rank_composite_percentiles_are_comparable_across_bases(tmp_path, monkeypatch):
    """综合口径：三口径各自全量百分位等权平均，名次跨口径可比（同一把尺子）。

    构造三只票，让每条原始口径的强弱顺序都不同（n=3 时百分位 = 83.33 / 50 / 16.67）：
      · 600101：前收→收最强、开→收居中、低→收最弱 → 综合 (83.33+50+16.67)/3 = 50.00
      · 600102：开→收与低→收都最强、前收→收居中 → 综合 (50+83.33+83.33)/3 = 72.22
      · 600103：前收→收最弱、开→收最弱、低→收居中 → 综合 (16.67+16.67+50)/3 = 27.78
    综合排序应为 600102 → 600101 → 600103，与任何单一原始口径的排序都不同。
    """
    path = tmp_path / "composite.db"
    _write_ledger(path, [
        # code, name, target, predicted_at, anchor, open, high, low, close, amp, prob, tier...
        ("600101", "前收最强", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.89, 11.1, 10.88, 11.0, 3.0, 60.0, "engine", None, None, None, None),
        ("600102", "日内最强", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.0, 10.6, 9.9, 10.5, 3.0, 60.0, "engine", None, None, None, None),
        ("600103", "两头最弱", "2026-10-19", "2026-10-16T20:31:00",
         10.0, 10.1, 10.3, 10.05, 10.2, 3.0, 60.0, "engine", None, None, None, None),
    ])
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))

    out = rank_mod.rank(limit=3, basis="composite")

    assert out["basis"] == "composite"
    assert out["basis_sizes"] == {"prev_close": 3, "open_to_close": 3, "low_to_close": 3}
    assert [it["stock_code"] for it in out["gainers"]] == ["600102", "600101", "600103"]
    assert [it["composite_score"] for it in out["gainers"]] == [72.22, 50.0, 27.78]
    assert [it["composite_rank"] for it in out["gainers"]] == [1, 2, 3]
    # 同一行同时带三口径分位：这才是"跨口径可比较"的依据，而不是各自重算名次
    by_code = {it["stock_code"]: it for it in out["gainers"]}
    assert by_code["600101"]["pct_prev_close"] == 83.33
    assert by_code["600101"]["pct_open_to_close"] == 50.0
    assert by_code["600101"]["pct_low_to_close"] == 16.67
    assert out["stats"]["basis"] == "composite"
    assert out["stats"]["median_pct"] == 50.0

    # 导出与榜单同源：按综合名次降序，并带综合列，便于在表格里复核
    exported = rank_mod.export_rows(basis="composite")
    assert [row["stock_code"] for row in exported["rows"]] == ["600102", "600101", "600103"]
    assert exported["rows"][0]["composite_rank"] == 1
    assert exported["basis_sizes"] == {"prev_close": 3, "open_to_close": 3, "low_to_close": 3}


def test_self_check_reports_open_low_coverage(tmp_path, monkeypatch):
    """开→收 / 低→收 的覆盖率必须在全量可用行上核验；缺失要给 warn。"""
    import datetime as dt

    path = tmp_path / "path.db"
    rows = []
    # 10 只用开启盘价；其中 1 只缺预测开盘 → 10% 缺失，超过 5% 阈值判 fail
    for index in range(10):
        code = f"6002{index:02d}"
        pred_open = None if index == 0 else 10.0 + index
        rows.append((code, "样本", "2026-10-19", "2026-10-16T20:31:00",
                     10.0, pred_open, 11.0, 9.0, 10.5, 3.0, 60.0, "engine", None, None, None, None))
    _write_ledger(path, rows)
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    monkeypatch.setattr(rank_mod, "_now", lambda: dt.datetime(2026, 10, 16, 21, 30, 0))

    sc = rank_mod.rank()["self_check"]
    path_check = {c["key"]: c for c in sc["checks"]}["path"]

    assert path_check["level"] == "fail"
    assert "全量 10 行" in path_check["detail"]
    assert "预测开盘缺失 1 只（10.00%）" in path_check["detail"]
    assert "预测最低缺失 0 只（0.00%）" in path_check["detail"]

    # 缺开盘价的那只无法参与开→收排名，必须从榜单里排除，而不是当成 0% 挤进榜尾
    out = rank_mod.rank(basis="open_to_close", limit=10)
    assert out["cohort_size"] == 10
    assert out["ranked_size"] == 9
    assert "600200" not in [it["stock_code"] for it in out["gainers"] + out["losers"]]


def test_rank_merges_full_price_file_when_ledger_is_partial(ledger, monkeypatch, tmp_path):
    """台账只写了零头时，榜单必须并入全量四价文件（台账优先），否则样本凭空缩水。

    2026-10-28 实测：全量文件覆盖 5000+ 只，台账最新目标日只有 10 只；只读台账时
    涨跌 TOP10 其实是在 10 只里排名，谈不上"全量"。
    """
    import json

    full = tmp_path / "four_price_all.json"
    full.write_text(json.dumps({
        "generated_at": "2026-10-16T20:35:00",
        "items": {
            # 文件新增的两只（台账里没有）
            "600010": {"code": "600010", "name": "新甲", "open": 10.0, "high": 10.4,
                       "low": 9.9, "close": 10.3, "prev_close": 10.0, "source": "engine",
                       "target_date": "2026-10-19", "as_of_date": "2026-10-16"},
            "600011": {"code": "600011", "name": "新乙", "open": 10.0, "high": 9.9,
                       "low": 8.8, "close": 8.9, "prev_close": 10.0, "source": "engine",
                       "target_date": "2026-10-19", "as_of_date": "2026-10-16"},
            # 与台账重复：必须保留台账那份（11.0 / +10%），不能被文件的 9.9 覆盖
            "600001": {"code": "600001", "name": "甲(文件)", "open": 9.9, "high": 10.4,
                       "low": 9.8, "close": 9.9, "prev_close": 10.0, "source": "engine",
                       "target_date": "2026-10-19", "as_of_date": "2026-10-16"},
            # 目标日不匹配：绝不能混进当日排名
            "600012": {"code": "600012", "name": "隔日", "open": 10.0, "high": 12.0,
                       "low": 9.0, "close": 11.0, "prev_close": 10.0, "source": "engine",
                       "target_date": "2026-10-20", "as_of_date": "2026-10-16"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(full))

    out = rank_mod.rank(limit=10)

    assert out["target_date"] == "2026-10-19"
    assert out["cohort_source"] == "ledger+full"
    assert out["file_cohort_size"] == 2
    assert out["cohort_size"] == 6                   # 台账 4 只 + 文件补齐 2 只
    codes = [it["stock_code"] for it in out["gainers"] + out["losers"]]
    assert "600012" not in codes                       # 目标日不匹配的票被挡在外面
    # 台账优先：600001 仍是台账的 +10%（11.0），不是文件里的 9.9（-1%）
    by_code = {it["stock_code"]: it for it in out["gainers"]}
    assert by_code["600001"]["expected_close"] == 11.0
    assert by_code["600010"]["expected_pct"] == 3.0
    # 跌幅榜第一来自全量文件补齐的票（台账里没有它，之前会漏掉）
    assert out["losers"][0]["stock_code"] == "600011"
    assert out["losers"][0]["expected_pct"] == -11.0

    sc = out["self_check"]
    assert sc["cohort_size"] == 6
    assert (sc["ledger_cohort_size"], sc["file_cohort_size"]) == (4, 2)
    coverage = {c["key"]: c for c in sc["checks"]}["coverage"]
    assert coverage["level"] == "ok"
    assert "台账 4 只不足，已并入全量四价文件 2 只" in coverage["detail"]

    exported = rank_mod.export_rows()
    assert exported["cohort_source"] == "ledger+full"
    assert exported["cohort_size"] == 6
    assert "600011" in [it["stock_code"] for it in exported["rows"]]


def test_rank_without_full_file_keeps_ledger_only_cohort(ledger):
    """全量文件缺失时退回纯台账口径，且不虚报"已补齐"。"""
    out = rank_mod.rank()

    assert out["cohort_source"] == "ledger"
    assert out["file_cohort_size"] == 0
    assert out["cohort_size"] == 4
    assert "coverage" not in {c["key"] for c in out["self_check"]["checks"]}


def test_default_target_skips_partial_monitor_batch_for_full_market(ledger, monkeypatch, tmp_path):
    """默认目标日必须优先全市场覆盖，不能被盘中监控写入的小批次带偏。

    线上场景（2026-10-31）：台账最新目标日 11-02 只有 28 只盘中监控标的，
    而全量四价文件覆盖的是上一个完整批次；若默认取 MAX(target_date)，榜单就从
    5000+ 只缩成 28 只，TOP5 实际只是在监控池里排名。
    """
    import json
    import sqlite3

    # 追加一个更新的目标日，但只有 1 只（模拟盘中监控小批次）
    conn = sqlite3.connect(ledger)
    conn.execute(
        "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("600020", "监控票", "2026-10-20", "2026-10-19T20:31:00",
         10.0, 10.0, 10.4, 9.8, 10.2, 3.0, 70.0, "engine", None, None, None, None),
    )
    conn.commit()
    conn.close()

    full = tmp_path / "four_price_all.json"
    items = {
        code: {
            "code": code, "name": f"全量{code}", "open": 10.0, "high": 10.4,
            "low": 9.8, "close": 10.2, "prev_close": 10.0, "source": "engine",
            "target_date": "2026-10-19", "as_of_date": "2026-10-16",
        }
        for code in ("600001", "600002", "600003", "600004", "600010")
    }
    full.write_text(json.dumps({
        "generated_at": "2026-10-16T20:35:00",
        "coverage": {"universe": 5},
        "items": items,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(full))

    out = rank_mod.rank(limit=10)

    # 跳过 10-20 的 1 只小批次，回到 10-19 的全市场批次
    assert out["target_date"] == "2026-10-19"
    assert out["latest_ledger_target_date"] == "2026-10-20"
    assert out["target_date_fallback"] is True
    # 回退原因要能量化：最新日只有 1 只，门槛为 universe×90%
    assert out["latest_ledger_cohort_size"] == 1
    assert out["latest_ledger_threshold"] == 4
    assert out["latest_ledger_progress_pct"] == 25.0
    assert out["universe_size"] == 5
    assert out["coverage_pct"] == 100.0
    assert out["cohort_size"] == 5           # 台账 4 只 + 文件补齐 1 只
    universe = {c["key"]: c for c in out["self_check"]["checks"]}["universe"]
    assert universe["level"] == "ok"

    exported = rank_mod.export_rows()
    assert exported["target_date"] == "2026-10-19"
    assert exported["target_date_fallback"] is True
    assert exported["latest_ledger_cohort_size"] == 1
    assert exported["latest_ledger_threshold"] == 4
    assert exported["latest_ledger_progress_pct"] == 25.0
    assert exported["coverage_pct"] == 100.0


def test_universe_denominator_aligns_with_merged_sample(ledger, monkeypatch, tmp_path):
    """分母不得小于合并样本：文件 universe 比合并样本小时，按合并样本对齐。

    线上场景（2026-11-01）：全量文件 ``coverage.universe`` 写 5373，但台账里另有 2 只
    文件未覆盖的票 → 合并样本 5375，榜单显示 5375/5373=100.04%。分母改为
    ``max(文件 universe, 台账可用 ∪ 文件代码)`` 后覆盖率为 100.00%，且涨/跌前 5 仍在这
    6 只合并样本上聚合，不会漏掉台账独有的票。
    """
    import json

    full = tmp_path / "four_price_all.json"
    items = {
        code: {
            "code": code, "name": f"全量{code}", "open": 10.0, "high": 10.4,
            "low": 9.8, "close": close, "prev_close": 10.0, "source": "engine",
            "target_date": "2026-10-19", "as_of_date": "2026-10-16",
        }
        for code, close in (("600010", 10.3), ("600011", 8.9))
    }
    full.write_text(json.dumps({
        "generated_at": "2026-10-16T20:35:00",
        "coverage": {"universe": 5},   # 故意小于合并样本 6
        "items": items,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(full))

    out = rank_mod.rank(limit=10)

    assert out["cohort_size"] == 6                     # 台账 4 只 + 文件补齐 2 只
    assert out["universe_size"] == 6                   # 分母对齐合并样本，而不是文件里的 5
    assert out["coverage_pct"] == 100.0
    # 跌幅前 5 在合并样本上重新聚合：文件补齐的 600011（-11%）仍在榜上
    assert out["losers"][0]["stock_code"] == "600011"
    assert out["losers"][0]["expected_pct"] == -11.0
    universe = {c["key"]: c for c in out["self_check"]["checks"]}["universe"]
    assert universe["level"] == "ok"
    assert "全市场 6 只" in universe["detail"] and "100.00%" in universe["detail"]

    exported = rank_mod.export_rows()
    assert exported["cohort_size"] == 6
    assert exported["universe_size"] == 6
    assert exported["coverage_pct"] == 100.0


def test_resolve_universe_shares_full_market_target_with_rank(ledger, monkeypatch, tmp_path):
    """公共池分母必须与榜单同一口径：跳过盘中监控小批次，并合并全量文件代码。

    回归点（2026-10-31）：池覆盖率原先取台账 ``MAX(target_date)`` 的全部代码，
    盘中只写几十只时分母跟着缩水 —— 覆盖率虚高，且预热候选只剩监控池。
    """
    import json
    import sqlite3

    conn = sqlite3.connect(ledger)
    conn.execute(
        "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("600020", "监控票", "2026-10-20", "2026-10-19T20:31:00",
         10.0, 10.0, 10.4, 9.8, 10.2, 3.0, 70.0, "engine", None, None, None, None),
    )
    conn.commit()
    conn.close()

    full = tmp_path / "four_price_all.json"
    items = {
        code: {
            "code": code, "name": f"全量{code}", "open": 10.0, "high": 10.4,
            "low": 9.8, "close": 10.2, "prev_close": 10.0, "source": "engine",
            "target_date": "2026-10-19", "as_of_date": "2026-10-16",
        }
        for code in ("600001", "600002", "600003", "600004", "600010")
    }
    full.write_text(json.dumps({
        "generated_at": "2026-10-16T20:35:00",
        "coverage": {"universe": 5},
        "items": items,
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(full))

    out = rank_mod.resolve_universe()

    assert out["target_date"] == "2026-10-19"       # 与 rank() 的默认目标日一致
    assert out["universe_size"] == 5
    assert out["codes"] == ["600001", "600002", "600003", "600004", "600010"]
    assert "600020" not in out["codes"]             # 监控小批次不进候选池
    assert rank_mod.rank()["target_date"] == out["target_date"]


def test_resolve_universe_reports_missing_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "missing.db"))
    out = rank_mod.resolve_universe()
    assert out["error"] == rank_mod.LEDGER_MISSING
    assert out["codes"] == [] and out["universe_size"] == 0


def test_low_to_close_ranks_by_raw_pct_with_fill_prob_kept(ledger):
    """「低-收」按原始涨幅排序；加权值随行给出，仅作可成交性参考。"""
    out = rank_mod.export_rows(basis="low_to_close")
    for it in out["rows"]:
        assert 0.0 <= it["fill_prob"] <= 1.0
        assert it["low_to_close_adj_pct"] == pytest.approx(
            it["low_to_close_pct"] * it["fill_prob"], abs=0.02
        )
    raw = [it["low_to_close_pct"] for it in out["rows"]]
    assert raw == sorted(raw, reverse=True)
    assert out["rows"][0]["low_to_close_pct"] == pytest.approx(12.24, abs=1e-2)


def _stats_ledger(tmp_path, monkeypatch):
    """四只票、前收→收 分别为 +10% / +5% / −5% / −10%，分布对称便于断言中位/分位。"""
    path = tmp_path / "stats.db"
    _write_ledger(path, [
        ("600011", "涨十", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 10.5, 11.2, 10.0, 11.0, 3.0, 70.0, "engine", None, None, None, None),
        ("600012", "涨五", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 10.0, 10.8, 10.0, 10.5, 3.0, 60.0, "engine", None, None, None, None),
        ("600013", "跌五", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 9.6, 10.1, 9.4, 9.5, 3.0, 40.0, "kronos", None, None, None, None),
        ("600014", "跌十", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 9.0, 10.0, 8.9, 9.0, 3.0, 30.0, "fallback", None, None, None, None),
    ])
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    return path


def test_rank_returns_market_distribution_and_board_aggregate(tmp_path, monkeypatch):
    """全市场分布必须与名次同源：中位/分位与榜单中位跟随 basis，涨跌家数恒按前收→收。"""
    _stats_ledger(tmp_path, monkeypatch)

    out = rank_mod.rank(limit=2, basis="prev_close")
    stats = out["stats"]

    assert stats["basis"] == "prev_close"
    # 涨跌家数口径恒定，不随排序 basis 变化；显式下发避免前端误读成"综合强度涨跌"
    assert stats["breadth_basis"] == "prev_close"
    assert stats["n"] == 4 == out["ranked_size"]
    assert (stats["up"], stats["down"], stats["flat"]) == (2, 2, 0)
    assert stats["median_pct"] == pytest.approx(0.0, abs=1e-9)
    assert stats["mean_pct"] == pytest.approx(0.0, abs=1e-9)
    # 线性插值分位：[-10,-5,+5,+10] → p10=-8.5 / p90=+8.5
    assert stats["p10_pct"] == pytest.approx(-8.5, abs=1e-9)
    assert stats["p90_pct"] == pytest.approx(8.5, abs=1e-9)
    # 旁路读数：低→收中位、可成交概率、振幅与排序口径无关，但必须落在合理区间
    assert stats["low_to_close_median_pct"] == pytest.approx(3.06, abs=0.02)
    assert 0.0 <= stats["fill_prob_median"] <= 1.0
    assert stats["amplitude_median_pct"] > 0
    assert stats["tier_counts"] == {"engine": 2, "kronos": 1, "random": 0, "fallback": 1}
    # 榜单聚合只统计本次回传的 TOP2，与 gainers / losers 同一批行
    assert stats["top_n"] == 2
    assert stats["gainers_median_pct"] == pytest.approx(7.5, abs=1e-9)
    assert stats["gainers_mean_pct"] == pytest.approx(7.5, abs=1e-9)
    assert stats["losers_median_pct"] == pytest.approx(-7.5, abs=1e-9)
    assert stats["losers_mean_pct"] == pytest.approx(-7.5, abs=1e-9)
    # 全市场中位为 0 时"倍数"无意义 → None，只给绝对超额（pp）
    assert stats["gainers_excess_pct"] == pytest.approx(7.5, abs=1e-9)
    assert stats["gainers_multiple"] is None


def test_rank_stats_follow_basis_and_ignore_display_limit(tmp_path, monkeypatch):
    """切口径时分布随之切换；截断条数只影响榜单聚合，不影响全市场分布。"""
    _stats_ledger(tmp_path, monkeypatch)

    day = rank_mod.rank(limit=1, basis="open_to_close")
    stats = day["stats"]

    # 开→收：600011 +4.76%、600012 +5%、600013 −1.04%、600014 0%
    assert stats["basis"] == "open_to_close"
    # 涨跌家数固定按前收→收（+10/+5/−5/−10），不随排序口径变化
    assert stats["breadth_basis"] == "prev_close"
    assert (stats["up"], stats["down"], stats["flat"]) == (2, 2, 0)
    # 中位/分位则切到开→收：[−1.04, 0, 4.76, 5] → 中位 2.38
    assert stats["median_pct"] == pytest.approx(2.38, abs=0.01)
    assert stats["n"] == 4 and stats["top_n"] == 1
    assert stats["gainers_median_pct"] == pytest.approx(5.0, abs=1e-9)
    assert [it["stock_code"] for it in day["gainers"]] == ["600012"]


def test_stats_amplitude_falls_back_to_predicted_high_low(tmp_path, monkeypatch):
    """引擎档不写 ``model_raw_amplitude_pct``：振幅中位必须由预测高/低与锚点算出来。"""
    path = tmp_path / "amp.db"
    _write_ledger(path, [
        ("600021", "振幅二十", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 10.0, 11.0, 9.0, 10.0, None, 50.0, "engine", None, None, None, None),
        ("600022", "振幅十", "2026-11-12", "2026-11-11T20:31:00",
         10.0, 10.0, 10.5, 9.5, 10.0, None, 50.0, "engine", None, None, None, None),
    ])
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))

    stats = rank_mod.rank(limit=1, basis="prev_close")["stats"]

    # (11−9)/10 = 20%，(10.5−9.5)/10 = 10% → 中位 15%
    assert stats["amplitude_median_pct"] == pytest.approx(15.0, abs=0.01)
