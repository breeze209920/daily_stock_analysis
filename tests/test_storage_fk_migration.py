# -*- coding: utf-8 -*-
"""``DatabaseManager`` 外键 ON DELETE 迁移语义。

覆盖 9 张历史上外键为 ``NO ACTION`` 的子表：
``backtest_results`` / ``backtest_experiment_runs`` / ``portfolio_*``
（见 ``DatabaseManager._FK_ONDELETE_SYNC_MODELS``）。

验证：
1. 真实库的外键动作必须与 ORM 声明一致（新库直接由 ``create_all`` 生成正确 DDL，
   旧库由 ``_ensure_declared_fk_ondelete`` 对齐）。
2. 跨方言：SQLite / MySQL / PostgreSQL 三方言编译出的 ``CreateTable`` 都带声明的
   ``ON DELETE``；MySQL / PostgreSQL 用 ``ALTER TABLE`` 替换约束动作，SQLite 用
   temp-table 重建；不支持的方言只告警不修改。
3. 内省兼容：``Inspector.get_foreign_keys`` 在 MySQL / PostgreSQL 返回顶层
   ``ondelete``，在 SQLite 返回 ``options.ondelete``，两种都要识别。
4. 删父行时子行行为正确：``CASCADE`` 的子行跟随删除，``SET NULL`` 的列置空但行保留。
"""

import datetime
import logging
import sqlite3
from typing import List, Tuple
from unittest import mock

from sqlalchemy import create_engine, text
from sqlalchemy.dialects import mysql as mysql_dialect
from sqlalchemy.dialects import postgresql as pg_dialect
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.schema import CreateTable

import src.storage as storage_mod
from src.storage import (
    BacktestExperiment,
    BacktestExperimentRun,
    DatabaseManager,
    PortfolioAccount,
    PortfolioCashLedger,
    PortfolioCorporateAction,
    PortfolioDailySnapshot,
    PortfolioPosition,
    PortfolioPositionLot,
    PortfolioTrade,
)

# (子表, 父表, 子表列, 期望 on_delete)
EXPECTED_FKS: List[Tuple[str, str, str, str]] = [
    ("backtest_results", "analysis_history", "analysis_history_id", "CASCADE"),
    ("backtest_experiment_runs", "backtest_experiments", "experiment_id", "CASCADE"),
    ("portfolio_trades", "portfolio_accounts", "account_id", "CASCADE"),
    ("portfolio_cash_ledger", "portfolio_accounts", "account_id", "CASCADE"),
    ("portfolio_corporate_actions", "portfolio_accounts", "account_id", "CASCADE"),
    ("portfolio_positions", "portfolio_accounts", "account_id", "CASCADE"),
    ("portfolio_position_lots", "portfolio_accounts", "account_id", "CASCADE"),
    ("portfolio_position_lots", "portfolio_trades", "source_trade_id", "SET NULL"),
    ("portfolio_daily_snapshots", "portfolio_accounts", "account_id", "CASCADE"),
]


def _fk_on_delete(db_path: str, child_table: str, parent_table: str, child_column: str):
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(f"PRAGMA foreign_key_list({child_table})").fetchall()
    finally:
        con.close()
    for row in rows:
        # (id, seq, table=父表, from=子列, to, on_update, on_delete, match)
        if row[2] == parent_table and row[3] == child_column:
            return str(row[6] or "").upper() or "NO ACTION"
    return None


def _downgrade_to_no_action(db_path: str, tables: List[str]) -> None:
    """重建每张表，去掉 FK 的 ON DELETE/ON UPDATE 子句，模拟旧库状态。

    列定义从 ``PRAGMA table_info`` 还原，FK 从 ``foreign_key_list`` 还原但不带
    ondelete；索引/唯一约束在降级时丢失，由后续迁移从 ORM 重建时恢复。
    """
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        for table in tables:
            cols = con.execute(f"PRAGMA table_info({table})").fetchall()
            fks = con.execute(f"PRAGMA foreign_key_list({table})").fetchall()
            col_defs = []
            for col in cols:
                _, name, typ, notnull, dflt, pk = col
                d = f'"{name}" {typ or "TEXT"}'
                if pk:
                    d += " PRIMARY KEY"
                if notnull:
                    d += " NOT NULL"
                if dflt is not None:
                    d += f" DEFAULT {dflt}"
                col_defs.append(d)
            fk_defs = [
                f'FOREIGN KEY ("{fk[3]}") REFERENCES "{fk[2]}"("{fk[4]}")' for fk in fks
            ]
            tmp = f"{table}_downgrade_tmp"
            con.execute(f'DROP TABLE IF EXISTS "{tmp}"')
            con.execute(f'CREATE TABLE "{tmp}" ({", ".join(col_defs + fk_defs)})')
            col_list = ", ".join(f'"{c[1]}"' for c in cols)
            con.execute(
                f'INSERT INTO "{tmp}" ({col_list}) SELECT {col_list} FROM "{table}"'
            )
            con.execute(f'DROP TABLE "{table}"')
            con.execute(f'ALTER TABLE "{tmp}" RENAME TO "{table}"')
        con.commit()
    finally:
        con.close()


def _seed_relationship_data(db: DatabaseManager) -> None:
    today = datetime.date(2026, 1, 1)
    with db.session_scope() as session:
        session.add(
            BacktestExperiment(
                name="e", strategy_name="s", start_date="20260101", end_date="20260110"
            )
        )
        session.flush()
        session.add(
            BacktestExperimentRun(experiment_id=1, run_index=0, params_hash="h", params_json="{}")
        )
        account = PortfolioAccount(name="acct", market="cn", base_currency="CNY")
        session.add(account)
        session.flush()
        aid = account.id
        trade = PortfolioTrade(
            account_id=aid, symbol="600519", trade_date=today,
            side="buy", quantity=100, price=10.0,
        )
        session.add(trade)
        session.flush()
        tid = trade.id
        session.add(PortfolioCashLedger(account_id=aid, event_date=today, direction="in", amount=1000))
        session.add(
            PortfolioCorporateAction(
                account_id=aid, symbol="600519", effective_date=today, action_type="cash_dividend"
            )
        )
        session.add(PortfolioPosition(account_id=aid, symbol="600519", quantity=100, avg_cost=10))
        session.add(
            PortfolioPositionLot(
                account_id=aid, symbol="600519", open_date=today,
                remaining_quantity=100, unit_cost=10, source_trade_id=tid,
            )
        )
        session.add(
            PortfolioDailySnapshot(
                account_id=aid, snapshot_date=today, total_cash=1000, total_equity=1000
            )
        )
        session.commit()


def _count(db: DatabaseManager, table: str) -> int:
    with db.session_scope() as session:
        return int(session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() or 0)


def test_fresh_db_fk_ondelete_matches_orm(tmp_path) -> None:
    """新库由 create_all 直接生成，9 条 FK 的 on_delete 必须与 ORM 声明一致。"""
    DatabaseManager._instance = None
    DatabaseManager(db_url=f"sqlite:///{tmp_path / 'fresh.db'}")
    try:
        for child, parent, col, expected in EXPECTED_FKS:
            actual = _fk_on_delete(str(tmp_path / "fresh.db"), child, parent, col)
            assert actual is not None, f"{child}.{col} 缺少指向 {parent} 的 FK"
            assert actual == expected, (
                f"{child}.{col} -> {parent} on_delete 应为 {expected}，实际 {actual}"
            )
    finally:
        DatabaseManager._instance = None


def test_migration_converts_no_action_to_declared_ondelete(tmp_path) -> None:
    """旧库（NO ACTION）重开时迁移必须把 9 条 FK 对齐到 ORM 声明，且数据不丢。"""
    db_path = tmp_path / "migrate.db"
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    _seed_relationship_data(db)
    db._engine.dispose()
    DatabaseManager._instance = None

    # 降级为旧库状态：全部 FK 去掉 ondelete → NO ACTION
    _downgrade_to_no_action(str(db_path), [c for c, _, _, _ in EXPECTED_FKS])
    for child, parent, col, _ in EXPECTED_FKS:
        assert _fk_on_delete(str(db_path), child, parent, col) == "NO ACTION", (
            f"降级失败：{child}.{col} 仍不是 NO ACTION"
        )

    # 重开触发迁移
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        for child, parent, col, expected in EXPECTED_FKS:
            actual = _fk_on_delete(str(db_path), child, parent, col)
            assert actual == expected, (
                f"迁移后 {child}.{col} -> {parent} 应为 {expected}，实际 {actual}"
            )
        # 数据零丢失
        for table in [
            "backtest_experiments", "backtest_experiment_runs", "portfolio_accounts",
            "portfolio_trades", "portfolio_cash_ledger", "portfolio_corporate_actions",
            "portfolio_positions", "portfolio_position_lots", "portfolio_daily_snapshots",
        ]:
            assert _count(db, table) == 1, f"{table} 数据在迁移中丢失"
        with db.session_scope() as session:
            assert session.execute(text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        DatabaseManager._instance = None


def test_fk_migration_not_blocked_by_unrelated_table_orphans(tmp_path) -> None:
    """无关表的孤儿记录不得阻塞 portfolio FK 迁移。

    历史库里 ``sp_audit_logs.user_id`` 指向已删除用户，而无参数的
    ``PRAGMA foreign_key_check`` 会扫描全库，导致整个重建事务回滚，
    8 张 portfolio 表的级联规则永远停留在 NO ACTION。迁移改为只校验
    参与重建的表后，无关表的脏数据应被忽略且原样保留。
    """
    db_path = tmp_path / "orphan_block.db"
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    _seed_relationship_data(db)
    db._engine.dispose()
    DatabaseManager._instance = None

    _downgrade_to_no_action(str(db_path), [c for c, _, _, _ in EXPECTED_FKS])

    # 注入不参与重建的 sp_users / sp_audit_logs，并放入一条指向不存在用户的孤儿
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("CREATE TABLE sp_users (id INTEGER PRIMARY KEY)")
        con.execute(
            "CREATE TABLE sp_audit_logs (id INTEGER PRIMARY KEY, user_id INTEGER, "
            "action TEXT, FOREIGN KEY(user_id) REFERENCES sp_users(id) ON DELETE SET NULL)"
        )
        con.execute(
            "INSERT INTO sp_audit_logs (id, user_id, action) "
            "VALUES (1, 999, 'bootstrap_admin')"
        )
        con.commit()
        # 全库检查确实能发现这条孤儿——证明它足以触发旧逻辑的回滚
        assert con.execute("PRAGMA foreign_key_check").fetchall(), "孤儿数据未生效"
    finally:
        con.close()

    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        # 迁移没有被无关表孤儿阻塞：所有 FK 已对齐 ORM 声明
        for child, parent, col, expected in EXPECTED_FKS:
            actual = _fk_on_delete(str(db_path), child, parent, col)
            assert actual == expected, (
                f"迁移被阻塞：{child}.{col} 应为 {expected}，实际 {actual}"
            )
        # 孤儿记录原样保留（迁移没有删业务数据）
        con = sqlite3.connect(str(db_path))
        try:
            assert con.execute("SELECT COUNT(*) FROM sp_audit_logs").fetchone()[0] == 1
        finally:
            con.close()
    finally:
        db._engine.dispose()
        DatabaseManager._instance = None


def test_cascade_and_set_null_behavior_after_migration(tmp_path) -> None:
    """迁移后删父行：CASCADE 子行跟随删除，SET NULL 列置空但行保留。"""
    db_path = tmp_path / "behavior.db"
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    _seed_relationship_data(db)
    db._engine.dispose()
    DatabaseManager._instance = None

    # 先降级再迁移，确保行为来自迁移后的真实库（而非仅新库声明）
    _downgrade_to_no_action(str(db_path), [c for c, _, _, _ in EXPECTED_FKS])
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        # CASCADE：删 experiment → run 跟随删除
        with db.session_scope() as session:
            session.execute(text("DELETE FROM backtest_experiments WHERE id=1"))
            session.commit()
        assert _count(db, "backtest_experiment_runs") == 0

        # SET NULL：删 trade → lot 保留，source_trade_id 置空
        with db.session_scope() as session:
            session.execute(text("DELETE FROM portfolio_trades WHERE id=1"))
            session.commit()
        assert _count(db, "portfolio_position_lots") == 1
        with db.session_scope() as session:
            assert session.execute(
                text("SELECT source_trade_id FROM portfolio_position_lots")
            ).scalar() is None

        # CASCADE：删 account → 全部子表清空
        with db.session_scope() as session:
            session.execute(text("DELETE FROM portfolio_accounts WHERE id=1"))
            session.commit()
        for table in [
            "portfolio_trades", "portfolio_cash_ledger", "portfolio_corporate_actions",
            "portfolio_positions", "portfolio_position_lots", "portfolio_daily_snapshots",
        ]:
            assert _count(db, table) == 0, f"account 级联未清理 {table}"

    finally:
        DatabaseManager._instance = None


def test_migration_is_idempotent(tmp_path) -> None:
    """已对齐的库再次运行迁移不得报错、不得重建。"""
    db_path = tmp_path / "idempotent.db"
    DatabaseManager._instance = None
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        db._ensure_declared_fk_ondelete()  # 新库已对齐，应为 no-op
        db._ensure_declared_fk_ondelete()  # 再次运行
        for child, parent, col, expected in EXPECTED_FKS:
            assert _fk_on_delete(str(db_path), child, parent, col) == expected
    finally:
        DatabaseManager._instance = None


# ===================== 跨方言验证 =====================


class _FakeConnection:
    def __init__(self, log: List[str]) -> None:
        self._log = log

    def execute(self, stmt, *args, **kwargs):
        self._log.append(str(stmt))
        return None


class _FakeTransaction:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    def __enter__(self) -> _FakeConnection:
        return self._connection

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _FakeUrl:
    def __init__(self, backend: str) -> None:
        self._backend = backend

    def get_backend_name(self) -> str:
        return self._backend


class _FakeEngine:
    """最小 engine 替身：``begin()`` 返回记录 execute SQL 的 connection。"""

    def __init__(self, backend: str, log: List[str]) -> None:
        self.url = _FakeUrl(backend)
        self.log = log

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction(_FakeConnection(self.log))


class _FakeInspector:
    """``Inspector`` 替身：按表名返回预置的 FK 行。"""

    def __init__(self, rows_by_table) -> None:
        self._rows = rows_by_table

    def has_table(self, table: str) -> bool:
        return table in self._rows

    def get_foreign_keys(self, table: str):
        return self._rows.get(table, [])


def _new_db_without_init() -> DatabaseManager:
    """构造未运行 ``__init__`` 的 ``DatabaseManager``，便于单独验证某个方法。

    全局核查 2026-12-01：原用 ``DatabaseManager.__new__``——它是单例
    metaclass，返回的是全局 ``cls._instance``。测试随后把无 ``dispose`` 的
    ``_FakeEngine`` 塞进单例 ``_engine`` 且不恢复，全量套件中后续任何触发
    ``_dispose()`` 的测试（weight_calibration/ui_text/trend_evaluation/
    update_signal_stats/tracked_prediction 等 61 项）全部 AttributeError。
    ``object.__new__`` 绕过单例拿到真正独立的未初始化实例。
    """
    return object.__new__(DatabaseManager)


def test_ddl_compile_emits_declared_on_delete_all_dialects() -> None:
    """SQLite / MySQL / PostgreSQL 编译 CreateTable 都必须带声明的 ON DELETE。

    新库由 ``create_all`` 直接生成，三方言 DDL 都正确时，新部署在任意方言上
    都无需迁移即拥有正确的外键动作。
    """
    dialects = {
        "sqlite": sqlite_dialect.dialect(),
        "mysql": mysql_dialect.dialect(),
        "postgresql": pg_dialect.dialect(),
    }
    for model in DatabaseManager._FK_ONDELETE_SYNC_MODELS:
        for fk in model.__table__.foreign_keys:
            expected = DatabaseManager._normalize_fk_ondelete(fk.ondelete)
            assert expected in ("CASCADE", "SET NULL"), (model.__tablename__, fk)
            for dname, dialect in dialects.items():
                compiled = str(CreateTable(model.__table__).compile(dialect=dialect))
                assert f"ON DELETE {expected}" in compiled, (
                    f"{model.__tablename__} on {dname} 缺少 ON DELETE {expected}:\n{compiled}"
                )


def test_mysql_alter_sql_generator_format() -> None:
    sql = DatabaseManager._mysql_alter_fk_ondelete_sql(
        "portfolio_position_lots",
        [
            ("source_trade_id", "portfolio_trades", "id", "fk_lot_src", "SET NULL"),
            ("account_id", "portfolio_accounts", "id", "fk_lot_acct", "CASCADE"),
        ],
    )
    assert sql.startswith("ALTER TABLE `portfolio_position_lots`")
    assert "DROP FOREIGN KEY `fk_lot_src`" in sql
    assert (
        "ADD CONSTRAINT `fk_lot_src` FOREIGN KEY (`source_trade_id`) "
        "REFERENCES `portfolio_trades` (`id`) ON DELETE SET NULL" in sql
    )
    assert "DROP FOREIGN KEY `fk_lot_acct`" in sql
    assert "ON DELETE CASCADE" in sql


def test_postgresql_alter_sql_generator_format() -> None:
    sql = DatabaseManager._postgresql_alter_fk_ondelete_sql(
        "portfolio_position_lots",
        [
            ("source_trade_id", "portfolio_trades", "id", "fk_lot_src", "SET NULL"),
            ("account_id", "portfolio_accounts", "id", "fk_lot_acct", "CASCADE"),
        ],
    )
    assert sql.startswith('ALTER TABLE "portfolio_position_lots"')
    assert 'DROP CONSTRAINT IF EXISTS "fk_lot_src"' in sql
    assert (
        'ADD CONSTRAINT "fk_lot_src" FOREIGN KEY ("source_trade_id") '
        'REFERENCES "portfolio_trades" ("id") ON DELETE SET NULL' in sql
    )
    assert 'DROP CONSTRAINT IF EXISTS "fk_lot_acct"' in sql
    assert "ON DELETE CASCADE" in sql


def test_collect_mismatches_reads_top_level_and_options_ondelete() -> None:
    """Inspector 在 MySQL/PG 返回顶层 ondelete，SQLite 返回 options.ondelete；两者都要识别。"""
    inspector = _FakeInspector({
        "portfolio_position_lots": [
            # MySQL / PostgreSQL 风格：ondelete 在顶层
            {
                "referred_table": "portfolio_trades",
                "constrained_columns": ["source_trade_id"],
                "referred_columns": ["id"],
                "name": "fk_lot_src",
                "ondelete": "NO ACTION",
            },
            # SQLite 风格：ondelete 在 options 子字典
            {
                "referred_table": "portfolio_accounts",
                "constrained_columns": ["account_id"],
                "referred_columns": ["id"],
                "name": "fk_lot_acct",
                "options": {"ondelete": "NO ACTION"},
            },
        ],
    })
    db = _new_db_without_init()
    db._engine = object()  # inspect 被 patch，engine 无需真实
    with mock.patch.object(storage_mod, "inspect", return_value=inspector):
        found = db._collect_fk_ondelete_mismatches()
    lots = [m for m in found if m["table"] == "portfolio_position_lots"]
    assert len(lots) == 2, lots
    by_col = {m["child_column"]: m for m in lots}
    assert by_col["source_trade_id"]["actual"] == "NO ACTION"
    assert by_col["source_trade_id"]["expected"] == "SET NULL"
    assert by_col["source_trade_id"]["constraint_name"] == "fk_lot_src"
    assert by_col["account_id"]["actual"] == "NO ACTION"
    assert by_col["account_id"]["expected"] == "CASCADE"
    assert by_col["account_id"]["constraint_name"] == "fk_lot_acct"


def test_check_fk_ondelete_mismatches_aligned_db_is_empty(tmp_path) -> None:
    """已对齐的库：只读验证入口返回空列表。"""
    db_path = tmp_path / "aligned.db"
    DatabaseManager._instance = None
    db0 = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        db0._engine.dispose()
    finally:
        DatabaseManager._instance = None

    db = _new_db_without_init()
    db._engine = create_engine(f"sqlite:///{db_path}")
    try:
        assert db.check_fk_ondelete_mismatches() == []
    finally:
        db._engine.dispose()


def test_check_fk_ondelete_mismatches_detects_downgraded_fks(tmp_path) -> None:
    """降级为 NO ACTION 的库：验证入口检测出 mismatch，字段值正确。"""
    db_path = tmp_path / "downgraded.db"
    DatabaseManager._instance = None
    db0 = DatabaseManager(db_url=f"sqlite:///{db_path}")
    try:
        db0._engine.dispose()
    finally:
        DatabaseManager._instance = None

    # 仅降级一张含两条 FK 的表，其余保持对齐
    _downgrade_to_no_action(str(db_path), ["portfolio_position_lots"])

    db = _new_db_without_init()
    db._engine = create_engine(f"sqlite:///{db_path}")
    try:
        mismatches = db.check_fk_ondelete_mismatches()
    finally:
        db._engine.dispose()

    lots = [m for m in mismatches if m["table"] == "portfolio_position_lots"]
    assert len(lots) == 2, mismatches
    by_col = {m["child_column"]: m for m in lots}
    assert by_col["source_trade_id"]["actual"] == "NO ACTION"
    assert by_col["source_trade_id"]["expected"] == "SET NULL"
    assert by_col["account_id"]["actual"] == "NO ACTION"
    assert by_col["account_id"]["expected"] == "CASCADE"
    # sqlite 的 FK 无命名，constraint_name 为空串，但字段必须存在
    assert "constraint_name" in by_col["source_trade_id"]


def test_mysql_migration_executes_generated_alter() -> None:
    """MySQL 迁移路径必须执行生成的 ALTER（DROP FOREIGN KEY + ADD CONSTRAINT ... ON DELETE）。"""
    log: List[str] = []
    db = _new_db_without_init()
    db._engine = _FakeEngine("mysql", log)
    mismatches = [
        {
            "table": "portfolio_position_lots", "child_column": "source_trade_id",
            "parent_table": "portfolio_trades", "parent_column": "id",
            "constraint_name": "fk_lot_src", "expected": "SET NULL", "actual": "NO ACTION",
        },
        {
            "table": "portfolio_position_lots", "child_column": "account_id",
            "parent_table": "portfolio_accounts", "parent_column": "id",
            "constraint_name": "fk_lot_acct", "expected": "CASCADE", "actual": "NO ACTION",
        },
    ]
    db._migrate_fk_ondelete_mysql(mismatches)
    assert len(log) == 1, log
    sql = log[0]
    assert "DROP FOREIGN KEY `fk_lot_src`" in sql
    assert "ON DELETE SET NULL" in sql
    assert "DROP FOREIGN KEY `fk_lot_acct`" in sql
    assert "ON DELETE CASCADE" in sql


def test_mysql_migration_skips_fk_without_constraint_name() -> None:
    """无约束名的 FK 在 MySQL/PG 上无法 ALTER，应跳过且不执行任何 SQL。"""
    log: List[str] = []
    db = _new_db_without_init()
    db._engine = _FakeEngine("mysql", log)
    db._migrate_fk_ondelete_mysql([{
        "table": "t", "child_column": "c", "parent_table": "p",
        "parent_column": "id", "constraint_name": "",
        "expected": "CASCADE", "actual": "NO ACTION",
    }])
    assert log == [], log


def test_postgresql_migration_executes_generated_alter() -> None:
    """PostgreSQL 迁移路径必须执行生成的 ALTER（DROP CONSTRAINT IF EXISTS + ON DELETE）。"""
    log: List[str] = []
    db = _new_db_without_init()
    db._engine = _FakeEngine("postgresql", log)
    db._migrate_fk_ondelete_postgresql([{
        "table": "portfolio_position_lots", "child_column": "source_trade_id",
        "parent_table": "portfolio_trades", "parent_column": "id",
        "constraint_name": "fk_lot_src", "expected": "SET NULL", "actual": "NO ACTION",
    }])
    assert len(log) == 1, log
    sql = log[0]
    assert 'DROP CONSTRAINT IF EXISTS "fk_lot_src"' in sql
    assert "ON DELETE SET NULL" in sql


def test_ensure_declared_fk_ondelete_unsupported_dialect_only_warns(caplog) -> None:
    """不支持的方言（如 mssql）不得修改库，只记录告警且不抛异常。"""
    inspector = _FakeInspector({
        "portfolio_position_lots": [
            {
                "referred_table": "portfolio_trades",
                "constrained_columns": ["source_trade_id"],
                "referred_columns": ["id"],
                "name": "fk_lot_src",
                "ondelete": "NO ACTION",
            },
        ],
    })
    log: List[str] = []
    db = _new_db_without_init()
    db._engine = _FakeEngine("mssql", log)
    with mock.patch.object(storage_mod, "inspect", return_value=inspector):
        with caplog.at_level(logging.WARNING, logger="src.storage"):
            db._ensure_declared_fk_ondelete()
    # 不支持方言不应执行任何 DDL
    assert log == []
    # 必须告警
    assert any("dialect not auto-migrated" in r.getMessage() for r in caplog.records), caplog.records
