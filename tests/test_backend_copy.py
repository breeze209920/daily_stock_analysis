# -*- coding: utf-8 -*-
"""后端通知 / 机器人回复文案解析器测试。"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from src.services.backend_copy import (
    BACKEND_COPY_DEFAULTS,
    backend_copy,
    backend_copy_group,
    build_backend_copy_catalog,
    reset_backend_copy_cache,
)


class _FakeStore:
    """Return a preset bundle, mimicking ``UITextStore.get_bundle``."""

    def __init__(self, bundle: Dict[str, Any]) -> None:
        self._bundle = bundle

    def get_bundle(self) -> Dict[str, Any]:
        return self._bundle


class _BrokenStore:
    """Simulate an unavailable override table."""

    def get_bundle(self) -> Dict[str, Any]:
        raise RuntimeError("database unavailable")


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_backend_copy_cache()
    yield
    reset_backend_copy_cache()


def _patch_store(monkeypatch: pytest.MonkeyPatch, bundle: Dict[str, Any]) -> None:
    monkeypatch.setattr(
        "src.services.ui_text_store.UITextStore",
        lambda *args, **kwargs: _FakeStore(bundle),
    )


def test_defaults_are_used_without_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    _patch_store(monkeypatch, {"version": 0, "entries": {"zh": {}, "en": {}}})

    assert backend_copy("backend.bot.help.title") == BACKEND_COPY_DEFAULTS["backend.bot.help.title"]
    assert backend_copy("backend.notify.channel.wechat") == "企业微信"
    assert backend_copy("backend.notify.marketClosed") == BACKEND_COPY_DEFAULTS["backend.notify.marketClosed"]


def test_override_priority_prefers_current_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "en")
    _patch_store(
        monkeypatch,
        {
            "version": 1,
            "entries": {
                "zh": {"backend.bot.help.title": "中文覆盖"},
                "en": {"backend.bot.help.title": "English override"},
            },
        },
    )

    assert backend_copy("backend.bot.help.title") == "English override"


def test_override_falls_back_to_chinese_when_language_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "ko")
    _patch_store(
        monkeypatch,
        {
            "version": 1,
            "entries": {"zh": {"backend.bot.help.title": "中文覆盖"}},
        },
    )

    assert backend_copy("backend.bot.help.title") == "中文覆盖"


def test_placeholders_are_filled_and_kept_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    _patch_store(monkeypatch, {"version": 0, "entries": {"zh": {}, "en": {}}})

    rendered = backend_copy("backend.bot.analyze.invalidCode", code="600519")
    assert "600519" in rendered
    assert "{code}" not in rendered

    partial = backend_copy("backend.bot.analyze.invalidCode")
    assert "{code}" in partial


def test_unknown_key_returns_the_key_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    _patch_store(monkeypatch, {"version": 0, "entries": {"zh": {}, "en": {}}})

    assert backend_copy("backend.not.defined.key") == "backend.not.defined.key"


def test_store_failure_falls_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    monkeypatch.setattr(
        "src.services.ui_text_store.UITextStore",
        lambda *args, **kwargs: _BrokenStore(),
    )

    expected = BACKEND_COPY_DEFAULTS["backend.bot.market.running"]
    assert backend_copy("backend.bot.market.running") == expected


def test_reset_cache_rereads_new_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    state: Dict[str, Any] = {
        "bundle": {"version": 1, "entries": {"zh": {"backend.bot.help.title": "第一版"}}}
    }
    monkeypatch.setattr(
        "src.services.ui_text_store.UITextStore",
        lambda *args, **kwargs: _FakeStore(state["bundle"]),
    )

    assert backend_copy("backend.bot.help.title") == "第一版"

    state["bundle"] = {"version": 2, "entries": {"zh": {"backend.bot.help.title": "第二版"}}}
    reset_backend_copy_cache()
    assert backend_copy("backend.bot.help.title") == "第二版"


def test_catalog_groups_and_override_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REPORT_LANGUAGE", "zh")
    _patch_store(monkeypatch, {"version": 0, "entries": {"zh": {}, "en": {}}})

    items = build_backend_copy_catalog({"zh": {"backend.bot.help.title": "覆盖值"}})
    keys = [item["key"] for item in items]

    assert keys == sorted(BACKEND_COPY_DEFAULTS)
    assert {item["group"] for item in items} == {"notify", "bot"}
    assert all(item["default_text"] == BACKEND_COPY_DEFAULTS[item["key"]] for item in items)

    sample = next(item for item in items if item["key"] == "backend.bot.help.title")
    assert sample["override"] == {"zh": "覆盖值", "en": ""}


def test_group_derivation() -> None:
    assert backend_copy_group("backend.notify.channel.wechat") == "notify"
    assert backend_copy_group("backend.bot.help.title") == "bot"
    assert backend_copy_group("settings.pageTitle") == "other"
