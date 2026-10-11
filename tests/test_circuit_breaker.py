# -*- coding: utf-8 -*-
"""CircuitBreaker 状态机单元测试（CLOSED / OPEN / HALF_OPEN 与冷却退避）。

覆盖此前缺失的分支：
- CLOSED 下累计失败达阈值 → OPEN
- OPEN 期间不可用，冷却到期 → HALF_OPEN
- HALF_OPEN 成功 → CLOSED（并重置失败计数）
- HALF_OPEN 失败 → 回到 OPEN 且冷却按指数退避
- record_inconclusive 的作用域（CLOSED 空操作 / HALF_OPEN 重新冷却）
- reset(source) / reset() / get_snapshot 的行为
- 筹码专用熔断器的策略不弱于实时行情熔断器（更保守）
"""

import json
import os
import tempfile
import time
import unittest

from data_provider.realtime_types import (
    CircuitBreaker,
    get_chip_circuit_breaker,
    get_realtime_circuit_breaker,
)


class CircuitBreakerStateMachineTestCase(unittest.TestCase):
    def test_unknown_source_starts_closed_and_available(self):
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60.0)

        self.assertTrue(breaker.is_available("brand_new"))
        self.assertEqual(breaker.get_status()["brand_new"], CircuitBreaker.CLOSED)

    def test_failures_below_threshold_keep_source_closed(self):
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60.0)

        breaker.record_failure("s", "e1")
        breaker.record_failure("s", "e2")

        self.assertTrue(breaker.is_available("s"))
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.CLOSED)
        self.assertEqual(breaker.get_snapshot()["s"]["failures"], 2)

    def test_threshold_failures_open_and_block_the_source(self):
        breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=60.0)

        breaker.record_failure("s", "e1")
        breaker.record_failure("s", "e2")

        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.OPEN)
        self.assertFalse(breaker.is_available("s"))
        self.assertEqual(breaker.get_snapshot()["s"]["last_error"], "e2")

    def test_success_after_failures_below_threshold_resets_counter(self):
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60.0)

        breaker.record_failure("s", "e1")
        breaker.record_success("s")
        breaker.record_failure("s", "e2")
        breaker.record_failure("s", "e3")

        # 计数已重置，两次失败不足以熔断
        self.assertTrue(breaker.is_available("s"))
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.CLOSED)

    def test_cooldown_elapsed_moves_open_to_half_open(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=0.01, half_open_max_calls=1)

        breaker.record_failure("s", "boom")
        self.assertFalse(breaker.is_available("s"))

        time.sleep(0.02)

        self.assertTrue(breaker.is_available("s"))
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.HALF_OPEN)

    def test_half_open_success_closes_and_resets_failures(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=0.01, half_open_max_calls=1)

        breaker.record_failure("s", "boom")
        time.sleep(0.02)
        self.assertTrue(breaker.is_available("s"))

        breaker.record_success("s")

        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.CLOSED)
        self.assertEqual(breaker.get_snapshot()["s"]["failures"], 0)
        self.assertIsNone(breaker.get_snapshot()["s"]["last_error"])

    def test_half_open_failure_reopens_the_breaker(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=0.01, half_open_max_calls=1)

        breaker.record_failure("s", "boom")
        time.sleep(0.02)
        self.assertTrue(breaker.is_available("s"))

        breaker.record_failure("s", "still broken")

        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.OPEN)
        self.assertFalse(breaker.is_available("s"))

    def test_inconclusive_only_affects_half_open(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=0.01, half_open_max_calls=1)

        # CLOSED 下是空操作：不计数、不改变状态
        breaker.record_inconclusive("s")
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.CLOSED)
        self.assertEqual(breaker.get_snapshot()["s"]["failures"], 0)

        # 先正常熔断，冷却后进入 HALF_OPEN
        breaker.record_failure("s", "boom")
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.OPEN)
        time.sleep(0.02)
        self.assertTrue(breaker.is_available("s"))
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.HALF_OPEN)

        # HALF_OPEN 下探测结果不确定 → 回到 OPEN 重新冷却
        breaker.record_inconclusive("s")
        self.assertEqual(breaker.get_status()["s"], CircuitBreaker.OPEN)


class CircuitBreakerBackoffTestCase(unittest.TestCase):
    def test_cooldown_backoff_doubles_then_caps_at_four_times(self):
        breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=100.0)

        self.assertEqual(breaker._effective_cooldown_seconds({"failures": 0}), 100.0)
        self.assertEqual(breaker._effective_cooldown_seconds({"failures": 2}), 100.0)
        self.assertEqual(breaker._effective_cooldown_seconds({"failures": 3}), 200.0)
        self.assertEqual(breaker._effective_cooldown_seconds({"failures": 4}), 400.0)
        # 上限 4 倍，避免持续失败导致无限拉长冷却
        self.assertEqual(breaker._effective_cooldown_seconds({"failures": 9}), 400.0)

    def test_snapshot_exposes_effective_cooldown(self):
        breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=50.0)
        breaker.record_failure("s", "e1")
        breaker.record_failure("s", "e2")
        breaker.record_failure("s", "e3")

        snapshot = breaker.get_snapshot()["s"]
        self.assertEqual(snapshot["state"], CircuitBreaker.OPEN)
        self.assertEqual(snapshot["failures"], 3)
        self.assertEqual(snapshot["effective_cooldown_seconds"], 100.0)


class CircuitBreakerResetTestCase(unittest.TestCase):
    def test_reset_single_source_keeps_others(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60.0)
        breaker.record_failure("a", "x")
        breaker.record_failure("b", "y")

        breaker.reset("a")

        self.assertNotIn("a", breaker.get_status())
        self.assertEqual(breaker.get_status()["b"], CircuitBreaker.OPEN)
        self.assertTrue(breaker.is_available("a"))

    def test_reset_all_clears_every_source(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60.0)
        breaker.record_failure("a", "x")
        breaker.record_failure("b", "y")

        breaker.reset()

        self.assertEqual(breaker.get_status(), {})
        self.assertTrue(breaker.is_available("a"))
        self.assertTrue(breaker.is_available("b"))


class ChipCircuitBreakerPolicyTestCase(unittest.TestCase):
    def tearDown(self):
        get_chip_circuit_breaker().reset()

    def test_chip_breaker_is_at_least_as_conservative_as_realtime(self):
        """筹码接口更不稳定，其熔断策略不应比实时行情更激进。"""
        chip = get_chip_circuit_breaker()
        realtime = get_realtime_circuit_breaker()

        self.assertLessEqual(chip.failure_threshold, realtime.failure_threshold)
        self.assertGreaterEqual(chip.cooldown_seconds, realtime.cooldown_seconds)

    def test_chip_breaker_true_after_two_transport_failures(self):
        """回归：筹码源连续两次传输层失败必须真的熔断（否则每次都白等硬超时）。"""
        breaker = get_chip_circuit_breaker()
        breaker.reset()

        breaker.record_failure("akshare_chip", "RemoteDisconnected")
        breaker.record_failure("akshare_chip", "hard timeout")

        self.assertFalse(breaker.is_available("akshare_chip"))
        self.assertEqual(breaker.get_status()["akshare_chip"], CircuitBreaker.OPEN)


class CircuitBreakerPersistenceTestCase(unittest.TestCase):
    """熔断状态跨进程重启保留：重启后不该重新探测已知被封的数据源。"""

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self._tmpdir.name, "chip_circuit_breaker.json")
        get_chip_circuit_breaker().reset()

    def tearDown(self):
        get_chip_circuit_breaker().reset()
        self._tmpdir.cleanup()

    def _new_breaker(self, *, cooldown_seconds: float = 600.0) -> CircuitBreaker:
        """模拟「进程重启」：用同一个 state_file 新建实例。"""
        return CircuitBreaker(
            failure_threshold=2,
            cooldown_seconds=cooldown_seconds,
            half_open_max_calls=1,
            state_file=self.state_file,
        )

    def test_open_state_survives_restart(self):
        breaker = self._new_breaker()
        breaker.record_failure("akshare_chip", "RemoteDisconnected")
        breaker.record_failure("akshare_chip", "hard timeout")
        self.assertFalse(breaker.is_available("akshare_chip"))
        self.assertTrue(os.path.exists(self.state_file))

        restarted = self._new_breaker()

        self.assertFalse(restarted.is_available("akshare_chip"))
        self.assertEqual(restarted.get_status()["akshare_chip"], CircuitBreaker.OPEN)
        self.assertEqual(restarted.get_snapshot()["akshare_chip"]["failures"], 2)

    def test_expired_cooldown_is_not_restored(self):
        """冷却已过期的记录不恢复：交给正常的半开探测流程。"""
        breaker = self._new_breaker(cooldown_seconds=0.01)
        breaker.record_failure("akshare_chip", "boom")
        breaker.record_failure("akshare_chip", "boom")
        time.sleep(0.03)

        restarted = self._new_breaker(cooldown_seconds=0.01)

        self.assertTrue(restarted.is_available("akshare_chip"))

    def test_half_open_snapshot_is_restored_as_open(self):
        """半开是「探测名额已用掉」的瞬态，跨重启应还原为 OPEN 重新计时。"""
        breaker = self._new_breaker(cooldown_seconds=0.01)
        breaker.record_failure("akshare_chip", "boom")
        breaker.record_failure("akshare_chip", "boom")
        time.sleep(0.02)
        self.assertTrue(breaker.is_available("akshare_chip"))
        self.assertEqual(breaker.get_status()["akshare_chip"], CircuitBreaker.HALF_OPEN)
        breaker._persist_state_locked()

        # 重启后用较长冷却，保证这条记录不会被「冷却已过期」规则丢弃
        restarted = self._new_breaker(cooldown_seconds=600.0)

        self.assertEqual(restarted.get_status()["akshare_chip"], CircuitBreaker.OPEN)
        # 重新计时：立即探测应被拒绝（不会把上次用掉的探测名额带过重启）
        self.assertFalse(restarted.is_available("akshare_chip"))
        self.assertEqual(restarted.get_snapshot()["akshare_chip"]["failures"], 2)

    def test_success_clears_persisted_state(self):
        breaker = self._new_breaker()
        breaker.record_failure("akshare_chip", "boom")
        breaker.record_failure("akshare_chip", "boom")
        self.assertTrue(os.path.exists(self.state_file))

        breaker.record_success("akshare_chip")

        self.assertEqual(json.loads(_read(self.state_file)), {})
        self.assertTrue(self._new_breaker().is_available("akshare_chip"))

    def test_reset_clears_persisted_state(self):
        breaker = self._new_breaker()
        breaker.record_failure("akshare_chip", "boom")
        breaker.record_failure("akshare_chip", "boom")
        breaker.reset()

        self.assertEqual(json.loads(_read(self.state_file)), {})
        self.assertTrue(self._new_breaker().is_available("akshare_chip"))

    def test_corrupt_state_file_is_ignored(self):
        with open(self.state_file, "w", encoding="utf-8") as handle:
            handle.write("{ this is not json")

        breaker = self._new_breaker()

        self.assertTrue(breaker.is_available("akshare_chip"))
        self.assertEqual(breaker.get_status()["akshare_chip"], CircuitBreaker.CLOSED)

    def test_breaker_without_state_file_does_not_touch_disk(self):
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=60.0)
        breaker.record_failure("s", "boom")

        self.assertFalse(breaker.is_available("s"))
        self.assertFalse(os.path.exists(self.state_file))


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


if __name__ == "__main__":
    unittest.main()
