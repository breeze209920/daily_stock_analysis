# -*- coding: utf-8 -*-
"""``SimTradingDatabase`` 的库地址解析（``_database_url``）回归测试。

背景：``_database_url`` 需先加载 ``.env`` 再读 ``SIM_TRADING_DATABASE_URL``。
若顺序反了，首次调用会退回主库 ``Config.database_path``，而后续调用（``.env``
已被 ``Config`` 加载）读到拆分后的模拟盘库地址——同一单例被解析出两个 URL，
要么抛 "already initialized with a different URL"，要么把单例静默绑到错误的库。
"""
from __future__ import annotations

from src.sim_trading import database as db_mod


def test_database_url_is_stable_when_env_is_loaded_as_a_side_effect(monkeypatch):
    """首次调用前进程环境里没有该变量；``Config.get_instance()`` 加载 ``.env`` 后才注入。

    修复后，``_database_url`` 必须先触发 ``Config``（从而 ``load_dotenv``）再读环境变量，
    因此两次调用应得到同一地址（拆分后的模拟盘库），不会再出现「先主库、后模拟盘库」。
    """
    monkeypatch.delenv("SIM_TRADING_DATABASE_URL", raising=False)

    class _FakeConfig:
        database_path = "/tmp/dsa-main.db"

    def _fake_get_instance():
        # 模拟 load_dotenv 的副作用：Config 首次实例化时把拆分库地址写入进程环境。
        monkeypatch.setenv("SIM_TRADING_DATABASE_URL", "sqlite:////tmp/dsa-sim.db")
        return _FakeConfig()

    import src.config as config_mod

    monkeypatch.setattr(config_mod.Config, "get_instance", staticmethod(_fake_get_instance))

    first = db_mod._database_url()
    second = db_mod._database_url()
    assert first == second == "sqlite:////tmp/dsa-sim.db"


def test_database_url_falls_back_to_config_database_path(monkeypatch, tmp_path):
    """未配置 ``SIM_TRADING_DATABASE_URL`` 时，回退到 ``Config.database_path``。"""
    monkeypatch.delenv("SIM_TRADING_DATABASE_URL", raising=False)
    main_db = tmp_path / "stock_analysis.db"

    class _FakeConfig:
        database_path = str(main_db)

    import src.config as config_mod

    monkeypatch.setattr(
        config_mod.Config, "get_instance", staticmethod(lambda: _FakeConfig())
    )

    assert db_mod._database_url() == f"sqlite:///{main_db.resolve()}"


def test_database_url_prefers_explicit_env_after_config_load(monkeypatch, tmp_path):
    """``SIM_TRADING_DATABASE_URL`` 已存在（Config 加载后）时优先使用该拆分库地址。"""
    monkeypatch.setenv("SIM_TRADING_DATABASE_URL", "sqlite:////tmp/dsa-sim.db")

    import src.config as config_mod

    class _FakeConfig:
        database_path = str(tmp_path / "stock_analysis.db")

    monkeypatch.setattr(
        config_mod.Config, "get_instance", staticmethod(lambda: _FakeConfig())
    )

    assert db_mod._database_url() == "sqlite:////tmp/dsa-sim.db"
