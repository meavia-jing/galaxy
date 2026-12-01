"""关闭超时未支付的订单（I04-T04 的原生定时任务）。

用法（在 ``backend/`` 目录下）::

    python manage.py close_expired_orders                       # 单次清理
    python manage.py close_expired_orders --batch-size 200      # 调批次
    python manage.py close_expired_orders --dry-run             # 只看有几单
    python manage.py close_expired_orders --now 2026-12-01T15:00:00+08:00  # 演练

为什么不内置 ``while True`` 定时器
------------------------------------
进程内计时器有两个毛病：进程崩了/重启了它就静默停摆，部署成多副本时每个副本
又各跑一份。把「多久跑一次」交给操作系统，把「跑一次做什么」留在这个命令里，
重启的只是调度器，待关闭的订单还在库中，天然续跑。

调度示例::

    # Linux cron：每分钟一次，超时订单在下一次扫描时关闭（<2 分钟）
    * * * * * cd /srv/app/backend && /srv/app/.venv/bin/python manage.py close_expired_orders

    # systemd timer 同理，OnUnitActiveSec=60
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from apps.orders.lifecycle import close_expired_orders, count_expired_orders


class Command(BaseCommand):
    help = "关闭已过支付时限的待支付订单，并释放其占用库存（可安全重复执行）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            help="每批加锁处理的订单数，默认 100",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="只统计待关闭订单数，不修改数据",
        )
        parser.add_argument(
            "--now",
            type=str,
            default=None,
            help="用指定时间代替当前时间（ISO 8601），用于演练",
        )

    def handle(self, *args, **options):
        now = None
        if options["now"]:
            now = parse_datetime(options["now"])
            if now is None:
                raise CommandError("--now 需为 ISO 8601 时间，例如 2026-12-01T15:00:00+08:00")

        if options["dry_run"]:
            pending = count_expired_orders(now=now)
            self.stdout.write(f"[dry-run] 待关闭 {pending} 单，未修改任何数据")
            return

        closed = close_expired_orders(now=now, batch_size=options["batch_size"])
        if closed:
            self.stdout.write(self.style.SUCCESS(f"已关闭 {closed} 单超时订单，占用库存已释放"))
        else:
            self.stdout.write("没有需要关闭的超时订单")
