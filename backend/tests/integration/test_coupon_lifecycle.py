"""I06-T03 下单锁券、支付核销、取消与超时释放。"""
from __future__ import annotations

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.coupons.models import Coupon
from apps.orders.models import Order
from apps.payments.models import PaymentAttempt
from tests.support.coupon_fixtures import (
    make_address,
    make_coupon,
    make_sku,
    make_template,
    make_user,
)

TIMEOUT = 60
ORDER_URL = "/api/v1/checkout/orders/"
PAY_URL = "/api/v1/orders/{order_no}/mock-payments/"
CANCEL_URL = "/api/v1/orders/{order_no}/cancel/"

pytestmark = pytest.mark.django_db


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def create_order(client, sku, address, coupon, key):
    return client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 1}],
            "address_id": str(address.pk),
            "coupon_id": str(coupon.pk),
            "idempotency_key": key,
        },
        format="json",
    )


def run_concurrently(calls):
    barrier = threading.Barrier(len(calls))
    results: list[tuple[str, object] | None] = [None] * len(calls)

    def worker(index: int, call) -> None:
        try:
            barrier.wait(timeout=TIMEOUT)
            results[index] = ("ok", call())
        except Exception as exc:  # noqa: BLE001 - 保留异常供断言
            results[index] = ("error", exc)
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(index, call), daemon=True)
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=TIMEOUT)
    assert not any(thread.is_alive() for thread in threads), "线程超时，疑似死锁"
    return results


def test_int_coupon_18_second_order_cannot_lock_same_coupon():
    """[INT-COUPON-18][I06-T03] 同一张券已有待支付订单时，第二单被拒绝。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00", stock=5)
    coupon = make_coupon(user)
    client = client_for(user)

    first = create_order(client, sku, address, coupon, "cp-lock-a")
    second = create_order(client, sku, address, coupon, "cp-lock-b")

    assert first.status_code == 201, first.data
    assert second.status_code == 409, second.data
    assert second.data["error"]["code"] == "COUPON_LOCKED"
    assert Order.objects.filter(user=user).count() == 1


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_int_coupon_19_concurrent_two_orders_one_coupon_one_lock():
    """[INT-COUPON-19][I06-T03] 同一券并发两单：最多一单锁定成功。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00", stock=5)
    coupon = make_coupon(user)

    def submit(key):
        def call():
            response = create_order(client_for(user), sku, address, coupon, key)
            return response.status_code, response.data.get("error", {}).get("code", "")

        return call

    results = run_concurrently([submit("cp-conc-a"), submit("cp-conc-b")])

    errors = [value for status, value in results if status == "error"]
    payloads = [value for status, value in results if status == "ok"]
    assert not errors, errors
    assert sum(1 for code, _ in payloads if code == 201) == 1, payloads
    assert sum(1 for code, error in payloads if code == 409 and error == "COUPON_LOCKED") == 1, payloads
    assert Order.objects.filter(user=user).count() == 1
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.LOCKED


def test_int_coupon_20_payment_redeems_coupon_once():
    """[INT-COUPON-20][I06-T03] 支付核销一次：成功后券变 used，再付被 409 拒绝。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user)
    client = client_for(user)
    created = create_order(client, sku, address, coupon, "cp-pay-1")
    order_no = created.data["order_no"]

    first = client.post(
        PAY_URL.format(order_no=order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="cp-pay-key-1",
    )
    second = client.post(
        PAY_URL.format(order_no=order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="cp-pay-key-2",
    )

    assert first.status_code == 201, first.data
    assert second.status_code == 409, second.data
    assert second.data["error"]["code"] == "ORDER_NOT_PAYABLE"
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.USED
    assert coupon.used_order.order_no == order_no
    assert PaymentAttempt.objects.filter(order__order_no=order_no, result="success").count() == 1


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_int_coupon_21_concurrent_two_payments_redeem_once():
    """[INT-COUPON-21][I06-T03] 同一单两个并发支付：只有一个成功，券只核销一次。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user)
    created = create_order(client_for(user), sku, address, coupon, "cp-pay-conc")
    order_no = created.data["order_no"]

    def payer(key):
        def call():
            response = client_for(user).post(
                PAY_URL.format(order_no=order_no),
                {"result": "success"},
                format="json",
                HTTP_IDEMPOTENCY_KEY=key,
            )
            return response.status_code

        return call

    results = run_concurrently([payer("cp-pay-c1"), payer("cp-pay-c2")])

    errors = [value for status, value in results if status == "error"]
    statuses = [value for status, value in results if status == "ok"]
    assert not errors, errors
    assert statuses.count(201) == 1, statuses
    assert statuses.count(409) == 1, statuses
    order = Order.objects.get(order_no=order_no)
    assert order.status == Order.Status.PAID
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.USED
    assert PaymentAttempt.objects.filter(order=order, result="success").count() == 1


def test_int_coupon_22_cancel_releases_unexpired_coupon_for_reuse():
    """[INT-COUPON-22][I06-T03] 取消订单释放未过期券，券可再次下单复用。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00", stock=5)
    coupon = make_coupon(user)
    client = client_for(user)

    first = create_order(client, sku, address, coupon, "cp-cancel-1")
    cancelled = client.post(CANCEL_URL.format(order_no=first.data["order_no"]), {}, format="json")

    assert cancelled.status_code == 200, cancelled.data
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.UNUSED
    assert coupon.locked_order_id is None

    second = create_order(client, sku, address, coupon, "cp-cancel-2")
    assert second.status_code == 201, second.data
    assert second.data["discount_amount"] == "10.00"


def test_int_coupon_23_cancel_releasing_expired_coupon_keeps_it_unusable():
    """[INT-COUPON-23][I06-T03] 释放时券已过期：变 expired，下一单不可复用。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00", stock=5)
    coupon = make_coupon(user)
    client = client_for(user)
    created = create_order(client, sku, address, coupon, "cp-exp-1")

    Coupon.objects.filter(pk=coupon.pk).update(
        valid_until=timezone.now() - timedelta(minutes=1)
    )
    cancelled = client.post(CANCEL_URL.format(order_no=created.data["order_no"]), {}, format="json")

    assert cancelled.status_code == 200, cancelled.data
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.EXPIRED

    again = create_order(client, sku, address, coupon, "cp-exp-2")
    assert again.status_code == 409, again.data
    assert again.data["error"]["code"] == "COUPON_EXPIRED"


def test_int_coupon_24_coupon_expired_before_order_can_still_be_redeemed():
    """[INT-COUPON-24][I06-T03] 券先到期但订单未到期：支付仍可核销一次。"""
    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00")
    coupon = make_coupon(user)
    client = client_for(user)
    created = create_order(client, sku, address, coupon, "cp-cross-1")
    order_no = created.data["order_no"]

    Coupon.objects.filter(pk=coupon.pk).update(
        valid_until=timezone.now() - timedelta(minutes=1)
    )
    paid = client.post(
        PAY_URL.format(order_no=order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="cp-cross-pay",
    )

    assert paid.status_code == 201, paid.data
    assert paid.data["order_status"] == "paid"
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.USED


def test_int_coupon_25_timeout_close_releases_coupon():
    """[INT-COUPON-25][I06-T03] 超时关闭释放券：订单 closed、券回 unused。"""
    from apps.orders.lifecycle import close_expired_orders

    user = make_user()
    address = make_address(user)
    sku = make_sku(price="100.00", stock=5)
    coupon = make_coupon(user)
    created = create_order(client_for(user), sku, address, coupon, "cp-timeout-1")
    Order.objects.filter(order_no=created.data["order_no"]).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    assert close_expired_orders() == 1

    order = Order.objects.get(order_no=created.data["order_no"])
    assert order.status == Order.Status.CLOSED
    coupon.refresh_from_db()
    assert coupon.status == Coupon.Status.UNUSED
    assert coupon.locked_order_id is None
