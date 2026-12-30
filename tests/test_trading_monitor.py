# -*- coding: utf-8 -*-
"""交易监控模块单测：LC/偏差引擎、三级提醒、留痕与调度去重。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.services.trading_monitor import journal
from src.services.trading_monitor.config import MonitorConfig
from src.services.trading_monitor.engine import (
    ACTION_ENTRY,
    ACTION_EXIT,
    LEVEL_DEVIATION_WARN,
    LEVEL_KEY_CONFIRM,
    LEVEL_STRONG_SIGNAL,
    evaluate,
)
from src.services.trading_monitor.service import TradingMonitorService, is_trading_session
from src.services.trading_monitor.snapshot import MarketSnapshot


def _config(**overrides) -> MonitorConfig:
    base = dict(enabled=True, cooldown_seconds=60)
    base.update(overrides)
    return MonitorConfig(**base)


PREDICTION = {
    "stock_code": "600519",
    "stock_name": "贵州茅台",
    "prev_close": 10.0,
    "open": 10.0,
    "high": 10.5,
    "low": 9.8,
    "close": 10.4,
    "target_date": "2026-12-10",
}


class EngineTest(unittest.TestCase):
    def test_strong_signal_and_entry(self):
        quote = {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_STRONG_SIGNAL)
        self.assertEqual(item["action"], ACTION_ENTRY)
        self.assertAlmostEqual(item["lc_actual_low_to_close_pct"], 8.673, places=2)
        self.assertGreaterEqual(item["match_score"], 75)
        # 留痕必需字段齐全
        for key in (
            "actual", "predicted", "dev_pct", "dev_avg_abs_pct",
            "lc_actual_low_to_high_pct", "lc_pred_low_to_close_pct",
        ):
            self.assertIn(key, item)

    def test_key_confirm_when_lc_between_confirm_and_strong(self):
        quote = {"open": 10.0, "high": 10.45, "low": 9.9, "price": 10.32}
        prediction = dict(PREDICTION, close=10.3, high=10.4, low=9.95)
        item = evaluate(prediction, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_KEY_CONFIRM)

    def test_exit_action_when_price_breaks_predicted_low(self):
        quote = {"open": 10.0, "high": 10.05, "low": 9.6, "price": 9.6}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["action"], ACTION_EXIT)
        self.assertTrue(any("跌破预测低点" in reason for reason in item["reasons"]))

    def test_deviation_warn_when_ohlc_mismatch(self):
        quote = {"open": 10.4, "high": 10.5, "low": 10.15, "price": 10.18}
        item = evaluate(PREDICTION, quote, _config())

        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["level"], LEVEL_DEVIATION_WARN)
        self.assertGreaterEqual(item["dev_avg_abs_pct"], 1.5)

    def test_insufficient_input_returns_none(self):
        self.assertIsNone(evaluate(PREDICTION, {"price": 10.0}, _config()))


class JournalTest(unittest.TestCase):
    def test_append_and_tail_skips_corrupt_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.jsonl"
            journal.append(path, {"stock_code": "600519", "level": "strong_signal"})
            with path.open("a", encoding="utf-8") as handle:
                handle.write("not-json\n")
            journal.append(path, {"stock_code": "000001", "level": "key_confirm"})

            rows = journal.tail(path, 10)
            self.assertEqual([row["stock_code"] for row in rows], ["600519", "000001"])

    def test_append_many_writes_all_lines_in_one_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.jsonl"
            records = [{"n": i, "code": f"{i:06d}"} for i in range(25)]
            written = journal.append_many(path, records)
            self.assertEqual(written, 25)
            lines = path.read_text(encoding="utf-8").strip().split("\n")
            self.assertEqual(len(lines), 25)
            self.assertEqual(json.loads(lines[-1])["n"], 24)
            # 空输入不创建/改写文件
            self.assertEqual(journal.append_many(path, []), 0)
            self.assertEqual(len(path.read_text(encoding="utf-8").strip().split("\n")), 25)

    def test_tail_reads_only_file_end_across_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.jsonl"
            # 每行 ~1KB、共 300 行 → 超过 64KB 读取块，验证从尾部跨块回读
            pad = "x" * 1000
            journal.append_many(path, [{"n": i, "pad": pad} for i in range(300)])
            rows = journal.tail(path, 50)
            self.assertEqual(len(rows), 50)
            self.assertEqual([row["n"] for row in rows], list(range(250, 300)))


class _FakeNotifier:
    def __init__(self):
        self.sent = 0

    def send_with_results(self, *_args, **_kwargs):
        self.sent += 1
        return None


class _FakeProvider:
    def __init__(self, quotes):
        self.quotes = quotes
        self.calls = 0

    def fetch(self, codes):
        self.calls += 1
        return MarketSnapshot(quotes=dict(self.quotes), fetched_at=1000.0, elapsed_ms=12.0)


class _ToggleProvider:
    """可切换「全市场失败」的 provider，用于验证回退快照隔离（P-11）。"""

    def __init__(self, full_quotes):
        self.full_quotes = full_quotes
        self.empty = False
        self.calls = 0

    def fetch(self, codes):
        self.calls += 1
        if self.empty:
            return MarketSnapshot(quotes={}, fetched_at=1000.0, error="snapshot_empty")
        wanted = set(codes)
        return MarketSnapshot(
            quotes={c: q for c, q in self.full_quotes.items() if c in wanted},
            fetched_at=1000.0,
            elapsed_ms=12.0,
        )


class ServiceTest(unittest.TestCase):
    def _service(self, tmp: str, *, now=1000.0):
        config = _config(alert_log_path=Path(tmp) / "alerts.jsonl")
        provider = _FakeProvider({
            "600519": {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
        })
        service = TradingMonitorService(
            config=config,
            provider=provider,
            now_provider=lambda: now,
            predictions_loader=lambda: ("2026-12-10", {"600519": dict(PREDICTION)}, False, "gen"),
            notifier=_FakeNotifier(),
            session_checker=lambda: True,
        )
        return service, provider, config

    def test_run_once_emits_and_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, provider, config = self._service(tmp)

            state = service.run_once()
            self.assertEqual(state["evaluated"], 1)
            self.assertEqual(state["counts"][LEVEL_STRONG_SIGNAL], 1)
            self.assertEqual(len(state["signals"]), 1)

            lines = journal.tail(config.alert_log_path, 10)
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0]["stock_code"], "600519")
            self.assertEqual(lines[0]["level"], LEVEL_STRONG_SIGNAL)
            self.assertIn("lc_actual_low_to_close_pct", lines[0])
            self.assertIn("actual_ohlc", lines[0])
            self.assertIn("predicted_ohlc", lines[0])
            self.assertIn("dev_pct", lines[0])

            # 强信号只在等级升高时推送一次
            self.assertEqual(service.notifier.sent, 1)

            # 同一等级、cooldown 内不重复写，也不重复推送
            service.run_once()
            self.assertEqual(len(journal.tail(config.alert_log_path, 10)), 1)
            self.assertEqual(service.notifier.sent, 1)

    def test_disabled_service_does_not_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, provider, _ = self._service(tmp)
            service.config = _config(enabled=False, alert_log_path=Path(tmp) / "a.jsonl")

            state = service.run_once()
            self.assertFalse(state["enabled"])
            self.assertEqual(provider.calls, 0)

    def test_latest_state_is_json_serializable(self):
        with tempfile.TemporaryDirectory() as tmp:
            service, _, _ = self._service(tmp)
            service.run_once()
            json.dumps(service.latest(), ensure_ascii=False)

    def test_snapshot_age_ms_respects_explicit_zero(self):
        """age_ms：显式 now=0.0 必须按 0.0 计算，不能被 falsy 判断替换成 time.time()。"""
        snap = MarketSnapshot(fetched_at=-1.0)  # 快照于 epoch 前 1 秒
        # now=0.0 → 年龄应为 1000ms；旧实现 `now or time.time()` 会算成数十年的毫秒数。
        self.assertAlmostEqual(snap.age_ms(0.0), 1000.0, places=3)
        # None 才回退到 time.time()
        self.assertGreaterEqual(snap.age_ms(None), 1000.0)

    def test_all_market_strong_signals_filters_sorts_and_caches(self):
        """全市场强信号：只留 strong、按 LC 降序、top_n 截断、TTL 缓存命中。"""
        with tempfile.TemporaryDirectory() as tmp:
            clock = {"now": 1000.0}
            config = _config(
                alert_log_path=Path(tmp) / "alerts.jsonl",
                all_strong_cache_s=15.0,
            )
            # 三只票：强信号 A(9%) / 强信号 B(7%) / 普通 C(1%)。
            predictions = {
                "600519": dict(PREDICTION),
                "000001": dict(PREDICTION, stock_code="000001", stock_name="平安银行"),
                "300750": dict(PREDICTION, stock_code="300750", stock_name="宁德时代"),
            }
            quotes = {
                "600519": {"name": "贵州茅台", "open": 10.0, "high": 11.0, "low": 9.8, "price": 10.7},
                "000001": {"name": "平安银行", "open": 10.0, "high": 10.75, "low": 9.8, "price": 10.5},
                "300750": {"name": "宁德时代", "open": 10.0, "high": 10.2, "low": 9.9, "price": 10.0},
            }
            provider = _FakeProvider(quotes)
            service = TradingMonitorService(
                config=config,
                provider=provider,
                now_provider=lambda: clock["now"],
                predictions_loader=lambda: ("2026-12-10", predictions, False, "gen"),
                notifier=_FakeNotifier(),
                session_checker=lambda: True,
            )

            result = service.all_market_strong_signals()
            self.assertEqual(result["scope"], "all")
            self.assertEqual(result["strong_total"], 2)
            self.assertEqual(len(result["signals"]), 2)
            self.assertEqual(result["signals"][0]["stock_code"], "600519")  # LC 更高在前
            self.assertEqual(result["signals"][1]["stock_code"], "000001")
            self.assertTrue(all(s["level"] == LEVEL_STRONG_SIGNAL for s in result["signals"]))
            self.assertEqual(provider.calls, 1)
            self.assertFalse(result["cache_hit"])

            # 切换 TOP5/TOP10 数量：走缓存截断，不重扫全市场。
            top1 = service.all_market_strong_signals(top_n=1)
            self.assertEqual(len(top1["signals"]), 1)
            self.assertEqual(top1["shown"], 1)
            self.assertEqual(top1["strong_total"], 2)
            self.assertTrue(top1["cache_hit"])
            self.assertEqual(provider.calls, 1)

            # 强制刷新：跳过缓存重扫。
            clock["now"] = 1002.0
            service.all_market_strong_signals(refresh=True)
            self.assertEqual(provider.calls, 2)

    def test_all_market_non_trading_session_skips_stale_quote_signals(self):
        """休市时行情价只是上一交易日收盘，不得据此生成实时强信号。"""
        with tempfile.TemporaryDirectory() as tmp:
            config = _config(
                alert_log_path=Path(tmp) / "alerts.jsonl",
                all_strong_cache_s=15.0,
            )
            provider = _FakeProvider({
                "600519": {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
            })
            service = TradingMonitorService(
                config=config,
                provider=provider,
                now_provider=lambda: 1000.0,
                predictions_loader=lambda: ("2026-12-21", {"600519": dict(PREDICTION)}, False, "gen"),
                notifier=_FakeNotifier(),
                session_checker=lambda: False,
            )

            result = service.all_market_strong_signals()
            self.assertFalse(result["session_active"])
            self.assertEqual(result["strong_total"], 0)
            self.assertEqual(result["signals"], [])
            self.assertEqual(result["quoted"], 0)
            self.assertEqual(result["evaluated"], 0)
            self.assertIn("非交易时段", result["note"])
            self.assertEqual(provider.calls, 0, "休市不应抓取上一交易日收盘价冒充实时价")

            # 盘中缓存也必须作废：不能让收盘后 TTL 内的旧强信号继续展示。
            service._all_strong_cache = {"signals": [{"stock_code": "600519"}]}
            service._all_strong_cache_at = 1000.0
            cached = service.all_market_strong_signals()
            self.assertFalse(cached["cache_hit"])
            self.assertEqual(cached["signals"], [])

    def test_stale_cache_invalidated_when_predictions_unavailable(self):
        """强制重扫发现预测不可用时必须作废旧缓存，避免下一轮继续展示陈旧强信号。"""
        with tempfile.TemporaryDirectory() as tmp:
            clock = {"now": 1000.0}
            predictions = {"600519": dict(PREDICTION)}
            quotes = {
                "600519": {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
            }
            provider = _FakeProvider(quotes)
            loader_state = {"data": predictions}

            def loader():
                return ("2026-12-10", loader_state["data"], False, "gen")

            service = TradingMonitorService(
                config=_config(alert_log_path=Path(tmp) / "alerts.jsonl", all_strong_cache_s=15.0),
                provider=provider,
                now_provider=lambda: clock["now"],
                predictions_loader=loader,
                notifier=_FakeNotifier(),
                session_checker=lambda: True,
            )

            # 1) 首次成功写入缓存（1 个强信号）。
            first = service.all_market_strong_signals()
            self.assertEqual(first["strong_total"], 1)
            self.assertFalse(first["cache_hit"])
            self.assertEqual(provider.calls, 1)

            # 2) 预测源变空 + 强制重扫：本次返回 prediction_unavailable，并作废缓存。
            loader_state["data"] = {}
            clock["now"] = 1002.0
            forced = service.all_market_strong_signals(refresh=True)
            self.assertEqual(forced["error"], "prediction_unavailable")
            self.assertEqual(forced["strong_total"], 0)

            # 3) 下一轮普通轮询（仍在原 TTL 内）不得命中已作废的缓存；
            #    预测恢复后应重新真实扫描，而不是返回旧强信号。
            loader_state["data"] = predictions
            clock["now"] = 1003.0  # < 1002 + 15，原缓存若未清除本应命中
            again = service.all_market_strong_signals()
            self.assertFalse(again["cache_hit"], "旧缓存必须在预测不可用时被作废")
            self.assertEqual(again["strong_total"], 1)
            self.assertEqual(provider.calls, 2)

    def test_all_market_strong_signals_no_side_effects(self):
        """全市场强信号只读：不写 journal、不推送、snapshot 级别不被覆盖。"""
        with tempfile.TemporaryDirectory() as tmp:
            service, _, config = self._service(tmp)
            service.all_market_strong_signals()
            self.assertEqual(len(journal.tail(config.alert_log_path, 10)), 0)
            self.assertEqual(service.notifier.sent, 0)
            self.assertEqual(service.latest()["evaluated"], 0)  # _latest 未被动过

    def test_all_market_fallback_never_uses_focused_snapshot(self):
        """P-11 回归：全市场取数失败只回退到上一份全市场快照，绝不降级为关注池行情。"""
        with tempfile.TemporaryDirectory() as tmp:
            clock = {"now": 1000.0}
            config = _config(
                alert_log_path=Path(tmp) / "alerts.jsonl",
                all_strong_cache_s=15.0,
            )
            # 全市场两只；focused 后台只抓其中一只（关注池子集）。
            predictions = {
                "600519": dict(PREDICTION),
                "000001": dict(PREDICTION, stock_code="000001", stock_name="平安银行"),
            }
            strong_quotes = {
                "600519": {"name": "贵州茅台", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
                "000001": {"name": "平安银行", "open": 10.0, "high": 10.9, "low": 9.8, "price": 10.65},
            }
            provider = _ToggleProvider(strong_quotes)
            service = TradingMonitorService(
                config=config,
                provider=provider,
                now_provider=lambda: clock["now"],
                predictions_loader=lambda: ("2026-12-10", predictions, False, "gen"),
                notifier=_FakeNotifier(),
                session_checker=lambda: True,
            )
            # 1) 首次成功：写入全市场专用缓存，2 只都被引用。
            first = service.all_market_strong_signals()
            self.assertEqual(first["quoted"], 2)
            self.assertEqual(first["strong_total"], 2)
            self.assertIsNone(first["fallback_scope"])
            self.assertIsNone(first["error"])

            # 2) 模拟 focused run_once 把「仅 1 只关注池」快照写入共享 _last_snapshot。
            focus_snapshot = MarketSnapshot(
                quotes={"600519": strong_quotes["600519"]},
                fetched_at=1000.0,
                elapsed_ms=5.0,
            )
            service._last_snapshot = focus_snapshot

            # 3) 全市场取数失败 + 强制刷新：必须回退到全市场快照（2 只），
            #    而非 focused 的 1 只，且明确标注 fallback_scope。
            provider.empty = True
            clock["now"] = 1004.0
            degraded = service.all_market_strong_signals(refresh=True)
            self.assertEqual(degraded["error"], "snapshot_refresh_failed_using_last")
            self.assertEqual(degraded["fallback_scope"], "all_market_last")
            self.assertEqual(degraded["quoted"], 2)  # 不是 1（关注池子集）
            self.assertEqual(degraded["strong_total"], 2)
            # 口径仍按全市场统计，与实际引用的全市场快照一致，不再串味。
            self.assertEqual(degraded["universe"], 2)
            self.assertEqual(degraded["scope"], "all")

            # 4) 全市场从未成功过时，focused 快照不得被当作回退来源。
            fresh = TradingMonitorService(
                config=config,
                provider=provider,
                now_provider=lambda: clock["now"],
                predictions_loader=lambda: ("2026-12-10", predictions, False, "gen"),
                notifier=_FakeNotifier(),
                session_checker=lambda: True,
            )
            fresh._last_snapshot = focus_snapshot
            no_fallback = fresh.all_market_strong_signals()
            self.assertEqual(no_fallback["quoted"], 0)
            self.assertEqual(no_fallback["strong_total"], 0)
            self.assertIsNone(no_fallback["fallback_scope"])
            self.assertIn(no_fallback["error"], ("snapshot_empty", None))


class SessionTest(unittest.TestCase):
    def test_weekend_is_not_session(self):
        from datetime import datetime

        self.assertFalse(is_trading_session(datetime(2026, 12, 12, 10, 0)))  # 周六

    def test_weekday_intraday_is_session(self):
        from datetime import datetime

        self.assertTrue(is_trading_session(datetime(2026, 12, 10, 10, 0)))


if __name__ == "__main__":
    unittest.main()
