"""报价的输入输出契约（I04-T02）。

输入只声明 ``sku_id`` / ``quantity``：客户端带上来的 ``unit_price``、``line_amount``
等字段会被忽略（DRF 不认识的字段不进 ``validated_data``），这是「前端改金额不影响
服务端价格」的实现保证，测试里有专门用例盯着。
"""
from rest_framework import serializers


class QuoteLineInputSerializer(serializers.Serializer):
    sku_id = serializers.CharField()
    quantity = serializers.IntegerField(min_value=1)


class QuoteRequestSerializer(serializers.Serializer):
    """``items`` 省略时按购物车勾选项报价；``expected_total`` 用于 409 比对。"""

    items = QuoteLineInputSerializer(many=True, required=False, allow_empty=False)
    address_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    expected_total = serializers.CharField(required=False, allow_null=True, allow_blank=True)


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
    can_submit = serializers.BooleanField()
    blocking_reasons = serializers.ListField(child=serializers.CharField())
