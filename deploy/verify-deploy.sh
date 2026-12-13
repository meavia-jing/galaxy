#!/usr/bin/env bash
# I01-T04 验收验证：逐条核对「HTTPS 可用、重启恢复、依赖故障就绪失败但存活正常」。
#
#   用法（root 或能操作 systemd 的用户）：
#     bash deploy/verify-deploy.sh [DOMAIN]
#
# 会短暂停掉 mariadb / redis 各一次，验证完自动拉起；请在验证机上执行。
set -uo pipefail

DOMAIN=${1:-shop.local}
BASE="https://$DOMAIN"
CURL=(curl -sk --resolve "$DOMAIN:443:127.0.0.1" -o /dev/null -w '%{http_code}')
PASS=0
FAIL=0

ok()   { printf '  \033[1;32mPASS\033[0m %s\n' "$*"; PASS=$((PASS+1)); }
bad()  { printf '  \033[1;31mFAIL\033[0m %s\n' "$*"; FAIL=$((FAIL+1)); }
head2() { printf '\n\033[1;34m== %s ==\033[0m\n' "$*"; }

expect_code() { # expect_code <label> <expected> <path>
  local code
  code=$("${CURL[@]}" "$BASE$3")
  if [ "$code" = "$2" ]; then ok "$1 → $code"; else bad "$1 → 期望 $2，实际 $code"; fi
}

head2 "1 HTTPS 页面与 API"
expect_code "首页"                200 /
expect_code "存活探针 /health/live/"  200 /health/live/
expect_code "就绪探针 /health/ready/" 200 /health/ready/
expect_code "商品列表 API"         200 /api/v1/products/
expect_code "后台登录页"           200 /admin/login/
expect_code "文档匿名被拒"         401 /api/docs/
expect_code "Schema 匿名被拒"      401 /api/schema/

ADMIN_CSS=$(curl -sk --resolve "$DOMAIN:443:127.0.0.1" "$BASE/admin/login/" \
  | grep -o '/static/admin/css/[a-z]*\.css' | head -1)
if [ -n "$ADMIN_CSS" ]; then
  expect_code "后台静态资源 $ADMIN_CSS" 200 "$ADMIN_CSS"
else
  bad "后台页面未引用 static（collectstatic 或 /static/ 配置有问题）"
fi

head2 "2 systemd 托管"
if systemctl is-enabled --quiet shop; then ok "shop.service 已 enable（开机会自启）"; else bad "shop.service 未 enable"; fi
if systemctl is-active --quiet shop; then ok "shop.service 运行中"; else bad "shop.service 未运行"; fi
if systemctl is-active --quiet nginx; then ok "nginx 运行中"; else bad "nginx 未运行"; fi

head2 "3 重启恢复（模拟重启：restart shop + reload nginx）"
systemctl restart shop; systemctl reload nginx; sleep 4
expect_code "重启后首页"         200 /
expect_code "重启后就绪探针"     200 /health/ready/

head2 "4 数据库故障：就绪失败、存活正常、恢复后自愈"
systemctl stop mariadb; sleep 2
expect_code "DB 停 /health/live/"  200 /health/live/
expect_code "DB 停 /health/ready/" 503 /health/ready/
systemctl start mariadb
for _ in $(seq 1 20); do
  sleep 1
  [ "$("${CURL[@]}" "$BASE/health/ready/")" = "200" ] && break
done
expect_code "DB 恢复 /health/ready/" 200 /health/ready/

head2 "5 缓存故障：就绪失败、存活正常、恢复后自愈"
systemctl stop redis-server; sleep 2
expect_code "Redis 停 /health/live/"  200 /health/live/
expect_code "Redis 停 /health/ready/" 503 /health/ready/
systemctl start redis-server
for _ in $(seq 1 20); do
  sleep 1
  [ "$("${CURL[@]}" "$BASE/health/ready/")" = "200" ] && break
done
expect_code "Redis 恢复 /health/ready/" 200 /health/ready/

head2 "6 明文 HTTP 强制跳转 HTTPS"
REDIRECT=$(curl -s -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:80:127.0.0.1" "http://$DOMAIN/")
if [ "$REDIRECT" = "301" ]; then ok "http → https 301"; else bad "http 未跳转，实际 $REDIRECT"; fi

head2 "7 定时任务：单元启用 + 一个周期内真的被触发"
for unit in shop-close-expired.timer shop-consume-notifications.timer; do
  if systemctl is-enabled --quiet "$unit"; then ok "$unit 已 enable（开机会自启）"; else bad "$unit 未 enable"; fi
  if systemctl is-active --quiet "$unit"; then ok "$unit 运行中"; else bad "$unit 未运行"; fi
done

# 令牌清理是每天 03:30 跑一次，不可能在验收窗口里等到触发；这里只校验
# enable + active + 能被 systemd 解析出下次触发时间，真正跑没跑看 is-failed。
TOKEN_TIMER=shop-flush-expired-tokens.timer
if systemctl is-enabled --quiet "$TOKEN_TIMER"; then ok "$TOKEN_TIMER 已 enable"; else bad "$TOKEN_TIMER 未 enable"; fi
if systemctl is-active --quiet "$TOKEN_TIMER"; then ok "$TOKEN_TIMER 运行中"; else bad "$TOKEN_TIMER 未运行"; fi
NEXT_TOKEN=$(systemctl list-timers "$TOKEN_TIMER" --all --no-pager --output=json 2>/dev/null \
  | grep -o '"next": *[0-9]*' | head -1 | grep -o '[0-9]*')
if [ -n "$NEXT_TOKEN" ] && [ "$NEXT_TOKEN" != "0" ]; then
  ok "$TOKEN_TIMER 有下次触发时间（epoch $NEXT_TOKEN）"
else
  bad "$TOKEN_TIMER 解析不出下次触发时间（OnCalendar 写错？）"
fi

# 只查 active 不够：timer 活着但 service 一直失败也算没落地。
before_close=$(systemctl show -p ExecMainExitTimestamp --value shop-close-expired.service)
before_notify=$(systemctl show -p ExecMainExitTimestamp --value shop-consume-notifications.service)
echo "  等待 70s 观察两条定时任务是否各跑一轮…"
sleep 70
after_close=$(systemctl show -p ExecMainExitTimestamp --value shop-close-expired.service)
after_notify=$(systemctl show -p ExecMainExitTimestamp --value shop-consume-notifications.service)

if [ -n "$after_close" ] && [ "$after_close" != "$before_close" ]; then
  ok "close_expired_orders 在 70s 内被触发（$after_close）"
else
  bad "close_expired_orders 70s 内未被触发（timer 活着但没跑，查 journalctl -u shop-close-expired）"
fi
if [ -n "$after_notify" ] && [ "$after_notify" != "$before_notify" ]; then
  ok "consume_notifications 在 70s 内被触发（$after_notify）"
else
  bad "consume_notifications 70s 内未被触发（timer 活着但没跑，查 journalctl -u shop-consume-notifications）"
fi
if systemctl is-failed --quiet shop-close-expired.service; then bad "close_expired_orders 上一次执行失败"; else ok "close_expired_orders 上一次执行成功"; fi
if systemctl is-failed --quiet shop-consume-notifications.service; then bad "consume_notifications 上一次执行失败（切点被删会这样）"; else ok "consume_notifications 上一次执行成功"; fi
if systemctl is-failed --quiet shop-flush-expired-tokens.service; then bad "flushexpiredtokens 上一次执行失败"; else ok "flushexpiredtokens 无失败记录（未到 03:30 时属「还没跑过」，正常）"; fi

head2 "8 安全响应头与 TLS"
expect_header() { # expect_header <label> <path> <grep 模式>
  local headers
  headers=$(curl -skI --resolve "$DOMAIN:443:127.0.0.1" "$BASE$2")
  if printf '%s' "$headers" | grep -qiE "$3"; then ok "$1"; else bad "$1 → 响应头缺 $3"; fi
}

# SPA：Nginx 下发严格 CSP + 公共头。
expect_header "首页 CSP（script-src 'self'）"      / "^content-security-policy:.*script-src 'self'"
expect_header "首页 Permissions-Policy"           / "^permissions-policy:.*camera=\(\)"
expect_header "首页 COOP"                         / "^cross-origin-opener-policy: same-origin-allow-popups"
expect_header "首页 CORP"                         / "^cross-origin-resource-policy: same-origin"
expect_header "首页 X-Permitted-Cross-Domain"     / "^x-permitted-cross-domain-policies: none"
expect_header "首页 nosniff"                      / "^x-content-type-options: nosniff"
expect_header "首页 frame DENY"                   / "^x-frame-options: DENY"

# API / 后台 / 文档：CSP 由 Django 中间件按路径下发，不得与 Nginx 重复。
expect_header "商品接口 CSP（default-src 'none'）" /api/v1/products/ "^content-security-policy:.*default-src 'none'"
expect_header "健康探针 CSP（default-src 'none'）" /health/live/     "^content-security-policy:.*default-src 'none'"
expect_header "后台登录 CSP（unsafe-inline）"      /admin/login/     "^content-security-policy:.*script-src 'self' 'unsafe-inline'"
expect_header "文档 CSP（放行 jsDelivr）"          /api/docs/        "^content-security-policy:.*cdn\.jsdelivr\.net"

# 同一条响应里 CSP 只能出现一次，避免规则冲突。
for path in / /api/v1/products/ /admin/login/ /api/docs/; do
  count=$(curl -skI --resolve "$DOMAIN:443:127.0.0.1" "$BASE$path" | grep -ci '^content-security-policy:')
  if [ "$count" -le 1 ]; then ok "CSP 不重复 $path（$count 条）"; else bad "CSP 重复 $path（$count 条）"; fi
done

# 指纹：Server 头不得带版本号。
SERVER_LINE=$(curl -skI --resolve "$DOMAIN:443:127.0.0.1" "$BASE/" | grep -i '^server:' | head -1)
if printf '%s' "$SERVER_LINE" | grep -qE 'nginx/[0-9]'; then
  bad "Server 头暴露版本号（$SERVER_LINE）"
else
  ok "Server 头不含版本号（${SERVER_LINE:-无 Server 头}）"
fi

# TLS：只允许 1.2/1.3，1.1 及以下被拒。
if command -v openssl >/dev/null 2>&1; then
  for proto in tls1_2 tls1_3; do
    if echo | openssl s_client -connect 127.0.0.1:443 -servername "$DOMAIN" -$proto 2>/dev/null \
        | grep -q 'Protocol *: *TLSv1'; then
      ok "TLS 可协商（$proto）"
    else
      bad "TLS 协商失败（$proto）"
    fi
  done
  if echo | openssl s_client -connect 127.0.0.1:443 -servername "$DOMAIN" -tls1_1 2>&1 \
      | grep -qi 'alert protocol version\|handshake failure\|no protocols available'; then
    ok "TLS 1.1 被拒绝"
  else
    bad "TLS 1.1 未被拒绝（ssl_protocols 配置有问题）"
  fi
else
  bad "未安装 openssl，无法校验 TLS 版本"
fi

printf '\n结果：\033[1;32m%d 通过\033[0m，\033[1;31m%d 失败\033[0m\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
