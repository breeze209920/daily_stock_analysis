# -*- coding: utf-8 -*-
"""记事本：按用户隔离 / 置顶排序 / 搜索 / 增删改，以及同步事件版本。"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.stock_platform.notepad import TITLE_MAX, PlatformUserNotepadService
from src.stock_platform.user_data import UserDataBase


class FakeUserDatabaseManager:
    """内存 SQLite，每个用户独立引擎，模拟真实隔离。"""

    def __init__(self) -> None:
        self._factories = {}

    def _factory(self, user_id: int):
        key = int(user_id)
        if key not in self._factories:
            engine = create_engine(
                "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
            )
            UserDataBase.metadata.create_all(engine)
            self._factories[key] = sessionmaker(
                bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
            )
        return self._factories[key]

    def session(self, user_id: int) -> Session:
        return self._factory(user_id)()

    @contextmanager
    def transaction(self, user_id: int, *, immediate: bool = False) -> Iterator[Session]:
        session = self._factory(user_id)()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.setenv("STOCK_PLATFORM_USER_DATA_DIR", str(tmp_path / "userdata"))
    return PlatformUserNotepadService(database=FakeUserDatabaseManager())


def test_create_and_get_roundtrip(service):
    created = service.create(1, title="复盘要点", content="只看量价，不追高")
    assert created["id"] > 0
    assert created["title"] == "复盘要点"
    assert created["pinned"] is False

    fetched = service.get(1, created["id"])
    assert fetched is not None
    assert fetched["content"] == "只看量价，不追高"


def test_notes_are_isolated_per_user(service):
    mine = service.create(1, title="我的笔记", content="只有我能看到")
    theirs = service.create(2, title="别人的笔记", content="看不到")

    # 每个账号一套独立库，id 会各自从 1 开始撞号——但内容互不可见。
    assert mine["id"] == theirs["id"] == 1
    assert [n["title"] for n in service.list_all(2)] == ["别人的笔记"]
    assert service.get(2, mine["id"])["content"] == "看不到"
    assert service.get(1, theirs["id"])["content"] == "只有我能看到"

    # 2 号删掉「1 号那个 id」删的是他自己的，1 号的笔记还在。
    assert service.delete(2, mine["id"]) is True
    assert service.get(1, mine["id"]) is not None


def test_pinned_notes_sort_first_then_by_update_desc(service):
    first = service.create(1, title="先写的")
    second = service.create(1, title="后写的")
    service.update(1, first["id"], pinned=True)

    titles = [n["title"] for n in service.list_all(1)]
    assert titles[0] == "先写的"          # 置顶排最前
    assert second["title"] in titles


def test_keyword_filters_title_and_content(service):
    service.create(1, title="茅台", content="批价企稳")
    service.create(1, title="宁德", content="关注储能")

    assert [n["title"] for n in service.list_all(1, keyword="批价")] == ["茅台"]
    assert [n["title"] for n in service.list_all(1, keyword="宁德")] == ["宁德"]
    assert service.list_all(1, keyword="不存在的词") == []


def test_update_and_delete(service):
    note = service.create(1, title="草稿", content="初稿")
    updated = service.update(1, note["id"], title="定稿", content="改完了")
    assert updated is not None
    assert (updated["title"], updated["content"]) == ("定稿", "改完了")

    assert service.delete(1, note["id"]) is True
    assert service.get(1, note["id"]) is None
    assert service.delete(1, note["id"]) is False      # 再删一次不报错


def test_title_is_truncated_to_column_limit(service):
    note = service.create(1, title="长" * (TITLE_MAX + 50))
    assert len(note["title"]) == TITLE_MAX


def test_clear_removes_only_own_notes(service):
    service.create(1, title="a")
    service.create(1, title="b")
    service.create(2, title="c")

    assert service.clear(1) == 2
    assert service.list_all(1) == []
    assert [n["title"] for n in service.list_all(2)] == ["c"]


def test_version_tracks_latest_update(service):
    assert service.version(1) == ""
    note = service.create(1, title="第一版")
    first_version = service.version(1)
    assert first_version

    service.update(1, note["id"], content="改了")
    assert service.version(1) >= first_version
    # 版本号是可比较的时间戳，便于同步端判断新旧
    assert "T" in service.version(1)
