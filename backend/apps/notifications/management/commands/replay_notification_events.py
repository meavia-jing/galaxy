"""按 ID 区间人工重放归档事件（I07-T04 部署演示）。

    python manage.py replay_notification_events --source order --from-id 1 --to-id 20
    python manage.py replay_notification_events --source order --from-id 1 --to-id 20 --confirm

三条边界：

* **必须带区间**：没有「重放全部历史」的入口，避免误操作把上线前的事件全推给用户；
* **默认只统计**：不加 ``--confirm`` 不写库（与 ``purge_e2e_data`` 一致的安全默认）；
* **仍然幂等**：入队走同一张 Outbox 的唯一键，重复重放同一区间不会产生重复通知。

重放只负责入队，投递仍由 ``consume_notifications`` 完成；重放不会改动发布切点。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.notifications.models import NotificationOutbox
from apps.notifications.services import enqueue_replay

SOURCES = (
    NotificationOutbox.Source.ORDER,
    NotificationOutbox.Source.COUPON,
    NotificationOutbox.Source.CONVERSATION,
)


class Command(BaseCommand):
    help = "按源事件 ID 区间重放归档事件（默认只统计，加 --confirm 才入队）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            required=True,
            choices=SOURCES,
            help="order=订单事件，coupon=领券事件，conversation=客服回复（仅 agent 消息）",
        )
        parser.add_argument("--from-id", type=int, required=True, help="起始事件 ID（含）")
        parser.add_argument("--to-id", type=int, required=True, help="结束事件 ID（含）")
        parser.add_argument(
            "--confirm", action="store_true", help="真的入队；不加只统计区间内有几条事件"
        )

    def handle(self, *args, **options):
        source = options["source"]
        from_id = int(options["from_id"])
        to_id = int(options["to_id"])
        if from_id < 1 or to_id < from_id:
            raise CommandError("重放区间必须满足 1 <= from_id <= to_id")

        # dry-run 与真跑走同一条统计路径，只是不写库：数字必须完全一致。
        stats = enqueue_replay(
            source=source, from_id=from_id, to_id=to_id, now=None
        ) if options["confirm"] else self._dry_run(source, from_id, to_id)

        prefix = "" if options["confirm"] else "[dry-run] "
        self.stdout.write(
            f"{prefix}来源 {source}，区间 [{from_id}, {to_id}]："
            f"扫描 {stats['scanned']} 条，新入队 {stats['enqueued']} 条"
        )
        if not options["confirm"] and stats["scanned"]:
            self.stdout.write("加 --confirm 才会真正入队；入队后由 consume_notifications 投递")
        if options["confirm"] and not stats["enqueued"]:
            self.stdout.write(
                "没有任何新任务：这些事件此前已入队（唯一键挡下），重放不会产生重复通知"
            )

    def _dry_run(self, source: str, from_id: int, to_id: int) -> dict:
        """统计区间事件数与「尚未入队」的数量，绝不写库。"""
        from apps.coupons.models import CouponEvent
        from apps.orders.models import OrderEvent
        from apps.support.models import Message

        if source == NotificationOutbox.Source.ORDER:
            model = OrderEvent
        elif source == NotificationOutbox.Source.COUPON:
            model = CouponEvent
        else:
            model = Message
        events = model.objects.filter(id__range=(from_id, to_id))
        if source == NotificationOutbox.Source.CONVERSATION:
            # 与真跑口径一致：只统计会被通知的客服回复。
            events = events.filter(sender_role=Message.SenderRole.AGENT)
        existing = set(
            NotificationOutbox.objects.filter(
                source_type=source, source_id__range=(from_id, to_id)
            ).values_list("source_id", flat=True)
        )
        scanned = events.count()
        return {"scanned": scanned, "enqueued": scanned - len(existing)}
