# -*- coding: utf-8 -*-
"""「历史数据不足」提示文案回归：不出现原始行数，新股说明还需几个交易日。"""

from __future__ import annotations

import src.core.price_limit as price_limit
from src.services.kronos.messages import insufficient_history_message


def _elapsed(monkeypatch, value) -> None:
    """固定该股上市交易日数（None = 上市日不可得）。"""
    monkeypatch.setattr(price_limit, "listing_elapsed_days", lambda code, as_of=None: value)


def test_new_listing_message_states_remaining_days(monkeypatch) -> None:
    """新股上市初期：说明上市了几个交易日、还需几个交易日，而不是「仅 1 条」。"""
    _elapsed(monkeypatch, 1)
    message = insufficient_history_message("920201", 1, 3)

    assert "上市仅 1 个交易日" in message
    assert "还需 2 个交易日后可用" in message
    assert "条" not in message


def test_elapsed_beyond_requirement_uses_generic_message(monkeypatch) -> None:
    """上市交易日数已达要求（即便取到的行数仍不足）→ 走通用说明，不误称为上市初期。"""
    _elapsed(monkeypatch, 40)
    message = insufficient_history_message("600519", 5, 30)

    assert "已取到 5 个交易日的日线数据" in message
    assert "请稍后重试" in message
    assert "上市仅" not in message
    assert "条" not in message


def test_unknown_listing_date_uses_generic_message(monkeypatch) -> None:
    """上市日不可得（辅助表缺失等）时给通用说明，不臆测为新股。"""
    _elapsed(monkeypatch, None)
    message = insufficient_history_message("600519", 2, 3)

    assert "已取到 2 个交易日的日线数据" in message
    assert "条" not in message


def test_purpose_is_reflected(monkeypatch) -> None:
    """不同预测层的文案要标明用途，便于用户判断影响范围。"""
    _elapsed(monkeypatch, None)
    assert "量化引擎预测" in insufficient_history_message("600519", 10, 30, purpose="量化引擎预测")
    assert "兜底预测" in insufficient_history_message("600519", 10, 20, purpose="兜底预测")
    assert "K线预测" in insufficient_history_message("600519", 10, 20)


def test_zero_rows_is_readable(monkeypatch) -> None:
    """极端情况（一行都没取到）也不能出现负数或空文案。"""
    _elapsed(monkeypatch, None)
    message = insufficient_history_message("600519", 0, 3)

    assert "已取到 0 个交易日" in message
