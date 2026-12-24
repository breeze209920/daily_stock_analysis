"""仓库卫生门禁单测：根目录 md 棘轮 + 锁文件一致性。"""

from __future__ import annotations

import json

from scripts.check_repo_hygiene import (
    BASELINE_PATH,
    check_git_garbage,
    check_lock_consistency,
    check_root_md_baseline,
)


def test_current_repo_passes_hygiene() -> None:
    """门禁自身对当前仓库零误报，保证接入 CI 阻断不误伤正常 PR。"""
    assert check_root_md_baseline() == []
    assert check_lock_consistency() == []


def test_baseline_is_valid_json() -> None:
    data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert "AGENTS.md" in data["root_md_files"]
    assert "README.md" in data["root_md_files"]


def test_vcs_dependency_is_commit_pinned() -> None:
    """VCS 依赖必须固定到 40 位 commit hash（可复现构建）。"""
    import re
    from pathlib import Path

    lock = (Path(__file__).resolve().parents[1] / "requirements.lock").read_text(encoding="utf-8")
    assert re.search(r"(?m)^alphasift @ git\+[^\s]*@[0-9a-f]{40}", lock)


def test_git_garbage_detection_is_readonly(monkeypatch, tmp_path) -> None:
    """只读检测 tmp_pack 残留，不删除也不执行 git gc。"""
    import scripts.check_repo_hygiene as hygiene

    pack_dir = tmp_path / ".git" / "objects" / "pack"
    pack_dir.mkdir(parents=True)
    (pack_dir / "tmp_pack_TEST123").write_bytes(b"x" * 16)
    monkeypatch.setattr(hygiene, "ROOT", tmp_path)

    result = check_git_garbage()
    assert result["tmp_pack_count"] == 1
    assert result["tmp_packs"][0]["name"] == "tmp_pack_TEST123"
    assert result["tmp_packs"][0]["size_bytes"] == 16
    assert (pack_dir / "tmp_pack_TEST123").exists()  # 只读，未删除

    # 无残留时计数为 0
    (pack_dir / "tmp_pack_TEST123").unlink()
    assert check_git_garbage()["tmp_pack_count"] == 0
