# -*- coding: utf-8 -*-
"""Regression coverage for optional Jinja prompt variables."""

import asyncio

from src.agent_core.managers.prompt_manager import PromptManager


def test_supervisor_prompt_renders_without_optional_factor_config() -> None:
    manager = PromptManager()
    asyncio.run(manager.initialize())

    system_prompt = manager.get_system_prompt(
        "stock_analysis/supervisor",
        is_refinement=False,
        round_id=1,
    )
    user_prompt = manager.get_prompt(
        "stock_analysis/supervisor",
        ts_code="600519.SH",
        stock_name="贵州茅台",
        fundamental="基本面结论",
        technical="技术面结论",
        sentiment="舆情结论",
        is_refinement=False,
        round_id=1,
        reasoning_steps=[],
        previous_issues=[],
        mcp_evidence=None,
        current_time="2026-09-21 01:10",
    )

    assert "量化因子与权重参数" not in system_prompt
    assert "因子配置权重" not in user_prompt
