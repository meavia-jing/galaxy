#!/usr/bin/env bash
# I10-T03 兼容库 B：用户态 MySQL 8.0 独立实例（不碰系统 MariaDB，不需要 sudo）
#   apt 包只下载 + 解包到 ~/srv/mysql8/root，mysqld 直接跑，端口 3308 + 独立 datadir。
#   幂等：重复执行只补缺失步骤。停止用 12-mysql8-stop.sh。
set -euo pipefail

ROOT="${HOME}/srv/mysql8"
DEBS="${ROOT}/debs"
PFX="${ROOT}/root"
DATA="${ROOT}/data"
PORT=3308
DB_PASS="i10-rehearsal-pass"
PKGS="mysql-server-core-8.0 mysql-client-core-8.0 libaio1t64 \
libevent-core-2.1-7t64 libevent-pthreads-2.1-7t64 libmecab2 \
libprotobuf-lite32t64 libtirpc3t64"

mkdir -p "${DEBS}" "${PFX}"

echo "[1/5] 下载 .deb（无需 root；系统里已装的依赖可跳过）"
cd "${DEBS}"
for pkg in ${PKGS}; do
  if ls "${pkg}"_*.deb >/dev/null 2>&1; then
    continue
  fi
  if dpkg -s "${pkg}" >/dev/null 2>&1; then
    echo "  = ${pkg}（系统已安装）"
    continue
  fi
  echo "  - ${pkg}"
  # 镜像里偶有 -updates 版本被顶掉导致 404：按 madison 顺序（新→旧）逐个版本试。
  fetched=0
  if apt-get download "${pkg}" >/dev/null 2>&1; then
    fetched=1
  else
    for ver in $(apt-cache madison "${pkg}" 2>/dev/null | awk '{print $3}' | awk '!seen[$0]++'); do
      echo "  ~ ${pkg} 默认版本 404，试 ${ver}"
      if apt-get download "${pkg}=${ver}" >/dev/null 2>&1; then
        fetched=1
        break
      fi
    done
  fi
  [ "${fetched}" = 1 ] || echo "  ! ${pkg} 下载失败（稍后用 ldd 复核）"
done

echo "[2/5] 解包到 ${PFX}"
for deb in "${DEBS}"/*.deb; do
  dpkg-deb -x "${deb}" "${PFX}"
done

MYSQLD="${PFX}/usr/sbin/mysqld"
BASEDIR="${PFX}/usr"
COMMON=(--no-defaults --basedir="${BASEDIR}" --datadir="${DATA}"
  --lc-messages-dir="${BASEDIR}/share/mysql"
  --plugin-dir="${BASEDIR}/lib/mysql/plugin"
  --secure-file-priv="${ROOT}/files")
mkdir -p "${ROOT}/files"

if [ ! -x "${MYSQLD}" ]; then
  echo "[FAIL] 没找到 ${MYSQLD}" >&2
  exit 1
fi
export LD_LIBRARY_PATH="${PFX}/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"

MISSING="$(ldd "${MYSQLD}" | awk '/not found/{print $1}' | sort -u)"
if [ -n "${MISSING}" ]; then
  echo "[FAIL] mysqld 缺少动态库：${MISSING}" >&2
  echo "       补法：apt-get download <包> && dpkg-deb -x <deb> ${PFX}" >&2
  exit 1
fi

echo "[3/5] 初始化 datadir（只做一次）"
if [ ! -d "${DATA}/mysql" ]; then
  "${MYSQLD}" "${COMMON[@]}" --initialize-insecure --user="$(id -un)" \
    --log-error="${ROOT}/init.log"
fi

echo "[4/5] 启动 mysqld :${PORT}"
if ! "${PFX}/usr/bin/mysqladmin" --socket="${ROOT}/mysql.sock" -uroot ping >/dev/null 2>&1; then
  nohup "${MYSQLD}" "${COMMON[@]}" \
    --port="${PORT}" --bind-address=127.0.0.1 --socket="${ROOT}/mysql.sock" \
    --pid-file="${ROOT}/mysqld.pid" --log-error="${ROOT}/error.log" --mysqlx=0 \
    --skip-name-resolve >/dev/null 2>&1 &
  for _ in $(seq 1 60); do
    if "${PFX}/usr/bin/mysqladmin" --socket="${ROOT}/mysql.sock" -uroot ping >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi

echo "[5/5] 建库与账号"
# PyMySQL 未装 cryptography，只能用 mysql_native_password（这是本机的已知限制，
# 报告里必须写明；生产 MySQL 8 默认 caching_sha2_password）。
"${PFX}/usr/bin/mysql" --socket="${ROOT}/mysql.sock" -uroot <<SQL
CREATE DATABASE IF NOT EXISTS shop_mysql8 CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS 'shop'@'127.0.0.1' IDENTIFIED WITH mysql_native_password BY '${DB_PASS}';
CREATE USER IF NOT EXISTS 'shop'@'localhost' IDENTIFIED WITH mysql_native_password BY '${DB_PASS}';
-- Django 测试运行器要 CREATE/DROP test_shop，演练实例直接给全库权限。
GRANT ALL PRIVILEGES ON *.* TO 'shop'@'127.0.0.1' WITH GRANT OPTION;
GRANT ALL PRIVILEGES ON *.* TO 'shop'@'localhost' WITH GRANT OPTION;
FLUSH PRIVILEGES;
SELECT VERSION() AS version, @@port AS port, @@datadir AS datadir;
SQL
