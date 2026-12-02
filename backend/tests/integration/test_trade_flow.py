"""I05-T05 无优惠交易闭环回归：全链路、无真实支付网络调用、I04 历史订单不被迁移破坏。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

import importlib
import socket
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

import apps.payments
from apps.accounts.models import AuditLog
from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderEvent
from apps.payments.models import PaymentAttempt

pytestmark = pytest.mark.django_db

ORDER_URL = "/api/v1/checkout/orders/"
REGISTER_URL = "/api/v1/auth/register/"
ADDRESS_URL = "/api/v1/addresses/"
RECORD_URL = "/api/v1/payments/"
PASSWORD = "FlowPass2026"


def pay_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/mock-payments/"


def ship_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/ship/"


def confirm_url(order_no: str) -> str:
    return f"/api/v1/orders/{order_no}/confirm-receipt/"


def new_key(prefix: str = "flow") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@pytest.fixture
def category(db):
    return Category.objects.create(name="闭环分类", slug="test-cat-flow")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="闭环商品",
        slug="test-product-flow",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="FLOW-SKU-1", price=Decimal("19.90"), stock_total=20
    )


@pytest.fixture
def address(user):
    from apps.accounts.models import Address

    return Address.objects.create(
        user=user,
        recipient="闭环收件人",
        phone="13800138009",
        province="广东省",
        city="深圳市",
        district="南山区",
        detail="科苑路 9 号",
        is_default=True,
    )


@pytest.fixture
def operator(make_user):
    return make_user(role=get_user_model().Role.OPERATOR)


@pytest.fixture
def operator_client(operator) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=operator)
    return client


def _address_payload(recipient: str = "闭环收件人", detail: str = "科苑路 9 号") -> dict:
    return {
        "recipient": recipient,
        "phone": "13800138009",
        "province": "广东省",
        "city": "深圳市",
        "district": "南山区",
        "detail": detail,
        "is_default": True,
    }


def _register(client: APIClient) -> APIClient:
    """走真实注册接口换 access token，后续请求带 Bearer（不 force_authenticate）。"""
    username = f"flow_{uuid.uuid4().hex[:8]}"
    response = client.post(
        REGISTER_URL,
        {"username": username, "password": PASSWORD, "nickname": "闭环用户", "email": ""},
        format="json",
    )
    assert response.status_code == 201, response.content
    authed = APIClient()
    authed.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
    return authed


def _stock(sku) -> tuple[int, int]:
    sku.refresh_from_db(fields=["stock_total", "stock_reserved"])
    return sku.stock_total, sku.stock_reserved


def test_full_no_discount_trade_loop_end_to_end(api_client, sku, operator, operator_client):
    """[INT-FLOW-01][I05-T05] 注册到确认收货全链路：金额恒等、库存账实一致、事件与审计齐备。"""
    client = _register(api_client)

    address = client.post(ADDRESS_URL, _address_payload(), format="json")
    assert address.status_code == 201, address.content

    order = client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 2}],
            "address_id": str(address.data["id"]),
            "idempotency_key": new_key("order"),
        },
        format="json",
    )
    assert order.status_code == 201, order.content
    order_no = order.data["order_no"]
    assert order.data["status"] == Order.Status.PENDING_PAYMENT
    assert order.data["subtotal"] == "39.80"
    assert order.data["discount_amount"] == "0.00"
    assert order.data["shipping_amount"] == "0.00"
    assert order.data["payable_amount"] == "39.80"
    assert _stock(sku) == (20, 2)

    # 第一次尝试失败：只留一条流水，订单与库存不动，按钮仍给 pay。
    failed = client.post(
        pay_url(order_no),
        {"result": "failed"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key("pay"),
    )
    assert failed.status_code == 201, failed.content
    assert failed.data["result"] == PaymentAttempt.Result.FAILED
    assert failed.data["amount"] == "39.80"
    pending = client.get(f"/api/v1/orders/{order_no}/")
    assert pending.data["status"] == Order.Status.PENDING_PAYMENT
    assert pending.data["allowed_actions"] == ["pay", "cancel"]
    assert pending.data["paid_at"] is None
    assert _stock(sku) == (20, 2)

    # 失败后换新幂等键重试成功：总量与占用各扣 2，payable 仍是订单快照金额。
    paid = client.post(
        pay_url(order_no),
        {"result": "success", "amount": "0.01"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key("pay"),
    )
    assert paid.status_code == 201, paid.content
    assert paid.data["result"] == PaymentAttempt.Result.SUCCESS
    assert paid.data["amount"] == "39.80"
    assert paid.data["is_mock"] is True
    assert _stock(sku) == (18, 0)

    after_pay = client.get(f"/api/v1/orders/{order_no}/")
    assert after_pay.data["status"] == Order.Status.PAID
    assert after_pay.data["allowed_actions"] == []
    assert after_pay.data["payable_amount"] == "39.80"
    assert after_pay.data["paid_at"] is not None

    shipped = operator_client.post(ship_url(order_no), {"note": "闭环发货"}, format="json")
    assert shipped.status_code == 200, shipped.content
    assert shipped.data["status"] == Order.Status.SHIPPED
    assert shipped.data["changed"] is True
    assert _stock(sku) == (18, 0)

    confirmed = client.post(confirm_url(order_no), {}, format="json")
    assert confirmed.status_code == 200, confirmed.content
    assert confirmed.data["status"] == Order.Status.COMPLETED
    assert confirmed.data["changed"] is True
    assert confirmed.data["completed_at"] is not None
    assert _stock(sku) == (18, 0)

    # 事件链与审计：四次迁移各一条，来源依次 user/user/operator/user。
    order_row = Order.objects.get(order_no=order_no)
    events = list(order_row.events.order_by("id"))
    assert [(e.event_type, e.source) for e in events] == [
        (OrderEvent.Type.CREATED, OrderEvent.Source.USER),
        (OrderEvent.Type.PAID, OrderEvent.Source.USER),
        (OrderEvent.Type.SHIPPED, OrderEvent.Source.OPERATOR),
        (OrderEvent.Type.COMPLETED, OrderEvent.Source.USER),
    ]
    audits = AuditLog.objects.filter(resource_id=order_no).order_by("id")
    assert [a.action for a in audits] == ["order.ship", "order.confirm_receipt"]

    # 交易记录：失败 + 成功两条，金额都等于订单应付，前端不需要再算一次。
    records = client.get(RECORD_URL, {"order_no": order_no})
    assert records.status_code == 200, records.content
    assert records.data["total"] == 2
    assert all(row["amount"] == "39.80" for row in records.data["items"])
    assert all(row["order_status"] == Order.Status.COMPLETED for row in records.data["items"])
    assert PaymentAttempt.objects.filter(order=order_row).count() == 2


def test_no_real_payment_network_call(auth_client, sku, address, monkeypatch):
    """[INT-FLOW-02][I05-T05] 支付全程不发外部网络请求：屏蔽 socket 后仍能完成模拟支付。"""
    order = auth_client.post(
        ORDER_URL,
        {
            "items": [{"sku_id": str(sku.pk), "quantity": 1}],
            "address_id": str(address.pk),
            "idempotency_key": new_key("order"),
        },
        format="json",
    )
    assert order.status_code == 201, order.content

    attempts: list[tuple] = []

    def blocked_connect(self, address_pair):
        attempts.append(address_pair)
        raise AssertionError(f"模拟支付不应发起网络连接：{address_pair}")

    def blocked_create_connection(address_pair, *args, **kwargs):
        attempts.append(address_pair)
        raise AssertionError(f"模拟支付不应发起网络连接：{address_pair}")

    monkeypatch.setattr(socket.socket, "connect", blocked_connect, raising=False)
    monkeypatch.setattr(socket, "create_connection", blocked_create_connection, raising=False)

    paid = auth_client.post(
        pay_url(order.data["order_no"]),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key("pay"),
    )

    assert paid.status_code == 201, paid.content
    assert paid.data["order_status"] == Order.Status.PAID
    assert attempts == []


def test_payments_app_has_no_gateway_or_callback_surface():
    """[INT-FLOW-03][I05-T05] 代码与路由里不存在支付网关、回调或外呼客户端。"""
    app_dir = Path(apps.payments.__file__).parent
    forbidden = (
        "import requests",
        "import httpx",
        "import aiohttp",
        "import urllib",
        "import http.client",
        "urlopen(",
        "webhook",
        "notify_url",
        "callback_url",
    )
    for path in app_dir.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{path.name} 出现外部支付痕迹：{token}"

    from django.urls import get_resolver

    names = []

    def walk(patterns, prefix=""):
        for pattern in patterns:
            if hasattr(pattern, "url_patterns"):
                walk(pattern.url_patterns, prefix + str(pattern.pattern))
            else:
                names.append(prefix + str(pattern.pattern))

    walk(get_resolver().url_patterns)
    joined = " ".join(names).lower()
    for token in ("callback", "webhook", "notify", "return_url"):
        assert token not in joined, f"URL 配置出现支付回调入口：{token}"


def test_legacy_orders_from_i04_stay_readable_and_operable(auth_client, user, sku):
    """[INT-FLOW-04][I05-T05] I04 形态的历史订单在 I05 下仍可读、可取消，新字段保持 NULL。"""
    now = timezone.now()
    legacy = {
        "pending_payment": Order.objects.create(
            order_no="20261130120000LEGACY",
            user=user,
            status=Order.Status.PENDING_PAYMENT,
            subtotal=Decimal("19.90"),
            payable_amount=Decimal("19.90"),
            address_snapshot={"recipient": "历史收件人"},
            expires_at=now + timedelta(hours=1),
        ),
        "cancelled": Order.objects.create(
            order_no="20261130120001LEGACY",
            user=user,
            status=Order.Status.CANCELLED,
            subtotal=Decimal("19.90"),
            payable_amount=Decimal("19.90"),
            address_snapshot={"recipient": "历史收件人"},
            cancelled_at=now,
            cancel_reason="用户在前台取消",
        ),
        "closed": Order.objects.create(
            order_no="20261130120002LEGACY",
            user=user,
            status=Order.Status.CLOSED,
            subtotal=Decimal("19.90"),
            payable_amount=Decimal("19.90"),
            address_snapshot={"recipient": "历史收件人"},
            closed_at=now,
        ),
    }

    listed = auth_client.get("/api/v1/orders/", {"page_size": 50})
    assert listed.status_code == 200, listed.content
    seen = {row["order_no"]: row["status"] for row in listed.data["items"]}
    for status_value, order in legacy.items():
        assert seen[order.order_no] == status_value

    for status_value, order in legacy.items():
        detail = auth_client.get(f"/api/v1/orders/{order.order_no}/")
        assert detail.status_code == 200, detail.content
        assert detail.data["status"] == status_value
        # I05 新增的三个时间字段对历史行一律为 NULL，不做数据回填。
        assert detail.data["paid_at"] is None
        assert detail.data["shipped_at"] is None
        assert detail.data["completed_at"] is None
        assert detail.data["payable_amount"] == "19.90"
        assert detail.data["discount_amount"] == "0.00"
        # I06 之前没有券：新字段对历史行是空串/NULL，读取与支付都不受影响。
        assert detail.data.get("coupon_no", "") == ""
        assert detail.data.get("coupon_title", "") == ""

    # 历史待支付单仍可走 I05 的新路径：支付成功并落 paid_at。
    payable = auth_client.post(
        pay_url(legacy["pending_payment"].order_no),
        {"result": "success"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=new_key("pay"),
    )
    assert payable.status_code == 201, payable.content
    assert payable.data["order_status"] == Order.Status.PAID

    # 历史终态单仍按 I05 口径拒绝，不会被新状态机误放行。
    for status_value in ("cancelled", "closed"):
        rejected = auth_client.post(
            pay_url(legacy[status_value].order_no),
            {"result": "success"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=new_key("pay"),
        )
        assert rejected.status_code == 409, rejected.content
        assert rejected.data["error"]["code"] == "ORDER_NOT_PAYABLE"


def test_i05_migrations_only_add_columns_and_extend_choices():
    """[INT-FLOW-05][I05-T05] `orders.0003/0004` 只加可空列与扩 choices，无数据改写或删列。"""
    from django.db import migrations
    from django.db.models import NOT_PROVIDED

    allowed_targets = {
        ("order", "status"),
        ("orderevent", "event_type"),
        ("orderevent", "source"),
    }
    for module_name in ("0003_order_paid", "0004_order_fulfillment"):
        module = importlib.import_module(f"apps.orders.migrations.{module_name}")
        for operation in module.Migration.operations:
            assert isinstance(
                operation, (migrations.AddField, migrations.AlterField)
            ), f"{module_name} 出现非增量操作：{type(operation).__name__}"
            if isinstance(operation, migrations.AddField):
                assert operation.field.null is True, f"{module_name}.{operation.name} 必须是可空列"
                assert operation.field.default is NOT_PROVIDED
            else:
                assert (
                    operation.model_name,
                    operation.name,
                ) in allowed_targets, f"{module_name} 改了不该改的字段：{operation.name}"
                assert operation.field.choices, "AlterField 只允许扩 choices"


@pytest.mark.django_db(transaction=True)
def test_migration_roundtrip_keeps_legacy_rows(user):
    """[INT-FLOW-06][I05-T05] 回退到 `orders.0002` 造历史单，再前滚到最新，行与金额原样保留。"""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    executor.migrate([("orders", "0002_orderevent")])
    old_apps = executor.loader.project_state([("orders", "0002_orderevent")]).apps
    OldOrder = old_apps.get_model("orders", "Order")
    order_no = "20261130130000ROUNDT"

    try:
        OldOrder.objects.create(
            order_no=order_no,
            user_id=user.pk,
            status="cancelled",
            subtotal=Decimal("39.80"),
            discount_amount=Decimal("0.00"),
            shipping_amount=Decimal("0.00"),
            payable_amount=Decimal("39.80"),
            address_snapshot={"recipient": "迁移前收件人"},
        )
    finally:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())

    row = Order.objects.get(order_no=order_no)
    assert row.status == Order.Status.CANCELLED
    assert row.payable_amount == Decimal("39.80")
    assert row.address_snapshot["recipient"] == "迁移前收件人"
    assert row.paid_at is None
    assert row.shipped_at is None
    assert row.completed_at is None
