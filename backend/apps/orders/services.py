"""结算报价（I04-T02）。

报价是「用户看到的金额」与「服务端认定的金额」之间唯一的对账点，因此三条硬规则：

1. 金额只从 ``SKU.price`` 现读；客户端传来的任何价格/小计都只用作**比对**，
   绝不进入计算，否则前端篡改金额就能改成成交价。
2. ``expected_total`` 不一致就 409 ``PRICE_CHANGED``，让用户重新确认；
   不静默按新价成交，也不擅自改数量凑数。
3. 报价只读：不锁库存、不占券、不写库。真正的锁在 I04-T03 的创建订单事务里。

运费按架构 §1 固定 0.00（订单不拆单）；优惠券在 I06 接入前恒为 0.00。
"""
from decimal import Decimal, InvalidOperation

from rest_framework import status

from apps.accounts.models import Address
from apps.cart.models import MAX_QUANTITY, MIN_QUANTITY, CartItem
from apps.catalog.models import SKU
from apps.coupons.services import coupon_payload, list_coupons, resolve_coupon_for_quote
from common.exceptions import BusinessError

# 架构 §1：订单不拆单，运费固定 0.00；优惠金额由 I06 的券计算给出。
SHIPPING_AMOUNT = Decimal("0.00")
CENT = Decimal("0.01")


def _money(value: Decimal) -> Decimal:
    """统一量化到分，避免 0.1 + 0.2 这类浮点残留进入比较。"""
    return Decimal(value).quantize(CENT)


def _as_pk(raw, code: str, message: str) -> int:
    """JSON 里主键是字符串；非数字直接按「不存在」处理，不要让 int() 冒成 500。"""
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        raise BusinessError(code, message, status.HTTP_404_NOT_FOUND)


def _parse_expected_total(raw) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        return _money(Decimal(str(raw)))
    except (InvalidOperation, TypeError, ValueError):
        raise BusinessError(
            "INVALID_AMOUNT", "预期金额格式不正确", status.HTTP_400_BAD_REQUEST
        )


def _unavailable_reason(sku: SKU, quantity: int) -> str:
    product = sku.product
    if product.status != product.Status.ACTIVE:
        return "商品已下架"
    if not sku.is_active:
        return "该规格已停用"
    if sku.stock_available <= 0:
        return "已售罄"
    if sku.stock_available < quantity:
        return f"库存仅剩 {sku.stock_available} 件"
    return ""


def _cart_lines(user, items):
    """未显式传 items 时，用购物车里「勾选」的项报价。"""
    if items is not None:
        return [(item["sku_id"], item["quantity"]) for item in items]
    picked = list(
        CartItem.objects.filter(user=user, selected=True).values_list("sku_id", "quantity")
    )
    if not picked:
        raise BusinessError(
            "EMPTY_CHECKOUT",
            "购物车里没有勾选任何商品",
            status.HTTP_400_BAD_REQUEST,
        )
    return [(str(sku_id), quantity) for sku_id, quantity in picked]


def _validate_quantity(quantity: int) -> int:
    if quantity < MIN_QUANTITY or quantity > MAX_QUANTITY:
        raise BusinessError(
            "INVALID_QUANTITY",
            f"数量需在 {MIN_QUANTITY} 至 {MAX_QUANTITY} 之间",
            status.HTTP_400_BAD_REQUEST,
        )
    return quantity


def _load_address(user, address_id) -> Address | None:
    if address_id in (None, ""):
        return None
    pk = _as_pk(address_id, "ADDRESS_NOT_FOUND", "收货地址不存在")
    address = Address.objects.filter(pk=pk, user=user).first()
    if address is None:
        # 别人的地址与不存在的地址同样回 404：不泄露「这个 ID 存在但不属于你」。
        raise BusinessError("ADDRESS_NOT_FOUND", "收货地址不存在", status.HTTP_404_NOT_FOUND)
    return address


def _address_payload(address: Address | None):
    if address is None:
        return None
    return {
        "id": str(address.pk),
        "recipient": address.recipient,
        "phone": address.phone,
        "province": address.province,
        "city": address.city,
        "district": address.district,
        "detail": address.detail,
        "full_address": f"{address.province}{address.city}{address.district}{address.detail}",
    }


def build_quote(
    user, *, items=None, address_id=None, expected_total=None, coupon_id=None
) -> dict:
    """返回报价体（Decimal 未转字符串，由序列化器统一成两位小数字符串）。

    ``coupon_id`` 只接受一个：I06 明确不做叠加，每单最多一张券。
    """
    lines = _cart_lines(user, items)
    address = _load_address(user, address_id)

    resolved: list[tuple[SKU, int]] = []
    for raw_sku, quantity in lines:
        quantity = _validate_quantity(int(quantity))
        pk = _as_pk(raw_sku, "SKU_NOT_FOUND", "商品规格不存在")
        sku = SKU.objects.select_related("product").filter(pk=pk).first()
        if sku is None:
            raise BusinessError("SKU_NOT_FOUND", "商品规格不存在", status.HTTP_404_NOT_FOUND)
        resolved.append((sku, quantity))

    quoted_items = []
    blocking: list[str] = []
    subtotal = Decimal("0.00")
    for sku, quantity in resolved:
        reason = _unavailable_reason(sku, quantity)
        line_amount = _money(sku.price * quantity)
        available = reason == ""
        if available:
            subtotal += line_amount
        else:
            blocking.append(f"「{sku.product.title}」{reason}")
        quoted_items.append(
            {
                "sku_id": str(sku.pk),
                "product_id": str(sku.product_id),
                "product_title": sku.product.title,
                "sku_code": sku.sku_code,
                "attributes": sku.attributes or {},
                "unit_price": _money(sku.price),
                "quantity": quantity,
                "line_amount": line_amount,
                "available": available,
                "unavailable_reason": reason,
            }
        )

    subtotal = _money(subtotal)
    selected_coupon, discount_amount = resolve_coupon_for_quote(user, coupon_id, subtotal)
    payable = _money(subtotal - discount_amount + SHIPPING_AMOUNT)

    expected = _parse_expected_total(expected_total)
    if expected is not None and expected != payable:
        # fields 保留最新金额：前端不必再多打一次接口就能提示「原来多少、现在多少」。
        raise BusinessError(
            "PRICE_CHANGED",
            "商品价格或优惠金额已变化，请确认最新金额后再提交",
            status.HTTP_409_CONFLICT,
            fields={
                "expected_total": str(expected),
                "subtotal": str(subtotal),
                "discount_amount": str(discount_amount),
                "shipping_amount": str(SHIPPING_AMOUNT),
                "payable_amount": str(payable),
            },
        )

    if address is None:
        blocking.append("请选择收货地址")

    return {
        "items": quoted_items,
        "item_count": sum(item["quantity"] for item in quoted_items if item["available"]),
        "subtotal": subtotal,
        "discount_amount": discount_amount,
        "shipping_amount": SHIPPING_AMOUNT,
        "payable_amount": payable,
        "address": _address_payload(address),
        "coupon": (
            None
            if selected_coupon is None
            else coupon_payload(selected_coupon, subtotal=subtotal)
        ),
        "coupon_options": list_coupons(user, subtotal=subtotal),
        "can_submit": not blocking,
        "blocking_reasons": blocking,
    }
