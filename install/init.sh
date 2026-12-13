#!/usr/bin/env bash
# galaxy 全新服务器环境初始化（一次性）。
#
#   用法（root）：
#     sudo bash install/init.sh
#
# 只做「机器级」准备：检查 Ubuntu 24.04、安装依赖、建运行用户与目录、
# 启动数据库/缓存/Nginx、校验证书。**不碰应用代码与数据库结构**。
# 之后的每次更新都用 install/test_deploy.sh 或 install/pro_deploy.sh。
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"

LOG_FILE="$LOG_DIR/init-$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$LOG_DIR"
# shellcheck disable=SC2094
exec > >(tee -a "$LOG_FILE") 2>&1

log "1/6 系统与权限检查"
require_root
require_ubuntu_2404
ok "$(. /etc/os-release && echo "$PRETTY_NAME")"

log "2/6 安装系统依赖"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  ca-certificates curl gnupg git rsync openssl \
  nginx mariadb-server mariadb-client redis-server \
  python3.12 python3.12-venv python3-dev build-essential

# Node 22：用官方 apt 源（固定主版本，避免 Ubuntu 自带 node 18 构建失败）。
if ! command -v node >/dev/null 2>&1 || [ "$(node -v | sed 's/^v//' | cut -d. -f1)" != "22" ]; then
  log "2b 安装 Node 22（NodeSource apt 源）"
  install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
    | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg
  echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_22.x nodistro main" \
    > /etc/apt/sources.list.d/nodesource.list
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends nodejs
fi

log "3/6 版本核对"
[ "$(node -v | sed 's/^v//' | cut -d. -f1)" = "22" ] || die "Node 版本不是 22：$(node -v)"
ok "git        $(git --version | awk '{print $3}')"
ok "nginx      $(nginx -v 2>&1 | awk -F/ '{print $2}')"
ok "mariadb    $(mariadb --version | awk '{print $5}')"
ok "redis      $(redis-server -v | awk '{print $3}')"
ok "python     $(python3.12 -V 2>&1)"
ok "node       $(node -v)"
ok "npm        $(npm -v)"

log "4/6 运行用户与目录"
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --shell /usr/sbin/nologin "$APP_USER"
  ok "已创建系统用户 $APP_USER"
else
  ok "系统用户 $APP_USER 已存在"
fi
[ -d "$SRC_DIR" ] || mkdir -p "$SRC_DIR"
chown root:"$APP_GROUP" "$SRC_DIR"
chmod 755 "$SRC_DIR"
ensure_dirs
ok "目录就绪：$SRC_DIR / $RUN_DIR / $DATA_DIR / $ENV_DIR / $BACKUP_DIR"

log "5/6 依赖服务"
systemctl enable --now mariadb >/dev/null 2>&1
systemctl enable --now redis-server >/dev/null 2>&1
systemctl enable --now nginx >/dev/null 2>&1
systemctl is-active --quiet mariadb || die "mariadb 未启动"
systemctl is-active --quiet redis-server || die "redis-server 未启动"
systemctl is-active --quiet nginx || die "nginx 未启动"
ok "mariadb / redis-server / nginx 均已 enable 并运行"

log "6/6 HTTPS 证书检查"
CERT=/etc/nginx/ssl/galaxy.pem
KEY=/etc/nginx/ssl/galaxy.key
if [ -f "$CERT" ] && [ -f "$KEY" ]; then
  openssl x509 -in "$CERT" -noout -subject -dates
  if openssl x509 -in "$CERT" -noout -checkend 2592000 >/dev/null 2>&1; then
    ok "证书 30 天内不会过期"
  else
    warn "证书将在 30 天内过期，请尽快替换 /etc/nginx/ssl/galaxy.pem|key"
  fi
else
  warn "未找到 $CERT / $KEY：请先把证书放好，否则部署时 nginx -t 会失败"
fi

printf '\n\033[1;32m环境初始化完成\033[0m\n'
cat <<INFO
  日志        : $LOG_FILE
  源码目录    : $SRC_DIR（git 仓库，开发推送到这里）
  运行目录    : $RUN_DIR
  上传目录    : $DATA_DIR
  环境文件    : $ENV_FILE（首次部署时自动生成）

下一步：
  1) 确认 /opt/galaxy 已 clone 并收到代码；
  2) 测试机执行：sudo bash $SRC_DIR/install/test_deploy.sh
     生产机执行：sudo bash $SRC_DIR/install/pro_deploy.sh
  3) 可选：在测试机执行 sudo bash $SRC_DIR/install/verify-deploy.sh galaxytest.kubeset.cn
INFO
