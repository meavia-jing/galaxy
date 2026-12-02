"""I07 首次上线的发布切点（数据迁移）。

为什么用迁移而不是手工命令：切点必须「部署执行 ``migrate`` 的那一刻」固定住，
否则上线时很容易忘记跑命令，消费者会把全部历史订单事件当成新事件，
一次给所有用户补发几十条通知。写成数据迁移后，它和建表在同一个事务里，
不可能被跳过。

切点做三件事：

1. 记下 ``OrderEvent`` / ``CouponEvent`` 当前最大 ID；
2. 记下这两个 ID 之内的历史事件条数（归档数量，只计数，不复制、不生成通知）；
3. 消费者只处理 ``source_id > 切点``，切点前的历史事件保持原样留在源表里。

回退时删除切点行即可；已生成的通知不回收（通知是用户可见数据，回退迁移
不代表可以抹掉用户已读/未读记录），这一边界写在 ``docs/plans/I07.md`` §10。
"""
from django.db import migrations
from django.utils import timezone

NOTE = "I07 首次上线发布切点（notifications.0002 数据迁移）"


def capture_cutoff(apps, schema_editor):
    NotificationCutoff = apps.get_model("notifications", "NotificationCutoff")
    OrderEvent = apps.get_model("orders", "OrderEvent")
    CouponEvent = apps.get_model("coupons", "CouponEvent")

    order_max = OrderEvent.objects.order_by("-id").values_list("id", flat=True).first() or 0
    coupon_max = (
        CouponEvent.objects.order_by("-id").values_list("id", flat=True).first() or 0
    )
    NotificationCutoff.objects.create(
        order_event_max_id=order_max,
        coupon_event_max_id=coupon_max,
        archived_order_events=OrderEvent.objects.filter(id__lte=order_max).count(),
        archived_coupon_events=CouponEvent.objects.filter(id__lte=coupon_max).count(),
        captured_at=timezone.now(),
        note=NOTE,
    )


def drop_cutoff(apps, schema_editor):
    NotificationCutoff = apps.get_model("notifications", "NotificationCutoff")
    NotificationCutoff.objects.filter(note=NOTE).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0001_initial"),
        ("orders", "0002_orderevent"),
        ("coupons", "0002_couponevent"),
    ]

    operations = [
        migrations.RunPython(capture_cutoff, drop_cutoff),
    ]
