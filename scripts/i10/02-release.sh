#!/usr/bin/env bash
# I10-T04 发布一个 release：源码导出 → venv → 前端构建 → 生产配置 → migrate → collectstatic
# 用法：02-release.sh <git-ref> <release-name> [db-name]
#   例：02-release.sh baseline-012 r1
#      02-release.sh main          r2
#      02-release.sh baseline-009  r0 shop_i10_up
set -euo pipefail

REF="${1:?need git ref}"
NAME="${2:?need release name}"
DBNAME="${3:-shop_i10}"
ROOT="${HOME}/srv/shop"
SRC=/mnt/d/myProject
REL="${ROOT}/releases/${NAME}"
DB_PORT=3307

echo "[1/7] export ${REF} -> ${REL}"
rm -rf "${REL}"
mkdir -p "${REL}"
git -C "${SRC}" -c safe.directory='*' archive "${REF}" | tar -x -C "${REL}"

echo "[2/7] venv"
python3.12 -m venv "${REL}/.venv"
"${REL}/.venv/bin/pip" -q install --upgrade pip
"${REL}/.venv/bin/pip" -q install -r "${REL}/backend/requirements.txt"

echo "[3/7] frontend build"
cd "${REL}/frontend"
npm ci --silent
npm run build --silent

echo "[4/7] env file"
SECRET=$(python3.12 -c "import secrets;print(secrets.token_urlsafe(48))")
cat > "${ROOT}/shared/${NAME}.env" <<ENV
DJANGO_SETTINGS_MODULE=config.settings.production
DJANGO_SECRET_KEY=${SECRET}
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
DB_ENGINE=mysql
DB_NAME=${DBNAME}
DB_USER=shop
DB_PASSWORD=i10-rehearsal-pass
DB_HOST=127.0.0.1
DB_PORT=${DB_PORT}
CACHE_URL=redis://127.0.0.1:6380/1
CORS_ALLOWED_ORIGINS=http://127.0.0.1:8080
CSRF_TRUSTED_ORIGINS=http://127.0.0.1:8080
SECURE_SSL_REDIRECT=0
ENV
chmod 600 "${ROOT}/shared/${NAME}.env"

echo "[5/7] migrate"
set -a; . "${ROOT}/shared/${NAME}.env"; set +a
"${REL}/.venv/bin/python" "${REL}/backend/manage.py" migrate --noinput

echo "[6/7] check --deploy"
"${REL}/.venv/bin/python" "${REL}/backend/manage.py" check --deploy || true

echo "[7/7] collectstatic"
"${REL}/.venv/bin/python" "${REL}/backend/manage.py" collectstatic --noinput --clear > /dev/null

ln -sfn "${REL}" "${ROOT}/current"
echo "[ok] release ${NAME} ready at ${REL}"
