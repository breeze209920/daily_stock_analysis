"""本地/CI Python 解释器解析一致性守卫。

背景：scripts/test.sh 与 scripts/ci_gate.sh 原先硬编码 `python3`，在存在项目
`.venv` 的本地开发机上会落到缺依赖的系统 Python，导致 `./scripts/ci_gate.sh`
确定性检查必失败。现统一 source 共享片段 scripts/_python_env.sh：
优先项目 venv（具备 pandas），否则回退 python3，且支持 TEST_PYTHON 覆盖。

本测试以静态契约方式守住「单一真源、不回潮」：不启动 shell 子进程，
跨平台（Windows / Linux CI）稳定，并防止后续改动重新写死解释器或复制平行实现。
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "scripts"
SHARED = "_python_env.sh"


def test_shared_resolver_exists() -> None:
    text = (SCRIPTS / SHARED).read_text(encoding="utf-8")
    assert "TEST_PYTHON" in text
    assert ".venv/Scripts/python.exe" in text
    assert ".venv/bin/python" in text
    assert "command -v python3" in text
    assert "import pandas" in text


def test_entry_scripts_share_single_resolver() -> None:
    """两个入口脚本必须 source 共享片段，禁止各自内联平行实现。"""
    for name in ("test.sh", "ci_gate.sh"):
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        assert SHARED in text, f"{name} 未 source 共享解释器解析片段"
        assert "resolve_python()" not in text, f"{name} 仍保留内联平行解析实现"


def test_no_hardcoded_python3_commands() -> None:
    """入口脚本不得再直接调用 python3 / flake8 裸命令，须走 $PYTHON。"""
    pattern = re.compile(r"(?m)^\s*(?:python3|flake8)\s")
    for name in ("test.sh", "ci_gate.sh"):
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        assert not pattern.search(text), f"{name} 仍存在硬编码 python3/flake8 命令"
        assert '"$PYTHON"' in text, f"{name} 未使用 $PYTHON"


def test_direct_run_scripts_bootstrap_sys_path() -> None:
    """直接运行的 scripts/*.py 若顶层导入业务包，须先引导 sys.path。"""
    import_pattern = re.compile(r"(?m)^(?:from|import)\s+(?:src|api|data_provider)\b")
    bootstrap_pattern = re.compile(r"sys\.path\.(?:insert|append)|PYTHONPATH")
    offenders = []
    for path in sorted(SCRIPTS.glob("*.py")):
        text = path.read_text(encoding="utf-8", errors="replace")
        if import_pattern.search(text) and not bootstrap_pattern.search(text):
            offenders.append(path.name)
    assert not offenders, f"以下脚本直接运行会报 ModuleNotFoundError: {offenders}"
