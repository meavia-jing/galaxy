"""I09 判定证据包入口：采集 §1~§4 的 18 行证据，生成可翻看的 HTML 图册。

用法（仓库根目录，先确保后端可 import、数据库可用）：

    .venv\\Scripts\\python.exe scripts\\evidence_i09.py
    node scripts/evidence_i09_ui.js          # 浏览器补图 + 轮询实测
    node scripts/evidence_i09_ui.js --finalize   # 已补过图时只回填数字
    .venv\\Scripts\\python.exe scripts\\evidence_i09.py --cleanup

退出码：0 全部场景脚本实测通过；1 有场景失败（图册照样生成，便于对照）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

import os  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402

from scripts.evidence_i09 import backend, frontend, t03  # noqa: E402
from scripts.evidence_i09.common import (  # noqa: E402
    PWD,
    ROWS,
    cleanup,
    mk_sku,
    mk_user,
    poll_fixture,
    sweep_stale,
)
from scripts.evidence_i09.render import meta_now, write_fixtures, write_html  # noqa: E402

if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]


def build_env() -> dict:
    return {
        "owner": mk_user("owner"),
        "stranger": mk_user("stranger"),
        "a1": mk_user("agent1", role="agent"),
        "a2": mk_user("agent2", role="agent"),
        "admin": mk_user("admin", role="admin"),
        "sku": mk_sku("main"),
        "password": PWD,
        "py": sys.version.split()[0],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 I09 判定证据图册")
    parser.add_argument("--cleanup", action="store_true", help="只清理 i09ev_ 临时数据后退出")
    parser.add_argument("--keep", action="store_true", help="保留临时数据（默认保留，供浏览器补图）")
    args = parser.parse_args()

    sweep_stale()
    if args.cleanup:
        return 0

    env = build_env()
    backend.t01(env)
    backend.t02(env)
    t03.t03(env)
    poll_fixture(env)
    frontend.t04()

    html_path = write_html(meta_now(env))
    fixtures = write_fixtures(env)

    failed = [r["id"] for r in ROWS if r["status"] == "fail"]
    print(f"\n证据图册：{html_path}")
    print(f"截图脚本数据：{fixtures}")
    for row in ROWS:
        print(f"  {row['id']:<6} {row['status']:<8} {row['title']}")
    print(f"\n{len(ROWS)} 张卡，脚本实测失败 {len(failed)} 项" + (f"：{failed}" if failed else "（全绿）"))
    if not args.keep:
        pass
    print("下一步：node scripts/evidence_i09_ui.js")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
