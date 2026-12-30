# -*- coding: utf-8 -*-
"""C-09：ClickHouse / DuckDB 拼接前输入白名单守卫回归（不触网）。"""

from __future__ import annotations

from datetime import date

import pytest

from src.repositories.stock_repo import _safe_code, _safe_date, _safe_limit


@pytest.mark.parametrize("code", ["600519", "000001.SZ", "sh600519", "688112.SH"])
def test_safe_code_accepts_standard_codes(code: str) -> None:
    assert _safe_code(code) == code.upper()


@pytest.mark.parametrize("code", [
    "600519' OR 1=1 --", "600519; DROP TABLE stock_daily", "../../etc/passwd",
    "", None, "6005190000",
])
def test_safe_code_rejects_injection(code: object) -> None:
    with pytest.raises(ValueError):
        _safe_code(code)  # type: ignore[arg-type]


def test_safe_date_and_limit_are_bounded() -> None:
    assert _safe_date(date(2026, 12, 30)) == "2026-12-30"
    with pytest.raises(ValueError):
        _safe_date("2026-12-30'; DROP TABLE stock_daily; --")  # type: ignore[arg-type]
    assert _safe_limit(-5) == 1
    assert _safe_limit(999999) == 5000


def test_repo_never_sends_injected_code_to_clickhouse(monkeypatch) -> None:
    from src.repositories import stock_repo

    called = []
    monkeypatch.setattr(stock_repo.clickhouse_manager, "query_df",
                        lambda q: called.append(q) or [])
    assert stock_repo.StockRepository(db_manager=object()).get_latest("600519' OR 1=1 --") == []
    assert called == []
