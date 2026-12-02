"""Outbox 消费：幂等重放、退避与上限、中断恢复、可见时延（I07-T01）。

四组断言对应 T01 的四条验收点，全部走真实服务层与真实命令（不 mock 状态机）：

* ``INT-NOTIF-05/06`` 同一条事件消费 20 次、删掉 Outbox 再消费，通知数恒为 1；
* ``INT-NOTIF-07`` 失败后 ``attempts`` 与 ``next_attempt_at`` 递增，第 11 次转 failed；
* ``INT-NOTIF-08`` 僵死 ``processing`` 可被回收并最终完成；
* ``INT-NOTIF-09`` 一次消费后通知立即可见，且切点之前的事件不入队。
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.notifications.models import Notification, NotificationCutoff, NotificationOutbox
from apps.notifications.services import consume
from apps.orders.models import Order, OrderEvent
from tests.support.coupon_fixtures import make_coupon, make_user

pytestmark = pytest.mark.django_db


def make_order_event(user, event_type: str = OrderEvent.Type.CREATED) -> OrderEvent:
    order = Order.objects.create(
        user=user,
        subtotal="10.00",
        discount_amount="0.00",
        shipping_amount="0.00",
        payable_amount="10.00",
    )
    return OrderEvent.objects.create(
        order=order,
        event_key=f"{order.order_no}:{event_type}",
        event_type=event_type,
        to_status=order.status,
    )


def test_int_notif_05_replay_twenty_times_yields_single_notification():
    """[INT-NOTIF-05][I07-T01] 同一事件消费 20 次，只产生一条通知。"""
    user = make_user(prefix="notif")
    make_order_event(user)

    now = timezone.now()
    for _ in range(20):
        consume(now=now)

    assert Notification.objects.filter(user=user).count() == 1
    outbox = NotificationOutbox.objects.get(user=user)
    assert outbox.status == NotificationOutbox.Status.DONE
    assert outbox.attempts == 1


def test_int_notif_06_restart_after_outbox_loss_still_single_notification():
    """[INT-NOTIF-06][I07-T01] 删掉 Outbox 后重新消费（模拟中断），仍只有一条通知。"""
    user = make_user(prefix="notif")
    make_order_event(user)
    consume(now=timezone.now())
    assert Notification.objects.filter(user=user).count() == 1

    NotificationOutbox.objects.all().delete()
    consume(now=timezone.now())

    assert Notification.objects.filter(user=user).count() == 1
    assert NotificationOutbox.objects.get(user=user).status == (
        NotificationOutbox.Status.DONE
    )


def test_int_notif_07_retry_backoff_and_attempt_cap():
    """[INT-NOTIF-07][I07-T01] 退避时间递增，首次 + 10 次重试后转 failed 不再重试。"""
    user = make_user(prefix="notif")
    event = make_order_event(user, event_type="mystery")

    now = timezone.now()
    consume(now=now)
    outbox = NotificationOutbox.objects.get(source_id=event.pk)
    assert outbox.status == NotificationOutbox.Status.PENDING
    assert outbox.attempts == 1
    assert outbox.next_attempt_at == now + timedelta(seconds=30)
    assert "未登记的源事件类型" in outbox.last_error

    # 未到退避时间不再处理
    consume(now=now + timedelta(seconds=29))
    outbox.refresh_from_db()
    assert outbox.attempts == 1

    for _ in range(20):
        outbox.refresh_from_db()
        if outbox.status == NotificationOutbox.Status.FAILED:
            break
        consume(now=outbox.next_attempt_at)

    outbox.refresh_from_db()
    assert outbox.status == NotificationOutbox.Status.FAILED
    assert outbox.attempts == 11
    assert Notification.objects.filter(user=user).count() == 0


def test_int_notif_08_stale_processing_is_recovered():
    """[INT-NOTIF-08][I07-T01] 僵死的 processing 被回收后仍能完成投递。"""
    user = make_user(prefix="notif")
    event = make_order_event(user)
    now = timezone.now()
    consume(now=now)

    outbox = NotificationOutbox.objects.get(source_id=event.pk)
    Notification.objects.all().delete()
    # 模拟「抢占了但进程被 kill」：状态 processing，锁定时间在 6 分钟前。
    NotificationOutbox.objects.filter(pk=outbox.pk).update(
        status=NotificationOutbox.Status.PROCESSING,
        locked_at=now - timedelta(minutes=6),
        attempts=0,
    )

    now = now + timedelta(minutes=6)
    stats = consume(now=now)

    outbox.refresh_from_db()
    assert stats["recovered"] == 1
    assert outbox.status == NotificationOutbox.Status.DONE
    assert Notification.objects.filter(user=user).count() == 1


def test_int_notif_09_event_visible_after_single_run_and_cutoff_respected():
    """[INT-NOTIF-09][I07-T01] 一次消费即可见；切点之前的事件不补发。"""
    user = make_user(prefix="notif")
    old = make_order_event(user)
    cutoff = NotificationCutoff.objects.first()
    NotificationCutoff.objects.filter(pk=cutoff.pk).update(order_event_max_id=old.pk)

    new = make_order_event(user, event_type=OrderEvent.Type.PAID)
    started = timezone.now()
    consume(now=started)

    notifications = Notification.objects.filter(user=user)
    assert notifications.count() == 1
    row = notifications.first()
    assert row.order_no == new.order.order_no
    # 正常路径下「发生 → 可见」只差一次消费，远小于验收要求的 2 分钟。
    assert row.created_at - started < timedelta(minutes=2)
    assert NotificationOutbox.objects.filter(source_id=old.pk).count() == 0


def test_int_notif_10_coupon_event_becomes_notification():
    """[INT-NOTIF-10][I07-T01] 领券事件同样入队并生成一条通知。"""
    from apps.coupons.models import CouponEvent

    user = make_user(prefix="notif")
    coupon = make_coupon(user)
    CouponEvent.objects.create(
        coupon=coupon, user=user, event_key=f"{coupon.coupon_no}:claimed"
    )

    consume(now=timezone.now())

    row = Notification.objects.get(user=user)
    assert row.category == Notification.Category.COUPON
    assert row.coupon_no == coupon.coupon_no
    assert row.link == "/coupons"


def test_int_notif_21_events_beyond_one_batch_are_not_starved():
    """[INT-NOTIF-21][I07-T01] 事件多于一批时，后面的新事件不会被已入队的批次永久挡住。

    入队查询必须跳过「已有投递任务」的事件（``NOT EXISTS``）。若只按
    ``id > 切点`` 取前 ``batch_size`` 条，第二批就会一直撞在最老的已入队行上，
    新事件永远轮不到——这里用批大小 2、5 条事件复现并断言逐批推进。
    """
    from apps.notifications.services import enqueue_new_events

    user = make_user(prefix="notif")
    order = Order.objects.create(
        user=user,
        subtotal="10.00",
        discount_amount="0.00",
        shipping_amount="0.00",
        payable_amount="10.00",
    )
    types = [
        OrderEvent.Type.CREATED,
        OrderEvent.Type.PAID,
        OrderEvent.Type.SHIPPED,
        OrderEvent.Type.COMPLETED,
        OrderEvent.Type.CANCELLED,
    ]
    for event_type in types:
        OrderEvent.objects.create(
            order=order,
            event_key=f"{order.order_no}:{event_type}",
            event_type=event_type,
            to_status="pending_payment",
        )
    cutoff = NotificationCutoff.objects.first()
    NotificationCutoff.objects.filter(pk=cutoff.pk).update(order_event_max_id=0)

    now = timezone.now()
    assert enqueue_new_events(now=now, batch_size=2) == {"scanned": 2, "enqueued": 2}
    # 第二批必须继续前进（旧实现这里固定是 0，5 条事件里后 3 条永远不入队）。
    assert enqueue_new_events(now=now, batch_size=2)["enqueued"] == 2
    assert enqueue_new_events(now=now, batch_size=2)["enqueued"] == 1
    # 全部入队后不再重复扫描出任何待办行。
    assert enqueue_new_events(now=now, batch_size=2) == {"scanned": 0, "enqueued": 0}
    assert NotificationOutbox.objects.filter(source_type="order").count() == 5

    consume(now=now)
    assert Notification.objects.filter(user=user).count() == 5

