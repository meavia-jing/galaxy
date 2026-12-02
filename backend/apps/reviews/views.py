"""评价视图（I08-T01）：本人提交订单项评价。

权限口径：必须登录；订单归属与完成状态由服务层判定，视图不做二次解释。
"""
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import ReviewCreateRequestSerializer, ReviewSerializer
from .services import review_payload, submit_review


class OrderItemReviewCreateView(APIView):
    """POST /orders/<order_no>/items/<item_id>/reviews/ — 本人提交一条评价。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ReviewCreateRequestSerializer,
        responses={201: ReviewSerializer},
        summary="提交订单项评价：仅本人已完成订单可评价，同订单项只允许一条",
        description=(
            "只有本人名下、状态为 completed 的订单项可以评价。"
            "他人订单与不存在订单同样 404 ORDER_NOT_FOUND；订单项不属于该订单返回 "
            "404 ORDER_ITEM_NOT_FOUND；未支付/未完成/已取消/已关闭返回 409 "
            "ORDER_NOT_COMPLETED；同一订单项重复或并发提交返回 409 REVIEW_ALREADY_EXISTS。"
            "rating 必须是 1 至 5 的整数，content 最多 1000 字且按纯文本保存。"
            "提交后状态为 pending，需运营审核后才会公开。"
        ),
    )
    def post(self, request: Request, order_no: str, item_id: int) -> Response:
        payload = ReviewCreateRequestSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        review = submit_review(request.user, order_no, item_id, **payload.validated_data)
        return Response(ReviewSerializer(review_payload(review)).data, status=201)
