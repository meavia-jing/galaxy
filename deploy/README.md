# deploy/ 生产部署模板

Ubuntu 24.04 + Nginx + Gunicorn + systemd。完整步骤见 `docs/deployment.md`。

| 文件 | 用途 | 需替换的占位符 |
| --- | --- | --- |
| `shop.service` | systemd 单元（Gunicorn） | `/srv/shop` 路径、`shop` 用户 |
| `shop-close-expired.service` + `.timer` | 每分钟关闭超时未支付订单（归还库存与券） | 同上 |
| `shop-consume-notifications.service` + `.timer` | 每分钟消费事件、投递站内通知 | 同上 |
| `shop-flush-expired-tokens.service` + `.timer` | 每天 03:30 清理已过期的 JWT 刷新令牌（含黑名单行） | 同上 |
| `nginx-shop.conf` | Nginx 站点（域名未定时用 `DOMAIN` 占位） | `shop.example.com`、证书路径、静态目录、`/etc/nginx/snippets/shop-admin-allowlist.conf` |
| `install-ubuntu.sh` | 从干净 Ubuntu 一键安装（含上面三个 timer、后台白名单片段） | `SRC_DIR`、`DOMAIN`、`ADMIN_ALLOWED_CIDRS` |
| `verify-deploy.sh` | 部署后逐条核对（含定时任务、后台/文档匿名拒绝） | `DOMAIN` |
| `backup-db.sh` / `restore-db.sh` | 备份与恢复 | 见脚本头部 |

安装（在仓库根目录执行，路径按实际调整）：

```bash
# 后台/文档来源白名单（未配置时只放行本机）；域名未定时先保留 DOMAIN 占位。
# export ADMIN_ALLOWED_CIDRS=203.0.113.0/24,127.0.0.1/32
# export DOMAIN=shop.local
sudo mkdir -p /etc/nginx/snippets
# 手工部署时把下面的本机地址换成 ADMIN_ALLOWED_CIDRS 中的网段；install-ubuntu.sh 会自动生成。
printf 'allow 127.0.0.1/32;\nallow ::1/128;\ndeny all;\n' \
  | sudo tee /etc/nginx/snippets/shop-admin-allowlist.conf >/dev/null
sudo cp deploy/shop.service /etc/systemd/system/shop.service
for u in shop-close-expired.service shop-close-expired.timer \
         shop-consume-notifications.service shop-consume-notifications.timer \
         shop-flush-expired-tokens.service shop-flush-expired-tokens.timer; do
  sudo cp "deploy/$u" /etc/systemd/system/$u
done
sudo cp deploy/nginx-shop.conf /etc/nginx/sites-available/shop.conf
sudo ln -sf /etc/nginx/sites-available/shop.conf /etc/nginx/sites-enabled/shop.conf
sudo systemctl daemon-reload
sudo systemctl enable --now shop shop-close-expired.timer shop-consume-notifications.timer \
  shop-flush-expired-tokens.timer
```

模板不包含任何密钥；应用配置来自 `/srv/shop/shared/.env`（权限 600，属主 `shop`）。

**三个 timer 都不是可选项**：不装则超过支付时限的订单永远不关闭（占用库存与券不归还），
站内通知一条都不会投递，JWT 黑名单表随每次刷新无限增长。原因与排障命令见 `docs/deployment.md` §6.1。
`install-ubuntu.sh` 会自动装好并校验，只有手工部署时才需要上面这几行。
