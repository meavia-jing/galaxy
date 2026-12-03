"""只读展示通知发布切点与归档数量（I07-T04）。

上线后要能一眼回答「切点在哪、归档了多少条、发布时间是什么」，
这些数字要抄进发布记录，所以单独给一个只读命令，不提供任何写入参数。
"""
from django.core.management.base import BaseCommand, CommandError

from apps.coupons.models import CouponEvent
from apps.notifications.models import NotificationCutoff
from apps.orders.models import OrderEvent
from apps.support.models import Message


class Command(BaseCommand):
    help = "展示通知发布切点、归档数量与当前源事件规模（只读，不写库）"

    def handle(self, *args, **options):
        cutoff = NotificationCutoff.objects.order_by("pk").first()
        if cutoff is None:
            # 切点缺失时消费者会拒绝运行；这里也明确报错，而不是打印 0 让人误判。
            raise CommandError(
                "找不到通知发布切点（notifications_cutoff 为空）；"
                "请确认 notifications.0002_capture_cutoff 已执行"
            )

        order_total = OrderEvent.objects.count()
        coupon_total = CouponEvent.objects.count()
        cut_order = OrderEvent.objects.filter(id__lte=cutoff.order_event_max_id).count()
        cut_coupon = CouponEvent.objects.filter(id__lte=cutoff.coupon_event_max_id).count()

        self.stdout.write(f"切点时间：{cutoff.captured_at:%Y-%m-%d %H:%M:%S}")
        self.stdout.write(f"说明：{cutoff.note}")
        self.stdout.write(
            "订单事件：切点最大 ID={0}，归档 {1} 条（登记值 {2}），当前共 {3} 条".format(
                cutoff.order_event_max_id,
                cut_order,
                cutoff.archived_order_events,
                order_total,
            )
        )
        self.stdout.write(
            "领券事件：切点最大 ID={0}，归档 {1} 条（登记值 {2}），当前共 {3} 条".format(
                cutoff.coupon_event_max_id,
                cut_coupon,
                cutoff.archived_coupon_events,
                coupon_total,
            )
        )

        # 客服回复：只有 agent 发的消息会生成通知，统计口径与消费者一致。
        message_total = Message.objects.filter(
            sender_role=Message.SenderRole.AGENT
        ).count()
        cut_message = Message.objects.filter(
            sender_role=Message.SenderRole.AGENT, id__lte=cutoff.message_max_id
        ).count()
        self.stdout.write(
            "客服回复：切点最大 ID={0}，切点内客服消息 {1} 条，当前共 {2} 条".format(
                cutoff.message_max_id,
                cut_message,
                message_total,
            )
        )

        if cut_order != cutoff.archived_order_events or (
            cut_coupon != cutoff.archived_coupon_events
        ):
            # 源事件是只追加的，正常情况下两者必然相等；不等说明有人删过历史事件。
            self.stdout.write(
                self.style.WARNING(
                    "归档数量与切点内实际条数不一致：可能有历史事件被删除，请人工核对"
                )
            )
            raise CommandError("切点归档数量校验失败")
        self.stdout.write(self.style.SUCCESS("切点归档数量校验通过"))
