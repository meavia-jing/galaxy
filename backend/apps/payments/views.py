"""模拟支付视图（I05-T01 支付；I05-T04 交易记录查询）。

支付端点只接受本人订单，且**必须**带 ``Idempotency-Key``：重复提交同一键返回同一流水，
不会产生第二条成功流水，也不会重复扣库存。

交易记录端点同样只查本人：查询集固定带 ``order__user=request.user``，
即使显式传 ``order_no`` 也只会在自己的订单里找；他人的单号与不存在的单号同样 404。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.orders.models import Order
from common.exceptions import BusinessError
from common.pagination import StandardPagination

from .models import PaymentAttempt
from .presenters import payment_payload
from .serializers import MockPaymentRequestSerializer, PaymentAttemptSerializer
from .services import mock_payment

IDEMPOTENCY_HEADER = "Idempotency-Key"


class MockPaymentView(APIView):
    """POST /orders/<order_no>/mock-payments/ — 模拟支付成功 / 失败 / 中止。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=MockPaymentRequestSerializer,
        responses={200: PaymentAttemptSerializer, 201: PaymentAttemptSerializer},
        parameters=[
            OpenApiParameter(
                name=IDEMPOTENCY_HEADER,
                type=str,
                location=OpenApiParameter.HEADER,
                required=True,
                description="幂等键（必填）；同键同参重放返回原流水，同键异参返回 409 IDEMPOTENCY_CONFLICT",
            )
        ],
        summary="模拟支付：成功/失败/中止三选一，金额由订单决定，重复成功只有一个副作用",
        description=(
            "全程不发生资金交易，响应里 is_mock 恒为 true。"
            "result=success 时订单转 paid 并同时扣减 stock_total 与 stock_reserved；"
            "result=failed / cancelled 只写流水，订单仍为 pending_payment、库存不变。"
            "金额只从订单读取，请求体里的 amount 一律忽略。"
            "订单已过期会先被就地关闭并返回 409 ORDER_EXPIRED；"
            "非待支付状态返回 409 ORDER_NOT_PAYABLE；他人订单与不存在的订单同样 404。"
        ),
    )
    def post(self, request: Request, order_no: str) -> Response:
        payload = MockPaymentRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)

        attempt, replayed = mock_payment(
            request.user,
            order_no,
            result=payload.validated_data["result"],
            idempotency_key=request.headers.get(IDEMPOTENCY_HEADER),
            note=payload.validated_data.get("note", ""),
        )
        return Response(
            PaymentAttemptSerializer(payment_payload(attempt, replayed=replayed)).data,
            status=200 if replayed else 201,
        )


class PaymentRecordListView(GenericAPIView):
    """GET /payments/ — 只列本人模拟支付流水，可按订单号筛选。

    「交易列表仅本人可见」是这一层的硬约束：查询集先按 ``order__user`` 过滤，
    再叠加任何筛选条件；因此不存在「换个订单号就能看别人流水」的入口。
    传 ``order_no`` 且该单不属于当前用户（或不存在）时返回 404，
    与订单详情保持同一口径，不泄露单号存在性。
    """

    permission_classes = [IsAuthenticated]
    serializer_class = PaymentAttemptSerializer
    pagination_class = StandardPagination

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="order_no",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="只看某一单的流水；他人的单号与不存在的单号同样返回 404",
            )
        ],
        responses={200: PaymentAttemptSerializer(many=True)},
        summary="交易记录：只返回本人流水，可按订单号筛选",
        description=(
            "按发生时间倒序分页。查询集固定带 order__user=request.user，"
            "他人的流水不会出现在列表里；显式传 order_no 时先校验归属，"
            "他人订单与不存在的订单同样返回 404 ORDER_NOT_FOUND。"
            "响应里 is_mock 恒为 true，金额是订单快照的应付金额，前端不得重算。"
        ),
    )
    def get(self, request: Request) -> Response:
        queryset = PaymentAttempt.objects.filter(order__user=request.user).select_related(
            "order"
        )
        order_no = (request.query_params.get("order_no") or "").strip()
        if order_no:
            owns = Order.objects.filter(user=request.user, order_no=order_no).exists()
            if not owns:
                raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status_code=404)
            queryset = queryset.filter(order__order_no=order_no)

        page = self.paginate_queryset(queryset)
        rows = [payment_payload(attempt) for attempt in page]
        return self.get_paginated_response(PaymentAttemptSerializer(rows, many=True).data)
