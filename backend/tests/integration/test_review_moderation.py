"""I08-T02 后台审核：状态机、拒绝理由、审计与重复审核。

对应验收点：

* 审核操作留审计与拒绝理由 → ``INT-REVIEW-17/18``；
* 待审与拒绝内容不公开 → 列表与汇总见 ``test_review_public.py``（13/14/15）；
* 审核结论不被覆盖（并发）→ ``INT-REVIEW-19/20``（20 在并发文件）。

所有用例都直接调服务层 ``moderate_review()``——后台动作只是它的薄封装，
口径只有一份；``INT-REVIEW-27`` 再从 Django Admin 页面走一遍完整路径。
"""
from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.accounts.models import AuditLog
from apps.reviews.models import Review
from apps.reviews.services import ACTION_APPROVE, ACTION_REJECT, moderate_review
from common.exceptions import BusinessError

from .review_factories import make_product, make_review, make_sku

pytestmark = pytest.mark.django_db


@pytest.fixture
def sku(db):
    return make_sku(make_product())


@pytest.fixture
def operator(make_user):
    return make_user(role=get_user_model().Role.OPERATOR)


@pytest.fixture
def review(user, sku):
    return make_review(user, sku, content="希望耐用一点")


def test_approve_moves_pending_to_public(operator, review):
    """[INT-REVIEW-16][I08-T02] 通过：pending → approved，记录审核人与时间，拒绝理由为空。"""
    before = review.updated_at
    row = moderate_review(review, moderator=operator, action=ACTION_APPROVE)

    row.refresh_from_db()
    assert row.status == Review.Status.APPROVED
    assert row.reviewed_by_id == operator.pk
    assert row.reviewed_at is not None
    assert row.reject_reason == ""
    assert row.is_public is True
    # Windows 系统时钟粒度约 15.6 ms，创建与审核可能落在同一个 tick 上，
    # 所以这里只断言「不倒退」；「审核时间被写入」由 reviewed_at 断言保证。
    assert row.updated_at >= before


@pytest.mark.parametrize("reason", ["", "   ", "\n\t "])
def test_reject_requires_reason(operator, review, reason):
    """[INT-REVIEW-17][I08-T02] 拒绝必须给理由：空串/全空白 → 400，评价仍是 pending。"""
    with pytest.raises(BusinessError) as excinfo:
        moderate_review(review, moderator=operator, action=ACTION_REJECT, reason=reason)

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["error"]["code"] == "REVIEW_REJECT_REASON_REQUIRED"
    review.refresh_from_db()
    assert review.status == Review.Status.PENDING
    assert not AuditLog.objects.filter(resource_type="review").exists()


def test_reject_reason_too_long_is_rejected(operator, review):
    """[INT-REVIEW-17][I08-T02] 拒绝理由超过 200 字 → 400，不落库、不写审计。"""
    with pytest.raises(BusinessError) as excinfo:
        moderate_review(
            review, moderator=operator, action=ACTION_REJECT, reason="长" * 201
        )

    assert excinfo.value.detail["error"]["code"] == "INVALID_REVIEW_REJECT_REASON"
    review.refresh_from_db()
    assert review.status == Review.Status.PENDING


def test_reject_records_reason_and_audit(operator, review):
    """[INT-REVIEW-18][I08-T02] 拒绝：状态与理由落库，审计记 from/to 与理由，不复制正文。"""
    row = moderate_review(
        review,
        moderator=operator,
        action=ACTION_REJECT,
        reason="  含广告链接，请修改后重新提交  ",
        request_id="req-review-1",
    )

    row.refresh_from_db()
    assert row.status == Review.Status.REJECTED
    assert row.reject_reason == "含广告链接，请修改后重新提交"  # 已 trim
    assert row.is_public is False

    audit = AuditLog.objects.get(resource_type="review", resource_id=str(review.pk))
    assert audit.action == "review.reject"
    assert audit.actor_id == operator.pk
    assert audit.request_id == "req-review-1"
    assert audit.changes["status"] == {
        "from": Review.Status.PENDING,
        "to": Review.Status.REJECTED,
    }
    assert audit.changes["reject_reason"] == "含广告链接，请修改后重新提交"
    # 正文属于用户内容，不进审计表。
    assert "希望耐用一点" not in str(audit.changes)


def test_approve_audit_action_name(operator, review):
    """[INT-REVIEW-18][I08-T02] 通过动作同样写审计，动作名为 review.approve。"""
    moderate_review(review, moderator=operator, action=ACTION_APPROVE)

    audit = AuditLog.objects.get(resource_type="review", resource_id=str(review.pk))
    assert audit.action == "review.approve"
    assert audit.changes["status"]["to"] == Review.Status.APPROVED


def test_second_moderation_is_conflict_and_keeps_first(operator, review):
    """[INT-REVIEW-19][I08-T02] 已审核再审核 409，不覆盖第一条结论，审计仍只有一条。"""
    moderate_review(review, moderator=operator, action=ACTION_APPROVE)

    with pytest.raises(BusinessError) as excinfo:
        moderate_review(
            review, moderator=operator, action=ACTION_REJECT, reason="事后反悔"
        )

    assert excinfo.value.status_code == 409
    assert excinfo.value.detail["error"]["code"] == "REVIEW_ALREADY_REVIEWED"
    review.refresh_from_db()
    assert review.status == Review.Status.APPROVED
    assert review.reject_reason == ""
    assert AuditLog.objects.filter(resource_type="review").count() == 1


def test_only_operator_can_moderate(user, review):
    """[INT-REVIEW-29][I08-T02] 普通用户审核 → 403，状态不变且不写审计。"""
    with pytest.raises(BusinessError) as excinfo:
        moderate_review(review, moderator=user, action=ACTION_APPROVE)

    assert excinfo.value.status_code == 403
    assert excinfo.value.detail["error"]["code"] == "FORBIDDEN"
    review.refresh_from_db()
    assert review.status == Review.Status.PENDING
    assert not AuditLog.objects.filter(resource_type="review").exists()


def test_unknown_action_is_rejected(operator, review):
    """[INT-REVIEW-25][I08-T02] 非法审核动作 400 ``INVALID_REVIEW_ACTION``，不写审计。"""
    with pytest.raises(BusinessError) as excinfo:
        moderate_review(review, moderator=operator, action="publish")

    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["error"]["code"] == "INVALID_REVIEW_ACTION"
    assert not AuditLog.objects.filter(resource_type="review").exists()


def test_moderating_missing_review_is_not_found(operator, review):
    """[INT-REVIEW-26][I08-T02] 评价已被删除/不存在 → 404 ``REVIEW_NOT_FOUND``。"""
    review.delete()

    with pytest.raises(BusinessError) as excinfo:
        moderate_review(Review(pk=review.pk), moderator=operator, action=ACTION_APPROVE)

    assert excinfo.value.status_code == 404
    assert excinfo.value.detail["error"]["code"] == "REVIEW_NOT_FOUND"
    assert not AuditLog.objects.filter(resource_type="review").exists()


@pytest.fixture
def admin_client(db, make_user):
    """真实走 Django Admin 的登录态客户端（审核动作只在后台提供）。"""
    admin_user = make_user(
        is_staff=True,
        is_superuser=True,
        role=get_user_model().Role.ADMIN,
    )
    client = Client()
    client.force_login(admin_user)
    return client, admin_user


def test_admin_reject_page_requires_reason(admin_client, review):
    """[INT-REVIEW-27][I08-T02] 后台拒绝：先出确认页，缺理由不生效，填理由后拒绝并留审计。"""
    client, admin_user = admin_client
    changelist = reverse("admin:reviews_review_changelist")
    payload = {
        "action": "reject_reviews",
        "_selected_action": [str(review.pk)],
    }

    page = client.post(changelist, payload)
    assert page.status_code == 200
    assert "拒绝理由" in page.content.decode()

    # 表单没填理由：页面回显错误，状态仍是待审。
    invalid = client.post(changelist, {**payload, "apply": "1", "reason": ""})
    assert invalid.status_code == 200
    review.refresh_from_db()
    assert review.status == Review.Status.PENDING

    applied = client.post(
        changelist, {**payload, "apply": "1", "reason": "与实际体验不符"}
    )
    assert applied.status_code == 302
    review.refresh_from_db()
    assert review.status == Review.Status.REJECTED
    assert review.reject_reason == "与实际体验不符"
    assert review.reviewed_by_id == admin_user.pk
    audit = AuditLog.objects.get(resource_type="review", resource_id=str(review.pk))
    assert audit.action == "review.reject"


def test_admin_approve_action_skips_already_reviewed(admin_client, user, sku, review):
    """[INT-REVIEW-28][I08-T02] 后台批量通过：待审转通过；已审核的那条跳过，不覆盖结论。"""
    client, _admin_user = admin_client
    already = make_review(user, sku, rating=4, status=Review.Status.APPROVED)

    response = client.post(
        reverse("admin:reviews_review_changelist"),
        {
            "action": "approve_reviews",
            "_selected_action": [str(review.pk), str(already.pk)],
        },
    )

    assert response.status_code == 302
    review.refresh_from_db()
    already.refresh_from_db()
    assert review.status == Review.Status.APPROVED
    assert review.reviewed_at is not None
    # 已审核的那条保持原状，也没有补写第二条审计。
    assert already.reviewed_at is None
    assert AuditLog.objects.filter(resource_type="review").count() == 1
    assert AuditLog.objects.get(resource_type="review").resource_id == str(review.pk)
