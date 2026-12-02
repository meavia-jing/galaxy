"""优惠券接口的输入输出契约。"""
from rest_framework import serializers


class CouponTemplateSerializer(serializers.Serializer):
    """模板列表行：带当前用户是否已领、是否可领与不可领原因。"""

    id = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    min_spend = serializers.DecimalField(max_digits=12, decimal_places=2)
    total_quantity = serializers.IntegerField()
    issued_count = serializers.IntegerField()
    remaining = serializers.IntegerField()
    is_active = serializers.BooleanField()
    claim_start = serializers.DateTimeField(allow_null=True)
    claim_end = serializers.DateTimeField(allow_null=True)
    valid_days = serializers.IntegerField()
    claimed = serializers.BooleanField()
    claimable = serializers.BooleanField()
    claim_block_reason = serializers.CharField(allow_blank=True)


class CouponSerializer(serializers.Serializer):
    """用户券：状态、有效期、适用性与可优惠金额。

    ``usable`` / ``unusable_reason`` 由服务端按当前小计计算，前端不得自行判断。
    """

    id = serializers.CharField()
    coupon_no = serializers.CharField()
    template_id = serializers.CharField()
    template_name = serializers.CharField()
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    min_spend = serializers.DecimalField(max_digits=12, decimal_places=2)
    status = serializers.CharField()
    status_display = serializers.CharField()
    valid_from = serializers.DateTimeField()
    valid_until = serializers.DateTimeField()
    usable = serializers.BooleanField()
    unusable_reason = serializers.CharField(allow_blank=True)
    discount_preview = serializers.DecimalField(max_digits=12, decimal_places=2)
