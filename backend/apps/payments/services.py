"""模拟支付服务（I05-T01）。

一次请求只做一件事：写一条**模拟**流水，并在结果为 ``success`` 时把订单迁到 ``paid``。
三条保证：

1. **金额不由请求决定**：流水金额从 ``Order.payable_amount`` 抄写，请求体里带 ``amount``
   也不会被读取（序列化器不声明该字段）。
2. **成功只有一个副作用**：先锁订单行，再用 ``pending_payment -> paid`` 的条件更新
   （受影响行数必须为 1），随后才扣库存、记事件、写成功流水。任何一步失败整笔回滚。
3. **失败 / 中止不动库存**：只写一条 ``failed`` / ``cancelled`` 流水，订单仍是
   ``pending_payment``（用户可重试，或等超时关闭）。这类尝试**不写** ``OrderEvent``
   —— 事件键按「订单 + 类型」唯一，而它们并不是状态迁移。

到期判定用服务端当前时间并且**就地关闭**：``expires_at <= now`` 时先走
``close_if_expired()``（与定时任务是同一函数），再返回 409 ``ORDER_EXPIRED``，
不让用户在定时任务尚未运行的窗口里把过期单付掉。
"""
from __future__ import annotations

import hashlib
import json

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

from apps.coupons.services import redeem_coupon_for_order
from apps.orders.events import record_event
from apps.orders.lifecycle import close_if_expired, consume_stock
from apps.orders.models import Order, OrderEvent
from common.exceptions import BusinessError

from .models import PaymentAttempt

RESULT_VALUES = tuple(PaymentAttempt.Result.values)


def fingerprint_of(*, result: str, note: str = "") -> str:
    """请求指纹：同一幂等键下「结果是否一致」的判据。

    只取影响副作用的字段。``amount`` 不在其中——它本来就不允许由请求指定。
    """
    payload = {"result": result, "note": note or ""}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _replay(existing: PaymentAttempt, fingerprint: str) -> tuple[PaymentAttempt, bool]:
    if existing.request_fingerprint and existing.request_fingerprint != fingerprint:
        raise BusinessError(
            "IDEMPOTENCY_CONFLICT",
            "同一幂等键的模拟结果与首次提交不一致，请更换幂等键后重试",
            status.HTTP_409_CONFLICT,
            fields={"idempotency_key": existing.idempotency_key or ""},
        )
    return existing, True


def mock_payment(
    user,
    order_no: str,
    *,
    result: str,
    idempotency_key: str | None = None,
    note: str = "",
) -> tuple[PaymentAttempt, bool]:
    """发起一次模拟支付，返回 ``(流水, 是否为幂等重放)``。"""
    key = (idempotency_key or "").strip() or None
    if key is None:
        raise BusinessError(
            "IDEMPOTENCY_KEY_REQUIRED",
            "支付请求必须携带 Idempotency-Key 请求头",
            status.HTTP_400_BAD_REQUEST,
        )
    if result not in RESULT_VALUES:
        # 正常路径由序列化器拦截；这里再挡一次，防止服务层被绕过。
        raise BusinessError(
            "INVALID_PAYMENT_RESULT",
            f"不支持的模拟结果：{result}",
            status.HTTP_400_BAD_REQUEST,
            fields={"result": result},
        )

    fingerprint = fingerprint_of(result=result, note=note)

    # 快路径：已有同键流水直接重放，不碰订单与库存。
    existing = (
        PaymentAttempt.objects.select_related("order")
        .filter(order__user=user, order__order_no=order_no, idempotency_key=key)
        .first()
    )
    if existing is not None:
        return _replay(existing, fingerprint)

    try:
        with transaction.atomic():
            attempt = _attempt_locked(
                user,
                order_no=order_no,
                result=result,
                key=key,
                fingerprint=fingerprint,
                note=note,
            )
    except IntegrityError:
        # 只有「同键并发」可以自愈：唯一索引冲突说明另一线程已写入流水。
        # 其他完整性错误（如成功流水唯一约束被两次成功撞到）必须原样抛出。
        existing = (
            PaymentAttempt.objects.select_related("order")
            .filter(order__user=user, order__order_no=order_no, idempotency_key=key)
            .first()
        )
        if existing is None:
            raise
        return _replay(existing, fingerprint)

    if attempt is None:
        # 到期关闭必须**先提交**再报错，否则 409 会把「就地关闭」一起回滚掉，
        # 订单又变回待支付，白做一次迁移。
        raise BusinessError(
            "ORDER_EXPIRED",
            "订单已超过支付时限并被关闭，请重新下单",
            status.HTTP_409_CONFLICT,
            fields={"status": Order.Status.CLOSED},
        )
    return attempt, False


def _attempt_locked(
    user,
    *,
    order_no: str,
    result: str,
    key: str,
    fingerprint: str,
    note: str,
) -> PaymentAttempt | None:
    """持锁写入一次尝试；返回 ``None`` 表示订单已到期、已就地关闭（无流水）。"""
    order = Order.objects.select_for_update().filter(user=user, order_no=order_no).first()
    if order is None:
        # 他人订单与不存在的订单同样 404，不泄露单号存在性。
        raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND)

    if order.status != Order.Status.PENDING_PAYMENT:
        raise BusinessError(
            "ORDER_NOT_PAYABLE",
            f"订单当前状态为「{order.get_status_display()}」，不能发起模拟支付",
            status.HTTP_409_CONFLICT,
            fields={"status": order.status},
        )

    now = timezone.now()
    if close_if_expired(order, now=now, trigger="payment"):
        return None

    if result == PaymentAttempt.Result.SUCCESS:
        updated = Order.objects.filter(
            pk=order.pk, status=Order.Status.PENDING_PAYMENT
        ).update(status=Order.Status.PAID, paid_at=now)
        if updated != 1:  # 已持行锁，理论上不可达；仍按「不可支付」拒绝而不是继续扣库存。
            raise BusinessError(
                "ORDER_NOT_PAYABLE",
                "订单状态已变化，不能发起模拟支付",
                status.HTTP_409_CONFLICT,
            )
        # 支付成功才动总量；顺序固定为「先状态、后库存、再核销券」，与取消/关闭对称。
        consume_stock(order)
        redeemed = redeem_coupon_for_order(order)
        if order.coupon_no and not redeemed:
            # 有券快照却找不到锁定中的券：宁可整笔回滚，也不让券被重复使用。
            raise BusinessError(
                "COUPON_STATE_INVALID",
                "优惠券状态异常，无法完成核销",
                status.HTTP_409_CONFLICT,
            )
        order.refresh_from_db()
        attempt = PaymentAttempt.objects.create(
            order=order,
            result=result,
            amount=order.payable_amount,
            idempotency_key=key,
            request_fingerprint=fingerprint,
            note=note,
            unique_success_order=order,
        )
        record_event(
            order,
            OrderEvent.Type.PAID,
            from_status=Order.Status.PENDING_PAYMENT,
            source=OrderEvent.Source.USER,
            payload={"attempt_no": attempt.attempt_no, "amount": str(order.payable_amount)},
        )
        return attempt

    # failed / cancelled：订单保持待支付，库存分毫不差，只留一条流水。
    attempt = PaymentAttempt.objects.create(
        order=order,
        result=result,
        amount=order.payable_amount,
        idempotency_key=key,
        request_fingerprint=fingerprint,
        note=note,
    )
    return attempt
