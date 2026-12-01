"""模拟流水的输出视图数据（与 ``serializers.PaymentAttemptSerializer`` 一一对应）。"""

from __future__ import annotations

from .models import PaymentAttempt


def payment_payload(attempt: PaymentAttempt, *, replayed: bool = False) -> dict:
    order = attempt.order
    return {
        "id": str(attempt.pk),
        "attempt_no": attempt.attempt_no,
        "order_no": order.order_no,
        "order_status": order.status,
        "order_status_display": order.get_status_display(),
        "result": attempt.result,
        "result_display": attempt.get_result_display(),
        "amount": attempt.amount,
        "is_mock": attempt.is_mock,
        "note": attempt.note,
        "created_at": attempt.created_at,
        "replayed": replayed,
    }
