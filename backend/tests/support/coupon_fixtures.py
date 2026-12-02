"""I06 优惠券测试的公共构造器（不被 pytest 收集）。"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import F
from django.utils import timezone

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.coupons.models import Coupon, CouponTemplate

User = get_user_model()


def make_user(prefix: str = "cp"):
    return User.objects.create_user(
        username=f"{prefix}_{uuid.uuid4().hex[:8]}", password="Pass2026!"
    )


def make_address(user) -> Address:
    return Address.objects.create(
        user=user,
        recipient="测试收件人",
        phone="13700137000",
        province="广东省",
        city="深圳市",
        district="南山区",
        detail="科技园 1 号",
    )


def make_sku(*, price: str = "100.00", stock: int = 10) -> SKU:
    category = Category.objects.create(
        name="优惠券分类", slug=f"cp-cat-{uuid.uuid4().hex[:8]}"
    )
    product = Product.objects.create(
        category=category,
        title="优惠券商品",
        slug=f"cp-prod-{uuid.uuid4().hex[:8]}",
        status=Product.Status.ACTIVE,
    )
    return SKU.objects.create(
        product=product,
        sku_code=f"CP-{uuid.uuid4().hex[:8]}",
        price=Decimal(price),
        stock_total=stock,
    )


def make_template(**overrides) -> CouponTemplate:
    values = {
        "name": f"满减券-{uuid.uuid4().hex[:6]}",
        "discount_amount": Decimal("10.00"),
        "min_spend": Decimal("50.00"),
        "total_quantity": 10,
        "valid_days": 7,
    }
    values.update(overrides)
    return CouponTemplate.objects.create(**values)


def make_coupon(user, *, template=None, **overrides) -> Coupon:
    template = template or make_template()
    now = timezone.now()
    values = {
        "user": user,
        "template": template,
        "valid_from": now - timedelta(minutes=1),
        "valid_until": now + timedelta(days=7),
    }
    values.update(overrides)
    coupon = Coupon.objects.create(**values)
    CouponTemplate.objects.filter(pk=template.pk).update(issued_count=F("issued_count") + 1)
    return coupon
