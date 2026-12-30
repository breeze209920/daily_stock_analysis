# -*- coding: utf-8 -*-
"""日线仓库股票池（指数基线 ∪ 交易所名录，含北交所）与双窗口增量刷新回归测试。

交易所名录一律通过 monkeypatch 替换为假实现，测试不联网。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from scripts import build_daily_warehouse as warehouse

EXCHANGE_LOADER_TARGET = "src.services.new_stock_service.load_full_exchange_listings"


def _index_row(ts_code: str, code: str, name: str, market: str = "CN") -> list:
    """构造 static/stocks.index.json 的一行压缩结构。"""
    return [ts_code, code, name, "", "", [], market, "stock", True, 100]


def _write_index(path: Path, rows: list) -> None:
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def pool_paths(tmp_path, monkeypatch):
    """把股票池相关路径切到 tmp_path，避免污染真实 data/ 与 static/。"""
    pool_file = tmp_path / "a_share_pool.json"
    meta_file = tmp_path / "a_share_pool.meta.json"
    index_file = tmp_path / "stocks.index.json"
    monkeypatch.setattr(warehouse, "POOL_PATH", pool_file)
    monkeypatch.setattr(warehouse, "POOL_META_PATH", meta_file)
    monkeypatch.setattr(warehouse, "INDEX_PATH", index_file)
    return index_file, pool_file, meta_file


def _stub_listings(monkeypatch, listings, state=None) -> list:
    """替换交易所全量名录 loader，返回调用次数记录列表。"""
    calls: list = []

    def _loader():
        calls.append(1)
        return list(listings), dict(state or {})

    monkeypatch.setattr(EXCHANGE_LOADER_TARGET, _loader)
    return calls


# ----------------------------------------------------------------------
# ① 代码前缀白名单（含北交所）
# ----------------------------------------------------------------------
class TestSupportedCode:
    @pytest.mark.parametrize(
        "code",
        [
            "600000", "601001", "603001", "605001", "688001", "689009",
            "000001", "001001", "002001", "003001", "300001", "301001",
            "430001", "832566", "870001", "880001", "920201",
        ],
    )
    def test_accepts_supported_prefixes(self, code: str) -> None:
        assert warehouse._is_supported_code(code) is True

    @pytest.mark.parametrize(
        "code",
        ["123456", "60051", "6000001", "abcdef", "", "00000a", "400001", "900001"],
    )
    def test_rejects_invalid_or_unsupported(self, code: str) -> None:
        assert warehouse._is_supported_code(code) is False


# ----------------------------------------------------------------------
# ② 指数基线 ∪ 交易所名录（去重 / 后缀 / ST 过滤）
# ----------------------------------------------------------------------
def test_pool_merges_exchange_listings_and_dedups(pool_paths, monkeypatch) -> None:
    index_file, pool_file, meta_file = pool_paths
    _write_index(
        index_file,
        [
            _index_row("600111.SH", "600111", "沪市老股"),
            _index_row("000555.SZ", "000555", "深市老股"),
            _index_row("832566.BJ", "832566", "北交所老股"),
            _index_row("600222.SH", "600222", "ST退市风险"),
        ],
    )
    calls = _stub_listings(
        monkeypatch,
        [
            # 与基线重复 → 不重复追加
            {"code": "600111", "name": "沪市老股", "listing_date": date(2026, 9, 1), "market": "sh"},
            {"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"},
            {"code": "301686", "name": "C中塑股份", "listing_date": date(2026, 9, 12), "market": "sz"},
            # 名录里的 ST 同样过滤
            {"code": "601091", "name": "ST沈鼓", "listing_date": date(2026, 9, 11), "market": "sh"},
        ],
    )

    result = warehouse.build_a_share_pool(force=True)
    by_code = {item["code"]: item for item in result}

    assert len(result) == len(by_code)  # 无重复
    assert set(by_code) == {"600111", "000555", "832566", "920201", "301686"}
    assert by_code["600111"]["ts_code"] == "600111.SH"  # 基线保留原 ts_code
    assert by_code["920201"]["ts_code"] == "920201.BJ"  # 北交所补 .BJ
    assert by_code["301686"]["ts_code"] == "301686.SZ"  # 深市补 .SZ
    assert by_code["920201"]["name"] == "N百瑞吉"
    assert len(calls) == 1
    assert pool_file.exists() and meta_file.exists()
    cached = json.loads(pool_file.read_text(encoding="utf-8"))
    assert {item["code"] for item in cached} == set(by_code)


def test_pool_rebuild_writes_ttl_meta(pool_paths, monkeypatch) -> None:
    index_file, _pool_file, meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    _stub_listings(monkeypatch, [])

    warehouse.build_a_share_pool(force=True)
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    # generatedAt 可被 datetime.fromisoformat 解析 → TTL 判断有效
    assert datetime.fromisoformat(str(meta["generatedAt"])) is not None


# ----------------------------------------------------------------------
# ③ 缓存 TTL
# ----------------------------------------------------------------------
def test_pool_cache_fresh_skips_exchange_loader(pool_paths, monkeypatch) -> None:
    index_file, pool_file, meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    pool_file.write_text(
        json.dumps([{"code": "600111", "ts_code": "600111.SH", "name": "沪市老股"}]),
        encoding="utf-8",
    )
    meta_file.write_text(
        json.dumps({"generatedAt": datetime.now().isoformat(timespec="seconds")}),
        encoding="utf-8",
    )
    calls = _stub_listings(monkeypatch, [])

    result = warehouse.build_a_share_pool()

    assert [item["code"] for item in result] == ["600111"]
    assert calls == []  # 缓存新鲜 → 不调用名录


def test_pool_cache_stale_rebuilds(pool_paths, monkeypatch) -> None:
    index_file, pool_file, meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    pool_file.write_text("[]", encoding="utf-8")
    stale = datetime.now() - timedelta(hours=13)
    meta_file.write_text(
        json.dumps({"generatedAt": stale.isoformat(timespec="seconds")}),
        encoding="utf-8",
    )
    calls = _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    result = warehouse.build_a_share_pool()

    assert {item["code"] for item in result} == {"600111", "920201"}
    assert len(calls) == 1


def test_pool_missing_meta_rebuilds(pool_paths, monkeypatch) -> None:
    index_file, pool_file, _meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    pool_file.write_text("[]", encoding="utf-8")  # 元数据缺失
    calls = _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    result = warehouse.build_a_share_pool()

    assert {item["code"] for item in result} == {"600111", "920201"}
    assert len(calls) == 1


def test_pool_force_rebuilds_even_when_fresh(pool_paths, monkeypatch) -> None:
    index_file, pool_file, meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    pool_file.write_text("[]", encoding="utf-8")
    meta_file.write_text(
        json.dumps({"generatedAt": datetime.now().isoformat(timespec="seconds")}),
        encoding="utf-8",
    )
    calls = _stub_listings(
        monkeypatch,
        [{"code": "920201", "name": "N百瑞吉", "listing_date": date(2026, 9, 10), "market": "bj"}],
    )

    result = warehouse.build_a_share_pool(force=True)

    assert {item["code"] for item in result} == {"600111", "920201"}
    assert len(calls) == 1


def test_pool_ttl_env_override_and_fallback(monkeypatch) -> None:
    monkeypatch.delenv("DSA_WAREHOUSE_POOL_TTL_HOURS", raising=False)
    assert warehouse._pool_ttl_hours() == 12.0
    monkeypatch.setenv("DSA_WAREHOUSE_POOL_TTL_HOURS", "3")
    assert warehouse._pool_ttl_hours() == 3.0
    monkeypatch.setenv("DSA_WAREHOUSE_POOL_TTL_HOURS", "bad")
    assert warehouse._pool_ttl_hours() == 12.0


# ----------------------------------------------------------------------
# ④ 名录失败 / 为空 → 退回 index 基线池且不抛异常
# ----------------------------------------------------------------------
def test_pool_falls_back_to_index_when_exchange_raises(pool_paths, monkeypatch) -> None:
    index_file, _pool_file, _meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])

    def _boom():
        raise RuntimeError("akshare 不可用")

    monkeypatch.setattr(EXCHANGE_LOADER_TARGET, _boom)

    result = warehouse.build_a_share_pool(force=True)

    assert [item["code"] for item in result] == ["600111"]


def test_pool_falls_back_to_index_when_exchange_empty(pool_paths, monkeypatch) -> None:
    index_file, _pool_file, _meta_file = pool_paths
    _write_index(index_file, [_index_row("600111.SH", "600111", "沪市老股")])
    _stub_listings(monkeypatch, [])

    result = warehouse.build_a_share_pool(force=True)

    assert [item["code"] for item in result] == ["600111"]


# ----------------------------------------------------------------------
# ⑤ 零 K 线新标的走 max(days, 250) 窗口
# ----------------------------------------------------------------------
class _DummyConn:
    def close(self) -> None:
        pass


def test_incremental_refresh_wide_window_for_zero_bar_new_codes(monkeypatch) -> None:
    pool = [
        {"code": "000001", "ts_code": "000001.SZ", "name": "深市老股"},
        {"code": "920201", "ts_code": "920201.BJ", "name": "N百瑞吉"},
    ]
    progress = {"000001": {"bars": 200, "max_date": date(2026, 9, 24)}}
    calls: list = []

    def fake_fetch(todo, days, workers, shard_gap, *, retry_attempts, retry_base_delay, end_date=None, exclude_sources=None):
        codes = [stk["code"] for stk in todo]
        calls.append((codes, days))
        return {
            "ok": len(codes),
            "fail": 0,
            "bars": len(codes) * 5,
            "elapsed": 0.1,
            "rounds": 1,
            "retry_ok": 0,
            "success_codes": set(codes),
            "failed_codes": [],
        }

    monkeypatch.setattr(warehouse, "build_a_share_pool", lambda force=False: list(pool))
    monkeypatch.setattr(warehouse, "_duck_conn", lambda: _DummyConn())
    monkeypatch.setattr(warehouse, "_existing_progress", lambda con: dict(progress))
    monkeypatch.setattr(warehouse, "_missing_turnover_codes", lambda con: set())
    monkeypatch.setattr(warehouse, "_recent_internal_gap_codes", lambda con: set())
    monkeypatch.setattr(warehouse, "_expected_trade_date", lambda: date(2026, 9, 25))
    monkeypatch.setattr(
        warehouse,
        "warehouse_status",
        lambda: {
            "codes": 2,
            "bars": 10,
            "max_date": "2026-09-25",
            "latest_complete_date": "2026-09-25",
            "refresh_required": False,
        },
    )
    monkeypatch.setattr(warehouse, "_fetch_with_retries", fake_fetch)
    # 上市日/交易日日历同步会打开真实仓库并拉交易所名录，测试中隔离掉
    sync_calls: list = []
    monkeypatch.setattr(warehouse, "_sync_listing_calendar", lambda: sync_calls.append(1))

    result = warehouse.run_incremental_refresh(days=15, workers=1, shard_gap=0.0)

    assert len(calls) == 2
    windows = {tuple(sorted(codes)): days for codes, days in calls}
    assert windows[("920201",)] >= 250  # 零 K 线新标的 → 大窗口
    assert windows[("000001",)] == 15  # 存量标的 → 传入窗口
    assert result["ok"] == 2
    assert result["bars"] == 10
    assert result["fail"] == 0
    assert result["rounds"] == 2
    assert result["skipped"] == 0
    assert result["days"] == 15
    assert sync_calls == [1]  # 增量刷新结束后触发一次上市日同步


# ----------------------------------------------------------------------
# ③ volume/amount 量纲互校（放量日不得误丢合法行）
# ----------------------------------------------------------------------
class _MedianRefConn:
    """只实现 _guard_volume_amount 用到的「近 20 日量/额中位数」查询。"""

    def __init__(self, med_vol: float, med_amt: float):
        self._med_vol = med_vol
        self._med_amt = med_amt

    def execute(self, *_args, **_kwargs):
        med_vol, med_amt = self._med_vol, self._med_amt
        return _MedianRefResult(med_vol, med_amt)


class _MedianRefResult:
    def __init__(self, med_vol: float, med_amt: float):
        self._row = (med_vol, med_amt)

    def fetchone(self):
        return self._row


def _frame(rows):
    import pandas as pd

    return pd.DataFrame(rows, columns=["trade_date", "open", "high", "low", "close", "volume", "amount"])


class TestVolumeAmountGuard:
    def test_spike_day_is_scaled_not_dropped(self):
        """放量日（当日量约为库内中位数 5 倍）仍需按 100 倍口径差修正，而不是丢弃。

        回归 2026-11-06 全市场补跑：002390 的 10-30/11-02/11-03 因当日量显著放大，
        「当日量 / 库内量中位数」不在 [0.005, 0.02] 区间，被判不自洽丢弃，留下单日缺口。
        """
        # 成交额单位元、成交量单位手：amount/volume ≈ close × 100
        df = _frame([
            ("2026-10-30", 2.92, 3.13, 2.90, 3.07, 776544, 236983532.52),
        ])
        con = _MedianRefConn(med_vol=14828500.0, med_amt=41193779.0)

        out = warehouse._guard_volume_amount(con, "002390", df)

        assert len(out) == 1
        assert out["volume"].iloc[0] == pytest.approx(77654400.0)
        assert out["amount"].iloc[0] == pytest.approx(236983532.52)

    def test_unreconcilable_row_is_still_dropped(self):
        """任何 100 倍口径组合都过不了「均价≈收盘」的行仍要丢弃，不能放行坏数据。"""
        df = _frame([
            ("2026-10-30", 9.9, 10.1, 9.8, 10.0, 100, 1_000_000_000.0),
        ])
        con = _MedianRefConn(med_vol=10000.0, med_amt=100000.0)

        out = warehouse._guard_volume_amount(con, "600000", df)

        assert out.empty

    def test_consistent_row_is_untouched(self):
        """本身已满足不变量（amount/volume ≈ close）的行不修正、不丢弃。"""
        df = _frame([
            ("2026-10-30", 9.9, 10.1, 9.8, 10.0, 2000000, 20000000.0),
        ])
        con = _MedianRefConn(med_vol=2000000.0, med_amt=20000000.0)

        out = warehouse._guard_volume_amount(con, "600000", df)

        assert len(out) == 1
        assert out["volume"].iloc[0] == pytest.approx(2000000.0)
