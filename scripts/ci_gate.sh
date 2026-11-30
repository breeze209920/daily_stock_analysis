#!/usr/bin/env bash

set -euo pipefail

syntax_check() {
  echo "==> backend-gate: Python syntax check"
  python3 -m py_compile main.py src/config.py src/auth.py src/analyzer.py src/notification.py
  python3 -m py_compile src/storage.py src/scheduler.py src/search_service.py
  python3 -m py_compile src/market_analyzer.py src/stock_analyzer.py
  python3 -m py_compile data_provider/*.py
}

flake8_checks() {
  echo "==> backend-gate: flake8 critical checks"
  flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics
}

# 审计 H3 第二批：裸 except 门禁（当前已清零目录 + 按批次扩展）
# 每收编一个目录，把该目录加入清单并清零其 BLE001，防止回潮。
blind_except_gate() {
  echo "==> backend-gate: blind-except (BLE001) scoped gate"
  python3 -m ruff check --select BLE001 --no-cache src/repositories/
  python3 -m ruff check --select BLE001 --no-cache api/v1/endpoints/
  python3 -m ruff check --select BLE001 --no-cache data_provider/
  python3 -m ruff check --select BLE001 --no-cache src/services/
  python3 -m ruff check --select BLE001 --no-cache src/core/
  python3 -m ruff check --select BLE001 --no-cache src/analyzer.py
  python3 -m ruff check --select BLE001 --no-cache src/search_service.py
  python3 -m ruff check --select BLE001 --no-cache src/agent_core/
  python3 -m ruff check --select BLE001 --no-cache main.py
  python3 -m ruff check --select BLE001 --no-cache src/storage.py
  python3 -m ruff check --select BLE001 --no-cache api/locked_stocks.py
  python3 -m ruff check --select BLE001 --no-cache src/market_analyzer.py
  python3 -m ruff check --select BLE001 --no-cache .
}

deterministic_checks() {
  echo "==> backend-gate: local deterministic checks"
  ./scripts/test.sh code
  ./scripts/test.sh yfinance
}

offline_test_suite() {
  echo "==> backend-gate: offline test suite"
  python3 -m pytest -m "not network"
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
