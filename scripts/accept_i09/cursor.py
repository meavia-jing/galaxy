"""T03：已读游标、关闭会话与客服回复通知（4 行）。"""
from __future__ import annotations

from django.utils import timezone

from apps.notifications.models import Notification, NotificationCutoff, NotificationOutbox
from apps.notifications.services import consume
from apps.support.models import Conversation, ConversationRead, Message

from .common import api, code_of, make_conversation, make_order, make_product, make_user, record


def _setup(users: list, tag: str = "t03"):
    owner = make_user(tag)
    agent = make_user(f"{tag}a", role="agent")
    users.extend([owner, agent])
    _product, sku = make_product(tag)
    conversation = make_conversation(owner, make_order(owner, sku))
    claimed = api(agent).post(f"/api/v1/support/conversations/{conversation.pk}/claim/")
    if claimed.status_code != 200:
        raise RuntimeError(f"复核造数失败：客服领取返回 {claimed.status_code}")
    conversation.refresh_from_db()
    return owner, agent, conversation


def _send(client, conversation_id: int, client_message_id: str, body: str):
    return client.post(
        f"/api/v1/conversations/{conversation_id}/messages/",
        {"client_message_id": client_message_id, "body": body},
        format="json",
    )


def _cursor_checks(owner, agent, conversation, users) -> None:
    first = _send(api(agent), conversation.pk, "t03-a1", "客服第一条")
    second = _send(api(agent), conversation.pk, "t03-a2", "客服第二条")
    if first.status_code != 201 or second.status_code != 201:
        raise RuntimeError("复核造数失败：客服消息未写入")

    read_url = f"/api/v1/conversations/{conversation.pk}/read/"
    advanced = api(owner).post(read_url, {"message_id": second.data["id"]}, format="json")
    repeated = api(owner).post(read_url, {"message_id": second.data["id"]}, format="json")
    backward = api(owner).post(read_url, {"message_id": first.data["id"]}, format="json")

    _p2, sku2 = make_product("t03b")
    other = make_conversation(owner, make_order(owner, sku2))
    foreign = _send(api(owner), other.pk, "t03-o1", "别的会话的消息")
    if foreign.status_code != 201:
        raise RuntimeError("复核造数失败：第二个会话的消息未写入")
    crossed = api(owner).post(read_url, {"message_id": foreign.data["id"]}, format="json")
    invalid = api(owner).post(read_url, {"message_id": "abc"}, format="json")
    record(
        "T03-1 游标只进不退，跨会话引用 400",
        advanced.status_code == 200
        and advanced.data.get("changed") is True
        and advanced.data.get("unread_count") == 0
        and repeated.status_code == 200
        and repeated.data.get("changed") is False
        and backward.status_code == 409
        and code_of(backward) == "CURSOR_NOT_ADVANCING"
        and crossed.status_code == 400
        and code_of(crossed) == "INVALID_READ_CURSOR"
        and invalid.status_code == 400
        and code_of(invalid) == "INVALID_READ_CURSOR"
        and ConversationRead.objects.filter(conversation=conversation).count() == 1,
        f"前进 {advanced.status_code}/changed={advanced.data.get('changed')}/"
        f"unread={advanced.data.get('unread_count')}，重复 {repeated.status_code}/"
        f"changed={repeated.data.get('changed')}；后退 {backward.status_code}/"
        f"{code_of(backward)}，跨会话 {crossed.status_code}/{code_of(crossed)}，"
        f"非数字 {invalid.status_code}/{code_of(invalid)}",
    )


def _close_checks(owner, conversation) -> None:
    close_url = f"/api/v1/conversations/{conversation.pk}/close/"
    closed = api(owner).post(close_url)
    closed_at = closed.data.get("closed_at")
    again = api(owner).post(close_url)
    row = Conversation.objects.get(pk=conversation.pk)
    sent = _send(api(owner), conversation.pk, "t03-closed", "关闭后还想发")
    reopened = api(owner).post(
        "/api/v1/conversations/", {"order_no": conversation.order.order_no}, format="json"
    )
    record(
        "T03-2 关闭后拒绝新消息（关闭本身幂等）",
        closed.status_code == 200
        and closed.data.get("changed") is True
        and closed.data.get("status") == Conversation.Status.CLOSED
        and again.status_code == 200
        and again.data.get("changed") is False
        and again.data.get("closed_at") == closed_at
        and row.closed_by_id == owner.pk
        and sent.status_code == 409
        and code_of(sent) == "CONVERSATION_CLOSED"
        and reopened.status_code == 201
        and reopened.data.get("id") != str(conversation.pk),
        f"首次 {closed.status_code}/changed={closed.data.get('changed')}；"
        f"重复 {again.status_code}/changed={again.data.get('changed')}/时间未变="
        f"{again.data.get('closed_at') == closed_at}；关闭后发送 {sent.status_code}/"
        f"{code_of(sent)}；同单可重开 {reopened.status_code}",
    )


def _spoof_checks(users: list) -> None:
    owner, agent, conversation = _setup(users, "t03s")
    spoofed = api(owner).post(
        f"/api/v1/conversations/{conversation.pk}/messages/",
        {
            "client_message_id": "spoof-1",
            "body": "我想冒充客服",
            "sender_id": agent.pk,
            "sender": agent.pk,
            "sender_role": "agent",
            "role": "agent",
        },
        format="json",
    )
    stored = Message.objects.filter(pk=(spoofed.data or {}).get("id")).first()
    record(
        "T03-4 普通用户不能冒充客服 sender_id",
        spoofed.status_code == 201
        and (spoofed.data or {}).get("sender_role") == "user"
        and stored is not None
        and stored.sender_id == owner.pk
        and stored.sender_role == Message.SenderRole.USER,
        f"{spoofed.status_code}，响应 sender_role={spoofed.data.get('sender_role')}，"
        f"库内 sender=本人 {stored.sender_id == owner.pk if stored else '缺失'}，"
        f"sender_role={stored.sender_role if stored else '缺失'}",
    )


def _notification_checks(users: list) -> None:
    owner, agent, conversation = _setup(users, "t03n")
    user_msg = _send(api(owner), conversation.pk, "t03n-u1", "用户先说话")
    agent_msg = _send(api(agent), conversation.pk, "t03n-a1", "客服回复：已安排出库")
    if user_msg.status_code != 201 or agent_msg.status_code != 201:
        raise RuntimeError("复核造数失败：通知用例的消息未写入")

    cutoff = NotificationCutoff.objects.first()
    if cutoff is None:
        raise RuntimeError("复核造数失败：缺少 NotificationCutoff 切点行")
    original = cutoff.message_max_id
    NotificationCutoff.objects.filter(pk=cutoff.pk).update(message_max_id=0)
    try:
        consume(now=timezone.now())
        outbox = list(
            NotificationOutbox.objects.filter(
                source_type=NotificationOutbox.Source.CONVERSATION,
                source_id=agent_msg.data["id"],
            )
        )
        first_count = Notification.objects.filter(user=owner).count()
        target = Notification.objects.filter(user=owner).first()
        consume(now=timezone.now())
        final_count = Notification.objects.filter(user=owner).count()
    finally:
        NotificationCutoff.objects.filter(pk=cutoff.pk).update(message_max_id=original)

    expected_key = f"conversation:{conversation.pk}:message:{agent_msg.data['id']}"
    record(
        "T03-3 客服回复写事件并生成单条通知（重放仍 1 条）",
        first_count == 1
        and final_count == 1
        and len(outbox) == 1
        and outbox[0].event_key == expected_key
        and target is not None
        and target.category == Notification.Category.SUPPORT
        and target.link == f"/conversations/{conversation.pk}"
        and "已安排出库" not in (target.body or "")
        and Notification.objects.filter(user=owner).count() == 1,
        f"事件 {len(outbox)} 条 / event_key 匹配={bool(outbox) and outbox[0].event_key == expected_key}；"
        f"通知首轮 {first_count} 条 / 重放后 {final_count} 条，"
        f"category={target.category if target else '缺失'}，"
        f"link={target.link if target else '缺失'}，正文含消息全文="
        f"{('已安排出库' in (target.body or '')) if target else '缺失'}；"
        f"用户自己的消息不入队="
        f"{not NotificationOutbox.objects.filter(source_id=user_msg.data['id']).exists()}",
    )


def t03_checks(users: list) -> None:
    owner, agent, conversation = _setup(users)
    _cursor_checks(owner, agent, conversation, users)
    _close_checks(owner, conversation)
    _notification_checks(users)
    _spoof_checks(users)
