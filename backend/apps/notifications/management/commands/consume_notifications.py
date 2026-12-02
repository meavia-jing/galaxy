"""通知消费任务：每分钟一次（I07-T01）。

    python manage.py consume_notifications                # 正常跑一轮
    python manage.py consume_notifications --now 2026-12-02T14:00:00+08:00
    python manage.py consume_notifications --batch-size 200 --max-batches 5

职责边界：

* 只做「入队 + 投递」，**不写业务数据**；
* 切点缺失（``notifications_cutoff`` 为空）时直接退出码 1，绝不退化成
  全量补发历史事件；
* 失败不抛出，任务留在 Outbox 里等下一次调度（或人工查看 ``--verbose``）。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.notifications.services import CutoffMissing, consume


class Command(BaseCommand):
    help = "消费订单/领券事件并生成站内通知（幂等、退避、可恢复）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--batch-size", type=int, default=100, help="每批最多处理多少条（默认 100）"
        )
        parser.add_argument(
            "--max-batches", type=int, default=10, help="单次运行最多处理几批（默认 10）"
        )
        parser.add_argument(
            "--now",
            default="",
            help="注入当前时间（ISO8601），用于演示与测试退避，不给则用服务端时间",
        )

    def handle(self, *args, **options):
        now = timezone.now()
        if options["now"]:
            parsed = parse_datetime(options["now"])
            if parsed is None:
                raise CommandError(f"--now 不是合法的 ISO8601 时间：{options['now']}")
            now = parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)

        try:
            stats = consume(
                now=now,
                batch_size=max(int(options["batch_size"]), 1),
                max_batches=max(int(options["max_batches"]), 1),
            )
        except CutoffMissing as exc:
            # 这里刻意用非零退出码：调度器 / 监控要能发现「切点被删了」。
            raise CommandError(f"{exc}；请勿删除 notifications_cutoff 记录") from exc

        self.stdout.write(
            "回收僵死 {recovered}，扫描 {scanned}，入队 {enqueued}，"
            "完成 {done}，退避 {retried}，失败 {failed}，跳过 {skipped}（{batches} 批）".format(
                **stats
            )
        )
        if stats["failed"]:
            self.stdout.write(
                self.style.WARNING(
                    "存在 failed 任务：见 notifications_outbox.last_error，"
                    "超过 11 次尝试的任务不会自动重试"
                )
            )
