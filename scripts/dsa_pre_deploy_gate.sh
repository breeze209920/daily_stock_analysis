#!/bin/sh
# 部署闸门②：部署前后的「工作区 vs main」体检
#
# 谁在调：
#   · scripts/deploy_hook_post_receive.sh —— push 部署，检出后（pre-restart）
#     与重启后再各调一次（post-restart）
#   · scripts/deploy_workspace.py        —— 人工回合，装完文件后调用
#
# 环境（缺省时对应检查自动跳过）：
#   GIT_DIR / GIT_WORK_TREE  服务器上的裸库与工作区；钩子里由 git 自动设好
#   DSA_GATE_CHANGED         本次部署改动的文件清单（空格/换行分隔）。
#                            这些文件是**硬校验**：内容必须等于 main 的 blob，
#                            不等就退出 1（检出没落地 / 被人用旧包覆盖）。
#   DSA_GATE_STRICT=1        严格模式：非本次改动、但已被修改的跟踪文件也判失败（退出 2）
#   DSA_GATE_LABEL           日志前缀，如 pre-restart / post-restart
#
# 退出码：0 通过（可以有别人的 WIP 漂移，只打印）；1 本次改动文件与 main 不一致；
#        2 严格模式下发现其它跟踪文件被改；3 环境不完整，无法判定
#
# 为什么用 blob 哈希而不是 grep 标记：比"某个字符串还在不在"精确（整文件字节级），
# 顺带把"多出来的文件"也暴露出来；且 GIT_DIR/GIT_WORK_TREE 下可用——
# 应用目录本身没有 .git，直接 cd 进去跑 git status 会报 not a git repository。
set -u

APP="${GIT_WORK_TREE:-/root/daily_stock_analysis}"
BARE="${GIT_DIR:-/root/daily_stock_analysis.git}"
CHANGED="${DSA_GATE_CHANGED:-}"
STRICT="${DSA_GATE_STRICT:-0}"
LABEL="${DSA_GATE_LABEL:-gate}"

export GIT_DIR="$BARE"
export GIT_WORK_TREE="$APP"

say() { echo "[gate:$LABEL] $*"; }

if [ ! -d "$APP" ] || [ ! -d "$BARE" ]; then
  say "无法访问工作区($APP)或裸库($BARE)，跳过检查（退出 3）"
  exit 3
fi
if ! command -v git >/dev/null 2>&1; then
  say "找不到 git，跳过检查（退出 3）"
  exit 3
fi

result=0

# ---- ① 本次部署改动的文件必须与 main 的 blob 一致 ----
if [ -n "$CHANGED" ]; then
  compared=0
  drifted=0
  for f in $CHANGED; do
    # 先看它是否存在于 main。不在 main 有两种正常情况，都不该硬失败：
    #   · 本次部署**删除**的文件（工作区里本就不该有）
    #   · 别人手工装上去的新文件（只存在于服务器，未入库）
    # 注意用 --verify --quiet：否则 git 会把参数原样回显，让上面第二种被误判成漂移。
    want=$(git rev-parse --verify --quiet "main:$f" 2>/dev/null || echo "")
    if [ -z "$want" ]; then
      continue
    fi
    if [ ! -f "$APP/$f" ]; then
      say "MISSING  $f（在 main 里但工作区没有：检出没落地？）"
      result=1
      continue
    fi
    work=$(git hash-object "$APP/$f" 2>/dev/null || echo "")
    compared=$((compared + 1))
    if [ "$work" != "$want" ]; then
      say "DRIFT    $f（工作区 ${work:-空} ≠ main ${want}）"
      drifted=$((drifted + 1))
      result=1
    fi
  done
  say "本次改动比对：$compared 个文件（其中 $drifted 个漂移）"
fi

# ---- ② 其它漂移：只报告。别人手工装的 WIP 文件是常态，不该拦住这次部署 ----
if status_lines=$(git status --porcelain 2>/dev/null); then
  modified=$(echo "$status_lines" | grep '^ M' || true)
  untracked_count=$(echo "$status_lines" | grep -c '^??' || true)
  if [ -n "$modified" ]; then
    say "注意：以下跟踪文件与 main 不一致（通常是别的会话手工装的 WIP）："
    echo "$modified" | head -20 | while read -r line; do say "  $line"; done
    if [ "$STRICT" = "1" ]; then result=2; fi
  fi
  say "未跟踪文件：${untracked_count} 个（备份/人工安装产物，不计入判定）"
else
  say "git status 不可用，只做了本次改动比对"
fi

case "$result" in
  0) say "通过" ;;
  1) say "不通过：本次部署的文件与 main 不一致" ;;
  2) say "不通过（严格模式）：存在与 main 不一致的跟踪文件" ;;
esac
exit "$result"
