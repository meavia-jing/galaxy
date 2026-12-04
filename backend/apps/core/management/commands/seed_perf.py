"""Generate deterministic performance data (I10-T02).

Target scale (architecture §10): 10,000 SPU / 30,000 SKU / 100,000 historical
orders. Data is written with ``bulk_create`` so it finishes in minutes instead of
hours, and every row is prefixed (``perf-`` / ``PERF`` / ``perf_user_``) so it is
easy to identify and never mixes with demo/E2E data.

Safety: requires ``--confirm``; refuses to run against a database that already
holds ``PERF`` orders (idempotence by early return, not by delete).

Usage::

    python manage.py seed_perf --confirm
    python manage.py seed_perf --confirm --products 10000 --skus 30000 --orders 100000
"""
from __future__ import annotations

import random
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import Address
from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderItem

User = get_user_model()

PERF_PASSWORD = "PerfPass123!"
ORDER_PREFIX = "PERF"
SLUG_PREFIX = "perf-product-"
SKU_PREFIX = "PERF-"
USER_PREFIX = "perf_user_"


class Command(BaseCommand):
    help = "生成压测数据：SPU / SKU / 历史订单 / 压测用户与地址（需 --confirm）"

    def add_arguments(self, parser):
        parser.add_argument("--confirm", action="store_true", help="确认写入压测数据")
        parser.add_argument("--products", type=int, default=10_000)
        parser.add_argument("--skus", type=int, default=30_000)
        parser.add_argument("--orders", type=int, default=100_000)
        parser.add_argument("--users", type=int, default=50)
        parser.add_argument("--batch", type=int, default=1_000)
        parser.add_argument("--seed", type=int, default=20261204)

    def handle(self, *args, **options):  # pragma: no cover
        if not options["confirm"]:
            raise CommandError("请加 --confirm：本命令会写入大量压测数据")

        rnd = random.Random(options["seed"])
        batch = options["batch"]
        n_products = options["products"]
        n_skus = options["skus"]
        n_orders = options["orders"]
        n_users = options["users"]

        if n_skus < n_products:
            raise CommandError("--skus 不能小于 --products（每个商品至少一个 SKU）")

        existing = Order.objects.filter(order_no__startswith=ORDER_PREFIX).count()
        if existing:
            self.stdout.write(
                self.style.WARNING(
                    f"已存在 {existing} 条 {ORDER_PREFIX} 订单，跳过写入（幂等）；"
                    "如需重建请换库或手工清理"
                )
            )
            self._report()
            return

        t0 = timezone.now()
        self._categories(rnd)
        self._users(n_users)
        product_ids = self._products(rnd, n_products)
        sku_rows = self._skus(rnd, product_ids, n_skus)
        self._orders(rnd, n_orders, sku_rows, batch)
        self._spread_order_dates()
        elapsed = (timezone.now() - t0).total_seconds()
        self.stdout.write(self.style.SUCCESS(f"完成，用时 {elapsed:.1f}s"))
        self._report()

    # --- steps -------------------------------------------------------------
    def _categories(self, rnd):  # pragma: no cover
        objs = []
        for i in range(30):
            slug = f"perf-cat-{i:02d}"
            if Category.objects.filter(slug=slug).exists():
                continue
            objs.append(
                Category(name=f"压测分类 {i:02d}", slug=slug, sort_order=i, is_active=True)
            )
        if objs:
            Category.objects.bulk_create(objs, batch_size=100)
        self.stdout.write(f"分类：{Category.objects.filter(slug__startswith='perf-cat-').count()}")

    def _users(self, n_users):  # pragma: no cover
        category_done = 0
        for i in range(n_users):
            username = f"{USER_PREFIX}{i:03d}"
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"email": f"{username}@example.com", "is_active": True},
            )
            if created:
                user.set_password(PERF_PASSWORD)
                user.save(update_fields=["password"])
                category_done += 1
            if not Address.objects.filter(user=user).exists():
                Address.objects.create(
                    user=user,
                    recipient=f"压测用户{i:03d}",
                    phone="13800138000",
                    province="上海市",
                    city="上海市",
                    district="浦东新区",
                    detail=f"压测路 {i} 号",
                    is_default=True,
                )
        self.stdout.write(f"用户：新建 {category_done}，地址已就绪")

    def _products(self, rnd, n_products):  # pragma: no cover
        cats = list(Category.objects.filter(slug__startswith="perf-cat-").values_list("id", flat=True))
        existing = dict(
            Product.objects.filter(slug__startswith=SLUG_PREFIX).values_list("slug", "id")
        )
        pending = []
        for i in range(n_products):
            slug = f"{SLUG_PREFIX}{i:05d}"
            if slug in existing:
                continue
            pending.append(
                Product(
                    category_id=cats[i % len(cats)],
                    title=f"压测商品 {i:05d}",
                    slug=slug,
                    subtitle="I10-T02 压测数据",
                    description="用于性能与并发验证的合成数据，不含真实商品信息。",
                    status=Product.Status.ACTIVE,
                    is_featured=i < 24,
                )
            )
        for start in range(0, len(pending), 2_000):
            Product.objects.bulk_create(pending[start:start + 2_000], batch_size=2_000)
        ids = list(
            Product.objects.filter(slug__startswith=SLUG_PREFIX)
            .order_by("id")
            .values_list("id", flat=True)
        )
        self.stdout.write(f"商品：{len(ids)}")
        return ids

    def _skus(self, rnd, product_ids, n_skus):  # pragma: no cover
        existing = set(
            SKU.objects.filter(sku_code__startswith=SKU_PREFIX).values_list("sku_code", flat=True)
        )
        per_product = max(n_skus // max(len(product_ids), 1), 1)
        pending = []
        made = 0
        for pid in product_ids:
            for j in range(per_product):
                if made >= n_skus:
                    break
                code = f"{SKU_PREFIX}{pid:06d}-{j}"
                if code in existing:
                    made += 1
                    continue
                pending.append(
                    SKU(
                        product_id=pid,
                        sku_code=code,
                        attributes={"规格": f"{j + 1} 件装"},
                        price=Decimal("19.90") + Decimal(j * 10),
                        stock_total=1_000_000,
                        stock_reserved=0,
                        is_active=True,
                    )
                )
                made += 1
            if made >= n_skus:
                break
        for start in range(0, len(pending), 2_000):
            SKU.objects.bulk_create(pending[start:start + 2_000], batch_size=2_000)

        rows = list(
            SKU.objects.filter(sku_code__startswith=SKU_PREFIX)
            .order_by("id")
            .values_list("id", "product_id", "price", "attributes")
        )
        self.stdout.write(f"SKU：{len(rows)}")
        return rows

    def _orders(self, rnd, n_orders, sku_rows, batch):  # pragma: no cover
        user_ids = list(
            User.objects.filter(username__startswith=USER_PREFIX).values_list("id", flat=True)
        )
        if not user_ids:
            raise CommandError("压测用户缺失")
        snapshot = {
            "recipient": "压测用户",
            "phone": "13800138000",
            "province": "上海市",
            "city": "上海市",
            "district": "浦东新区",
            "detail": "压测路 1 号",
        }
        statuses = (
            [Order.Status.COMPLETED] * 70
            + [Order.Status.CANCELLED] * 10
            + [Order.Status.CLOSED] * 10
            + [Order.Status.PENDING_PAYMENT] * 10
        )
        now = timezone.now()
        created = 0
        for start in range(0, n_orders, batch):
            size = min(batch, n_orders - start)
            orders = []
            specs = []
            for k in range(size):
                idx = start + k
                user_id = user_ids[idx % len(user_ids)]
                picks = [
                    (sku_rows[rnd.randrange(len(sku_rows))], rnd.randint(1, 2))
                    for _ in range(rnd.randint(1, 3))
                ]
                subtotal = sum((row[2] * qty for row, qty in picks), Decimal("0.00"))
                order_no = f"{ORDER_PREFIX}{idx:010d}"
                orders.append(
                    Order(
                        order_no=order_no,
                        user_id=user_id,
                        status=statuses[idx % len(statuses)],
                        subtotal=subtotal,
                        payable_amount=subtotal,
                        address_snapshot=snapshot,
                        expires_at=now,
                    )
                )
                specs.append((order_no, picks))
            with transaction.atomic():
                Order.objects.bulk_create(orders, batch_size=size)
                id_map = dict(
                    Order.objects.filter(order_no__in=[s[0] for s in specs]).values_list(
                        "order_no", "id"
                    )
                )
                items = []
                for order_no, picks in specs:
                    order_id = id_map[order_no]
                    for (sku_id, product_id, price, attrs), qty in picks:
                        items.append(
                            OrderItem(
                                order_id=order_id,
                                sku_id=sku_id,
                                product_title=f"压测商品 {product_id:05d}",
                                sku_code=f"{SKU_PREFIX}{product_id:06d}-0",
                                attributes=attrs or {},
                                unit_price=price,
                                quantity=qty,
                                line_amount=price * qty,
                            )
                        )
                OrderItem.objects.bulk_create(items, batch_size=size * 3)
            created += size
            if created % 10_000 == 0 or created == n_orders:
                self.stdout.write(f"  订单：{created}/{n_orders}")

    def _spread_order_dates(self):  # pragma: no cover
        """把历史订单的 created_at 摊到近 180 天，模拟真实时间分布。"""
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE orders_order SET created_at = DATE_SUB(NOW(), INTERVAL (id %% 180) DAY) "
                "WHERE order_no LIKE %s",
                [f"{ORDER_PREFIX}%"],
            )

    def _report(self):  # pragma: no cover
        self.stdout.write("当前数据量：")
        self.stdout.write(f"  分类 {Category.objects.filter(slug__startswith='perf-cat-').count()}")
        self.stdout.write(f"  商品 {Product.objects.filter(slug__startswith=SLUG_PREFIX).count()}")
        self.stdout.write(f"  SKU  {SKU.objects.filter(sku_code__startswith=SKU_PREFIX).count()}")
        self.stdout.write(f"  用户 {User.objects.filter(username__startswith=USER_PREFIX).count()}")
        self.stdout.write(f"  订单 {Order.objects.filter(order_no__startswith=ORDER_PREFIX).count()}")
        self.stdout.write(
            f"  订单项 {OrderItem.objects.filter(order__order_no__startswith=ORDER_PREFIX).count()}"
        )
