"""清理 E2E 用例在演示库里留下的账号与业务数据。

为什么需要：Playwright 的每个用例都自建用户（前缀见 ``E2E_PREFIXES``）并真下单，
跑一轮会在演示库留下用户 / 地址 / 购物车行 / 券 / 订单；券的 ``issued_count`` 还会
被永久加一，重复跑会把演示模板的配额耗光。这个命令把这些痕迹按外键依赖顺序删掉，
并把被删订单占用的库存、被删券占用的发放量还原，让「跑完 E2E」等于「没跑过」。

用法（在 ``backend/`` 目录下）::

    python manage.py purge_e2e_data               # 只统计，不写库（安全默认）
    python manage.py purge_e2e_data --confirm     # 真删
    python manage.py purge_e2e_data --prefix coupon --confirm   # 只清某一类

为什么删订单前要先还库存
------------------------

``pending_payment`` 的单只占用 ``stock_reserved``，``paid/shipped/completed`` 的单在
支付时已经把 ``stock_total`` 与 ``stock_reserved`` 各减了一次。直接删行会让总量永远
少掉几件，下一次加购就少一批可卖库存。所以按状态分别还原：

============ ====================================
订单状态      删除前要还原的库存
============ ====================================
pending_payment ``stock_reserved -= 件数``
paid / shipped / completed ``stock_total += 件数``
cancelled / closed 不还原（取消/关闭时已还过）
============ ====================================

**这不是业务流程**：真实用户不会删订单。命令只服务于演示库复位，所以把「按状态还原」
写在命令里，而不是塞进 ``lifecycle`` 的状态机。
"""
from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F, IntegerField, Q, Value
from django.db.models.functions import Greatest

from apps.accounts.models import Address, AuditLog, User
from apps.cart.models import CartItem
from apps.catalog.models import SKU
from apps.coupons.models import Coupon, CouponEvent, CouponTemplate
from apps.notifications.models import Notification, NotificationOutbox
from apps.orders.models import Order, OrderEvent
from apps.payments.models import PaymentAttempt
from apps.reviews.models import Review
from apps.support.models import Conversation

# 与 frontend/e2e/*.spec.ts 里 uniqueUsername('<prefix>') 的取值保持一致；
# 新增用例若用了新前缀，两处要一起改，否则清理会漏。
E2E_PREFIXES = (
    "e2e",
    "addr",
    "mob",
    "cart",
    "order",
    "coupon",
    "pay",
    "flow",
    "notif",
    "review",
    "chat",
)

PENDING = Order.Status.PENDING_PAYMENT
STOCK_CONSUMED = (Order.Status.PAID, Order.Status.SHIPPED, Order.Status.COMPLETED)


def _order_stock_totals(order: Order) -> dict[int, int]:
    """按 SKU 汇总件数；SKU 已删除的行没有可还的库存。"""
    totals: dict[int, int] = {}
    for sku_id, quantity in order.items.values_list("sku_id", "quantity"):
        if sku_id is None:
            continue
        totals[sku_id] = totals.get(sku_id, 0) + int(quantity)
    return totals


def _restore_stock(order: Order) -> None:
    """把这一单对库存的影响撤回，口径见模块文档的表格。"""
    if order.status not in (PENDING, *STOCK_CONSUMED):
        return
    totals = _order_stock_totals(order)
    if not totals:
        return
    for sku_id, quantity in totals.items():
        if order.status == PENDING:
            SKU.objects.filter(pk=sku_id).update(
                stock_reserved=Greatest(
                    F("stock_reserved") - Value(quantity), Value(0), output_field=IntegerField()
                )
            )
        else:
            SKU.objects.filter(pk=sku_id).update(
                stock_total=F("stock_total") + Value(quantity)
            )


def _restore_issued_counts(coupons) -> None:
    """删券后把模板的 ``issued_count`` 减回去，否则演示配额会被测试跑空。"""
    per_template: dict[int, int] = {}
    for template_id in coupons.values_list("template_id", flat=True):
        per_template[template_id] = per_template.get(template_id, 0) + 1
    for template_id, count in per_template.items():
        CouponTemplate.objects.filter(pk=template_id, issued_count__gte=count).update(
            issued_count=F("issued_count") - count
        )


def collect_targets(prefixes=E2E_PREFIXES) -> dict:
    """按前缀找待删用户，并顺便统计会被连带删除的子数据。"""
    query = Q()
    for prefix in prefixes:
        query |= Q(username__startswith=prefix)
    users = User.objects.filter(query, is_staff=False, is_superuser=False)
    pks = list(users.values_list("pk", flat=True))
    return {
        "users": users,
        "order_pks": list(Order.objects.filter(user_id__in=pks).values_list("pk", flat=True)),
        "coupon_pks": list(Coupon.objects.filter(user_id__in=pks).values_list("pk", flat=True)),
        "address_count": Address.objects.filter(user_id__in=pks).count(),
        "cart_count": CartItem.objects.filter(user_id__in=pks).count(),
        "notification_count": Notification.objects.filter(user_id__in=pks).count(),
        "outbox_count": NotificationOutbox.objects.filter(user_id__in=pks).count(),
        "coupon_event_count": CouponEvent.objects.filter(user_id__in=pks).count(),
        "review_count": Review.objects.filter(user_id__in=pks).count(),
        "conversation_count": Conversation.objects.filter(user_id__in=pks).count(),
    }


def purge(targets: dict) -> dict:
    """在**一个事务**里删除并还原库存/发放量；任一步失败全部回滚。"""
    users = targets["users"]
    user_pks = list(users.values_list("pk", flat=True))
    orders = Order.objects.filter(pk__in=targets["order_pks"])
    coupons = Coupon.objects.filter(pk__in=targets["coupon_pks"])
    restored = {"reserved": 0, "total": 0}

    with transaction.atomic():
        for order in orders.prefetch_related("items"):
            if order.status == PENDING:
                restored["reserved"] += sum(_order_stock_totals(order).values())
            elif order.status in STOCK_CONSUMED:
                restored["total"] += sum(_order_stock_totals(order).values())
            _restore_stock(order)

        PaymentAttempt.objects.filter(order__in=orders).delete()
        OrderEvent.objects.filter(order__in=orders).delete()
        # 评价随订单/用户级联删除；显式删是为了在摘要里报数量（E2E 会造评价）。
        Review.objects.filter(user_id__in=user_pks).delete()
        # 会话对订单是 PROTECT，必须先删（消息与已读游标随会话级联）。
        Conversation.objects.filter(user_id__in=user_pks).delete()
        orders.delete()

        # 通知与投递任务都挂在用户上（CASCADE），但显式删是为了能在摘要里报数量；
        # 领券事件同理，它挂在券上，删除券之前先删干净。
        Notification.objects.filter(user_id__in=user_pks).delete()
        NotificationOutbox.objects.filter(user_id__in=user_pks).delete()
        CouponEvent.objects.filter(user_id__in=user_pks).delete()

        _restore_issued_counts(coupons)
        coupons.delete()

        AuditLog.objects.filter(actor_id__in=user_pks).delete()
        Address.objects.filter(user_id__in=user_pks).delete()
        CartItem.objects.filter(user_id__in=user_pks).delete()
        User.objects.filter(pk__in=user_pks).delete()

    return {
        "users": len(user_pks),
        "orders": len(targets["order_pks"]),
        "coupons": len(targets["coupon_pks"]),
        "addresses": targets["address_count"],
        "cart_items": targets["cart_count"],
        "notifications": targets["notification_count"],
        "outbox": targets["outbox_count"],
        "coupon_events": targets["coupon_event_count"],
        "reviews": targets["review_count"],
        "conversations": targets["conversation_count"],
        **restored,
    }


class Command(BaseCommand):
    help = "删除 E2E 用例留下的用户/订单/券，并还原库存与券发放量（默认只统计）"

    def add_arguments(self, parser):
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="真的删除；不加只打印统计，不修改任何数据",
        )
        parser.add_argument(
            "--prefix",
            action="append",
            default=None,
            help=f"只清指定前缀，可重复；默认 {', '.join(E2E_PREFIXES)}",
        )

    def handle(self, *args, **options):
        prefixes = tuple(options["prefix"] or E2E_PREFIXES)
        unknown = [p for p in prefixes if p not in E2E_PREFIXES]
        if unknown:
            # 新前缀必须先写进 E2E_PREFIXES，避免这条命令变成「按任意字符串删用户」。
            self.stderr.write(
                f"未登记的前缀 {unknown}；请先加入 apps/core/management/commands/purge_e2e_data.py "
                f"的 E2E_PREFIXES"
            )
            return

        targets = collect_targets(prefixes)
        users = targets["users"]
        if not users.exists():
            self.stdout.write("没有匹配的 E2E 数据，无需清理")
            return

        counts = {
            "用户": users.count(),
            "订单": len(targets["order_pks"]),
            "优惠券": len(targets["coupon_pks"]),
            "地址": targets["address_count"],
            "购物车行": targets["cart_count"],
            "通知": targets["notification_count"],
            "投递任务": targets["outbox_count"],
            "领券事件": targets["coupon_event_count"],
        }
        summary = "，".join(f"{name} {value}" for name, value in counts.items())

        if not options["confirm"]:
            self.stdout.write(f"[dry-run] 将清理：{summary}；加 --confirm 才会写库")
            return

        result = purge(targets)
        self.stdout.write(
            self.style.SUCCESS(
                f"已清理：{summary}；归还占用库存 {result['reserved']} 件、"
                f"还原出库总量 {result['total']} 件"
            )
        )
