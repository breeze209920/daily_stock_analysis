# -*- coding: utf-8 -*-
"""引擎信号批量服务与 /engine-signals 端点测试。"""

import pandas as pd
import pytest

from src.services.engine_signal_service import EngineSignalService


def _make_df(rows: int = 80, uptrend: bool = True) -> pd.DataFrame:
    """构造标准日线 DataFrame（含 date/open/high/low/close/volume/amount/pct_chg）。"""
    import numpy as np

    idx = pd.date_range("2025-01-01", periods=rows, freq="B")
    base = np.linspace(10.0, 14.0 if uptrend else 6.0, rows)
    close = base + np.sin(np.arange(rows) / 5.0) * 0.2
    open_ = close + np.random.RandomState(1).uniform(-0.1, 0.1, rows)
    high = np.maximum(open_, close) + 0.15
    low = np.minimum(open_, close) - 0.15
    return pd.DataFrame({
        "date": idx.strftime("%Y-%m-%d"),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": np.full(rows, 1_000_000.0) * (1 + np.sin(np.arange(rows) / 3.0)),
        "amount": np.full(rows, 1e8),
        "pct_chg": np.gradient(close) / close * 100,
    })


@pytest.fixture(autouse=True)
def _fake_fetcher(monkeypatch):
    """Mock DataFetcherManager.get_daily_data，避免真实网络。"""

    calls = []

    class FakeManager:
        def get_daily_data(self, code, start_date=None, end_date=None, days=120):
            calls.append(code)
            return _make_df(), "FakeFetcher"

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager",
        lambda *a, **k: FakeManager(),
    )
    return calls


def test_engine_signal_success_shape():
    service = EngineSignalService(cache_ttl=600)
    item = service.get_signal("600519")

    assert item["stock_code"] == "600519"
    assert item["available"] is True
    assert 0 <= item["score"] <= 100
    assert item["bias"] in ("看多", "中性", "看空")
    assert item["action"] in ("strong_buy", "buy", "hold", "watch", "reduce", "sell", "strong_sell")
    assert item["action_label"]
    assert item["price"] is not None and item["price"] > 0
    assert isinstance(item["support_levels"], list)
    assert isinstance(item["resistance_levels"], list)
    assert item["error"] is None


def test_engine_signal_preserves_zero_score():
    item = EngineSignalService._to_item(
        "600519",
        {"score": 0, "metrics": {"close": 100}, "weekly": {}, "action": "strong_sell"},
        {"score": 0, "bias": "看空", "metrics": {}},
    )

    assert item["score"] == 0
    assert item["medium_score"] == 0
    assert item["price"] == 100


def test_engine_signal_cache_hit(monkeypatch):
    service = EngineSignalService(cache_ttl=600)
    service.get_signal("600519")
    service.get_signal("600519")

    # 命中缓存 → 第二次调用不应再访问数据源（伪造必抛异常的数据源证明）
    def should_not_be_called(self, code, start_date=None, end_date=None, days=120):
        raise AssertionError("缓存命中后不应再次访问数据源")

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager",
        lambda *a, **k: type("F", (), {"get_daily_data": should_not_be_called})(),
    )
    item = service.get_signal("600519")
    assert item["available"] is True


def test_engine_signal_failure_isolation(monkeypatch):
    def boom(self, code, start_date=None, end_date=None, days=120):
        raise RuntimeError("网络断开")

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager",
        lambda *a, **k: type("F", (), {"get_daily_data": boom})(),
    )
    service = EngineSignalService(cache_ttl=600)
    item = service.get_signal("000001")

    assert item["available"] is False
    assert item["score"] is None
    assert "网络断开" in (item["error"] or "")


def test_engine_signal_insufficient_data(monkeypatch):
    def short(self, code, start_date=None, end_date=None, days=120):
        return _make_df(rows=10), "FakeFetcher"

    monkeypatch.setattr(
        "data_provider.base.DataFetcherManager",
        lambda *a, **k: type("F", (), {"get_daily_data": short})(),
    )
    service = EngineSignalService(cache_ttl=600)
    item = service.get_signal("600519")

    assert item["available"] is False
    assert "样本不足" in (item["error"] or "")


def test_engine_signal_batch_keeps_order_and_dedupes():
    service = EngineSignalService(cache_ttl=600)
    items = service.get_signals(["600519", "000001", "600519"])

    assert len(items) == 3
    assert [i["stock_code"] for i in items] == ["600519", "000001", "600519"]


def test_engine_signal_concurrent_same_code_single_flight():
    """同一代码并发请求只触发一次上游拉取（thundering-herd 合并）。"""
    from src.services.engine_signal_service import EngineSignalService

    fetch_count = 0

    class CountingManager:
        def get_daily_data(self, code, start_date=None, end_date=None, days=120):
            nonlocal fetch_count
            fetch_count += 1
            return _make_df(), "FakeFetcher"

    import threading

    service = EngineSignalService(cache_ttl=600)
    results = []
    errors = []

    def worker():
        try:
            results.append(service.get_signal("600519"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    # 手工替换模块内 _fetch_daily_df 引用的 DataFetcherManager
    def fake_fetch(code):
        nonlocal fetch_count
        fetch_count += 1
        return _make_df(), "FakeFetcher"

    service._fetch_daily_df = fake_fetch  # type: ignore[method-assign]
    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(results) == 4
    assert all(r["available"] is True for r in results)
    assert fetch_count == 1, f"期望只拉取 1 次，实际 {fetch_count} 次"


def test_engine_signals_endpoint_normalizes_and_limits(monkeypatch):
    from api.v1.endpoints import stocks as stocks_mod

    computed = []

    class FakeService:
        def __init__(self, *a, **k):
            pass

        def get_signals(self, codes):
            computed.extend(codes)
            return [{"stock_code": c, "available": True, "score": 60.0} for c in codes]

    monkeypatch.setattr(stocks_mod, "get_engine_signal_service", lambda: FakeService())

    codes = ",".join(f"6005{i:02d}" for i in range(60))  # 60 只 → 截断为 50
    resp = stocks_mod.get_engine_signals(codes=codes)

    assert len(resp.items) == 50
    assert len(computed) == 50
    assert resp.generated_at


def test_engine_signals_endpoint_rejects_empty(monkeypatch):
    from fastapi import HTTPException

    from api.v1.endpoints import stocks as stocks_mod

    class FakeService:
        def get_signals(self, codes):
            return []

    monkeypatch.setattr(stocks_mod, "get_engine_signal_service", lambda: FakeService())

    with pytest.raises(HTTPException) as exc:
        stocks_mod.get_engine_signals(codes=" , ")
    assert exc.value.status_code == 400


def test_engine_signals_endpoint_deduplicates_variants(monkeypatch):
    from api.v1.endpoints import stocks as stocks_mod

    computed = []

    class FakeService:
        def get_signals(self, codes):
            computed.extend(codes)
            return [{"stock_code": c, "available": True} for c in codes]

    monkeypatch.setattr(stocks_mod, "get_engine_signal_service", lambda: FakeService())

    resp = stocks_mod.get_engine_signals(codes="600519,SH600519,600519")
    assert len(resp.items) == 1
    assert computed == ["600519"]



def test_engine_signal_medium_score_present():
    """中期（5 日口径）评分随信号项输出；无校准落地时调整为空。"""
    service = EngineSignalService(cache_ttl=600)
    item = service.get_signal("600519")

    assert item["medium_score"] is not None
    assert 0 <= item["medium_score"] <= 100
    assert item["medium_bias"] in ("看多", "中性", "看空")
    assert item["medium_adjustments"] == {}


def test_engine_signal_medium_score_applies_5d_calibration(tmp_path, monkeypatch):
    """落地 5d 校准（形态偏置 +2）→ 中期预测器生效并透传调整。"""
    import json as _json

    path = tmp_path / "weight_calibration.json"
    path.write_text(_json.dumps({"1d": {}, "5d": {"candle_bias": 2}}), encoding="utf-8")
    monkeypatch.setenv("WEIGHT_CALIBRATION_FILE", str(path))

    service = EngineSignalService(cache_ttl=600)
    item = service.get_signal("600519")

    assert item["medium_adjustments"] == {"candle_bias": 2}
    assert item["medium_score"] is not None
    # 中期评分基于同一引擎叠加 5d 步进，仍落在 0-100
    assert 0 <= item["medium_score"] <= 100
