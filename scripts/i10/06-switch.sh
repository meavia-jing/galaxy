#!/usr/bin/env bash
# I10-T04：切换 release（升级 / 回滚共用）并计时到就绪
# 用法：06-switch.sh <release-name>
set -euo pipefail

NAME="${1:?need release name}"
ROOT="${HOME}/srv/shop"
BASE="http://127.0.0.1:8080"

[ -d "${ROOT}/releases/${NAME}" ] || { echo "release 不存在: ${NAME}"; exit 1; }

T0=$(date +%s.%N)
ln -sfn "${ROOT}/releases/${NAME}" "${ROOT}/current"
ln -sfn "${ROOT}/shared/${NAME}.env" "${ROOT}/shared/app.env"
systemctl --user restart shop-i10
for _ in $(seq 1 120); do
  curl -fsS "${BASE}/health/ready/" >/dev/null 2>&1 && break
  sleep 1
done
T1=$(date +%s.%N)

echo "切到 ${NAME}: $(python3.12 -c "print(f'{$T1-$T0:.2f}s')") 到就绪"
systemctl --user is-active shop-i10
curl -fsS "${BASE}/health/ready/"; echo
