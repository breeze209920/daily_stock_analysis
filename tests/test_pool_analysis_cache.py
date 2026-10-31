# -*- coding: utf-8 -*-
"""公共池报告（pool_analysis_cache）单测：写回、读取、过期判定、预热优先级与批量、回填。

隔离要点：``DatabaseManager`` 是单例（第二次传入的 db_url 会被忽略，实测 a is b），
而 ``reset_instance()`` 会把已构造好的实例变成"未正确初始化"（写事务直接失败）。
所以这里**只在模块开始时构造一次临时库**，全程不再 reset；用例之间靠不同代码 + 增量断言隔离。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from src.services import pool_analysis_cache as pool
from src.storage import AnalysisHistory, DatabaseManager, PoolAnalysis


def test_stale_codes_handles_full_ledger_universe(pool_db):
    """候选池是全量台账（5000+ 只）：分批查，不能撞 SQLite 的 999 绑定变量上限。

    回归点（2026-10-16 线上）：不分批时预热接口 500（too many SQL variables），
    后台定时器每跳静默失败 —— 池子因此一直爬不动。
    """
    codes = [f"{600000 + i:06d}" for i in range(1500)]
    assert pool_db.upsert_pool_analysis(codes[10], {"meta": {}}, source="backfill")

    stale = pool_db.pool_analysis_stale_codes(codes, 12)
    assert codes[10] not in stale          # 已新鲜 → 不补
    assert len(stale) == len(codes) - 1    # 其余都要补
    assert stale[0] == codes[0]            # 保序


@pytest.fixture(scope="module")
def pool_db(tmp_path_factory):
    """模块级临时"全局库"：一次构造，全程复用。"""
    tmp = tmp_path_factory.mktemp("pool")
    DatabaseManager.reset_instance()
    manager = DatabaseManager(f"sqlite:///{tmp / 'global.db'}")
    return manager


@pytest.fixture(autouse=True)
def _patch_global(pool_db, monkeypatch):
    monkeypatch.setattr(DatabaseManager, "get_global_instance", classmethod(lambda cls: pool_db))


@pytest.fixture(autouse=True)
def _isolated_miss_ledger(tmp_path, monkeypatch):
    """「最近点开过」现在会落盘（跨进程共享）：单测一律指向临时文件，别写进仓库 data/。"""
    monkeypatch.setenv("POOL_ANALYSIS_MISS_FILE", str(tmp_path / "pool_misses.json"))


@pytest.fixture(autouse=True)
def _isolated_writeback_ledger(tmp_path, monkeypatch):
    """写回失败台账同样会落盘：单测指向临时文件，别写进仓库 data/。"""
    monkeypatch.setenv("POOL_ANALYSIS_WRITEBACK_LEDGER", str(tmp_path / "pool_writeback_failures.json"))


@pytest.fixture(autouse=True)
def _isolated_full_price_file(tmp_path, monkeypatch):
    """候选池现在会合并全量四价文件（全市场口径），单测必须隔离本机真实文件。"""
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(tmp_path / "missing_four_price.json"))


def _seeded_ledger(tmp_path, monkeypatch, codes):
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
    for code in codes:
        conn.execute(
            "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (code, code, "2026-10-19", "2026-10-16T19:42:46", 10.0, 10.0, 10.5, 9.8, 10.4,
             3.0, 70.0, "engine", None, None, None, None),
        )
    conn.commit()
    conn.close()
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(path))
    pool._UNIVERSE_CACHE.update({"at": 0.0, "size": 0})


class _FakeQueue:
    """任务队列替身：只实现预热闸门要看的那两件事（在跑任务 + 拿用户提交）。"""

    def __init__(self, *, pending=0, processing=0, max_workers=3, pool_pending=0, pool_processing=0):
        self.max_workers = max_workers
        self.submitted: list[str] = []
        self._tasks = [
            _FakeTask("pending", "api") for _ in range(pending)
        ] + [
            _FakeTask("processing", "api") for _ in range(processing)
        ] + [
            _FakeTask("pending", "pool_warmup") for _ in range(pool_pending)
        ] + [
            _FakeTask("processing", "pool_warmup") for _ in range(pool_processing)
        ]

    def get_task_stats(self):
        pending = sum(1 for t in self._tasks if t.status == "pending")
        processing = sum(1 for t in self._tasks if t.status == "processing")
        return {"pending": pending, "processing": processing}

    def list_pending_tasks(self):
        return list(self._tasks)

    def submit_tasks_batch(self, stock_codes, **_kwargs):
        self.submitted.extend(stock_codes)
        return (list(stock_codes), [])


class _FakeTask:
    def __init__(self, status: str, query_source: str):
        self.status = status
        self.query_source = query_source


def test_upsert_and_read_reports_age_and_stale(pool_db):
    payload = {
        "meta": {"stock_code": "600519", "stock_name": "贵州茅台"},
        "summary": {"analysis_summary": "x"},
    }
    assert pool_db.upsert_pool_analysis("600519", payload, stock_name="贵州茅台", source="user")

    row = pool.get_pool_report("600519")
    assert row["stock_code"] == "600519"
    assert row["report"]["meta"]["stock_code"] == "600519"
    assert row["stale"] is False and row["age_seconds"] is not None

    old = datetime.now() - timedelta(hours=pool.DEFAULT_MAX_AGE_HOURS + 2)
    with pool_db.get_session() as session:
        session.query(PoolAnalysis).filter(PoolAnalysis.stock_code == "600519").update(
            {"generated_at": old}
        )
        session.commit()
    aged = pool.get_pool_report("600519")
    assert aged["stale"] is True
    assert aged["report"]["meta"]["stock_code"] == "600519"
    assert pool.get_pool_report("999999") is None


def test_stale_codes_respects_freshness_window(pool_db):
    assert pool_db.upsert_pool_analysis("000001", {"meta": {}}, source="user")
    with pool_db.get_session() as session:
        session.query(PoolAnalysis).filter(PoolAnalysis.stock_code == "000001").update(
            {"generated_at": datetime.now() - timedelta(hours=30)}
        )
        session.commit()

    assert pool_db.pool_analysis_stale_codes(["000001"], 12) == ["000001"]
    assert pool_db.pool_analysis_stale_codes(["000001"], 48) == []
    assert pool_db.pool_analysis_stale_codes(["999999"], 48) == ["999999"]


def test_warmup_priority_order_is_rank_then_screening_then_watchlist(monkeypatch):
    pool._RECENT_MISSES.clear()
    pool.note_pool_miss("600000")
    pool.note_pool_miss("600000")            # 重复点只保留最新一条
    monkeypatch.setattr(pool, "_four_price_rank_codes", lambda limit=60: ["600001", "600002"])
    monkeypatch.setattr(pool, "_screening_codes", lambda limit=60: ["600002", "600003"])
    monkeypatch.setattr(pool, "_watched_codes", lambda limit=120: ["600004"])
    monkeypatch.setattr(pool, "_ledger_universe_codes", lambda: ["600004", "600005"])

    # 优先级 0 = 最近点开过但池里没有的票（浏览即预热）
    assert pool.warmup_priority_codes() == [
        "600000", "600001", "600002", "600003", "600004", "600005"
    ]
    pool._RECENT_MISSES.clear()


def test_recent_miss_window_expires_old_clicks(tmp_path, monkeypatch):
    """时间窗：窗口外的老点击不再占最优先位（默认 2 小时）。"""
    import time as _time

    pool._RECENT_MISSES.clear()
    pool.note_pool_miss("600102")
    # 600101 是 3 小时前点的：内存与落盘台账都改成老时间戳 → 窗口（2h）内只剩 600102
    old = _time.time() - 3 * 3600
    pool._RECENT_MISSES.appendleft(("600101", old))
    (tmp_path / "pool_misses.json").write_text(json.dumps({"600101": old}), encoding="utf-8")

    assert pool.recent_miss_codes() == ["600102"]
    assert pool.recent_miss_codes(window_seconds=4 * 3600) == ["600102", "600101"]
    pool._RECENT_MISSES.clear()


def test_warmup_submits_only_stale_and_respects_batch_cap(monkeypatch, pool_db):
    monkeypatch.setattr(
        pool, "warmup_priority_codes", lambda rank_limit=60: ["300001", "300002", "300003"]
    )
    queue = _FakeQueue()
    monkeypatch.setattr("src.services.task_queue.get_task_queue", lambda: queue)
    assert pool_db.upsert_pool_analysis("300001", {"meta": {}}, source="user")   # 已新鲜 → 跳过

    out = pool.submit_warmup(limit=1)
    assert out["ok"] is True and out["submitted"] == 1
    assert queue.submitted == ["300002"]

    # 已入队但报告还没落池的票仍算"过期"（真去重由任务队列负责）
    out2 = pool.submit_warmup(limit=5)
    assert out2["submitted"] == 2
    # 300002 会被再提交一次（它的报告还没落池）；线上这一步由队列自身的重复检测收敛
    assert queue.submitted == ["300002", "300002", "300003"]


def test_warmup_gate_reserves_a_worker_and_yields_to_users(monkeypatch):
    """预算闸：池子最多占 max_workers-1 个位子，用户一排队就整跳让路。

    回归点（2026-10-17 线上）：老实现要求队列 pending+processing 全为 0，
    于是**池子自己提交的那批任务**把下一跳挡在门外，日志每跳都是 queue_busy，
    池子停在 248 只不动 —— 批量调多大都没用。
    """
    monkeypatch.setattr(pool, "warmup_priority_codes", lambda rank_limit=60: ["300009"])

    user_waiting = _FakeQueue(pending=1)
    monkeypatch.setattr("src.services.task_queue.get_task_queue", lambda: user_waiting)
    out = pool.submit_warmup(limit=5)
    assert out["skipped"] == "user_waiting" and out["submitted"] == 0
    assert user_waiting.submitted == []

    pool_full = _FakeQueue(pool_processing=2)   # 3 个 worker，留 1 个给用户 → 份额 2
    monkeypatch.setattr("src.services.task_queue.get_task_queue", lambda: pool_full)
    out2 = pool.submit_warmup(limit=5)
    assert out2["skipped"] == "pool_full" and out2["submitted"] == 0

    # 池子自己只占 1 个 → 还剩 1 个份额，能继续补（这正是老实现做不到的）
    room = _FakeQueue(pool_processing=1)
    monkeypatch.setattr("src.services.task_queue.get_task_queue", lambda: room)
    out3 = pool.submit_warmup(limit=5)
    assert out3["submitted"] == 1 and room.submitted == ["300009"]
    assert out3["queue"]["pool_cap"] == 2


def test_queue_warmup_snapshot_counts_pool_and_user_separately():
    queue = _FakeQueue(pending=1, processing=2, pool_pending=1, pool_processing=1, max_workers=3)
    snap = pool.queue_warmup_snapshot(queue)
    assert (snap["user_pending"], snap["user_processing"]) == (1, 2)
    assert (snap["pool_pending"], snap["pool_processing"]) == (1, 1)
    assert snap["pool_busy"] == 2 and snap["pool_cap"] == 2
    assert snap["reason"] == "user_waiting" and snap["budget"] == 0

    # 队列读不到（服务异常）→ 保守不补，但别抛
    assert pool.queue_warmup_snapshot(None)["budget"] == 0


def test_single_worker_machine_only_borrows_when_queue_is_empty():
    """线上 `.env: MAX_WORKERS=1`：没有份额可让 → 只在队列真空时借 1 只。

    为什么单独一条：单 worker 机器上"按份额限流"会退化成"池子常驻占位"，
    用户点开就得排在池任务后面。那里必须走"空场才借"的保守分支。
    """
    empty = _FakeQueue(max_workers=1)
    snap = pool.queue_warmup_snapshot(empty)
    assert snap["pool_cap"] == 0 and snap["idle_only"] is True
    assert snap["budget"] == 1 and snap["reason"] is None

    # 用户任务在跑 / 池任务在跑 → 都不借
    busy_user = pool.queue_warmup_snapshot(_FakeQueue(max_workers=1, processing=1))
    assert busy_user["budget"] == 0 and busy_user["reason"] == "queue_not_idle"
    busy_pool = pool.queue_warmup_snapshot(_FakeQueue(max_workers=1, pool_processing=1))
    assert busy_pool["budget"] == 0 and busy_pool["reason"] == "queue_not_idle"


def test_warmup_force_bypasses_budget_gate(monkeypatch):
    """运维手动预热：force=True 时只按 limit 提交（线上救急入口）。"""
    monkeypatch.setattr(
        pool, "warmup_priority_codes", lambda rank_limit=60: ["300011", "300012", "300013"]
    )
    busy = _FakeQueue(pending=4)
    monkeypatch.setattr("src.services.task_queue.get_task_queue", lambda: busy)
    assert pool.submit_warmup(limit=5)["submitted"] == 0        # 正常路径让路

    forced = pool.submit_warmup(limit=2, force=True)
    assert forced["submitted"] == 2
    assert busy.submitted == ["300011", "300012"]


def test_pool_bar_items_shape_and_order(pool_db):
    """个股栏用的池列表：最新在前、id 取负（与历史记录主键分区）、带卡面要用的摘要字段。"""
    assert pool_db.upsert_pool_analysis(
        "600111",
        {
            "meta": {"stock_code": "600111", "stock_name": "北方稀土", "report_type": "simple"},
            "summary": {"sentiment_score": 72, "operation_advice": "买入", "action": "buy",
                        "action_label": "买入"},
        },
        stock_name="北方稀土",
        model="deepseek/deepseek-v4-flash",
        source="backfill",
    )
    assert pool_db.upsert_pool_analysis(
        "600112",
        {"meta": {"stock_code": "600112", "report_type": "detailed"}, "summary": {}},
        stock_name="长征电气",
        source="warmup",
    )

    out = pool.pool_bar_items(limit=50)
    codes = [item["stock_code"] for item in out["items"]]
    assert codes.index("600112") < codes.index("600111")   # 新的在前
    first = out["items"][0]
    assert first["id"] < 0 and first["pool_id"] > 0          # 负数 id = 池条目
    assert first["stock_name"] == "长征电气"
    assert first["pool_source"] == "warmup"

    scored = next(item for item in out["items"] if item["stock_code"] == "600111")
    assert scored["sentiment_score"] == 72
    assert scored["action_label"] == "买入"
    assert scored["report_type"] == "simple"
    assert scored["model_used"] == "deepseek/deepseek-v4-flash"
    # 卡面一致：市场阶段角标也要带过来（本账户卡片有这个 chip）
    assert "market_phase_summary" in scored

    assert pool.pool_bar_items(limit=50, keyword="长征")["total"] == 1


def test_pool_stats_exposes_warmup_queue_snapshot(monkeypatch):
    monkeypatch.setattr(
        "src.services.task_queue.get_task_queue",
        lambda: _FakeQueue(processing=1, pool_processing=1),
    )
    snap = pool.pool_stats()["queue"]
    assert snap["max_workers"] == 3 and snap["pool_cap"] == 2
    assert snap["budget"] == 1


def test_writeback_derives_action_from_advice(pool_db, monkeypatch):
    """写池时补 action：个股栏卡片靠它显示动作徽章，池卡片不能比本账户记录少一块。

    回归点（2026-10-17 用户诉求）：详情 payload 只带记录里**显式写过**的 action，
    而本账户个股栏（/history/stocks）会在缺失时**从 advice 文本反推** →
    池卡片经常没有徽章。
    """
    payloads = {
        "600201": {"meta": {"stock_code": "600201", "id": 11, "report_type": "full"},
                   "summary": {"operation_advice": "观望为主，等回踩确认", "sentiment_score": 50}},
        "600202": {"meta": {"stock_code": "600202", "id": 12, "report_type": "full"},
                   "summary": {"operation_advice": "清仓离场", "sentiment_score": 20}},
        # 已经有 action 的：原样保留，不许被"按分数纠偏"改掉
        "600203": {"meta": {"stock_code": "600203", "id": 13, "report_type": "full"},
                   "summary": {"operation_advice": "持有", "sentiment_score": 90, "action": "hold",
                               "action_label": "持有"}},
    }

    class _Report:
        def __init__(self, data):
            self._data = data

        def model_dump(self):
            return self._data

    def _fake_detail(record_id, db_manager=None):  # noqa: ANN001
        for data in payloads.values():
            if data["meta"]["id"] == int(record_id):
                return _Report(json.loads(json.dumps(data)))
        return None

    monkeypatch.setattr("api.v1.endpoints.history.get_history_detail", _fake_detail)
    for rid in (11, 12, 13):
        assert pool.cache_report_from_history(rid, source="user")

    watched = pool.get_pool_report("600201")["report"]["summary"]
    assert watched["action"] == "watch" and watched["action_label"] == "观望"
    sold = pool.get_pool_report("600202")["report"]["summary"]
    assert sold["action"] == "sell" and sold["action_label"] == "卖出"
    kept = pool.get_pool_report("600203")["report"]["summary"]
    assert kept["action"] == "hold"


def test_display_action_falls_back_to_score_for_ambiguous_advice(pool_db, monkeypatch):
    """多分支长 advice（歧义）→ 按情绪分兜底给徽章；大盘复盘不参与这套口径。

    回归点（2026-10-17 用户诉求 ②）：实测线上 18 行池条目 advice 是多分支长句
    （"有仓位者…减仓…；无仓位者…等待回踩…"），`normalize_decision_action` 命中多个
    动作按设计返回 None → 卡面没有徽章。这套兜底在**个股栏与写池两条路径共用**，
    保证两边给出同一个结论。
    """
    from src.schemas.decision_action import build_display_action_fields

    ambiguous = "有仓位者冲高减仓，无仓位者等待回踩MA5再考虑，破位则离场"
    fields = build_display_action_fields(
        operation_advice=ambiguous, report_type="full", sentiment_score=38,
    )
    assert fields["action"] == "reduce"            # 分数落在减仓带
    assert fields["action_label"] == "减仓"

    # 明确文本仍然优先于分数（不许被"按分数纠偏"改掉）
    strong = build_display_action_fields(
        operation_advice="建议买入建仓", report_type="full", sentiment_score=20,
    )
    assert strong["action"] == "buy"

    # 大盘复盘：没有个股动作口径
    market = build_display_action_fields(
        operation_advice="", report_type="market_review", sentiment_score=80,
    )
    assert market["action"] is None

    # 无分数 → 兜底不出来，保持 None（不猜）
    no_score = build_display_action_fields(
        operation_advice=ambiguous, report_type="full", sentiment_score=None,
    )
    assert no_score["action"] is None

    # 写池路径同样兜底：这类条目回填后应当有徽章
    payload = {
        "meta": {"stock_code": "600204", "report_type": "full"},
        "summary": {"operation_advice": ambiguous, "sentiment_score": 38},
    }
    enriched = pool.derive_action_fields(payload)
    assert enriched["summary"]["action"] == "reduce"
    assert enriched["summary"]["action_label"] == "减仓"


def test_pool_list_can_merge_recently_viewed_codes(pool_db):
    """两路来源：最新 N 只 ∪ 本账户看过的代码（掉出窗口也要带回来、按代码去重）。"""
    import time as _time

    for code in ("600501", "600502", "600503"):
        assert pool_db.upsert_pool_analysis(
            code,
            {"meta": {"stock_code": code, "report_type": "simple"}, "summary": {}},
            source="backfill",
        )
        _time.sleep(0.01)   # 让 generated_at 有明确先后

    newest_only = pool.pool_bar_items(limit=1)
    assert [i["stock_code"] for i in newest_only["items"]] == ["600503"]

    merged = pool.pool_bar_items(limit=1, codes=["600501"])
    codes = [i["stock_code"] for i in merged["items"]]
    assert codes == ["600503", "600501"]        # 最新 + 看过的那只
    assert len(codes) == len(set(codes))        # 去重

    # 传一个池里没有的代码：不该冒出来
    assert [i["stock_code"] for i in pool.pool_bar_items(limit=1, codes=["999999"])["items"]] == ["600503"]


def test_backfill_action_fields_keeps_generated_at(pool_db):
    """回填只修补 payload：旧报告不能被刷成"刚刚更新"（否则污染过期判定与新鲜度）。"""
    original = {"meta": {"stock_code": "600301", "report_type": "full"},
                "summary": {"operation_advice": "买入建仓", "sentiment_score": 70}}
    assert pool_db.upsert_pool_analysis("600301", original, stock_name="测试一", source="backfill")
    before = pool.get_pool_report("600301")

    out = pool.backfill_action_fields(limit=50)
    assert out["updated"] >= 1
    after = pool.get_pool_report("600301")
    assert after["report"]["summary"]["action"] == "buy"
    assert after["generated_at"] == before["generated_at"]   # 时间没被刷
    assert after["stale"] is False

    # 再跑一次：已经没有缺失 action 的条目了 → updated 不再增长（幂等）
    again = pool.backfill_action_fields(limit=50)
    assert again["updated"] == 0


def test_recent_miss_is_shared_across_processes(tmp_path, monkeypatch):
    """「最近点开过」落盘：独立预热进程也要能读到 API 进程记下的点击。"""
    import time as _time

    monkeypatch.setenv("POOL_ANALYSIS_MISS_FILE", str(tmp_path / "misses.json"))
    pool._RECENT_MISSES.clear()
    pool.note_pool_miss("600401")
    assert pool.recent_miss_codes() == ["600401"]

    # 模拟"另一个进程"：内存里什么都没有了，只剩落盘台账
    pool._RECENT_MISSES.clear()
    assert pool.recent_miss_codes() == ["600401"]

    # 窗口外的不返回（把文件里的时间戳改老）
    stale = {"600401": _time.time() - 5 * 3600}
    (tmp_path / "misses.json").write_text(json.dumps(stale), encoding="utf-8")
    assert pool.recent_miss_codes() == []
    assert pool.recent_miss_codes(window_seconds=6 * 3600) == ["600401"]


def test_writeback_failures_are_counted_and_exposed(pool_db, monkeypatch, tmp_path):
    """写回失败要在 `/pool/analysis/stats` 可见：窗口计数 + 最近一次的原因/记录。

    回归点（2026-10-17 用户诉求 ②）：以前"分析成功但没写进池"只出现在 warning 日志和
    独立预热的 `pooled=False` 里，用户侧看不到；而这类失败会自愈（池里仍算过期、下一跳
    重挑），所以真正要盯的是"有多少、最近一次为什么"。
    """
    def _boom(record_id, db_manager=None):  # noqa: ANN001
        raise RuntimeError("boom-detail")

    monkeypatch.setattr("api.v1.endpoints.history.get_history_detail", _boom)
    assert pool.cache_report_from_history(999, source="user") is False

    monkeypatch.setattr(
        "api.v1.endpoints.history.get_history_detail",
        lambda record_id, db_manager=None: None,
    )
    assert pool.cache_report_from_history(998, source="user") is False

    stats = pool.pool_stats()["writeback"]
    assert stats["failed_in_window"] >= 2
    assert stats["last_failure_reason"] == "detail_empty"
    assert stats["last_failure_record"] == 998

    # 独立预热那条路径也要能记进来（worker 的 pooled=False）
    pool.record_writeback_failure(reason="worker_postcheck_missing", code="600999")
    after = pool.pool_stats()["writeback"]
    assert after["last_failure_code"] == "600999"
    assert after["last_failure_reason"] == "worker_postcheck_missing"

    # 台账有上限、是合法 JSON（不会无限长）
    ledger = json.loads((tmp_path / "pool_writeback_failures.json").read_text(encoding="utf-8"))
    assert isinstance(ledger["events"], list)
    assert 2 <= len(ledger["events"]) <= 100
    assert {"at", "ts", "reason"} <= set(ledger["events"][-1])


def test_writeback_failure_rate_uses_success_counter(tmp_path, monkeypatch, pool_db):
    """失败率 = 失败 /（失败 + 成功）：成功侧也要记（2026-10-17 用户诉求 ②）。"""
    monkeypatch.setenv("POOL_ANALYSIS_WRITEBACK_LEDGER", str(tmp_path / "wb.json"))
    for _ in range(3):
        pool.record_writeback_success()
    pool.record_writeback_failure(reason="upsert_false", code="600001")

    stats = pool.pool_stats()["writeback"]
    assert stats["success_in_window"] == 3
    assert stats["failed_in_window"] == 1
    assert stats["attempts_in_window"] == 4
    assert stats["failure_rate_pct"] == 25.0
    assert stats["by_reason"] == {"upsert_false": 1}          # 失败明细与成功计数互不覆盖
    assert stats["hourly"], "小时趋势要留着（失败侧）"


def test_bar_priority_auto_switch_by_coverage(tmp_path, monkeypatch, pool_db):
    """覆盖率到阈值自动打开「按优先级取 N」；env 显式开关优先（2026-10-17 用户诉求 ④）。"""
    _seeded_ledger(tmp_path, monkeypatch, ["600001", "600002", "600003", "600004"])   # 全量 4 只
    # 用一组**只在本测试里出现**的代码：pool_db 是模块级共享的，
    # 别覆盖别的用例（覆盖率用例断言的是 total 的增量）已经插过的票
    for code in ("600901", "600902"):
        pool_db.upsert_pool_analysis(code, {"meta": {"stock_code": code}}, source="backfill")

    monkeypatch.delenv("POOL_BAR_PRIORITY_ENABLED", raising=False)
    monkeypatch.delenv("POOL_BAR_PRIORITY_MIN_COVERAGE", raising=False)
    status = pool.pool_stats()["bar_priority"]
    # auto 模式的判定规则：覆盖率 ≥ 阈值就开（不写死覆盖率数值，免受模块级共享库/缓存影响）
    assert status["mode"] == "auto"
    assert status["enabled"] == (status["coverage_pct"] >= status["threshold_pct"])
    assert pool.bar_priority_enabled() == status["enabled"]

    monkeypatch.setenv("POOL_BAR_PRIORITY_ENABLED", "0")
    assert pool.bar_priority_status()["enabled"] is False     # env 显式关优先
    monkeypatch.setenv("POOL_BAR_PRIORITY_ENABLED", "1")
    monkeypatch.setenv("POOL_BAR_PRIORITY_MIN_COVERAGE", "90")
    assert pool.bar_priority_status()["enabled"] is True      # env 显式开优先于阈值

    monkeypatch.delenv("POOL_BAR_PRIORITY_ENABLED")
    # 阈值抬到不可能满足（注意：覆盖率可能 >100%——模块级共享库里 total 能超过被种下的 universe）
    monkeypatch.setenv("POOL_BAR_PRIORITY_MIN_COVERAGE", "100000")
    assert pool.bar_priority_status()["enabled"] is False


def test_import_pool_report_into_account_history(pool_db):
    """① 一键把池里那份落成本账户历史：字段齐、策略点位带过来、同一条池报告导入幂等。"""
    payload = {
        "meta": {
            "stock_code": "600601",
            "stock_name": "测试票",
            "report_type": "full",
            "pool_source_record_id": 88,
        },
        "summary": {
            "sentiment_score": 66,
            "operation_advice": "观望",
            "trend_prediction": "震荡偏强",
            "analysis_summary": "缩量回踩，等确认",
            "action": "watch",
            "action_label": "观望",
        },
        "strategy": {"ideal_buy": "10.5", "stop_loss": "9.8"},
    }
    rid1 = pool_db.import_pool_analysis_to_history(
        "600601", payload, pool_id=42, pool_generated_at="2026-10-17T01:00:00"
    )
    assert rid1 > 0
    rid2 = pool_db.import_pool_analysis_to_history(
        "600601", payload, pool_id=42, pool_generated_at="2026-10-17T01:00:00"
    )
    assert rid2 == rid1                      # 幂等：同一份池报告不重复落库

    with pool_db.get_session() as session:
        row = session.query(AnalysisHistory).filter(AnalysisHistory.id == rid1).one()
        assert row.code == "600601"
        assert row.name == "测试票"
        assert row.report_type == "full"
        assert row.sentiment_score == 66
        assert row.operation_advice == "观望"
        assert row.ideal_buy == 10.5 and row.stop_loss == 9.8     # 策略点位带过来
        assert row.query_id == "pool-import-42"
        raw = json.loads(row.raw_result or "{}")
        assert raw["pool_source_record_id"] == 88                 # 可追溯：这份是从池里哪条来的
        assert raw["pool_generated_at"] == "2026-10-17T01:00:00"


def test_backfill_moves_existing_reports_into_pool(monkeypatch, pool_db):
    """回填：把某库里的历史搬进池子（每只票只搬最新一条；大盘复盘被规则挡掉）。"""
    rows = [(11, "600036", "招商银行"), (12, "600036", "招商银行"),
            (13, "601988", "中国银行"), (14, "MARKET", "大盘复盘")]

    monkeypatch.setattr(pool, "_user_db_targets", lambda: [("user_9", pool_db)])
    monkeypatch.setattr(pool, "_latest_records", lambda db, limit: rows)

    class _FakeReport:
        def __init__(self, code: str, rid: int):
            self._payload = {
                "meta": {"stock_code": code, "id": rid, "stock_name": code},
                "summary": {},
            }

        def model_dump(self):
            return self._payload

    def _fake_detail(record_id: str, db_manager=None):  # noqa: ANN001
        code = dict((r[0], r[1]) for r in rows)[int(record_id)]
        return _FakeReport(code, int(record_id))

    monkeypatch.setattr("api.v1.endpoints.history.get_history_detail", _fake_detail)

    out = pool.backfill_from_existing(max_codes=10, per_db_limit=10)
    assert out["written"] == 2                       # 600036（同一只只搬第一条）+ 601988
    assert pool.get_pool_report("600036") is not None
    assert pool.get_pool_report("601988") is not None
    assert pool.get_pool_report("MARKET") is None     # 非个股记录被规则挡掉


def test_pool_universe_uses_full_market_resolution(monkeypatch):
    """公共池分母与四价强弱榜共用「全市场覆盖优先」解析，不再取 MAX(target_date)。"""
    from src.services import ledger_four_price_rank as rank_mod

    monkeypatch.setattr(rank_mod, "resolve_universe", lambda target_date=None: {
        "target_date": "2026-10-19",
        "codes": ["600001", "600002", "600010"],
        "universe_size": 3,
    })
    pool._UNIVERSE_CACHE.update({"at": 0.0, "size": 0, "codes": []})
    assert pool._ledger_universe_codes() == ["600001", "600002", "600010"]

    # 台账不可用 → 空候选（调用方退回"无候选"，而不是抛出）
    monkeypatch.setattr(
        rank_mod,
        "resolve_universe",
        lambda target_date=None: {
            "target_date": None, "codes": [], "universe_size": 0, "error": "ledger_missing"
        },
    )
    assert pool._ledger_universe_codes() == []


def test_pool_stats_reports_coverage(tmp_path, monkeypatch, pool_db):
    _seeded_ledger(tmp_path, monkeypatch, ["600001", "600002", "600003", "600004"])
    before = pool.pool_stats()
    assert pool_db.upsert_pool_analysis("600002", {"meta": {}}, source="backfill")

    stats = pool.pool_stats()
    assert stats["universe_size"] == 4
    assert stats["total"] == before["total"] + 1
    # 分子是"能与候选池对上"的池内只数，不是池表行数（后者会把同类重复行/后缀行算进去）
    assert stats["coverage_pct"] == round(stats["matched_total"] / 4 * 100, 1)
    assert stats["matched_total"] <= stats["distinct_total"] <= stats["total"]


def test_pool_lookup_normalizes_exchange_suffix(pool_db):
    """池里存 ``000333.SZ`` 这种历史回填代码时，裸码查询也要能命中（反之亦然）。"""
    assert pool_db.upsert_pool_analysis("000333.SZ", {"meta": {"stock_code": "000333.SZ"}},
                                        source="backfill")
    assert pool_db.upsert_pool_analysis("000423", {"meta": {"stock_code": "000423"}},
                                        source="backfill")

    suffixed = pool.get_pool_report("000333")             # 裸码 → 带后缀的行
    assert suffixed is not None and suffixed["stock_code"] == "000333.SZ"
    bare = pool.get_pool_report("000423.SZ")              # 带后缀 → 裸码的行
    assert bare is not None and bare["stock_code"] == "000423"
    assert pool.get_pool_report("000333.SZ") is not None  # 精确匹配仍优先
    assert pool.get_pool_report("601398") is None         # 真没有的仍然返回 None


def test_coverage_ignores_suffix_duplicates_and_out_of_sample(tmp_path, monkeypatch, pool_db):
    """覆盖率不虚高：后缀重复行只算一只，样本外的票不计入分子。"""
    _seeded_ledger(tmp_path, monkeypatch, ["600011", "600012"])
    pool_db.upsert_pool_analysis("600011", {"meta": {}}, source="backfill")
    pool_db.upsert_pool_analysis("600011.SZ", {"meta": {}}, source="backfill")   # 同一只的重复行
    pool_db.upsert_pool_analysis("399001", {"meta": {}}, source="backfill")      # 样本外

    keys = pool_db.pool_analysis_code_keys()
    assert {"600011", "399001"} <= set(keys)
    assert keys.count("600011") == 1                       # 去后缀后只剩一个
    assert pool_db.pool_analysis_stats()["total"] > len(keys)   # 行数 > 只数（有重复行）

    coverage = pool.pool_stats()
    assert coverage["matched_total"] == 1                  # 只有 600011 落在候选池里
    assert coverage["outside_sample"] == len(keys) - 1
    assert coverage["coverage_pct"] == round(1 / 2 * 100, 1)


def test_stale_codes_recognize_suffixed_pool_rows(pool_db):
    """预热新鲜度按 ``pool_code_key`` 归一：池里是 ``000333.SZ`` 时，裸码不该被当成"池里没有"。

    不归一的话每天会重复补跑这 52 只，还会在池里多写一条裸码行（池表重复行的来源）。
    """
    assert pool_db.upsert_pool_analysis("000333.SZ", {"meta": {}}, source="backfill")

    assert pool_db.pool_analysis_stale_codes(["000333"], 12) == []       # 刚写过 → 不补
    assert pool_db.pool_analysis_stale_codes(["000333", "000999"], 12) == ["000999"]  # 没写过的照补
    # 过期（0 小时）时必须补：新鲜度判定本身不能被归一"顺带放行"
    assert pool_db.pool_analysis_stale_codes(["000333"], 0) == ["000333"]
