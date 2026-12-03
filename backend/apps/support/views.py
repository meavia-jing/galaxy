"""客服会话视图（I09-T01）。

权限口径：

* ``/conversations/``：只列本人会话；创建只认本人订单。
* ``/conversations/<id>/``：发起人 / 已领取客服可读；管理员只读并写审计；
  其余人与不存在的会话同为 404。
* ``/support/conversations/``：仅客服；``waiting`` 是公共待领取池，
  ``active`` / ``closed`` 只给自己领取的。
* ``/support/conversations/<id>/claim/``：仅客服；并发只有一个成功。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.pagination import StandardPagination

from . import selectors
from .models import Conversation
from .permissions import IsAgent
from .presenters import conversation_payload
from .serializers import (
    ConversationClaimResponseSerializer,
    ConversationCreateRequestSerializer,
    ConversationSerializer,
    PaginatedConversationSerializer,
)
from .services import claim_conversation, conversation_for_read, create_conversation


class ConversationListCreateView(APIView):
    """GET /conversations/ 本人会话列表；POST 为本人订单新建会话。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="conversation_list",
        parameters=[
            OpenApiParameter("page", int, description="页码，从 1 开始"),
            OpenApiParameter("page_size", int, description="每页条数，上限 100，默认 20"),
        ],
        responses=PaginatedConversationSerializer,
        summary="我的客服会话列表",
        description=(
            "只返回当前登录用户发起的会话，含已关闭；按最近活动倒序。"
            "每条带未读消息数与关联订单的脱敏摘要。"
        ),
    )
    def get(self, request: Request) -> Response:
        queryset = selectors.conversations_for_owner(request.user)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        rows = [
            conversation_payload(row, viewer_role="user", unread_count=row.unread_count)
            for row in page
        ]
        return paginator.get_paginated_response(
            ConversationSerializer(rows, many=True).data
        )

    @extend_schema(
        operation_id="conversation_create",
        request=ConversationCreateRequestSerializer,
        responses={201: ConversationSerializer},
        summary="针对本人订单发起客服会话",
        description=(
            "order_no 必须是本人订单，他人订单与不存在订单同样返回 404 ORDER_NOT_FOUND。"
            "同一订单同时只允许一条未关闭会话，重复创建返回 409 "
            "CONVERSATION_ALREADY_OPEN，并在 fields.conversation_id 带回既有会话。"
            "新建会话状态为 waiting，等待客服领取。"
        ),
    )
    def post(self, request: Request) -> Response:
        payload = ConversationCreateRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        conversation = create_conversation(
            request.user, payload.validated_data["order_no"]
        )
        row = (
            Conversation.objects.select_related("order", "assigned_agent")
            .filter(pk=conversation.pk)
            .first()
        )
        data = conversation_payload(row or conversation, viewer_role="user")
        return Response(ConversationSerializer(data).data, status=201)


class ConversationDetailView(APIView):
    """GET /conversations/<id>/ — 会话成员可读；管理员只读并写审计。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="conversation_retrieve",
        responses=ConversationSerializer,
        summary="会话详情：成员可读，管理员只读并留审计",
        description=(
            "发起人与已领取客服可读。管理员（is_staff_allowed）可只读，"
            "每次读取写一条 AuditLog（conversation.admin_view，不复制消息正文）。"
            "非成员与不存在的会话同样返回 404 CONVERSATION_NOT_FOUND。"
        ),
    )
    def get(self, request: Request, pk: int) -> Response:
        conversation, role = conversation_for_read(
            request.user, pk, request_id=getattr(request, "request_id", "")
        )
        data = conversation_payload(conversation, viewer_role=role)
        return Response(ConversationSerializer(data).data)


class SupportConversationListView(APIView):
    """GET /support/conversations/ — 客服工作台队列。"""

    permission_classes = [IsAuthenticated, IsAgent]

    @extend_schema(
        operation_id="support_conversation_list",
        parameters=[
            OpenApiParameter(
                "status",
                str,
                enum=[value for value, _ in Conversation.Status.choices],
                description="默认 waiting；active / closed 只返回自己领取的",
            ),
            OpenApiParameter("page", int, description="页码，从 1 开始"),
            OpenApiParameter("page_size", int, description="每页条数，上限 100，默认 20"),
        ],
        responses=PaginatedConversationSerializer,
        summary="客服工作台会话队列",
        description=(
            "仅 role=agent 可访问，其他角色返回 403 FORBIDDEN。"
            "status=waiting 为公共待领取池；status=active / closed 只返回当前客服"
            "自己领取的会话。非法状态返回 400 INVALID_CONVERSATION_STATUS。"
        ),
    )
    def get(self, request: Request) -> Response:
        status_value = request.query_params.get(
            "status", Conversation.Status.WAITING
        )
        queryset = selectors.queue_for_agent(request.user, status_value)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        rows = [
            conversation_payload(
                row, viewer_role="agent", unread_count=row.unread_count
            )
            for row in page
        ]
        return paginator.get_paginated_response(
            ConversationSerializer(rows, many=True).data
        )


class SupportConversationClaimView(APIView):
    """POST /support/conversations/<id>/claim/ — 客服领取会话。"""

    permission_classes = [IsAuthenticated, IsAgent]

    @extend_schema(
        operation_id="support_conversation_claim",
        request=None,
        responses={200: ConversationClaimResponseSerializer},
        summary="客服领取待处理会话",
        description=(
            "仅 role=agent 可领取。两客服并发领取同一条会话时只有一个成功，"
            "另一个返回 409 CONVERSATION_ALREADY_CLAIMED；同一客服重复领取返回 200 且 "
            "changed=false；已关闭或不可领取返回 409 CONVERSATION_NOT_CLAIMABLE。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        conversation, changed = claim_conversation(pk, agent=request.user)
        row = (
            Conversation.objects.select_related("user", "order", "assigned_agent")
            .filter(pk=conversation.pk)
            .first()
        )
        data = conversation_payload(row or conversation, viewer_role="agent")
        data["changed"] = changed
        return Response(ConversationClaimResponseSerializer(data).data)
