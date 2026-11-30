from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.v1.endpoints import internal_stock_members
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import PlatformLoginAttempt
from src.stock_platform.sessions import PlatformSessionService
from src.stock_platform.users import PlatformUserService

BRIDGE_TOKEN = "test-stock-member-bridge-token"


@pytest.fixture()
def stock_member_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    database_path = tmp_path / "stock_members.db"
    monkeypatch.setenv(
        "STOCK_PLATFORM_DATABASE_URL",
        f"sqlite:///{database_path.as_posix()}",
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_SESSION_SECRET",
        "test-session-secret-0123456789abcdef",
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_CREDENTIAL_KEY",
        "test-credential-secret-0123456789abcdef",
    )
    monkeypatch.setenv(
        internal_stock_members.BRIDGE_TOKEN_ENV,
        BRIDGE_TOKEN,
    )
    StockPlatformDatabase.reset_instance()

    app = FastAPI()
    app.include_router(internal_stock_members.router, prefix="/api/v1/internal")
    with TestClient(app) as client:
        yield client

    StockPlatformDatabase.reset_instance()


def test_stock_member_bridge_requires_token(
    stock_member_client: TestClient,
) -> None:
    response = stock_member_client.get("/api/v1/internal/platform/users")
    assert response.status_code == 401


def test_stock_member_bridge_lists_and_resets_registered_users(
    stock_member_client: TestClient,
) -> None:
    users = PlatformUserService()
    admin = users.bootstrap(username="stockadmin", password="password123")
    member = users.create_user(
        actor=admin,
        username="stockmember",
        password="oldpassword123",
        role="viewer",
        display_name="Stock Member",
    )
    trial = users.start_machine_trial(machine_code="STOCK-TRIAL-MACHINE")

    session_id = PlatformSessionService().start_session(
        user_id=int(member.id),
        token_version=int(member.token_version or 1),
        machine_code="STOCK-MEMBER-MACHINE",
    )

    response = stock_member_client.get(
        "/api/v1/internal/platform/users",
        headers={internal_stock_members.BRIDGE_TOKEN_HEADER: BRIDGE_TOKEN},
    )
    assert response.status_code == 200
    ids = {item["id"] for item in response.json()}
    assert int(member.id) in ids
    assert int(admin.id) in ids
    assert int(trial.id) not in ids
    member_row = next(item for item in response.json() if item["id"] == int(member.id))
    assert member_row["active_session_count"] == 1
    assert member_row["max_sessions"] == 1

    response = stock_member_client.post(
        f"/api/v1/internal/platform/users/{int(member.id)}/reset-password",
        headers={internal_stock_members.BRIDGE_TOKEN_HEADER: BRIDGE_TOKEN},
        json={"new_password": "12345678"},
    )
    assert response.status_code == 204

    refreshed = users.get_user(int(member.id))
    assert refreshed is not None
    assert refreshed.must_change_password is True
    assert int(refreshed.token_version) == int(member.token_version or 1) + 1
    assert PlatformSessionService().validate(
        session_id=session_id,
        user_id=int(member.id),
        token_version=int(refreshed.token_version),
    ) is False

    response = stock_member_client.get(
        "/api/v1/internal/platform/users",
        headers={internal_stock_members.BRIDGE_TOKEN_HEADER: BRIDGE_TOKEN},
    )
    member_row = next(item for item in response.json() if item["id"] == int(member.id))
    assert member_row["active_session_count"] == 0
    assert member_row["session_active"] is False

    logged_in = users.authenticate(
        username="stockmember",
        password="12345678",
    )
    assert int(logged_in.id) == int(member.id)

    with StockPlatformDatabase.get_instance().session() as session:
        attempt = session.query(PlatformLoginAttempt).first()
        assert attempt is None


def test_stock_member_bridge_updates_max_sessions(
    stock_member_client: TestClient,
) -> None:
    users = PlatformUserService()
    admin = users.bootstrap(username="stockadmin", password="password123")
    member = users.create_user(
        actor=admin,
        username="stockmember",
        password="oldpassword123",
        role="viewer",
        display_name="Stock Member",
    )
    headers = {internal_stock_members.BRIDGE_TOKEN_HEADER: BRIDGE_TOKEN}
    url = f"/api/v1/internal/platform/users/{int(member.id)}/max-sessions"

    response = stock_member_client.patch(url, headers=headers, json={"max_sessions": 3})
    assert response.status_code == 200
    assert response.json() == {"user_id": int(member.id), "max_sessions": 3}

    rows = stock_member_client.get(
        "/api/v1/internal/platform/users",
        headers=headers,
    ).json()
    member_row = next(item for item in rows if item["id"] == int(member.id))
    assert member_row["max_sessions"] == 3

    from api.v1.endpoints.platform_auth import _account_max_sessions

    refreshed = users.get_user(int(member.id))
    assert refreshed is not None
    assert _account_max_sessions(refreshed) == 3

    response = stock_member_client.patch(url, headers=headers, json={"max_sessions": 20})
    assert response.status_code == 200
    assert response.json()["max_sessions"] == 20

    response = stock_member_client.patch(url, headers=headers, json={"max_sessions": 21})
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "invalid_max_sessions"

    response = stock_member_client.patch(
        "/api/v1/internal/platform/users/999999/max-sessions",
        headers=headers,
        json={"max_sessions": 2},
    )
    assert response.status_code == 404
