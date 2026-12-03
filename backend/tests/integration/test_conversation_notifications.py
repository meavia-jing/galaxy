"""I09-T03 客服回复通知：复用 I07 事件表 + Outbox，不新建通知链路。

* 客服回复入队一次、投递一条通知（分类/标题/跳转正确）→ ``INT-CHAT-28``；
* 用户自己的消息永不产生通知 → ``INT-CHAT-29``；
* 重放 20 次仍 1 条，删掉 Outbox 重跑仍 1 条 → ``INT-CHAT-30``；
* 切点之前的客服消息不补发 → ``INT-CHAT-31``；
* 通知正文不含消息全文（只有订单号与「有一条新回复」）→ ``INT-CHAT-32``。
"""
from __future__ import annotations

import pytest
from django.utils import timezone

from apps.notifications.models import Notification, NotificationCutoff, NotificationOutbox
from apps.notifications.services import consume
from apps.support.models import Conversation
from tests.integration.support_factories import make_conversation

pytestmark = pytest.mark.django_db


def send(client, pk: int, client_message_id: str, body: str):
    return client.post(
        f"/api/v1/conversations/{pk}/messages/",
        {"client_message_id": client_message_id, "body": body},
        format="json",
    )


def test_agent_reply_creates_single_notification(auth_client, user, make_user):
    """[INT-CHAT-28][I09-T03] 客服回复入队 1 条、投递 1 条通知，字段与跳转正确。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    auth_client.force_authenticate(user=agent)
    reply = send(auth_client, conversation.pk, "n-1", "您的商品已经安排出库")
    assert reply.status_code == 201

    stats = consume(now=timezone.now())
    assert stats["enqueued"] == 1
    assert stats["done"] == 1

    outbox = NotificationOutbox.objects.get()
    assert outbox.source_type == NotificationOutbox.Source.CONVERSATION
    assert outbox.source_id == int(reply.data["id"])
    assert outbox.event_key == f"conversation:{conversation.pk}:message:{reply.data['id']}"
    assert outbox.user_id == user.pk
    assert outbox.status == NotificationOutbox.Status.DONE

    notification = Notification.objects.get()
    assert notification.user_id == user.pk
    assert notification.category == Notification.Category.SUPPORT
    assert notification.title == "客服回复"
    assert notification.link == f"/conversations/{conversation.pk}"
    assert notification.order_no == conversation.order.order_no
    assert notification.read_at is None

    # 通知在接口里立即可见，且未读数计入。
    auth_client.force_authenticate(user=user)
    listing = auth_client.get("/api/v1/notifications/")
    assert listing.status_code == 200
    assert listing.data["total"] == 1
    unread = auth_client.get("/api/v1/notifications/unread-count/")
    assert unread.data["unread_count"] == 1


def test_user_messages_never_notify(auth_client, user, make_user):
    """[INT-CHAT-29][I09-T03] 用户自己发的消息不入队、不生成通知。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    for index in range(3):
        assert send(auth_client, conversation.pk, f"u-{index}", f"用户第 {index} 条").status_code == 201

    stats = consume(now=timezone.now())

    assert stats["enqueued"] == 0
    assert not NotificationOutbox.objects.exists()
    assert not Notification.objects.exists()


def test_replay_is_idempotent(auth_client, user, make_user):
    """[INT-CHAT-30][I09-T03] 连续消费 20 次、删掉 Outbox 重跑，通知恒为 1 条。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    auth_client.force_authenticate(user=agent)
    assert send(auth_client, conversation.pk, "r-1", "只通知一次").status_code == 201

    now = timezone.now()
    for _ in range(20):
        consume(now=now)
    assert Notification.objects.count() == 1

    NotificationOutbox.objects.all().delete()
    consume(now=now)
    assert Notification.objects.count() == 1
    assert NotificationOutbox.objects.get().status == NotificationOutbox.Status.DONE


def test_cutoff_skips_older_messages(auth_client, user, make_user):
    """[INT-CHAT-31][I09-T03] 切点之内的客服消息不补发通知，切点之后的照常。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    auth_client.force_authenticate(user=agent)
    old = send(auth_client, conversation.pk, "c-1", "历史回复")
    assert old.status_code == 201

    cutoff = NotificationCutoff.objects.first()
    NotificationCutoff.objects.filter(pk=cutoff.pk).update(
        message_max_id=int(old.data["id"])
    )

    consume(now=timezone.now())
    assert not Notification.objects.exists()

    fresh = send(auth_client, conversation.pk, "c-2", "新回复")
    assert fresh.status_code == 201
    consume(now=timezone.now())

    assert Notification.objects.count() == 1
    assert NotificationOutbox.objects.get().source_id == int(fresh.data["id"])


def test_notification_body_has_no_message_text(auth_client, user, make_user):
    """[INT-CHAT-32][I09-T03] 通知正文只含订单号与提示语，不复制聊天内容。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)
    secret = "身份证号 1234567890 请帮我改地址"
    auth_client.force_authenticate(user=agent)
    assert send(auth_client, conversation.pk, "x-1", secret).status_code == 201

    consume(now=timezone.now())

    notification = Notification.objects.get()
    assert secret not in notification.body
    assert secret not in notification.title
    assert conversation.order.order_no in notification.body
    assert len(notification.body) <= 300
