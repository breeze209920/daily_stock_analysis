from __future__ import annotations

from api.v1.schemas.sim import SimAutoCandidateItem, SimAutoStatusResponse
from src.sim_trading.accounts import SimAccountService
from src.sim_trading.auto_logs import SimAutoLogService
from src.sim_trading.auto_trader import SimAutoTrader
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.models import utcnow_naive


def test_auto_status_accepts_missing_composite_rating() -> None:
    payload = SimAutoStatusResponse(
        candidates=[
            SimAutoCandidateItem(
                code="600519",
                rating=None,
                rating_label=None,
            )
        ]
    )

    assert payload.candidates[0].rating is None
    assert payload.candidates[0].rating_label is None


def _database(tmp_path) -> SimTradingDatabase:
    SimTradingDatabase.reset_instance()
    return SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'sim-auto-logs.db'}")


def test_auto_log_records_full_decision_snapshot(tmp_path) -> None:
    database = _database(tmp_path)
    try:
        account = SimAccountService(database).ensure_account(user_id=7)
        service = SimAutoLogService(database)
        row = service.record_success(
            account_id=int(account["id"]),
            user_id=7,
            trigger="scheduler",
            started_at=utcnow_naive(),
            duration_ms=1234,
            result={
                "summary": "盯盘 1 策略；信号 1 条，成交 1 笔",
                "auto_selected": [
                    {
                        "code": "600519",
                        "name": "贵州茅台",
                        "close": 1500.0,
                        "probability_pct": 72.5,
                        "risk_reward_ratio": 1.8,
                        "trend_score": 80,
                    }
                ],
                "signals": [{"symbol": "600519", "action": "buy", "quantity": 100}],
                "executed": [{"id": 1, "symbol": "600519", "status": "filled"}],
                "errors": [],
                "equity": {"equity": 100100.0},
            },
            log_context={
                "strategies": [{"id": 3, "strategy_type": "momentum_follow"}],
                "held_codes": [],
                "snapshot": {
                    "trade_date": "2026-09-26",
                    "universe_size": 5300,
                },
            },
        )

        assert row["status"] == "completed"
        assert row["candidate_count"] == 1
        assert row["signal_count"] == 1
        assert row["filled_count"] == 1
        assert row["candidates"][0]["code"] == "600519"
        assert row["config"]["snapshot"]["universe_size"] == 5300

        service.append_t0(
            account_id=int(account["id"]),
            t0={"opened": 1, "closed": 1, "summary": "做T闭环 1 次"},
        )
        logs = service.list_logs(
            account_id=int(account["id"]),
            user_id=7,
            limit=10,
        )
        assert logs[0]["t0_opened"] == 1
        assert logs[0]["t0_closed"] == 1
        assert logs[0]["t0_summary"] == "做T闭环 1 次"
    finally:
        SimTradingDatabase.reset_instance()


def test_auto_log_records_failure_and_filters(tmp_path) -> None:
    database = _database(tmp_path)
    try:
        account = SimAccountService(database).ensure_account(user_id=9)
        service = SimAutoLogService(database)
        service.record_failure(
            account_id=int(account["id"]),
            user_id=9,
            trigger="manual",
            started_at=utcnow_naive(),
            duration_ms=15,
            error="行情源不可用",
        )

        logs = service.list_logs(
            account_id=int(account["id"]),
            user_id=9,
            status="failed",
            trigger="manual",
        )
        assert len(logs) == 1
        assert logs[0]["status"] == "failed"
        assert logs[0]["error_message"] == "行情源不可用"
    finally:
        SimTradingDatabase.reset_instance()


def test_auto_trader_persists_a_run_log(tmp_path) -> None:
    database = _database(tmp_path)
    try:
        account = SimAccountService(database).ensure_account(user_id=11)
        result = SimAutoTrader(database).run_tick(
            account_id=int(account["id"]),
            user_id=11,
            trigger="manual",
        )

        assert result["summary"]
        logs = SimAutoLogService(database).list_logs(
            account_id=int(account["id"]),
            user_id=11,
            limit=10,
        )
        assert len(logs) == 1
        assert logs[0]["trigger"] == "manual"
        assert logs[0]["status"] == "completed"
        assert logs[0]["summary"] == result["summary"]
    finally:
        SimTradingDatabase.reset_instance()
