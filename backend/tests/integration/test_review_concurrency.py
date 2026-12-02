"""I08-T01 同订单项并发提交：只允许一条评价落库。

必须是 ``transaction=True``（独立事务、每线程各自连接）并配合 ``Barrier`` 同时起跑，
否则测到的是顺序执行。这里直接调服务层，撞唯一键的路径与真实 HTTP 完全一致。
"""
from __future__ import annotations

import threading
from decimal import Decimal

import pytest
from django.db import connections

from apps.catalog.models import Category, Product, SKU
from apps.orders.models import Order, OrderItem
from apps.reviews.models import Review
from apps.reviews.services import submit_review
from common.exceptions import BusinessError

pytestmark = [pytest.mark.concurrency, pytest.mark.django_db(transaction=True)]

THREADS = 12


@pytest.fixture
def sku(db):
    category = Category.objects.create(name="并发评价分类", slug="test-cat-review-conc")
    product = Product.objects.create(
        category=category,
        title="并发评价商品",
        slug="test-product-review-conc",
        status=Product.Status.ACTIVE,
    )
    return SKU.objects.create(
        product=product, sku_code="REVIEW-CONC-1", price=Decimal("10.00"), stock_total=5
    )


@pytest.fixture
def completed_item(user, sku):
    order = Order.objects.create(
        user=user,
        status=Order.Status.COMPLETED,
        subtotal=Decimal("10.00"),
        payable_amount=Decimal("10.00"),
    )
    item = OrderItem.objects.create(
        order=order,
        sku=sku,
        product_title=sku.product.title,
        sku_code=sku.sku_code,
        unit_price=sku.price,
        quantity=1,
        line_amount=Decimal("10.00"),
    )
    return order, item


def test_concurrent_submissions_create_exactly_one_review(user, completed_item):
    """[INT-REVIEW-12][I08-T01] 12 路并发提交同订单项：1 条成功、11 条 409、库里 1 条。"""
    order, item = completed_item
    user_id = user.pk
    barrier = threading.Barrier(THREADS)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        from django.contrib.auth import get_user_model

        actor = get_user_model().objects.get(pk=user_id)
        barrier.wait()
        try:
            review = submit_review(
                actor, order.order_no, item.pk, rating=5, content=f"并发-{index}"
            )
            outcome = ("ok", str(review.pk))
        except BusinessError as exc:
            outcome = ("err", exc.detail["error"]["code"])
        except Exception as exc:  # noqa: BLE001 - 明确失败而不是线程静默退出
            outcome = ("boom", repr(exc))
        finally:
            connections.close_all()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert not any(thread.is_alive() for thread in threads), "并发提交出现死锁或挂起"
    assert [row for row in results if row[0] == "boom"] == []
    assert len([row for row in results if row[0] == "ok"]) == 1
    errors = [row[1] for row in results if row[0] == "err"]
    assert errors == ["REVIEW_ALREADY_EXISTS"] * (THREADS - 1)
    assert Review.objects.filter(order_item=item).count() == 1


def test_concurrent_moderation_keeps_single_conclusion(user, completed_item):
    """[INT-REVIEW-20][I08-T02] 8 路并发审核同一条：只成 1 条，其余 409，审计 1 条。"""
    from apps.accounts.models import AuditLog
    from apps.reviews.services import ACTION_APPROVE, moderate_review

    order, item = completed_item
    review = Review.objects.create(
        order_item=item,
        order=order,
        user=user,
        product=item.sku.product,
        product_title=item.product_title,
        sku_code=item.sku_code,
        rating=5,
        content="并发审核",
    )
    review_id = review.pk
    from django.contrib.auth import get_user_model

    User = get_user_model()
    operator = User.objects.create_user(
        username=f"review_mod_{user.pk}", password="TestPass2026", role=User.Role.OPERATOR
    )
    moderator_id = operator.pk
    barrier = threading.Barrier(THREADS)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def worker(_index: int) -> None:
        actor = get_user_model().objects.get(pk=moderator_id)
        barrier.wait()
        try:
            moderate_review(Review(pk=review_id), moderator=actor, action=ACTION_APPROVE)
            outcome = ("ok", "approved")
        except BusinessError as exc:
            outcome = ("err", exc.detail["error"]["code"])
        except Exception as exc:  # noqa: BLE001
            outcome = ("boom", repr(exc))
        finally:
            connections.close_all()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert not any(thread.is_alive() for thread in threads), "并发审核出现死锁或挂起"
    assert [row for row in results if row[0] == "boom"] == []
    assert len([row for row in results if row[0] == "ok"]) == 1
    errors = [row[1] for row in results if row[0] == "err"]
    assert errors == ["REVIEW_ALREADY_REVIEWED"] * (THREADS - 1)

    stored = Review.objects.get(pk=review_id)
    assert stored.status == Review.Status.APPROVED
    assert stored.reviewed_at is not None
    assert AuditLog.objects.filter(resource_type="review", resource_id=str(review_id)).count() == 1
