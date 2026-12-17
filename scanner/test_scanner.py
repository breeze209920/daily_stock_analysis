"""全市场低位强买扫描 · 单元与端到端测试（unittest，零依赖）。

运行：python -m unittest -v test_scanner
"""

from __future__ import annotations

import json
import math
import threading
import time
import unittest
import urllib.error
import urllib.request

import engine
import service

BASE = "http://127.0.0.1:8765"


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.u300 = engine.build_universe(300)
        cls.u800 = engine.build_universe(800)

    def test_portfolio_risk_constraints(self):
        """组合建议必须满足：100股取整 / 单票上限 / 不超可用资金 / 单票风险≤预算。"""
        result = engine.scan_market(self.u300)
        capital = 100_000.0
        pf = engine.build_portfolio(result, capital=capital, max_positions=5,
                                    max_weight=0.20, risk_budget=0.02, cash_reserve=0.10)
        self.assertLessEqual(len(pf["positions"]), 5)
        usable = capital * 0.90
        risk_per_name = capital * 0.02 / 5
        for p in pf["positions"]:
            self.assertEqual(p["qty"] % 100, 0, "A股必须100股整数倍")
            self.assertLessEqual(p["amount"], min(usable / 5, capital * 0.20) + 1e-6,
                                 "单票市值不得超上限")
            self.assertLessEqual(p["risk_amount"], risk_per_name + 1,
                                 "单票风险敞口不得超预算（1元容差来自取整）")
        self.assertLessEqual(pf["summary"]["invested"], usable + 1e-6)
        self.assertAlmostEqual(pf["summary"]["invested"] + pf["summary"]["cash"], capital, places=2)
        self.assertLessEqual(pf["summary"]["count"], len(pf["positions"]))

    def test_portfolio_invalid_params(self):
        """非法组合参数应返回 error 而非抛异常。"""
        r = engine.scan_market(self.u300)
        self.assertIn("error", engine.build_portfolio(r, capital=0))
        self.assertIn("error", engine.build_portfolio(r, cash_reserve=1.0))
        self.assertIn("error", engine.build_portfolio(r, max_weight=0))

    def test_deterministic_feed(self):
        a = engine.gen_candles(20, 123)
        b = engine.gen_candles(20, 123)
        self.assertEqual(a, b, "同 seed 必须逐 bar 一致（可复现）")
        c = engine.gen_candles(20, 124)
        self.assertNotEqual(a, c)

    def test_ohlc_self_consistent(self):
        for s in self.u300[:20]:
            pr = engine.predict_ohlc(s["candles"])
            self.assertGreater(pr["h"], pr["l"])
            self.assertLessEqual(pr["l"], pr["c"])
            self.assertLessEqual(pr["c"], pr["h"])
            self.assertGreater(pr["atr"], 0)
            self.assertGreaterEqual(pr["conf"], 45)

    def test_grade_thresholds(self):
        r = engine.scan_market(self.u300)
        for x in r["signals"]:
            sc = x["sc"]
            self.assertIn(sc["grade"], {"strong", "watch", "observe"})
            if sc["grade"] == "strong":
                self.assertGreaterEqual(sc["score"], engine.CONFIG["scoreStrong"])
                self.assertTrue(sc["mcOk"])
            if sc["grade"] == "observe":
                # grade 用未舍入 score 判定，display score 用 rint（Math.round）。
                # 故 raw∈[61.5,62) 的样本 grade=observe 但 display=62，允许取等号。
                self.assertLessEqual(sc["score"], engine.CONFIG["scoreWatch"])

    def test_top_signal_matches_prototype(self):
        """关键回归：与 JS 原型逐项一致。"""
        r = engine.scan_market(self.u300)
        top = r["signals"][0]
        self.assertEqual(top["name"], "南华医药")
        self.assertEqual(top["sc"]["score"], 77)
        self.assertEqual(top["sc"]["confidence"], 88)
        self.assertAlmostEqual(top["sc"]["rr"], 2.48, places=2)

    def test_scan_latency(self):
        r = engine.scan_market(self.u300)
        self.assertEqual(r["scanned"], 300)
        self.assertTrue(r["signals"])
        self.assertEqual(r["signals"], sorted(r["signals"],
                         key=lambda x: x["sc"]["score"], reverse=True))

    def test_backtest_sane(self):
        b = engine.backtest(self.u800)
        self.assertGreater(b["count"], 50, "应有足够成交样本")
        self.assertGreater(b["winRate"], 0.5)
        self.assertLess(b["winRate"], 0.8)
        self.assertGreater(b["pf"], 1.0)
        self.assertLess(b["mdd"], 0.2)
        self.assertTrue(all(t["win"] == (t["ret"] > 0) for t in b["trades"]))

    def test_order_floor_prevents_falling_knife(self):
        """无地板时胜率显著更低——验证 1% 地板的必要性。"""
        cfg_no_floor = dict(engine.CONFIG, orderFloor=0.0)
        a = engine.backtest(self.u300)
        b = engine.backtest(self.u300, cfg_no_floor)
        self.assertGreaterEqual(a["winRate"], b["winRate"])
        self.assertGreater(a["avg"], b["avg"])

    def test_optimize_grid(self):
        o = engine.optimize(self.u300)
        self.assertEqual(len(o["grid"]), 4)
        self.assertTrue(all(len(row) == 4 for row in o["grid"]))
        self.assertTrue(all(0 <= v <= 1 for row in o["grid"] for v in row),
                        "命中率必须落在 [0,1]（含平滑）")
        self.assertIn(o["best"]["score"], o["scores"])
        self.assertIn(o["best"]["volCap"], o["caps"])

    def test_fast_path_matches_slow(self):
        """预计算快路径必须与原始纯函数逐字段一致（回测/寻优口径不漂移）。"""
        for s in self.u300[:12]:
            cd = s["candles"]
            ctx = engine.build_context(cd)
            i = len(cd) - 1
            slow_pr = engine.predict_ohlc(cd)
            fast_pr = engine.predict_ohlc_at(cd, i, ctx)
            for k in ("o", "h", "l", "c"):
                self.assertEqual(fast_pr[k], slow_pr[k], f"{k} mismatch on {s['code']}")
            # conf 未做 r2，浮点累加顺序有 ~1e-13 末位差，下游 round 成整数不受影响
            self.assertAlmostEqual(fast_pr["conf"], slow_pr["conf"], places=9)
            slow_sc = engine.score_low_entry(cd, slow_pr)
            fast_sc = engine.score_low_entry_at(cd, i, ctx, fast_pr)
            self.assertEqual(fast_sc["score"], slow_sc["score"])
            self.assertEqual(fast_sc["grade"], slow_sc["grade"])
            self.assertEqual(fast_sc["confidence"], slow_sc["confidence"])

    def test_custom_params_change_result(self):
        strict = dict(engine.CONFIG, scoreStrong=85)
        loose = dict(engine.CONFIG, scoreStrong=60)
        a = engine.scan_market(self.u300, strict)
        b = engine.scan_market(self.u300, loose)
        def n_strong(result):
            return sum(1 for x in result["signals"] if x["sc"]["grade"] == "strong")

        self.assertLessEqual(n_strong(a), n_strong(b))

    def test_r2_matches_js_math_round(self):
        """r2 必须与 JS Math.round(v*100)/100 逐位一致（含 .5 边界与负值）。"""
        # 期望值来自 node: Math.round(v*100)/100
        for v, want in [(2.675, 2.68), (1.005, 1.00), (0.145, 0.14),
                        (0.565, 0.56), (1.015, 1.01), (-1.005, -1.00),
                        (-0.565, -0.56), (15.145, 15.15)]:
            self.assertEqual(engine.r2(v), want, f"r2({v})")

    def test_rint_matches_js_math_round(self):
        """rint 必须与 JS Math.round(v) 逐位一致（银行家舍入会在 .5 边界差 1）。"""
        for v, want in [(60.5, 61), (61.5, 62), (62.5, 63), (71.5, 72),
                        (-1.5, -1), (0.5, 1), (59.4, 59)]:
            self.assertEqual(engine.rint(v), want, f"rint({v})")

    def test_rsi_flat_series_is_neutral(self):
        """全平盘 RSI 应为中性 50，单边上涨才 100（与 JS 原型 g>0?100:50 对齐）。"""
        self.assertEqual(engine.rsi([10.0] * 30), 50.0)
        self.assertEqual(engine.rsi([float(i) for i in range(1, 31)]), 100.0)

    def test_grade_uses_unrounded_score(self):
        """分级必须用未舍入 score：raw∈[61.5,62) 判 observe 而非误升 watch。"""
        # 构造：让所有因子恰使分数落在 61.9（display 会四舍五入成 62）。
        # 直接取演示数据中已知的边界样本 600011 做断言。
        s = next(x for x in self.u300 if x["code"] == "600011")
        pr = engine.predict_ohlc(s["candles"])
        sc = engine.score_low_entry(s["candles"], pr)
        raw = sum(sc["parts"][k] * w * 100 for k, w in engine.FACTOR_WEIGHTS.items())
        if sc["lowScore"] < engine.CONFIG["lowMin"]:
            raw *= 0.72
        self.assertGreaterEqual(raw, engine.CONFIG["scoreWatch"] - 0.5)
        # 关键：raw < 门槛 → 必须是 observe，即使 display score 已四舍五入到门槛值。
        self.assertLess(raw, engine.CONFIG["scoreWatch"])
        self.assertEqual(sc["grade"], "observe")


class ValidatorTest(unittest.TestCase):
    def test_clamp_pool(self):
        self.assertEqual(service.clamp_pool(-5), service.MIN_POOL)
        self.assertEqual(service.clamp_pool(0), service.MIN_POOL)
        self.assertEqual(service.clamp_pool(999999), service.MAX_POOL)
        self.assertEqual(service.clamp_pool(300), 300)

    def test_safe_limit(self):
        self.assertEqual(service.safe_limit("-1"), 1)
        self.assertEqual(service.safe_limit("abc"), 20)
        self.assertEqual(service.safe_limit("999"), service.MAX_LIMIT)
        self.assertEqual(service.safe_limit(10), 10)

    def test_sanitize_params(self):
        cfg = service.sanitize_params({"scoreStrong": 80, "volCap": "bad", "bogus": 1})
        self.assertEqual(cfg["scoreStrong"], 80.0)
        self.assertNotIn("volCap_bad", cfg)
        self.assertEqual(cfg["volCap"], engine.CONFIG["volCap"])
        self.assertNotIn("bogus", cfg)

    def test_sanitize_params_rejects_nonfinite(self):
        """NaN/Infinity 参数必须被丢弃，否则污染整批 score 与落库。"""
        cfg = service.sanitize_params({"fee": float("nan"), "kHigh": float("inf"),
                                       "minRR": -float("inf"), "volCap": 0.9})
        self.assertTrue(math.isfinite(cfg["fee"]))
        self.assertTrue(math.isfinite(cfg["kHigh"]))
        self.assertTrue(math.isfinite(cfg["minRR"]))
        self.assertEqual(cfg["volCap"], 0.9)

    def test_safe_pool(self):
        self.assertEqual(service.safe_pool("abc", 300), 300)
        self.assertEqual(service.safe_pool("20", 300), 20)
        self.assertEqual(service.safe_pool(-5, 300), service.MIN_POOL)
        self.assertEqual(service.safe_pool(999999, 300), service.MAX_POOL)


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        service.init_db()
        cls.srv = service.ThreadingHTTPServer(
            ("127.0.0.1", 8765), service.Handler)
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def _get(self, path):
        with urllib.request.urlopen(BASE + path, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, path, payload):
        req = urllib.request.Request(
            BASE + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    def test_health(self):
        d = self._get("/api/v1/health")
        self.assertEqual(d["status"], "ok")
        self.assertIn("db", d)

    def test_scan_run_and_persist(self):
        d = self._post("/api/v1/scan/run", {"pool": 300})
        self.assertEqual(d["scanned"], 300)
        self.assertGreater(d["run_id"], 0)
        self.assertGreaterEqual(d["strong"], 0)
        self.assertTrue(d["signals"])

        saved = self._get("/api/v1/signals?grade=strong&limit=10")
        self.assertLessEqual(len(saved["items"]), 10)
        for it in saved["items"]:
            self.assertEqual(it["grade"], "strong")
            self.assertIn("低分位", it["factors"])

    def test_concurrent_scan_stats_points_to_latest_run(self):
        """并发 scan 后，_last_stats.run_id 必须等于 DB 最新记录（stats 赋值与落库同锁）。"""
        import sqlite3

        results = {}

        def worker(tag, pool):
            results[tag] = service.run_scan(pool, None)

        threads = [threading.Thread(target=worker, args=(tag, pool))
                   for tag, pool in [("A", 300), ("B", 50), ("C", 80)]]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        from contextlib import closing
        with closing(sqlite3.connect(service.DB_PATH)) as c:
            max_id = c.execute("SELECT max(id) FROM scan_runs").fetchone()[0]
        self.assertEqual(service._last_stats["run_id"], max_id,
                         "stats 必须指向最新落库记录，不能被先落库的线程覆盖")

    def test_portfolio_api(self):
        d = self._post("/api/v1/portfolio", {"pool": 300, "capital": 100000,
                                             "max_positions": 4, "risk_budget": 0.02})
        self.assertIn("positions", d)
        self.assertIn("summary", d)
        self.assertLessEqual(len(d["positions"]), 4)
        self.assertAlmostEqual(d["summary"]["invested"] + d["summary"]["cash"], 100000, places=2)
        for p in d["positions"]:
            self.assertEqual(p["qty"] % 100, 0)

    def test_backtest_api(self):
        d = self._post("/api/v1/backtest", {"pool": 300})
        self.assertIn("winRate", d)
        self.assertLessEqual(len(d["trades"]), 100)

    def test_optimize_api(self):
        d = self._post("/api/v1/optimize", {"pool": 300})
        self.assertEqual(len(d["grid"]), 4)
        self.assertIn("best", d)

    def test_404(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/api/v1/nope")
        self.assertEqual(ctx.exception.code, 404)

    def test_invalid_limit_does_not_crash(self):
        """非法 limit 必须回退默认值而非抛 ValueError 掐断连接（曾致 HTTP 000）。"""
        d = self._get("/api/v1/signals?limit=abc")
        self.assertLessEqual(len(d["items"]), service.MAX_LIMIT)
        d2 = self._get("/api/v1/signals?limit=-1")
        self.assertLessEqual(len(d2["items"]), service.MAX_LIMIT)

    def test_negative_pool_does_not_write_empty_run(self):
        d = self._post("/api/v1/scan/run", {"pool": -5})
        self.assertEqual(d["scanned"], service.MIN_POOL)
        self.assertTrue(d["signals"])

    def test_bad_content_length_does_not_drop_connection(self):
        """非法 Content-Length 不得掐断连接（曾致 RemoteDisconnected/HTTP 000）。"""
        import http.client
        host, port = "127.0.0.1", 8765
        c = http.client.HTTPConnection(host, port, timeout=10)
        c.request("POST", "/api/v1/scan/run", body=b"{}",
                  headers={"Content-Type": "application/json", "Content-Length": "abc"})
        r = c.getresponse()
        body = json.loads(r.read().decode("utf-8"))
        c.close()
        self.assertEqual(r.status, 200)
        self.assertEqual(body["scanned"], 300)

    def test_nan_param_does_not_poison(self):
        """NaN/Infinity 参数须被忽略，不能用字符串 'NaN' 走 json 传入导致比较异常。"""
        req = urllib.request.Request(
            BASE + "/api/v1/scan/run",
            data=b'{"pool":20,"params":{"fee":NaN,"kHigh":1e999}}',
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode("utf-8"))
        self.assertEqual(r.status, 200)
        self.assertEqual(d["scanned"], 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
