"""模拟支付接口的输入输出契约（I05-T01）。

请求体**只声明** ``result`` 与 ``note``：

* ``result`` 只能三选一（成功 / 失败 / 中止），是「模拟」而非真实支付结果；
* ``amount``、``payable_amount``、``user_id``、``order_no`` 等字段即使被提交也不会
  进入 ``validated_data``（DRF 忽略未声明字段），这是「不接受请求自定义金额」
  的实现保证，测试里有专门用例盯着。

响应体显式带 ``is_mock=True``，供前端与交易记录页标注「模拟支付，不发生资金交易」。
"""
from rest_framework import serializers

from .models import PaymentAttempt


class MockPaymentRequestSerializer(serializers.Serializer):
    """``POST /orders/<order_no>/mock-payments/`` 的请求体。"""

    result = serializers.ChoiceField(
        choices=PaymentAttempt.Result.choices,
        error_messages={"invalid_choice": "result 只能是 success / failed / cancelled"},
    )
    note = serializers.CharField(
        required=False, allow_blank=True, max_length=120, default=""
    )


class PaymentAttemptSerializer(serializers.Serializer):
    """一条模拟流水：金额来自订单，``is_mock`` 恒为 true。"""

    id = serializers.CharField()
    attempt_no = serializers.CharField()
    order_no = serializers.CharField()
    order_status = serializers.CharField()
    order_status_display = serializers.CharField()
    result = serializers.CharField()
    result_display = serializers.CharField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    is_mock = serializers.BooleanField()
    note = serializers.CharField()
    created_at = serializers.DateTimeField()
    replayed = serializers.BooleanField(required=False, default=False)
