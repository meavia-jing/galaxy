#!/usr/bin/env bash
# galaxy 测试环境一键部署 / 更新。
#
#   用法（root）：
#     sudo bash install/test_deploy.sh
#   可覆盖的变量：
#     DOMAIN=galaxytest.kubeset.cn ADMIN_ALLOWED_CIDRS=203.0.113.0/24,127.0.0.1/32 \
#     SEED_DEMO=1 bash install/test_deploy.sh
#
# 流程：预检 → 环境文件/数据库 → 同步源码 → Python/前端 → 迁移/静态
#       → systemd/Nginx → 管理员 → 健康检查 → 打印运维信息。
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"

DOMAIN=${DOMAIN:-galaxytest.kubeset.cn}
LOG_FILE="$LOG_DIR/deploy-test-$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$LOG_DIR"
# shellcheck disable=SC2094
exec > >(tee -a "$LOG_FILE") 2>&1

log "1/7 预检"
require_root
require_ubuntu_2404
[ -d "$SRC_DIR/.git" ] || die "$SRC_DIR 不是 git 仓库（源码应由开发推送至此）"
[ -f "$SRC_DIR/backend/requirements.txt" ] || die "$SRC_DIR 不像项目根目录"
[ -f /etc/nginx/ssl/galaxy.pem ] && [ -f /etc/nginx/ssl/galaxy.key ] \
  || die "缺少证书 /etc/nginx/ssl/galaxy.pem|key"
for c in rsync curl npm git nginx mariadb; do require_cmd "$c"; done
ok "预检通过（域名为 $DOMAIN）"

log "2/7 环境文件与数据库"
ensure_dirs
ensure_env_file
db_bootstrap

log "3/7 同步源码"
sync_code

log "4/7 Python 依赖与前端构建"
python_setup
frontend_build

log "5/7 数据库迁移、静态文件与部署检查"
django_setup

log "6/7 systemd 与 Nginx"
install_systemd_units
systemctl restart galaxy
install_nginx test

log "7/7 管理员账号与健康检查"
ensure_admin
systemctl is-active --quiet galaxy || die "galaxy.service 未运行"
health_check || die "健康检查失败，请查看：journalctl -u galaxy -n 50"

if [ "${SEED_DEMO:-0}" = "1" ]; then
  log "附加：写入演示数据（仅测试环境）"
  ( cd "$RUN_DIR/backend" && "$RUN_DIR/venv/bin/python" manage.py seed_demo )
fi

print_ops_info "$DOMAIN"
echo "  部署日志   : $LOG_FILE"
