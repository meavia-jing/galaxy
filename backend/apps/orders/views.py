"""结算报价视图（I04-T02）。

只有报价，没有订单：创建订单要求幂等键与库存锁定，属于 I04-T03，
不在这里提前实现半成品。
"""
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import QuoteRequestSerializer, QuoteSerializer
from .services import build_quote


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
