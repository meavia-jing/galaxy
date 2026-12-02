"""通知接口：用户隔离、重复已读、批量已读的截止 ID（I07-T03）。

验收点逐条落地：

* ``INT-NOTIF-16`` 用户隔离：列表/未读数只含本人，他人通知单条已读 404；
* ``INT-NOTIF-17`` 重复已读不改变计数（``changed=false``、已读时间不变）；
* ``INT-NOTIF-18`` 批量已读只作用于 ``id <= through_id``，之后写入的新通知仍未读；
* ``INT-NOTIF-19`` 缺 ``through_id`` / 非正整数一律 400，不误标全部；
* ``INT-NOTIF-20`` ``is_read`` 过滤、分页字段与非法值 400。
"""
from __future__ import annotations

import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.notifications.models import Notification

pytestmark = pytest.mark.django_db

LIST_URL = "/api/v1/notifications/"
COUNT_URL = "/api/v1/notifications/unread-count/"
READ_ALL_URL = "/api/v1/notifications/read-all/"


def read_url(pk) -> str:
    return f"/api/v1/notifications/{pk}/read/"


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def make_notification(user, *, read=False, title="订单已创建") -> Notification:
    key = f"order:demo-{uuid.uuid4().hex[:8]}:created"
    return Notification.objects.create(
        user=user,
        event_key=key,
        category=Notification.Category.ORDER,
        title=title,
        body="订单 demo 已创建。",
        link=f"/orders/demo-{key[-12:]}",
        order_no=f"demo-{key[-12:]}",
        read_at=timezone.now() if read else None,
    )


def test_int_notif_16_user_isolation(make_user):
    """[INT-NOTIF-16][I07-T03] 列表与未读数只含本人；他人通知单条已读 404。"""
    owner, stranger = make_user(), make_user()
    mine = make_notification(owner)
    theirs = make_notification(stranger)

    owner_client = client_for(owner)
    body = owner_client.get(LIST_URL).data
    assert body["total"] == 1
    assert [row["id"] for row in body["items"]] == [str(mine.pk)]
    assert owner_client.get(COUNT_URL).data["unread_count"] == 1

    response = owner_client.post(read_url(theirs.pk))
    assert response.status_code == 404
    assert response.data["error"]["code"] == "NOTIFICATION_NOT_FOUND"

    # 不存在的 ID 与他人的 ID 返回同一个信封，不泄露存在性。
    missing = owner_client.post(read_url(99999999))
    assert missing.status_code == 404
    assert missing.data["error"]["code"] == response.data["error"]["code"]

    theirs.refresh_from_db()
    assert theirs.read_at is None

    # 陌生人也看不到 owner 的通知。
    stranger_body = client_for(stranger).get(LIST_URL).data
    assert [row["id"] for row in stranger_body["items"]] == [str(theirs.pk)]


def test_int_notif_17_repeated_read_does_not_change_count(make_user):
    """[INT-NOTIF-17][I07-T03] 重复已读 changed=false，未读数不二次减少。"""
    user = make_user()
    left = make_notification(user)
    make_notification(user)
    client = client_for(user)

    first = client.post(read_url(left.pk))
    assert first.status_code == 200
    assert first.data["changed"] is True
    assert first.data["unread_count"] == 1

    left.refresh_from_db()
    first_read_at = left.read_at

    second = client.post(read_url(left.pk))
    assert second.status_code == 200
    assert second.data["changed"] is False
    assert second.data["unread_count"] == 1

    left.refresh_from_db()
    assert left.read_at == first_read_at
    assert client.get(COUNT_URL).data["unread_count"] == 1


def test_int_notif_18_bulk_read_does_not_cross_through_id(make_user):
    """[INT-NOTIF-18][I07-T03] 批量已读只到 through_id，之后新到的通知仍未读。"""
    user = make_user()
    first = make_notification(user)
    second = make_notification(user)
    through_id = second.pk

    # 调用发生「之后」才写入的新通知，模拟并发到达。
    late = make_notification(user)

    client = client_for(user)
    response = client.post(READ_ALL_URL, {"through_id": through_id}, format="json")

    assert response.status_code == 200
    assert response.data["marked"] == 2
    assert response.data["unread_count"] == 1

    first.refresh_from_db()
    second.refresh_from_db()
    late.refresh_from_db()
    assert first.read_at is not None
    assert second.read_at is not None
    assert late.read_at is None

    # 重复调用不再多标任何一条。
    again = client.post(READ_ALL_URL, {"through_id": through_id}, format="json")
    assert again.data["marked"] == 0
    assert again.data["unread_count"] == 1


def test_int_notif_19_bulk_read_requires_valid_through_id(make_user):
    """[INT-NOTIF-19][I07-T03] 缺 through_id 或非正整数返回 400，不误标全部。"""
    user = make_user()
    make_notification(user)
    client = client_for(user)

    missing = client.post(READ_ALL_URL, {}, format="json")
    assert missing.status_code == 400
    assert missing.data["error"]["code"] == "INVALID_THROUGH_ID"

    for raw in (0, -3, "abc"):
        response = client.post(READ_ALL_URL, {"through_id": raw}, format="json")
        assert response.status_code == 400, raw
        assert response.data["error"]["code"] == "INVALID_THROUGH_ID"

    assert client.get(COUNT_URL).data["unread_count"] == 1


def test_int_notif_20_list_filter_and_pagination(make_user):
    """[INT-NOTIF-20][I07-T03] is_read 过滤与分页字段正确，非法值返回 400。"""
    user = make_user()
    unread = make_notification(user)
    read = make_notification(user, read=True)
    client = client_for(user)

    all_rows = client.get(LIST_URL).data
    assert all_rows["total"] == 2
    assert all_rows["page"] == 1
    assert all_rows["page_size"] == 20
    # 新通知在前（ID 倒序）。
    assert all_rows["items"][0]["id"] == str(read.pk)

    unread_rows = client.get(f"{LIST_URL}?is_read=false").data
    assert [row["id"] for row in unread_rows["items"]] == [str(unread.pk)]
    assert unread_rows["items"][0]["is_read"] is False

    read_rows = client.get(f"{LIST_URL}?is_read=true").data
    assert [row["id"] for row in read_rows["items"]] == [str(read.pk)]

    bad = client.get(f"{LIST_URL}?is_read=maybe")
    assert bad.status_code == 400
    assert bad.data["error"]["code"] == "INVALID_NOTIFICATION_FILTER"
