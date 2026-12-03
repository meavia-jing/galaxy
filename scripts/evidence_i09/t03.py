"""§3 已读游标、关闭会话与回复通知（真实数据库 + 真实 HTTP 栈）。"""
from __future__ import annotations

from django.utils import timezone

from apps.notifications.models import Notification, NotificationCutoff, NotificationOutbox
from apps.notifications.services import consume
from apps.support.models import Message

from .common import call, claim, client, code_of, mk_conv, mk_order, record, send


def t03(env: dict) -> None:
    owner, agent = env["owner"], env["a1"]
    order = mk_order(owner, env["sku"])
    conv = mk_conv(owner, order)
    claim(client(agent), conv.pk)
    conv.refresh_from_db()
    env["t03_conv"] = conv.pk

    m1 = send(client(agent), conv.pk, "t03-a1", "客服第一条")
    m2 = send(client(agent), conv.pk, "t03-a2", "客服第二条")
    read = f"/api/v1/conversations/{conv.pk}/read/"
    adv = call("标记已读到第二条", client(owner), "post", read, data={"message_id": m2["response"].get("id")})
    rep = call("重复标记同一条", client(owner), "post", read, data={"message_id": m2["response"].get("id")})
    back = call("把游标往回调", client(owner), "post", read, data={"message_id": m1["response"].get("id")})

    other = mk_conv(owner, mk_order(owner, env["sku"]))
    foreign = send(client(owner), other.pk, "t03-o1", "另一个会话的消息")
    cross = call("用别的会话的消息 ID 标记", client(owner), "post", read, data={"message_id": foreign["response"].get("id")})
    bad = call("传非数字 message_id", client(owner), "post", read, data={"message_id": "abc"})
    record(
        "§3-1",
        "T03 已读游标、关闭会话与回复通知",
        "游标不能后退或跨会话引用",
        [
            "客服发两条 → 用户标记读到第二条",
            "再标一次同一条（幂等）",
            "标更小的一条（应 409）",
            "用另一个会话的消息 ID + 非数字（都应 400）",
        ],
        "前进 200 unread=0；重复 changed=false；后退 409 CURSOR_NOT_ADVANCING；跨会话与非数字 400 INVALID_READ_CURSOR",
        [adv, rep, back, cross, bad],
        (
            f"前进 {adv['status']}/changed={adv['response'].get('changed')}/unread={adv['response'].get('unread_count')}；"
            f"重复 {rep['status']}/changed={rep['response'].get('changed')}；后退 {back['status']}/{code_of(back)}；"
            f"跨会话 {cross['status']}/{code_of(cross)}；非数字 {bad['status']}/{code_of(bad)}"
        ),
        adv["status"] == 200
        and adv["response"].get("unread_count") == 0
        and rep["status"] == 200
        and rep["response"].get("changed") is False
        and back["status"] == 409
        and code_of(back) == "CURSOR_NOT_ADVANCING"
        and cross["status"] == 400
        and bad["status"] == 400
        and code_of(cross) == code_of(bad) == "INVALID_READ_CURSOR",
    )

    close_url = f"/api/v1/conversations/{conv.pk}/close/"
    closed = call("关闭会话", client(owner), "post", close_url)
    closed_at = (closed["response"] or {}).get("closed_at")
    again = call("重复关闭", client(owner), "post", close_url)
    blocked = send(client(owner), conv.pk, "t03-closed", "关闭后还想发")
    reopened = call("对同一订单重新发起", client(owner), "post", "/api/v1/conversations/", data={"order_no": order.order_no})
    record(
        "§3-2",
        "T03 已读游标、关闭会话与回复通知",
        "关闭会话拒绝新消息",
        ["用户点「结束会话」→ 再点一次 → 尝试发消息", "对同一订单重新发起一条新会话"],
        "首次 200 closed；重复 200 changed=false 且 closed_at 不变；关闭后发送 409 CONVERSATION_CLOSED；同订单可新建会话",
        [closed, again, blocked, reopened],
        (
            f"首次 {closed['status']}/changed={closed['response'].get('changed')}；"
            f"重复 {again['status']}/changed={again['response'].get('changed')}/时间未变="
            f"{again['response'].get('closed_at') == closed_at}；关闭后发送 {blocked['status']}/{code_of(blocked)}；"
            f"重新发起 {reopened['status']}"
        ),
        closed["status"] == 200
        and closed["response"].get("changed") is True
        and again["response"].get("changed") is False
        and again["response"].get("closed_at") == closed_at
        and blocked["status"] == 409
        and code_of(blocked) == "CONVERSATION_CLOSED"
        and reopened["status"] == 201,
        images=["ui/closed.png"],
    )

    n_conv = mk_conv(owner, mk_order(owner, env["sku"]))
    claim(client(agent), n_conv.pk)
    n_conv.refresh_from_db()
    user_msg = send(client(owner), n_conv.pk, "t03n-u1", "用户先说话")
    agent_msg = send(client(agent), n_conv.pk, "t03n-a1", "客服回复：已安排出库")
    cutoff = NotificationCutoff.objects.first()
    original = cutoff.message_max_id if cutoff else 0
    if cutoff:
        # 只让游标停在本条客服消息之前：设 0 会把全库历史消息重扫一遍，
        # 给别的用户（demo 的历史会话）补出一堆通知。
        NotificationCutoff.objects.filter(pk=cutoff.pk).update(
            message_max_id=max(int(agent_msg["response"].get("id") or 1) - 1, 0)
        )
    try:
        # 清掉本账号之前积压的订单类通知，让这一段只反映「客服回复」这一条
        Notification.objects.filter(user=owner).delete()
        NotificationOutbox.objects.filter(user=owner).delete()
        consume(now=timezone.now())
        events = list(
            NotificationOutbox.objects.filter(
                source_type=NotificationOutbox.Source.CONVERSATION,
                source_id=agent_msg["response"].get("id"),
            ).values("event_key", "status")
        )
        first_count = Notification.objects.filter(user=owner).count()
        target = Notification.objects.filter(user=owner).values("category", "title", "body", "link").first()
        consume(now=timezone.now())
        NotificationOutbox.objects.all().delete()
        consume(now=timezone.now())
        final_count = Notification.objects.filter(user=owner).count()
    finally:
        if cutoff:
            NotificationCutoff.objects.filter(pk=cutoff.pk).update(message_max_id=original)
    expected = f"conversation:{n_conv.pk}:message:{agent_msg['response'].get('id')}"
    record(
        "§3-3",
        "T03 已读游标、关闭会话与回复通知",
        "客服回复写事件并生成单条通知",
        ["客服回一句（用户自己那条不该产生通知）", "跑一次 consume_notifications 看站内通知", "再跑一次并删 Outbox 重跑，确认仍 1 条"],
        "Outbox 恰好 1 条且 event_key 正确；通知 1 条 category=support、link=/conversations/<id>、正文不含聊天原文；重放仍 1 条",
        [
            user_msg,
            agent_msg,
            {"label": "Outbox（客服那条）", "rows": events},
            {"label": "通知（首轮 vs 重放后）", "first_count": first_count, "final_count": final_count, "notification": target},
        ],
        (
            f"事件 {len(events)} 条/event_key 匹配={bool(events) and events[0]['event_key'] == expected}；"
            f"通知首轮 {first_count} 条、重放后 {final_count} 条；category={(target or {}).get('category')}；"
            f"link={(target or {}).get('link')}；正文含聊天原文={'已安排出库' in ((target or {}).get('body') or '')}"
        ),
        len(events) == 1
        and events[0]["event_key"] == expected
        and first_count == 1
        and final_count == 1
        and (target or {}).get("category") == "support"
        and (target or {}).get("link") == f"/conversations/{n_conv.pk}"
        and "已安排出库" not in ((target or {}).get("body") or ""),
        images=["ui/notifications.png"],
        note="正文只放订单号与「您有一条新的客服回复」，不放聊天内容。",
    )

    spoof = call(
        "普通用户在请求体里冒充客服",
        client(owner),
        "post",
        f"/api/v1/conversations/{n_conv.pk}/messages/",
        data={
            "client_message_id": "spoof-1",
            "body": "我想冒充客服",
            "sender_id": agent.pk,
            "sender": agent.pk,
            "sender_role": "agent",
            "role": "agent",
        },
    )
    stored = Message.objects.filter(pk=(spoof.get("response") or {}).get("id")).first()
    record(
        "§3-4",
        "T03 已读游标、关闭会话与回复通知",
        "普通用户不能冒充客服 sender_id",
        ["普通用户发消息时，请求体额外塞 sender_id / sender / sender_role / role"],
        "仍 201，但 sender_role=user，库内 sender 是本人；页面按用户侧样式显示",
        [
            spoof,
            {
                "label": "库内该消息",
                "sender_id": stored.sender_id if stored else None,
                "sender_role": stored.sender_role if stored else None,
                "owner_id": owner.pk,
            },
        ],
        (
            f"{spoof['status']}，响应 sender_role={spoof['response'].get('sender_role')}；"
            f"库内 sender 是本人={bool(stored) and stored.sender_id == owner.pk}，"
            f"sender_role={stored.sender_role if stored else '缺失'}"
        ),
        spoof["status"] == 201
        and spoof["response"].get("sender_role") == "user"
        and stored is not None
        and stored.sender_id == owner.pk
        and stored.sender_role == "user",
    )
