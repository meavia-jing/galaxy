"""I06-T01 优惠券模板、状态与限量领取。"""
from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.coupons.models import Coupon, CouponTemplate

pytestmark = pytest.mark.django_db

TEMPLATES_URL = "/api/v1/coupon-templates/"
TIMEOUT = 60
User = get_user_model()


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


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def claim(client, template: CouponTemplate):
    return client.post(f"{TEMPLATES_URL}{template.pk}/claim/", {}, format="json")


def error_code(response) -> str:
    return response.data.get("error", {}).get("code", "")


def test_int_coupon_01_claim_success_creates_coupon_and_increments_issued():
    """[INT-COUPON-01][I06-T01] 领取成功：建券、有效期按天计算、issued_count +1。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template(valid_days=7)

    response = claim(client_for(user), template)

    assert response.status_code == 201, response.data
    assert response.data["template_name"] == template.name
    assert response.data["status"] == Coupon.Status.UNUSED
    coupon = Coupon.objects.get(user=user, template=template)
    assert response.data["coupon_no"] == coupon.coupon_no
    delta = coupon.valid_until - coupon.valid_from
    assert timedelta(days=7) - timedelta(seconds=5) <= delta <= timedelta(days=7) + timedelta(seconds=5)
    template.refresh_from_db()
    assert template.issued_count == 1


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"claim_start": timezone.now() + timedelta(days=1)}, "活动尚未开始"),
        ({"claim_end": timezone.now() - timedelta(minutes=1)}, "活动已结束"),
        ({"is_active": False}, "活动已停用"),
        ({"total_quantity": 0}, "优惠券已领完"),
    ],
    ids=["not-started", "expired", "inactive", "sold-out"],
)
def test_int_coupon_02_unclaimable_templates_rejected(overrides, reason):
    """[INT-COUPON-02][I06-T01] 未生效/过期/停用/领完的模板不能领取。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template(**overrides)

    response = claim(client_for(user), template)

    assert response.status_code == 409, response.data
    assert error_code(response) in {"COUPON_NOT_CLAIMABLE", "COUPON_SOLD_OUT"}
    assert response.data["error"]["fields"]["reason"] == reason
    assert not Coupon.objects.filter(user=user, template=template).exists()


def test_int_coupon_03_same_user_can_claim_once():
    """[INT-COUPON-03][I06-T01] 同用户同模板限领一次。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template()
    client = client_for(user)

    assert claim(client, template).status_code == 201
    second = claim(client, template)

    assert second.status_code == 409
    assert error_code(second) == "COUPON_ALREADY_CLAIMED"
    assert Coupon.objects.filter(user=user, template=template).count() == 1
    template.refresh_from_db()
    assert template.issued_count == 1


def test_int_coupon_04_template_list_marks_claimed_and_unclaimable():
    """[INT-COUPON-04][I06-T01] 模板列表带 claimed / claimable / 不可领原因。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    claimed = make_template(name="已领取")
    future = make_template(name="未开始", claim_start=timezone.now() + timedelta(days=1))
    claim(client_for(user), claimed)

    response = client_for(user).get(TEMPLATES_URL)

    assert response.status_code == 200, response.data
    rows = {row["id"]: row for row in response.data}
    assert rows[str(claimed.pk)]["claimed"] is True
    assert rows[str(claimed.pk)]["claimable"] is False
    assert rows[str(future.pk)]["claimable"] is False
    assert rows[str(future.pk)]["claim_block_reason"] == "活动尚未开始"


def test_int_coupon_05_my_coupons_only_returns_own_rows():
    """[INT-COUPON-05][I06-T01] 我的券只查本人，他人券不可见。"""
    owner = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    other = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template()
    claim(client_for(owner), template)
    template2 = make_template()
    claim(client_for(other), template2)

    response = client_for(owner).get("/api/v1/coupons/")

    assert response.status_code == 200, response.data
    assert response.data["total"] == 1
    assert response.data["items"][0]["template_name"] == template.name


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("discount_amount", Decimal("99.00")),
        ("min_spend", Decimal("1.00")),
        ("total_quantity", 99),
        ("valid_days", 1),
        ("claim_end", timezone.now() + timedelta(days=30)),
    ],
)
def test_int_coupon_06_issued_template_key_rules_are_frozen(field, value):
    """[INT-COUPON-06][I06-T01] 已发券模板的关键规则不可修改。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template()
    claim(client_for(user), template)
    template.refresh_from_db()

    setattr(template, field, value)
    with pytest.raises(ValidationError):
        template.save()

    template.refresh_from_db()
    assert getattr(template, field) != value


def test_int_coupon_07_issued_template_can_toggle_active():
    """[INT-COUPON-07][I06-T01] 停用/启用不算关键规则，允许修改。"""
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
    template = make_template()
    claim(client_for(user), template)
    template.refresh_from_db()

    template.is_active = False
    template.save()

    template.refresh_from_db()
    assert template.is_active is False
    assert template.issued_count == 1


def _run_concurrently(calls):
    barrier = threading.Barrier(len(calls))
    results: list[tuple[str, object] | None] = [None] * len(calls)

    def worker(index: int, call) -> None:
        try:
            barrier.wait(timeout=TIMEOUT)
            results[index] = ("ok", call())
        except Exception as exc:  # noqa: BLE001 - 保留异常供断言
            results[index] = ("error", exc)
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=worker, args=(index, call), daemon=True)
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=TIMEOUT)
    assert not any(thread.is_alive() for thread in threads), "线程超时，疑似死锁"
    return results


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_int_coupon_08_fifty_users_claim_at_most_ten():
    """[INT-COUPON-08][I06-T01] 总量 10、50 用户并发领取：最多领出 10 张。"""
    template = make_template(total_quantity=10)
    users = [
        User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")
        for _ in range(50)
    ]

    def claimer(user):
        def call():
            return claim(client_for(user), template).status_code

        return call

    results = _run_concurrently([claimer(user) for user in users])

    errors = [value for status, value in results if status == "error"]
    statuses = [value for status, value in results if status == "ok"]
    assert not errors, errors
    assert statuses.count(201) == 10, statuses
    assert statuses.count(409) == 40, statuses
    assert Coupon.objects.filter(template=template).count() == 10
    template.refresh_from_db()
    assert template.issued_count == 10


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_int_coupon_09_same_user_concurrent_claim_creates_one():
    """[INT-COUPON-09][I06-T01] 同一用户并发领取同一模板：只成功一次。"""
    template = make_template(total_quantity=10)
    user = User.objects.create_user(username=f"cp_{uuid.uuid4().hex[:8]}", password="Pass2026!")

    def claimer(_index: int):
        def call():
            return claim(client_for(user), template).status_code

        return call

    results = _run_concurrently([claimer(index) for index in range(10)])

    errors = [value for status, value in results if status == "error"]
    statuses = [value for status, value in results if status == "ok"]
    assert not errors, errors
    assert statuses.count(201) == 1, statuses
    assert statuses.count(409) == 9, statuses
    assert Coupon.objects.filter(user=user, template=template).count() == 1
    template.refresh_from_db()
    assert template.issued_count == 1
