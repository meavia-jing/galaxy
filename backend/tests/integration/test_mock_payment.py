"""I05-T01 模拟支付：成功/失败/中止、幂等、金额不可自定义、到期关闭。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.lifecycle import close_expired_orders
from apps.orders.models import Order, OrderEvent
from apps.payments.models import PaymentAttempt

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"


def pay_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/mock-payments/"


def new_key() -> str:
    return f"pay-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def category(db):
    return Category.objects.create(name="支付分类", slug="test-cat-payment")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="支付商品",
        slug="test-product-payment",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="PAY-SKU-1", price=Decimal("99.00"), stock_total=10
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="赵六",
        phone="13800138003",
        province="广东省",
        city="深圳市",
        district="南山区",
        detail="科技园 8 号",
        is_default=True,
    )


def _stock(sku) -> tuple[int, int]:
    sku.refresh_from_db()
    return sku.stock_total, sku.stock_reserved


def _make_order(client, sku, address, *, quantity: int = 2) -> str:
    """走真实下单接口造数据，保证库存占用与生产路径一致。"""
    response = client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": quantity}],
            "address_id": str(address.pk),
            "idempotency_key": f"order-{uuid.uuid4().hex[:10]}",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.data["order_no"]


def _pay(client, order_no: str, result: str = "success", *, key: str | None = None, **extra):
    headers = {"HTTP_IDEMPOTENCY_KEY": key or new_key()}
    return client.post(
        pay_url(order_no), {"result": result, **extra}, format="json", **headers
    )


def test_success_pays_order_and_consumes_stock(auth_client, sku, address):
    """[INT-PAY-01][I05-T01] 支付成功：订单转 paid，total 与 reserved 同时扣减，事件落库。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    assert _stock(sku) == (10, 2)

    response = _pay(auth_client, order_no, "success")

    assert response.status_code == 201, response.content
    body = response.data
    assert body["result"] == "success"
    assert body["is_mock"] is True
    assert body["amount"] == "198.00"
    assert body["order_status"] == "paid"
    # 支付成功把占用转成出库：两个字段都要减，只减 reserved 会超卖。
    assert _stock(sku) == (8, 0)

    order = Order.objects.get(order_no=order_no)
    assert order.status == Order.Status.PAID
    assert order.paid_at is not None
    assert order.events.filter(event_type=OrderEvent.Type.PAID).count() == 1
    assert PaymentAttempt.objects.filter(order=order, result="success").count() == 1


def test_failed_attempt_keeps_order_and_stock(auth_client, sku, address):
    """[INT-PAY-02][I05-T01] 支付失败：只写流水，订单仍待支付、库存总量不变。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)

    response = _pay(auth_client, order_no, "failed")

    assert response.status_code == 201, response.content
    assert response.data["result"] == "failed"
    assert response.data["order_status"] == "pending_payment"
    assert _stock(sku) == (10, 2)

    order = Order.objects.get(order_no=order_no)
    assert order.paid_at is None
    assert order.events.filter(event_type=OrderEvent.Type.PAID).count() == 0
    # 失败不是状态迁移，不应写订单事件（事件键按「订单+类型」唯一）。
    assert order.events.count() == 1


def test_cancelled_attempt_keeps_order_and_stock(auth_client, sku, address):
    """[INT-PAY-03][I05-T01] 用户中止支付：与失败同口径，不动库存与订单状态。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)

    response = _pay(auth_client, order_no, "cancelled")

    assert response.status_code == 201, response.content
    assert response.data["result"] == "cancelled"
    assert response.data["order_status"] == "pending_payment"
    assert _stock(sku) == (10, 1)
    assert Order.objects.get(order_no=order_no).status == Order.Status.PENDING_PAYMENT


def test_repeat_success_with_same_key_has_single_side_effect(auth_client, sku, address):
    """[INT-PAY-04][I05-T01] 同键重复成功：只一条流水、只扣一次库存、第二次 replayed。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    key = new_key()

    first = _pay(auth_client, order_no, "success", key=key)
    second = _pay(auth_client, order_no, "success", key=key)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.data["replayed"] is True
    assert second.data["attempt_no"] == first.data["attempt_no"]
    assert _stock(sku) == (8, 0)
    assert PaymentAttempt.objects.filter(order__order_no=order_no).count() == 1


def test_same_key_different_result_conflicts(auth_client, sku, address):
    """[INT-PAY-05][I05-T01] 同键异参：409 IDEMPOTENCY_CONFLICT，不悄悄改结果。"""
    order_no = _make_order(auth_client, sku, address)
    key = new_key()

    assert _pay(auth_client, order_no, "failed", key=key).status_code == 201
    response = _pay(auth_client, order_no, "success", key=key)

    assert response.status_code == 409
    assert response.data["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    # 冲突没有产生成功副作用。
    assert Order.objects.get(order_no=order_no).status == Order.Status.PENDING_PAYMENT
    assert _stock(sku) == (10, 2)


def test_request_amount_is_ignored(auth_client, sku, address):
    """[INT-PAY-06][I05-T01] 不接受请求自定义金额：流水金额始终等于订单应付。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)

    response = _pay(auth_client, order_no, "success", amount="0.01", payable_amount="0.01")

    assert response.status_code == 201, response.content
    assert response.data["amount"] == "198.00"
    attempt = PaymentAttempt.objects.get(order__order_no=order_no)
    assert attempt.amount == Decimal("198.00")
    assert Order.objects.get(order_no=order_no).payable_amount == Decimal("198.00")


def test_missing_idempotency_key_is_rejected(auth_client, sku, address):
    """[INT-PAY-07][I05-T01] 缺少 Idempotency-Key：400 IDEMPOTENCY_KEY_REQUIRED。"""
    order_no = _make_order(auth_client, sku, address)

    response = auth_client.post(pay_url(order_no), {"result": "success"}, format="json")

    assert response.status_code == 400
    assert response.data["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert PaymentAttempt.objects.filter(order__order_no=order_no).count() == 0


def test_other_users_order_is_not_found(auth_client, make_user, sku, address):
    """[INT-PAY-08][I05-T01] 他人订单与不存在同样 404，不泄露单号存在性。"""
    order_no = _make_order(auth_client, sku, address)

    from rest_framework.test import APIClient

    stranger = APIClient()
    stranger.force_authenticate(user=make_user())
    response = _pay(stranger, order_no, "success")

    assert response.status_code == 404
    assert response.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert _stock(sku) == (10, 2)


def test_paid_order_cannot_be_paid_again(auth_client, sku, address):
    """[INT-PAY-09][I05-T01] 已支付订单换新键再支付：409，且不产生第二条成功流水。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    assert _pay(auth_client, order_no, "success").status_code == 201

    response = _pay(auth_client, order_no, "success")

    assert response.status_code == 409
    assert response.data["error"]["code"] == "ORDER_NOT_PAYABLE"
    assert _stock(sku) == (8, 0)
    assert PaymentAttempt.objects.filter(order__order_no=order_no, result="success").count() == 1


def test_expired_order_is_closed_instead_of_paid(auth_client, sku, address):
    """[INT-PAY-10][I05-T01] 到期订单即使未被定时任务扫描，也不能支付（就地关闭并释放）。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    Order.objects.filter(order_no=order_no).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert _stock(sku) == (10, 2)

    response = _pay(auth_client, order_no, "success")

    assert response.status_code == 409
    assert response.data["error"]["code"] == "ORDER_EXPIRED"
    order = Order.objects.get(order_no=order_no)
    assert order.status == Order.Status.CLOSED
    # 关闭只释放占用，总量不动（货没出库）。
    assert _stock(sku) == (10, 0)
    assert PaymentAttempt.objects.filter(order=order).count() == 0


def test_invalid_result_is_rejected(auth_client, sku, address):
    """[INT-PAY-11][I05-T01] result 只允许三选一，其他值 400 且不写流水。"""
    order_no = _make_order(auth_client, sku, address)

    response = _pay(auth_client, order_no, "refunded")

    assert response.status_code == 400
    assert PaymentAttempt.objects.filter(order__order_no=order_no).count() == 0
    assert _stock(sku) == (10, 2)


# --- I05-T02 状态机边界：终态不再接受支付 / 取消，且拒绝时不产生任何写入 ---


def _snapshot(order_no: str, sku) -> dict:
    """订单与库存的可比对快照：非法转换不允许改动其中任何一项。"""
    order = Order.objects.get(order_no=order_no)
    return {
        "status": order.status,
        "paid_at": order.paid_at,
        "shipped_at": order.shipped_at,
        "completed_at": order.completed_at,
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
        "attempts": list(order.payment_attempts.values_list("attempt_no", "result")),
        "events": list(order.events.values_list("event_key", "event_type")),
        "stock": _stock(sku),
    }


def _drive_to(client, order_no: str, state: str) -> None:
    """把订单推到指定状态，供状态机边界用例使用（走真实路径，不直接改状态）。"""
    if state == "paid":
        assert _pay(client, order_no, "success").status_code == 201
    elif state == "cancelled":
        response = client.post(f"/api/v1/orders/{order_no}/cancel/", {}, format="json")
        assert response.status_code == 200
    elif state == "closed":
        Order.objects.filter(order_no=order_no).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        close_expired_orders()
        assert Order.objects.get(order_no=order_no).status == Order.Status.CLOSED
    elif state in {"shipped", "completed"}:
        # I05-T03 引入的两条边：运营发货、本人确认收货；都走服务层真实路径。
        from django.contrib.auth import get_user_model

        from apps.orders.lifecycle import confirm_receipt, ship_order

        operator = get_user_model().objects.create_user(
            username=f"ops_{uuid.uuid4().hex[:8]}",
            password=None,
            role=get_user_model().Role.OPERATOR,
        )
        assert _pay(client, order_no, "success").status_code == 201
        assert ship_order(operator, order_no)[1] is True
        if state == "completed":
            assert confirm_receipt(Order.objects.get(order_no=order_no).user, order_no)[1] is True
        assert Order.objects.get(order_no=order_no).status == state
    else:  # pragma: no cover - 防手滑
        raise AssertionError(state)


@pytest.mark.parametrize("state", ["cancelled", "closed", "shipped", "completed"])
def test_terminal_order_cannot_be_paid(auth_client, sku, address, state):
    """[INT-PAY-15][I05-T02] 已取消 / 已关闭 / 已发货 / 已完成订单不可支付：409，零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _drive_to(auth_client, order_no, state)
    before = _snapshot(order_no, sku)

    response = _pay(auth_client, order_no, "success")

    assert response.status_code == 409
    assert response.data["error"]["code"] == "ORDER_NOT_PAYABLE"
    assert Order.objects.get(order_no=order_no).status == state
    assert _snapshot(order_no, sku) == before


@pytest.mark.parametrize("state", ["paid", "closed", "shipped", "completed"])
def test_terminal_order_cannot_be_cancelled(auth_client, sku, address, state):
    """[INT-PAY-16][I05-T02] 已支付 / 已关闭 / 已发货 / 已完成订单不可取消：409，零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _drive_to(auth_client, order_no, state)
    before = _snapshot(order_no, sku)

    response = auth_client.post(f"/api/v1/orders/{order_no}/cancel/", {}, format="json")

    assert response.status_code == 409
    assert response.data["error"]["code"] == "ORDER_NOT_CANCELLABLE"
    assert Order.objects.get(order_no=order_no).status == state
    # 拒绝不能留下「取消」事件，也不能释放库存。
    assert _snapshot(order_no, sku) == before


@pytest.mark.parametrize(
    ("state", "operation", "expected_code"),
    [
        ("paid", "pay", "ORDER_NOT_PAYABLE"),
        ("cancelled", "pay", "ORDER_NOT_PAYABLE"),
        ("closed", "pay", "ORDER_NOT_PAYABLE"),
        ("shipped", "pay", "ORDER_NOT_PAYABLE"),
        ("completed", "pay", "ORDER_NOT_PAYABLE"),
        ("paid", "cancel", "ORDER_NOT_CANCELLABLE"),
        ("closed", "cancel", "ORDER_NOT_CANCELLABLE"),
        ("shipped", "cancel", "ORDER_NOT_CANCELLABLE"),
        ("completed", "cancel", "ORDER_NOT_CANCELLABLE"),
    ],
)
def test_illegal_transitions_leave_everything_untouched(
    auth_client, sku, address, state, operation, expected_code
):
    """[INT-PAY-17][I05-T02] 终态矩阵：非法转换一律 409，状态/流水/事件/库存逐项不变。

    ``shipped`` / ``completed`` 是 I05-T03 引入的两条边（``paid -> shipped -> completed``），
    它们同样不接受支付与取消：履约只进不退。
    「已取消再取消」不在矩阵内：那是 I04 的幂等 200 + ``stock_released=false``。
    """
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _drive_to(auth_client, order_no, state)
    before = _snapshot(order_no, sku)

    if operation == "pay":
        response = _pay(auth_client, order_no, "success")
    else:
        response = auth_client.post(f"/api/v1/orders/{order_no}/cancel/", {}, format="json")

    assert response.status_code == 409
    assert response.data["error"]["code"] == expected_code
    assert _snapshot(order_no, sku) == before
