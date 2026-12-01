"""结算视图：报价（I04-T02）与创建订单（I04-T03）。

报价只读、创建订单才落库；两者共用 ``services`` 的价格口径。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .creation import create_order
from .presenters import order_payload
from .serializers import (
    OrderCreateRequestSerializer,
    OrderSerializer,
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
