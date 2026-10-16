# -*- coding: utf-8 -*-
"""Regression tests for application logging configuration."""

import logging

import pytest

from src.logging_config import DEFAULT_QUIET_LOGGERS, LITELLM_LOGGERS, setup_logging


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
