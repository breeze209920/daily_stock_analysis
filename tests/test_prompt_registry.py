# -*- coding: utf-8 -*-
"""Prompt / 报告模板注册表、覆盖值、版本历史与报告渲染接入测试。"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Iterator
from unittest.mock import MagicMock, patch

import pytest

try:
    import litellm  # noqa: F401
except ModuleNotFoundError:
    sys.modules["litellm"] = MagicMock()

from src.agent.chat_context import SUMMARY_SYSTEM_PROMPT
from src.analyzer import AnalysisResult
from src.config import Config
from src.services import prompt_registry
from src.services.prompt_registry import (
    PROMPT_DEFINITIONS,
    PromptValidationError,
    evaluate_freshness,
    get_catalog,
    get_override_content,
    list_versions,
    preview,
    reset_override,
    resolve_prompt,
    restore_version,
    save_override,
    validate_content,
)
from src.storage import DatabaseManager, PromptOverride


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def db_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DatabaseManager]:
    database_path = tmp_path / "prompts.db"
    monkeypatch.setenv("DATABASE_PATH", str(database_path))
    Config.reset_instance()
    DatabaseManager.reset_instance()
    prompt_registry.reset_prompt_cache()
    manager = DatabaseManager(db_url=f"sqlite:///{database_path.as_posix()}")
    yield manager
    prompt_registry.reset_prompt_cache()
    DatabaseManager.reset_instance()


def _definition(prompt_id: str):
    return PROMPT_DEFINITIONS[prompt_id]


def test_defaults_come_from_code_and_template_files(db_manager: DatabaseManager) -> None:
    assert resolve_prompt("prompt.chat.summary") == SUMMARY_SYSTEM_PROMPT

    markdown = resolve_prompt("template.report.markdown")
    assert markdown == (PROJECT_ROOT / "templates" / "report_markdown.j2").read_text(encoding="utf-8")
    assert (PROJECT_ROOT / "templates" / "report_brief.j2").read_text(encoding="utf-8") == resolve_prompt(
        "template.report.brief"
    )


def test_unknown_id_raises_key_error_and_does_not_hit_db(db_manager: DatabaseManager) -> None:
    with pytest.raises(KeyError):
        resolve_prompt("prompt.unknown")


def test_override_takes_effect_immediately(db_manager: DatabaseManager) -> None:
    save_override("prompt.chat.summary", "自定义会话摘要提示词", operator="tester")

    assert resolve_prompt("prompt.chat.summary") == "自定义会话摘要提示词"

    items = {item["id"]: item for item in get_catalog()}
    assert items["prompt.chat.summary"]["override_content"] == "自定义会话摘要提示词"
    assert items["prompt.chat.summary"]["updated_by"] == "tester"
    assert items["prompt.chat.summary"]["default_content"] == SUMMARY_SYSTEM_PROMPT


def test_override_hot_updates_within_five_seconds(
    db_manager: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    save_override("prompt.chat.summary", "第一版")
    monkeypatch.setattr(prompt_registry.time, "monotonic", lambda: 100.0)
    assert resolve_prompt("prompt.chat.summary") == "第一版"

    # 模拟另一个进程 / 后台写入，绕过 save_override 的缓存失效。
    with db_manager.session_scope() as session:
        row = session.query(PromptOverride).filter_by(prompt_id="prompt.chat.summary").one()
        row.content = "第二版"

    assert resolve_prompt("prompt.chat.summary") == "第一版"

    monkeypatch.setattr(prompt_registry.time, "monotonic", lambda: 106.0)
    assert resolve_prompt("prompt.chat.summary") == "第二版"


def test_empty_content_resets_to_default(db_manager: DatabaseManager) -> None:
    save_override("prompt.chat.summary", "临时覆盖")
    payload = save_override("prompt.chat.summary", "", operator="tester")

    assert resolve_prompt("prompt.chat.summary") == SUMMARY_SYSTEM_PROMPT
    versions = list_versions("prompt.chat.summary")
    assert versions[0]["action"] == "reset"
    assert versions[0]["changed"] is False
    assert payload["version"] == versions[0]["id"]


def test_template_syntax_error_is_rejected(db_manager: DatabaseManager) -> None:
    content = "{% for item in results %}未闭合"
    ok, errors, _warnings = validate_content(_definition("template.report.brief"), content)
    assert ok is False
    assert any("Jinja2" in error for error in errors)

    with pytest.raises(PromptValidationError):
        save_override("template.report.brief", content)
    assert _definition("template.report.brief") is not None
    assert resolve_prompt("template.report.brief") != content


def test_missing_template_variable_is_rejected(db_manager: DatabaseManager) -> None:
    content = "# {{ report_date }}\n"
    ok, errors, _warnings = validate_content(_definition("template.report.brief"), content)
    assert ok is False
    assert any("labels" in error for error in errors)


def test_agent_prompt_requires_paired_braces(db_manager: DatabaseManager) -> None:
    content = "{market_role} {market_guidelines} {default_skill_policy_section} {skills_section} {language_section} {\"raw\": 1}"
    ok, errors, _warnings = validate_content(_definition("prompt.agent.system"), content)
    assert ok is False
    assert any("格式化失败" in error for error in errors)


def test_preview_returns_errors_without_raising(db_manager: DatabaseManager) -> None:
    bad = preview("template.report.wechat", "{% if %}")
    assert bad["rendered"] == ""
    assert bad["errors"]

    good = preview("template.report.brief", resolve_prompt("template.report.brief"))
    assert good["errors"] == []
    assert good["rendered"].startswith("#")


def test_versions_and_restore(db_manager: DatabaseManager) -> None:
    first = save_override("prompt.chat.summary", "版本一", operator="tester")
    second = save_override("prompt.chat.summary", "版本二", operator="tester")
    assert second["version"] > first["version"]

    versions = list_versions("prompt.chat.summary")
    assert [item["id"] for item in versions[:2]] == [second["version"], first["version"]]
    assert versions[0]["changed"] is True

    restored = restore_version("prompt.chat.summary", first["version"], operator="tester")
    assert restored["version"] > second["version"]
    assert resolve_prompt("prompt.chat.summary") == "版本一"

    reset_payload = reset_override("prompt.chat.summary", operator="tester")
    restore_version("prompt.chat.summary", reset_payload["version"], operator="tester")
    assert resolve_prompt("prompt.chat.summary") == SUMMARY_SYSTEM_PROMPT


def test_versions_retention_keeps_latest_per_prompt(
    db_manager: DatabaseManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(prompt_registry, "MAX_VERSIONS_PER_PROMPT", 3)
    for index in range(5):
        save_override("prompt.chat.summary", f"版本{index}")

    versions = list_versions("prompt.chat.summary")
    assert len(versions) == 3
    assert [item["id"] for item in versions] == [5, 4, 3]


def test_catalog_lists_all_definitions_with_defaults(db_manager: DatabaseManager) -> None:
    items = get_catalog()

    assert [item["id"] for item in items] == list(PROMPT_DEFINITIONS.keys())
    assert len(items) == 8
    assert {item["kind"] for item in items} == {"prompt", "template"}
    for item in items:
        assert item["default_content"]
        assert item["override_content"] is None
        assert "snapshot" not in item


# ----------------------------------------------------------------------------
# prompt.market.phase 时效性校验
# ----------------------------------------------------------------------------
def _day(offset: int = 0) -> str:
    return (date.today() + timedelta(days=offset)).isoformat()


def test_catalog_exposes_freshness_policy_only_for_market_phase(db_manager: DatabaseManager) -> None:
    items = {item["id"]: item for item in get_catalog()}

    market = items["prompt.market.phase"]["freshness"]
    assert market["policy"] is True
    assert market["max_age_days"] == 7
    assert market["time_bound"] is False
    assert market["is_stale"] is False

    for prompt_id, item in items.items():
        if prompt_id != "prompt.market.phase":
            assert item["freshness"]["policy"] is False


def test_market_phase_date_bound_content_warns_expiry(db_manager: DatabaseManager) -> None:
    content = f"## 市场阶段上下文\n- 最新可复用完整日线日期：{_day(0)}\n"

    ok, errors, warnings = validate_content(_definition("prompt.market.phase"), content)

    assert ok is True
    assert errors == []
    assert any("最多保留 7 天" in warning for warning in warnings)
    assert any("具体日期" in warning for warning in warnings)

    freshness = evaluate_freshness("prompt.market.phase", content)
    assert freshness["time_bound"] is True
    assert freshness["latest_date"] == _day(0)
    assert freshness["expires_at"] == _day(7)
    assert freshness["is_stale"] is False


@pytest.mark.parametrize(
    ("rendered", "expected"),
    [
        ("2026-10-29", "2026-10-29"),
        ("2026/10/29", "2026-10-29"),
        ("2026/1/5", "2026-01-05"),
        ("2026.10.29", "2026-10-29"),
        ("2026.1.5", "2026-01-05"),
        ("2026年10月29日", "2026-10-29"),
        ("2026年10月29号", "2026-10-29"),
        ("20261029", "2026-10-29"),
        ("2026.10", "2026-10-31"),
        ("2026.1", "2026-01-31"),
    ],
)
def test_market_phase_recognizes_year_first_date_formats(rendered: str, expected: str) -> None:
    freshness = evaluate_freshness("prompt.market.phase", f"## 市场阶段上下文\n- 数据日期：{rendered}\n")

    assert freshness["time_bound"] is True
    assert freshness["latest_date"] == expected


def test_market_phase_month_token_is_not_split_from_full_date() -> None:
    from src.services.prompt_registry import extract_date_tokens

    assert extract_date_tokens("2026.10.29") == ["2026.10.29"]
    assert extract_date_tokens("数据月份 2026.10") == ["2026.10"]
    # 非法月份 / 与其它数字粘连的写法不识别，避免把价格、版本号当日期。
    assert extract_date_tokens("版本 2026.13") == []
    assert extract_date_tokens("编号 12026.10") == []


def test_market_phase_ignores_non_date_eight_digit_numbers() -> None:
    content = (
        "## 市场阶段上下文\n"
        "- 成交额：14159265\n"
        "- 持仓编号：20261332\n"
        "- 累计值：120261029\n"
    )

    freshness = evaluate_freshness("prompt.market.phase", content)

    assert freshness["time_bound"] is False
    assert freshness["is_stale"] is False


def test_market_phase_flags_ambiguous_day_first_dates_without_expiry(db_manager: DatabaseManager) -> None:
    content = "## 市场阶段上下文\n- 数据日期：29/10/2026\n"

    freshness = evaluate_freshness("prompt.market.phase", content)
    assert freshness["time_bound"] is True
    assert freshness["latest_date"] is None
    assert freshness["is_stale"] is False

    ok, errors, warnings = validate_content(_definition("prompt.market.phase"), content)
    assert ok is True
    assert errors == []
    assert any("无法判断时效" in warning for warning in warnings)


def test_market_phase_stale_dates_are_rejected(db_manager: DatabaseManager) -> None:
    stale = _day(-30)
    content = f"## 市场阶段上下文\n- 最新可复用完整日线日期：{stale}\n"

    ok, errors, warnings = validate_content(_definition("prompt.market.phase"), content)

    assert ok is False
    assert any("已超过 7 天" in error for error in errors)
    # 过期错误已覆盖时效说明，不再重复追加「最多保留」warning
    assert not any("最多保留" in warning for warning in warnings)

    with pytest.raises(PromptValidationError):
        save_override("prompt.market.phase", content)
    assert get_override_content("prompt.market.phase") is None


def test_market_phase_date_free_content_stays_valid(db_manager: DatabaseManager) -> None:
    content = "## 市场阶段上下文\n- 阶段约束：聚焦盘中状态，不描述已发生的今日走势。\n"

    ok, errors, warnings = validate_content(_definition("prompt.market.phase"), content)
    assert ok is True
    assert errors == []
    assert not any("日期" in warning for warning in warnings)

    save_override("prompt.market.phase", content)
    assert get_override_content("prompt.market.phase") == content
    assert evaluate_freshness("prompt.market.phase", content)["is_stale"] is False


def test_market_phase_stale_override_falls_back_to_dynamic_default(db_manager: DatabaseManager) -> None:
    from src.market_phase_prompt import format_market_phase_prompt_section

    stale = _day(-30)
    # 直接写库绕过保存校验，模拟历史遗留的过期覆盖值。
    with db_manager.session_scope() as session:
        session.add(
            PromptOverride(
                prompt_id="prompt.market.phase",
                content=f"## 市场阶段上下文\n- 最新可复用完整日线日期：{stale}\n",
                content_hash="stale",
                updated_at="2026-01-01T00:00:00",
                updated_by="tester",
            )
        )
    prompt_registry.reset_prompt_cache()

    assert get_override_content("prompt.market.phase") is None

    section = format_market_phase_prompt_section(
        {"phase": "intraday", "market": "A股", "effective_daily_bar_date": _day(0)},
        report_language="zh",
    )
    assert "盘中" in section
    assert stale not in section


def test_other_prompts_ignore_freshness_policy(db_manager: DatabaseManager) -> None:
    content = f"自定义会话摘要提示词 {_day(-30)}"

    ok, errors, warnings = validate_content(_definition("prompt.chat.summary"), content)

    assert ok is True
    assert errors == []
    assert not any("日期" in warning for warning in warnings)
    assert evaluate_freshness("prompt.chat.summary", content) == {"policy": False}


def _make_result() -> AnalysisResult:
    return AnalysisResult(
        code="600519",
        name="贵州茅台",
        trend_prediction="看多",
        sentiment_score=72,
        operation_advice="持有",
        analysis_summary="稳健",
        decision_type="hold",
        dashboard={"core_conclusion": {"one_sentence": "持有观望"}},
        report_language="zh",
    )


def _renderer_config() -> MagicMock:
    config = MagicMock()
    config.report_templates_dir = "templates"
    config.report_language = "zh"
    config.report_show_llm_model = False
    return config


def test_report_renderer_prefers_override_then_falls_back(db_manager: DatabaseManager) -> None:
    from src.services.report_renderer import render

    custom = (
        "# CUSTOM {{ report_date }}\n"
        "{{ results|length }}{{ enriched }}{{ labels }}{{ summary_only }}"
        "{{ buy_count }}{{ sell_count }}{{ hold_count }}\n"
    )
    save_override("template.report.brief", custom)

    with patch("src.services.report_renderer.get_config", return_value=_renderer_config()):
        rendered = render("brief", [_make_result()])
        assert rendered is not None
        assert "CUSTOM" in rendered

        # 直接写入一条运行期才会失败的模板（语法合法，渲染抛异常），必须回退默认文件。
        with db_manager.session_scope() as session:
            row = session.query(PromptOverride).filter_by(prompt_id="template.report.brief").one()
            row.content = "{{ 1 / 0 }}\n# CUSTOM {{ report_date }}"
        prompt_registry.reset_prompt_cache()

        fallback = render("brief", [_make_result()])

    assert fallback is not None
    assert "CUSTOM" not in fallback
    assert "决策简报" in fallback
