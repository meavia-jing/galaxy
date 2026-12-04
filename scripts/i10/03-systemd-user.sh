#!/usr/bin/env bash
# I10-T04：用户级 systemd 单元（等价 systemd 语义，不需要 sudo）
# 用法：03-systemd-user.sh <release-name>
set -euo pipefail

NAME="${1:?need release name}"
ROOT="${HOME}/srv/shop"
UNIT_DIR="${HOME}/.config/systemd/user"
UNIT="${UNIT_DIR}/shop-i10.service"
# 同步 worker：排队时延 ≈ 并发/worker 数；按 2×CPU+1 取值，可用 WORKERS 覆盖。
WORKERS="${WORKERS:-$(( $(nproc) * 2 + 1 ))}"

mkdir -p "${UNIT_DIR}"
ln -sfn "${ROOT}/shared/${NAME}.env" "${ROOT}/shared/app.env"

cat > "${UNIT}" <<UNIT
[Unit]
Description=Shop I10 Gunicorn (${NAME}, ${WORKERS} workers)
After=default.target

[Service]
WorkingDirectory=${ROOT}/current/backend
EnvironmentFile=${ROOT}/shared/app.env
ExecStart=${ROOT}/current/.venv/bin/gunicorn config.wsgi:application \\
  --bind 127.0.0.1:8101 --workers ${WORKERS} --timeout 60 \\
  --access-logfile ${ROOT}/logs/access.log \\
  --error-logfile ${ROOT}/logs/error.log
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload
systemctl --user enable shop-i10 >/dev/null 2>&1 || true
systemctl --user restart shop-i10

for _ in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8101/health/live/ >/dev/null 2>&1; then break; fi
  sleep 1
done
systemctl --user is-active shop-i10
curl -fsS http://127.0.0.1:8101/health/live/; echo
curl -fsS http://127.0.0.1:8101/health/ready/; echo
