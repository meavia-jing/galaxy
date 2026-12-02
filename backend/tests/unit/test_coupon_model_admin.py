"""I06 优惠券模型与后台只读规则（不落库，纯对象断言）。"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.admin.sites import AdminSite
from django.utils import timezone

from apps.coupons.admin import CouponAdmin, CouponTemplateAdmin
from apps.coupons.models import Coupon, CouponTemplate


def template(**overrides) -> CouponTemplate:
    values = {
        "name": "满 50 减 10",
        "discount_amount": Decimal("10.00"),
        "min_spend": Decimal("50.00"),
        "total_quantity": 10,
        "valid_days": 7,
    }
    values.update(overrides)
    return CouponTemplate(**values)


def test_template_str_and_remaining():
    """[UNIT-COUPON-01][I06-T01] 剩余量不为负，名称可直接展示。"""
    row = template(total_quantity=10, issued_count=3)
    assert str(row) == "满 50 减 10"
    assert row.remaining == 7
    row.issued_count = 99  # 脏数据也不显示负数
    assert row.remaining == 0


def test_claim_block_reason_covers_every_state():
    """[UNIT-COUPON-02][I06-T01] 停用/未开始/已结束/领完各有明确原因。"""
    now = timezone.now()
    assert template(is_active=False).claim_block_reason(now) == "活动已停用"
    assert template(claim_start=now + timedelta(hours=1)).claim_block_reason(now) == "活动尚未开始"
    assert template(claim_end=now - timedelta(minutes=1)).claim_block_reason(now) == "活动已结束"
    assert template(total_quantity=2, issued_count=2).claim_block_reason(now) == "优惠券已领完"
    assert template().claim_block_reason(now) == ""


def test_issued_template_key_fields_are_readonly_in_admin():
    """[UNIT-COUPON-03][I06-T01] 已发券模板在后台只有查看权，关键规则不可编辑。"""
    admin = CouponTemplateAdmin(CouponTemplate, AdminSite())

    issued = admin.get_readonly_fields(None, template(issued_count=1))
    for field in CouponTemplate.KEY_RULE_FIELDS:
        assert field in issued
    assert "is_active" not in issued  # 停用活动仍然允许

    fresh = admin.get_readonly_fields(None, template(issued_count=0))
    for field in CouponTemplate.KEY_RULE_FIELDS:
        assert field not in fresh
    # 新增（obj=None）时也不加冻结字段。
    assert "discount_amount" not in admin.get_readonly_fields(None, None)


def test_coupon_admin_cannot_add_manually():
    """[UNIT-COUPON-04][I06-T01] 券只能由领取流程产生，后台禁止手工新增。"""
    assert CouponAdmin(Coupon, AdminSite()).has_add_permission(None) is False


def test_coupon_display_status_uses_server_time():
    """[UNIT-COUPON-05][I06-T03] 未使用/锁定券到期显示已过期；已用券保持已用。"""
    now = timezone.now()
    expired = Coupon(
        coupon_no="CPN1",
        status=Coupon.Status.UNUSED,
        valid_from=now - timedelta(days=2),
        valid_until=now - timedelta(days=1),
    )
    assert expired.is_expired(now) is True
    assert expired.display_status == Coupon.Status.EXPIRED
    assert expired.display_status_text == "已过期"
    assert str(expired) == "CPN1"

    used = Coupon(
        coupon_no="CPN2",
        status=Coupon.Status.USED,
        valid_from=now - timedelta(days=2),
        valid_until=now - timedelta(days=1),
    )
    assert used.display_status == Coupon.Status.USED
    assert used.display_status_text == "已使用"

    locked = Coupon(
        coupon_no="CPN3",
        status=Coupon.Status.LOCKED,
        valid_from=now,
        valid_until=now + timedelta(days=1),
    )
    assert locked.display_status == Coupon.Status.LOCKED
