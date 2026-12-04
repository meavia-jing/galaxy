"""I10-T02：为压测用户离线签发长有效期 access token。

正常登录受 `auth_ip 30/min` / `auth_account 5/min` 限速，且 access token 只有
15 分钟，无法覆盖 2 分钟预热 + 10 分钟压测。本脚本在服务端 venv 内直接签发
6 小时 token（只用于本机压测，产物放 reports 目录、用完即弃）。

用法（WSL，rperf release）：
  cd ~/srv/shop/releases/rperf/backend
  set -a; . ~/srv/shop/shared/rperf.env; set +a
  ../.venv/bin/python /mnt/d/myProject/scripts/i10/10-make-tokens.py --users 50 \
      --out /mnt/d/myProject/docs/testing/reports/perf-tokens.txt
"""
from __future__ import annotations

import argparse
import os
from datetime import timedelta
from pathlib import Path

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.production")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from rest_framework_simplejwt.tokens import AccessToken  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--hours", type=int, default=6)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    User = get_user_model()
    lines = []
    for i in range(args.users):
        username = f"perf_user_{i:03d}"
        user = User.objects.filter(username=username).first()
        if user is None:
            raise SystemExit(f"缺少压测用户 {username}，请先 seed_perf --confirm")
        token = AccessToken.for_user(user)
        token["auth_version"] = user.auth_version
        token.set_exp(lifetime=timedelta(hours=args.hours))
        lines.append(str(token))

    out = Path(args.out)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已签发 {len(lines)} 个 token（{args.hours}h）-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
