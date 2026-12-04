#!/usr/bin/env bash
# I10-T04：用户态 Nginx（127.0.0.1:8080，前缀在 ~/srv/shop/nginx，不需要 sudo）
set -euo pipefail

ROOT="${HOME}/srv/shop"
NGX="${ROOT}/nginx"
mkdir -p "${NGX}"/{logs,tmp/client_body,tmp/proxy,tmp/fastcgi,tmp/uwsgi,tmp/scgi} "${ROOT}/shared/media"

cat > "${NGX}/nginx.conf" <<CONF
worker_processes 1;
pid ${NGX}/nginx.pid;
error_log ${NGX}/logs/error.log warn;

events { worker_connections 256; }

http {
  include /etc/nginx/mime.types;
  default_type application/octet-stream;
  access_log ${NGX}/logs/access.log;

  client_body_temp_path ${NGX}/tmp/client_body;
  proxy_temp_path ${NGX}/tmp/proxy;
  fastcgi_temp_path ${NGX}/tmp/fastcgi;
  uwsgi_temp_path ${NGX}/tmp/uwsgi;
  scgi_temp_path ${NGX}/tmp/scgi;

  sendfile on;
  client_max_body_size 6m;

  server {
    listen 127.0.0.1:8080;
    server_name 127.0.0.1;

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy same-origin always;

    root ${ROOT}/current/frontend/dist;
    index index.html;

    location /api/ {
      proxy_pass http://127.0.0.1:8101;
      proxy_set_header Host \$host;
      proxy_set_header X-Real-IP \$remote_addr;
      proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
      proxy_set_header X-Forwarded-Proto \$scheme;
      proxy_set_header X-Request-ID \$request_id;
    }

    location /admin/ {
      proxy_pass http://127.0.0.1:8101;
      proxy_set_header Host \$host;
      proxy_set_header X-Forwarded-Proto \$scheme;
    }

    location /health/ {
      proxy_pass http://127.0.0.1:8101;
    }

    location /media/ {
      alias ${ROOT}/shared/media/;
    }

    location / {
      try_files \$uri \$uri/ /index.html;
    }
  }
}
CONF

nginx -p "${NGX}" -c "${NGX}/nginx.conf" -t
if [ -f "${NGX}/nginx.pid" ] && kill -0 "$(cat "${NGX}/nginx.pid")" 2>/dev/null; then
  nginx -p "${NGX}" -c "${NGX}/nginx.conf" -s reload
else
  nginx -p "${NGX}" -c "${NGX}/nginx.conf"
fi

sleep 1
curl -fsS -o /dev/null -w "nginx / -> %{http_code}\n" http://127.0.0.1:8080/
curl -fsS -o /dev/null -w "nginx /api/v1/products/ -> %{http_code}\n" http://127.0.0.1:8080/api/v1/products/
curl -fsS -o /dev/null -w "nginx /health/ready/ -> %{http_code}\n" http://127.0.0.1:8080/health/ready/
