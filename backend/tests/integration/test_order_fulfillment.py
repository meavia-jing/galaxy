"""I05-T03 运营模拟发货与用户确认收货：权限、状态机、日志与审计。

四条验收点对应关系：

* 仅运营可发货 → ``INT-SHIP-02/03``（普通用户 403、未登录 401）；
* 仅本人可确认本人已发货订单 → ``INT-SHIP-06/07/08``；
* 所有动作留下状态日志与审计 → ``INT-SHIP-01/06/12``（``OrderEvent`` + ``AuditLog``）；
* ``paid`` 后不出现取消入口 → ``INT-SHIP-11``（``allowed_actions`` 里普通用户拿不到
  ``cancel``）与 ``INT-SHIP-10``（直接调取消也是 409）。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Address, AuditLog
from apps.catalog.models import Category, Product, SKU
from apps.orders.lifecycle import close_expired_orders, confirm_receipt, ship_order
from apps.orders.models import Order, OrderEvent
from apps.payments.models import PaymentAttempt

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"


def pay_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/mock-payments/"


def ship_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/ship/"


def confirm_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/confirm-receipt/"


def cancel_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/cancel/"


def detail_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/"


def new_key() -> str:
    return f"pay-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def category(db):
    return Category.objects.create(name="履约分类", slug="test-cat-fulfillment")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="履约商品",
        slug="test-product-fulfillment",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="SHIP-SKU-1", price=Decimal("30.00"), stock_total=10
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="钱七",
        phone="13800138004",
        province="上海市",
        city="上海市",
        district="浦东新区",
        detail="世纪大道 1 号",
        is_default=True,
    )


@pytest.fixture
def operator(make_user):
    """运营账号：``is_operator`` 由 ``role`` 推导，不靠 is_staff。"""
    from django.contrib.auth import get_user_model

    return make_user(role=get_user_model().Role.OPERATOR)


@pytest.fixture
def operator_client(operator) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=operator)
    return client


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


def _pay(client, order_no: str) -> None:
    response = client.post(
        pay_url(order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key(),
    )
    assert response.status_code == 201, response.content


def _ship(client, order_no: str, *, note: str = "", **headers):
    return client.post(ship_url(order_no), {"note": note}, format="json", **headers)


def _confirm(client, order_no: str, **headers):
    return client.post(confirm_url(order_no), {}, format="json", **headers)


def _drive_to(client, order_no: str, state: str, *, user, operator) -> None:
    """把订单推到指定状态，全部走真实服务层路径，不直接改 status 字段。"""
    if state == "pending_payment":
        return
    if state == "paid":
        _pay(client, order_no)
        return
    if state in {"shipped", "completed"}:
        _pay(client, order_no)
        assert ship_order(operator, order_no)[1] is True
        if state == "completed":
            assert confirm_receipt(user, order_no)[1] is True
        return
    if state == "cancelled":
        response = client.post(cancel_url(order_no), {}, format="json")
        assert response.status_code == 200, response.content
        return
    if state == "closed":
        Order.objects.filter(order_no=order_no).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        close_expired_orders()
        assert Order.objects.get(order_no=order_no).status == Order.Status.CLOSED
        return
    raise AssertionError(state)  # pragma: no cover - 防手滑


def _snapshot(order_no: str, sku) -> dict:
    """订单、日志、流水、审计与库存的可比对快照；被拒绝的请求不允许改动其中任何一项。"""
    order = Order.objects.get(order_no=order_no)
    return {
        "status": order.status,
        "paid_at": order.paid_at,
        "shipped_at": order.shipped_at,
        "completed_at": order.completed_at,
        "cancelled_at": order.cancelled_at,
        "closed_at": order.closed_at,
        "events": list(order.events.values_list("event_key", "event_type", "source")),
        "attempts": list(order.payment_attempts.values_list("attempt_no", "result")),
        "audit": AuditLog.objects.filter(resource_id=order.order_no).count(),
        "stock": _stock(sku),
    }


def test_operator_ships_paid_order_with_event_and_audit(
    auth_client, operator, operator_client, sku, address
):
    """[INT-SHIP-01][I05-T03] 运营发货：paid → shipped、记 shipped_at、留事件与审计、库存不动。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _pay(auth_client, order_no)
    assert _stock(sku) == (8, 0)

    response = _ship(operator_client, order_no, note="顺丰次日达", HTTP_X_REQUEST_ID="req-ship-01")

    assert response.status_code == 200, response.content
    body = response.data
    assert body["status"] == "shipped"
    assert body["status_display"] == "已发货"
    assert body["changed"] is True
    assert body["shipped_at"] is not None
    assert body["completed_at"] is None
    # 发货只是履约推进，不动库存。
    assert _stock(sku) == (8, 0)

    order = Order.objects.get(order_no=order_no)
    assert order.status == Order.Status.SHIPPED
    event = order.events.get(event_type=OrderEvent.Type.SHIPPED)
    assert event.from_status == Order.Status.PAID
    assert event.source == OrderEvent.Source.OPERATOR
    assert event.payload["operator"] == operator.username
    assert event.payload["note"] == "顺丰次日达"

    audit = AuditLog.objects.get(action="order.ship", resource_id=order_no)
    assert audit.actor_id == operator.pk
    assert audit.resource_type == "order"
    assert audit.request_id == "req-ship-01"
    assert audit.changes["status"] == {
        "from": Order.Status.PAID,
        "to": Order.Status.SHIPPED,
    }
    assert audit.changes["note"] == "顺丰次日达"


def test_normal_user_cannot_ship(auth_client, sku, address):
    """[INT-SHIP-02][I05-T03] 仅运营可发货：普通用户 403，订单仍是 paid、零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _pay(auth_client, order_no)
    before = _snapshot(order_no, sku)

    response = auth_client.post(ship_url(order_no), {"note": "自己发货"}, format="json")

    assert response.status_code == 403, response.content
    assert response.data["error"]["code"] == "FORBIDDEN"
    assert _snapshot(order_no, sku) == before


def test_anonymous_cannot_ship(api_client, sku, address):
    """[INT-SHIP-03][I05-T03] 未登录发货返回 401，不产生任何写入。"""
    response = api_client.post(ship_url("20260101000000NOPE"), {}, format="json")

    assert response.status_code == 401, response.content
    assert AuditLog.objects.filter(action="order.ship").count() == 0


@pytest.mark.parametrize("state", ["pending_payment", "cancelled", "closed"])
def test_non_paid_order_cannot_be_shipped(
    auth_client, user, operator, operator_client, sku, address, state
):
    """[INT-SHIP-04][I05-T03] 只有 paid 能发货：待支付 / 已取消 / 已关闭一律 409 且零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _drive_to(auth_client, order_no, state, user=user, operator=operator)
    before = _snapshot(order_no, sku)

    response = _ship(operator_client, order_no)

    assert response.status_code == 409, response.content
    assert response.data["error"]["code"] == "ORDER_NOT_SHIPPABLE"
    assert response.data["error"]["fields"]["status"] == state
    assert _snapshot(order_no, sku) == before


def test_repeated_ship_is_idempotent(
    auth_client, operator, operator_client, sku, address
):
    """[INT-SHIP-05][I05-T03] 重复发货：200 且 changed=false，不追加第二条事件或审计。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, order_no)

    first = _ship(operator_client, order_no)
    second = _ship(operator_client, order_no)

    assert first.status_code == 200, first.content
    assert second.status_code == 200, second.content
    assert first.data["changed"] is True
    assert second.data["changed"] is False
    assert Order.objects.get(order_no=order_no).events.filter(
        event_type=OrderEvent.Type.SHIPPED
    ).count() == 1
    assert AuditLog.objects.filter(action="order.ship", resource_id=order_no).count() == 1


def test_owner_confirms_receipt_with_event_and_audit(
    auth_client, user, operator, operator_client, sku, address
):
    """[INT-SHIP-06][I05-T03] 本人确认收货：shipped → completed、留事件与审计、库存不动。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _pay(auth_client, order_no)
    _ship(operator_client, order_no)

    response = _confirm(auth_client, order_no, HTTP_X_REQUEST_ID="req-confirm-01")

    assert response.status_code == 200, response.content
    body = response.data
    assert body["status"] == "completed"
    assert body["status_display"] == "已完成"
    assert body["changed"] is True
    assert body["completed_at"] is not None
    assert _stock(sku) == (8, 0)

    order = Order.objects.get(order_no=order_no)
    event = order.events.get(event_type=OrderEvent.Type.COMPLETED)
    assert event.from_status == Order.Status.SHIPPED
    assert event.source == OrderEvent.Source.USER
    assert event.payload["confirmed_by"] == str(user.pk)

    audit = AuditLog.objects.get(action="order.confirm_receipt", resource_id=order_no)
    assert audit.actor_id == user.pk
    assert audit.request_id == "req-confirm-01"
    assert audit.changes["status"] == {
        "from": Order.Status.SHIPPED,
        "to": Order.Status.COMPLETED,
    }


def test_other_user_cannot_confirm_receipt(
    auth_client, make_user, operator, operator_client, sku, address
):
    """[INT-SHIP-07][I05-T03] 仅本人可确认：他人与不存在的订单同为 404，零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, order_no)
    _ship(operator_client, order_no)
    before = _snapshot(order_no, sku)

    stranger = APIClient()
    stranger.force_authenticate(make_user())
    foreign = stranger.post(confirm_url(order_no), {}, format="json")
    missing = auth_client.post(confirm_url("20260101000000NOPE"), {}, format="json")

    assert foreign.status_code == 404, foreign.content
    assert foreign.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert missing.status_code == 404, missing.content
    assert missing.data["error"]["code"] == "ORDER_NOT_FOUND"
    # 错误体一致：不泄露「这单存在但不属于你」。
    assert foreign.data["error"]["code"] == missing.data["error"]["code"]
    assert _snapshot(order_no, sku) == before


@pytest.mark.parametrize("state", ["pending_payment", "paid", "cancelled"])
def test_unshipped_order_cannot_be_confirmed(
    auth_client, user, operator, operator_client, sku, address, state
):
    """[INT-SHIP-08][I05-T03] 未发货不可确认收货：409 ORDER_NOT_CONFIRMABLE 且零写入。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _drive_to(auth_client, order_no, state, user=user, operator=operator)
    before = _snapshot(order_no, sku)

    response = _confirm(auth_client, order_no)

    assert response.status_code == 409, response.content
    assert response.data["error"]["code"] == "ORDER_NOT_CONFIRMABLE"
    assert response.data["error"]["fields"]["status"] == state
    assert _snapshot(order_no, sku) == before


def test_repeated_confirmation_is_idempotent(
    auth_client, operator, operator_client, sku, address
):
    """[INT-SHIP-09][I05-T03] 重复确认收货：200 且 changed=false，事件与审计各只有一条。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, order_no)
    _ship(operator_client, order_no)

    first = _confirm(auth_client, order_no)
    second = _confirm(auth_client, order_no)

    assert first.status_code == 200, first.content
    assert second.status_code == 200, second.content
    assert first.data["changed"] is True
    assert second.data["changed"] is False
    assert Order.objects.get(order_no=order_no).events.filter(
        event_type=OrderEvent.Type.COMPLETED
    ).count() == 1
    assert (
        AuditLog.objects.filter(
            action="order.confirm_receipt", resource_id=order_no
        ).count()
        == 1
    )


def test_shipped_order_cannot_go_back(
    auth_client, operator, operator_client, sku, address
):
    """[INT-SHIP-10][I05-T03] 发货后不可取消、不可再支付：409 且状态/库存/日志不变。"""
    order_no = _make_order(auth_client, sku, address, quantity=2)
    _pay(auth_client, order_no)
    _ship(operator_client, order_no)
    before = _snapshot(order_no, sku)

    cancelled = auth_client.post(cancel_url(order_no), {}, format="json")
    paid_again = auth_client.post(
        pay_url(order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key(),
    )

    assert cancelled.status_code == 409, cancelled.content
    assert cancelled.data["error"]["code"] == "ORDER_NOT_CANCELLABLE"
    assert paid_again.status_code == 409, paid_again.content
    assert paid_again.data["error"]["code"] == "ORDER_NOT_PAYABLE"
    assert _snapshot(order_no, sku) == before


def test_allowed_actions_follow_state_machine(
    auth_client, user, operator, operator_client, sku, address
):
    """[INT-SHIP-11][I05-T03] 可用动作由服务端给出：paid 后普通用户拿不到 cancel。

    这一条是「paid 后不出现取消入口」的服务端口径：前端不再自己按状态猜按钮，
    改状态机就不会漏改页面。
    """
    pending = _make_order(auth_client, sku, address, quantity=1)
    assert auth_client.get(detail_url(pending)).data["allowed_actions"] == ["pay", "cancel"]

    paid = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, paid)
    owner_view = auth_client.get(detail_url(paid)).data
    operator_view = operator_client.get(detail_url(paid))
    assert owner_view["status"] == "paid"
    assert owner_view["allowed_actions"] == []  # paid 之后没有 cancel，也没有 pay
    # 发货是运营动作，运营视角才看得到；内容仍按本人可见性返回（运营不属于订单主人 → 404）。
    assert operator_view.status_code == 404

    shipped = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, shipped)
    _ship(operator_client, shipped)
    assert auth_client.get(detail_url(shipped)).data["allowed_actions"] == [
        "confirm_receipt"
    ]

    assert _confirm(auth_client, shipped).status_code == 200
    assert auth_client.get(detail_url(shipped)).data["allowed_actions"] == []

    expired = _make_order(auth_client, sku, address, quantity=1)
    Order.objects.filter(order_no=expired).update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    # 到期但尚未被扫描：支付与取消入口都不给（支付会 409 ORDER_EXPIRED）。
    assert auth_client.get(detail_url(expired)).data["allowed_actions"] == []


def test_audit_trail_covers_both_steps_and_list_filter(
    auth_client, user, operator, operator_client, sku, address
):
    """[INT-SHIP-12][I05-T03] 全链路留痕可检索：两步各一条事件与审计，列表可按新状态筛选。"""
    order_no = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, order_no)
    _ship(operator_client, order_no, note="模拟发货")
    _confirm(auth_client, order_no)

    order = Order.objects.get(order_no=order_no)
    assert list(order.events.values_list("event_type", "from_status", "to_status")) == [
        (OrderEvent.Type.CREATED, "", Order.Status.PENDING_PAYMENT),
        (OrderEvent.Type.PAID, Order.Status.PENDING_PAYMENT, Order.Status.PAID),
        (OrderEvent.Type.SHIPPED, Order.Status.PAID, Order.Status.SHIPPED),
        (OrderEvent.Type.COMPLETED, Order.Status.SHIPPED, Order.Status.COMPLETED),
    ]
    audits = AuditLog.objects.filter(resource_id=order_no).order_by("id")
    assert [row.action for row in audits] == ["order.ship", "order.confirm_receipt"]
    assert [row.actor_id for row in audits] == [operator.pk, user.pk]
    # 审计里出现的是订单号与状态，不含地址/电话等敏感快照。
    assert set(audits[0].changes) == {"status", "note"}

    listed = auth_client.get("/api/v1/orders/", {"status": "completed"})
    assert listed.status_code == 200, listed.content
    assert [row["order_no"] for row in listed.data["items"]] == [order_no]

    # 服务层直调也是同一口径：接口不是唯一入口，日志与审计照样落库。
    direct = _make_order(auth_client, sku, address, quantity=1)
    _pay(auth_client, direct)
    assert ship_order(operator, direct, note="直调")[1] is True
    assert OrderEvent.objects.filter(order__order_no=direct, event_type="shipped").count() == 1
    assert AuditLog.objects.filter(action="order.ship", resource_id=direct).count() == 1
    assert PaymentAttempt.objects.filter(order__order_no=direct, result="success").count() == 1
