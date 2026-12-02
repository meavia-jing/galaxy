"""评价视图（I08-T01/T02）。

权限口径：

* 提交：必须登录；订单归属与完成状态由服务层判定。
* 公开列表与汇总：游客可读，但只返回 ``approved``；
  商品下架/不存在同样 404，避免通过评价接口探测隐藏商品。
"""
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.selectors import product_detail
from common.exceptions import BusinessError
from common.pagination import StandardPagination

from . import selectors
from .serializers import (
    PaginatedPublicReviewSerializer,
    PublicReviewSerializer,
    ReviewCreateRequestSerializer,
    ReviewSerializer,
    ReviewSummarySerializer,
)
from .services import public_review_payload, review_payload, submit_review


def _visible_product(pk: int):
    """商品不存在或已下架 → 404，与商品详情同错误码，不泄露评价是否存在。"""
    product = product_detail(pk)
    if product is None:
        raise BusinessError(
            "NOT_FOUND",
            "商品不存在或已下架",
            status.HTTP_404_NOT_FOUND,
            fields={"product": "商品不存在或已下架"},
        )
    return product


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


class ProductReviewListView(APIView):
    """GET /products/<pk>/reviews/ — 公开：只返回已通过评价，分页。"""

    permission_classes = [AllowAny]
    # 公开端点显式清空认证类，否则契约会标成需要 Bearer。
    authentication_classes: list = []

    @extend_schema(
        parameters=[
            OpenApiParameter("page", int, description="页码，从 1 开始"),
            OpenApiParameter("page_size", int, description="每页条数，上限 100，默认 20"),
        ],
        responses=PaginatedPublicReviewSerializer,
        summary="商品公开评价列表：只含已通过项",
        description=(
            "只返回 status=approved 的评价，按提交时间倒序；待审与已拒绝的评价不出现。"
            "商品不存在或已下架返回 404 NOT_FOUND。"
            "响应不包含订单号、用户 ID、拒绝理由与审核人；用户名字段已脱敏。"
        ),
    )
    def get(self, request: Request, pk: int) -> Response:
        _visible_product(pk)
        queryset = selectors.public_reviews(pk)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        rows = [public_review_payload(row) for row in page]
        data = PublicReviewSerializer(rows, many=True).data
        return paginator.get_paginated_response(data)


class ProductReviewSummaryView(APIView):
    """GET /products/<pk>/review-summary/ — 公开：平均分与评价数，只统计已通过项。"""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(
        responses=ReviewSummarySerializer,
        summary="商品评价汇总：只统计已通过项",
        description=(
            "review_count 为已通过评价数；rating_average 为这些评价的算术平均，"
            "保留两位小数。没有任何已通过评价时返回 0.00 / 0。"
            "商品不存在或已下架返回 404 NOT_FOUND。"
        ),
    )
    def get(self, request: Request, pk: int) -> Response:
        _visible_product(pk)
        return Response(ReviewSummarySerializer(selectors.review_summary(pk)).data)
