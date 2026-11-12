# -*- coding: utf-8 -*-
"""腾讯多 symbol 批量行情与批量预取链路测试（不访问网络）。"""

from data_provider import akshare_fetcher as af
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote
from src.services import kline_service


class _FakeResponse:
    def __init__(self, text: str):
        self.status_code = 200
        self.text = text
        self.encoding = "utf-8"


def _payload(code: str, name: str, price: float) -> str:
    """构造 50 字段的腾讯行情 payload（字段位置与真实接口一致）。"""
    fields = [""] * 50
    fields[0] = "1"
    fields[1] = name
    fields[2] = code
    fields[3] = str(price)
    fields[4] = "10.0"
    fields[5] = "10.1"
    fields[31] = "0.5"
    fields[32] = "5.0"
    fields[33] = "10.5"
    fields[34] = "9.9"
    fields[38] = "1.2"
    fields[44] = "100"
    fields[45] = "200"
    fields[46] = "2.5"
    fields[49] = "1.1"
    return "~".join(fields)


def _bare_fetcher():
    """绕过 __init__（避免东财补丁等副作用），只补齐节流所需状态。"""
    fetcher = object.__new__(af.AkshareFetcher)
    fetcher._last_realtime_request_time = None
    return fetcher


def test_tencent_batch_parses_multiple_symbols(monkeypatch):
    """一次请求覆盖多只 A 股，并按 6 位代码回填到结果里。"""
    text = (
        'v_sh600519="' + _payload("600519", "贵州茅台", 1500.0) + '";\n'
        'v_sz000001="' + _payload("000001", "平安银行", 10.5) + '";\n'
    )
    calls = []

    def fake_get(url, headers, timeout_total=3.0):
        calls.append(url)
        return _FakeResponse(text)

    monkeypatch.setattr(af, "_realtime_get_with_deadline", fake_get)

    quotes = _bare_fetcher().get_realtime_quotes_batch(["600519", "000001"])

    assert len(calls) == 1
    assert "sh600519,sz000001" in calls[0]
    assert set(quotes) == {"600519", "000001"}
    assert quotes["600519"].price == 1500.0
    assert quotes["600519"].source == RealtimeSource.TENCENT
    assert quotes["000001"].name == "平安银行"


def test_tencent_batch_skips_malformed_segments(monkeypatch):
    """字段不足或无法解析的标的被跳过，其余标的仍然可用。"""
    text = (
        'v_sh600519="' + _payload("600519", "贵州茅台", 1500.0) + '";\n'
        'v_sz000002="1~万科A~000002~";\n'
        'v_pv_none_match="1";\n'
    )
    monkeypatch.setattr(
        af,
        "_realtime_get_with_deadline",
        lambda url, headers, timeout_total=3.0: _FakeResponse(text),
    )

    quotes = _bare_fetcher().get_realtime_quotes_batch(["600519", "000002"])

    assert set(quotes) == {"600519"}


def test_multi_realtime_quotes_prefers_batch_prefetch(monkeypatch):
    """批量入口先走合并请求，命中后不再逐只外呼。"""
    calls = []

    class _FakeManager:
        def get_realtime_quotes_batch(self, codes):
            calls.append(list(codes))
            return {
                "600519": UnifiedRealtimeQuote(
                    code="600519", name="贵州茅台", source=RealtimeSource.TENCENT, price=1500.0
                ),
                "000001": UnifiedRealtimeQuote(
                    code="000001", name="平安银行", source=RealtimeSource.TENCENT, price=10.5
                ),
            }

    def _boom(*args, **kwargs):
        raise AssertionError("批量命中后不应再逐只外呼")

    with kline_service._realtime_cache_lock:
        backup = dict(kline_service._realtime_cache)
        kline_service._realtime_cache.clear()
    monkeypatch.setattr(kline_service, "_acquire_realtime_manager", lambda deadline=None: _FakeManager())
    monkeypatch.setattr(kline_service, "_release_realtime_manager", lambda manager: None)
    monkeypatch.setattr(kline_service, "fetch_realtime_quote", _boom)

    try:
        result = kline_service.get_multi_realtime_quotes(["600519", "000001"], deadline_s=2)
    finally:
        with kline_service._realtime_cache_lock:
            kline_service._realtime_cache.clear()
            kline_service._realtime_cache.update(backup)

    assert calls == [["600519", "000001"]]
    assert result["600519"].price == 1500.0
    assert result["000001"].price == 10.5
