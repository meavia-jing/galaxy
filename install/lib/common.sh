#!/usr/bin/env bash
# galaxy 部署公共函数（由 init.sh / *_deploy.sh / verify-deploy.sh source）。
# 口径：所有写操作都要可重复执行；失败即退出，不留下半套服务。
set -euo pipefail

APP_USER=${APP_USER:-galaxy}
APP_GROUP=${APP_GROUP:-galaxy}
SRC_DIR=${SRC_DIR:-/opt/galaxy}
RUN_DIR=${RUN_DIR:-/var/opt/galaxy}
DATA_DIR=${DATA_DIR:-/var/data/galaxy}
ENV_DIR=${ENV_DIR:-/etc/galaxy}
ENV_FILE=${ENV_FILE:-$ENV_DIR/galaxy.env}
BACKUP_DIR=${BACKUP_DIR:-/var/backups/galaxy}
LOG_DIR=${LOG_DIR:-/var/log/galaxy}
GUNICORN_HOST=${GUNICORN_HOST:-127.0.0.1}
GUNICORN_PORT=${GUNICORN_PORT:-8000}
ADMIN_ALLOWED_CIDRS=${ADMIN_ALLOWED_CIDRS:-127.0.0.1/32,::1/128}
ADMIN_USERNAME=${ADMIN_USERNAME:-admin}

log()  { printf '\n\033[1;34m== %s ==\033[0m\n' "$*"; }
ok()   { printf '  \033[1;32m[OK]\033[0m %s\n' "$*"; }
warn() { printf '  \033[1;33m[WARN]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[ERROR]\033[0m %s\n' "$*" >&2; exit 1; }

require_root() {
  [ "$(id -u)" -eq 0 ] || die "请用 root 执行（sudo bash $0 ...）"
}

require_ubuntu_2404() {
  [ -f /etc/os-release ] || die "缺少 /etc/os-release，无法识别系统"
  # shellcheck disable=SC1091
  . /etc/os-release
  [ "${ID:-}" = "ubuntu" ] || die "仅支持 Ubuntu，当前 ID=${ID:-unknown}"
  [ "${VERSION_ID:-}" = "24.04" ] || die "仅支持 Ubuntu 24.04，当前 ${VERSION_ID:-unknown}"
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "缺少命令：$1"
}

ensure_dirs() {
  mkdir -p "$RUN_DIR" "$DATA_DIR" "$ENV_DIR" "$BACKUP_DIR" "$LOG_DIR"
  # 运行态归 galaxy；上传目录让 Nginx（www-data）能只读遍历。
  chown -R "$APP_USER:$APP_GROUP" "$RUN_DIR"
  chown -R "$APP_USER:www-data" "$DATA_DIR"
  chmod 750 "$RUN_DIR" "$DATA_DIR"
  chmod 750 "$ENV_DIR"
  chown "$APP_USER:$APP_GROUP" "$ENV_DIR"
}

load_env() {
  [ -f "$ENV_FILE" ] || die "找不到环境文件 $ENV_FILE（先跑 init.sh 或首次部署脚本）"
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
  : "${DB_NAME:?环境文件缺少 DB_NAME}"
  : "${DB_USER:?环境文件缺少 DB_USER}"
  : "${DB_PASSWORD:?环境文件缺少 DB_PASSWORD}"
  DB_HOST=${DB_HOST:-127.0.0.1}
  DB_PORT=${DB_PORT:-3306}
}

# 首次部署时生成环境文件；已存在则复用（绝不覆盖已有密钥）。
ensure_env_file() {
  [ -n "${DOMAIN:-}" ] || die "缺少 DOMAIN"
  if [ -f "$ENV_FILE" ]; then
    ok "复用已有环境文件 $ENV_FILE"
    return 0
  fi
  local secret dbpass prev_umask
  secret=$(openssl rand -base64 48 | tr -d '\n')
  dbpass=$(openssl rand -hex 16)
  prev_umask=$(umask)
  umask 077
  cat > "$ENV_FILE" <<ENV
DJANGO_SETTINGS_MODULE=config.settings.production
DJANGO_SECRET_KEY=$secret
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=$DOMAIN,127.0.0.1,localhost
DJANGO_LOG_LEVEL=INFO

DB_ENGINE=mysql
DB_NAME=galaxy
DB_USER=galaxy
DB_PASSWORD=$dbpass
DB_HOST=127.0.0.1
DB_PORT=3306

CACHE_URL=redis://127.0.0.1:6379/1
CORS_ALLOWED_ORIGINS=https://$DOMAIN
CSRF_TRUSTED_ORIGINS=https://$DOMAIN
SECURE_SSL_REDIRECT=true
MEDIA_ROOT=$DATA_DIR
ENV
  umask "$prev_umask"
  chown "$APP_USER:$APP_GROUP" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  ok "已生成环境文件 $ENV_FILE（含随机密钥，权限 600）"
}

db_bootstrap() {
  require_cmd mariadb
  systemctl is-active --quiet mariadb || systemctl start mariadb
  load_env
  mariadb -uroot <<SQL
CREATE DATABASE IF NOT EXISTS \`$DB_NAME\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASSWORD';
ALTER USER '$DB_USER'@'localhost' IDENTIFIED BY '$DB_PASSWORD';
GRANT ALL PRIVILEGES ON \`$DB_NAME\`.* TO '$DB_USER'@'localhost';
FLUSH PRIVILEGES;
SQL
  ok "数据库 $DB_NAME / 用户 $DB_USER 就绪"
}

db_backup() {
  load_env
  require_cmd mariadb-dump
  mkdir -p "$BACKUP_DIR"
  local stamp sql cnf
  stamp=$(date +%Y%m%d-%H%M%S)
  sql="$BACKUP_DIR/$DB_NAME-$stamp.sql"
  cnf=$(mktemp)
  printf '[client]\nuser=%s\npassword=%s\nhost=%s\nport=%s\ndefault-character-set=utf8mb4\n' \
    "$DB_USER" "$DB_PASSWORD" "$DB_HOST" "$DB_PORT" > "$cnf"
  chmod 600 "$cnf"
  mariadb-dump --defaults-file="$cnf" --single-transaction --quick \
    --routines --triggers --default-character-set=utf8mb4 \
    --result-file="$sql" "$DB_NAME"
  rm -f "$cnf"
  [ "$(stat -c%s "$sql")" -ge 1024 ] || die "数据库备份过小，疑似失败：$sql"
  sha256sum "$sql" > "$sql.sha256"
  # 只保留最近 7 份
  ls -1t "$BACKUP_DIR"/"$DB_NAME"-*.sql 2>/dev/null | tail -n +8 | xargs -r rm -f
  ok "数据库已备份：$sql"
}

runtime_backup() {
  mkdir -p "$BACKUP_DIR"
  local stamp tar
  stamp=$(date +%Y%m%d-%H%M%S)
  tar="$BACKUP_DIR/runtime-$stamp.tar.gz"
  tar -czf "$tar" -C "$RUN_DIR" \
    --exclude=venv --exclude=node_modules --exclude=__pycache__ \
    --exclude=.pytest_cache --exclude=test-results \
    backend frontend install 2>/dev/null || true
  [ -s "$tar" ] || die "运行态备份失败：$tar"
  ls -1t "$BACKUP_DIR"/runtime-*.tar.gz 2>/dev/null | tail -n +6 | xargs -r rm -f
  ok "运行态已备份：$tar"
}

sync_code() {
  [ -d "$SRC_DIR/.git" ] || die "$SRC_DIR 不是 git 仓库"
  [ -f "$SRC_DIR/backend/requirements.txt" ] || die "$SRC_DIR 不像项目根目录"
  rsync -a --delete \
    --exclude '.git' --exclude 'venv' --exclude '.venv' \
    --exclude 'node_modules' --exclude '__pycache__' \
    --exclude '.pytest_cache' --exclude 'test-results' \
    --exclude 'frontend/dist' --exclude 'backend/staticfiles' \
    "$SRC_DIR"/ "$RUN_DIR"/
  chown -R "$APP_USER:$APP_GROUP" "$RUN_DIR"
  ok "源码已同步：$SRC_DIR → $RUN_DIR（$(git -C "$SRC_DIR" rev-parse --short HEAD)）"
}

python_setup() {
  [ -x "$RUN_DIR/venv/bin/python" ] || python3.12 -m venv "$RUN_DIR/venv"
  "$RUN_DIR/venv/bin/pip" install -q --upgrade pip
  "$RUN_DIR/venv/bin/pip" install -q -r "$RUN_DIR/backend/requirements.txt"
  # root 创建的 venv 默认属主是 root，Gunicorn 以 galaxy 运行会 203/EXEC；
  # 同时把目录补成可遍历，避免 umask 收紧时出现 700。
  chown -R "$APP_USER:$APP_GROUP" "$RUN_DIR/venv"
  chmod -R u+rwX,go+rX "$RUN_DIR/venv"
  ok "Python 依赖就绪：$("$RUN_DIR/venv/bin/python" -V 2>&1)"
}

frontend_build() {
  require_cmd npm
  ( cd "$RUN_DIR/frontend" && npm ci --silent && npm run build --silent )
  [ -f "$RUN_DIR/frontend/dist/index.html" ] || die "前端构建产物缺失：$RUN_DIR/frontend/dist/index.html"
  chown -R "$APP_USER:$APP_GROUP" "$RUN_DIR/frontend/dist"
  chmod -R u+rwX,go+rX "$RUN_DIR/frontend/dist"
  ok "前端已构建：$RUN_DIR/frontend/dist"
}

django_setup() {
  load_env
  ( cd "$RUN_DIR/backend" \
    && "$RUN_DIR/venv/bin/python" manage.py migrate --noinput \
    && "$RUN_DIR/venv/bin/python" manage.py collectstatic --noinput \
    && "$RUN_DIR/venv/bin/python" manage.py check --deploy )
  chown -R "$APP_USER:$APP_GROUP" "$RUN_DIR/backend/staticfiles"
  chmod -R u+rwX,go+rX "$RUN_DIR/backend/staticfiles"
  ok "迁移、静态文件与部署检查通过"
}

install_systemd_units() {
  local src="$SRC_DIR/install/systemd"
  local unit
  for unit in galaxy.service \
              galaxy-close-expired.service galaxy-close-expired.timer \
              galaxy-consume-notifications.service galaxy-consume-notifications.timer \
              galaxy-flush-expired-tokens.service galaxy-flush-expired-tokens.timer; do
    [ -f "$src/$unit" ] || die "缺少 systemd 单元：$src/$unit"
    install -m 644 "$src/$unit" "/etc/systemd/system/$unit"
  done
  systemctl daemon-reload
  systemctl enable galaxy >/dev/null 2>&1
  systemctl enable --now galaxy-close-expired.timer galaxy-consume-notifications.timer \
    galaxy-flush-expired-tokens.timer >/dev/null 2>&1
  ok "systemd 单元已安装并 enable（galaxy + 三条 timer）"
}

write_admin_allowlist() {
  mkdir -p /etc/nginx/snippets
  {
    echo "# generated by galaxy deploy script from ADMIN_ALLOWED_CIDRS"
    local cidr
    IFS=',' read -ra CIDRS <<< "$ADMIN_ALLOWED_CIDRS"
    for cidr in "${CIDRS[@]}"; do
      cidr=$(printf '%s' "$cidr" | xargs)
      [ -n "$cidr" ] && echo "allow $cidr;"
    done
    echo "deny all;"
  } > /etc/nginx/snippets/galaxy-admin-allowlist.conf
  if [ "$ADMIN_ALLOWED_CIDRS" = "127.0.0.1/32,::1/128" ]; then
    warn "ADMIN_ALLOWED_CIDRS 未配置，后台/文档仅本机可访问；远程运维请显式设置"
  fi
}

# install_nginx <test|prod>
install_nginx() {
  local env_name=$1
  local conf="$SRC_DIR/install/nginx/galaxy-$env_name.conf"
  [ -f "$conf" ] || die "缺少 Nginx 配置：$conf"
  write_admin_allowlist
  install -m 644 "$conf" "/etc/nginx/sites-available/galaxy-$env_name"
  # 同一台机器只保留一个 galaxy 站点，避免 limit_req_zone 重复定义。
  rm -f /etc/nginx/sites-enabled/galaxy-test /etc/nginx/sites-enabled/galaxy-prod
  ln -sfn "/etc/nginx/sites-available/galaxy-$env_name" "/etc/nginx/sites-enabled/galaxy-$env_name"
  rm -f /etc/nginx/sites-enabled/default
  nginx -t
  systemctl reload nginx
  ok "Nginx 站点已生效：galaxy-$env_name"
}

ensure_admin() {
  load_env
  local count password
  count=$( cd "$RUN_DIR/backend" \
    && "$RUN_DIR/venv/bin/python" manage.py shell -c \
      "from apps.accounts.models import User; print(User.objects.filter(role='admin').count())" \
    | tail -1 )
  if [ "${count:-0}" -gt 0 ]; then
    ok "已存在管理员账号，跳过创建（改密：manage.py changepassword <用户名>）"
    return 0
  fi
  local name_exists
  name_exists=$( cd "$RUN_DIR/backend" \
    && "$RUN_DIR/venv/bin/python" manage.py shell -c \
      "from apps.accounts.models import User; print(User.objects.filter(username='$ADMIN_USERNAME').exists())" \
    | tail -1 )
  [ "$name_exists" = "True" ] && die "用户名 $ADMIN_USERNAME 已存在但不是管理员，请手工处理后再部署"
  password=$(openssl rand -hex 8)
  ( cd "$RUN_DIR/backend" \
    && "$RUN_DIR/venv/bin/python" manage.py shell -c "
from apps.accounts.models import User
u = User(username='$ADMIN_USERNAME', nickname='管理员', role='admin', is_staff=True, is_superuser=True)
u.set_password('$password')
u.save()
print('created')
" >/dev/null )
  prev_umask=$(umask)
  umask 077
  cat > /root/galaxy-admin-initial.txt <<TXT
管理员用户名：$ADMIN_USERNAME
初始密码：$password
说明：首次部署生成，请登录后立即修改；改密命令：
  cd $RUN_DIR/backend && $RUN_DIR/venv/bin/python manage.py changepassword $ADMIN_USERNAME
TXT
  umask "$prev_umask"
  chmod 600 /root/galaxy-admin-initial.txt
  ok "已创建管理员 $ADMIN_USERNAME（密码见 /root/galaxy-admin-initial.txt）"
}

health_check() {
  local i code
  # 生产配置强制 HTTPS：直连 127.0.0.1:8000 必须带上 Nginx 的转发头，
  # 否则 SECURE_SSL_REDIRECT 会把探针 301 到 https，脚本误判为未就绪。
  for i in $(seq 1 60); do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 \
      -H 'X-Forwarded-Proto: https' \
      "http://$GUNICORN_HOST:$GUNICORN_PORT/health/live/" || true)
    [ "$code" = "200" ] || { sleep 1; continue; }
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 \
      -H 'X-Forwarded-Proto: https' \
      "http://$GUNICORN_HOST:$GUNICORN_PORT/health/ready/" || true)
    [ "$code" = "200" ] && { ok "健康检查通过（live/ready = 200）"; return 0; }
    sleep 1
  done
  warn "健康检查未通过：live/ready 未在 60s 内返回 200（journalctl -u galaxy -n 50）"
  return 1
}
print_ops_info() {
  local domain=$1
  printf '\n\033[1;32m部署完成\033[0m\n'
  cat <<INFO
  访问地址   : https://$domain/
  后台       : https://$domain/admin/（需 ADMIN_ALLOWED_CIDRS 放行）
  API 文档   : https://$domain/api/docs/（员工登录后）
  管理员账号 : 见 /root/galaxy-admin-initial.txt（仅首次部署生成）

  服务管理   : systemctl status|start|stop|restart galaxy
  服务日志   : journalctl -u galaxy -f
  定时任务   : systemctl list-timers 'galaxy-*'
  部署日志   : $LOG_DIR/deploy-*.log

  更新部署   : sudo bash $SRC_DIR/install/test_deploy.sh   # 生产用 pro_deploy.sh
  部署验证   : sudo bash $SRC_DIR/install/verify-deploy.sh $domain
  数据库备份 : 生产部署脚本会自动备份到 $BACKUP_DIR
  证书       : /etc/nginx/ssl/galaxy.pem|key（到期前替换后 systemctl reload nginx）
INFO
}
