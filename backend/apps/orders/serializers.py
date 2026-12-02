"""报价的输入输出契约（I04-T02）。

输入只声明 ``sku_id`` / ``quantity``：客户端带上来的 ``unit_price``、``line_amount``
等字段会被忽略（DRF 不认识的字段不进 ``validated_data``），这是「前端改金额不影响
服务端价格」的实现保证，测试里有专门用例盯着。
"""
from rest_framework import serializers

from apps.coupons.serializers import CouponSerializer


class QuoteLineInputSerializer(serializers.Serializer):
    sku_id = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1)


class QuoteRequestSerializer(serializers.Serializer):
    """``items`` 省略时按购物车勾选项报价；``expected_total`` 用于 409 比对。"""

    items = QuoteLineInputSerializer(many=True, required=False, allow_empty=False)
    address_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    expected_total = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    coupon_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)


class QuoteLineSerializer(serializers.Serializer):
    sku_id = serializers.CharField()
    product_id = serializers.CharField()
    product_title = serializers.CharField()
    sku_code = serializers.CharField()
    attributes = serializers.DictField()
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    quantity = serializers.IntegerField()
    line_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    available = serializers.BooleanField()
    unavailable_reason = serializers.CharField()


class QuoteAddressSerializer(serializers.Serializer):
    id = serializers.CharField()
    recipient = serializers.CharField()
    phone = serializers.CharField()
    province = serializers.CharField()
    city = serializers.CharField()
    district = serializers.CharField()
    detail = serializers.CharField()
    full_address = serializers.CharField()


class QuoteSerializer(serializers.Serializer):
    """``POST /checkout/quote/`` 的响应体，同时作为 OpenAPI 契约。"""

    items = QuoteLineSerializer(many=True)
    item_count = serializers.IntegerField()
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    shipping_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    payable_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    address = QuoteAddressSerializer(allow_null=True)
    coupon = CouponSerializer(allow_null=True, required=False)
    coupon_options = CouponSerializer(many=True, required=False)
    can_submit = serializers.BooleanField()
    blocking_reasons = serializers.ListField(child=serializers.CharField())


class OrderCreateRequestSerializer(serializers.Serializer):
    """``POST /checkout/orders/`` 的请求体。

    ``items`` 省略时取购物车勾选项；``expected_total`` 与服务端重算不一致则 409；
    ``idempotency_key`` 也可以放在 ``Idempotency-Key`` 请求头里（头优先）。
    """

    items = QuoteLineInputSerializer(many=True, required=False, allow_empty=False)
    address_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    expected_total = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    coupon_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    idempotency_key = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, max_length=64
    )


class OrderItemSerializer(serializers.Serializer):
    """订单项只输出快照字段，不回读商品当前信息。"""

    id = serializers.IntegerField()
    sku_id = serializers.CharField(allow_null=True)
    product_title = serializers.CharField()
    sku_code = serializers.CharField()
    attributes = serializers.DictField()
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2)
    quantity = serializers.IntegerField()
    line_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    review = serializers.DictField(
        allow_null=True,
        help_text="本人对这条订单项的评价摘要；未评价为 null",
    )
    can_review = serializers.BooleanField(
        help_text="能否提交评价：本人 + 已完成 + 尚未评价，由服务端判定"
    )


class OrderSerializer(serializers.Serializer):
    """订单详情：金额、地址快照与订单项都来自下单当时的副本。"""

    id = serializers.CharField()
    order_no = serializers.CharField()
    status = serializers.CharField()
    status_display = serializers.CharField()
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    shipping_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    payable_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    coupon_no = serializers.CharField(required=False, allow_blank=True)
    coupon_title = serializers.CharField(required=False, allow_blank=True)
    address = serializers.DictField(allow_null=True)
    items = OrderItemSerializer(many=True)
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField(allow_null=True)
    paid_at = serializers.DateTimeField(allow_null=True, required=False)
    shipped_at = serializers.DateTimeField(allow_null=True, required=False)
    completed_at = serializers.DateTimeField(allow_null=True, required=False)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)
    cancel_reason = serializers.CharField(required=False)
    allowed_actions = serializers.ListField(
        child=serializers.CharField(),
        help_text="当前操作者可执行的动作（pay/cancel/ship/confirm_receipt）；为空表示没有可用按钮",
    )
    changed = serializers.BooleanField(required=False, default=False)
    replayed = serializers.BooleanField(required=False, default=False)
    stock_released = serializers.BooleanField(required=False, default=False)


class OrderShipRequestSerializer(serializers.Serializer):
    """``POST /orders/<order_no>/ship/`` 的请求体（仅运营）。

    I05 不做物流单号与承运商接口，``note`` 只作为发货留痕写进状态日志与审计。
    """

    note = serializers.CharField(
        required=False, allow_blank=True, max_length=120, default=""
    )


class OrderCancelRequestSerializer(serializers.Serializer):
    """``POST /orders/<order_no>/cancel/`` 的请求体；原因只做留痕，不影响状态机。"""

    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=120, default=""
    )


class OrderEventSerializer(serializers.Serializer):
    """状态日志一行：谁在什么时候把订单从哪个状态推到哪个状态。"""

    id = serializers.IntegerField()
    event_type = serializers.CharField()
    event_type_display = serializers.CharField()
    from_status = serializers.CharField()
    to_status = serializers.CharField()
    to_status_display = serializers.CharField()
    source = serializers.CharField()
    source_display = serializers.CharField()
    created_at = serializers.DateTimeField()


class OrderSummarySerializer(serializers.Serializer):
    """``GET /orders/`` 的列表行；``titles`` 只取前三件商品，足够辨认订单。"""

    id = serializers.CharField()
    order_no = serializers.CharField()
    status = serializers.CharField()
    status_display = serializers.CharField()
    payable_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    item_count = serializers.IntegerField()
    titles = serializers.ListField(child=serializers.CharField())
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField(allow_null=True)
    cancelled_at = serializers.DateTimeField(allow_null=True)
    closed_at = serializers.DateTimeField(allow_null=True)


class OrderDetailSerializer(OrderSerializer):
    """``GET /orders/<order_no>/``：详情比创建响应多一段状态日志。"""

    events = OrderEventSerializer(many=True)
