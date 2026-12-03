"""I09-T01 会话创建与订单关联。

验收点对应关系：

* 用户只能关联本人订单 → ``INT-CHAT-01/02/03``；
* 同一订单只允许一条未关闭会话（关闭后可再建）→ ``INT-CHAT-04``；
* 未登录与列表隔离 → ``INT-CHAT-05/06``。

每条 docstring 首行格式：``[用例ID][任务ID] 验证点``。
"""
from __future__ import annotations

import pytest
from django.utils import timezone

from apps.support.models import Conversation
from tests.integration.support_factories import make_order

pytestmark = pytest.mark.django_db

LIST_URL = "/api/v1/conversations/"


def test_owner_creates_conversation_for_own_order(auth_client, user):
    """[INT-CHAT-01][I09-T01] 本人订单可创建会话：201、waiting、订单摘要脱敏。"""
    order = make_order(user)

    response = auth_client.post(LIST_URL, {"order_no": order.order_no}, format="json")

    assert response.status_code == 201, response.content
    body = response.data
    assert body["status"] == Conversation.Status.WAITING
    assert body["status_display"] == "待领取"
    assert body["viewer_role"] == "user"
    assert body["assigned_agent"] is None
    assert body["unread_count"] == 0
    assert body["order"]["order_no"] == order.order_no
    # 摘要只放单号/状态/时间/金额，不带收货地址与手机号。
    assert set(body["order"]) == {
        "order_no",
        "status",
        "status_display",
        "created_at",
        "payable_amount",
    }
    assert Conversation.objects.filter(user=user, order=order).count() == 1


def test_cannot_attach_another_users_order(auth_client, user, make_user):
    """[INT-CHAT-02][I09-T01] 他人订单与不存在同 404 ORDER_NOT_FOUND，不泄露单号。"""
    other = make_user()
    order = make_order(other)

    response = auth_client.post(LIST_URL, {"order_no": order.order_no}, format="json")

    assert response.status_code == 404
    assert response.data["error"]["code"] == "ORDER_NOT_FOUND"
    assert not Conversation.objects.exists()


def test_unknown_order_is_not_found(auth_client, user):
    """[INT-CHAT-03][I09-T01] 不存在的订单号返回 404 ORDER_NOT_FOUND。"""
    response = auth_client.post(
        LIST_URL, {"order_no": "20260101000000ABCDEF"}, format="json"
    )

    assert response.status_code == 404
    assert response.data["error"]["code"] == "ORDER_NOT_FOUND"


def test_only_one_open_conversation_per_order(auth_client, user):
    """[INT-CHAT-04][I09-T01] 同订单重复创建 409 并带回会话 ID；关闭后可再建。"""
    order = make_order(user)
    first = auth_client.post(LIST_URL, {"order_no": order.order_no}, format="json")
    assert first.status_code == 201

    again = auth_client.post(LIST_URL, {"order_no": order.order_no}, format="json")
    assert again.status_code == 409
    assert again.data["error"]["code"] == "CONVERSATION_ALREADY_OPEN"
    assert again.data["error"]["fields"]["conversation_id"] == first.data["id"]
    assert Conversation.objects.filter(user=user, order=order).count() == 1

    Conversation.objects.filter(pk=first.data["id"]).update(
        status=Conversation.Status.CLOSED,
        closed_at=timezone.now(),
    )
    reopened = auth_client.post(LIST_URL, {"order_no": order.order_no}, format="json")
    assert reopened.status_code == 201
    assert reopened.data["id"] != first.data["id"]
    assert Conversation.objects.filter(user=user, order=order).count() == 2


def test_create_requires_login(api_client, user):
    """[INT-CHAT-05][I09-T01] 未登录创建会话返回 401。"""
    order = make_order(user)

    response = api_client.post(LIST_URL, {"order_no": order.order_no}, format="json")

    assert response.status_code == 401


def test_list_only_returns_own_conversations(auth_client, user, make_user):
    """[INT-CHAT-06][I09-T01] 会话列表只含本人会话，他人会话不可见。"""
    other = make_user()
    mine = make_order(user)
    theirs = make_order(other)
    Conversation.objects.create(
        user=user, order=mine, status=Conversation.Status.WAITING
    )
    Conversation.objects.create(
        user=other, order=theirs, status=Conversation.Status.WAITING
    )

    response = auth_client.get(LIST_URL)

    assert response.status_code == 200
    assert response.data["total"] == 1
    assert [row["order"]["order_no"] for row in response.data["items"]] == [
        mine.order_no
    ]
