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
#   5) 重启后再跑一次 /root/dsa_pre_deploy_gate.sh（约定③：覆盖最可能发生在
#      「装完」与「重启」之间）；发现漂移只记录日志，不回滚——别的会话手工装的
#      WIP 文件是常态，不该由这次部署替它做决定
#
# 锁（约定①）：与人工回合 scripts/deploy_lock.sh 共用 /var/lock/dsa-deploy.lock。
#   拿到锁才动手，并在 /var/lock/dsa-deploy.lock.info 里写明是谁在推哪个提交。
#   拿不到锁（默认等 300s）**仍然继续**：refs 在钩子之前就已经更新，若在这里退出，
#   这次改动就永远不会被检出——那比并行更糟。此时会记一条"违反约定"的日志。
#   等待时长可用 DSA_DEPLOY_LOCK_WAIT 调整。
#
# 自测：DSA_HOOK_DRY_RUN=1 只算变更/过闸门前停下，不检出、不重启、不写日志以外的状态。
#
# 安装（在服务器上）：
#   cp scripts/deploy_hook_post_receive.sh /root/daily_stock_analysis.git/hooks/post-receive
#   chmod +x /root/daily_stock_analysis.git/hooks/post-receive
#   （改了本文件必须重新 cp —— 仓库里的是版本化副本，安装的是拷贝，不会自动同步）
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
LOCK="${DSA_DEPLOY_LOCK:-/var/lock/dsa-deploy.lock}"
LOCK_INFO="$LOCK.info"
LOCK_WAIT="${DSA_DEPLOY_LOCK_WAIT:-300}"

# 这些路径下的改动会影响正在运行的进程，必须重启；其余路径只检出
RUNTIME="main.py api/ src/ data_provider/ bot/ agent_config/ requirements.txt requirements-ml.txt"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }
short() { echo "$1" | cut -c1-8; }
rollback_code() { GIT_WORK_TREE="$APP" git checkout -f "$1" < /dev/null >>"$LOG" 2>&1; }

while read -r old new ref; do
  [ "$ref" = "refs/heads/main" ] || continue
  log "=== 部署开始 $(short "$old") -> $(short "$new") ==="
  cd "$BARE" || { log "!! 无法进入 $BARE"; exit 1; }

  # ---- 约定①：先拿锁，再动手（与 scripts/deploy_lock.sh 共用同一把锁）----
  if exec 8>"$LOCK" && flock -w "$LOCK_WAIT" 8; then
    printf '%s :: push %s -> %s\n' "$(hostname)" "$(short "$old")" "$(short "$new")" > "$LOCK_INFO"
    trap 'rm -f "$LOCK_INFO"' EXIT
    log "已拿到部署锁（$LOCK）"
  else
    holder=$(cat "$LOCK_INFO" 2>/dev/null || echo "未知")
    log "!! ${LOCK_WAIT}s 内未拿到部署锁（持有者：$holder）—— 仍继续部署并记录本次违反约定"
  fi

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

  if [ "${DSA_HOOK_DRY_RUN:-0}" = "1" ]; then
    log "dry-run：不检出、不重启；need_restart=$need_restart"
    echo "$changed" | head -20 | while read -r f; do log "    $f"; done
    exit 0
  fi

  if ! GIT_WORK_TREE="$APP" git checkout -f main < /dev/null >>"$LOG" 2>&1; then
    log "!! 代码检出失败，未重启服务（服务仍在跑旧代码）"
    exit 1
  fi
  log "代码已检出到 $APP（$(short "$new")）"

  if [ -x "$PYTHON" ] && [ -f "$APP/scripts/generate_deploy_info.py" ]; then
    if GIT_DIR="$BARE" GIT_WORK_TREE="$APP" "$PYTHON" "$APP/scripts/generate_deploy_info.py" >>"$LOG" 2>&1; then
      log "部署指纹已刷新（$(short "$new")）"
    else
      log "!! 部署指纹刷新失败（不影响本次部署）"
    fi
  fi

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
    log "闸门②运行部署闸门 $GATE（label=pre-restart）"
    if ! DSA_GATE_CHANGED="$changed" DSA_GATE_LABEL=pre-restart $GATE >>"$LOG" 2>&1; then
      log "!! 自定义闸门未通过，回滚代码且不重启"
      rollback_code "$old"
      exit 1
    fi
    log "闸门②部署闸门通过（pre-restart）"
  fi

  log "涉及运行时代码，重启 $SERVICE"
  systemctl restart "$SERVICE"
  ok=0
  i=1
  # 单次 15s、最多 15 轮：2 核机器重启瞬间常撞上客户端请求突发（登录态页面一次会
  # 并发拉 kline / alerts 等十几个接口），事件循环被抢占时健康接口可能 5 秒以上才
  # 返回。2026-10-28 19:02 的部署就是因为 5s 超时把一次健康的新版本误判成启动失败
  # 而回滚。这里放宽单次超时，但判据仍是「健康接口 + 首页都返回 2xx」。
  while [ $i -le 15 ]; do
    sleep 3
    if curl -fsS --max-time 15 "$HEALTH" >/dev/null 2>&1 \
       && curl -fsS --max-time 15 "$HOME_URL" >/dev/null 2>&1; then ok=1; break; fi
    i=$((i + 1))
  done

  if [ "$ok" = "1" ]; then
    log "冒烟通过（健康接口 + 首页），部署完成（$(short "$new")）"
    # 约定③：重启后复验——覆盖最可能发生在「装完」到「重启」之间
    if [ -x "$GATE" ]; then
      if DSA_GATE_CHANGED="$changed" DSA_GATE_LABEL=post-restart $GATE >>"$LOG" 2>&1; then
        log "重启后校验通过（$(short "$new")）"
      else
        log "!! 重启后校验发现漂移：本次改动的文件已不等于 main（可能被别的会话覆盖），请复查"
      fi
    fi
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
    if [ -x "$GATE" ]; then
      DSA_GATE_LABEL=post-rollback $GATE >>"$LOG" 2>&1 || log "（回滚后工作区仍有漂移，详见闸门输出）"
    fi
    exit 1
  fi
done

exit 0
