"""七类事件 → 通知，回滚零通知，只发给资源所属用户（I07-T02）。

覆盖 ``迭代计划文档.md`` §9 I07-T02 的三条验收点：

* ``INT-NOTIF-11`` 订单事件（创建/支付/取消/关闭/发货/完成）各一条通知；
* ``INT-NOTIF-12`` 领券事件一条通知，且与领取在同一事务（回滚则零事件零通知）；
* ``INT-NOTIF-13`` 业务回滚不生成通知；
* ``INT-NOTIF-14`` 通知只发给资源所属用户，别人一条都看不到；
* ``INT-NOTIF-15`` 六类订单事件全部有映射，漏一类即失败。

事件由真实业务路径产生：下单走 ``POST /checkout/orders/``，支付走模拟支付接口，
取消与超时关闭走生命周期服务，发货/收货走运营与本人接口，领券走真实领取服务。
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.coupons.models import CouponEvent
from apps.coupons.services import claim_coupon
from apps.notifications.models import Notification, NotificationOutbox
from apps.notifications.services import consume
from apps.orders.lifecycle import close_expired_orders
from apps.orders.models import Order, OrderEvent
from common.exceptions import BusinessError
from tests.support.coupon_fixtures import make_sku, make_template

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"
OPERATOR = get_user_model().Role.OPERATOR


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def make_address(user) -> Address:
    return Address.objects.create(
        user=user,
        recipient="通知收件人",
        phone="13800138010",
        province="广东省",
        city="深圳市",
        district="南山区",
        detail="通知路 10 号",
        is_default=True,
    )


def create_order(user, sku) -> Order:
    response = client_for(user).post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 1}],
            "address_id": str(make_address(user).pk),
            "idempotency_key": f"notif-{uuid.uuid4().hex[:10]}",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return Order.objects.get(order_no=response.data["order_no"])


def test_int_notif_11_six_order_events_become_notifications(make_user):
    """[INT-NOTIF-11][I07-T02] 创建/支付/发货/完成/取消/关闭六类事件各一条通知。"""
    buyer = make_user()
    operator = make_user(role=OPERATOR)
    sku = make_sku(price="30.00", stock=10)

    paid = create_order(buyer, sku)
    client_for(buyer).post(
        f"/api/v1/orders/{paid.order_no}/mock-payments/",
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=f"pay-{uuid.uuid4().hex[:10]}",
    )
    client_for(operator).post(f"/api/v1/orders/{paid.order_no}/ship/", {}, format="json")
    client_for(buyer).post(
        f"/api/v1/orders/{paid.order_no}/confirm-receipt/", {}, format="json"
    )

    cancelled = create_order(buyer, sku)
    client_for(buyer).post(f"/api/v1/orders/{cancelled.order_no}/cancel/", {}, format="json")

    closed = create_order(buyer, sku)
    Order.objects.filter(pk=closed.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    close_expired_orders(now=timezone.now())

    consume(now=timezone.now())

    keys = set(Notification.objects.filter(user=buyer).values_list("event_key", flat=True))
    assert keys == {
        f"order:{paid.order_no}:created",
        f"order:{paid.order_no}:paid",
        f"order:{paid.order_no}:shipped",
        f"order:{paid.order_no}:completed",
        f"order:{cancelled.order_no}:created",
        f"order:{cancelled.order_no}:cancelled",
        f"order:{closed.order_no}:created",
        f"order:{closed.order_no}:closed",
    }
    # 订单侧确实产生了这八条源事件，通知数与之一致（不多不少）。
    assert OrderEvent.objects.filter(order__user=buyer).count() == 8


def test_int_notif_12_claim_writes_event_in_same_transaction(make_user):
    """[INT-NOTIF-12][I07-T02] 领券写一条事件并生成一条通知，券号为快照。"""
    user = make_user()
    template = make_template()

    coupon = claim_coupon(user, template.pk)
    consume(now=timezone.now())

    event = CouponEvent.objects.get(coupon=coupon)
    assert event.event_key == f"{coupon.coupon_no}:claimed"
    assert event.user_id == user.pk

    notification = Notification.objects.get(user=user)
    assert notification.category == Notification.Category.COUPON
    assert notification.coupon_no == coupon.coupon_no
    assert notification.title == "优惠券已到账"


def test_int_notif_13_rollback_leaves_no_event_and_no_notification(make_user):
    """[INT-NOTIF-13][I07-T02] 领取回滚时事件与通知都不存在。"""
    user = make_user()
    template = make_template(total_quantity=1)
    claim_coupon(user, template.pk)
    CouponEvent.objects.all().delete()

    other = make_user()
    with pytest.raises(BusinessError):
        # 总量 1 已被领完，第二次领取走「已领完」分支回滚。
        claim_coupon(other, template.pk)

    assert CouponEvent.objects.count() == 0
    consume(now=timezone.now())
    assert Notification.objects.filter(user=other).count() == 0


def test_int_notif_14_notifications_only_go_to_resource_owner(make_user):
    """[INT-NOTIF-14][I07-T02] 订单/领券通知只发给资源所属用户，他人零通知。"""
    buyer = make_user()
    stranger = make_user()
    sku = make_sku(price="20.00", stock=5)

    create_order(buyer, sku)
    claim_coupon(buyer, make_template().pk)
    consume(now=timezone.now())

    assert Notification.objects.filter(user=buyer).count() == 2
    assert Notification.objects.filter(user=stranger).count() == 0
    assert NotificationOutbox.objects.filter(user=stranger).count() == 0


def test_int_notif_15_all_order_event_types_are_mapped():
    """[INT-NOTIF-15][I07-T02] 六类订单事件全部有映射，漏一类即失败。"""
    from apps.notifications.events import ORDER_MESSAGES

    assert set(ORDER_MESSAGES) == {
        OrderEvent.Type.CREATED,
        OrderEvent.Type.PAID,
        OrderEvent.Type.CANCELLED,
        OrderEvent.Type.CLOSED,
        OrderEvent.Type.SHIPPED,
        OrderEvent.Type.COMPLETED,
    }
