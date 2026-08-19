import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from src.storage import Base, DatabaseManager, StrategyParams
from src.repositories.strategy_params_repo import StrategyParamsRepo

@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    class DummyDBManager:
        @staticmethod
        def get_session():
            return TestingSessionLocal()
            
    monkeypatch.setattr("src.repositories.strategy_params_repo.DatabaseManager.get_instance", lambda: DummyDBManager())
    StrategyParamsRepo._cache.clear()
    yield

def test_get_param_default():
    # Should insert default and return it
    val = StrategyParamsRepo.get_param("test_strat", "test_key", 1.23)
    assert val == 1.23
    
    # Check cache
    assert StrategyParamsRepo._cache["test_strat"]["test_key"] == 1.23

def test_get_param_from_db():
    # First call sets default
    StrategyParamsRepo.get_param("test_strat", "test_key", 1.23)
    
    # Clear cache to force DB read
    StrategyParamsRepo.reload_cache()
    
    # Now it should read from DB (default was saved)
    val = StrategyParamsRepo.get_param("test_strat", "test_key", 9.99)
    assert val == 1.23

