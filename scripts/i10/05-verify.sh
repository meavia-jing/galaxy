#!/usr/bin/env bash
# I10-T04：演练实例验收（HTTP 200/503 语义 + systemd 重启恢复）
# 用法：05-verify.sh
set -uo pipefail

ROOT="${HOME}/srv/shop"
BASE="http://127.0.0.1:8080"
PASS=0; FAIL=0

ok(){ printf '  PASS %s\n' "$*"; PASS=$((PASS+1)); }
bad(){ printf '  FAIL %s\n' "$*"; FAIL=$((FAIL+1)); }
code(){ curl -s -o /dev/null -w '%{http_code}' "$1"; }

expect(){ # expect <label> <expected> <url>
  local c; c=$(code "$3")
  if [ "$c" = "$2" ]; then ok "$1 → $c"; else bad "$1 → 期望 $2，实际 $c"; fi
}

echo "== 1 页面/API/静态 =="
expect "首页" 200 "$BASE/"
expect "存活探针" 200 "$BASE/health/live/"
expect "就绪探针" 200 "$BASE/health/ready/"
expect "商品列表" 200 "$BASE/api/v1/products/"
expect "后台登录" 200 "$BASE/admin/login/"

CSS=$(curl -s "$BASE/admin/login/" | grep -o '/static/admin/css/[a-z]*\.css' | head -1)
if [ -n "$CSS" ]; then expect "后台静态 $CSS" 200 "$BASE$CSS"; else bad "后台页未引用 static"; fi

echo "== 2 缓存故障：live 仍 200、ready 503 且点明 cache =="
redis-cli -p 6380 shutdown nosave >/dev/null 2>&1 || true
sleep 1
expect "redis 停后 live" 200 "$BASE/health/live/"
READY=$(curl -s "$BASE/health/ready/")
echo "  ready body: $READY"
if printf '%s' "$READY" | grep -q '"cache":"unavailable"'; then ok "ready 报 cache=unavailable"; else bad "ready 未报 cache=unavailable"; fi
if printf '%s' "$READY" | grep -q '"code":"DEPENDENCY_UNAVAILABLE"'; then ok "ready 错误码 DEPENDENCY_UNAVAILABLE"; else bad "ready 错误码不是 DEPENDENCY_UNAVAILABLE"; fi
expect "redis 停后 ready" 503 "$BASE/health/ready/"
redis-server --port 6380 --daemonize yes --dir "$ROOT/shared" --logfile "$ROOT/logs/redis.log"
sleep 1
expect "redis 恢复后 ready" 200 "$BASE/health/ready/"

echo "== 3 数据库故障：live 仍 200、ready 503 且点明 database =="
mariadb-admin -h127.0.0.1 -P3307 -u root shutdown >/dev/null 2>&1 || true
sleep 2
expect "mariadb 停后 live" 200 "$BASE/health/live/"
READY=$(curl -s "$BASE/health/ready/")
echo "  ready body: $READY"
if printf '%s' "$READY" | grep -q '"database":"unavailable"'; then ok "ready 报 database=unavailable"; else bad "ready 未报 database=unavailable"; fi
if printf '%s' "$READY" | grep -q '"code":"DEPENDENCY_UNAVAILABLE"'; then ok "ready 错误码 DEPENDENCY_UNAVAILABLE"; else bad "ready 错误码不是 DEPENDENCY_UNAVAILABLE"; fi
expect "mariadb 停后 ready" 503 "$BASE/health/ready/"
nohup mariadbd --no-defaults --basedir=/usr \
  --datadir="$ROOT/shared/mysql-data" --port=3307 --bind-address=127.0.0.1 \
  --socket="$ROOT/shared/mysql.sock" --pid-file="$ROOT/shared/mysql.pid" \
  --log-error="$ROOT/logs/mysql-error.log" > "$ROOT/logs/mysql-stdout.log" 2>&1 &
for _ in $(seq 1 60); do mariadb-admin -h127.0.0.1 -P3307 -u root ping >/dev/null 2>&1 && break; sleep 1; done
sleep 1
expect "mariadb 恢复后 ready" 200 "$BASE/health/ready/"

echo "== 4 systemd 重启恢复 =="
T0=$(date +%s.%N)
systemctl --user restart shop-i10
for _ in $(seq 1 60); do curl -fsS "$BASE/health/ready/" >/dev/null 2>&1 && break; sleep 1; done
T1=$(date +%s.%N)
expect "重启后 ready" 200 "$BASE/health/ready/"
echo "  重启到就绪耗时: $(python3.12 -c "print(f'{$T1-$T0:.2f}s')")"
systemctl --user is-active shop-i10

echo "== 汇总 =="
echo "  PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]
