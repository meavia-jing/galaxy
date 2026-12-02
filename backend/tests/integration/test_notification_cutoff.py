"""发布切点：单行记录、归档数量自校验、只读命令与缺失时的硬报错（I07-T04）。

切点由 ``notifications.0002_capture_cutoff`` 数据迁移写入，测试库建库时执行，
因此这里断言的是「迁移跑过之后的状态」：

* 测试库里源事件为 0（切点 0 / 归档 0），用例新建的事件 id 一定大于切点；
* 归档数量必须恒等于「id ≤ 切点最大 ID」的实际条数，否则说明历史事件被删过。
"""
from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.coupons.models import CouponEvent
from apps.notifications.models import NotificationCutoff
from apps.orders.models import Order, OrderEvent
from tests.support.coupon_fixtures import make_coupon, make_user

pytestmark = pytest.mark.django_db


def make_order_event(user, event_type: str = OrderEvent.Type.CREATED) -> OrderEvent:
    """直接建订单与事件：切点用例只关心事件表，不关心下单链路。"""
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


def test_int_notif_01_cutoff_row_is_single_and_recorded():
    """[INT-NOTIF-01][I07-T04] 切点只有一行，且带时间与说明，可抄进发布记录。"""
    rows = NotificationCutoff.objects.all()
    assert rows.count() == 1

    cutoff = rows.first()
    assert cutoff.captured_at is not None
    assert cutoff.note
    assert cutoff.order_event_max_id >= 0
    assert cutoff.coupon_event_max_id >= 0


def test_int_notif_02_archived_counts_match_events_before_cutoff():
    """[INT-NOTIF-02][I07-T04] 归档数量与切点内实际事件条数一致；新事件在切点之后。"""
    user = make_user(prefix="notif")
    cutoff = NotificationCutoff.objects.first()

    event = make_order_event(user)
    coupon = make_coupon(user)
    coupon_event = CouponEvent.objects.create(
        coupon=coupon,
        user=user,
        event_key=f"{coupon.coupon_no}:claimed",
    )

    # 新事件一定晚于切点，消费者只处理 id > 切点 的部分。
    assert event.pk > cutoff.order_event_max_id
    assert coupon_event.pk > cutoff.coupon_event_max_id

    assert OrderEvent.objects.filter(id__lte=cutoff.order_event_max_id).count() == (
        cutoff.archived_order_events
    )
    assert CouponEvent.objects.filter(id__lte=cutoff.coupon_event_max_id).count() == (
        cutoff.archived_coupon_events
    )


def test_int_notif_03_show_command_prints_and_verifies():
    """[INT-NOTIF-03][I07-T04] 只读命令输出切点、归档数量与校验结论。"""
    out = StringIO()
    call_command("show_notification_cutoff", stdout=out)

    output = out.getvalue()
    assert "切点时间" in output
    assert "订单事件" in output
    assert "领券事件" in output
    assert "切点归档数量校验通过" in output


def test_int_notif_04_show_command_fails_without_cutoff():
    """[INT-NOTIF-04][I07-T04] 切点被删时命令拒绝打印 0，改为报错。"""
    NotificationCutoff.objects.all().delete()

    with pytest.raises(CommandError):
        call_command("show_notification_cutoff", stdout=StringIO())
