from unittest.mock import AsyncMock, MagicMock

import anyio
import numpy as np
import pandas as pd
import pytest

from src.repositories.locked_stock_repo import LockedStockRepository
from src.services.t0_engine import T0Engine
from src.services.t0_signal_engine import T0SignalEngine


@pytest.fixture
def sample_1m_data():
    dates = pd.date_range(start="2026-08-12 09:30:00", periods=60, freq="1min")
    data = {
        "open": np.linspace(10, 11, 60),
        "high": np.linspace(10.1, 11.1, 60),
        "low": np.linspace(9.9, 10.9, 60),
        "close": np.linspace(10.05, 11.05, 60),
        "volume": np.random.randint(1000, 5000, size=60),
    }
    return pd.DataFrame(data, index=dates)

def test_t0_signal_engine_integration(sample_1m_data):
    # Mock repositories and dependencies
    mock_locked_repo = MagicMock(spec=LockedStockRepository)
    mock_locked_stock = MagicMock()
    mock_locked_stock.code = "000001"
    mock_locked_stock.market = "SZ"
    mock_locked_stock.locked_price = 10.5
    mock_locked_repo.list_locked_stocks.return_value = [mock_locked_stock]

    mock_data_manager = MagicMock()
    mock_data_manager.get_realtime_quotes = AsyncMock(
        return_value=({"000001": {"price": 11.0}}, None)
    )

    mock_db = MagicMock()
    mock_signal_service = MagicMock()

    async def _run() -> int:
        with pytest.MonkeyPatch.context() as m:
            mock_fetcher = MagicMock()
            mock_fetcher.get_minute_data.return_value = sample_1m_data
            mock_fetcher.get_daily_data.return_value = None

            m.setattr("src.services.t0_signal_engine.DataFetcherManager", lambda: mock_fetcher)

            engine = T0SignalEngine(
                locked_stock_repo=mock_locked_repo,
                data_manager=mock_data_manager,
                db_manager=mock_db,
                signal_service=mock_signal_service,
            )
            return await engine.generate_signals_for_locked_stocks()

    count = anyio.run(_run)
    assert count == 1

    # Test the underlying T0Engine directly
    t0 = T0Engine()
    signal, details = t0.analyze_t0_signal(sample_1m_data, current_position_price=10.0)
    assert signal in ["HOLD", "T0_BUY", "T0_SELL", "T0_STOP"]
    assert "reason" in details
