"""创建订单（I04-T03）：库存占用 + 幂等 + 全链路回滚。

与报价的分工：``services.build_quote`` 只读、给用户看金额；本模块在**同一个事务**里
重新算一遍金额、锁库存、写订单、清购物车。两者共用 ``services`` 里的价格与可售性
函数，保证「看到的价」与「成交的价」不会因为两份代码而漂移。

并发与幂等三条硬约束：

1. 按 SKU 主键升序 ``select_for_update()``，固定加锁顺序，避免两个订单交叉加锁死锁。
2. 可用库存只在持有行锁后判断，判断通过就用 ``F()`` 原子加 ``stock_reserved``。
3. 幂等：``(user, idempotency_key)`` 唯一索引兜底；同键同参重放返回原订单，
   同键异参返回 409 ``IDEMPOTENCY_CONFLICT``，不做「悄悄改成新参数」。
"""
from __future__ import annotations

import hashlib
import json

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import status

from apps.catalog.models import SKU
from apps.cart.models import CartItem
from apps.coupons.services import attach_coupon_to_order, prepare_coupon_for_order
from common.exceptions import BusinessError

from .constants import PAYMENT_TTL
from .events import record_event
from .models import Order, OrderEvent, OrderItem
from .services import (
    SHIPPING_AMOUNT,
    _address_payload,
    _as_pk,
    _cart_lines,
    _load_address,
    _money,
    _parse_expected_total,
    _unavailable_reason,
    _validate_quantity,
)


def _normalize_lines(user, items) -> dict[int, int]:
    """把请求行（或购物车勾选项）归一成 ``{sku_pk: 总数量}``，同 SKU 重复行合并。"""
    aggregated: dict[int, int] = {}
    for raw_sku, quantity in _cart_lines(user, items):
        pk = _as_pk(raw_sku, "SKU_NOT_FOUND", "商品规格不存在")
        aggregated[pk] = aggregated.get(pk, 0) + int(quantity)
    for pk, quantity in aggregated.items():
        aggregated[pk] = _validate_quantity(quantity)
    return aggregated


def fingerprint_of(*, items, address_id, expected_total, coupon_id=None) -> str:
    """请求指纹：同一幂等键下参数是否一致的判据。

    只取「影响成交结果」的字段，且对行顺序与主键字符串写法做归一，
    避免前端把同一份请求里的商品换个顺序就被判成异参。
    """
    if items is None:
        normalized_items = None
    else:
        normalized_items = sorted(
            ({"sku_id": str(row["sku_id"]), "quantity": int(row["quantity"])} for row in items),
            key=lambda row: (row["sku_id"], row["quantity"]),
        )
    payload = {
        "items": normalized_items,
        "address_id": "" if address_id in (None, "") else str(address_id),
        "expected_total": "" if expected_total in (None, "") else str(expected_total),
        "coupon_id": "" if coupon_id in (None, "") else str(coupon_id),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _replay(existing: Order, fingerprint: str) -> tuple[Order, bool]:
    if existing.request_fingerprint and existing.request_fingerprint != fingerprint:
        raise BusinessError(
            "IDEMPOTENCY_CONFLICT",
            "同一幂等键的请求参数与首次提交不一致，请更换幂等键后重试",
            status.HTTP_409_CONFLICT,
            fields={"idempotency_key": existing.idempotency_key or ""},
        )
    return existing, True


def create_order(
    user,
    *,
    items=None,
    address_id=None,
    expected_total=None,
    coupon_id=None,
    idempotency_key=None,
) -> tuple[Order, bool]:
    """返回 ``(订单, 是否为幂等重放)``。任何一步失败整个事务回滚，不留半单。"""
    key = (idempotency_key or "").strip() or None
    fingerprint = fingerprint_of(
        items=items,
        address_id=address_id,
        expected_total=expected_total,
        coupon_id=coupon_id,
    )

    if key is not None:
        existing = Order.objects.filter(user=user, idempotency_key=key).first()
        if existing is not None:
            return _replay(existing, fingerprint)

    try:
        with transaction.atomic():
            return _create_locked(
                user,
                items=items,
                address_id=address_id,
                expected_total=expected_total,
                coupon_id=coupon_id,
                key=key,
                fingerprint=fingerprint,
            )
    except IntegrityError:
        # 只有「同键并发」这一种情况可以自愈：唯一索引冲突说明另一线程已建成订单。
        # 其他完整性错误（如库存 CHECK 约束）必须原样抛出，不能被吞成重放。
        if key is None:
            raise
        existing = Order.objects.filter(user=user, idempotency_key=key).first()
        if existing is None:
            raise
        return _replay(existing, fingerprint)


def _create_locked(user, *, items, address_id, expected_total, coupon_id, key, fingerprint):
    lines = _normalize_lines(user, items)
    address = _load_address(user, address_id)
    if address is None:
        raise BusinessError(
            "ADDRESS_REQUIRED", "请选择收货地址后再提交订单", status.HTTP_400_BAD_REQUEST
        )

    pks = sorted(lines)
    locked = {
        sku.pk: sku
        for sku in SKU.objects.select_for_update()
        .select_related("product")
        .filter(pk__in=pks)
        .order_by("pk")
    }

    subtotal = 0
    resolved: list[tuple[SKU, int, object]] = []
    for pk in pks:
        sku = locked.get(pk)
        if sku is None:
            raise BusinessError("SKU_NOT_FOUND", "商品规格不存在", status.HTTP_404_NOT_FOUND)
        quantity = lines[pk]
        reason = _unavailable_reason(sku, quantity)
        if reason:
            raise BusinessError(
                "SKU_UNAVAILABLE",
                f"「{sku.product.title}」{reason}",
                status.HTTP_400_BAD_REQUEST,
            )
        line_amount = _money(sku.price * quantity)
        subtotal += line_amount
        resolved.append((sku, quantity, line_amount))

    subtotal = _money(subtotal)
    # 券行锁一直持有到订单建成并写入 locked_order；同券并发两单只有一单能成功。
    coupon, discount_amount = prepare_coupon_for_order(user, coupon_id, subtotal)
    payable = _money(subtotal - discount_amount + SHIPPING_AMOUNT)

    expected = _parse_expected_total(expected_total)
    if expected is not None and expected != payable:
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

    order = Order.objects.create(
        user=user,
        subtotal=subtotal,
        discount_amount=discount_amount,
        shipping_amount=SHIPPING_AMOUNT,
        payable_amount=payable,
        coupon_no="" if coupon is None else coupon.coupon_no,
        coupon_title="" if coupon is None else coupon.template.name,
        address_snapshot=_address_payload(address),
        idempotency_key=key,
        request_fingerprint=fingerprint,
        expires_at=timezone.now() + PAYMENT_TTL,
    )
    attach_coupon_to_order(coupon, order)
    OrderItem.objects.bulk_create(
        [
            OrderItem(
                order=order,
                sku=sku,
                product_title=sku.product.title,
                sku_code=sku.sku_code,
                attributes=sku.attributes or {},
                unit_price=_money(sku.price),
                quantity=quantity,
                line_amount=line_amount,
            )
            for sku, quantity, line_amount in resolved
        ]
    )

    # 行锁已持有，这里做原子加；不用 ``sku.save()`` 是为了不覆盖别人刚写的字段。
    for sku, quantity, _ in resolved:
        SKU.objects.filter(pk=sku.pk).update(stock_reserved=F("stock_reserved") + quantity)

    # 与订单同一个事务：订单回滚则事件一起回滚，不会留下孤立的创建日志。
    record_event(
        order,
        OrderEvent.Type.CREATED,
        from_status="",
        source=OrderEvent.Source.USER,
        payload={"item_count": sum(quantity for _, quantity, _ in resolved)},
    )

    if items is None:
        # 只清「已下单的那几行」，未勾选的商品留在购物车里。
        CartItem.objects.filter(user=user, sku_id__in=pks, selected=True).delete()

    return order, False
