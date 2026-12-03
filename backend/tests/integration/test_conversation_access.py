"""I09-T01 会话可见性、管理员审计与客服队列。

* 成员可读、非成员 404 → ``INT-CHAT-10``；
* 管理员只读并写审计 → ``INT-CHAT-11``；
* 客服队列：waiting 公共池、active 只自己、非客服 403 → ``INT-CHAT-12``。
"""
from __future__ import annotations

import pytest
from django.utils import timezone

from apps.accounts.models import AuditLog
from apps.support.models import Conversation
from tests.integration.support_factories import make_order

pytestmark = pytest.mark.django_db

QUEUE_URL = "/api/v1/support/conversations/"


def detail_url(pk: int) -> str:
    return f"/api/v1/conversations/{pk}/"


def make_conversation(user, *, status=Conversation.Status.WAITING, agent=None):
    return Conversation.objects.create(
        user=user,
        order=make_order(user),
        status=status,
        assigned_agent=agent,
        claimed_at=None if agent is None else timezone.now(),
    )


def test_owner_and_assigned_agent_can_read(auth_client, user, make_user):
    """[INT-CHAT-10][I09-T01] 发起人与已领取客服可读详情，身份标记正确。"""
    agent = make_user(role="agent")
    conversation = make_conversation(
        user, status=Conversation.Status.ACTIVE, agent=agent
    )

    owner_view = auth_client.get(detail_url(conversation.pk))
    assert owner_view.status_code == 200
    assert owner_view.data["viewer_role"] == "user"
    assert owner_view.data["assigned_agent"] == agent.display_name

    auth_client.force_authenticate(user=agent)
    agent_view = auth_client.get(detail_url(conversation.pk))
    assert agent_view.status_code == 200
    assert agent_view.data["viewer_role"] == "agent"


def test_non_members_get_not_found(auth_client, user, make_user):
    """[INT-CHAT-10][I09-T01] 未领取客服、其他用户与不存在的会话同为 404。"""
    conversation = make_conversation(user)
    auth_client.force_authenticate(user=make_user(role="agent"))
    assert auth_client.get(detail_url(conversation.pk)).status_code == 404

    auth_client.force_authenticate(user=make_user())
    assert auth_client.get(detail_url(conversation.pk)).status_code == 404

    assert auth_client.get(detail_url(999999)).status_code == 404


def test_read_requires_login(api_client, user):
    """[INT-CHAT-10][I09-T01] 未登录读会话详情返回 401。"""
    conversation = make_conversation(user)

    response = api_client.get(detail_url(conversation.pk))

    assert response.status_code == 401


def test_admin_read_is_audited_without_message_body(auth_client, user, make_user):
    """[INT-CHAT-11][I09-T01] 管理员读取 200 并写 AuditLog；审计不复制消息正文。"""
    admin = make_user(role="admin")
    conversation = make_conversation(user)
    auth_client.force_authenticate(user=admin)

    response = auth_client.get(detail_url(conversation.pk))

    assert response.status_code == 200
    assert response.data["viewer_role"] == "admin"
    audit = AuditLog.objects.get(
        action="conversation.admin_view", resource_id=str(conversation.pk)
    )
    assert audit.actor_id == admin.pk
    assert audit.resource_type == "conversation"
    assert audit.changes["order_no"] == conversation.order.order_no
    assert "body" not in audit.changes

    # 再次读取再记一条：只读访问本身也留痕。
    auth_client.get(detail_url(conversation.pk))
    assert (
        AuditLog.objects.filter(action="conversation.admin_view").count() == 2
    )


def test_admin_cannot_list_agent_queue(auth_client, make_user):
    """[INT-CHAT-11][I09-T01] 管理员不是客服，工作台队列 403（只读走详情）。"""
    auth_client.force_authenticate(user=make_user(role="admin"))

    response = auth_client.get(QUEUE_URL)

    assert response.status_code == 403
    assert response.data["error"]["code"] == "FORBIDDEN"


def test_queue_waiting_pool_and_own_active(auth_client, user, make_user):
    """[INT-CHAT-12][I09-T01] waiting 全员可见；active 只返回自己领取的。"""
    agent_a = make_user(role="agent")
    agent_b = make_user(role="agent")
    waiting = make_conversation(make_user())
    mine = make_conversation(
        make_user(), status=Conversation.Status.ACTIVE, agent=agent_a
    )
    others = make_conversation(
        make_user(), status=Conversation.Status.ACTIVE, agent=agent_b
    )

    auth_client.force_authenticate(user=agent_a)
    waiting_page = auth_client.get(QUEUE_URL)
    assert waiting_page.status_code == 200
    assert [row["id"] for row in waiting_page.data["items"]] == [str(waiting.pk)]

    active_page = auth_client.get(QUEUE_URL, {"status": "active"})
    assert active_page.status_code == 200
    assert [row["id"] for row in active_page.data["items"]] == [str(mine.pk)]
    assert str(others.pk) not in [row["id"] for row in active_page.data["items"]]


def test_queue_rejects_non_agent_and_bad_status(auth_client, make_user):
    """[INT-CHAT-12][I09-T01] 普通用户 403；非法 status 400 INVALID_CONVERSATION_STATUS。"""
    auth_client.force_authenticate(user=make_user())
    assert auth_client.get(QUEUE_URL).status_code == 403

    auth_client.force_authenticate(user=make_user(role="agent"))
    response = auth_client.get(QUEUE_URL, {"status": "archived"})
    assert response.status_code == 400
    assert response.data["error"]["code"] == "INVALID_CONVERSATION_STATUS"
