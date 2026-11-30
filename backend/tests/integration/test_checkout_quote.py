"""I04-T02 结算报价：服务端重算、地址归属、涨价 409、前端改金额无效。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from apps.accounts.models import Address
from apps.cart.models import CartItem
from apps.catalog.models import Category, Product, SKU

pytestmark = pytest.mark.django_db

QUOTE_URL = "/api/v1/checkout/quote/"


@pytest.fixture
def category(db):
    return Category.objects.create(name="结算分类", slug="test-cat-quote")


@pytest.fixture
def product(category):
    return Product.objects.create(
        category=category,
        title="结算商品",
        slug="test-product-quote",
        status=Product.Status.ACTIVE,
    )


@pytest.fixture
def sku(product):
    return SKU.objects.create(
        product=product, sku_code="QUOTE-SKU-1", price=Decimal("99.00"), stock_total=20
    )


@pytest.fixture
def address(user):
    return Address.objects.create(
        user=user,
        recipient="张三",
        phone="13800138000",
        province="广东省",
        city="深圳市",
        district="南山区",
        detail="科技园 1 号",
        is_default=True,
    )


def _quote(client, **payload):
    return client.post(QUOTE_URL, payload, format="json")


def test_quote_recomputes_subtotal_and_ignores_client_price(auth_client, sku, address):
    """[INT-QUOTE-01][I04-T02] 小计由服务端按 SKU 现价重算，客户端传的金额被忽略。"""
    response = _quote(
        auth_client,
        items=[{"sku_id": str(sku.pk), "quantity": 2, "unit_price": "0.01", "line_amount": "0.02"}],
        address_id=str(address.pk),
    )

    assert response.status_code == 200, response.content
    body = response.data
    assert body["subtotal"] == "198.00"
    assert body["shipping_amount"] == "0.00"
    assert body["discount_amount"] == "0.00"
    assert body["payable_amount"] == "198.00"
    assert body["items"][0]["unit_price"] == "99.00"
    assert body["items"][0]["line_amount"] == "198.00"
    assert body["can_submit"] is True


def test_quote_defaults_to_selected_cart_items(auth_client, user, sku, address):
    """[INT-QUOTE-02][I04-T02] 不传 items 时按购物车勾选项报价；未勾选则 400。"""
    CartItem.objects.create(user=user, sku=sku, quantity=3, selected=True)

    response = _quote(auth_client, address_id=str(address.pk))
    assert response.status_code == 200
    assert response.data["subtotal"] == "297.00"
    assert response.data["item_count"] == 3

    CartItem.objects.filter(user=user).update(selected=False)
    empty = _quote(auth_client, address_id=str(address.pk))
    assert empty.status_code == 400
    assert empty.data["error"]["code"] == "EMPTY_CHECKOUT"


def test_quote_rejects_foreign_address(auth_client, make_user, sku):
    """[INT-QUOTE-03][I04-T02] 地址必须属于本人；别人的地址与不存在同样 404。"""
    other = make_user()
    foreign = Address.objects.create(
        user=other,
        recipient="李四",
        phone="13900139000",
        province="北京市",
        city="北京市",
        district="朝阳区",
        detail="某路 2 号",
    )

    response = _quote(
        auth_client, items=[{"sku_id": str(sku.pk), "quantity": 1}], address_id=str(foreign.pk)
    )

    assert response.status_code == 404, response.content
    assert response.data["error"]["code"] == "ADDRESS_NOT_FOUND"
    # 不泄露该地址确实存在：不返回任何收件人信息。
    assert "李四" not in response.content.decode()


def test_price_change_returns_409_with_latest_amounts(auth_client, sku, address):
    """[INT-QUOTE-04][I04-T02] 涨价后提交旧应付金额 → 409 PRICE_CHANGED 并带回新价。"""
    items = [{"sku_id": str(sku.pk), "quantity": 2}]
    first = _quote(auth_client, items=items, address_id=str(address.pk))
    assert first.data["payable_amount"] == "198.00"

    sku.price = Decimal("109.00")
    sku.save(update_fields=["price"])

    stale = _quote(
        auth_client, items=items, address_id=str(address.pk), expected_total="198.00"
    )
    assert stale.status_code == 409, stale.content
    assert stale.data["error"]["code"] == "PRICE_CHANGED"
    fields = stale.data["error"]["fields"]
    assert fields["expected_total"] == "198.00"
    assert fields["payable_amount"] == "218.00"

    # 用户确认新价后再问一次：金额一致即正常返回，不再 409。
    confirmed = _quote(
        auth_client, items=items, address_id=str(address.pk), expected_total="218.00"
    )
    assert confirmed.status_code == 200
    assert confirmed.data["payable_amount"] == "218.00"


def test_quote_without_address_cannot_submit(auth_client, sku):
    """[INT-QUOTE-05][I04-T02] 未选地址时金额照常返回，但 can_submit=false 并给出原因。"""
    response = _quote(auth_client, items=[{"sku_id": str(sku.pk), "quantity": 1}])

    assert response.status_code == 200
    assert response.data["can_submit"] is False
    assert response.data["blocking_reasons"] == ["请选择收货地址"]
    assert response.data["address"] is None


def test_unavailable_lines_are_excluded_from_subtotal(auth_client, sku, address):
    """[INT-QUOTE-06][I04-T02] 下架或缺货的项不计入小计，并阻止提交。"""
    sku.stock_total = 2
    sku.save(update_fields=["stock_total"])

    short = _quote(
        auth_client,
        items=[{"sku_id": str(sku.pk), "quantity": 5}],
        address_id=str(address.pk),
    )
    assert short.status_code == 200
    assert short.data["subtotal"] == "0.00"
    assert short.data["items"][0]["available"] is False
    assert "库存仅剩 2 件" in short.data["items"][0]["unavailable_reason"]
    assert short.data["can_submit"] is False

    sku.product.status = Product.Status.ARCHIVED
    sku.product.save(update_fields=["status"])
    offline = _quote(
        auth_client,
        items=[{"sku_id": str(sku.pk), "quantity": 1}],
        address_id=str(address.pk),
    )
    assert offline.data["items"][0]["unavailable_reason"] == "商品已下架"
    assert offline.data["can_submit"] is False


def test_invalid_payloads(auth_client, sku):
    """[INT-QUOTE-07][I04-T02] 不存在的 SKU、非数字 ID、越界数量都被明确拒绝。"""
    cases = [
        ({"items": [{"sku_id": "99999999", "quantity": 1}]}, "SKU_NOT_FOUND", 404),
        ({"items": [{"sku_id": "abc", "quantity": 1}]}, "SKU_NOT_FOUND", 404),
        ({"items": [{"sku_id": str(sku.pk), "quantity": 0}]}, "INVALID_REQUEST", 400),
        ({"items": [{"sku_id": str(sku.pk), "quantity": 100}]}, "INVALID_QUANTITY", 400),
    ]

    for payload, code, status_code in cases:
        response = _quote(auth_client, **payload)
        assert response.status_code == status_code, (payload, response.content)
        assert response.data["error"]["code"] == code


def test_quote_requires_login(api_client, sku):
    """[INT-QUOTE-08][I04-T02] 未登录不能报价。"""
    response = api_client.post(
        QUOTE_URL, {"items": [{"sku_id": str(sku.pk), "quantity": 1}]}, format="json"
    )
    assert response.status_code == 401
    assert response.data["error"]["code"] == "UNAUTHORIZED"
