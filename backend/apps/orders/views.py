"""订单视图：报价（T02）、创建订单（T03）、取消（T04）、列表与详情（T05）、
发货与确认收货（I05-T03）。

报价只读、创建订单才落库；两者共用 ``services`` 的价格口径。
取消只做状态迁移与库存释放，不回填购物车。
列表与详情只查本人：别人的订单与不存在的订单同样 404，不泄露单号存在性。
发货只给运营；确认收货只给本人——两条规则分别由权限类与查询条件强制。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from common.exceptions import BusinessError
from common.pagination import StandardPagination
from common.permissions import IsOperatorOrReadOnly

from .creation import create_order
from .lifecycle import cancel_order, confirm_receipt, ship_order
from .models import Order
from .presenters import order_payload, order_summary_payload
from .serializers import (
    OrderCancelRequestSerializer,
    OrderCreateRequestSerializer,
    OrderDetailSerializer,
    OrderSerializer,
    OrderShipRequestSerializer,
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
            OrderSerializer(
                order_payload(order, viewer=request.user, replayed=replayed)
            ).data,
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
        return Response(
            OrderSerializer(
                order_payload(
                    order, viewer=request.user, stock_released=released, changed=released
                )
            ).data
        )


class OrderShipView(APIView):
    """POST /orders/<order_no>/ship/ — 运营模拟发货（``paid`` → ``shipped``）。"""

    permission_classes = [IsOperatorOrReadOnly]
    http_method_names = ["post"]

    @extend_schema(
        request=OrderShipRequestSerializer,
        responses={200: OrderSerializer},
        summary="运营模拟发货：仅运营可调用，paid → shipped，重复发货幂等",
        description=(
            "只有运营（role=operator/admin）可以发货，普通用户 403 FORBIDDEN，未登录 401。"
            "只有 paid 的订单可以发货：其余状态返回 409 ORDER_NOT_SHIPPABLE；"
            "已发货的单重复调用返回 200 且 changed=false，不会追加第二条事件。"
            "本接口不发生资金交易，也不采集物流单号（I05 不做物流接口）；"
            "发货不动库存——支付成功时件数已从 stock_total 与 stock_reserved 转出。"
            "每次成功发货写一条 shipped 状态日志与一条 order.ship 审计记录。"
        ),
    )
    def post(self, request: Request, order_no: str) -> Response:
        payload = OrderShipRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        order, shipped = ship_order(
            request.user,
            order_no,
            note=payload.validated_data.get("note", ""),
            request_id=getattr(request, "request_id", ""),
        )
        return Response(
            OrderSerializer(
                order_payload(order, viewer=request.user, changed=shipped)
            ).data
        )


class OrderConfirmReceiptView(APIView):
    """POST /orders/<order_no>/confirm-receipt/ — 本人确认收货（``shipped`` → ``completed``）。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={200: OrderSerializer},
        summary="确认收货：仅本人可确认本人已发货订单，shipped → completed",
        description=(
            "只能确认自己名下、且已经发货的订单：他人订单与不存在的订单同样 404，"
            "未发货（待支付 / 已支付 / 已取消 / 已关闭）返回 409 ORDER_NOT_CONFIRMABLE。"
            "重复确认返回 200 且 changed=false，不会追加第二条事件；确认收货不动库存。"
            "每次成功确认写一条 completed 状态日志与一条 order.confirm_receipt 审计记录。"
        ),
    )
    def post(self, request: Request, order_no: str) -> Response:
        order, confirmed = confirm_receipt(
            request.user, order_no, request_id=getattr(request, "request_id", "")
        )
        return Response(
            OrderSerializer(
                order_payload(order, viewer=request.user, changed=confirmed)
            ).data
        )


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
                description=(
                    "按状态筛选：pending_payment / paid / shipped / completed / cancelled / closed，"
                    "留空返回全部"
                ),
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
            # 一次取回订单项与它们的评价：详情页要逐项显示评价状态，不能在循环里查库。
            .prefetch_related("items__review", "events")
            .first()
        )
        if order is None:
            raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status_code=404)
        return Response(
            OrderDetailSerializer(
                order_payload(order, viewer=request.user, with_events=True)
            ).data
        )
