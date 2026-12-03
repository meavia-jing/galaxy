"""I08 复核共用部分：结果表、造数与自清理。

所有临时数据都带 ``i08acc_`` 用户名前缀与 ``i08acc-`` 商品 slug 前缀，
跑完由 ``cleanup()`` 删除，中断过的运行由 ``sweep_stale()`` 兜底。
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog
from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderItem
from apps.reviews.models import Review
from apps.reviews.services import ACTION_APPROVE, moderate_review

RESULTS: list[tuple[str, bool, str]] = []
SUFFIX = uuid.uuid4().hex[:8]
SCRIPT_TEXT = "<script>alert('x')</script> 不是脚本"

# APIClient 的默认 Host 是 testserver；只在进程内放开，不改设置文件。
if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]


def record(check_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((check_id, ok, detail))


def code_of(response) -> str:
    data = getattr(response, "data", None) or {}
    return (data.get("error") or {}).get("code", "")


def fields_of(response) -> dict:
    data = getattr(response, "data", None) or {}
    return ((data.get("error") or {}).get("fields") or {})


def api(user) -> APIClient:
    """``api(None)`` 即游客：公开列表与汇总不需要登录。"""
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def make_product(tag: str) -> tuple[Product, SKU]:
    category = Category.objects.order_by("pk").first()
    if category is None:  # 演示库还没跑 seed_demo 时给出可读原因，而不是 500。
        raise RuntimeError("没有可用分类，请先执行 manage.py seed_demo")
    product = Product.objects.create(
        category=category,
        title=f"复核商品-{tag}-{SUFFIX}",
        slug=f"i08acc-{tag}-{SUFFIX}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product,
        sku_code=f"I08ACC-{tag}-{SUFFIX}",
        price=Decimal("10.00"),
        stock_total=100,
    )
    return product, sku


def make_order(user, sku: SKU, *, status: str, count: int = 1) -> Order:
    total = sku.price * count
    order = Order.objects.create(
        user=user,
        status=status,
        subtotal=total,
        payable_amount=total,
        address_snapshot={"recipient": "复核", "phone": "13800138000", "detail": "复核地址"},
    )
    for _ in range(count):
        OrderItem.objects.create(
            order=order,
            sku=sku,
            product_title=sku.product.title,
            sku_code=sku.sku_code,
            attributes=sku.attributes or {},
            unit_price=sku.price,
            quantity=1,
            line_amount=sku.price,
        )
    return order


def make_user(name: str):
    return get_user_model().objects.create_user(
        username=f"i08acc_{name}_{SUFFIX}", password="Pass2026!"
    )


def operator_user(users: list):
    """优先用演示库已有的运营账号；没有就临时建一个并登记清理。"""
    existing = get_user_model().objects.filter(role="operator").order_by("pk").first()
    if existing is not None:
        return existing
    created = get_user_model().objects.create_user(
        username=f"i08acc_op_{SUFFIX}", password="Pass2026!", role="operator"
    )
    users.append(created)
    return created


def approve_or_reject(review: Review, operator, action: str, reason: str = "") -> Review:
    return moderate_review(review, moderator=operator, action=action, reason=reason)


def approve(review: Review, operator) -> Review:
    return approve_or_reject(review, operator, ACTION_APPROVE)


def cleanup(users: list) -> None:
    User = get_user_model()
    pks = [u.pk for u in users if u.pk]

    def safe(label: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 清理失败必须显式暴露
            print(f"[WARN] 清理 {label} 失败：{exc}")

    review_ids = [
        str(pk) for pk in Review.objects.filter(user_id__in=pks).values_list("pk", flat=True)
    ]
    safe(
        "审计",
        lambda: AuditLog.objects.filter(
            resource_type="review", resource_id__in=review_ids
        ).delete(),
    )
    safe("评价", lambda: Review.objects.filter(user_id__in=pks).delete())
    safe("订单", lambda: Order.objects.filter(user_id__in=pks).delete())
    safe("商品", lambda: Product.objects.filter(slug__endswith=SUFFIX).delete())
    safe("用户", lambda: User.objects.filter(pk__in=pks).delete())

    leftover = {
        "评价": Review.objects.filter(user_id__in=pks).count(),
        "订单": Order.objects.filter(user_id__in=pks).count(),
        "商品": Product.objects.filter(slug__endswith=SUFFIX).count(),
        "用户": User.objects.filter(pk__in=pks).count(),
    }
    remaining = {k: v for k, v in leftover.items() if v}
    if remaining:
        print(f"[WARN] 临时数据残留：{remaining}（请手工清理，勿留到演示库）")


def sweep_stale() -> None:
    """清掉上次被中断的复核运行（用户名与商品 slug 固定前缀）。"""
    User = get_user_model()
    stale = list(User.objects.filter(username__startswith="i08acc_"))
    if stale:
        cleanup(stale)
    Product.objects.filter(slug__startswith="i08acc-").delete()
