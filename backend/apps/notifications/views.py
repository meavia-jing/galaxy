"""通知视图：列表、未读数、单条已读、批量已读（I07-T03）。

四条不变的权限口径：

* 所有查询集固定 ``filter(user=request.user)``，不接受客户端传 ``user_id``；
* 他人的通知与不存在的通知同样 404 ``NOTIFICATION_NOT_FOUND``，不泄露存在性；
* 已读是**条件更新**（``read_at IS NULL`` 才更新），天然满足「重复已读不改计数」；
* 批量已读强制 ``id <= through_id``，调用截止 ID 之后的新通知一律不动。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import StandardPagination

from .models import Notification
from .serializers import (
    MarkReadSerializer,
    NotificationSerializer,
    ReadAllRequestSerializer,
    ReadAllResponseSerializer,
    UnreadCountSerializer,
    notification_payload,
)
from .services import (
    list_for_user,
    mark_all_read,
    mark_read,
    parse_is_read,
    parse_through_id,
    unread_count,
)


class NotificationListView(GenericAPIView):
    """GET /notifications/ — 本人通知，按 ID 倒序分页。"""

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer
    pagination_class = StandardPagination

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="is_read",
                type=bool,
                location=OpenApiParameter.QUERY,
                required=False,
                description="true 只看已读，false 只看未读，留空返回全部",
            )
        ],
        responses={200: NotificationSerializer(many=True)},
        summary="通知列表：只查本人，可按已读状态过滤",
        description=(
            "排序固定为 ID 倒序（新通知在前）。查询集固定 filter(user=request.user)，"
            "不存在换 user_id 看别人通知的入口。is_read 传入非 true/false 返回 400。"
        ),
    )
    def get(self, request: Request) -> Response:
        is_read = parse_is_read(request.query_params.get("is_read"))
        queryset = list_for_user(request.user, is_read=is_read)
        page = self.paginate_queryset(queryset)
        rows = [notification_payload(row) for row in page]
        return self.get_paginated_response(NotificationSerializer(rows, many=True).data)


class NotificationUnreadCountView(APIView):
    """GET /notifications/unread-count/ — 未读数，与列表 is_read=false 同源。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: UnreadCountSerializer},
        summary="未读数：与列表 is_read=false 使用同一查询条件",
        description="前端不要自行加减；列表与徽标都以后端返回的 unread_count 为准。",
    )
    def get(self, request: Request) -> Response:
        return Response({"unread_count": unread_count(request.user)})


class NotificationMarkReadView(APIView):
    """POST /notifications/<id>/read/ — 单条已读，重复调用幂等。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={200: MarkReadSerializer},
        summary="单条已读：他人与不存在的通知同为 404，重复已读 changed=false",
        description=(
            "用 read_at IS NULL 条件更新，因此重复已读不会刷新已读时间、不改变未读数；"
            "响应带回最新 unread_count，前端无需自行减一。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        notification, changed = mark_read(request.user, pk)
        return Response(
            {
                "id": str(notification.pk),
                "changed": changed,
                "unread_count": unread_count(request.user),
                "notification": notification_payload(notification),
            }
        )


class NotificationReadAllView(APIView):
    """POST /notifications/read-all/ — 批量已读，只作用于 ``id <= through_id``。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ReadAllRequestSerializer,
        responses={200: ReadAllResponseSerializer},
        summary="批量已读：必须带 through_id，截止 ID 之后的新通知不被误标",
        description=(
            "through_id 是调用方当前列表的最大 ID。服务端只更新 "
            "user=本人 AND read_at IS NULL AND id <= through_id，"
            "因此在调用与写入之间新到的通知仍保持未读。"
            "缺少或非正整数返回 400 INVALID_THROUGH_ID。"
        ),
    )
    def post(self, request: Request) -> Response:
        through_id = parse_through_id(request.data.get("through_id"))
        marked = mark_all_read(request.user, through_id)
        return Response(
            {
                "marked": marked,
                "unread_count": unread_count(request.user),
                "through_id": through_id,
            }
        )
