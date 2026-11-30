# -*- coding: utf-8 -*-
"""Live-network tests for the akshare belong-board fallback, gated by ``@pytest.mark.network``.

Hit the REAL eastmoney ``push2.eastmoney.com/api/qt/stock/get`` endpoint, so they
run ONLY in the non-blocking "Network Smoke" cron (``pytest -m network``). The
blocking backend gate runs ``pytest -m "not network"`` (scripts/ci_gate.sh), so
these never gate a PR.

Machine-room reality (2026-11-12): the endpoint **intermittently** rejects
requests (``RemoteDisconnected`` in ~0.1s, occasionally brief allow windows), so
the asserted contract is:

- ``AkshareFetcher.get_belong_board`` NEVER raises and finishes within a bounded
  wall time (explicit 7s akshare timeout + 0.3s throttle must hold);
- when the transport is reachable and returns 200, the returned board record
  MUST satisfy the DataFrame contract (fail loud — a bad payload is a real bug);
- when the transport rejects the request, ``None`` + fail-open is the correct
  outcome (skip — cannot judge the contract from an unreachable feed);
- the manager-level fallback chain always holds: in-dictionary codes are served
  by the local warehouse dictionary first (申万 label), out-of-dictionary codes
  either come back with the 东财行业 label or stay empty — never raise.

``TestAkshareBelongBoardReachableBranch`` 补充 mock 数据（真实格式的东财 200 载荷），
离线钉住上述依赖 200 的 fail-loud 分支——即便真实端点处于 WAF 全拒窗口也能验证
「可达时兜底必须正确」。mock 不触网，跟随阻断门禁（``-m "not network"``）执行。

The offline suite (tests/test_belong_board_capability.py) pins the extraction
logic to frozen payloads; nothing here duplicates it.
"""

import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from data_provider.akshare_fetcher import AkshareFetcher
from data_provider.base import DataFetcherManager
from data_provider.warehouse_fetcher import WarehouseFetcher
from src.services.quant import industry_map

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PROBE_URL = "https://push2.eastmoney.com/api/qt/stock/get"
_PROBE_TIMEOUT = 8.0
#: akshare timeout=7 + 0.3s throttle + manager 开销的上界，证明「不会挂起」
_MAX_WALL_SECONDS = 20.0

#: 真实东财 200 响应模板（字段结构与 akshare 0.x ``stock_individual_info_em``
#: 的解析契约一致，已在传输层 mock 中被 akshare 真实解析代码验证）
_EM_RESPONSE_200_TEMPLATE = {
    "rc": 0,
    "rt": 4,
    "svr": 1821842983,
    "lt": 1,
    "full": 1,
    "data": {
        "f57": "301052",
        "f58": "果麦文化",
        "f84": 80000000,
        "f85": 60000000,
        "f127": "文化传媒",
        "f116": 3640000000.0,
        "f117": 2730000000.0,
        "f189": 20210901,
        "f43": 45.46,
    },
}


def _em_response_200(code: str, industry: str = "文化传媒") -> dict:
    """按真实响应结构构造指定代码的 200 载荷（模板深拷贝，避免用例间串扰）。

    Args:
        industry: 行业名；传 ``None`` 表示载荷缺失行业字段（模拟东财返回但无 f127）。
    """
    import copy

    payload = copy.deepcopy(_EM_RESPONSE_200_TEMPLATE)
    payload["data"]["f57"] = code
    if industry is None:
        payload["data"].pop("f127", None)
    else:
        payload["data"]["f127"] = industry
    return payload


def _pick_codes():
    """从本地股票池动态选一只在申万词典内的代码与一只不在的（词典更新后依然稳定）。"""
    mapping = industry_map.load_industry_map("sw1")
    pool_path = _REPO_ROOT / "data" / "a_share_pool.json"
    try:
        pool = json.loads(pool_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
        return None, None
    covered = next((s["code"] for s in pool if s.get("code") in mapping), None)
    missing = next((s["code"] for s in pool if s.get("code") not in mapping), None)
    return covered, missing


def _probe_endpoint(stock_code: str):
    """直接探测东财端点，区分「传输不可达」与「可达但兜底实现出错」。

    Returns:
        200 时返回 data 载荷 dict；传输层拒绝/超时返回 None（调用方 skip）。
    """
    market = 1 if stock_code.startswith("6") else 0
    try:
        resp = requests.get(
            _PROBE_URL,
            params={
                "fltt": "2",
                "invt": "2",
                "fields": "f57,f58,f127",
                "secid": f"{market}.{stock_code}",
            },
            timeout=_PROBE_TIMEOUT,
        )
        payload = resp.json()
        return payload.get("data") if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
        return None


@pytest.mark.network
class TestAkshareBelongBoardLiveNetwork(unittest.TestCase):
    """Cron-only smoke: assert the akshare fallback contract against the live feed."""

    def test_belong_board_contract_when_transport_reachable(self):
        """端点可达（探测 200）时，兜底必须返回合法板块记录；不可达则 skip。"""
        probe = _probe_endpoint("301052")
        if probe is None:
            self.skipTest("eastmoney endpoint unreachable (intermittent WAF) - cannot judge")

        fetcher = AkshareFetcher()
        start = time.perf_counter()
        df = fetcher.get_belong_board("301052")
        elapsed = time.perf_counter() - start

        # 墙钟上界：证明不会挂起（连接挂起场景由显式 timeout 兜住）
        self.assertLess(elapsed, _MAX_WALL_SECONDS, f"get_belong_board 耗时 {elapsed:.2f}s，疑似挂起")
        self.assertIsNotNone(
            df,
            "端点探测可达但兜底返回 None：要么 akshare 解析/提取逻辑回归，"
            "要么两次请求命中不同的 WAF 决策（重跑一次确认）",
        )
        self.assertEqual(list(df.columns), ["板块名称", "板块类型"])
        self.assertEqual(len(df), 1)
        industry = str(df.iloc[0]["板块名称"]).strip()
        self.assertTrue(industry, "板块名称为空")
        self.assertEqual(df.iloc[0]["板块类型"], "东财行业")

    def test_belong_board_never_raises_across_codes(self):
        """多只代码连续调用：结果只能是合法 DataFrame 或 None，绝不抛异常、不挂起。"""
        fetcher = AkshareFetcher()
        for code in ("600519", "301052", "000001"):
            start = time.perf_counter()
            df = fetcher.get_belong_board(code)  # 不得抛异常
            elapsed = time.perf_counter() - start
            self.assertLess(elapsed, _MAX_WALL_SECONDS, f"{code} 耗时 {elapsed:.2f}s，疑似挂起")
            if df is not None:
                self.assertEqual(list(df.columns), ["板块名称", "板块类型"])
                self.assertEqual(len(df), 1)

    def test_belong_board_matches_probe_industry(self):
        """探测载荷与兜底结果同窗口比对：f127（行业）应与提取的板块名称一致。"""
        probe = _probe_endpoint("600519")
        if probe is None:
            self.skipTest("eastmoney endpoint unreachable (intermittent WAF) - cannot judge")
        expected = str(probe.get("f127") or "").strip()
        if not expected:
            self.skipTest("probe 200 但载荷无 f127 行业字段 - 接口结构变更，人工确认")

        df = AkshareFetcher().get_belong_board("600519")
        self.assertIsNotNone(
            df, "端点可达且 f127 有值，但兜底返回 None - 解析/提取链路回归"
        )
        self.assertEqual(str(df.iloc[0]["板块名称"]).strip(), expected)


@pytest.mark.network
class TestManagerBelongBoardFallbackChainLive(unittest.TestCase):
    """Cron-only smoke: manager 级兜底链路在真实词典 + 真实端点下不回归。"""

    def test_in_dictionary_code_served_by_warehouse_first(self):
        """词典内代码：申万一级在前，且不依赖东财端点的可用性。"""
        covered, _ = _pick_codes()
        if not covered:
            self.skipTest("本地行业词典未覆盖股票池中的任何代码 - 词典未同步")
        manager = DataFetcherManager(fetchers=[WarehouseFetcher(), AkshareFetcher()])
        start = time.perf_counter()
        boards = manager.get_belong_boards(covered)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, _MAX_WALL_SECONDS)
        self.assertTrue(boards, f"{covered} 在词典内但未取到板块")
        self.assertEqual(boards[0]["type"], "申万一级行业")
        self.assertTrue(str(boards[0]["name"]).strip())

    def test_out_of_dictionary_code_falls_back_or_stays_empty(self):
        """词典外代码：要么东财兜底成功（东财行业标签），要么保持空（fail-open）——绝不抛异常。"""
        _, missing = _pick_codes()
        if not missing:
            self.skipTest("本地行业词典已覆盖全池（词典更新后无词典外样本）")
        manager = DataFetcherManager(fetchers=[WarehouseFetcher(), AkshareFetcher()])
        start = time.perf_counter()
        boards = manager.get_belong_boards(missing)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, _MAX_WALL_SECONDS)
        for board in boards:
            self.assertIn(board["type"], {"东财行业"})
            self.assertTrue(str(board["name"]).strip())


class TestAkshareBelongBoardReachableBranch(unittest.TestCase):
    """离线覆盖「端点可达 → fail loud」分支。

    传输层 mock 返回真实格式的东财 200 载荷（同时覆盖探测用的
    ``requests.get`` 与 akshare 1.20.44+ 改用的 ``requests.request``），使 Live
    类中依赖 200 的断言分支在 WAF 全拒窗口也能被钉住。不标 network：mock 不触网，
    阻断门禁（``-m "not network"``）照常执行。
    """

    def _install_transport_200(self, industry_by_code):
        """把 requests 传输层指到真实格式的 200 假传输，覆盖探测与 akshare 两条调用路径。

        akshare 1.20.44+ 的 ``stock_individual_info_em`` 改走
        ``akshare.utils.http.request``（内部即 ``requests.request``），不再经过
        ``requests.get``；因此这里同时 patch ``requests.get``（探测）与
        ``requests.request``（akshare），保证两条路径都命中同一份 200 载荷。
        """
        calls = []

        def _build_response(url, params):
            calls.append(str((params or {}).get("secid")))
            assert _PROBE_URL in url, f"mock 传输收到非预期 URL: {url}"
            code = str((params or {}).get("secid", "")).split(".")[-1]
            industry = industry_by_code.get(code, "文化传媒")
            payload = _em_response_200(code, industry)
            return SimpleNamespace(status_code=200, json=lambda: payload)

        def fake_get(url, params=None, timeout=None, **kwargs):
            return _build_response(url, params)

        def fake_request(method, url, params=None, **kwargs):
            return _build_response(url, params)

        patcher = patch.object(requests, "get", fake_get)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher_request = patch.object(requests, "request", fake_request)
        patcher_request.start()
        self.addCleanup(patcher_request.stop)
        return calls

    def test_reachable_branch_contract_assertions(self):
        """Live test 1 的 200 分支：可达时兜底必须返回合法板块记录。"""
        self._install_transport_200({"301052": "文化传媒"})
        probe = _probe_endpoint("301052")
        self.assertIsNotNone(probe, "mock 传输下探测必须 200")
        self.assertEqual(str(probe.get("f127", "")).strip(), "文化传媒")

        fetcher = AkshareFetcher()
        start = time.perf_counter()
        df = fetcher.get_belong_board("301052")
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, _MAX_WALL_SECONDS)
        self.assertIsNotNone(df, "端点可达但兜底返回 None - 解析/提取链路回归")
        self.assertEqual(list(df.columns), ["板块名称", "板块类型"])
        self.assertEqual(len(df), 1)
        self.assertEqual(str(df.iloc[0]["板块名称"]).strip(), "文化传媒")
        self.assertEqual(df.iloc[0]["板块类型"], "东财行业")

    def test_reachable_branch_probe_industry_consistency(self):
        """Live test 3 的 200 分支：f127 必须原样保留到板块名称（链路保真）。"""
        self._install_transport_200({"600519": "白酒"})
        probe = _probe_endpoint("600519")
        expected = str(probe.get("f127") or "").strip()
        self.assertEqual(expected, "白酒", "mock 传输下 f127 必须有值")

        df = AkshareFetcher().get_belong_board("600519")
        self.assertIsNotNone(df, "端点可达且 f127 有值，但兜底返回 None - 解析/提取链路回归")
        self.assertEqual(str(df.iloc[0]["板块名称"]).strip(), expected)

    def test_reachable_branch_missing_f127_fail_open(self):
        """200 但载荷缺 f127 行业字段（Live test 3 的 skip 分支 underlying 契约）：
        走 akshare 真实解析后必须 fail-open 返回 None，绝不抛异常。"""
        self._install_transport_200({"301052": None})
        probe = _probe_endpoint("301052")
        self.assertIsNotNone(probe, "mock 传输下探测必须 200")
        self.assertEqual(str(probe.get("f127") or "").strip(), "", "载荷应缺失 f127")

        fetcher = AkshareFetcher()
        start = time.perf_counter()
        df = fetcher.get_belong_board("301052")  # 不得抛异常
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, _MAX_WALL_SECONDS)
        self.assertIsNone(df, "200 但无行业字段时应 fail-open 返回 None")

    def test_reachable_branch_manager_fallback_dongcai_label(self):
        """Live test 5 的「兜底成功」半分支：词典外代码拿到东财行业标签。"""
        _, missing = _pick_codes()
        if not missing:
            self.skipTest("本地行业词典已覆盖全池（词典更新后无词典外样本）")
        self._install_transport_200({missing: "其他交运设备"})

        manager = DataFetcherManager(fetchers=[WarehouseFetcher(), AkshareFetcher()])
        start = time.perf_counter()
        boards = manager.get_belong_boards(missing)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, _MAX_WALL_SECONDS)
        self.assertTrue(boards, "端点可达（mock 200）时词典外代码应由东财兜底")
        self.assertEqual(boards[0]["type"], "东财行业")
        self.assertEqual(str(boards[0]["name"]).strip(), "其他交运设备")


if __name__ == "__main__":
    unittest.main()
