#!/usr/bin/env bash
# I10-T04：采集演练环境事实（版本 / 状态 / 端点）
set -uo pipefail
ROOT="${HOME}/srv/shop"
REL="${ROOT}/releases/r2up"

echo "== OS =="
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release
uname -r

echo "== Toolchain =="
python3.12 -V
node -v
npm -v
"${REL}/.venv/bin/python" -V
"${REL}/.venv/bin/python" -c "import django; print('Django', django.get_version())"
"${REL}/.venv/bin/gunicorn" --version

echo "== Services =="
"${ROOT}/../shop/nginx/sbin/nginx" -v 2>&1 || true
mariadbd --version | head -1
redis-server --version | head -1
systemctl --user is-active shop-i10
ss -lntp 2>/dev/null | grep -E ':(3307|6380|8080|8101)\b' || true

echo "== Endpoints =="
for p in /health/live/ /health/ready/ / /api/v1/products/; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -m 5 "http://127.0.0.1:8080${p}")
  echo "  ${p} -> ${code}"
done

echo "== Release layout =="
ls -1 "${ROOT}/releases"
readlink -f "${ROOT}/current"
readlink -f "${ROOT}/shared/app.env"

echo "== Artifacts =="
ls -lh "${ROOT}/shared/backups" | tail -3
ls -lh /mnt/d/i10-backups | tail -3
