"""订单视图：报价（T02）、创建订单（T03）、取消（T04）、列表与详情（T05）。

报价只读、创建订单才落库；两者共用 ``services`` 的价格口径。
取消只做状态迁移与库存释放，不回填购物车。
列表与详情只查本人：别人的订单与不存在的订单同样 404，不泄露单号存在性。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.exceptions import BusinessError
from common.pagination import StandardPagination

from .creation import create_order
from .lifecycle import cancel_order
from .models import Order
from .presenters import order_payload, order_summary_payload
from .serializers import (
    OrderCancelRequestSerializer,
    OrderCreateRequestSerializer,
    OrderDetailSerializer,
    OrderSerializer,
    OrderSummarySerializer,
    QuoteRequestSerializer,
    QuoteSerializer,
)
from .services import build_quote

IDEMPOTENCY_HEADER = "Idempotency-Key"


class CheckoutQuoteView(APIView):
    """POST /checkout/quote/ — 服务端重算小计、运费与应付，不锁库存。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=QuoteRequestSerializer,
        responses={200: QuoteSerializer},
        summary="结算报价：服务端重算金额，价格变化返回 409 PRICE_CHANGED",
        description=(
            "请求不传 items 时按购物车中已勾选的项报价。"
            "传入 expected_total 时与服务端重算结果比对，不一致返回 409 PRICE_CHANGED，"
            "并在 error.fields 中带回最新金额供前端提示。"
        ),
    )
    def post(self, request: Request) -> Response:
        payload = QuoteRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        quote = build_quote(request.user, **payload.validated_data)
        return Response(QuoteSerializer(quote).data)


class CheckoutOrderView(APIView):
    """POST /checkout/orders/ — 创建待支付订单，占用库存，幂等可重放。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=OrderCreateRequestSerializer,
        responses={201: OrderSerializer},
        parameters=[
            OpenApiParameter(
                name=IDEMPOTENCY_HEADER,
                type=str,
                location=OpenApiParameter.HEADER,
                required=False,
                description="幂等键；同键同参重放返回原订单，同键异参返回 409 IDEMPOTENCY_CONFLICT",
            )
        ],
        summary="创建订单：锁库存、写快照、清购物车，幂等键保证不重复下单",
        description=(
            "金额由服务端按下单时刻的 SKU 现价重算，客户端价格字段一律忽略。"
            "任一行不可售返回 400 SKU_UNAVAILABLE；expected_total 不一致返回 409 PRICE_CHANGED；"
            "幂等键重复且参数一致时返回 200 并带 replayed=true，参数不一致返回 409 IDEMPOTENCY_CONFLICT。"
        ),
    )
    def post(self, request: Request) -> Response:
        payload = OrderCreateRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        data = dict(payload.validated_data)
        header_key = request.headers.get(IDEMPOTENCY_HEADER)
        if header_key:
            data["idempotency_key"] = header_key

        order, replayed = create_order(request.user, **data)
        return Response(
            OrderSerializer(order_payload(order, replayed=replayed)).data,
            status=200 if replayed else 201,
        )


class OrderCancelView(APIView):
    """POST /orders/<order_no>/cancel/ — 取消待支付订单并释放占用库存。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=OrderCancelRequestSerializer,
        responses={200: OrderSerializer},
        summary="取消待支付订单：释放占用库存，重复取消幂等",
        description=(
            "只有 pending_payment 的订单可以取消；取消后状态变为 cancelled，"
            "占用库存原子退回，响应里 stock_released=true。"
            "重复取消返回同一订单且 stock_released=false，不会二次释放；"
            "已关闭的订单返回 409 ORDER_NOT_CANCELLABLE；他人订单与不存在的订单同样返回 404。"
        ),
    )
    def post(self, request: Request, order_no: str) -> Response:
        payload = OrderCancelRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        order, released = cancel_order(
            request.user, order_no, reason=payload.validated_data.get("reason", "")
        )
        return Response(OrderSerializer(order_payload(order, stock_released=released)).data)


class OrderListView(GenericAPIView):
    """GET /orders/ — 只列出本人订单，按创建时间倒序分页。"""

    permission_classes = [IsAuthenticated]
    serializer_class = OrderSummarySerializer
    pagination_class = StandardPagination

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="status",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="按状态筛选：pending_payment / cancelled / closed，留空返回全部",
            )
        ],
        responses={200: OrderSummarySerializer(many=True)},
        summary="订单列表：只返回本人订单，可按状态筛选",
        description=(
            "排序固定为创建时间倒序。查询他人订单不可能：过滤条件里带 user，"
            "不存在「换个 user_id 就能看别人订单」的入口。"
            "status 传入非法值返回 400 INVALID_ORDER_STATUS。"
        ),
    )
    def get(self, request: Request) -> Response:
        queryset = Order.objects.filter(user=request.user)
        wanted = (request.query_params.get("status") or "").strip()
        if wanted:
            if wanted not in Order.Status.values:
                raise BusinessError(
                    "INVALID_ORDER_STATUS",
                    f"不支持的订单状态：{wanted}",
                    status_code=400,
                    fields={"status": wanted},
                )
            queryset = queryset.filter(status=wanted)

        page = self.paginate_queryset(queryset.prefetch_related("items"))
        rows = [order_summary_payload(order) for order in page]
        return self.get_paginated_response(OrderSummarySerializer(rows, many=True).data)


class OrderDetailView(APIView):
    """GET /orders/<order_no>/ — 订单详情，含快照与状态日志。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: OrderDetailSerializer},
        summary="订单详情：快照字段 + 状态日志，他人订单返回 404",
        description=(
            "详情里的商品标题、规格、单价与收货地址都来自下单当时的快照，"
            "之后改商品或改地址都不会回溯。events 是按发生顺序排列的状态日志，"
            "每条带来源（用户操作 / 系统任务）。"
        ),
    )
    def get(self, request: Request, order_no: str) -> Response:
        order = (
            Order.objects.filter(user=request.user, order_no=order_no)
            .prefetch_related("items", "events")
            .first()
        )
        if order is None:
            raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status_code=404)
        return Response(
            OrderDetailSerializer(order_payload(order, with_events=True)).data
        )
