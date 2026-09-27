# -*- coding: utf-8 -*-
"""北交所代码 → 交易所 / ts_code 映射修正回归（统一复用 data_provider.base.is_bse_code）。

覆盖 6 处历史误判（920xxx / 430xxx 被当成沪市或深市）：

1. ``src/agent_core/adapters/base.py``             AsyncDataSourceAdapter._normalize_ts_code
2. ``src/nodes/inference/graph/stock_analysis.py`` _normalize_ts_code
3. ``api/v1/endpoints/kline.py``                   _fetch_tencent_minute_bars（腾讯 symbol）
4. ``src/agent_core/adapters/akshare_adapter.py``  AKShareAdapter._get_market
5. ``data_provider/fundamental_adapter.py``        _get_sina_capital_flow（新浪 daima 前缀）
6. ``src/search_service.py``                       SearchService._stock_code_identity_terms

测试完全离线：网络调用一律 monkeypatch。
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

# 轻量 stub，避免导入链拉取 LLM 运行时依赖（与 tests/test_stock_code_bse.py 同模式）
if "litellm" not in sys.modules:
    sys.modules["litellm"] = MagicMock()
if "json_repair" not in sys.modules:
    sys.modules["json_repair"] = MagicMock()


# ----------------------------------------------------------------------
# ① agent_core adapters base：_normalize_ts_code（920xxx 曾落到 .SZ）
# ----------------------------------------------------------------------
def test_adapters_base_normalize_ts_code() -> None:
    from src.agent_core.adapters.base import AsyncDataSourceAdapter

    norm = AsyncDataSourceAdapter._normalize_ts_code
    assert norm(object(), "920201") == "920201.BJ"
    assert norm(object(), "430047") == "430047.BJ"
    assert norm(object(), "832000") == "832000.BJ"
    assert norm(object(), "600519") == "600519.SH"
    assert norm(object(), "300750") == "300750.SZ"
    assert norm(object(), "000001") == "000001.SZ"
    assert norm(object(), "900901") == "900901.SH"  # 沪 B 不受影响


# ----------------------------------------------------------------------
# ② stock_analysis 节点：_normalize_ts_code
# ----------------------------------------------------------------------
def test_stock_analysis_normalize_ts_code() -> None:
    from src.nodes.inference.graph.stock_analysis import _normalize_ts_code

    assert _normalize_ts_code("920201") == "920201.BJ"
    assert _normalize_ts_code("430047") == "430047.BJ"
    assert _normalize_ts_code("832000") == "832000.BJ"
    assert _normalize_ts_code("600519") == "600519.SH"
    assert _normalize_ts_code("300750") == "300750.SZ"
    assert _normalize_ts_code("000001") == "000001.SZ"


# ----------------------------------------------------------------------
# ③ kline：腾讯分钟线 symbol 前缀（920xxx 曾走 sh）
# ----------------------------------------------------------------------
class _FakeTencentResponse:
    def json(self):
        return {}


def _capture_tencent_url(monkeypatch, code: str, period: str) -> str:
    from api.v1.endpoints import kline as kline_module

    seen: dict = {}

    def _fake_get(url, **kwargs):
        seen["url"] = url
        return _FakeTencentResponse()

    monkeypatch.setattr("requests.get", _fake_get)
    kline_module._fetch_tencent_minute_bars(code, period)
    return seen.get("url", "")


def test_tencent_symbol_bse_and_main_markets(monkeypatch) -> None:
    assert "bj920201" in _capture_tencent_url(monkeypatch, "920201", "1min")
    assert "bj920201" in _capture_tencent_url(monkeypatch, "920201", "5min")
    assert "sh600519" in _capture_tencent_url(monkeypatch, "600519", "1min")
    assert "sz300750" in _capture_tencent_url(monkeypatch, "300750", "1min")


# ----------------------------------------------------------------------
# ④ akshare adapter：_get_market（430/920 曾归“未知”）
# ----------------------------------------------------------------------
def test_akshare_adapter_get_market_bse() -> None:
    from src.agent_core.adapters.akshare_adapter import AKShareAdapter

    get_market = AKShareAdapter._get_market
    assert get_market(object(), "920201") == "北交所"
    assert get_market(object(), "430047") == "北交所"
    assert get_market(object(), "832000") == "北交所"
    assert get_market(object(), "600519") == "主板"
    assert get_market(object(), "300750") == "创业板"
    assert get_market(object(), "000001") == "主板"


# ----------------------------------------------------------------------
# ⑤ fundamental_adapter：新浪资金流 daima 前缀（920xxx 曾走 sh、430 曾走 sz）
# ----------------------------------------------------------------------
def _capture_sina_daima(monkeypatch, code: str) -> str:
    from data_provider import fundamental_adapter as fa

    seen: dict = {}

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return []

    def _fake_get(url, **kwargs):
        seen["daima"] = (kwargs.get("params") or {}).get("daima")
        return _Resp()

    monkeypatch.setattr(fa.requests, "get", _fake_get)
    fa.AkshareFundamentalAdapter._get_sina_capital_flow(code)
    return seen.get("daima", "")


def test_sina_capital_flow_market_prefix(monkeypatch) -> None:
    assert _capture_sina_daima(monkeypatch, "920201") == "bj920201"
    assert _capture_sina_daima(monkeypatch, "430047") == "bj430047"
    assert _capture_sina_daima(monkeypatch, "600519") == "sh600519"
    assert _capture_sina_daima(monkeypatch, "300750") == "sz300750"
    assert _capture_sina_daima(monkeypatch, "000001") == "sz000001"
    assert _capture_sina_daima(monkeypatch, "900901") == "sh900901"  # 沪 B 仍 sh


# ----------------------------------------------------------------------
# ⑥ search_service：检索变体后缀（920xxx 曾生成 .SH）
# ----------------------------------------------------------------------
def test_search_service_variant_suffix_bse() -> None:
    from src.search_service import SearchService

    terms = SearchService._stock_code_identity_terms
    assert "920201.BJ" in terms("920201")
    assert "430047.BJ" in terms("430047")
    assert "600519.SH" in terms("600519")
    assert "300750.SZ" in terms("300750")
    assert "000001.SZ" in terms("000001")


# ----------------------------------------------------------------------
# ⑦ 第 5 轮复核（此前未覆盖的包）：BaoStock 适配器 / 任务 API / 问句意图 / 资讯抽码
# ----------------------------------------------------------------------
def test_baostock_adapter_rejects_bse_codes() -> None:
    """北交所不能被拼成 sz.920748 / bj.920748 假代码，应显式报错。"""
    from src.agent_core.adapters.baostock_adapter import BaoStockAdapter

    convert = BaoStockAdapter._convert_code
    fake = object.__new__(BaoStockAdapter)

    for code in ("920201", "430047", "832000", "870508", "889999", "920201.BJ"):
        try:
            convert(fake, code)
        except ValueError:
            continue
        raise AssertionError(f"{code} 未被拒绝：{convert(fake, code)}")

    # 沪深（含沪 B 900xxx）不受影响
    assert convert(fake, "600519") == "sh.600519"
    assert convert(fake, "900901") == "sh.900901"
    assert convert(fake, "300750") == "sz.300750"
    assert convert(fake, "000001.SZ") == "sz.000001"
    assert convert(fake, "sh.600519") == "sh.600519"


def test_task_api_normalize_ts_code() -> None:
    """任务 API 的名称查询键必须带 .BJ，否则 stock_basic($in) 查不到北交所标的。"""
    from src.nodes.web.api.task import _normalize_ts_code

    assert _normalize_ts_code("920201") == "920201.BJ"
    assert _normalize_ts_code("430047") == "430047.BJ"
    assert _normalize_ts_code("832000") == "832000.BJ"
    assert _normalize_ts_code("BJ920201") == "920201.BJ"
    assert _normalize_ts_code("920201.BJ") == "920201.BJ"
    assert _normalize_ts_code("600519") == "600519.SH"
    assert _normalize_ts_code("900901") == "900901.SH"
    assert _normalize_ts_code("300750") == "300750.SZ"
    assert _normalize_ts_code("000001") == "000001.SZ"
    # 非 A 股保持原样，不被 zfill 改写
    assert _normalize_ts_code("AAPL") == "AAPL"
    assert _normalize_ts_code("00700.HK") == "00700.HK"
    assert _normalize_ts_code("") == ""


def test_simple_intent_parse_extracts_bse_codes() -> None:
    """问句里的 920748（首位为 9）不能被判成沪市，430047 也不能被判成深市。"""
    from src.nodes.inference.graph.stock_analysis import StockAnalysisGraph

    parse = StockAnalysisGraph._simple_intent_parse
    fake = object.__new__(StockAnalysisGraph)

    hit = parse(fake, "帮我看下 920748 和 430047 这两只票")
    assert hit["intent_type"] == "stock"
    assert hit["need_stock_snapshot"] is True
    assert hit["ts_codes"] == ["920748.BJ", "430047.BJ"]

    assert parse(fake, "600519 还能拿吗")["ts_codes"] == ["600519.SH"]
    assert parse(fake, "300750.SZ 呢")["ts_codes"] == ["300750.SZ"]
    assert parse(fake, "920748.BJ 走势")["ts_codes"] == ["920748.BJ"]


def test_cls_extract_stocks_covers_bse() -> None:
    """财联社抽码：BJ 前缀与裸码都要落到 .BJ。"""
    from src.nodes.data_sync.collectors.news.sources.cls import CLSSource

    extract = CLSSource._extract_stocks
    fake = object.__new__(CLSSource)

    assert extract(fake, [{"code": "BJ920748"}]) == ["920748.BJ"]
    assert extract(fake, [{"code": "920748"}]) == ["920748.BJ"]
    assert extract(fake, [{"code": "430047"}]) == ["430047.BJ"]
    assert extract(fake, [{"code": "SH600519"}]) == ["600519.SH"]
    assert extract(fake, [{"code": "SZ000001"}]) == ["000001.SZ"]
    assert extract(fake, [{"code": "300750"}]) == ["300750.SZ"]
    assert extract(fake, [{"code": "600519.SH"}]) == ["600519.SH"]
    assert extract(fake, [{}]) == []
    assert extract(fake, []) == []


def test_xueqiu_convert_code_covers_bse() -> None:
    """雪球抽码：北交所此前直接返回空串，资讯被整条丢弃。"""
    from src.nodes.data_sync.collectors.news.sources.xueqiu import XueqiuSource

    convert = XueqiuSource._convert_code
    fake = object.__new__(XueqiuSource)

    assert convert(fake, "BJ920748") == "920748.BJ"
    assert convert(fake, "920748") == "920748.BJ"
    assert convert(fake, "430047") == "430047.BJ"
    assert convert(fake, "SH600519") == "600519.SH"
    assert convert(fake, "SZ000001") == "000001.SZ"
    assert convert(fake, "600519.SH") == "600519.SH"
    assert convert(fake, "") == ""


# ----------------------------------------------------------------------
# ⑫~⑮ C 组潜伏问题：pytdx 市场码 / 名称解析剥后缀 / 名称兜底 / 交易所标注
# ----------------------------------------------------------------------
def test_pytdx_market_code_rejects_bse() -> None:
    """北交所不能落到「深市」兜底（会拼出 sz.920748；92x 还会被误判成沪市）。"""
    from data_provider.base import DataFetchError
    from data_provider.pytdx_fetcher import PytdxFetcher

    get_market_code = PytdxFetcher._get_market_code
    fake = object.__new__(PytdxFetcher)

    for code in ("920201", "430047", "832000", "920201.BJ", "BJ920201"):
        try:
            got = get_market_code(fake, code)
        except DataFetchError:
            continue
        raise AssertionError(f"{code} 未被拒绝：{got}")

    assert get_market_code(fake, "600519") == (1, "600519")
    assert get_market_code(fake, "600519.SH") == (1, "600519")
    assert get_market_code(fake, "sh600519") == (1, "600519")
    assert get_market_code(fake, "300750") == (0, "300750")
    assert get_market_code(fake, "000001.SZ") == (0, "000001")


def test_pytdx_stock_name_skips_bse() -> None:
    """北交所不在 pytdx 证券列表里：名称查询应直接返回 None，而不是去查 sz.920748。"""
    from data_provider.pytdx_fetcher import PytdxFetcher

    fake = object.__new__(PytdxFetcher)
    fake._stock_name_cache = {}

    assert PytdxFetcher.get_stock_name(fake, "920201") is None
    assert PytdxFetcher.get_stock_name(fake, "430047") is None
    assert PytdxFetcher.get_stock_name(fake, "BJ920748") is None
    assert fake._stock_name_cache == {}


def test_name_to_code_resolver_strips_bj_suffix(monkeypatch) -> None:
    """AkShare 名录若返回带 .BJ 的条目，映射键必须回落为裸码，否则名称解析对不上。"""
    import pandas as pd

    import src.services.name_to_code_resolver as resolver

    frame = pd.DataFrame(
        {
            "code": ["600519.SH", "300750.SZ", "920748.BJ", "430047.BJ"],
            "name": ["沪股样本", "深股样本", "北股样本", "北股样本二"],
        }
    )
    monkeypatch.setattr("akshare.stock_info_a_code_name", lambda: frame)
    monkeypatch.setattr(resolver, "_akshare_cache", None)
    try:
        mapping = resolver._get_akshare_name_to_code()
    finally:
        monkeypatch.setattr(resolver, "_akshare_cache", None)

    assert mapping is not None
    assert mapping["北股样本"] == "920748"
    assert mapping["北股样本二"] == "430047"
    assert mapping["沪股样本"] == "600519"
    assert mapping["深股样本"] == "300750"


def test_twelve_data_exchange_mapping_covers_bse() -> None:
    """交易所要按解析结果传递：北交所此前被标成 SZSE（等于向数据源问错交易所）。"""
    from data_provider.equity.twelve_data import _twelve_symbol
    from src.stock_platform.instruments import resolve_instrument

    assert _twelve_symbol(resolve_instrument("CNStock", "600519.SH"))["exchange"] == "SSE"
    assert _twelve_symbol(resolve_instrument("CNStock", "300750.SZ"))["exchange"] == "SZSE"
    bse = _twelve_symbol(resolve_instrument("CNStock", "920748.BJ"))
    assert bse["exchange"] == "BSE"
    assert bse["symbol"] == "920748"
    # 未知交易所仍回退 SZSE（保持既有行为）
    assert _twelve_symbol(resolve_instrument("CNStock", "000001.SZ"))["exchange"] == "SZSE"
