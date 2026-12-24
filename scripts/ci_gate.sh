#!/usr/bin/env bash

set -euo pipefail

# 共享 Python 解释器解析（优先项目 venv，CI 无 venv 时回退 python3）
# shellcheck source=_python_env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/_python_env.sh"

syntax_check() {
  echo "==> backend-gate: Python syntax check"
  "$PYTHON" -m py_compile main.py src/config.py src/auth.py src/analyzer.py src/notification.py
  "$PYTHON" -m py_compile src/storage.py src/scheduler.py src/search_service.py
  "$PYTHON" -m py_compile src/market_analyzer.py src/stock_analyzer.py
  "$PYTHON" -m py_compile data_provider/*.py
}

flake8_checks() {
  echo "==> backend-gate: flake8 critical checks"
  "$PYTHON" -m flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics
}

# 审计 H3 第二批：裸 except 门禁（当前已清零目录 + 按批次扩展）
# 每收编一个目录，把该目录加入清单并清零其 BLE001，防止回潮。
blind_except_gate() {
  echo "==> backend-gate: blind-except (BLE001) scoped gate"
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/repositories/
  "$PYTHON" -m ruff check --select BLE001 --no-cache api/v1/endpoints/
  "$PYTHON" -m ruff check --select BLE001 --no-cache data_provider/
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/services/
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/core/
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/analyzer.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/search_service.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/agent_core/
  "$PYTHON" -m ruff check --select BLE001 --no-cache main.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/storage.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache api/locked_stocks.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache src/market_analyzer.py
  "$PYTHON" -m ruff check --select BLE001 --no-cache .
}

deterministic_checks() {
  echo "==> backend-gate: local deterministic checks"
  ./scripts/test.sh code
  ./scripts/test.sh yfinance
}

offline_test_suite() {
  echo "==> backend-gate: offline test suite"
  local -a args=(-m "not network")
  # 并行化 + 单用例超时（依赖 .github/requirements-ci.txt 中的 pytest-xdist /
  # pytest-timeout；本地未安装时优雅降级为串行，不阻断开发）。
  # 可用 PYTEST_XDIST_N / PYTEST_TIMEOUT_SEC 覆盖默认值。
  if "$PYTHON" -c "import xdist" >/dev/null 2>&1; then
    args+=(-n "${PYTEST_XDIST_N:-auto}")
  fi
  if "$PYTHON" -c "import pytest_timeout" >/dev/null 2>&1; then
    args+=(--timeout="${PYTEST_TIMEOUT_SEC:-120}" --timeout-method=thread)
  fi
  "$PYTHON" -m pytest "${args[@]}"
}

run_all() {
  syntax_check
  flake8_checks
  blind_except_gate
  deterministic_checks
  offline_test_suite
  echo "==> backend-gate: all checks passed"
}

phase="${1:-all}"

case "$phase" in
  all)
    run_all
    ;;
  syntax)
    syntax_check
    ;;
  flake8)
    flake8_checks
    ;;
  blind-except)
    blind_except_gate
    ;;
  deterministic)
    deterministic_checks
    ;;
  offline-tests)
    offline_test_suite
    ;;
  *)
    echo "Usage: $0 [all|syntax|flake8|blind-except|deterministic|offline-tests]" >&2
    exit 2
    ;;
esac
