#!/bin/bash
# 共享部署锁（2026-10-17 用户诉求 ③：多会话往同一台服务器部署，别互相覆盖）
#
# 背景：这台机器上不止一个会话在部署，且共用同一份本地仓库。01:57 就发生过
# "另一个会话用较早的快照覆盖了我刚上线的文件" —— 日志、语法检查全正常，接口行为却是旧的。
# 锁只能约束**愿意用锁的人**，但它把"同时改同一批文件"这件事变得可见、可发现。
#
# 用法：
#   scripts/deploy_lock.sh run -- ./deploy_round10.sh     # 拿锁 → 跑命令 → 释放（唯一真正持锁的模式）
#   scripts/deploy_lock.sh status                          # 看谁在部署
#
# 为什么没有 acquire/release：flock 的锁属于**进程的 fd**，脚本一退出锁就释放，
# 所以"先 acquire、再手动部署、最后 release"的分步用法拿不住锁（曾是这样实现的，
# 属实无效）。要"先拿锁再干活"，就用 run 把整段命令包起来。
#
# 约定：持锁期间把"我是谁/在做什么"写进 info 文件，另一头 `status` 就能看到。
# 同一个锁文件也被服务端钩子（push 部署）使用，两边因此互相可见。

set -euo pipefail

LOCK_FILE="${DSA_DEPLOY_LOCK:-/var/lock/dsa-deploy.lock}"
INFO_FILE="${LOCK_FILE}.info"
WAIT_SECONDS="${DSA_DEPLOY_LOCK_WAIT:-300}"
WHO="${DSA_DEPLOY_WHO:-$(hostname):$PWD:$(date '+%F %T')}"

_usage() {
  cat <<'EOF'
用法：
  scripts/deploy_lock.sh run -- <cmd...>   # 拿锁 → 跑命令 → 释放（唯一真正持锁的模式）
  scripts/deploy_lock.sh status            # 看谁在部署
环境：
  DSA_DEPLOY_LOCK        锁文件（默认 /var/lock/dsa-deploy.lock）
  DSA_DEPLOY_LOCK_WAIT   等待秒数（默认 300，拿不到退出码 4）
  DSA_DEPLOY_WHO         登记到 info 的"我是谁"（默认 host:工作目录:时间）
EOF
}

_status() {
  if [ -f "$INFO_FILE" ]; then
    echo "lock holder: $(cat "$INFO_FILE" 2>/dev/null)"
  else
    echo "lock holder: (unknown / not held)"
  fi
  if [ -f "$LOCK_FILE" ]; then
    echo "lock file: $LOCK_FILE"
  fi
  if flock -n "$LOCK_FILE" -c 'exit 0' 2>/dev/null; then
    echo "state: FREE"
  else
    echo "state: HELD"
  fi
}

case "${1:-}" in
  status) _status ;;
  run)
    shift
    [ "${1:-}" = "--" ] && shift
    [ "$#" -gt 0 ] || { echo "deploy_lock run -- <cmd...>" >&2; exit 2; }
    exec 9>"$LOCK_FILE"
    if ! flock -w "$WAIT_SECONDS" 9; then
      echo "deploy_lock: 拿不到锁（他人正在部署）" >&2
      _status >&2
      exit 4
    fi
    echo "$WHO :: $*" > "$INFO_FILE"
    echo "deploy_lock: running under lock -> $*"
    trap 'rm -f "$INFO_FILE"' EXIT
    "$@"
    ;;
  *) _usage; exit 2 ;;
esac
