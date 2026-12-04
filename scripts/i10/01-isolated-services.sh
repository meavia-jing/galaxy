#!/usr/bin/env bash
# I10-T04 演练环境：用户态独立实例（不碰系统 mariadb/redis/nginx，不需要 sudo）
#   MariaDB 3307 + datadir ~/srv/shop/shared/mysql-data
#   Redis   6380
# 幂等：可重复执行。
set -euo pipefail

ROOT="${HOME}/srv/shop"
DB_PORT=3307
REDIS_PORT=6380
DB_PASS="i10-rehearsal-pass"

mkdir -p "${ROOT}"/{releases,shared,logs,nginx/logs}

if [ ! -d "${ROOT}/shared/mysql-data/mysql" ]; then
  echo "[init] mariadb-install-db -> ${ROOT}/shared/mysql-data"
  mariadb-install-db --no-defaults --basedir=/usr \
    --datadir="${ROOT}/shared/mysql-data" \
    --auth-root-authentication-method=normal \
    > "${ROOT}/logs/mariadb-install.log" 2>&1
fi

if ! mariadb-admin -h127.0.0.1 -P"${DB_PORT}" -u root ping >/dev/null 2>&1; then
  echo "[start] mariadbd :${DB_PORT}"
  nohup mariadbd --no-defaults --basedir=/usr \
    --datadir="${ROOT}/shared/mysql-data" \
    --port="${DB_PORT}" --bind-address=127.0.0.1 \
    --socket="${ROOT}/shared/mysql.sock" \
    --pid-file="${ROOT}/shared/mysql.pid" \
    --log-error="${ROOT}/logs/mysql-error.log" \
    > "${ROOT}/logs/mysql-stdout.log" 2>&1 &
  for _ in $(seq 1 60); do
    if mariadb-admin -h127.0.0.1 -P"${DB_PORT}" -u root ping >/dev/null 2>&1; then break; fi
    sleep 1
  done
fi

mariadb -h127.0.0.1 -P"${DB_PORT}" -u root <<SQL
CREATE DATABASE IF NOT EXISTS shop_i10 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS shop_i10_restore CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS shop_i10_up CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS shop_i10_perf CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'shop'@'127.0.0.1' IDENTIFIED BY '${DB_PASS}';
ALTER USER 'shop'@'127.0.0.1' IDENTIFIED BY '${DB_PASS}';
GRANT ALL PRIVILEGES ON shop_i10.* TO 'shop'@'127.0.0.1';
GRANT ALL PRIVILEGES ON shop_i10_restore.* TO 'shop'@'127.0.0.1';
GRANT ALL PRIVILEGES ON shop_i10_up.* TO 'shop'@'127.0.0.1';
GRANT ALL PRIVILEGES ON shop_i10_perf.* TO 'shop'@'127.0.0.1';
FLUSH PRIVILEGES;
SQL

if ! redis-cli -p "${REDIS_PORT}" ping >/dev/null 2>&1; then
  echo "[start] redis-server :${REDIS_PORT}"
  redis-server --port "${REDIS_PORT}" --daemonize yes \
    --dir "${ROOT}/shared" --logfile "${ROOT}/logs/redis.log"
  sleep 1
fi

echo "[ok] mariadb $(mariadb -h127.0.0.1 -P${DB_PORT} -u root -N -e 'select version()')"
echo "[ok] redis   $(redis-cli -p ${REDIS_PORT} ping)"
