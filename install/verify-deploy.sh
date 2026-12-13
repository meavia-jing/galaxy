#!/usr/bin/env bash
# galaxy 部署后验证（默认只读，不改动服务）。
#
#   用法（root）：
#     sudo bash install/verify-deploy.sh [域名]
#     sudo bash install/verify-deploy.sh --destructive [域名]   # 额外验证 DB/Redis 故障与恢复（仅测试机）
set -uo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=lib/common.sh
. "$HERE/lib/common.sh"
set +e

DESTRUCTIVE=0
DOMAIN_ARG=""
for arg in "$@"; do
  case "$arg" in
    --destructive) DESTRUCTIVE=1 ;;
    *) DOMAIN_ARG=$arg ;;
  esac
done

if [ -n "$DOMAIN_ARG" ]; then
  DOMAIN=$DOMAIN_ARG
else
  DOMAIN=$(grep -h -m1 '^\s*server_name' /etc/nginx/sites-enabled/galaxy-* 2>/dev/null \
    | awk '{print $2}' | tr -d ';' | head -1)
fi
[ -n "${DOMAIN:-}" ] || die "无法识别域名，请显式传入：bash $0 www.kubeset.cn"

BASE="https://$DOMAIN"
CURL=(curl -sk --resolve "$DOMAIN:443:127.0.0.1" --max-time 10)
PASS=0
FAIL=0

p()   { printf '  \033[1;32mPASS\033[0m %s\n' "$*"; PASS=$((PASS+1)); }
f()   { printf '  \033[1;31mFAIL\033[0m %s\n' "$*"; FAIL=$((FAIL+1)); }
head2() { printf '\n\033[1;34m== %s ==\033[0m\n' "$*"; }

expect_code() { # label expected path
  local code
  code=$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE$3")
  [ "$code" = "$2" ] && p "$1 → $code" || f "$1 → 期望 $2，实际 $code"
}

head2 "1 HTTPS 页面与 API"
expect_code "首页" 200 /
expect_code "存活探针 /health/live/" 200 /health/live/
expect_code "就绪探针 /health/ready/" 200 /health/ready/
expect_code "商品列表 API" 200 /api/v1/products/
expect_code "后台登录页" 200 /admin/login/
expect_code "文档匿名被拒" 401 /api/docs/
expect_code "Schema 匿名被拒" 401 /api/schema/

head2 "2 静态资源与上传目录"
ADMIN_CSS=$("${CURL[@]}" "$BASE/admin/login/" | grep -o '/static/admin/css/[a-z]*\.css' | head -1)
[ -n "$ADMIN_CSS" ] && expect_code "后台静态资源 $ADMIN_CSS" 200 "$ADMIN_CSS" \
  || f "后台页面未引用 static（collectstatic 或 /static/ 配置有问题）"
[ -d "$DATA_DIR" ] && p "上传目录存在：$DATA_DIR" || f "上传目录不存在：$DATA_DIR"
[ "$(stat -c '%U:%G %a' "$DATA_DIR")" = "galaxy:www-data 750" ] \
  && p "上传目录属主/权限 galaxy:www-data 750" \
  || f "上传目录属主/权限异常：$(stat -c '%U:%G %a' "$DATA_DIR")"
expect_code "不存在的媒体文件应为 404" 404 /media/__verify_missing__.png

head2 "3 安全响应头"
HEADERS=$("${CURL[@]}" -I "$BASE/")
for h in "Strict-Transport-Security" "X-Content-Type-Options" "X-Frame-Options" \
         "Referrer-Policy" "Permissions-Policy" "Cross-Origin-Opener-Policy" \
         "Cross-Origin-Resource-Policy" "X-Permitted-Cross-Domain-Policies"; do
  printf '%s' "$HEADERS" | grep -qi "^$h:" && p "响应头 $h" || f "缺少响应头 $h"
done
SPA_CSP=$(printf '%s' "$HEADERS" | grep -ci '^Content-Security-Policy:')
[ "$SPA_CSP" = "1" ] && p "SPA 只有一条 CSP" || f "SPA CSP 数量异常：$SPA_CSP"
API_HEADERS=$("${CURL[@]}" -I "$BASE/api/v1/products/")
printf '%s' "$API_HEADERS" | grep -qi "Content-Security-Policy:.*default-src 'none'" \
  && p "API CSP default-src 'none'" || f "API 缺少 default-src 'none' 的 CSP"
SERVER_HDR=$(printf '%s' "$HEADERS" | grep -i '^Server:' | head -1 | tr -d '\r')
# HTTP/2 下响应头名是小写（server: nginx），比较时必须忽略大小写。
printf '%s' "$SERVER_HDR" | grep -Eiq '^server: nginx$' \
  && p "Server 头不含版本号（$SERVER_HDR）" || f "Server 头异常：$SERVER_HDR"

head2 "4 明文跳转与证书"
REDIRECT=$(curl -s -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:80:127.0.0.1" "http://$DOMAIN/")
[ "$REDIRECT" = "301" ] && p "http → https 301" || f "http 未跳转，实际 $REDIRECT"
if openssl x509 -in /etc/nginx/ssl/galaxy.pem -noout -checkend 2592000 >/dev/null 2>&1; then
  p "证书 30 天内不过期"
else
  f "证书将在 30 天内过期或不可读"
fi

head2 "5 systemd 与定时任务"
for unit in galaxy nginx mariadb redis-server; do
  systemctl is-active --quiet "$unit" && p "$unit 运行中" || f "$unit 未运行"
done
systemctl is-enabled --quiet galaxy && p "galaxy 已 enable（开机自启）" || f "galaxy 未 enable"
for unit in galaxy-close-expired.timer galaxy-consume-notifications.timer galaxy-flush-expired-tokens.timer; do
  systemctl is-active --quiet "$unit" && p "$unit 运行中" || f "$unit 未运行"
done

head2 "6 数据库与缓存连通"
load_env
if MYSQL_PWD="$DB_PASSWORD" mariadb -h "$DB_HOST" -P "$DB_PORT" -u "$DB_USER" \
     -e 'SELECT 1' >/dev/null 2>&1; then
  p "MariaDB 连接正常（$DB_NAME）"
else
  f "MariaDB 连接失败（$DB_NAME）"
fi
if redis-cli -h 127.0.0.1 ping 2>/dev/null | grep -q PONG; then
  p "Redis 连接正常"
else
  f "Redis 连接失败"
fi

if [ "$DESTRUCTIVE" = "1" ]; then
  head2 "7 破坏性验证：DB/Redis 故障时就绪失败、恢复后自愈"
  systemctl stop mariadb; sleep 2
  expect_code "DB 停 /health/live/" 200 /health/live/
  expect_code "DB 停 /health/ready/" 503 /health/ready/
  systemctl start mariadb
  for _ in $(seq 1 20); do sleep 1; [ "$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE/health/ready/")" = "200" ] && break; done
  expect_code "DB 恢复 /health/ready/" 200 /health/ready/

  systemctl stop redis-server; sleep 2
  expect_code "Redis 停 /health/live/" 200 /health/live/
  expect_code "Redis 停 /health/ready/" 503 /health/ready/
  systemctl start redis-server
  for _ in $(seq 1 20); do sleep 1; [ "$("${CURL[@]}" -o /dev/null -w '%{http_code}' "$BASE/health/ready/")" = "200" ] && break; done
  expect_code "Redis 恢复 /health/ready/" 200 /health/ready/
fi

printf '\n\033[1;34m== 汇总 ==\033[0m\n'
printf '  PASS %d   FAIL %d\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ] && { printf '\033[1;32m部署验证全部通过\033[0m\n'; exit 0; }
printf '\033[1;31m部署验证存在失败项，请先排查\033[0m\n'
exit 1
