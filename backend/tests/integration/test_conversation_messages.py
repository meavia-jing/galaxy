"""I09-T02 消息持久化、发送去重与增量拉取。

验收点对应关系：

* 同 ``client_message_id`` 重发只入库一次 → ``INT-CHAT-14/16``；
* 不同正文复用同 ID 返回 409 → ``INT-CHAT-15``；
* 正文为空/超长、缺少消息 ID 拒绝 → ``INT-CHAT-17/18``；
* 非成员不能收发 → ``INT-CHAT-19``；
* ``after_id`` 增量拉取不重复、不丢 → ``INT-CHAT-20``；
* 发送者不可伪造、管理员只读、未领取客服不可写 → ``INT-CHAT-21``；
* 关闭会话拒绝新消息 → ``INT-CHAT-22``。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``。
"""
from __future__ import annotations

import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connections

from apps.support.models import Conversation, Message
from tests.integration.support_factories import make_conversation

pytestmark = pytest.mark.django_db


def messages_url(pk: int) -> str:
    return f"/api/v1/conversations/{pk}/messages/"


def send(client, pk: int, client_message_id: str, body: str):
    return client.post(
        messages_url(pk),
        {"client_message_id": client_message_id, "body": body},
        format="json",
    )


def test_owner_sends_message_in_waiting_conversation(auth_client, user):
    """[INT-CHAT-13][I09-T02] 待领取会话里本人可发消息：201、纯文本、会话被顶到列表最前。"""
    conversation = make_conversation(user)

    response = send(auth_client, conversation.pk, "c-1", "  你好，订单什么时候发货？ \r\n")

    assert response.status_code == 201, response.content
    body = response.data
    assert body["body"] == "你好，订单什么时候发货？"
    assert body["sender_role"] == "user"
    assert body["is_mine"] is True
    assert body["deduplicated"] is False
    assert Message.objects.filter(conversation=conversation).count() == 1

    listing = auth_client.get("/api/v1/conversations/")
    assert listing.data["items"][0]["id"] == str(conversation.pk)
    # 自己发的消息不计入自己的未读数。
    assert listing.data["items"][0]["unread_count"] == 0


def test_same_client_message_id_is_deduplicated(auth_client, user):
    """[INT-CHAT-14][I09-T02] 同 ID 同正文重发返回 200 原消息，库里只有一条。"""
    conversation = make_conversation(user)

    first = send(auth_client, conversation.pk, "dup-1", "在吗")
    assert first.status_code == 201

    again = send(auth_client, conversation.pk, "dup-1", "在吗")

    assert again.status_code == 200, again.content
    assert again.data["id"] == first.data["id"]
    assert again.data["deduplicated"] is True
    assert Message.objects.filter(conversation=conversation).count() == 1


def test_same_client_message_id_with_different_body_conflicts(auth_client, user):
    """[INT-CHAT-15][I09-T02] 同 ID 换正文返回 409 CLIENT_MESSAGE_ID_CONFLICT，不覆盖原消息。"""
    conversation = make_conversation(user)
    first = send(auth_client, conversation.pk, "dup-2", "原内容")
    assert first.status_code == 201

    conflict = send(auth_client, conversation.pk, "dup-2", "改了内容")

    assert conflict.status_code == 409
    assert conflict.data["error"]["code"] == "CLIENT_MESSAGE_ID_CONFLICT"
    message = Message.objects.get(conversation=conversation)
    assert message.body == "原内容"


@pytest.mark.concurrency
@pytest.mark.django_db(transaction=True)
def test_concurrent_resend_creates_one_message(user):
    """[INT-CHAT-16][I09-T02] 12 路并发重发同 ID：只落 1 行，全部拿到同一条消息。"""
    conversation = make_conversation(user)
    conversation_id = conversation.pk
    user_id = user.pk
    barrier = threading.Barrier(12)
    results: list[tuple[str, str]] = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        actor = get_user_model().objects.get(pk=user_id)
        barrier.wait()
        try:
            from apps.support.services import post_message

            message, created = post_message(
                actor, conversation_id, client_message_id="conc-1", body="并发同一条"
            )
            outcome = ("ok", str(message.pk), created)
        except Exception as exc:  # noqa: BLE001 - 明确失败而不是线程静默退出
            outcome = ("boom", repr(exc), False)
        finally:
            connections.close_all()
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 12
    assert not [row for row in results if row[0] == "boom"], results
    assert len({row[1] for row in results}) == 1
    assert sum(1 for row in results if row[2]) == 1
    assert Message.objects.filter(conversation_id=conversation_id).count() == 1


def test_body_length_and_blank_are_rejected(auth_client, user):
    """[INT-CHAT-17][I09-T02] 空正文与 2001 字拒绝，恰好 2000 字放行。"""
    conversation = make_conversation(user)

    blank = send(auth_client, conversation.pk, "b-1", "   \n\t  ")
    assert blank.status_code == 400
    assert blank.data["error"]["code"] == "INVALID_MESSAGE_BODY"

    too_long = send(auth_client, conversation.pk, "b-2", "字" * 2001)
    assert too_long.status_code == 400
    assert too_long.data["error"]["code"] == "INVALID_MESSAGE_BODY"

    at_limit = send(auth_client, conversation.pk, "b-3", "字" * 2000)
    assert at_limit.status_code == 201
    assert len(at_limit.data["body"]) == 2000


def test_client_message_id_is_required_and_bounded(auth_client, user):
    """[INT-CHAT-18][I09-T02] 缺消息 ID 400 CLIENT_MESSAGE_ID_REQUIRED；超 64 字符 400。"""
    conversation = make_conversation(user)

    missing = send(auth_client, conversation.pk, "", "没有 ID")
    assert missing.status_code == 400
    assert missing.data["error"]["code"] == "CLIENT_MESSAGE_ID_REQUIRED"

    too_long = send(auth_client, conversation.pk, "x" * 65, "ID 太长")
    assert too_long.status_code == 400
    assert too_long.data["error"]["code"] == "INVALID_CLIENT_MESSAGE_ID"


def test_non_members_cannot_read_or_send(auth_client, user, make_user):
    """[INT-CHAT-19][I09-T02] 非成员读/写消息均为 404，不泄露会话是否存在。"""
    conversation = make_conversation(user)
    auth_client.force_authenticate(user=make_user())

    read = auth_client.get(messages_url(conversation.pk))
    assert read.status_code == 404
    assert read.data["error"]["code"] == "CONVERSATION_NOT_FOUND"

    write = send(auth_client, conversation.pk, "x-1", "越权发送")
    assert write.status_code == 404
    assert write.data["error"]["code"] == "CONVERSATION_NOT_FOUND"
    assert not Message.objects.exists()

    missing = auth_client.get(messages_url(999999))
    assert missing.status_code == 404


def test_incremental_pull_by_after_id(auth_client, user):
    """[INT-CHAT-20][I09-T02] after_id + limit 分批拉取：不重复、不丢、has_more 正确。"""
    conversation = make_conversation(user)
    ids = []
    for index in range(5):
        response = send(auth_client, conversation.pk, f"seq-{index}", f"第 {index} 条")
        assert response.status_code == 201
        ids.append(response.data["id"])

    first_page = auth_client.get(messages_url(conversation.pk), {"after_id": 0, "limit": 2})
    assert first_page.status_code == 200
    assert [row["id"] for row in first_page.data["items"]] == ids[:2]
    assert first_page.data["has_more"] is True
    assert first_page.data["next_after_id"] == ids[1]

    second_page = auth_client.get(
        messages_url(conversation.pk),
        {"after_id": first_page.data["next_after_id"], "limit": 2},
    )
    assert [row["id"] for row in second_page.data["items"]] == ids[2:4]
    assert second_page.data["has_more"] is True

    third_page = auth_client.get(
        messages_url(conversation.pk),
        {"after_id": second_page.data["next_after_id"], "limit": 2},
    )
    assert [row["id"] for row in third_page.data["items"]] == ids[4:]
    assert third_page.data["has_more"] is False

    empty = auth_client.get(
        messages_url(conversation.pk), {"after_id": third_page.data["next_after_id"]}
    )
    assert empty.data["items"] == []
    assert empty.data["next_after_id"] == third_page.data["next_after_id"]

    for bad in ({"after_id": -1}, {"after_id": "abc"}, {"limit": 0}, {"limit": "many"}):
        response = auth_client.get(messages_url(conversation.pk), bad)
        assert response.status_code == 400, bad
        assert response.data["error"]["code"] == "INVALID_REQUEST"


def test_sender_cannot_be_spoofed_and_admin_is_read_only(auth_client, user, make_user):
    """[INT-CHAT-21][I09-T02] 传 sender_id/role 无效；管理员发送 403；未领取客服写 404。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)

    spoofed = auth_client.post(
        messages_url(conversation.pk),
        {
            "client_message_id": "spoof-1",
            "body": "我是客服",
            "sender_id": agent.pk,
            "sender_role": "agent",
            "role": "agent",
        },
        format="json",
    )
    assert spoofed.status_code == 201
    assert spoofed.data["sender_role"] == "user"
    assert spoofed.data["is_mine"] is True
    assert Message.objects.get(pk=spoofed.data["id"]).sender_id == user.pk

    auth_client.force_authenticate(user=make_user(role="admin"))
    admin_send = send(auth_client, conversation.pk, "admin-1", "管理员插话")
    assert admin_send.status_code == 403
    assert admin_send.data["error"]["code"] == "FORBIDDEN"

    auth_client.force_authenticate(user=make_user(role="agent"))
    unclaimed = send(auth_client, conversation.pk, "other-agent-1", "别人的会话")
    assert unclaimed.status_code == 404


def test_agent_reply_and_closed_conversation_rejects(auth_client, user, make_user):
    """[INT-CHAT-22][I09-T02] 已领取客服可回复（sender_role=agent、用户未读 +1）；关闭后 409。"""
    agent = make_user(role="agent")
    conversation = make_conversation(user, status=Conversation.Status.ACTIVE, agent=agent)

    auth_client.force_authenticate(user=agent)
    reply = send(auth_client, conversation.pk, "agent-1", "已为您催促仓库")
    assert reply.status_code == 201
    assert reply.data["sender_role"] == "agent"
    assert reply.data["is_mine"] is True

    auth_client.force_authenticate(user=user)
    listing = auth_client.get("/api/v1/conversations/")
    assert listing.data["items"][0]["unread_count"] == 1

    Conversation.objects.filter(pk=conversation.pk).update(
        status=Conversation.Status.CLOSED
    )
    closed = send(auth_client, conversation.pk, "after-close", "还想再问一句")
    assert closed.status_code == 409
    assert closed.data["error"]["code"] == "CONVERSATION_CLOSED"
    assert Message.objects.filter(conversation=conversation).count() == 1
