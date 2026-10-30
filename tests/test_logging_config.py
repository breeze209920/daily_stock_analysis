# -*- coding: utf-8 -*-
"""Regression tests for application logging configuration."""

import logging
import os
import time

import pytest

from src.logging_config import DEFAULT_QUIET_LOGGERS, LITELLM_LOGGERS, setup_logging


@pytest.fixture(autouse=True)
def _debug_file_on(monkeypatch):
    """本文件的用例都在验证调试日志的过滤规则，需要调试日志文件真正落盘。

    2026-10-30 起调试日志默认不写（VER-4，线上一天约 80MB），这里显式打开；
    「默认关闭 / 按需开启」的行为由 ``test_debug_file_*`` 用例单独覆盖。
    """
    monkeypatch.setenv("LOG_DEBUG_FILE_ENABLED", "1")
    monkeypatch.delenv("LOG_RETENTION_DAYS", raising=False)


@pytest.fixture(autouse=True)
def restore_logging_state():
    root_logger = logging.getLogger()
    original_root_level = root_logger.level
    original_handlers = list(root_logger.handlers)
    original_litellm_levels = {
        logger_name: logging.getLogger(logger_name).level
        for logger_name in LITELLM_LOGGERS
    }
    original_noisy_levels = {
        logger_name: logging.getLogger(logger_name).level
        for logger_name in DEFAULT_QUIET_LOGGERS
    }

    yield

    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        if handler not in original_handlers:
            handler.close()
    for handler in original_handlers:
        root_logger.addHandler(handler)
    root_logger.setLevel(original_root_level)

    for logger_name, level in original_litellm_levels.items():
        logging.getLogger(logger_name).setLevel(level)

    for logger_name, level in original_noisy_levels.items():
        logging.getLogger(logger_name).setLevel(level)


def test_third_party_debug_noise_is_pinned_to_warning(tmp_path):
    """第三方库的 DEBUG 记录要在产生前就被挡掉（线上热点栈里就有 pymongo DEBUG → Loki）。"""
    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=True)

    for logger_name in DEFAULT_QUIET_LOGGERS:
        assert logging.getLogger(logger_name).level == logging.WARNING, logger_name
    # 自家 logger 不受影响：debug/INFO 仍按根 logger（DEBUG）放行
    assert logging.getLogger("src.services.kline_service").isEnabledFor(logging.DEBUG)


def _read_debug_log(log_dir) -> str:
    for handler in logging.getLogger().handlers:
        handler.flush()
    debug_log = next(log_dir.glob("stock_analysis_debug_*.log"))
    return debug_log.read_text(encoding="utf-8")


def test_log_format_includes_logger_name(tmp_path, monkeypatch):
    monkeypatch.delenv("LITELLM_LOG_LEVEL", raising=False)

    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    logging.getLogger("src.sample").info("logger context smoke")

    debug_log_text = _read_debug_log(tmp_path)
    assert " | src.sample | " in debug_log_text
    assert "logger context smoke" in debug_log_text


@pytest.mark.parametrize("env_value", [None, "", "  "])
def test_litellm_debug_is_quiet_by_default_and_empty_env(tmp_path, monkeypatch, env_value):
    if env_value is None:
        monkeypatch.delenv("LITELLM_LOG_LEVEL", raising=False)
    else:
        monkeypatch.setenv("LITELLM_LOG_LEVEL", env_value)

    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    for logger_name in LITELLM_LOGGERS:
        logging.getLogger(logger_name).debug("%s token debug should be filtered", logger_name)
    logging.getLogger("LiteLLM").warning("litellm warning should remain")
    logging.getLogger("src.sample").debug("project debug should remain")

    debug_log_text = _read_debug_log(tmp_path)

    for logger_name in LITELLM_LOGGERS:
        assert f"{logger_name} token debug should be filtered" not in debug_log_text
    assert "litellm warning should remain" in debug_log_text
    assert "project debug should remain" in debug_log_text


def test_litellm_log_level_debug_restores_litellm_debug(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_LOG_LEVEL", "DEBUG")

    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    for logger_name in LITELLM_LOGGERS:
        logging.getLogger(logger_name).debug("%s debug should remain", logger_name)

    debug_log_text = _read_debug_log(tmp_path)

    for logger_name in LITELLM_LOGGERS:
        assert f"{logger_name} debug should remain" in debug_log_text


def test_httpcore_network_library_debug_is_quiet(tmp_path, monkeypatch):
    monkeypatch.delenv("LITELLM_LOG_LEVEL", raising=False)

    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    logging.getLogger("httpcore.http11").debug("httpcore debug should be filtered")
    logging.getLogger("httpcore.connection").debug("httpcore conn debug should be filtered")
    logging.getLogger("src.sample").debug("project debug should remain")

    debug_log_text = _read_debug_log(tmp_path)

    assert "httpcore debug should be filtered" not in debug_log_text
    assert "httpcore conn debug should be filtered" not in debug_log_text
    assert "project debug should remain" in debug_log_text


def test_invalid_litellm_log_level_falls_back_to_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_LOG_LEVEL", "verbose")

    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    logging.getLogger("LiteLLM").debug("invalid level debug should be filtered")
    logging.getLogger("LiteLLM").warning("invalid level warning should remain")

    debug_log_text = _read_debug_log(tmp_path)

    assert "invalid level debug should be filtered" not in debug_log_text
    assert "invalid level warning should remain" in debug_log_text
    assert "LITELLM_LOG_LEVEL" in debug_log_text
    assert "已回退为 WARNING" in debug_log_text


# ── 日志留存（2026-10-30 VER-4）──────────────────────────────────────────────────
def test_debug_file_is_off_by_default(tmp_path, monkeypatch):
    """不配置也不带 --debug 时不再写调试日志（线上一天 ~80MB 是堆叠主因）。"""
    monkeypatch.delenv("LOG_DEBUG_FILE_ENABLED", raising=False)
    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=False)

    logging.getLogger("src.sample").debug("debug 默认不落盘")
    for handler in logging.getLogger().handlers:
        handler.flush()

    assert not list(tmp_path.glob("stock_analysis_debug_*.log"))
    # 常规日志不受影响
    assert list(tmp_path.glob("stock_analysis_2*.log"))


def test_debug_flag_forces_debug_file(tmp_path, monkeypatch):
    """``debug=True``（CLI ``--debug``）仍要能拿到调试日志。"""
    monkeypatch.delenv("LOG_DEBUG_FILE_ENABLED", raising=False)
    setup_logging(log_prefix="stock_analysis", log_dir=str(tmp_path), debug=True)
    assert list(tmp_path.glob("stock_analysis_debug_*.log"))


def test_old_dated_logs_are_pruned_by_retention_days(tmp_path, monkeypatch):
    """超过 LOG_RETENTION_DAYS 的按日期日志（含 .log.1 轮转备份）会被清理。"""
    monkeypatch.setenv("LOG_RETENTION_DAYS", "7")
    old = time.time() - 10 * 86400

    stale = tmp_path / "api_server_20261001.log"
    stale_rotated = tmp_path / "api_server_20261001.log.2"
    stale_renamed = tmp_path / "api_server_20261001.log-20261002"
    fresh = tmp_path / "api_server_20261029.log"
    unrelated = tmp_path / "longbridge_sdk.log"
    for path in (stale, stale_rotated, stale_renamed, unrelated):
        path.write_text("x", encoding="utf-8")
        os.utime(path, (old, old))
    fresh.write_text("x", encoding="utf-8")

    setup_logging(log_prefix="api_server", log_dir=str(tmp_path), debug=False)

    assert not stale.exists()
    assert not stale_rotated.exists()
    assert not stale_renamed.exists()
    # 窗口内的文件、以及名字不带日期的日志都不动
    assert fresh.exists()
    assert unrelated.exists()


def test_retention_can_be_disabled(tmp_path, monkeypatch):
    """``LOG_RETENTION_DAYS=0`` 关闭自动清理。"""
    monkeypatch.setenv("LOG_RETENTION_DAYS", "0")
    old = time.time() - 10 * 86400
    stale = tmp_path / "api_server_20261001.log"
    stale.write_text("x", encoding="utf-8")
    os.utime(stale, (old, old))

    setup_logging(log_prefix="api_server", log_dir=str(tmp_path), debug=False)
    assert stale.exists()
