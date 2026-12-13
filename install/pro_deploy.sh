#!/usr/bin/env bash
# galaxy 生产环境一键部署 / 更新（带确认与备份）。
#
#   用法（root）：
#     sudo bash install/pro_deploy.sh
#   无人值守（明确知晓风险时）：
#     FORCE=1 sudo -E bash install/pro_deploy.sh
#
# 与 test_deploy.sh 的差别：域名固定 www.kubeset.cn、部署前二次确认、
# 自动备份数据库与上一版运行态、失败时打印回滚步骤；不写入演示数据。
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"

DOMAIN=${DOMAIN:-www.kubeset.cn}
LOG_FILE="$LOG_DIR/deploy-prod-$(date +%Y%m%d-%H%M%S).log"
mkdir -p "$LOG_DIR"
# shellcheck disable=SC2094
exec > >(tee -a "$LOG_FILE") 2>&1

log "0/7 生产部署确认"
require_root
require_ubuntu_2404
echo "即将部署到生产环境：https://$DOMAIN"
echo "源码：$SRC_DIR  运行目录：$RUN_DIR  数据目录：$DATA_DIR"
if [ "${FORCE:-0}" != "1" ]; then
  printf '确认继续请输入 YES：'
  read -r ANSWER
  [ "$ANSWER" = "YES" ] || die "已取消"
fi

log "1/7 预检"
[ -d "$SRC_DIR/.git" ] || die "$SRC_DIR 不是 git 仓库"
[ -f "$SRC_DIR/backend/requirements.txt" ] || die "$SRC_DIR 不像项目根目录"
[ -f /etc/nginx/ssl/galaxy.pem ] && [ -f /etc/nginx/ssl/galaxy.key ] \
  || die "缺少证书 /etc/nginx/ssl/galaxy.pem|key"
for c in rsync curl npm git nginx mariadb mariadb-dump; do require_cmd "$c"; done
ok "预检通过（域名为 $DOMAIN）"

log "2/7 环境文件、数据库与备份"
ensure_dirs
ensure_env_file
load_env
if [ -f "$RUN_DIR/backend/manage.py" ]; then
  db_bootstrap
  db_backup
  runtime_backup
else
  warn "首次部署，跳过数据库与运行态备份"
  db_bootstrap
fi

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
install_nginx prod

log "7/7 管理员账号与健康检查"
ensure_admin
systemctl is-active --quiet galaxy || die "galaxy.service 未运行"
if ! health_check; then
  warn "部署后健康检查失败，请按下面顺序回滚："
  cat <<EOF
  1) 切回上一提交：git -C $SRC_DIR log --oneline -3 && git -C $SRC_DIR checkout <上一提交>
  2) 重新部署：    sudo bash $HERE/pro_deploy.sh
  3) 如需恢复数据库（最近备份在 $BACKUP_DIR）：
     systemctl stop galaxy
     mariadb -uroot "$DB_NAME" < $BACKUP_DIR/$DB_NAME-<时间戳>.sql
     systemctl start galaxy
EOF
  die "生产部署未通过健康检查"
fi

print_ops_info "$DOMAIN"
echo "  部署日志   : $LOG_FILE"
