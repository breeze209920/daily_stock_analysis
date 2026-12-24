"""依赖供应链策略门禁单测：上界棘轮、VCS hash、凭据 URL。"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.check_dependency_policy import BASELINE, REQUIREMENTS, check_policy

BASELINE_DATA = json.loads(BASELINE.read_text(encoding="utf-8"))


def test_current_requirements_pass() -> None:
    """门禁自身对当前仓库零误报。"""
    assert check_policy(REQUIREMENTS.read_text(encoding="utf-8"), BASELINE_DATA) == []


def test_rejects_new_unbounded_dependency() -> None:
    existing = BASELINE_DATA["unbounded_requirements"][0]
    problems = check_policy(f"{existing}\nnewpkg>=1.0.0\n", BASELINE_DATA)
    assert any("newpkg" in p for p in problems)
    assert not any(existing in p for p in problems)


def test_rejects_unpinned_vcs() -> None:
    spec = "git+https://github.com/org/repo.git#egg=foo"
    problems = check_policy(spec, BASELINE_DATA)
    assert any("commit hash" in p for p in problems)


def test_rejects_credential_url() -> None:
    spec = "mypkg @ https://user:secret@example.com/pkg.whl"
    problems = check_policy(spec, BASELINE_DATA)
    assert any("明文凭据" in p for p in problems)


def test_accepts_bounded_and_pinned_vcs() -> None:
    text = (
        "litellm>=1.80.10,<2.0.0\n"
        f"git+https://github.com/org/repo.git@{'a' * 40}#egg=foo\n"
    )
    assert check_policy(text, BASELINE_DATA) == []
