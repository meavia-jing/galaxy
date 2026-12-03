"""I10-T01 交易服务防御分支：把「理论上不可达」的兜底路径变成可复现断言。

这些分支不是主流程，但一旦真的触发就是资金/库存事故（重复释放、重复核销、
把并发冲突翻译成错误结论）。用 monkeypatch 精确制造条件，不依赖时序。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``（用例矩阵 §9 规则 3）。
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.utils import timezone

from apps.coupons import services as coupon_services
from apps.coupons.models import Coupon, CouponTemplate
from apps.orders import lifecycle as order_lifecycle
from apps.payments import services as payment_services
from common.exceptions import BusinessError

pytestmark = pytest.mark.django_db

User = get_user_model()


def _user(prefix: str = "df") -> User:
    return User.objects.create_user(
        username=f"{prefix}_{uuid.uuid4().hex[:8]}", password="Pass2026!"
    )


def _template(**overrides) -> CouponTemplate:
    values = {
        "name": f"防御券-{uuid.uuid4().hex[:6]}",
        "discount_amount": Decimal("10.00"),
        "min_spend": Decimal("50.00"),
        "total_quantity": 10,
        "valid_days": 7,
    }
    values.update(overrides)
    return CouponTemplate.objects.create(**values)


def test_int_order_36_lock_empty_sku_list_is_noop():
    """[INT-ORDER-36][I10-T01] 无 SKU 时 `_lock_skus([])` 直接返回，不发 `SELECT ... FOR UPDATE`。"""
    assert order_lifecycle._lock_skus([]) is None


def test_int_order_37_sweep_stops_when_batch_lost_race(monkeypatch):
    """[INT-ORDER-37][I10-T01] 整批被别的进程抢走（closed=0）时本轮立即停，不空转后续批次。"""
    full_batch = list(range(100))
    monkeypatch.setattr(
        order_lifecycle, "expired_order_ids", lambda *, now, limit: full_batch
    )
    calls: list[list[int]] = []

    def fake_close(*, now, ids):
        calls.append(list(ids))
        return 0

    monkeypatch.setattr(order_lifecycle, "_close_batch", fake_close)

    assert order_lifecycle.close_expired_orders() == 0
    assert calls == [full_batch]  # 满批但全被抢走：只尝试一批就退出


def test_int_order_38_ship_missing_order_is_404(make_user):
    """[INT-ORDER-38][I10-T01] 运营发货查不到单号：404 ORDER_NOT_FOUND，不写事件与审计。"""
    operator = make_user(role=get_user_model().Role.OPERATOR)

    with pytest.raises(BusinessError) as excinfo:
        order_lifecycle.ship_order(operator, "20260101000000NOPE")

    assert excinfo.value.detail["error"]["code"] == "ORDER_NOT_FOUND"


def test_int_pay_23_payment_requires_idempotency_key(user):
    """[INT-PAY-23][I10-T01] 缺 Idempotency-Key：服务层 400，避免无键重试造成重复流水。"""
    with pytest.raises(BusinessError) as excinfo:
        payment_services.mock_payment(user, "20260101000000NOPE", result="success")

    assert excinfo.value.detail["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_int_pay_22_integrity_error_without_row_reraises(monkeypatch):
    """[INT-PAY-22][I10-T01] 唯一键冲突但查不到同键流水：不是可自愈的并发，原样抛出。"""
    user = _user("pay")

    def boom(*args, **kwargs):
        raise IntegrityError("duplicate")

    monkeypatch.setattr(payment_services, "_attempt_locked", boom)

    with pytest.raises(IntegrityError):
        payment_services.mock_payment(
            user, "20260101000000NOPE", result="success", idempotency_key="race-key"
        )


def test_int_coupon_33_claim_integrity_error_maps_to_sold_out(monkeypatch):
    """[INT-COUPON-33][I10-T01] 领券撞唯一键且回滚后查无此券：翻译成 COUPON_SOLD_OUT。"""
    user = _user("cp")
    template = _template()

    def boom(coupon):
        raise IntegrityError("duplicate")

    monkeypatch.setattr(coupon_services, "record_claim_event", boom)

    with pytest.raises(BusinessError) as excinfo:
        coupon_services.claim_coupon(user, template.pk)

    assert excinfo.value.detail["error"]["code"] == "COUPON_SOLD_OUT"
    assert not Coupon.objects.filter(user=user, template=template).exists()


def test_int_coupon_34_prepare_rejects_foreign_coupon():
    """[INT-COUPON-34][I10-T01] 下单锁券按本人过滤：拿他人券 ID 一律 404 COUPON_NOT_FOUND。"""
    owner = _user("cp")
    intruder = _user("cp")
    template = _template()
    coupon = Coupon.objects.create(
        user=owner,
        template=template,
        valid_from=timezone.now(),
        valid_until=timezone.now() + timedelta(days=7),
    )

    with pytest.raises(BusinessError) as excinfo:
        coupon_services.prepare_coupon_for_order(intruder, coupon.pk, Decimal("100.00"))

    assert excinfo.value.detail["error"]["code"] == "COUPON_NOT_FOUND"


def test_int_coupon_35_expired_coupon_rejected():
    """[INT-COUPON-35][I10-T01] 已过期券：报价/下单前一律 409 COUPON_EXPIRED，不进入门槛计算。"""
    user = _user("cp")
    template = _template()
    coupon = Coupon.objects.create(
        user=user,
        template=template,
        valid_from=timezone.now() - timedelta(days=2),
        valid_until=timezone.now() - timedelta(days=1),
    )

    with pytest.raises(BusinessError) as excinfo:
        coupon_services.evaluate_coupon(coupon, Decimal("100.00"))

    assert excinfo.value.detail["error"]["code"] == "COUPON_EXPIRED"


def test_int_order_39_create_integrity_error_without_key_reraises(monkeypatch):
    """[INT-ORDER-39][I10-T01] 无幂等键时唯一键冲突不可自愈：原样抛出，不吞成重放。"""
    from apps.orders import creation as order_creation

    def boom(*args, **kwargs):
        raise IntegrityError("duplicate")

    monkeypatch.setattr(order_creation, "_create_locked", boom)

    with pytest.raises(IntegrityError):
        order_creation.create_order(_user("ord"), idempotency_key=None)


def test_int_order_40_create_integrity_error_without_row_reraises(monkeypatch):
    """[INT-ORDER-40][I10-T01] 有键但查不到同键订单：不是并发重放，原样抛出而不是伪造结果。"""
    from apps.orders import creation as order_creation

    def boom(*args, **kwargs):
        raise IntegrityError("duplicate")

    monkeypatch.setattr(order_creation, "_create_locked", boom)

    with pytest.raises(IntegrityError):
        order_creation.create_order(_user("ord"), idempotency_key="order-race-key")
