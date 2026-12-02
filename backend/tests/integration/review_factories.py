"""评价用例的搭建工具（只给测试用，不进生产代码）。

T01 的 ``test_review_submission.py`` 已经有一套内联 fixture；
这里抽成函数，供 T02 的审核与公开列表用例复用，避免三个文件各写一遍
「分类 → 商品 → SKU → 已完成订单 → 订单项」。
"""
from __future__ import annotations

from decimal import Decimal

from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderItem
from apps.reviews.models import Review


def make_product(*, slug: str = "review-product", status: str = Product.Status.ACTIVE) -> Product:
    category, _ = Category.objects.get_or_create(
        slug="review-cat", defaults={"name": "评价分类"}
    )
    return Product.objects.create(
        category=category, title="评价商品", slug=slug, status=status
    )


def make_sku(product: Product, *, code: str = "REVIEW-SKU-1", price: str = "30.00") -> SKU:
    return SKU.objects.create(
        product=product, sku_code=code, price=Decimal(price), stock_total=20
    )


def make_completed_order(user, sku: SKU, *, status: str = Order.Status.COMPLETED):
    order = Order.objects.create(
        user=user, status=status, subtotal=Decimal("30.00"), payable_amount=Decimal("30.00")
    )
    item = OrderItem.objects.create(
        order=order,
        sku=sku,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        unit_price=sku.price,
        quantity=1,
        line_amount=Decimal("30.00"),
    )
    return order, item


def make_review(user, sku: SKU, **overrides) -> Review:
    """直接写一条评价（默认待审）；仅用于「审核/公开」用例造初始状态。

    自己建单与订单项的版本；已有订单项时用 :func:`make_review_for_item`，
    否则评价会挂到另一张订单上（详情接口自然读不到）。
    """
    order, item = make_completed_order(user, sku)
    return make_review_for_item(user, item, order=order, **overrides)


def make_review_for_item(user, item, *, order=None, **overrides) -> Review:
    """给**已有**订单项写一条评价，供订单详情回显用例使用。"""
    values = {
        "order_item": item,
        "order": order or item.order,
        "user": user,
        "product": item.sku.product if item.sku_id else None,
        "product_title": item.product_title,
        "sku_code": item.sku_code,
        "rating": 5,
        "content": "",
        "status": Review.Status.PENDING,
    }
    values.update(overrides)
    return Review.objects.create(**values)
