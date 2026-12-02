"""人工重放：区间入队、绕过切点、重复重放不产生重复通知（I07-T04）。

对应 `迭代计划文档.md` §9 I07-T04 的部署演示口径：

* ``INT-NOTIF-22`` dry-run 不写库，统计与真跑一致；
* ``INT-NOTIF-23`` 重放切点之前的归档事件可以入队并生成通知（切点本身不被改动）；
* ``INT-NOTIF-24`` 同一区间重放两次，通知数不变（唯一键幂等）；
* ``INT-NOTIF-25`` 参数校验：来源非法 / 区间倒置时命令以非零码退出。
"""
from __future__ import annotations

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.notifications.models import Notification, NotificationCutoff, NotificationOutbox
from apps.notifications.services import consume
from apps.orders.models import Order, OrderEvent
from tests.support.coupon_fixtures import make_user

pytestmark = pytest.mark.django_db


def seed_events(user, count: int = 2) -> tuple[Order, list[OrderEvent]]:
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
    events = [
        OrderEvent.objects.create(
            order=order,
            event_key=f"{order.order_no}:{event_type}",
            event_type=event_type,
            to_status="pending_payment",
        )
        for event_type in types[:count]
    ]
    return order, events


def archive(events) -> None:
    """把切点推到这些事件之后，模拟「上线前就已存在」的归档事件。"""
    cutoff = NotificationCutoff.objects.first()
    NotificationCutoff.objects.filter(pk=cutoff.pk).update(
        order_event_max_id=events[-1].pk,
        archived_order_events=OrderEvent.objects.filter(id__lte=events[-1].pk).count(),
    )


def test_int_notif_22_dry_run_reports_without_writing(make_user, capsys):
    """[INT-NOTIF-22][I07-T04] 不加 --confirm 只统计，不写 Outbox。"""
    user = make_user()
    _, events = seed_events(user, count=2)
    archive(events)

    call_command(
        "replay_notification_events",
        source="order",
        **{"from_id": events[0].pk, "to_id": events[-1].pk},
    )
    output = capsys.readouterr().out
    assert "[dry-run]" in output
    assert "扫描 2 条，新入队 2 条" in output
    assert NotificationOutbox.objects.count() == 0


def test_int_notif_23_replay_archived_events_bypasses_cutoff(make_user):
    """[INT-NOTIF-23][I07-T04] 归档事件可人工重放，切点保持不变。"""
    user = make_user()
    _, events = seed_events(user, count=2)
    archive(events)
    cutoff = NotificationCutoff.objects.first()
    cutoff_before = (cutoff.order_event_max_id, cutoff.archived_order_events)

    # 正常消费看不到归档事件。
    consume(now=timezone.now())
    assert Notification.objects.filter(user=user).count() == 0

    call_command(
        "replay_notification_events",
        source="order",
        **{"from_id": events[0].pk, "to_id": events[-1].pk},
        confirm=True,
    )
    consume(now=timezone.now())

    assert Notification.objects.filter(user=user).count() == 2
    assert NotificationOutbox.objects.filter(is_replay=True).count() == 2
    cutoff.refresh_from_db()
    assert (cutoff.order_event_max_id, cutoff.archived_order_events) == cutoff_before


def test_int_notif_24_replaying_same_range_twice_is_idempotent(make_user):
    """[INT-NOTIF-24][I07-T04] 同一区间重放两次，通知数恒为 2。"""
    user = make_user()
    _, events = seed_events(user, count=2)
    archive(events)
    kwargs = dict(
        source="order", **{"from_id": events[0].pk, "to_id": events[-1].pk}, confirm=True
    )

    call_command("replay_notification_events", **kwargs)
    consume(now=timezone.now())
    assert Notification.objects.filter(user=user).count() == 2

    call_command("replay_notification_events", **kwargs)
    consume(now=timezone.now())
    assert Notification.objects.filter(user=user).count() == 2
    assert NotificationOutbox.objects.count() == 2


def test_int_notif_25_rejects_invalid_range():
    """[INT-NOTIF-25][I07-T04] 区间倒置与非法来源都被拒绝（不静默全量重放）。"""
    with pytest.raises(CommandError):
        call_command(
            "replay_notification_events",
            source="order",
            **{"from_id": 5, "to_id": 1},
            confirm=True,
        )
    with pytest.raises(CommandError):
        call_command(
            "replay_notification_events",
            source="coupon",
            **{"from_id": 1, "to_id": 0},
            confirm=True,
        )
