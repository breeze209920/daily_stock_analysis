# -*- coding: utf-8 -*-
"""Tests for shared API error helpers."""

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api.middlewares.error_handler import add_error_handlers
from api.v1.errors import api_error, error_body, error_json_response


def test_error_body_omits_empty_detail() -> None:
    assert error_body("validation_error", "bad input") == {
        "error": "validation_error",
        "message": "bad input",
    }


def test_api_error_uses_standard_detail_shape() -> None:
    exc = api_error(404, "not_found", "missing", detail={"id": 1})

    assert isinstance(exc, HTTPException)
    assert exc.status_code == 404
    assert exc.detail == {
        "error": "not_found",
        "message": "missing",
        "detail": {"id": 1},
    }


def test_error_json_response_uses_standard_content() -> None:
    response = error_json_response(409, "conflict", "already exists")

    assert response.status_code == 409
    assert response.body == b'{"error":"conflict","message":"already exists"}'


def test_billing_remap_does_not_match_rebalance() -> None:
    """含 rebalance 的普通业务错误不能被误判为计费异常（402）。

    ``rebalance`` 含子串 "balance"，而调仓频率等参数校验消息里必然出现
    ``rebalance_freq``；若沿用子串匹配，这类 400 会被错误升级为
    402 Payment Required。
    """
    app = FastAPI()
    add_error_handlers(app)

    @app.get("/plain")
    async def plain() -> None:
        raise api_error(400, "invalid_experiment", "参数列表含 rebalance_freq，但并非计费问题")

    @app.get("/billing")
    async def billing() -> None:
        raise api_error(400, "quota_exceeded", "insufficient balance")

    @app.get("/billing-standalone")
    async def billing_standalone() -> None:
        raise api_error(400, "account_error", "balance is not enough")

    client = TestClient(app)
    assert client.get("/plain").status_code == 400
    assert client.get("/billing").status_code == 402
    assert client.get("/billing-standalone").status_code == 402


def test_billing_regex_does_not_misclassify_imbalance():
    """C-07：金融术语 imbalance / rebalance 不得被误映射为 402 Payment Required。"""
    from api.middlewares.error_handler import _BILLING_KEYWORDS_PATTERN

    for text in ("order_book_imbalance 过大", "rebalance_freq 参数无效"):
        assert _BILLING_KEYWORDS_PATTERN.search(text.lower()) is None
    for text in ("insufficient balance", "quota exceeded", "billing failed"):
        assert _BILLING_KEYWORDS_PATTERN.search(text.lower()) is not None


def test_bad_request_timeout_message_stays_400() -> None:
    """C-07：400 参数校验消息含 timeout 时不得被误映射为 502。"""
    app = FastAPI()
    add_error_handlers(app)

    @app.get("/bad-timeout")
    async def bad_timeout() -> None:
        raise HTTPException(status_code=400, detail="timeout 参数必须在 1-60 之间")

    @app.get("/upstream-timeout")
    async def upstream_timeout() -> None:
        raise HTTPException(status_code=500, detail="upstream timeout")

    @app.get("/upstream-424")
    async def upstream_424() -> None:
        raise HTTPException(status_code=424, detail="proxy unavailable")

    client = TestClient(app)
    assert client.get("/bad-timeout").status_code == 400
    assert client.get("/upstream-timeout").status_code == 502
    assert client.get("/upstream-424").status_code == 502
