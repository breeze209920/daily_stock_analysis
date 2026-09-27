"""单元测试：按用户收藏服务 (PlatformUserFavoritesService)。

使用内存 SQLite + 自定义 DB 管理器 mock，验证增删查与版本戳。
"""

from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import Session, sessionmaker

from src.stock_platform.user_data import UserDataBase
from src.stock_platform.user_favorites import (
    PlatformUserFavoritesService,
    UserFavoriteRecord,
)


class FakeUserDatabaseManager:
    """内存 SQLite 版本的用户 DB 管理器，每个用户独立引擎，模拟真实隔离。"""

    def __init__(self):
        self._engines = {}
        self._factories = {}

    def _engine_for(self, user_id: int):
        key = int(user_id)
        if key not in self._engines:
            engine = create_engine(
                "sqlite://",
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
            UserDataBase.metadata.create_all(engine)
            self._engines[key] = engine
            self._factories[key] = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
        return self._factories[key]

    def session(self, user_id: int) -> Session:
        return self._engine_for(user_id)()

    @contextmanager
    def transaction(self, user_id: int, *, immediate: bool = False) -> Iterator[Session]:
        session = self._engine_for(user_id)()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


@pytest.fixture
def service():
    return PlatformUserFavoritesService(database=FakeUserDatabaseManager())


class TestPlatformUserFavoritesService:
    def test_upsert_new_favorite(self, service):
        item = service.upsert(1, symbol="600519", name="贵州茅台", tags="白酒", note="核心持仓")
        assert item["symbol"] == "600519"
        assert item["name"] == "贵州茅台"
        assert item["tags"] == "白酒"
        assert item["id"] is not None

    def test_upsert_updates_existing(self, service):
        service.upsert(1, symbol="600519", name="旧名", tags="旧标签")
        item = service.upsert(1, symbol="600519", name="新名", tags="新标签")
        assert item["name"] == "新名"
        assert item["tags"] == "新标签"
        # 列表中仍只有一条
        items = service.list_all(1)
        assert len(items) == 1

    def test_list_all_returns_ordered_by_updated(self, service):
        service.upsert(1, symbol="600519")
        service.upsert(1, symbol="000858")
        items = service.list_all(1)
        assert [it["symbol"] for it in items] == ["000858", "600519"]

    def test_delete_existing_returns_true(self, service):
        service.upsert(1, symbol="600519")
        ok = service.delete(1, "600519")
        assert ok is True
        assert service.list_all(1) == []

    def test_delete_nonexistent_returns_false(self, service):
        ok = service.delete(1, "999999")
        assert ok is False

    def test_clear_removes_all(self, service):
        service.upsert(1, symbol="600519")
        service.upsert(1, symbol="000858")
        count = service.clear(1)
        assert count == 2
        assert service.list_all(1) == []

    def test_version_empty_when_no_records(self, service):
        assert service.version(1) == ""

    def test_version_changes_after_upsert(self, service):
        v0 = service.version(1)
        service.upsert(1, symbol="600519")
        v1 = service.version(1)
        assert v1 != v0
        assert v1 != ""

    def test_data_isolated_per_user(self, service):
        service.upsert(1, symbol="600519")
        service.upsert(2, symbol="000858")
        assert len(service.list_all(1)) == 1
        assert len(service.list_all(2)) == 1
        assert service.list_all(1)[0]["symbol"] == "600519"

    def test_upsert_empty_symbol_raises(self, service):
        with pytest.raises(ValueError):
            service.upsert(1, symbol="")
