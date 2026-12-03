"""I09 复核共用部分：结果表、造数与自清理（对应 `scripts/accept-i09.py`）。

所有临时数据都带 ``i09acc_`` 用户名前缀；会话名下的消息、已读游标随会话级联删除，
订单必须在删会话之后再删（``Conversation.order`` 是 ``PROTECT``）。
中断过的运行由 ``sweep_stale()`` 兜底。
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import AuditLog
from apps.catalog.models import Category, Product, SKU
from apps.notifications.models import Notification, NotificationOutbox
from apps.orders.models import Order, OrderItem
from apps.support.models import Conversation

RESULTS: list[tuple[str, bool, str]] = []
SUFFIX = uuid.uuid4().hex[:8]
PREFIX = "i09acc_"
# 纯文本口径的探针：后端不得改写、前端不得执行。
SCRIPT_TEXT = "<script>alert('x')</script> 不是脚本"

# APIClient 默认 Host 是 testserver；只在进程内放开，不改设置文件。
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
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def make_user(name: str, *, role: str = "user"):
    return get_user_model().objects.create_user(
        username=f"{PREFIX}{name}_{SUFFIX}", password="Pass2026!", role=role
    )


def agent_user(users: list):
    """优先用演示库已有的客服账号；没有就临时建一个并登记清理。"""
    existing = get_user_model().objects.filter(role="agent").order_by("pk").first()
    if existing is not None:
        return existing
    created = make_user("agent", role="agent")
    users.append(created)
    return created


def make_product(tag: str) -> tuple[Product, SKU]:
    category = Category.objects.order_by("pk").first()
    if category is None:  # 演示库还没跑 seed_demo 时给出可读原因，而不是 500。
        raise RuntimeError("没有可用分类，请先执行 manage.py seed_demo")
    product = Product.objects.create(
        category=category,
        title=f"复核商品-{tag}-{SUFFIX}",
        slug=f"i09acc-{tag}-{SUFFIX}",
        status=Product.Status.ACTIVE,
    )
    sku = SKU.objects.create(
        product=product,
        sku_code=f"I09ACC-{tag}-{SUFFIX}",
        price=Decimal("10.00"),
        stock_total=100,
    )
    return product, sku


def make_order(user, sku: SKU, *, count: int = 1) -> Order:
    """复核只关心「本人订单」这一条前置条件，状态用待支付即可。"""
    total = sku.price * count
    order = Order.objects.create(
        user=user,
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


def make_conversation(owner, order) -> Conversation:
    return Conversation.objects.create(user=owner, order=order)


def cleanup(users: list) -> None:
    User = get_user_model()
    pks = [u.pk for u in users if u.pk]

    def safe(label: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 清理失败必须显式暴露
            print(f"[WARN] 清理 {label} 失败：{exc}")

    conversation_pks = list(
        Conversation.objects.filter(user_id__in=pks).values_list("pk", flat=True)
    )
    safe(
        "审计",
        lambda: AuditLog.objects.filter(
            resource_type="conversation",
            resource_id__in=[str(pk) for pk in conversation_pks],
        ).delete(),
    )
    # 顺序不能换：会话对订单是 PROTECT，必须先删会话（消息/游标随之级联）。
    safe("会话", lambda: Conversation.objects.filter(pk__in=conversation_pks).delete())
    safe("通知", lambda: Notification.objects.filter(user_id__in=pks).delete())
    safe("投递任务", lambda: NotificationOutbox.objects.filter(user_id__in=pks).delete())
    safe("订单", lambda: Order.objects.filter(user_id__in=pks).delete())
    safe("商品", lambda: Product.objects.filter(slug__endswith=SUFFIX).delete())
    safe("用户", lambda: User.objects.filter(pk__in=pks).delete())

    leftover = {
        "会话": Conversation.objects.filter(pk__in=conversation_pks).count(),
        "订单": Order.objects.filter(user_id__in=pks).count(),
        "商品": Product.objects.filter(slug__endswith=SUFFIX).count(),
        "用户": User.objects.filter(pk__in=pks).count(),
    }
    remaining = {k: v for k, v in leftover.items() if v}
    if remaining:
        print(f"[WARN] 临时数据残留：{remaining}（请手工清理，勿留到演示库）")


def sweep_stale() -> None:
    """清掉上次被中断的复核运行（用户名固定前缀）。"""
    stale = list(get_user_model().objects.filter(username__startswith=PREFIX))
    if stale:
        cleanup(stale)
    Product.objects.filter(slug__startswith="i09acc-").delete()
