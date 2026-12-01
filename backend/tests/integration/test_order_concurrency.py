"""I04-T03 并发证据：库存不超卖、同幂等键只出一单。

用 ``transaction=True``（等价 ``transactional_db``）让每个线程持有独立连接，
否则 ``select_for_update()`` 不会真的阻塞，测不出行锁是否生效。
"""
from __future__ import annotations

import threading
import uuid
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connections
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order

pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True)]

ORDER_URL = "/api/v1/checkout/orders/"
TIMEOUT = 60

User = get_user_model()


def make_user() -> User:
    return User.objects.create_user(
        username=f"ord_{uuid.uuid4().hex[:12]}", password="Concurrency2026!"
    )


def make_fixtures(stock_total: int) -> tuple[User, Address, SKU]:
    user = make_user()
    address = Address.objects.create(
        user=user,
        recipient="并发下单",
        phone="13700137000",
        province="广东省",
        city="广州市",
        district="天河区",
        detail="体育西路 4 号",
    )
    category = Category.objects.create(
        name="并下单分类", slug=f"conc-order-{uuid.uuid4().hex[:8]}"
    )
    product = Product.objects.create(
        category=category,
        title="并发下单商品",
        slug=f"conc-order-prod-{uuid.uuid4().hex[:8]}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product,
        sku_code=f"CONC-{uuid.uuid4().hex[:8]}",
        price=Decimal("9.90"),
        stock_total=stock_total,
    )
    return user, address, sku


def run_concurrently(calls):
    """同时起跑所有 callable，返回 [(status, value), ...]。"""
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


def test_int_order_11_stock_ten_survives_fifty_concurrent_buyers():
    """[INT-ORDER-11][I04-T03] 库存 10、50 个并发请求：恰好 10 单成功，无超卖。"""
    user, address, sku = make_fixtures(10)

    def buyer(index: int):
        def call():
            client = APIClient()
            client.force_authenticate(user)
            response = client.post(
                ORDER_URL,
                {
                    "items": [{"sku_id": str(sku.pk), "quantity": 1}],
                    "address_id": str(address.pk),
                    "idempotency_key": f"conc-{index}",
                },
                format="json",
            )
            return response.status_code

        return call

    results = run_concurrently([buyer(index) for index in range(50)])

    statuses = [value for status, value in results if status == "ok"]
    errors = [value for status, value in results if status == "error"]
    created = statuses.count(201)
    rejected = statuses.count(400)

    assert not errors, errors
    assert created == 10, statuses
    assert rejected == 40, statuses
    assert Order.objects.filter(user=user).count() == 10
    sku.refresh_from_db()
    assert sku.stock_reserved == 10
    assert sku.stock_available == 0


def test_int_order_12_same_key_twenty_concurrent_creates_one_order():
    """[INT-ORDER-12][I04-T03] 同幂等键 20 并发：只生成 1 单，其余为重放，库存只占一次。"""
    user, address, sku = make_fixtures(100)

    def submit(_index: int):
        def call():
            client = APIClient()
            client.force_authenticate(user)
            response = client.post(
                ORDER_URL,
                {
                    "items": [{"sku_id": str(sku.pk), "quantity": 3}],
                    "address_id": str(address.pk),
                    "idempotency_key": "same-key-concurrent",
                },
                format="json",
            )
            return response.status_code, response.data.get("replayed")

        return call

    results = run_concurrently([submit(index) for index in range(20)])

    errors = [value for status, value in results if status == "error"]
    payloads = [value for status, value in results if status == "ok"]

    assert not errors, errors
    assert all(code in (200, 201) for code, _ in payloads), payloads
    assert sum(1 for code, _ in payloads if code == 201) == 1, payloads
    assert sum(1 for code, _ in payloads if code == 200) == 19, payloads
    assert Order.objects.filter(user=user).count() == 1
    sku.refresh_from_db()
    assert sku.stock_reserved == 3


def test_int_order_23_two_sweepers_close_each_order_exactly_once():
    """[INT-ORDER-23][I04-T04] 两个清理进程并发扫同一批过期订单：每单只关闭一次、只释放一次。"""
    from datetime import timedelta

    from django.utils import timezone

    from apps.orders.creation import create_order
    from apps.orders.lifecycle import close_expired_orders

    user, address, sku = make_fixtures(10)
    for index in range(5):
        create_order(
            user,
            items=[{"sku_id": str(sku.pk), "quantity": 1}],
            address_id=str(address.pk),
            idempotency_key=f"sweep-{index}",
        )
    sku.refresh_from_db()
    assert sku.stock_reserved == 5
    Order.objects.update(expires_at=timezone.now() - timedelta(minutes=1))

    results = run_concurrently([close_expired_orders, close_expired_orders])

    errors = [value for status, value in results if status == "error"]
    closed = [value for status, value in results if status == "ok"]

    assert not errors, errors
    # 两个进程加起来恰好关闭 5 单：抢不到行锁的那个直接跳过，不会重复计数
    assert sum(closed) == 5, closed
    assert Order.objects.filter(status=Order.Status.CLOSED).count() == 5
    assert Order.objects.filter(status=Order.Status.PENDING_PAYMENT).count() == 0
    sku.refresh_from_db()
    assert sku.stock_reserved == 0
