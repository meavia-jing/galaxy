#!/usr/bin/env bash
# I10-T04：备份 → 跨文件系统搬运（模拟异机）→ 恢复到独立库 → 计时与校验
# 用法：07-backup-restore.sh
# 产物：~/srv/shop/shared/backups/shop_i10-<ts>.sql(+.sha256)，并复制到 /mnt/d/i10-backups
set -euo pipefail

ROOT="${HOME}/srv/shop"
CONF="${ROOT}/shared/backup.cnf"
OUT="${ROOT}/shared/backups"
OFFHOST=/mnt/d/i10-backups
TS=$(date +%Y%m%d-%H%M%S)
DUMP="${OUT}/shop_i10-${TS}.sql"
mkdir -p "${OUT}" "${OFFHOST}"

cat > "${CONF}" <<CNF
[client]
host=127.0.0.1
port=3307
user=shop
password=i10-rehearsal-pass
CNF
chmod 600 "${CONF}"
DB=(mariadb --defaults-extra-file="${CONF}")
DUMPER=(mariadb-dump --defaults-extra-file="${CONF}" --single-transaction --quick --routines --triggers --default-character-set=utf8mb4)

echo "[1/6] 写入标记业务数据"
set -a; . "${ROOT}/shared/app.env"; set +a
MARKER="i10_marker_${TS}"
(cd "${ROOT}/current/backend" && "${ROOT}/current/.venv/bin/python" manage.py shell -c \
  "from django.contrib.auth import get_user_model as g; u=g().objects.create_user(username='${MARKER}', password='x'); print('marker', u.username, u.pk)")
LAST_WRITE=$(date +%s.%N)

echo "[2/6] 备份（single-transaction）"
"${DUMPER[@]}" shop_i10 > "${DUMP}"
BACKUP_DONE=$(date +%s.%N)
sha256sum "${DUMP}" | awk '{print $1}' > "${DUMP}.sha256"
SIZE=$(stat -c%s "${DUMP}")
TABLES=$("${DB[@]}" -N -e "select count(*) from information_schema.tables where table_schema='shop_i10'")
python3.12 - "$LAST_WRITE" "$BACKUP_DONE" <<'PY'
import sys
last, done = map(float, sys.argv[1:3])
print(f"  dump 完成：RPO 实测 {done-last:.2f}s（最后一次写入 → 备份完成）")
PY

echo "[3/6] 搬运到 Windows 文件系统（模拟异机）"
cp "${DUMP}" "${DUMP}.sha256" "${OFFHOST}/"
NEWHASH=$(sha256sum "${OFFHOST}/$(basename "${DUMP}")" | awk '{print $1}')
[ "${NEWHASH}" = "$(cat "${DUMP}.sha256")" ] && echo "  搬运后 SHA256 一致" || { echo "  SHA256 不一致"; exit 1; }

echo "[4/6] 恢复到 shop_i10_restore"
"${DB[@]}" -e "DROP DATABASE IF EXISTS shop_i10_restore; CREATE DATABASE shop_i10_restore CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
T0=$(date +%s.%N)
"${DB[@]}" shop_i10_restore < "${OFFHOST}/$(basename "${DUMP}")"
T1=$(date +%s.%N)

echo "[5/6] 校验（表数 / 标记行 / 迁移一致）"
RTABLES=$("${DB[@]}" -N -e "select count(*) from information_schema.tables where table_schema='shop_i10_restore'")
RMARK=$("${DB[@]}" -N -e "select count(*) from shop_i10_restore.accounts_user where username='${MARKER}'")
set -a; . "${ROOT}/shared/app.env"; set +a
DB_NAME=shop_i10_restore "${ROOT}/current/.venv/bin/python" "${ROOT}/current/backend/manage.py" migrate --check
T2=$(date +%s.%N)

python3.12 - "$T0" "$T1" "$T2" "$TABLES" "$RTABLES" "$RMARK" <<'PY'
import sys
t0, t1, t2, src, dst, mark = sys.argv[1:7]
print(f"  表数：源 {src} / 恢复 {dst}  {'一致' if src==dst else '不一致'}")
print(f"  标记行：{'存在' if int(mark)==1 else '缺失'}")
print(f"  RTO 实测：恢复 {float(t1)-float(t0):.2f}s；含迁移校验 {float(t2)-float(t0):.2f}s")
PY

echo "[6/6] 产物"
echo "  dump: ${DUMP}（${SIZE} 字节）"
echo "  异机副本: ${OFFHOST}/$(basename "${DUMP}")"
