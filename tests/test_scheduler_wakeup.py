# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D5，#2630）：调度器唤醒通道与实例隔离回归。

- stop()/SIGTERM 立即唤醒主循环（原 time.sleep(30) 最长延迟 30s 退出）；
- 信号处理器无锁 + on_shutdown 回调（防处理器与主线程 wait 重入死锁）；
- schedule 实例隔离（多 Scheduler 不再共享模块级全局 job 表）。
"""
import threading
import time
import unittest

try:
    import schedule as real_schedule
    HAS_REAL_SCHEDULE = hasattr(real_schedule, "Scheduler")
except ImportError:
    real_schedule = None
    HAS_REAL_SCHEDULE = False

from src.scheduler import GracefulShutdown, Scheduler, _WakeupChannel


class WakeupChannelTestCase(unittest.TestCase):
    def test_notify_wakes_waiter_immediately(self):
        channel = _WakeupChannel()
        try:
            result = {}

            def waiter():
                result["woke"] = channel.wait(timeout=10.0)

            thread = threading.Thread(target=waiter, daemon=True)
            thread.start()
            time.sleep(0.05)  # 让 waiter 先进入 wait
            channel.notify()
            thread.join(timeout=5.0)

            self.assertFalse(thread.is_alive())
            self.assertTrue(result.get("woke"))
        finally:
            channel.close()

    def test_wait_returns_false_on_timeout(self):
        channel = _WakeupChannel()
        try:
            start = time.monotonic()
            woke = channel.wait(timeout=0.2)
            elapsed = time.monotonic() - start
            self.assertFalse(woke)
            self.assertLess(elapsed, 2.0)
        finally:
            channel.close()

    def test_notify_before_wait_is_sticky(self):
        channel = _WakeupChannel()
        try:
            channel.notify()
            start = time.monotonic()
            self.assertTrue(channel.wait(timeout=0.1))
            self.assertLess(time.monotonic() - start, 1.0)
        finally:
            channel.close()


class GracefulShutdownCallbackTestCase(unittest.TestCase):
    def test_signal_handler_invokes_on_shutdown_without_locks(self):
        channel = _WakeupChannel()
        handler = GracefulShutdown(register_signals=False, on_shutdown=channel.notify)
        try:
            handler._signal_handler(15, None)
            self.assertTrue(handler.shutdown_requested)
            self.assertEqual(handler.shutdown_signal, 15)
            self.assertTrue(channel.wait(timeout=1.0))
        finally:
            channel.close()

    def test_should_shutdown_is_lock_free_after_signal(self):
        handler = GracefulShutdown(register_signals=False)
        handler._signal_handler(2, None)
        self.assertTrue(handler.should_shutdown)


class SchedulerWakeupTestCase(unittest.TestCase):
    def test_stop_wakes_run_loop_promptly(self):
        scheduler = Scheduler(schedule_time="23:59", register_signals=False)
        exited = threading.Event()

        def runner():
            scheduler.run()
            exited.set()

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        time.sleep(0.3)  # 让 run() 进入唤醒等待

        start = time.monotonic()
        scheduler.stop()
        self.assertTrue(exited.wait(timeout=5.0), "stop() 未能及时唤醒主循环退出")
        self.assertLess(time.monotonic() - start, 4.0)
        self.assertFalse(thread.is_alive())

    def test_late_start_after_stop_is_ignored(self):
        scheduler = Scheduler(schedule_time="23:59", register_signals=False)
        scheduler._stop_requested = True
        # run() 应直接返回（迟到的启动请求）
        scheduler.run()
        self.assertFalse(scheduler._running)

    @unittest.skipUnless(HAS_REAL_SCHEDULE, "real schedule library required")
    def test_scheduler_instances_are_isolated(self):
        a = Scheduler(schedule_time="09:20", register_signals=False)
        b = Scheduler(schedule_time="15:10", register_signals=False)
        try:
            a.set_daily_task(lambda: None, run_immediately=False)
            b.set_daily_task(lambda: None, run_immediately=False)
            self.assertEqual(len(a.schedule.get_jobs()), 1)
            self.assertEqual(len(b.schedule.get_jobs()), 1)
            self.assertIsNot(a.schedule, b.schedule)
        finally:
            a.stop()
            b.stop()

    def test_next_run_time_handles_missing_next_run(self):
        scheduler = Scheduler(schedule_time="18:00", register_signals=False)
        try:
            class _Job:
                next_run = None

            class _FakeSchedule:
                def get_jobs(self):
                    return [_Job()]

            scheduler.schedule = _FakeSchedule()
            self.assertEqual(scheduler._get_next_run_time(), "未设置")
        finally:
            scheduler.stop()


if __name__ == "__main__":
    unittest.main()
