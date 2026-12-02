"""优惠券视图：模板列表、领取、我的券（I06-T01/T02）。

权限口径：
* 模板列表公开只读，登录后额外返回「我是否已领」；
* 领取与我的券必须登录，我的券查询集固定 ``filter(user=request.user)``。
"""
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.generics import GenericAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from common.pagination import StandardPagination

from .models import Coupon, CouponTemplate
from .serializers import CouponSerializer, CouponTemplateSerializer
from .services import claim_coupon, coupon_payload, list_coupons, parse_subtotal


class CouponTemplateListView(GenericAPIView):
    """GET /coupon-templates/ — 可领取的模板列表（公开只读）。"""

    permission_classes = [AllowAny]
    serializer_class = CouponTemplateSerializer

    @extend_schema(
        responses={200: CouponTemplateSerializer(many=True)},
        summary="优惠券模板列表：未生效/过期/领完的也会带上不可领原因",
        description=(
            "只返回启用中的模板。登录用户会看到 claimed 与 claimable；"
            "未登录时 claimed 恒为 false，claimable 由模板时间与余量决定。"
        ),
    )
    def get(self, request: Request) -> Response:
        now = timezone.now()
        templates = list(CouponTemplate.objects.filter(is_active=True))
        claimed_ids: set[int] = set()
        if request.user.is_authenticated:
            claimed_ids = set(
                Coupon.objects.filter(
                    user=request.user, template_id__in=[t.pk for t in templates]
                ).values_list("template_id", flat=True)
            )

        rows = []
        for template in templates:
            claimed = template.pk in claimed_ids
            reason = template.claim_block_reason(now)
            if claimed:
                reason = "您已领取过这张优惠券"
            rows.append(
                {
                    "id": str(template.pk),
                    "name": template.name,
                    "description": template.description,
                    "discount_amount": template.discount_amount,
                    "min_spend": template.min_spend,
                    "total_quantity": template.total_quantity,
                    "issued_count": template.issued_count,
                    "remaining": template.remaining,
                    "is_active": template.is_active,
                    "claim_start": template.claim_start,
                    "claim_end": template.claim_end,
                    "valid_days": template.valid_days,
                    "claimed": claimed,
                    "claimable": reason == "",
                    "claim_block_reason": reason,
                }
            )
        return Response(CouponTemplateSerializer(rows, many=True).data)


class CouponClaimView(GenericAPIView):
    """POST /coupon-templates/<id>/claim/ — 领取一张券。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={201: CouponSerializer},
        summary="领取优惠券：同用户同模板限领一次，限量模板领完即止",
        description=(
            "未生效、已过期、已停用或已领完返回 400/409 并带具体原因；"
            "同一用户重复领取返回 409 COUPON_ALREADY_CLAIMED。"
            "并发领取靠模板行锁与 (user, template) 唯一索引保证不超发。"
        ),
    )
    def post(self, request: Request, pk: int) -> Response:
        coupon = claim_coupon(request.user, pk)
        return Response(
            CouponSerializer(coupon_payload(coupon)).data,
            status=201,
        )


class MyCouponListView(GenericAPIView):
    """GET /coupons/ — 我的优惠券，可用 ``subtotal`` 计算适用性。"""

    permission_classes = [IsAuthenticated]
    serializer_class = CouponSerializer
    pagination_class = StandardPagination

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="subtotal",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="当前订单小计；传入后每张券会带 usable / unusable_reason / discount_preview",
            )
        ],
        responses={200: CouponSerializer(many=True)},
        summary="我的优惠券：只查本人，按小计给出适用性与不可用原因",
        description=(
            "查询集固定 filter(user=request.user)，不存在换 user_id 看别人券的入口。"
            "usable 与 unusable_reason 由服务端按小计、状态与有效期统一判定。"
        ),
    )
    def get(self, request: Request) -> Response:
        subtotal = parse_subtotal(request.query_params.get("subtotal"))
        rows = list_coupons(request.user, subtotal=subtotal)
        page = self.paginate_queryset(rows)
        return self.get_paginated_response(CouponSerializer(page, many=True).data)
