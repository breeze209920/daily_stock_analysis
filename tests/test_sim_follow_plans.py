# -*- coding: utf-8 -*-
"""跟随交易清单：预设参数口径 + 一键跟随 + 次日自动卖出全链路。

跟随清单的价值在于「参数准确、可跟随、按预设执行」：这里锁定三件事——
1. 预设参数由服务端按预测高低点换算（含容差）并按整手取数量；
2. 一键跟随下的必须是限价买入单（source=follow）且参数被冻结进计划快照；
3. 买入成交后由 sweep 在次一交易日自动挂卖单，成交后计划收尾为已完成。
"""
from __future__ import annotations

# 选股前置开关：本文件测的是开关关闭时的原有契约（闸门另有专项用例）
from datetime import date

import pytest

from src.sim_trading.accounts import SimAccountService, get_account_row
from src.sim_trading.database import SimTradingDatabase
from src.sim_trading.follow_plans import FollowPlanService, build_preset
from src.sim_trading.models import SimFollowPlan, SimPosition


def _market_today() -> str:
    """按测试运行时取当日，避免候选/行情在模块导入期取值后跨午夜失效。"""
    return date.today().isoformat()


class _Quote:
    """可变的行情桩：测试里直接改 price 来模拟价格走到买/卖限价。"""

    def __init__(self) -> None:
        self.price = 9.00
        self.prev_close = 9.20
        self.high = 9.30
        self.low = 8.80
        self.volume = 1_000_000.0
        self.bar_date = _market_today()

    def as_reference(self) -> dict[str, float]:
        return {
            "price": self.price,
            "prev_close": self.prev_close,
            "high": self.high,
            "low": self.low,
            "volume": self.volume,
            "bar_date": self.bar_date,
        }


def _candidate() -> dict:
    return {
        "code": "600623",
        "name": "华谊集团",
        "market": "cn",
        "close": 9.00,
        "pred_low": 8.85,
        "pred_high": 9.40,
        "pred_source": "panel",
        "pred_target_date": _market_today(),
        "score": 88.5,
        "entry_score": 72.0,
        "entry_label": "低位承接",
        "entry_reasons": ["回踩 MA5 不破"],
        "probability_pct": 61.0,
        "risk_reward_ratio": 2.4,
        "trend_score": 70.0,
        "amplitude_pct": 4.2,
        "turnover_rate": 5.1,
        "change_pct": -1.2,
        "grade": "A",
        "reason": "严格机会 + 主力净流入",
    }


def test_build_preset_derives_full_params_from_prediction():
    """预设参数：买入=预测最低×(1+buy_tol)、卖出=预测最高×(1−sell_tol)、数量按整手取。

    缓冲**非对称**（买 +0.5% / 卖 −2.0%，见 prediction_levels 的台账证据）。
    """
    preset = build_preset(_candidate(), budget=30_000.0, generated_at="2026-10-12T22:00:00")

    assert preset is not None
    assert preset["buy_price"] == 8.89           # 8.85 × 1.005
    assert preset["sell_price"] == 9.21          # 9.40 × 0.98
    assert preset["buy_quantity"] == 3300        # 30000 ÷ 8.89 → 33 手
    assert preset["buy_amount"] == 29337.0       # 8.89 × 3300
    assert preset["expected_profit_pct"] == 3.6
    assert preset["stop_price"] == 8.71          # 买入价下方 2%
    assert preset["pred_source_label"] == "Kronos 面板"
    # 逻辑与风险必须能读懂「为什么买、买在哪、什么时候卖、会怎么错」
    assert "低位承接" in preset["logic"] and "9.21" in preset["logic"]
    assert "模型对次日方向与幅度信息量有限" in preset["risk"]
    assert "自动失效" in preset["risk"]


def test_build_preset_skips_candidates_without_usable_levels():
    assert build_preset({**_candidate(), "pred_high": 0.0}, budget=30_000.0) is None
    assert build_preset({**_candidate(), "pred_high": 8.80}, budget=30_000.0) is None
    # 买不起一手 → 不进清单
    assert build_preset(_candidate(), budget=300.0) is None


@pytest.fixture()
def env(tmp_path, monkeypatch):
    # 逐用例显式关闭闸门：默认值是 true，若只靠模块导入期 setdefault，
    # 在整包运行顺序里会被其它用例/环境改动带偏，导致候选被剔除、清单为空。
    monkeypatch.setenv("QUANT_REQUIRE_PREDICTED_UP", "false")
    SimTradingDatabase.reset_instance()
    database = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'follow.db'}")
    account = SimAccountService(database).ensure_account(user_id=7)
    quote = _Quote()
    monkeypatch.setattr(
        "src.sim_trading.orders.fetch_reference_bar", lambda symbol: quote.as_reference()
    )
    # 清单只能读候选缓存：这里直接喂缓存版入口，顺带锁死「请求路径不得同步算候选」
    monkeypatch.setattr(
        "src.sim_trading.follow_plans.select_candidates_cached", lambda **_: [dict(_candidate())]
    )
    monkeypatch.setattr(
        "src.sim_trading.follow_plans.snapshot_meta",
        lambda: {
            "generated_at": "2026-10-12T22:00:00",
            "trade_date": "2026-10-12",
            "data_source": "market_quant",
        },
    )
    monkeypatch.setattr(
        "src.sim_trading.follow_plans._buy_target_date",
        lambda *args, **kwargs: date.today().isoformat(),
    )
    service = FollowPlanService(database=database)
    yield {
        "database": database,
        "account_id": int(account["id"]),
        "quote": quote,
        "service": service,
    }


def test_list_plans_exposes_every_field_the_confirm_form_needs(env):
    listing = env["service"].list_plans(account_id=env["account_id"], user_id=7)

    assert listing["trade_date"] == "2026-10-12"
    assert listing["generated_at"] == "2026-10-12T22:00:00"
    plan = listing["plans"][0]
    assert plan["symbol"] == "600623" and plan["name"] == "华谊集团"
    for key in ("buy_price", "buy_quantity", "buy_amount", "sell_price", "stop_price",
                "logic", "risk", "pred_source_label", "budget", "lot_size"):
        assert key in plan
    assert plan["followed"] is None
    assert listing["followed"] == []


def test_list_plans_never_blocks_on_cold_candidates(tmp_path, monkeypatch):
    """候选缓存为空时必须立刻返回（并标注计算中），绝不能同步跑预测拖死接口。"""
    monkeypatch.setenv("QUANT_REQUIRE_PREDICTED_UP", "false")
    SimTradingDatabase.reset_instance()
    database = SimTradingDatabase(db_url=f"sqlite:///{tmp_path / 'cold.db'}")
    account = SimAccountService(database).ensure_account(user_id=9)

    calls = {"cached": 0}

    def _cached(**_):
        calls["cached"] += 1
        return []

    def _must_not_call(**_):
        raise AssertionError("清单接口不允许同步计算候选（必须走只读缓存）")

    monkeypatch.setattr("src.sim_trading.follow_plans.select_candidates_cached", _cached)
    # 同步计算候选的入口（universe.select_candidates）绝不允许在请求路径上被调用
    monkeypatch.setattr("src.sim_trading.universe.select_candidates", _must_not_call)
    monkeypatch.setattr(
        "src.sim_trading.follow_plans.snapshot_meta",
        lambda: {"generated_at": "", "trade_date": "2026-10-13", "data_source": "market_quant"},
    )

    listing = FollowPlanService(database=database).list_plans(
        account_id=int(account["id"]), user_id=9
    )

    assert calls["cached"] == 1
    assert listing["candidates_ready"] is False
    assert listing["plans"] == []


def test_follow_places_limit_buy_and_freezes_the_preset(env):
    service, account_id = env["service"], env["account_id"]

    result = service.follow(account_id=account_id, user_id=7, symbol="600623")

    order = result["order"]
    assert order["side"] == "buy" and order["order_type"] == "limit"
    assert order["source"] == "follow"
    assert order["limit_price"] == 8.89
    assert order["effective_date"] == _market_today()
    assert order["status"] == "pending"          # 现价 9.00 未触及买入价
    plan = result["plan"]
    assert plan["status"] == "following"
    assert plan["preset"]["buy_price"] == 8.89   # 冻结的预设参数可事后核对
    assert plan["preset"]["pred_target_date"] == _market_today()
    assert plan["preset"]["risk"]

    # 重复跟随同一目标日被拦下（避免同一天重复建仓）
    with pytest.raises(Exception) as excinfo:
        service.follow(account_id=account_id, user_id=7, symbol="600623")
    assert "already_followed" in str(getattr(excinfo.value, "code", "")) or "已经跟随" in str(excinfo.value)


def test_buy_fill_then_next_day_auto_sell_closes_the_plan(env):
    service, account_id, quote = env["service"], env["account_id"], env["quote"]
    service.follow(account_id=account_id, user_id=7, symbol="600623")

    # 价格跌到买入限价下方 → 撮合成交 → 计划转为「已买入 · 待次日卖出」
    quote.price = 8.80
    service.sweep(account_id=account_id, user_id=7, settle=True)
    row = service._followed_rows(account_id=account_id, user_id=7)[0]
    assert row.status == "holding"
    assert float(row.filled_buy_price) == 8.80

    # 买入当日受 T+1 限制卖不掉：挂单失败只记「待重试」，不允许越权卖出
    service.sweep(account_id=account_id, user_id=7, settle=True, today=date(2099, 1, 1))
    row = service._followed_rows(account_id=account_id, user_id=7)[0]
    assert row.status == "holding" and "待重试" in row.note

    # 次一交易日解冻后自动挂卖单，价格触及卖出限价即成交收尾
    with env["database"].transaction(immediate=True) as session:
        account = get_account_row(session, account_id)
        account.last_roll_date = "2000-01-01"
        position = session.query(SimPosition).filter_by(account_id=account_id).one()
        position.available_quantity = float(position.quantity)
        plan = session.query(SimFollowPlan).filter_by(account_id=account_id, user_id=7).one()
        plan.sell_target_date = "2099-01-01"
    quote.bar_date = "2099-01-01"

    service.sweep(account_id=account_id, user_id=7, settle=True, today=date(2099, 1, 1))
    row = service._followed_rows(account_id=account_id, user_id=7)[0]
    assert row.status == "selling" and row.sell_order_id
    assert float(row.sell_price) == 9.21
    sell_orders = service._orders.list_orders(account_id=account_id, user_id=7)
    sell_order = next(item for item in sell_orders if item["id"] == row.sell_order_id)
    assert sell_order["effective_date"] == row.sell_target_date

    quote.price = 9.50
    service.sweep(account_id=account_id, user_id=7, settle=True, today=date(2099, 1, 1))
    row = service._followed_rows(account_id=account_id, user_id=7)[0]
    assert row.status == "closed"
    assert float(row.filled_sell_price) == 9.50
    assert float(row.realized_pnl) > 0


def test_expired_buy_is_cancelled_and_reviewed(env):
    """买入日收盘后仍未触及买入价 → 计划作废（不成交），并在清单里如实标注。"""
    service, account_id = env["service"], env["account_id"]
    result = service.follow(account_id=account_id, user_id=7, symbol="600623")
    assert result["plan"]["buy_target_date"]

    service.sweep(
        account_id=account_id,
        user_id=7,
        settle=True,
        today=date(2099, 1, 1),  # 远超买入目标日
    )

    rows = service._followed_rows(account_id=account_id, user_id=7)
    assert rows[0].status == "cancelled"
    assert "失效" in rows[0].note
    listing = service.list_plans(account_id=account_id, user_id=7)
    assert listing["followed"][0]["status_label"] == "已取消"


def test_delete_and_clear_finished_follow_records(env):
    """已结束记录可单条删除/一键清除；进行中的计划必须先取消。"""
    service, account_id = env["service"], env["account_id"]
    plan_id = service.follow(account_id=account_id, user_id=7, symbol="600623")["plan"]["id"]

    # 进行中直接删除会被拦下，避免留下无人处理的挂单
    with pytest.raises(Exception) as excinfo:
        service.delete(account_id=account_id, user_id=7, plan_id=plan_id)
    assert getattr(excinfo.value, "status_code", None) == 409
    # 一键清除只处理已结束记录，进行中的保留
    assert service.clear(account_id=account_id, user_id=7)["deleted"] == 0
    assert len(service._followed_rows(account_id=account_id, user_id=7)) == 1

    service.cancel(account_id=account_id, user_id=7, plan_id=plan_id)
    assert service.clear(account_id=account_id, user_id=7)["deleted"] == 1
    assert service._followed_rows(account_id=account_id, user_id=7) == []

    # 记录删掉后可以重新跟随同一标的（唯一键不再被历史记录占住）
    again_id = service.follow(account_id=account_id, user_id=7, symbol="600623")["plan"]["id"]
    service.cancel(account_id=account_id, user_id=7, plan_id=again_id)
    assert service.delete(account_id=account_id, user_id=7, plan_id=again_id)["deleted"] == 1
    assert service._followed_rows(account_id=account_id, user_id=7) == []


# ---------------------------------------------------------------------------
# 计划买入价 vs 最新现价：更低现价触发替换
# ---------------------------------------------------------------------------


def _follow_with_close(env, monkeypatch, close: float) -> dict:
    monkeypatch.setattr(
        "src.sim_trading.follow_plans.select_candidates_cached",
        lambda **_: [{**_candidate(), "close": close}],
    )
    return env["service"].follow(account_id=env["account_id"], user_id=7, symbol="600623")


def test_follow_uses_lower_market_price_below_plan(env, monkeypatch, caplog):
    """现价低于计划价（阈值内）→ 用现价挂单，快照保留完整价格链路。"""
    with caplog.at_level("INFO", logger="src.sim_trading.follow_plans"):
        result = _follow_with_close(env, monkeypatch, 8.60)

    assert result["order"]["limit_price"] == 8.60
    assert result["price_adjustment"] == {
        "planned_price": 8.89,
        "market_price": 8.60,
        "executed_price": 8.60,
        "adjusted": True,
        "guarded": False,
        "deviation_pct": 3.26,
        "reason": "现价低于计划价 3.26%，按更低现价执行",
    }
    assert float(result["plan"]["buy_price"]) == 8.60
    preset = result["plan"]["preset"]
    assert preset["planned_buy_price"] == 8.89
    assert preset["execution_price"] == 8.60
    assert preset["buy_amount"] == round(8.60 * preset["buy_quantity"], 2)
    assert "价格下调" in caplog.text and "计划价=8.89" in caplog.text and "执行价=8.60" in caplog.text
    assert "计划价 8.89" in result["order"]["reason"]


def test_follow_keeps_plan_price_when_market_price_equal(env, monkeypatch):
    """现价等于计划价 → 不做替换，按计划价挂单。"""
    result = _follow_with_close(env, monkeypatch, 8.89)

    assert result["order"]["limit_price"] == 8.89
    assert result["price_adjustment"]["adjusted"] is False
    assert result["price_adjustment"]["guarded"] is False
    assert float(result["plan"]["buy_price"]) == 8.89
    assert result["plan"]["preset"]["execution_price"] == 8.89


def test_follow_ignores_abnormal_price_dive(env, monkeypatch, caplog):
    """现价瞬间跳水超过阈值 → 判定异常，沿用计划价并告警。"""
    with caplog.at_level("WARNING", logger="src.sim_trading.follow_plans"):
        result = _follow_with_close(env, monkeypatch, 8.00)

    assert result["order"]["limit_price"] == 8.89
    assert result["price_adjustment"]["adjusted"] is False
    assert result["price_adjustment"]["guarded"] is True
    assert float(result["plan"]["buy_price"]) == 8.89
    assert "异常低价保护" in caplog.text and "触发现价=8.00" in caplog.text
    assert "异常低价" in result["plan"]["note"]
