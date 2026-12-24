#!/usr/bin/env bash
# 共享 Python 解释器解析（供 scripts/test.sh 与 scripts/ci_gate.sh source）
#
# 解析顺序：
#   1. 若调用方已显式设置 PYTHON，则直接沿用；
#   2. 若设置 TEST_PYTHON，则用它（便于 CI 或自定义环境锁定解释器）；
#   3. 否则优先项目 venv（需具备 pandas 等核心依赖）；
#   4. 最后回退 python3 / python。
#
# 这样本地开发能命中项目 venv，而 CI（ubuntu-latest，无 .venv，依赖装在
# python3 中）行为保持不变。可用 TEST_PYTHON 覆盖，便于验证回退路径。

if [ -z "${PYTHON:-}" ]; then
    _dsa_resolve_python() {
        if [ -n "${TEST_PYTHON:-}" ]; then
            printf '%s\n' "$TEST_PYTHON"
            return
        fi
        local _repo_root _candidate
        _repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
        for _candidate in \
            "$_repo_root/.venv/Scripts/python.exe" \
            "$_repo_root/.venv/bin/python"; do
            if [ -x "$_candidate" ] && "$_candidate" -c "import pandas" >/dev/null 2>&1; then
                printf '%s\n' "$_candidate"
                return
            fi
        done
        command -v python3 || command -v python
    }
    PYTHON="$(_dsa_resolve_python)"
    unset -f _dsa_resolve_python
fi
