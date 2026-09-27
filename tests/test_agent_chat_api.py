# -*- coding: utf-8 -*-
"""Agent chat history API regressions."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from api.app import create_app
from src.config import Config
from src.storage import DatabaseManager


def teardown_function() -> None:
    DatabaseManager.reset_instance()
    Config.reset_instance()


def test_chat_session_messages_api_does_not_expose_provider_trace(tmp_path: Path) -> None:
    DatabaseManager.reset_instance()
    Config.reset_instance()
    db = DatabaseManager(db_url=f"sqlite:///{tmp_path / 'trace.db'}")
    session_id = "api-trace-hidden"
    user_id = db.save_conversation_message(session_id, "user", "visible question")
    assistant_id = db.save_conversation_message(session_id, "assistant", "visible answer")
    db.save_agent_provider_turn(
        session_id=session_id,
        run_id="run-hidden",
        provider="deepseek",
        model="deepseek/deepseek-chat",
        anchor_user_message_id=user_id,
        anchor_assistant_message_id=assistant_id,
        messages=[
            {
                "role": "assistant",
                "content": "checking",
                "reasoning_content": "SECRET_REASONING",
                "tool_calls": [{"id": "call_1", "name": "echo", "arguments": {}}],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "SECRET_TOOL_RESULT"},
        ],
        contains_reasoning=True,
        contains_tool_calls=True,
        contains_thinking_blocks=False,
        must_roundtrip=True,
        estimated_tokens=10,
    )

    with patch("api.middlewares.auth.is_auth_enabled", return_value=False):
        with patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
            client = TestClient(create_app(static_dir=tmp_path / "static"))
            response = client.get(f"/api/v1/agent/chat/sessions/{session_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["session_id"] == session_id
    assert [(msg["role"], msg["content"]) for msg in payload["messages"]] == [
        ("user", "visible question"),
        ("assistant", "visible answer"),
    ]
    assert "SECRET_REASONING" not in response.text
    assert "SECRET_TOOL_RESULT" not in response.text
    assert "tool_calls" not in response.text


def test_agent_chat_forwards_stock_context_to_executor(tmp_path: Path) -> None:
    executor = MagicMock()
    executor.chat.return_value = SimpleNamespace(
        success=True,
        content="ok",
        error=None,
    )
    config = SimpleNamespace(is_agent_available=lambda: True)

    with patch("api.middlewares.auth.is_auth_enabled", return_value=False):
        with patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
            with patch("api.v1.endpoints.agent.get_config", return_value=config):
                with patch("api.v1.endpoints.agent._build_executor", return_value=executor):
                    client = TestClient(create_app(static_dir=tmp_path / "static"))
                    response = client.post(
                        "/api/v1/agent/chat",
                        json={
                            "message": "如果不考虑 TTM 呢",
                            "session_id": "s1",
                            "context": {
                                "stock_code": "600519",
                                "stock_name": "匿名标的",
                            },
                        },
                    )

    assert response.status_code == 200
    kwargs = executor.chat.call_args.kwargs
    assert kwargs["message"] == "如果不考虑 TTM 呢"
    assert kwargs["session_id"] == "s1"
    assert kwargs["context"]["stock_code"] == "600519"
    assert kwargs["context"]["stock_name"] == "匿名标的"


def test_agent_chat_stream_forwards_stock_context_to_executor(tmp_path: Path) -> None:
    executor = MagicMock()
    executor.chat.return_value = SimpleNamespace(
        success=True,
        content="ok",
        error=None,
        total_steps=1,
    )
    config = SimpleNamespace(is_agent_available=lambda: True)

    with patch("api.middlewares.auth.is_auth_enabled", return_value=False):
        with patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
            with patch("api.v1.endpoints.agent.get_config", return_value=config):
                with patch("api.v1.endpoints.agent._build_executor", return_value=executor):
                    client = TestClient(create_app(static_dir=tmp_path / "static"))
                    response = client.post(
                        "/api/v1/agent/chat/stream",
                        json={
                            "message": "如果不考虑 TTM 呢",
                            "session_id": "s1",
                            "context": {
                                "stock_code": "600519",
                                "stock_name": "匿名标的",
                            },
                        },
                    )

    assert response.status_code == 200
    assert '"type": "done"' in response.text
    kwargs = executor.chat.call_args.kwargs
    assert kwargs["message"] == "如果不考虑 TTM 呢"
    assert kwargs["session_id"] == "s1"
    assert kwargs["context"]["stock_code"] == "600519"
    assert kwargs["context"]["stock_name"] == "匿名标的"


def test_market_workflow_stream_awaits_async_progress_callback(tmp_path: Path) -> None:
    class FakeStockAnalysisGraph:
        async def initialize(self) -> None:
            return None

        async def analyze_market(self, task_id, progress_callback=None):
            assert task_id
            await progress_callback(30, "采集市场数据...")
            return {"summary": "# 大盘深度复盘\n市场数据已更新。"}

    config = SimpleNamespace(is_agent_available=lambda: True)

    with patch("api.middlewares.auth.is_auth_enabled", return_value=False):
        with patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
            with patch("api.v1.endpoints.agent.get_config", return_value=config):
                with patch(
                    "src.nodes.inference.graph.stock_analysis.StockAnalysisGraph",
                    FakeStockAnalysisGraph,
                ):
                    client = TestClient(create_app(static_dir=tmp_path / "static"))
                    response = client.post(
                        "/api/v1/agent/workflows/stream",
                        json={"workflow_name": "market_review", "parameters": {}},
                    )

    assert response.status_code == 200
    assert "Starting workflow market_review..." in response.text
    assert "采集市场数据..." in response.text
    assert '"type": "done"' in response.text
    assert "# 大盘深度复盘" in response.text
    assert "object NoneType can't be used in 'await' expression" not in response.text


def test_stock_workflow_accepts_stock_code_and_returns_summary(tmp_path: Path) -> None:
    class FakeStockAnalysisGraph:
        async def initialize(self) -> None:
            return None

        async def analyze_stock(self, ts_code, task_id, progress_callback=None):
            assert ts_code == "600519.SH"
            assert task_id
            await progress_callback(30, "多维度分析中...")
            return {"summary": "# 个股深潜报告\n综合研判完成。"}

    config = SimpleNamespace(is_agent_available=lambda: True)

    with patch("api.middlewares.auth.is_auth_enabled", return_value=False):
        with patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
            with patch("api.v1.endpoints.agent.get_config", return_value=config):
                with patch(
                    "src.nodes.inference.graph.stock_analysis.StockAnalysisGraph",
                    FakeStockAnalysisGraph,
                ):
                    client = TestClient(create_app(static_dir=tmp_path / "static"))
                    response = client.post(
                        "/api/v1/agent/workflows/stream",
                        json={
                            "workflow_name": "stock_deep_dive",
                            "parameters": {"stock_code": "600519.SH"},
                        },
                    )

    assert response.status_code == 200
    assert "多维度分析中..." in response.text
    assert '"type": "done"' in response.text
    assert "# 个股深潜报告" in response.text
