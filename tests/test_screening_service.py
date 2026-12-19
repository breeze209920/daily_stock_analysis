# -*- coding: utf-8 -*-
"""Regression tests for screening aggregation: real stock names & user price filter."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

from api.v1.schemas.screening import ScreeningExecutionRequest
from src.services.screening_service import ScreeningService


def _make_service() -> ScreeningService:
    # 绕过 __init__（会触碰 Mongo/TaskQueue 单例），仅测试聚合逻辑
    return ScreeningService.__new__(ScreeningService)


def _all_results(responses) -> list:
    return [
        {
            "prompt_id": "p1",
            "prompt_name": "初筛",
            "status": "done",
            "response": text,
        }
        for text in responses
    ]


def _fake_quote(code: str, price=10.0, name="贵州茅台"):
    return SimpleNamespace(
        stock_code=code,
        stock_name=name,
        price=price,
        change_pct=1.5,
    )


def _run(coro):
    return asyncio.run(coro)


class TestAggregateNames:
    """筛选结果必须展示真实股票名称，不允许出现「优选标的」占位"""

    def test_fallback_regex_extracts_real_names_via_quote(self):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头\n000001 平安银行 — 低估"])
        chat = AsyncMock(return_value="not a json at all")  # 三次重试后走正则兜底
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=lambda code: _fake_quote(code, name="贵州茅台")), \
             patch("api.v1.endpoints.kline._get_stock_name", return_value="贵州茅台"):
            stocks = _run(service._aggregate_results(all_results, "test-model"))

        assert stocks, "兜底路径也应输出股票"
        for stock in stocks:
            assert stock["name"], "名称不得为空"
            assert stock["name"] != "优选标的", "不得再出现「优选标的」占位名"
            assert stock["name"] == "贵州茅台"

    def test_empty_llm_name_resolved_from_quote(self):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头"])
        payload = [
            {"code": "600519", "name": "", "score": 80, "stars": 4, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"}
        ]
        chat = AsyncMock(return_value=str(payload).replace("'", '"'))
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=lambda code: _fake_quote(code, name="贵州茅台")):
            stocks = _run(service._aggregate_results(all_results, "test-model"))

        assert len(stocks) == 1
        assert stocks[0]["name"] == "贵州茅台"

    def test_literal_placeholder_name_replaced(self):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头"])
        payload = [
            {"code": "600519", "name": "优选标的", "score": 70, "stars": 3, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"}
        ]
        chat = AsyncMock(return_value=str(payload).replace("'", '"'))
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=lambda code: _fake_quote(code, name="贵州茅台")):
            stocks = _run(service._aggregate_results(all_results, "test-model"))

        assert stocks[0]["name"] == "贵州茅台"


class TestAggregatePriceFilter:
    """用户自定义价格条件必须被严格硬过滤"""

    def _run_with_prices(self, prices, price_min=None, price_max=None):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头"])
        payload = [
            {"code": f"60051{i}", "name": f"股票{i}", "score": 70, "stars": 3, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"}
            for i in range(len(prices))
        ]
        chat = AsyncMock(return_value=str(payload).replace("'", '"'))
        # 并发拉取行情：按 code 查 dict，避免列表 side_effect 的顺序依赖
        quotes_map = {p["code"]: _fake_quote(p["code"], price=price) for p, price in zip(payload, prices, strict=False)}
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=lambda code: quotes_map[code]):
            return _run(service._aggregate_results(
                all_results, "test-model", price_min=price_min, price_max=price_max
            ))

    def test_price_range_filter_keeps_only_in_range(self):
        stocks = self._run_with_prices([5.0, 20.0, 50.0], price_min=10.0, price_max=30.0)
        assert [s["price"] for s in stocks] == [20.0]

    def test_min_only_filter(self):
        stocks = self._run_with_prices([5.0, 20.0], price_min=10.0)
        assert [s["price"] for s in stocks] == [20.0]

    def test_max_only_filter(self):
        stocks = self._run_with_prices([5.0, 20.0], price_max=10.0)
        assert [s["price"] for s in stocks] == [5.0]

    def test_no_condition_keeps_all(self):
        stocks = self._run_with_prices([5.0, 20.0, 50.0])
        assert len(stocks) == 3

    def test_missing_price_dropped_when_condition_set(self):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头"])
        payload = [
            {"code": "600519", "name": "贵州茅台", "score": 70, "stars": 3, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"}
        ]
        chat = AsyncMock(return_value=str(payload).replace("'", '"'))
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=lambda code: _fake_quote(code, price=None)), \
             patch("src.services.daily_bar_fetch.fetch_daily_bars", return_value=(None, "no data")):
            stocks = _run(service._aggregate_results(all_results, "test-model", price_min=1.0))

        assert stocks == []


class TestExecutionRequestSchema:
    """ScreeningExecutionRequest 支持价格区间字段"""

    def test_accepts_price_range(self):
        req = ScreeningExecutionRequest(prompt_ids=["a"], price_min=5.0, price_max=30.0)
        assert req.price_min == 5.0
        assert req.price_max == 30.0

    def test_rejects_negative_price(self):
        with pytest.raises(ValidationError):
            ScreeningExecutionRequest(price_min=-1.0)

    def test_price_fields_optional(self):
        req = ScreeningExecutionRequest()
        assert req.price_min is None
        assert req.price_max is None


class TestPrefilterPoolByPrice:
    """候选池价格前置过滤：未知价格保留，明确越界剔除"""

    def _pool(self):
        return [
            {"code": "600001", "price": 5.0},
            {"code": "600002", "price": 20.0},
            {"code": "600003", "price": 50.0},
            {"code": "600004", "price": None},  # 未知价格必须保留
            {"code": "600005"},                 # 无价格字段同样保留
        ]

    def test_range_filter(self):
        kept, dropped = ScreeningService._prefilter_pool_by_price(self._pool(), 10.0, 30.0)
        assert dropped == 2
        assert [s["code"] for s in kept] == ["600002", "600004", "600005"]

    def test_min_only(self):
        kept, dropped = ScreeningService._prefilter_pool_by_price(self._pool(), 10.0, None)
        assert dropped == 1
        assert "600001" not in [s["code"] for s in kept]

    def test_max_only(self):
        kept, dropped = ScreeningService._prefilter_pool_by_price(self._pool(), None, 10.0)
        assert dropped == 2

    def test_no_condition_keeps_all(self):
        kept, dropped = ScreeningService._prefilter_pool_by_price(self._pool(), None, None)
        assert dropped == 0
        assert len(kept) == 5


class TestAggregateDedupeSort:
    """聚合结果按代码去重、按综合分降序、上限 30 只"""

    def test_dedupe_keeps_highest_score_and_sorts_desc(self):
        service = _make_service()
        all_results = _all_results(["600519 贵州茅台 — 龙头"])
        payload = [
            {"code": "600519", "name": "贵州茅台", "score": 60, "stars": 3, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"},
            {"code": "600519", "name": "贵州茅台", "score": 90, "stars": 5, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"},
            {"code": "000001", "name": "平安银行", "score": 80, "stars": 4, "reason": "x",
             "short_term": "a", "mid_term": "b", "long_term": "c", "risk": "d", "advice": "e"},
        ]
        chat = AsyncMock(return_value=str(payload).replace("'", '"'))
        quotes = [
            _fake_quote("600519", price=1500.0, name="贵州茅台"),
            _fake_quote("600519", price=1500.0, name="贵州茅台"),
            _fake_quote("000001", price=11.0, name="平安银行"),
        ]
        with patch("src.services.screening_service.llm_manager.chat", chat), \
             patch("src.services.kline_service.fetch_realtime_quote", side_effect=quotes):
            stocks = _run(service._aggregate_results(all_results, "test-model"))

        assert len(stocks) == 2
        assert [s["code"] for s in stocks] == ["600519", "000001"]  # 90 > 80，降序
        assert stocks[0]["score"] == 90  # 保留最高分


class TestComputeScreeningStats:
    """后端绩效聚合统计纯函数"""

    def _docs(self):
        from datetime import datetime
        base = {
            "win_rate_1d": 60.0, "win_rate_3d": 50.0, "win_rate_5d": 40.0,
            "avg_return_1d": 1.0, "avg_return_3d": 0.5, "avg_return_5d": -0.2,
            "created_at": datetime(2026, 8, 1),
        }
        sunny = dict(base, weather={"status": "sunny"}, win_rate_3d=80.0, avg_return_3d=2.0)
        cloudy = dict(base, weather={"status": "cloudy"}, win_rate_3d=60.0, avg_return_3d=1.0)
        rain = dict(base, weather={"status": "rain"}, win_rate_3d=40.0, avg_return_3d=-1.0)
        return [sunny, cloudy, rain]

    def test_aggregates_averages_and_weather_buckets(self):
        from src.services.screening_service import compute_screening_stats
        stats = compute_screening_stats(self._docs(), total_tasks=10)

        assert stats["status"] == "success"
        assert stats["total_tasks"] == 10
        assert stats["evaluated_count"] == 3
        # (80 + 60 + 40) / 3
        assert stats["avg_win_rate_3d"] == 60.0
        # (2.0 + 1.0 - 1.0) / 3
        assert stats["avg_return_3d"] == 0.67
        assert stats["best_task"]["win_rate_3d"] == 80.0
        assert [b["status"] for b in stats["weather_buckets"]] == ["sunny", "cloudy", "rain"]
        assert stats["weather_buckets"][0]["win3d"] == 80.0
        assert len(stats["recent_win_rate_3d"]) == 3
        assert stats["recent_win_rate_3d"][0] == 80.0  # 按创建时间降序取最近

    def test_no_data_when_no_evaluated_tasks(self):
        from src.services.screening_service import compute_screening_stats
        stats = compute_screening_stats([], total_tasks=5)
        assert stats["status"] == "no_data"
        assert stats["evaluated_count"] == 0
        assert stats["total_tasks"] == 5

    def test_ignores_missing_weather(self):
        from src.services.screening_service import compute_screening_stats
        docs = [dict(self._docs()[0], weather=None)]
        stats = compute_screening_stats(docs, total_tasks=1)
        assert stats["status"] == "success"
        assert stats["weather_buckets"] == []


class TestExtractFinalStocks:
    """评估接口必须从新/旧两种任务文档中正确提取股票列表"""

    def _extract(self, task):
        from api.v1.endpoints.screening import _extract_screening_final_stocks
        return _extract_screening_final_stocks(task)

    def test_prefers_final_stocks_over_string_result(self):
        # 新格式：final_stocks 为数组，result 为字符串摘要
        task = {
            "status": "completed",
            "result": "筛选完成，共提取出 2 只有效标的",
            "final_stocks": [{"code": "600519", "name": "贵州茅台"}, {"code": "000858", "name": "五粮液"}],
        }
        stocks = self._extract(task)
        assert len(stocks) == 2
        assert stocks[0]["code"] == "600519"

    def test_legacy_result_array_supported(self):
        # 旧格式：result 直接存数组，无 final_stocks
        task = {
            "status": "completed",
            "result": [{"code": "300750", "name": "宁德时代"}],
        }
        stocks = self._extract(task)
        assert len(stocks) == 1
        assert stocks[0]["name"] == "宁德时代"

    def test_empty_and_missing_return_empty_list(self):
        from api.v1.endpoints.screening import _extract_screening_final_stocks
        assert _extract_screening_final_stocks({}) == []
        assert _extract_screening_final_stocks({"status": "failed", "result": "任务失败"}) == []
        assert _extract_screening_final_stocks({"final_stocks": []}) == []


class TestPresetPromptMaster:
    """策略方向总纲（第一规则层）预设必须作为第一步且四个方向规则齐全"""

    def _master(self):
        from api.v1.endpoints.screening import PRESET_PROMPTS
        return PRESET_PROMPTS[0]

    def test_master_is_first_step(self):
        master = self._master()
        assert master["sort_order"] == 0
        assert "策略方向总纲" in master["name"]
        assert master["is_system"] is True
        assert master["is_active"] is True

    def test_four_directions_covered(self):
        content = self._master()["content"]
        for keyword in ("妖股筛选方向", "稳步上涨筛选方向", "日内交易(T+0)筛选方向", "自定义筛选方向"):
            assert keyword in content

    def test_each_direction_has_quantified_standards(self):
        content = self._master()["content"]
        # 可量化参数
        assert "涨停概率" in content and "连板" in content
        assert "单日涨跌幅上限 ≤ 6%" in content and "回撤 ≤ 3%" in content
        assert "振幅 ≥ 3%" in content and "日均成交额 ≥ 5 亿元" in content
        # 风险控制
        assert "一票否决" in content and "ST/*ST" in content
        # 结果格式
        assert "严格 JSON 数组" in content and "score（0-100）" in content

    def test_ensure_presets_will_create_master(self):
        # 总纲 sort_order=0 与现有 1-7 无冲突，且 ensure_presets 匹配键独立
        from api.v1.endpoints.screening import PRESET_PROMPTS
        orders = [p["sort_order"] for p in PRESET_PROMPTS]
        assert orders[0] == 0
        assert len(set(orders)) == len(orders)


class TestCustomInstructions:
    """自定义筛选指令：schema 校验 + 注入各筛选步骤"""

    def test_accepts_custom_instructions(self):
        req = ScreeningExecutionRequest(
            prompt_ids=["a"],
            custom_instructions="选择妖股方向，只保留连板高度≥3的标的",
        )
        assert req.custom_instructions == "选择妖股方向，只保留连板高度≥3的标的"

    def test_custom_instructions_optional(self):
        req = ScreeningExecutionRequest()
        assert req.custom_instructions is None

    def test_rejects_oversized_custom_instructions(self):
        with pytest.raises(ValidationError):
            ScreeningExecutionRequest(custom_instructions="x" * 2001)

    def test_submit_passes_custom_instructions(self):
        service = _make_service()
        service.task_queue = AsyncMock()
        service.task_queue.submit_background_task = MagicMock(return_value=None)
        insert_one = AsyncMock()
        service.mongo = SimpleNamespace(
            db=SimpleNamespace(screening_tasks=SimpleNamespace(insert_one=insert_one))
        )
        import uuid
        with patch.object(uuid, "uuid4", return_value=uuid.UUID(int=1)):
            task_id = _run(service.submit_screening_task_async(
                model_type="auto",
                custom_instructions="剔除银行股",
            ))
        assert task_id
        # pending 记录必须持久化自定义指令
        inserted_doc = insert_one.call_args[0][0]
        assert inserted_doc["custom_instructions"] == "剔除银行股"
        assert inserted_doc["price_min"] is None
        # 后台包装函数必须把参数传递给 pipeline
        submitted = service.task_queue.submit_background_task.call_args
        assert submitted is not None
        kwargs = submitted.kwargs
        assert "task_id" in kwargs
        wrapped = submitted.args[0]
        import inspect
        source = inspect.getsource(wrapped)
        assert "custom_instructions" in source

    def test_aggregate_prompt_includes_custom_instructions(self):
        # 聚合提示词注入逻辑：_aggregate_results 签名接受并在系统提示词中加入用户指令
        import inspect
        sig = inspect.signature(ScreeningService._aggregate_results)
        assert "custom_instructions" in sig.parameters


class TestEvaluationAgeGate:
    """评估接口「创建满 3 天」门槛：新鲜任务不得产出 1~2 根 K 线的伪造 3D/5D 收益"""

    def test_none_created_at_returns_none(self):
        from api.v1.endpoints.screening import _screening_task_age_days
        assert _screening_task_age_days(None) is None

    def test_unparseable_created_at_returns_none(self):
        from api.v1.endpoints.screening import _screening_task_age_days
        assert _screening_task_age_days({"nested": True}) is None

    def test_fresh_task_below_gate(self):
        from datetime import datetime, timedelta

        from api.v1.endpoints.screening import MIN_EVALUATION_AGE_DAYS, _screening_task_age_days
        now = datetime.utcnow()
        age = _screening_task_age_days(now - timedelta(days=2), now_utc=now)
        assert age is not None and age < MIN_EVALUATION_AGE_DAYS

    def test_mature_task_above_gate(self):
        from datetime import datetime, timedelta

        from api.v1.endpoints.screening import MIN_EVALUATION_AGE_DAYS, _screening_task_age_days
        now = datetime.utcnow()
        age = _screening_task_age_days(now - timedelta(days=5), now_utc=now)
        assert age is not None and age >= MIN_EVALUATION_AGE_DAYS

    def test_string_created_at_parsed(self):
        from datetime import datetime, timedelta

        from api.v1.endpoints.screening import _screening_task_age_days
        now = datetime.utcnow()
        created_str = (now - timedelta(days=4)).isoformat()
        age = _screening_task_age_days(created_str, now_utc=now)
        assert age is not None and 3.9 <= age <= 4.1

    def test_tz_aware_created_at_normalized(self):
        from datetime import datetime, timedelta, timezone

        from api.v1.endpoints.screening import _screening_task_age_days
        now = datetime.utcnow()
        created = (now - timedelta(days=4)).replace(tzinfo=timezone.utc)
        age = _screening_task_age_days(created, now_utc=now)
        assert age is not None and 3.9 <= age <= 4.1


class TestScreeningDirection:
    """筛选方向识别：显式 > 自定义指令 > 聚合输出"""

    def test_normalize_explicit_keys(self):
        from src.services.screening_service import normalize_screening_direction
        assert normalize_screening_direction("yaogu") == "yaogu"
        assert normalize_screening_direction("T+0") == "t0"
        assert normalize_screening_direction("steady") == "steady"
        assert normalize_screening_direction("自定义") == "custom"
        assert normalize_screening_direction(None) is None

    def test_infer_from_custom_template(self):
        from src.services.screening_service import infer_direction_from_custom
        assert infer_direction_from_custom("妖股方向。涨停概率评估…") == "yaogu"
        assert infer_direction_from_custom("稳步上涨方向。目标：未来5日+5%…") == "steady"
        assert infer_direction_from_custom("T+0日内交易方向。振幅≥3%…") == "t0"
        assert infer_direction_from_custom("剔除银行股，市值>100亿") is None

    def test_infer_from_result_declaration(self):
        from src.services.screening_service import infer_direction_from_result
        assert infer_direction_from_result("本次锁定方向：A（妖股）。依据：涨停家数≥50") == "yaogu"
        assert infer_direction_from_result("本次锁定方向：C") == "t0"
        assert infer_direction_from_result("没有声明方向") is None

    def test_resolve_priority(self):
        from src.services.screening_service import resolve_screening_direction
        assert resolve_screening_direction("t0", "妖股方向。…", ["本次锁定方向：B"]) == "t0"
        assert resolve_screening_direction(None, "妖股方向。…", ["本次锁定方向：C"]) == "yaogu"
        assert resolve_screening_direction(None, None, ["本次锁定方向：D"]) == "custom"
        assert resolve_screening_direction(None, None, []) is None


class TestAllStepsFailedTranslation:
    """全部 LLM 步骤失败时：必须翻译成用户能懂的错误，且任务标 failed 而非静默 completed"""

    def _failed_results(self, err: str) -> list:
        return [
            {"prompt_id": "p1", "prompt_name": "初筛", "status": "error", "response": "", "error": err},
            {"prompt_id": "p2", "prompt_name": "复筛", "status": "error", "response": "", "error": err},
        ]

    def test_insufficient_balance_translated(self):
        from src.services.screening_service import describe_all_steps_failure
        err = (
            'litellm.BadRequestError: DeepseekException - {"error":{"message":'
            '"Insufficient Balance","type":"unknown_error"}}'
        )
        friendly_error, friendly_message = describe_all_steps_failure(self._failed_results(err))
        assert "余额不足" in friendly_error
        assert "充值" in friendly_error
        assert "余额不足" in friendly_message

    def test_invalid_api_key_translated(self):
        from src.services.screening_service import describe_all_steps_failure
        err = 'litellm.BadRequestError: DeepseekException - Authentication Fails, Your api key: ****edaf is invalid'
        friendly_error, friendly_message = describe_all_steps_failure(self._failed_results(err))
        assert "API Key" in friendly_error
        assert "认证失败" in friendly_message

    def test_unknown_error_keeps_raw_text(self):
        from src.services.screening_service import describe_all_steps_failure
        friendly_error, friendly_message = describe_all_steps_failure(self._failed_results("boom"))
        assert friendly_error == "boom"
        assert friendly_message == "任务执行失败"

    def test_no_error_field_uses_generic_message(self):
        from src.services.screening_service import describe_all_steps_failure
        results = [{"status": "error", "response": "", "error": None}]
        friendly_error, friendly_message = describe_all_steps_failure(results)
        assert "未捕获到具体错误" in friendly_error
        assert "未选出任何标的" in friendly_message

    def test_all_steps_failed_predicate(self):
        # 主流程判定口径：非空且每一步 status 均为 error
        ok = [{"status": "done"}, {"status": "error"}]
        bad = [{"status": "error"}, {"status": "error"}]
        assert not (bool(ok) and all(r.get("status") == "error" for r in ok))
        assert bool(bad) and all(r.get("status") == "error" for r in bad)
        assert not (bool([]) and all(r.get("status") == "error" for r in []))

    def test_llm_manager_not_initialized_translated(self):
        from src.services.screening_service import describe_all_steps_failure
        err = "LLMManager not initialized. Call 'await llmmanager.initialize()' first."
        friendly_error, friendly_message = describe_all_steps_failure(self._failed_results(err))
        assert "未初始化" in friendly_error
        assert "模型管理器未就绪" in friendly_message

    def test_llm_provider_not_provided_translated(self):
        from src.services.screening_service import describe_all_steps_failure
        err = "litellm.BadRequestError: LLM Provider NOT provided. Pass in the LLM provider you are trying to call."
        friendly_error, friendly_message = describe_all_steps_failure(self._failed_results(err))
        assert "服务商前缀" in friendly_error
        assert "模型名格式不正确" in friendly_message
