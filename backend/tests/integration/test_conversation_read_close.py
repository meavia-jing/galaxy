"""I09-T03 已读游标与会话关闭。

* 游标前进后未读数下降、重复标记幂等 → ``INT-CHAT-23``；
* 游标不能后退、不能跨会话引用 → ``INT-CHAT-24``；
* 权限：非成员 404、未登录 401、管理员 403、客服有自己的游标 → ``INT-CHAT-25``；
* 关闭：成员均可、重复关闭 200 `changed=false`、不刷新 `closed_at`、关闭后拒绝新消息
  → ``INT-CHAT-26``；
* 关闭的权限边界（管理员 403、非成员 404）→ ``INT-CHAT-27``。
"""
from __future__ import annotations

import pytest

from apps.support.models import Conversation, ConversationRead, Message
from tests.integration.support_factories import make_conversation

pytestmark = pytest.mark.django_db


def read_url(pk: int) -> str:
    return f"/api/v1/conversations/{pk}/read/"


def close_url(pk: int) -> str:
    return f"/api/v1/conversations/{pk}/close/"


def send(client, pk: int, client_message_id: str, body: str):
    return client.post(
        f"/api/v1/conversations/{pk}/messages/",
        {"client_message_id": client_message_id, "body": body},
        format="json",
    )


def test_read_cursor_advances_and_reduces_unread(auth_client, user, make_user):
    """[INT-CHAT-23][I09-T03] 标记到最新消息后本人未读归零；重复标记 200 changed=false。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    auth_client.force_authenticate(user=agent)
    first = send(auth_client, conversation.pk, "a-1", "第一条客服回复")
    second = send(auth_client, conversation.pk, "a-2", "第二条客服回复")
    assert first.status_code == 201 and second.status_code == 201

    auth_client.force_authenticate(user=user)
    before = auth_client.get("/api/v1/conversations/")
    assert before.data["items"][0]["unread_count"] == 2

    marked = auth_client.post(
        read_url(conversation.pk), {"message_id": int(first.data["id"])}, format="json"
    )
    assert marked.status_code == 200, marked.content
    assert marked.data["changed"] is True
    assert marked.data["last_read_message_id"] == int(first.data["id"])
    assert marked.data["unread_count"] == 1

    again = auth_client.post(
        read_url(conversation.pk), {"message_id": int(first.data["id"])}, format="json"
    )
    assert again.status_code == 200
    assert again.data["changed"] is False
    assert again.data["unread_count"] == 1

    final = auth_client.post(
        read_url(conversation.pk), {"message_id": int(second.data["id"])}, format="json"
    )
    assert final.data["unread_count"] == 0
    assert ConversationRead.objects.get(conversation=conversation, user=user).last_read_message_id == int(
        second.data["id"]
    )


def test_read_cursor_cannot_go_back_or_cross_conversations(auth_client, user):
    """[INT-CHAT-24][I09-T03] 后退 409 CURSOR_NOT_ADVANCING；别的会话的消息 400 INVALID_READ_CURSOR。"""
    conversation = make_conversation(user)
    other = make_conversation(user)
    first = send(auth_client, conversation.pk, "o-1", "第一条")
    second = send(auth_client, conversation.pk, "o-2", "第二条")
    foreign = send(auth_client, other.pk, "o-3", "别的会话")
    assert first.status_code == second.status_code == foreign.status_code == 201

    advanced = auth_client.post(
        read_url(conversation.pk), {"message_id": int(second.data["id"])}, format="json"
    )
    assert advanced.status_code == 200

    backward = auth_client.post(
        read_url(conversation.pk), {"message_id": int(first.data["id"])}, format="json"
    )
    assert backward.status_code == 409
    assert backward.data["error"]["code"] == "CURSOR_NOT_ADVANCING"

    crossed = auth_client.post(
        read_url(conversation.pk), {"message_id": int(foreign.data["id"])}, format="json"
    )
    assert crossed.status_code == 400
    assert crossed.data["error"]["code"] == "INVALID_READ_CURSOR"

    for bad in ({}, {"message_id": 0}, {"message_id": "abc"}, {"message_id": 999999}):
        response = auth_client.post(read_url(conversation.pk), bad, format="json")
        assert response.status_code == 400, bad
        assert response.data["error"]["code"] == "INVALID_READ_CURSOR"


def test_read_cursor_permissions(api_client, auth_client, user, make_user):
    """[INT-CHAT-25][I09-T03] 未登录 401、非成员 404、管理员 403；客服游标独立。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    message = send(auth_client, conversation.pk, "p-1", "内容")
    assert message.status_code == 201

    assert api_client.post(
        read_url(conversation.pk), {"message_id": int(message.data["id"])}, format="json"
    ).status_code == 401

    auth_client.force_authenticate(user=make_user())
    assert auth_client.post(
        read_url(conversation.pk), {"message_id": int(message.data["id"])}, format="json"
    ).status_code == 404

    auth_client.force_authenticate(user=make_user(role="admin"))
    admin = auth_client.post(
        read_url(conversation.pk), {"message_id": int(message.data["id"])}, format="json"
    )
    assert admin.status_code == 403
    assert admin.data["error"]["code"] == "FORBIDDEN"
    assert not ConversationRead.objects.exists()

    # 客服读到同一条不会动用户的游标：两人各一条。
    auth_client.force_authenticate(user=agent)
    agent_read = auth_client.post(
        read_url(conversation.pk), {"message_id": int(message.data["id"])}, format="json"
    )
    assert agent_read.status_code == 200
    assert ConversationRead.objects.filter(conversation=conversation).count() == 1
    assert ConversationRead.objects.get(
        conversation=conversation, user=agent
    ).last_read_message_id == int(message.data["id"])


def test_close_by_members_is_idempotent(auth_client, user, make_user):
    """[INT-CHAT-26][I09-T03] 发起人关闭后拒绝新消息；重复关闭 200 changed=false 且不改时间。"""
    conversation = make_conversation(user)

    closed = auth_client.post(close_url(conversation.pk))
    assert closed.status_code == 200, closed.content
    assert closed.data["changed"] is True
    assert closed.data["status"] == Conversation.Status.CLOSED
    closed_at = closed.data["closed_at"]
    assert closed_at is not None

    again = auth_client.post(close_url(conversation.pk))
    assert again.status_code == 200
    assert again.data["changed"] is False
    assert again.data["closed_at"] == closed_at

    row = Conversation.objects.get(pk=conversation.pk)
    assert row.closed_by_id == user.pk

    rejected = send(auth_client, conversation.pk, "after-close", "还想继续问")
    assert rejected.status_code == 409
    assert rejected.data["error"]["code"] == "CONVERSATION_CLOSED"
    assert not Message.objects.filter(conversation=conversation).exists()

    # 关闭后可以对同一订单新建会话（终态不阻止新会话）。
    reopened = auth_client.post(
        "/api/v1/conversations/",
        {"order_no": conversation.order.order_no},
        format="json",
    )
    assert reopened.status_code == 201
    assert reopened.data["id"] != str(conversation.pk)


def test_agent_can_close_and_permissions(auth_client, user, make_user):
    """[INT-CHAT-27][I09-T03] 已领取客服可关闭；管理员 403；其他客服/用户 404。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)

    auth_client.force_authenticate(user=make_user(role="admin"))
    assert auth_client.post(close_url(conversation.pk)).status_code == 403

    auth_client.force_authenticate(user=make_user(role="agent"))
    assert auth_client.post(close_url(conversation.pk)).status_code == 404

    auth_client.force_authenticate(user=make_user())
    assert auth_client.post(close_url(conversation.pk)).status_code == 404

    auth_client.force_authenticate(user=agent)
    closed = auth_client.post(close_url(conversation.pk))
    assert closed.status_code == 200
    assert closed.data["changed"] is True
    assert closed.data["viewer_role"] == "agent"
    assert Conversation.objects.get(pk=conversation.pk).closed_by_id == agent.pk
