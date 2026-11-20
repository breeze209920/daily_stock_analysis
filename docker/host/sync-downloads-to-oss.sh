#!/usr/bin/env bash
# ============================================================================
# 门户下载目录 → 阿里云 OSS 同步脚本（配合 CDN 回源，路径与 URL 保持一致）
#
# 【要解决的问题】
#   ECS 公网出带宽实测仅约 1~2 Mbps（≈0.2 MB/s），导致：
#     · RegMachine_Mobile.apk (81MB)  下载需 ~6.7 分钟
#     · 门户首屏 assets (6.5MB)        加载需 ~33 秒
#     · APP 更新包                     需数分钟
#   本脚本把下载目录同步到 OSS，CDN 回源 OSS，用户从边缘节点就近下载。
#
# 【为什么地址可以不变】
#   CDN 加速域名仍用 www.jiayiai.vip，OSS 对象 key 与 URL 路径一一对应：
#     用户请求 https://www.jiayiai.vip/download/RegMachine_Mobile.apk
#     CDN 回源 OSS 的 download/RegMachine_Mobile.apk
#   因此老版本客户端无需任何改动即可在线更新。
#
# 【用法】
#   export OSS_ENDPOINT=oss-cn-hongkong.aliyuncs.com
#   export OSS_BUCKET=jiayiai-download
#   export OSS_ACCESS_KEY_ID=LTAI...
#   export OSS_ACCESS_KEY_SECRET=...
#   chmod +x sync-downloads-to-oss.sh && ./sync-downloads-to-oss.sh
#
# 【可选环境变量】
#   LOCAL_DIR     本地目录（默认 /var/www/html/Download）
#   OSS_PREFIX    OSS 前缀（默认 download，必须与 URL 路径一致，勿随意改）
#   OSSUTIL_BIN   ossutil 可执行文件路径（默认 /usr/local/bin/ossutil64）
#   DRY_RUN       设为 1 只演练不上传
#
# 【建议】用只授权该 Bucket 读写权限的子账号 AK，勿用主账号 AK。
# ============================================================================

set -euo pipefail

LOCAL_DIR="${LOCAL_DIR:-/var/www/html/Download}"
OSS_PREFIX="${OSS_PREFIX:-download}"
OSSUTIL_BIN="${OSSUTIL_BIN:-/usr/local/bin/ossutil64}"
DRY_RUN="${DRY_RUN:-0}"

info()  { echo -e "\033[36m=== $* ===\033[0m"; }
ok()    { echo -e "  \033[32m[OK]\033[0m   $*"; }
warn()  { echo -e "  \033[33m[WARN]\033[0m $*"; }
fail()  { echo -e "  \033[31m[FAIL]\033[0m $*"; }

echo ""
echo "=============================================="
echo "  门户下载目录 → OSS 同步"
echo "=============================================="

# ---------------------------- 1. 校验配置 ----------------------------
info "1/5 校验配置与本地目录"

missing=()
[[ -z "${OSS_ENDPOINT:-}"          ]] && missing+=("OSS_ENDPOINT")
[[ -z "${OSS_BUCKET:-}"            ]] && missing+=("OSS_BUCKET")
[[ -z "${OSS_ACCESS_KEY_ID:-}"     ]] && missing+=("OSS_ACCESS_KEY_ID")
[[ -z "${OSS_ACCESS_KEY_SECRET:-}" ]] && missing+=("OSS_ACCESS_KEY_SECRET")
if [[ ${#missing[@]} -gt 0 ]]; then
  fail "缺少环境变量: ${missing[*]}"
  echo "        示例："
  echo "          export OSS_ENDPOINT=oss-cn-hongkong.aliyuncs.com"
  echo "          export OSS_BUCKET=jiayiai-download"
  echo "          export OSS_ACCESS_KEY_ID=LTAI..."
  echo "          export OSS_ACCESS_KEY_SECRET=..."
  exit 1
fi
ok "OSS 配置齐全 (bucket=$OSS_BUCKET, endpoint=$OSS_ENDPOINT)"

if [[ ! -d "$LOCAL_DIR" ]]; then
  fail "本地目录不存在: $LOCAL_DIR"
  exit 1
fi
local_size=$(du -sh "$LOCAL_DIR" 2>/dev/null | cut -f1)
file_count=$(find "$LOCAL_DIR" -type f | wc -l)
ok "本地目录: $LOCAL_DIR  (${file_count} 个文件, ${local_size})"

# ---------------------------- 2. 准备 ossutil ----------------------------
info "2/5 检查 ossutil"

if [[ ! -x "$OSSUTIL_BIN" ]]; then
  warn "未找到 $OSSUTIL_BIN，尝试从官方下载 ..."
  # 注意：ossutil 1.7.19 起改为「带版本号的 zip 包」，裸二进制路径仅在 1.7.18 及更早可用。
  #       这里按「裸二进制优先（下载即用、免解压）」顺序回退，任一成功即止。
  urls=(
    "https://gosspublic.alicdn.com/ossutil/1.7.18/ossutil64"
    "https://gosspublic.alicdn.com/ossutil/1.7.16/ossutil64"
    "https://gosspublic.alicdn.com/ossutil/1.7.14/ossutil64"
  )
  dl_ok=0
  for url in "${urls[@]}"; do
    echo "    尝试: $url"
    if command -v curl >/dev/null 2>&1; then
      if curl -fsSL "$url" -o "$OSSUTIL_BIN"; then dl_ok=1; break; fi
    elif command -v wget >/dev/null 2>&1; then
      if wget -q "$url" -O "$OSSUTIL_BIN"; then dl_ok=1; break; fi
    else
      fail "既没有 curl 也没有 wget，无法下载 ossutil"
      exit 1
    fi
  done
  if [[ "$dl_ok" -ne 1 ]]; then
    fail "所有下载地址均失败，请手动安装 ossutil 到 $OSSUTIL_BIN"
    exit 1
  fi
  chmod +x "$OSSUTIL_BIN"
fi
ok "ossutil: $OSSUTIL_BIN  ($("$OSSUTIL_BIN" --version 2>/dev/null | head -1))"

# ---------------------------- 3. 同步 ----------------------------
info "3/5 同步到 OSS"

OSS_ARGS=(
  -e "$OSS_ENDPOINT"
  -i "$OSS_ACCESS_KEY_ID"
  -k "$OSS_ACCESS_KEY_SECRET"
)

# --update：仅当本地文件更新或大小不一致时才上传，避免每次全量重传
# -r      ：递归目录
SYNC_CMD=("$OSSUTIL_BIN" cp -r --update "$LOCAL_DIR/" "oss://$OSS_BUCKET/$OSS_PREFIX/" "${OSS_ARGS[@]}")

# 预览将执行的命令（密钥打码）
preview=$(printf '%s ' "${SYNC_CMD[@]}" | sed "s/${OSS_ACCESS_KEY_SECRET}/***/g")
echo "  > $preview"

if [[ "$DRY_RUN" == "1" ]]; then
  warn "DRY_RUN=1，跳过实际上传"
else
  "${SYNC_CMD[@]}"
  ok "同步完成"
fi

# ---------------------------- 4. 清单核对 ----------------------------
info "4/5 关键文件核对（客户端依赖这些路径）"

for f in version.json mobile_version.json RegMachine_Mobile.apk; do
  if [[ -f "$LOCAL_DIR/$f" ]]; then
    sz=$(du -h "$LOCAL_DIR/$f" | cut -f1)
    ok "本地存在: $f (${sz})  ->  oss://$OSS_BUCKET/$OSS_PREFIX/$f"
  else
    warn "本地缺少: $f（若该文件确实需要分发，请检查）"
  fi
done

echo ""
echo "  ⚠ 注意：version.json / mobile_version.json 在 CDN 上必须配置为【不缓存】，"
echo "     否则客户端会一直读到旧版本号，导致在线更新失效。"

# ---------------------------- 5. 完成 ----------------------------
info "5/5 完成"
echo "  OSS 前缀    : oss://$OSS_BUCKET/$OSS_PREFIX/"
echo "  文件数      : ${file_count}"
echo "  总大小      : ${local_size}"
echo ""
echo "  下一步：在 CDN 上把 /download/ 路径的回源指向本 OSS Bucket，"
echo "          并保持加速域名为 www.jiayiai.vip（客户端地址不变，老版本无需改动）。"
echo ""
