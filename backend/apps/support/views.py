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
from .presenters import conversation_payload, message_payload
from .serializers import (
    ConversationClaimResponseSerializer,
    ConversationCloseResponseSerializer,
    ConversationCreateRequestSerializer,
    ConversationSerializer,
    MessageCreateRequestSerializer,
    MessagePageSerializer,
    MessageSendResponseSerializer,
    MessageSerializer,
    PaginatedConversationSerializer,
    ReadCursorRequestSerializer,
    ReadCursorSerializer,
)
from .services import (
    advance_read_cursor,
    claim_conversation,
    close_conversation,
    conversation_for_read,
    create_conversation,
    post_message,
)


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


class ConversationMessagesView(APIView):
    """GET /conversations/<id>/messages/ 增量拉取；POST 发送一条消息。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="conversation_messages_list",
        parameters=[
            OpenApiParameter(
                "after_id",
                int,
                description="只返回 id 大于该值的消息；缺省 0 表示从头拉",
            ),
            OpenApiParameter("limit", int, description="每批条数，默认 50、上限 100"),
        ],
        responses=MessagePageSerializer,
        summary="按 after_id 增量拉取会话消息",
        description=(
            "成员（发起人 / 已领取客服）可读；管理员只读并写 AuditLog。"
            "按 id 升序返回，next_after_id 直接作为下一次轮询的 after_id；"
            "has_more=true 表示还有积压，应立刻再拉一次。"
            "非成员与不存在的会话同样返回 404 CONVERSATION_NOT_FOUND。"
        ),
    )
    def get(self, request: Request, pk: int) -> Response:
        conversation, role = conversation_for_read(
            request.user, pk, request_id=getattr(request, "request_id", "")
        )
        after_id = selectors.parse_after_id(request.query_params.get("after_id"))
        limit = selectors.parse_limit(request.query_params.get("limit"))
        rows, has_more = selectors.messages_after(
            conversation, after_id=after_id, limit=limit
        )
        items = [message_payload(row, viewer=request.user) for row in rows]
        next_after_id = rows[-1].pk if rows else after_id
        payload = {
            "items": MessageSerializer(items, many=True).data,
            "next_after_id": str(next_after_id),
            "has_more": has_more,
        }
        return Response(MessagePageSerializer(payload).data)

    @extend_schema(
        operation_id="conversation_messages_create",
        request=MessageCreateRequestSerializer,
        responses={201: MessageSendResponseSerializer, 200: MessageSendResponseSerializer},
        summary="发送一条消息（同 client_message_id 幂等）",
        description=(
            "sender 恒为登录用户，请求体传 sender / sender_id / role 无效。"
            "同一 (conversation, sender, client_message_id) 同正文重发返回 200 且 "
            "deduplicated=true，不新增行；同 ID 异正文返回 409 "
            "CLIENT_MESSAGE_ID_CONFLICT；正文为空或超过 2000 字返回 400 "
            "INVALID_MESSAGE_BODY；缺少 client_message_id 返回 400 "
            "CLIENT_MESSAGE_ID_REQUIRED。已关闭会话返回 409 CONVERSATION_CLOSED；"
            "管理员（只读）返回 403 FORBIDDEN；非成员 404。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        payload = MessageCreateRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        message, created = post_message(
            request.user,
            pk,
            client_message_id=payload.validated_data.get("client_message_id"),
            body=payload.validated_data.get("body"),
        )
        data = message_payload(message, viewer=request.user)
        data["deduplicated"] = not created
        return Response(
            MessageSendResponseSerializer(data).data,
            status=201 if created else 200,
        )


class ConversationReadView(APIView):
    """POST /conversations/<id>/read/ — 推进本人已读游标（只进不退）。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="conversation_read",
        request=ReadCursorRequestSerializer,
        responses={200: ReadCursorSerializer},
        summary="标记会话已读到某条消息",
        description=(
            "会话成员各自一条游标，只前进不后退。"
            "message_id 不属于该会话或不是正整数返回 400 INVALID_READ_CURSOR；"
            "小于当前游标返回 409 CURSOR_NOT_ADVANCING（等于当前值是幂等 200，"
            "changed=false）；管理员只读、没有游标，返回 403 FORBIDDEN。"
            "响应带回推进后的 unread_count，前端可直接刷新未读徽标。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        payload = ReadCursorRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        read, changed = advance_read_cursor(
            request.user, pk, message_id=payload.validated_data.get("message_id")
        )
        data = {
            "last_read_message_id": read.last_read_message_id,
            "unread_count": selectors.unread_count_for(read.conversation_id, request.user),
            "changed": changed,
        }
        return Response(ReadCursorSerializer(data).data)


class ConversationCloseView(APIView):
    """POST /conversations/<id>/close/ — 关闭会话（成员均可）。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="conversation_close",
        request=None,
        responses={200: ConversationCloseResponseSerializer},
        summary="关闭客服会话",
        description=(
            "发起人与已领取客服都能关闭；关闭后为终态，再发消息返回 409 "
            "CONVERSATION_CLOSED。重复关闭返回 200 且 changed=false，"
            "不刷新 closed_at。管理员只读返回 403；非成员 404。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        conversation, changed = close_conversation(request.user, pk)
        role = "user" if conversation.user_id == request.user.pk else "agent"
        data = conversation_payload(conversation, viewer_role=role)
        data["changed"] = changed
        return Response(ConversationCloseResponseSerializer(data).data)
