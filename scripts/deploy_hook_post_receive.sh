#!/bin/sh
# daily_stock_analysis 的自动部署钩子（push 到 main 时触发）
#
#   1) 把代码检出到应用目录 /root/daily_stock_analysis
#   2) 仅当本次改动涉及「运行时代码」时才重启 dsa-api.service
#      —— 纯文档/测试/脚本改动只检出，不打断服务
#   3) 重启前过闸门：
#        a. 对本次改动的 .py 做语法检查（compileall）
#        b. 若存在可执行的 /root/dsa_pre_deploy_gate.sh，再跑一遍自定义闸门
#      任一项不过 → 回滚代码、**不重启**（正在运行的进程不受影响）
#   4) 重启后冒烟：健康接口 + 首页；失败自动回滚到上一个提交并重启
#
# 安装（在服务器上）：
#   cp scripts/deploy_hook_post_receive.sh /root/daily_stock_analysis.git/hooks/post-receive
#   chmod +x /root/daily_stock_analysis.git/hooks/post-receive
#
# 日志：/var/log/dsa-deploy.log

set -u

APP=/root/daily_stock_analysis
BARE=/root/daily_stock_analysis.git
SERVICE=dsa-api.service
HEALTH=http://127.0.0.1:8000/api/v1/health
HOME_URL=http://127.0.0.1:8000/
PYTHON=$APP/.venv/bin/python
GATE=/root/dsa_pre_deploy_gate.sh
LOG=/var/log/dsa-deploy.log
ZERO=0000000000000000000000000000000000000000

# 这些路径下的改动会影响正在运行的进程，必须重启；其余路径只检出
RUNTIME="main.py api/ src/ data_provider/ bot/ agent_config/ requirements.txt requirements-ml.txt"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
short() { echo "$1" | cut -c1-8; }
rollback_code() { GIT_WORK_TREE="$APP" git checkout -f "$1" < /dev/null >>"$LOG" 2>&1; }

while read -r old new ref; do
  [ "$ref" = "refs/heads/main" ] || continue
  log "=== 部署开始 $(short "$old") -> $(short "$new") ==="
  cd "$BARE" || { log "!! 无法进入 $BARE"; exit 1; }

  if [ "$old" = "$ZERO" ]; then
    need_restart=1
    changed="(首次推送，按全量处理)"
  else
    changed=$(git diff --name-only "$old" "$new" < /dev/null 2>/dev/null)
    need_restart=0
    for p in $RUNTIME; do
      if echo "$changed" | grep -q "^$p"; then need_restart=1; break; fi
    done
  fi

  if ! GIT_WORK_TREE="$APP" git checkout -f main < /dev/null >>"$LOG" 2>&1; then
    log "!! 代码检出失败，未重启服务（服务仍在跑旧代码）"
    exit 1
  fi
  log "代码已检出到 $APP（$(short "$new")）"

  if [ "$need_restart" = "0" ]; then
    log "本次改动不涉及运行时代码，跳过重启；变更文件："
    echo "$changed" | head -20 | while read -r f; do log "    $f"; done
    if systemctl is-active --quiet "$SERVICE"; then
      log "服务仍为 active，部署完成"
    else
      log "!! 服务当前不是 active，请检查"
    fi
    continue
  fi

  # ---- 部署前闸门（不过则不重启，运行中的服务不受影响）----
  pyfiles=""
  for f in $(echo "$changed" | grep -E '\.py$'); do
    [ -f "$APP/$f" ] && pyfiles="$pyfiles $APP/$f"
  done
  if [ -n "$pyfiles" ] && [ -x "$PYTHON" ]; then
    if ! $PYTHON -m compileall -q $pyfiles >>"$LOG" 2>&1; then
      log "!! 语法检查未通过（compileall），回滚代码且不重启；服务仍在跑旧代码"
      rollback_code "$old"
      exit 1
    fi
    log "闸门①语法检查通过（$(echo $pyfiles | wc -w) 个文件）"
  fi
  if [ -x "$GATE" ]; then
    log "闸门②运行自定义闸门 $GATE"
    if ! $GATE >>"$LOG" 2>&1; then
      log "!! 自定义闸门未通过，回滚代码且不重启"
      rollback_code "$old"
      exit 1
    fi
    log "闸门②自定义闸门通过"
  fi

  log "涉及运行时代码，重启 $SERVICE"
  systemctl restart "$SERVICE"
  ok=0
  i=1
  while [ $i -le 15 ]; do
    sleep 3
    if curl -fsS --max-time 5 "$HEALTH" >/dev/null 2>&1 \
       && curl -fsS --max-time 5 "$HOME_URL" >/dev/null 2>&1; then ok=1; break; fi
    i=$((i + 1))
  done

  if [ "$ok" = "1" ]; then
    log "冒烟通过（健康接口 + 首页），部署完成（$(short "$new")）"
  else
    log "!! 冒烟失败，回滚到 $(short "$old")"
    rollback_code "$old"
    systemctl restart "$SERVICE"
    sleep 12
    if curl -fsS --max-time 5 "$HEALTH" >/dev/null 2>&1; then
      log "回滚后服务已恢复（工作区在 $(short "$old")，main 仍指向 $(short "$new")；修好后重新推送即可）"
    else
      log "!! 回滚后服务仍异常，需人工介入"
    fi
    exit 1
  fi
done

exit 0
