#!/bin/bash
set -euo pipefail

# ============================================
# Linux 服务器全面优化脚本
# 适用: Ubuntu 20.04+/Debian 11+/CentOS 7+/AlmaLinux/Rocky Linux
# 功能: 虚拟内存配置、系统优化、安全加固、网络调优、磁盘优化、日志监控
# ============================================

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
NC='\033[0m'

LOG_FILE="/var/log/server-optimize-$(date +%Y%m%d-%H%M%S).log"
BACKUP_DIR="/root/server-backup-$(date +%Y%m%d-%H%M%S)"

# 需要 root 权限
if [[ $EUID -ne 0 ]]; then
    echo -e "${RED}错误: 此脚本需要 root 权限运行${NC}"
    exit 1
fi

mkdir -p "$BACKUP_DIR"
exec > >(tee -a "$LOG_FILE")
exec 2>&1

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}  Linux 服务器全面优化脚本${NC}"
echo -e "${BLUE}========================================${NC}"
echo -e "${CYAN}日志文件: $LOG_FILE${NC}"
echo -e "${CYAN}备份目录: $BACKUP_DIR${NC}"
echo ""

# 检测发行版
OS=""
if [[ -f /etc/os-release ]]; then
    . /etc/os-release
    OS=$ID
fi

echo -e "${BLUE}[INFO]${NC} 检测到操作系统: $OS"

# ============================================
# 1. 虚拟内存配置 (Swap >= 2GB)
# ============================================
echo -e "\n${BLUE}[1/8] 虚拟内存配置${NC}"

CURRENT_SWAP=$(free -m | awk '/^Swap:/{print $2}')
echo -e "${CYAN}当前 Swap 大小: ${CURRENT_SWAP}MB${NC}"

if [[ "$CURRENT_SWAP" -lt 2048 ]]; then
    NEEDED=$((2048 - CURRENT_SWAP))
    SWAPFILE="/swapfile"

    if [[ -f "$SWAPFILE" ]]; then
        echo -e "${YELLOW}发现已有 swapfile，正在扩展...${NC}"
        swapoff "$SWAPFILE" 2>/dev/null || true
    fi

    echo -e "${CYAN}创建 ${NEEDED}MB 交换文件...${NC}"
    fallocate -l "${NEEDED}M" "$SWAPFILE" 2>/dev/null || dd if=/dev/zero of="$SWAPFILE" bs=1M count="$NEEDED"
    chmod 600 "$SWAPFILE"
    mkswap "$SWAPFILE"
    swapon "$SWAPFILE"

    if ! grep -q "^$SWAPFILE " /etc/fstab; then
        echo "$SWAPFILE none swap sw 0 0" >> /etc/fstab
    fi

    # 调整 swappiness 和 vfs_cache_pressure
    SYSCTL_CONF="/etc/sysctl.d/99-swap.conf"
    cat > "$SYSCTL_CONF" << 'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
EOF
    sysctl -p "$SYSCTL_CONF"

    NEW_SWAP=$(free -m | awk '/^Swap:/{print $2}')
    echo -e "${GREEN}Swap 配置完成: ${NEW_SWAP}MB${NC}"
else
    echo -e "${GREEN}当前 Swap 已满足 >= 2GB 要求${NC}"
fi

# ============================================
# 2. 系统资源分配优化
# ============================================
echo -e "\n${BLUE}[2/8] 系统资源分配优化${NC}"

# 备份原配置
cp /etc/sysctl.conf "$BACKUP_DIR/sysctl.conf.bak" 2>/dev/null || true

cat > /etc/sysctl.d/99-server-optimize.conf << 'EOF'
# ===== 内存管理 =====
vm.swappiness=10
vm.dirty_ratio=15
vm.dirty_background_ratio=5
vm.overcommit_memory=1
vm.overcommit_ratio=80

# ===== 文件描述符与进程 =====
fs.file-max=2097152
fs.nr_open=2097152
kernel.pid_max=65536
kernel.threads-max=65536

# ===== 内核调度 =====
kernel.sched_migration_cost_ns=5000000
kernel.sched_autogroup_enabled=0
EOF

# 根据内存大小调整
TOTAL_MEM_KB=$(grep MemTotal /proc/meminfo | awk '{print $2}')
TOTAL_MEM_GB=$((TOTAL_MEM_KB / 1024 / 1024))

echo -e "${CYAN}系统内存: ${TOTAL_MEM_GB}GB${NC}"

if [[ $TOTAL_MEM_GB -le 4 ]]; then
    echo -e "${YELLOW}内存 <= 4GB，调整内存保留策略${NC}"
    echo "vm.min_free_kbytes=65536" >> /etc/sysctl.d/99-server-optimize.conf
elif [[ $TOTAL_MEM_GB -ge 16 ]]; then
    echo -e "${CYAN}内存 >= 16GB，启用大页支持${NC}"
    echo "vm.nr_hugepages=64" >> /etc/sysctl.d/99-server-optimize.conf
fi

sysctl -p /etc/sysctl.d/99-server-optimize.conf

# limits.conf 优化
cp /etc/security/limits.conf "$BACKUP_DIR/limits.conf.bak" 2>/dev/null || true

cat >> /etc/security/limits.conf << 'EOF'

# 服务器优化配置
*    soft    nofile    1048576
*    hard    nofile    1048576
*    soft    nproc     65536
*    hard    nproc     65536
*    soft    memlock   unlimited
*    hard    memlock   unlimited
root soft    nofile    1048576
root hard    nofile    1048576
EOF

echo -e "${GREEN}系统资源分配优化完成${NC}"

# ============================================
# 3. 进程管理优化
# ============================================
echo -e "\n${BLUE}[3/8] 进程管理优化${NC}"

# systemd 系统限制
mkdir -p /etc/systemd/system.conf.d/
cat > /etc/systemd/system.conf.d/limits.conf << 'EOF'
[Manager]
DefaultLimitNOFILE=1048576
DefaultLimitNPROC=65536
EOF

# 核心转储控制
cat > /etc/security/limits.d/99-disable-coredump.conf << 'EOF'
* soft core 0
* hard core 0
EOF

echo "kernel.core_pattern=/dev/null" >> /etc/sysctl.d/99-server-optimize.conf
sysctl -w kernel.core_pattern=/dev/null

systemctl daemon-reload 2>/dev/null || true

echo -e "${GREEN}进程管理优化完成${NC}"

# ============================================
# 4. 网络性能调优
# ============================================
echo -e "\n${BLUE}[4/8] 网络性能调优${NC}"

cat > /etc/sysctl.d/99-network-tune.conf << 'EOF'
# ===== TCP 连接优化 =====
net.ipv4.tcp_max_tw_buckets=6000
net.ipv4.tcp_max_syn_backlog=65536
net.ipv4.tcp_synack_retries=2
net.ipv4.tcp_syn_retries=2
net.ipv4.tcp_fin_timeout=15
net.ipv4.tcp_keepalive_time=1200
net.ipv4.tcp_keepalive_probes=5
net.ipv4.tcp_keepalive_intvl=15

# ===== 连接追踪与重用 =====
net.ipv4.tcp_tw_reuse=1
net.ipv4.tcp_timestamps=1
net.ipv4.tcp_fastopen=3
net.ipv4.tcp_no_metrics_save=1

# ===== 缓冲区调优 =====
net.core.rmem_max=16777216
net.core.wmem_max=16777216
net.core.rmem_default=262144
net.core.wmem_default=262144
net.core.netdev_max_backlog=65536
net.ipv4.tcp_rmem=4096 87380 16777216
net.ipv4.tcp_wmem=4096 65536 16777216
net.ipv4.tcp_mtu_probing=1

# ===== 连接数优化 =====
net.ipv4.ip_local_port_range=1024 65535
net.ipv4.tcp_max_orphans=262144

# ===== 拥塞控制算法 =====
net.ipv4.tcp_congestion_control=bbr
net.core.default_qdisc=fq

# ===== IP 转发与路由 =====
net.ipv4.ip_forward=0
net.ipv4.conf.all.route_localnet=0

# ===== IPv6 优化 (如需禁用可取消注释) =====
# net.ipv6.conf.all.disable_ipv6=1
# net.ipv6.conf.default.disable_ipv6=1
EOF

# 确保 BBR 可用
if modprobe tcp_bbr 2>/dev/null; then
    echo -e "${GREEN}BBR 拥塞控制算法已启用${NC}"
else
    echo -e "${YELLOW}BBR 模块不可用，使用默认算法${NC}"
    sed -i 's/tcp_congestion_control=bbr/tcp_congestion_control=cubic/' /etc/sysctl.d/99-network-tune.conf
    sed -i 's/default_qdisc=fq/default_qdisc=pfifo_fast/' /etc/sysctl.d/99-network-tune.conf
fi

sysctl -p /etc/sysctl.d/99-network-tune.conf || true

echo -e "${GREEN}网络性能调优完成${NC}"

# ============================================
# 5. 安全配置加固
# ============================================
echo -e "\n${BLUE}[5/8] 安全配置加固${NC}"

cat > /etc/sysctl.d/99-security.conf << 'EOF'
# ===== SYN Flood 防护 =====
net.ipv4.tcp_syncookies=1

# ===== ICMP 重定向防护 =====
net.ipv4.conf.all.accept_redirects=0
net.ipv4.conf.default.accept_redirects=0
net.ipv4.conf.all.send_redirects=0
net.ipv4.conf.default.send_redirects=0
net.ipv6.conf.all.accept_redirects=0
net.ipv6.conf.default.accept_redirects=0

# ===== 源路由防护 =====
net.ipv4.conf.all.accept_source_route=0
net.ipv4.conf.default.accept_source_route=0

# ===== 反向路径过滤 =====
net.ipv4.conf.all.rp_filter=1
net.ipv4.conf.default.rp_filter=1

# ===== ARP 防护 =====
net.ipv4.conf.all.arp_ignore=1
net.ipv4.conf.all.arp_announce=2

# ===== 广播与日志 =====
net.ipv4.icmp_echo_ignore_broadcasts=1
net.ipv4.icmp_ignore_bogus_error_responses=1
kernel.sysrq=0
kernel.printk=3 3 3 3

# ===== 内核指针暴露防护 =====
kernel.kptr_restrict=2
kernel.dmesg_restrict=1
EOF

sysctl -p /etc/sysctl.d/99-security.conf

# SSH 加固
if [[ -f /etc/ssh/sshd_config ]]; then
    cp /etc/ssh/sshd_config "$BACKUP_DIR/sshd_config.bak"

    # 使用安全的 sed 修改
    sed -i 's/^#*\s*PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
    sed -i 's/^#*\s*PasswordAuthentication.*/PasswordAuthentication no/' /etc/ssh/sshd_config
    sed -i 's/^#*\s*X11Forwarding.*/X11Forwarding no/' /etc/ssh/sshd_config
    sed -i 's/^#*\s*MaxAuthTries.*/MaxAuthTries 3/' /etc/ssh/sshd_config
    sed -i 's/^#*\s*ClientAliveInterval.*/ClientAliveInterval 300/' /etc/ssh/sshd_config
    sed -i 's/^#*\s*ClientAliveCountMax.*/ClientAliveCountMax 2/' /etc/ssh/sshd_config

    if ! grep -q "^AllowUsers" /etc/ssh/sshd_config; then
        echo -e "${YELLOW}SSH: 建议手动配置 AllowUsers 限制登录用户${NC}"
    fi

    systemctl restart sshd 2>/dev/null || service ssh restart 2>/dev/null || true
    echo -e "${GREEN}SSH 配置加固完成${NC}"
else
    echo -e "${YELLOW}未找到 sshd_config，跳过 SSH 加固${NC}"
fi

# 防火墙基础配置 (UFW/Firewalld)
if command -v ufw &>/dev/null; then
    echo -e "${CYAN}配置 UFW 防火墙...${NC}"
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow ssh
    ufw allow http
    ufw allow https
    ufw --force enable 2>/dev/null || true
    echo -e "${GREEN}UFW 防火墙已启用${NC}"
elif command -v firewall-cmd &>/dev/null; then
    echo -e "${CYAN}配置 Firewalld...${NC}"
    firewall-cmd --permanent --add-service=ssh 2>/dev/null || true
    firewall-cmd --permanent --add-service=http 2>/dev/null || true
    firewall-cmd --permanent --add-service=https 2>/dev/null || true
    firewall-cmd --reload 2>/dev/null || true
    echo -e "${GREEN}Firewalld 已配置${NC}"
else
    echo -e "${YELLOW}未检测到 UFW/Firewalld，请手动配置防火墙规则${NC}"
fi

# 移除 SUID 危险程序 (可选，安全加固)
for binary in /usr/bin/rcp /usr/bin/rlogin /usr/bin/rsh /usr/libexec/uucp/uusend /usr/sbin/uuidd; do
    if [[ -f "$binary" ]]; then
        chmod u-s "$binary" 2>/dev/null || true
    fi
done

echo -e "${GREEN}安全配置加固完成${NC}"

# ============================================
# 6. 服务启动项管理
# ============================================
echo -e "\n${BLUE}[6/8] 服务启动项管理${NC}"

# 常见的非必要服务
UNNECESSARY_SERVICES=(
    "bluetooth"
    "cups"
    "avahi-daemon"
    "ModemManager"
    "wpa_supplicant"
    "snapd"
    "snapd.socket"
    "snapd.seeded"
    "snapd.autoimport"
)

for svc in "${UNNECESSARY_SERVICES[@]}"; do
    if systemctl list-unit-files --type=service | grep -q "^${svc}.service"; then
        systemctl stop "$svc" 2>/dev/null || true
        systemctl disable "$svc" 2>/dev/null || true
        echo -e "${CYAN}已禁用服务: $svc${NC}"
    fi
done

# 清理旧内核 (保留当前和上一个)
if command -v dpkg &>/dev/null; then
    CURRENT_KERNEL=$(uname -r)
    echo -e "${CYAN}当前内核: $CURRENT_KERNEL${NC}"
    # 自动清理 (可选)
    # apt-get autoremove --purge -y 2>/dev/null || true
fi

echo -e "${GREEN}服务启动项管理完成${NC}"

# ============================================
# 7. 磁盘 I/O 性能提升
# ============================================
echo -e "\n${BLUE}[7/8] 磁盘 I/O 性能提升${NC}"

# I/O 调度器优化 (SSD/MQ)
for disk in /sys/block/sd* /sys/block/nvme* /sys/block/xvd* /sys/block/vd*; do
    if [[ -d "$disk" ]]; then
        DISK_NAME=$(basename "$disk")
        # 检测是否为 SSD
        ROTATIONAL=$(cat "$disk/queue/rotational" 2>/dev/null || echo "1")

        if [[ "$ROTATIONAL" == "0" ]]; then
            echo "none" > "$disk/queue/scheduler" 2>/dev/null || echo "mq-deadline" > "$disk/queue/scheduler" 2>/dev/null || true
            echo 2 > "$disk/queue/iosched/fifo_batch" 2>/dev/null || true
            echo -e "${CYAN}SSD 磁盘 $DISK_NAME 已优化调度器${NC}"
        else
            echo "deadline" > "$disk/queue/scheduler" 2>/dev/null || echo "mq-deadline" > "$disk/queue/scheduler" 2>/dev/null || true
            echo -e "${CYAN}HDD 磁盘 $DISK_NAME 已优化调度器${NC}"
        fi

        # 增大队列深度
        echo 1024 > "$disk/queue/nr_requests" 2>/dev/null || true
    fi
done

# 启用 fstrim (SSD 定期修剪)
if [[ -f /etc/cron.weekly/fstrim ]]; then
    chmod +x /etc/cron.weekly/fstrim 2>/dev/null || true
fi

# 禁用文件访问时间记录 (atime)
if grep -q "relatime" /etc/fstab; then
    echo -e "${CYAN}fstab 已包含 relatime 优化${NC}"
else
    echo -e "${YELLOW}建议将 /etc/fstab 中的 defaults 改为 noatime,errors=remount-ro${NC}"
fi

# 清理缓存优化
echo -e "${GREEN}磁盘 I/O 性能提升完成${NC}"

# ============================================
# 8. 系统日志监控机制完善
# ============================================
echo -e "\n${BLUE}[8/8] 系统日志监控机制完善${NC}"

# rsyslog 优化
if [[ -d /etc/rsyslog.d ]]; then
    cat > /etc/rsyslog.d/99-server-monitor.conf << 'EOF'
# 服务器关键日志监控配置
# 记录所有认证相关日志
auth,authpriv.*                 /var/log/auth-monitor.log
# 记录内核消息
kern.*                          /var/log/kernel-monitor.log
# 记录所有错误级别日志
*.err                           /var/log/errors-monitor.log
EOF

    systemctl restart rsyslog 2>/dev/null || true
    echo -e "${GREEN}rsyslog 监控配置已更新${NC}"
fi

# logrotate 配置优化
cat > /etc/logrotate.d/server-optimize << 'EOF'
/var/log/auth-monitor.log
/var/log/kernel-monitor.log
/var/log/errors-monitor.log
{
    daily
    rotate 30
    compress
    delaycompress
    missingok
    notifempty
    create 0640 syslog adm
    sharedscripts
    postrotate
        /usr/lib/rsyslog/rsyslog-rotate > /dev/null 2>&1 || true
    endscript
}
EOF

# 系统日志大小限制
if [[ -f /etc/systemd/journald.conf ]]; then
    cp /etc/systemd/journald.conf "$BACKUP_DIR/journald.conf.bak"
    sed -i 's/^#*\s*SystemMaxUse=.*/SystemMaxUse=500M/' /etc/systemd/journald.conf
    sed -i 's/^#*\s*MaxFileSec=.*/MaxFileSec=1week/' /etc/systemd/journald.conf
    systemctl restart systemd-journald 2>/dev/null || true
    echo -e "${GREEN}journald 日志大小已限制为 500MB${NC}"
fi

# 安装/配置 auditd (审计)
if command -v auditd &>/dev/null; then
    systemctl enable auditd 2>/dev/null || true
    systemctl start auditd 2>/dev/null || true
    echo -e "${GREEN}auditd 审计服务已启用${NC}"
else
    echo -e "${YELLOW}auditd 未安装，建议安装: apt install auditd / yum install audit${NC}"
fi

echo -e "${GREEN}系统日志监控机制完善完成${NC}"

# ============================================
# 最终汇总
# ============================================
echo -e "\n${GREEN}========================================${NC}"
echo -e "${GREEN}  服务器优化全部完成!${NC}"
echo -e "${GREEN}========================================${NC}"
echo -e "${CYAN}日志文件: $LOG_FILE${NC}"
echo -e "${CYAN}备份目录: $BACKUP_DIR${NC}"
echo ""
echo -e "${YELLOW}重要提示:${NC}"
echo -e "  1. SSH 已禁用密码登录和 Root 直接登录，请确保已配置密钥认证"
echo -e "  2. 防火墙已启用，仅开放 SSH/HTTP/HTTPS"
echo -e "  3. 所有内核参数将在重启后生效，建议立即重启服务器"
echo -e "  4. 建议定期检查日志: tail -f /var/log/errors-monitor.log"
echo ""
echo -e "${BLUE}建议执行的后续操作:${NC}"
echo -e "  reboot                                # 重启以完全生效"
echo -e "  sysctl -a | grep -E 'swappiness|file-max|tcp_congestion_control'  # 验证参数"
echo -e "  free -h                               # 验证 Swap 配置"
