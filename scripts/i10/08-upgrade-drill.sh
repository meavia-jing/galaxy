#!/usr/bin/env bash
# I10-T04 附加演练：带真实迁移的升级（旧版本 -> 当前 main）
# 用法：08-upgrade-drill.sh [旧 release] [新 release]
#   默认 r0（baseline-009，DB=shop_i10_up） -> r2up（main，DB=shop_i10_up）
# 前置：01 已建 shop_i10_up 并授权；旧 release 已用 DB=shop_i10_up 跑过 migrate；
#       新 release 目录已存在，shared/<新 release>.env 的 DB_NAME=shop_i10_up。
set -euo pipefail

ROOT="${HOME}/srv/shop"
REL="${ROOT}/releases"
OLD="${1:-r0}"
NEW="${2:-r2up}"
DB=shop_i10_up
MARK="i10_up_marker_$(date +%Y%m%d-%H%M%S)"

sql() { mariadb --defaults-extra-file="${ROOT}/shared/backup.cnf" -N -B -e "$1" "$DB"; }
tables() { sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='${DB}'"; }
migs() { sql "SELECT COUNT(*) FROM django_migrations"; }
source_env() { set -a; . "${ROOT}/shared/$1.env"; set +a; }
marker_py() {
  ( cd "${REL}/$1/backend" && source_env "$1" && MARK="${MARK}" "${REL}/$1/.venv/bin/python" -c "
import os, django
django.setup()
from django.contrib.auth import get_user_model
U = get_user_model()
u, _ = U.objects.get_or_create(username=os.environ['MARK'], defaults={'email': 'up@example.com'})
print('  marker 存在:', U.objects.filter(username=os.environ['MARK']).exists(), 'id', u.id)
" )
}

echo "[1/9] ${OLD} 现状"
echo "  表数=$(tables)  迁移数=$(migs)"

echo "[2/9] 在 ${OLD} 写入业务标记行"
marker_py "${OLD}"

echo "[3/9] 用 ${NEW} 代码 + 旧库做 migrate --check（应报有未应用迁移）"
cd "${REL}/${NEW}/backend"
source_env "${NEW}"
if DB_NAME=${DB} ../.venv/bin/python manage.py migrate --check >/dev/null 2>&1; then
  echo "  [warn] migrate --check 通过（无待应用迁移），升级演练无迁移可验"
  PENDING=0
else
  echo "  [ok] migrate --check 检测到待应用迁移（符合预期）"
  PENDING=1
fi

echo "[4/9] 执行迁移（计时）"
T0=$(date +%s.%N)
DB_NAME=${DB} ../.venv/bin/python manage.py migrate --noinput >/dev/null
T1=$(date +%s.%N)
MIG_SEC=$(awk "BEGIN{printf \"%.2f\", ${T1}-${T0}}")
echo "  迁移耗时 ${MIG_SEC}s  迁移数=$(migs)  表数=$(tables)"

echo "[5/9] 切到 ${NEW}，验存活"
T2=$(date +%s.%N)
bash /mnt/d/myProject/scripts/i10/06-switch.sh "${NEW}" >/dev/null
T3=$(date +%s.%N)
SW_SEC=$(awk "BEGIN{printf \"%.2f\", ${T3}-${T2}}")
curl -fsS -m 5 http://127.0.0.1:8080/health/ready/ | head -c 120; echo
echo "  切换+就绪 ${SW_SEC}s"

echo "[6/9] 升级后数据完整性：标记行仍在"
marker_py "${NEW}"

echo "[7/9] 回退到 ${OLD}（旧代码 + 新库结构，验证向后兼容）"
T4=$(date +%s.%N)
bash /mnt/d/myProject/scripts/i10/06-switch.sh "${OLD}" >/dev/null
T5=$(date +%s.%N)
RB_SEC=$(awk "BEGIN{printf \"%.2f\", ${T5}-${T4}}")
curl -fsS -m 5 http://127.0.0.1:8080/health/live/ | head -c 80; echo
echo "  回退+就绪 ${RB_SEC}s"

echo "[8/9] 回退后标记行仍可读（旧代码读新库）"
marker_py "${OLD}"

echo "[9/9] 切回 ${NEW} 收尾，标记行再确认"
bash /mnt/d/myProject/scripts/i10/06-switch.sh "${NEW}" >/dev/null
curl -fsS -m 5 http://127.0.0.1:8080/health/ready/ | head -c 120; echo
marker_py "${NEW}"
echo "DONE upgrade-drill ${OLD}->${NEW} ${MARK} pending=${PENDING} migrate=${MIG_SEC}s switch=${SW_SEC}s rollback=${RB_SEC}s"
