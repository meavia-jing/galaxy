# galaxy 部署说明（install/）

适用：Ubuntu 24.04 测试机 / 生产机。开发机是 Windows 11，只负责编码与推送。

| 环境 | 域名 | 源码目录 | 运行目录 |
| --- | --- | --- | --- |
| 测试 | `galaxytest.kubeset.cn` | `/opt/galaxy` | `/var/opt/galaxy` |
| 生产 | `www.kubeset.cn` | `/opt/galaxy` | `/var/opt/galaxy` |

- 用户上传：`/var/data/galaxy`（`MEDIA_ROOT`，部署覆盖不会动它）
- 运行时配置：`/etc/galaxy/galaxy.env`（600，含随机密钥）
- 证书：`/etc/nginx/ssl/galaxy.pem`、`/etc/nginx/ssl/galaxy.key`（测试/生产同名）
- 备份：`/var/backups/galaxy`
- 部署日志：`/var/log/galaxy/`

## 1 目录内容

```text
install/
├─ init.sh                  # 全新机器一次性初始化
├─ test_deploy.sh           # 测试环境部署/更新
├─ pro_deploy.sh            # 生产环境部署/更新（确认 + 备份）
├─ verify-deploy.sh         # 部署后只读验证
├─ lib/common.sh            # 公共函数（不要单独执行）
├─ nginx/galaxy-test.conf   # 测试站点
├─ nginx/galaxy-prod.conf   # 生产站点
├─ systemd/galaxy.service   # Gunicorn 主服务（systemctl galaxy ...）
├─ systemd/galaxy-*.service|.timer  # 三条业务定时任务
└─ env/galaxy.env.example   # 环境变量模板（不含真实密钥）
```

## 2 首次安装（每台机器一次）

前置条件：

1. DNS 已把域名解析到本机；
2. 证书已放到 `/etc/nginx/ssl/galaxy.pem|key`；
3. `/opt/galaxy` 已是 git 仓库并收到待部署的提交（开发推送）；
4. 以 `root` 或有 sudo 的账号操作。

```bash
# 1) 环境初始化（只跑一次）
sudo bash /opt/galaxy/install/init.sh

# 2) 测试机首次部署
cd /opt/galaxy
sudo bash install/test_deploy.sh
# 生产机首次部署（需要输入 YES 确认）
sudo bash install/pro_deploy.sh

# 3) 验证
sudo bash install/verify-deploy.sh galaxytest.kubeset.cn
```

首次部署会自动：

- 生成 `/etc/galaxy/galaxy.env`（随机 `DJANGO_SECRET_KEY`、数据库口令）；
- 创建数据库 `galaxy` 与用户 `galaxy`；
- 建 venv、装 Python 依赖、构建前端、迁移、`collectstatic`；
- 安装并启动 `galaxy.service` 与三条 timer、安装 Nginx 站点；
- 创建管理员 `admin`，随机密码写入 `/root/galaxy-admin-initial.txt`（600），并在终端打印一次。

> 后台与文档默认只允许 `127.0.0.1` 访问。远程运维需显式设置：
> `sudo ADMIN_ALLOWED_CIDRS=203.0.113.0/24,127.0.0.1/32 bash install/test_deploy.sh`
> 设置后写入 `/etc/nginx/snippets/galaxy-admin-allowlist.conf`。

## 3 日常更新

```bash
# 开发：把代码推送到服务器 /opt/galaxy
# 测试机：
sudo bash /opt/galaxy/install/test_deploy.sh

# 测试通过后，把同一提交推送到生产 /opt/galaxy，再执行：
sudo bash /opt/galaxy/install/pro_deploy.sh   # 输入 YES
```

更新会：同步源码 → 重建依赖与前端 → 迁移 → 静态 → 重启 `galaxy` → 健康检查。
生产更新前会自动备份数据库与上一版运行态（首次部署除外）。

可选参数：

```bash
# 测试机写入演示数据（生产不要用）
SEED_DEMO=1 sudo -E bash install/test_deploy.sh

# 生产无人值守（明确知晓风险时）
FORCE=1 sudo -E bash install/pro_deploy.sh
```

## 4 服务与日常运维

```bash
systemctl status galaxy        # 状态
systemctl restart galaxy       # 重启（改代码/配置后）
systemctl stop galaxy          # 停止
journalctl -u galaxy -f        # 实时日志
journalctl -u galaxy -n 100    # 最近 100 行

systemctl list-timers 'galaxy-*'          # 三条定时任务
systemctl status galaxy-close-expired.timer
journalctl -u galaxy-consume-notifications.service -n 50

nginx -t && systemctl reload nginx        # 改 Nginx 后
tail -f /var/log/nginx/galaxy-prod.error.log
```

健康检查：

```bash
curl -s http://127.0.0.1:8000/health/live/
curl -s http://127.0.0.1:8000/health/ready/   # 依赖异常时 503
```

## 5 备份与回滚

备份位置：`/var/backups/galaxy/`（数据库 `.sql` + `.sha256`，运行态 `runtime-*.tar.gz`）。

```bash
# 手工备份数据库（部署脚本已内置）
cd /var/opt/galaxy/backend
set -a; . /etc/galaxy/galaxy.env; set +a
mariadb-dump -h "$DB_HOST" -u "$DB_USER" -p"$DB_PASSWORD" "$DB_NAME" > /var/backups/galaxy/manual-$(date +%F-%H%M%S).sql
```

回滚代码：

```bash
git -C /opt/galaxy log --oneline -5
git -C /opt/galaxy checkout <上一提交>
sudo bash /opt/galaxy/install/pro_deploy.sh    # 重新部署并验证
```

回滚数据库（会覆盖当前数据，先停服务）：

```bash
systemctl stop galaxy
mariadb -uroot galaxy < /var/backups/galaxy/galaxy-<时间戳>.sql
systemctl start galaxy
```

## 6 证书

- 路径：`/etc/nginx/ssl/galaxy.pem`（含中间证书的 fullchain）与 `galaxy.key`；
- 替换后：`nginx -t && systemctl reload nginx`；
- `init.sh` 与 `verify-deploy.sh` 会检查 30 天内是否过期；
- 本期不做自动续期（缺口 G-11），到期前人工替换或另行配置 certbot。

## 7 常见问题

| 现象 | 排查 |
| --- | --- |
| `nginx -t` 报证书错误 | 确认两个文件都存在且 PEM 格式正确；私钥与证书匹配 |
| 502 Bad Gateway | `systemctl status galaxy`、`journalctl -u galaxy -n 100` |
| 后台/文档 403 | 来源不在 `ADMIN_ALLOWED_CIDRS`；查看 `/etc/nginx/snippets/galaxy-admin-allowlist.conf` |
| 后台样式 404 | 未 `collectstatic` 或 `/static/` alias 指向错误 |
| 上传图片 403 | `/var/data/galaxy` 属主应为 `galaxy:www-data`、权限 750 |
| 前端构建失败 | `node -v` 必须为 22；重新执行 `init.sh` |
| `/health/ready/` 503 | 数据库或 Redis 不可用；`mariadb`、`redis-cli ping` |
| 部署后 500（CSRF/ALLOWED_HOSTS） | 检查 `/etc/galaxy/galaxy.env` 的域名与 `SECURE_SSL_REDIRECT` |

## 8 与旧 `deploy/` 的关系

`deploy/` 是 I01~I12 期间的历史模板（`/srv/shop` 布局、`shop.service` 命名）。
本迭代起 **`install/` 是唯一部署入口**；`deploy/` 仅作参考，待 `install/` 在测试机稳定运行后再决定是否删除。

## 9 已知缺口

| 编号 | 缺口 | 影响 |
| --- | --- | --- |
| G-11 | 证书自动续期未接入 | 到期需人工替换 |
| G-12 | 无蓝绿/灰度与维护页 | 更新期间有短暂重启窗口 |
| G-13 | 未接监控告警平台 | 依赖 `verify-deploy.sh` 与人工巡检 |
