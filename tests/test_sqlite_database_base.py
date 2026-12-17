# -*- coding: utf-8 -*-
"""SqliteDatabaseBase 抽取后的行为等价回归测试。

验证 SimTradingDatabase / StockPlatformDatabase 从公共基类继承后：
1. 两个子类各自持有独立单例（不互相顶掉）；
2. 差异配置（异常文案 / busy_timeout 环境变量 / 事务 label / 补列）逐项保留；
3. 事务提交/回滚/关闭语义不变。
"""

from __future__ import annotations

import pytest

from src.db.sqlite_database_base import SqliteDatabaseBase
from src.sim_trading.database import SimTradingDatabase
from src.stock_platform.database import StockPlatformDatabase


def test_both_subclasses_share_base_but_are_distinct():
    assert issubclass(SimTradingDatabase, SqliteDatabaseBase)
    assert issubclass(StockPlatformDatabase, SqliteDatabaseBase)
    assert SimTradingDatabase is not StockPlatformDatabase


def test_class_level_config_preserved():
    assert SimTradingDatabase._busy_timeout_env == "SIM_TRADING_SQLITE_BUSY_TIMEOUT_MS"
    assert (
        StockPlatformDatabase._busy_timeout_env
        == "STOCK_PLATFORM_SQLITE_BUSY_TIMEOUT_MS"
    )
    assert SimTradingDatabase._transaction_label == "sim_trading"
    assert StockPlatformDatabase._transaction_label == "stock_platform"
    assert "SimTradingDatabase" in SimTradingDatabase._already_init_message
    assert "StockPlatformDatabase" in StockPlatformDatabase._already_init_message
    assert "reset_instance()" in StockPlatformDatabase._already_init_message


def test_sim_column_upgrades_preserved():
    upgrades = {(t, c) for t, c, _ in SimTradingDatabase.COLUMN_UPGRADES}
    assert ("sim_accounts", "auto_enabled") in upgrades
    assert ("sim_orders", "effective_date") in upgrades
    assert StockPlatformDatabase.COLUMN_UPGRADES == ()


def test_singleton_isolation_with_in_memory_db(tmp_path):
    """两个子类各自持有独立单例；显式同 URL 重复取实例应幂等（原实现语义）。"""
    sim_url = f"sqlite:///{tmp_path / 'sim.db'}"
    plat_url = f"sqlite:///{tmp_path / 'plat.db'}"
    try:
        sim = SimTradingDatabase(db_url=sim_url)
        plat = StockPlatformDatabase(db_url=plat_url)
        assert sim is not plat
        # 同 URL 重复构造返回同一实例（__init__ 幂等分支）
        assert SimTradingDatabase(db_url=sim_url) is sim
        assert StockPlatformDatabase(db_url=plat_url) is plat
    finally:
        SimTradingDatabase.reset_instance()
        StockPlatformDatabase.reset_instance()


def test_transaction_commit_and_rollback(tmp_path):
    """基类事务上下文：正常提交、异常回滚，两子类行为一致。"""
    for cls in (SimTradingDatabase, StockPlatformDatabase):
        cls.reset_instance()
        db_path = tmp_path / f"{cls.__name__.lower()}.db"
        db = cls(db_url=f"sqlite:///{db_path}")
        # 通过基类 engine 建一张探针表
        from sqlalchemy import text

        with db.engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS _probe (v INTEGER)"))

        with db.transaction() as session:
            session.execute(text("INSERT INTO _probe (v) VALUES (1)"))

        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM _probe")).scalar() == 1

        with pytest.raises(RuntimeError):
            with db.transaction() as session:
                session.execute(text("INSERT INTO _probe (v) VALUES (2)"))
                raise RuntimeError("boom")

        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM _probe")).scalar() == 1
        cls.reset_instance()


def test_busy_timeout_env_read_dynamically(monkeypatch):
    """PRAGMA busy_timeout 在 connect 回调内读环境变量（抽取前后行为一致）。"""
    from src.db.sqlite_database_base import SqliteDatabaseBase as Base

    obj = object.__new__(Base)
    obj._busy_timeout_env = "TEST_BUSY_TIMEOUT_MS"

    monkeypatch.setenv("TEST_BUSY_TIMEOUT_MS", "5000")
    captured = {}

    class _FakeCursor:
        def execute(self, sql):
            captured.setdefault("sqls", []).append(sql)

        def close(self):
            pass

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

    # 直接复用基类的监听器闭包逻辑做断言：构造最小 engine 替身
    class _FakeEngine:
        url = type("Url", (), {"get_backend_name": lambda self: "sqlite"})()

    obj._engine = _FakeEngine()

    listeners = {}

    def fake_listen(engine, event_name, fn):
        listeners["fn"] = fn

    import src.db.sqlite_database_base as mod

    orig = mod.event.listens_for
    monkeypatch.setattr(mod.event, "listens_for", lambda e, n: (lambda f: fake_listen(e, n, f)))
    try:
        obj._install_sqlite_pragmas()
        fn = listeners["fn"]
        fn(_FakeConn(), None)
        assert "PRAGMA busy_timeout=5000" in captured["sqls"]
        assert "PRAGMA journal_mode=WAL" in captured["sqls"]
    finally:
        monkeypatch.setattr(mod.event, "listens_for", orig)
