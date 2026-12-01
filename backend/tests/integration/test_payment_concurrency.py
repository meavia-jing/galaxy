"""I05-T02 并发证据：支付 / 取消 / 超时关闭三方竞争，每张订单只允许一个终态。

三条并发保证（对应 T02 的验收点 1/2/3）：

1. **100 轮三方竞争**：每一轮里同一张订单同时收到「支付成功」「用户取消」「定时清理」，
   终态只能是 ``paid`` / ``cancelled`` / ``closed`` 之一，事件恰好「创建 + 终态」两条；
2. **到期订单即使尚未被扫描也不能支付**：清理任务与支付同时冲同一批过期单，
   不会出现 ``paid``，也不会重复释放占用；
3. **``paid`` 对 ``stock_total`` 与 ``stock_reserved`` 各扣一次**：同一单 20 个并发支付
   只允许一个成功，扣减量恰好等于订单件数，且不被扣第二次。

范式与 ``test_order_concurrency.py`` 一致：``transaction=True``（= ``transactional_db``）
让每个线程持有独立连接，否则 ``select_for_update()`` 不会真的阻塞，测出来是假绿；
``threading.Barrier`` 让所有线程同时起跑；``connections.close_all()`` 放在 ``finally``。
"""
from __future__ import annotations

import threading
import uuid
from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.creation import create_order
from apps.orders.lifecycle import close_expired_orders
from apps.orders.models import Order, OrderEvent
from apps.payments.models import PaymentAttempt

pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True)]

TIMEOUT = 60
ROUNDS = 100
ROUND_BATCH = 10
STOCK_TOTAL = 200

User = get_user_model()


def make_pool(size: int, *, stock_total: int = STOCK_TOTAL, quantity: int = 1):
    """建一个用户 + 一个 SKU + ``size`` 张待支付单，返回 ``(user, sku, orders)``。"""
    user = User.objects.create_user(
        username=f"pay_{uuid.uuid4().hex[:10]}", password="Concurrency2026!"
    )
    address = Address.objects.create(
        user=user,
        recipient="并发支付",
        phone="13700137001",
        province="广东省",
        city="广州市",
        district="天河区",
        detail="体育西路 5 号",
    )
    category = Category.objects.create(
        name="并支付分类", slug=f"conc-pay-{uuid.uuid4().hex[:8]}"
    )
    product = Product.objects.create(
        category=category,
        title="并发支付商品",
        slug=f"conc-pay-prod-{uuid.uuid4().hex[:8]}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product,
        sku_code=f"CONCPAY-{uuid.uuid4().hex[:8]}",
        price=Decimal("9.90"),
        stock_total=stock_total,
    )
    orders = [
        create_order(
            user,
            items=[{"sku_id": str(sku.pk), "quantity": quantity}],
            address_id=str(address.pk),
            idempotency_key=f"payrace-{index}",
        )[0]
        for index in range(size)
    ]
    return user, sku, orders


def run_concurrently(calls):
    """同时起跑所有 callable，返回 ``[(ok/error, value), ...]``，顺序与入参一致。"""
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


def _error_code(response) -> str:
    body = response.data if isinstance(response.data, dict) else {}
    return ((body.get("error") or {}).get("code")) or ""


def pay_call(user, order_no: str, key: str):
    """一次「模拟支付成功」请求，返回 ``(状态码, 错误码)``。"""

    def call():
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(
            f"/api/v1/orders/{order_no}/mock-payments/",
            {"result": "success"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )
        return response.status_code, _error_code(response)

    return call


def cancel_call(user, order_no: str):
    """一次取消请求，返回 ``(状态码, 错误码)``。"""

    def call():
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(
            f"/api/v1/orders/{order_no}/cancel/", {}, format="json"
        )
        return response.status_code, _error_code(response)

    return call


def _payloads(results) -> list[object]:
    errors = [value for status, value in results if status == "error"]
    assert not errors, errors
    return [value for status, value in results if status == "ok"]


def test_int_pay_12_hundred_rounds_three_way_race_single_terminal_effect():
    """[INT-PAY-12][I05-T02] 100 轮支付/取消/超时竞争：每单只有一个终态、只生效一次。"""
    user, sku, orders = make_pool(ROUNDS)
    expired_ids: set[int] = set()

    # 分批领跑：每批一半订单先置为到期。分批而不是一次全置到期，是因为清理任务
    # 是全局的——先跑的清理会把后面几批的过期单提前关掉，后续轮次就没有三方竞争了。
    for start in range(0, ROUNDS, ROUND_BATCH):
        batch = orders[start : start + ROUND_BATCH]
        batch_ids = [order.pk for order in batch]
        expired_ids.update(batch_ids[::2])
        Order.objects.filter(pk__in=batch_ids[::2]).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )

        calls = []
        for order in batch:
            calls.append(pay_call(user, order.order_no, f"race-pay-{order.pk}"))
            calls.append(cancel_call(user, order.order_no))
            calls.append(close_expired_orders)
        _payloads(run_concurrently(calls))

    statuses = dict(
        Order.objects.filter(pk__in=[order.pk for order in orders]).values_list(
            "pk", "status"
        )
    )
    assert len(statuses) == ROUNDS
    paid = {pk for pk, status in statuses.items() if status == Order.Status.PAID}
    cancelled = {pk for pk, status in statuses.items() if status == Order.Status.CANCELLED}
    closed = {pk for pk, status in statuses.items() if status == Order.Status.CLOSED}

    # 1. 100 张单全部落到终态，且只落一个终态
    assert paid | cancelled | closed == set(statuses)
    assert not paid & expired_ids, "过期订单在并发下仍被支付成功"
    assert not closed - expired_ids, "未过期订单被清理任务误关"

    # 2. 库存：占用全部清零；总量恰好减去成交件数，不多扣
    sku.refresh_from_db()
    assert sku.stock_reserved == 0
    assert sku.stock_total == STOCK_TOTAL - len(paid)

    # 3. 成功流水与成交单一一对应（失败的支付请求按设计不写流水）
    attempt_rows = list(
        PaymentAttempt.objects.filter(order_id__in=statuses).values_list(
            "order_id", "result"
        )
    )
    assert len(attempt_rows) == len(paid), attempt_rows
    assert set(order_id for order_id, _ in attempt_rows) == paid

    # 4. 事件：每单恰好「创建 + 一个终态」，不存在「既取消又关闭」这类双写
    terminal_type = {
        Order.Status.PAID: OrderEvent.Type.PAID,
        Order.Status.CANCELLED: OrderEvent.Type.CANCELLED,
        Order.Status.CLOSED: OrderEvent.Type.CLOSED,
    }
    events: dict[int, Counter] = defaultdict(Counter)
    for order_id, event_type in OrderEvent.objects.filter(
        order_id__in=statuses
    ).values_list("order_id", "event_type"):
        events[order_id][event_type] += 1

    for order_id, status in statuses.items():
        counts = events[order_id]
        assert counts[OrderEvent.Type.CREATED] == 1, (order_id, status, counts)
        assert counts[terminal_type[status]] == 1, (order_id, status, counts)
        assert sum(counts.values()) == 2, (order_id, status, counts)


def test_int_pay_13_expired_order_never_paid_even_when_sweeper_races():
    """[INT-PAY-13][I05-T02] 清理与支付同时冲过期单：无一成交、无一重复释放。"""
    user, sku, orders = make_pool(30, stock_total=100)
    Order.objects.filter(pk__in=[order.pk for order in orders]).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )

    calls = [pay_call(user, order.order_no, f"expired-{order.pk}") for order in orders]
    calls += [close_expired_orders for _ in range(10)]
    payloads = _payloads(run_concurrently(calls))

    payment_results = payloads[: len(orders)]
    sweep_results = payloads[len(orders) :]

    # 支付一律失败：要么自己就地关闭报 ORDER_EXPIRED，要么撞上已关闭的 ORDER_NOT_PAYABLE
    assert all(code == 409 for code, _ in payment_results), payment_results
    codes = {error for _, error in payment_results}
    assert codes <= {"ORDER_EXPIRED", "ORDER_NOT_PAYABLE"}, codes
    # 清理任务不重复计数：抢不到行锁的跳过；且支付路径会就地关闭一部分过期单，
    # 所以它们的合计只能 ≤ 30，真正的判据是下面「30 单全部 closed」。
    assert all(isinstance(count, int) and count >= 0 for count in sweep_results)
    assert sum(sweep_results) <= 30, sweep_results

    assert Order.objects.filter(pk__in=[o.pk for o in orders]).exclude(
        status=Order.Status.CLOSED
    ).count() == 0
    assert PaymentAttempt.objects.filter(order__in=orders).count() == 0

    sku.refresh_from_db()
    assert sku.stock_total == 100  # 货没出库，总量分毫不动
    assert sku.stock_reserved == 0  # 只释放一次

    assert (
        OrderEvent.objects.filter(
            order__in=orders, event_type=OrderEvent.Type.CLOSED
        ).count()
        == 30
    )


def test_int_pay_14_twenty_concurrent_payments_deduct_stock_once():
    """[INT-PAY-14][I05-T02] 同一单 20 个并发支付：1 个成功，total 与 reserved 各扣一次。"""
    user, sku, orders = make_pool(1, stock_total=50, quantity=3)
    order = orders[0]
    sku.refresh_from_db()
    assert (sku.stock_total, sku.stock_reserved) == (50, 3)

    calls = [pay_call(user, order.order_no, f"dup-{index}") for index in range(20)]
    payloads = _payloads(run_concurrently(calls))

    assert sum(1 for code, _ in payloads if code == 201) == 1, payloads
    assert sum(1 for code, _ in payloads if code == 409) == 19, payloads
    assert all(error == "ORDER_NOT_PAYABLE" for code, error in payloads if code == 409)

    sku.refresh_from_db()
    assert (sku.stock_total, sku.stock_reserved) == (47, 0)

    order.refresh_from_db()
    assert order.status == Order.Status.PAID
    assert order.paid_at is not None
    assert PaymentAttempt.objects.filter(order=order, result="success").count() == 1
    assert order.events.filter(event_type=OrderEvent.Type.PAID).count() == 1
