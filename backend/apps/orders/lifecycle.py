"""订单状态流转（I04-T04 取消/超时；I05-T03 发货/确认收货）。

四条状态边：

* ``pending_payment -> cancelled``：用户主动取消（:func:`cancel_order`）；
* ``pending_payment -> closed``：超过支付时限，由定时任务关闭（:func:`close_expired_orders`）；
* ``paid -> shipped``：运营模拟发货（:func:`ship_order`）；
* ``shipped -> completed``：用户确认收货（:func:`confirm_receipt`）。

取消/关闭两条边必须做同一件危险的事——**把占用的库存还回去**。还两次就等于凭空多出
库存，而且会被下一次下单当成真实可用量卖出去。所以「只释放一次」不是优化，
是正确性要求，靠三层叠加保证：

1. 状态条件是更新语句的一部分：``filter(pk=..., status=pending_payment).update(...)``，
   受影响行数为 0 就说明别人已经迁出，本次**不得**释放；
2. 整个动作在一个事务里，且先锁订单行；
3. 定时任务用 ``skip_locked``，两个进程同时跑时抢不到同一单。

发货/收货不动库存（货在支付成功时已出库），但要留两层痕迹：``OrderEvent`` 是订单
状态日志（谁把单从哪个状态推到哪个状态），``AuditLog`` 是可检索的操作审计（操作人、
请求 ID、变更前后）。两者与原事务同提交、同回滚，不允许「状态变了却没日志」。

为什么释放写成 ``Greatest(F - N, 0)``：SKU 上有 ``stock_reserved <= stock_total``
的 CHECK，正常路径不会为负；但历史数据被手工改坏时，不该让清理任务整批失败。
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import F, IntegerField, Value
from django.db.models.functions import Greatest
from django.utils import timezone
from rest_framework import status

from apps.accounts.audit import record_audit
from apps.catalog.models import SKU
from apps.coupons.services import release_coupon_for_order
from common.exceptions import BusinessError

from .events import record_event
from .models import Order, OrderEvent

# 取消原因最长 120（与 ``Order.cancel_reason`` 的 max_length 一致），超长截断而不是报错。
REASON_MAX_LENGTH = 120
# 发货备注沿用同一上限：它是给人看的留痕，不承载业务字段。
NOTE_MAX_LENGTH = 120


def _order_stock_totals(order: Order) -> dict[int, int]:
    """按 SKU 汇总订单件数；SKU 已删除（``SET_NULL``）的行没有可动库存，跳过。"""
    totals: dict[int, int] = {}
    for sku_id, quantity in order.items.values_list("sku_id", "quantity"):
        if sku_id is None:
            continue
        totals[sku_id] = totals.get(sku_id, 0) + int(quantity)
    return totals


def _lock_skus(pks: list[int]) -> None:
    """按主键升序锁 SKU：与下单事务同一顺序，避免交叉加锁死锁。"""
    if pks:
        list(SKU.objects.select_for_update().filter(pk__in=pks).order_by("pk"))


def _release_stock(order: Order) -> None:
    """按订单项把占用还回去（取消 / 超时）。

    调用方必须已经用条件更新把订单从 ``pending_payment`` 迁出——本函数不做
    「是否该释放」的判断，只负责正确地加回去，避免出现两处各自判断的漏洞。
    """
    totals = _order_stock_totals(order)

    pks = sorted(totals)
    if not pks:
        return
    _lock_skus(pks)
    for pk in pks:
        SKU.objects.filter(pk=pk).update(
            stock_reserved=Greatest(
                F("stock_reserved") - Value(totals[pk]), Value(0), output_field=IntegerField()
            )
        )


def consume_stock(order: Order) -> None:
    """支付成功：占用转出库，``stock_total`` 与 ``stock_reserved`` **同时**减。

    与 :func:`_release_stock` 的关键区别：取消/超时只减 reserved（货还在库房），
    支付成功必须把 total 也减掉，否则总量虚高，下一次下单会把它当真实可售卖出去。

    调用方必须已持有订单行锁、且已把状态从 ``pending_payment`` 迁到 ``paid``。
    """
    totals = _order_stock_totals(order)

    pks = sorted(totals)
    if not pks:
        return
    _lock_skus(pks)
    for pk in pks:
        SKU.objects.filter(pk=pk).update(
            stock_reserved=Greatest(
                F("stock_reserved") - Value(totals[pk]), Value(0), output_field=IntegerField()
            ),
            stock_total=Greatest(
                F("stock_total") - Value(totals[pk]), Value(0), output_field=IntegerField()
            ),
        )


def _move_out_of_pending(order: Order, *, to_status: str, **fields) -> bool:
    """把订单从 ``pending_payment`` 原子迁出；返回是否由本次调用完成迁移。"""
    updated = Order.objects.filter(pk=order.pk, status=Order.Status.PENDING_PAYMENT).update(
        status=to_status, **fields
    )
    return updated == 1


def cancel_order(user, order_no: str, *, reason: str = "") -> tuple[Order, bool]:
    """用户取消待支付订单，返回 ``(订单, 本次是否真的释放了库存)``。

    重复取消是幂等的：第二次返回同一订单、``False``，库存不会被还第二次。
    已关闭（超时）的订单不能取消——它已经不是「等待支付」的状态了。
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(user=user, order_no=order_no).first()
        if order is None:
            # 别人的订单与不存在的订单同样 404：不泄露「这个单号存在但不属于你」。
            raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND)
        if order.status == Order.Status.CANCELLED:
            return order, False
        if order.status != Order.Status.PENDING_PAYMENT:
            raise BusinessError(
                "ORDER_NOT_CANCELLABLE",
                f"订单当前状态为「{order.get_status_display()}」，无法取消",
                status.HTTP_409_CONFLICT,
            )

        moved = _move_out_of_pending(
            order,
            to_status=Order.Status.CANCELLED,
            cancelled_at=timezone.now(),
            cancel_reason=(reason or "")[:REASON_MAX_LENGTH],
        )
        if not moved:
            # 拿到行锁后仍被别人改掉（理论上不会），按已处理对待，绝不重复释放。
            order.refresh_from_db()
            return order, False

        _release_stock(order)
        # 与库存同事务释放券：未过期回 unused、已过期回 expired，只释放一次。
        release_coupon_for_order(order)
        order.refresh_from_db()
        # 只有这里（状态确实由本次迁移）才记事件，重复取消不会多出一条。
        record_event(
            order,
            OrderEvent.Type.CANCELLED,
            from_status=Order.Status.PENDING_PAYMENT,
            source=OrderEvent.Source.USER,
            payload={"reason": order.cancel_reason},
        )
        return order, True


def _require_operator(operator) -> None:
    """服务层兜底：视图已用权限类拦截，这里再挡一次，防止绕过 HTTP 层直接调用。"""
    if not getattr(operator, "is_operator", False):
        raise BusinessError(
            "FORBIDDEN",
            "需要运营权限",
            status.HTTP_403_FORBIDDEN,
        )


def ship_order(operator, order_no: str, *, note: str = "", request_id: str = "") -> tuple[Order, bool]:
    """运营模拟发货：``paid -> shipped``，返回 ``(订单, 本次是否真的迁移)``。

    只允许从 ``paid`` 出发。重复发货（已是 ``shipped``）幂等返回 ``False``，不追加
    第二条事件/审计——与 ``cancel_order`` 重复取消同口径。其余状态（含 ``completed``）
    返回 409：它们不是「等待发货」，重发只会污染状态日志。

    本操作**不动库存**：支付成功时已把件数从 ``stock_total`` / ``stock_reserved`` 转出，
    发货只是履约状态推进。I05 明确不做物流单号与承运商接口，``note`` 仅为留痕。
    """
    _require_operator(operator)
    reason_note = (note or "")[:NOTE_MAX_LENGTH]

    with transaction.atomic():
        order = Order.objects.select_for_update().filter(order_no=order_no).first()
        if order is None:
            raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND)
        if order.status == Order.Status.SHIPPED:
            return order, False
        if order.status != Order.Status.PAID:
            raise BusinessError(
                "ORDER_NOT_SHIPPABLE",
                f"订单当前状态为「{order.get_status_display()}」，不能发货",
                status.HTTP_409_CONFLICT,
                fields={"status": order.status},
            )

        now = timezone.now()
        updated = Order.objects.filter(pk=order.pk, status=Order.Status.PAID).update(
            status=Order.Status.SHIPPED, shipped_at=now
        )
        if updated != 1:  # 已持行锁，理论上不可达；按「已被处理」返回而不是重复记事件。
            order.refresh_from_db()
            return order, False

        order.refresh_from_db()
        record_event(
            order,
            OrderEvent.Type.SHIPPED,
            from_status=Order.Status.PAID,
            source=OrderEvent.Source.OPERATOR,
            payload={
                "operator_id": str(operator.pk),
                "operator": getattr(operator, "username", ""),
                "note": reason_note,
            },
        )
        record_audit(
            actor=operator,
            action="order.ship",
            resource_type="order",
            resource_id=order.order_no,
            request_id=request_id,
            changes={
                "status": {"from": Order.Status.PAID, "to": Order.Status.SHIPPED},
                "note": reason_note,
            },
        )
        return order, True


def confirm_receipt(user, order_no: str, *, request_id: str = "") -> tuple[Order, bool]:
    """用户确认收货：``shipped -> completed``，返回 ``(订单, 本次是否真的迁移)``。

    查询条件里带 ``user``：他人订单与不存在的订单同样 404，不泄露单号存在性。
    重复确认（已是 ``completed``）幂等返回 ``False``；未发货（``pending_payment`` /
    ``paid``）或已取消/关闭返回 409——收货不是「把状态往前推一步」的模糊操作，
    没有发货就没有收货。
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(user=user, order_no=order_no).first()
        if order is None:
            raise BusinessError("ORDER_NOT_FOUND", "订单不存在", status.HTTP_404_NOT_FOUND)
        if order.status == Order.Status.COMPLETED:
            return order, False
        if order.status != Order.Status.SHIPPED:
            raise BusinessError(
                "ORDER_NOT_CONFIRMABLE",
                f"订单当前状态为「{order.get_status_display()}」，不能确认收货",
                status.HTTP_409_CONFLICT,
                fields={"status": order.status},
            )

        now = timezone.now()
        updated = Order.objects.filter(pk=order.pk, status=Order.Status.SHIPPED).update(
            status=Order.Status.COMPLETED, completed_at=now
        )
        if updated != 1:  # 已持行锁，理论上不可达；不重复记事件。
            order.refresh_from_db()
            return order, False

        order.refresh_from_db()
        record_event(
            order,
            OrderEvent.Type.COMPLETED,
            from_status=Order.Status.SHIPPED,
            source=OrderEvent.Source.USER,
            payload={"confirmed_by": str(user.pk)},
        )
        record_audit(
            actor=user,
            action="order.confirm_receipt",
            resource_type="order",
            resource_id=order.order_no,
            request_id=request_id,
            changes={"status": {"from": Order.Status.SHIPPED, "to": Order.Status.COMPLETED}},
        )
        return order, True


def expired_order_ids(*, now=None, limit: int = 100) -> list[int]:
    """查出已过期但仍是待支付的订单主键（不加锁，用于 ``--dry-run`` 与取批次）。"""
    moment = now or timezone.now()
    return list(
        Order.objects.filter(
            status=Order.Status.PENDING_PAYMENT,
            expires_at__isnull=False,
            expires_at__lte=moment,
        )
        .order_by("expires_at", "pk")
        .values_list("pk", flat=True)[:limit]
    )


def count_expired_orders(*, now=None) -> int:
    """统计待关闭的订单数，不修改任何数据。"""
    moment = now or timezone.now()
    return Order.objects.filter(
        status=Order.Status.PENDING_PAYMENT,
        expires_at__isnull=False,
        expires_at__lte=moment,
    ).count()


def close_if_expired(order: Order, *, now=None, trigger: str = "scheduler") -> bool:
    """把「已过支付时限」的待支付订单关闭并释放库存；返回是否由本次调用关闭。

    调用方必须**已持有该订单的行锁**（:func:`_close_batch` 与支付路径都满足）。
    这是「到期即不可支付」的落地方式：即使定时任务没跑，支付请求也会就地关闭，
    而不是让用户钻到 30 分钟之后的空档把单付掉。
    """
    moment = now or timezone.now()
    if order.status != Order.Status.PENDING_PAYMENT:
        return False
    if order.expires_at is None or order.expires_at > moment:
        return False
    if not _move_out_of_pending(order, to_status=Order.Status.CLOSED, closed_at=moment):
        return False
    _release_stock(order)
    release_coupon_for_order(order)
    order.refresh_from_db()
    record_event(
        order,
        OrderEvent.Type.CLOSED,
        from_status=Order.Status.PENDING_PAYMENT,
        source=OrderEvent.Source.SYSTEM,
        payload={
            "expires_at": None if order.expires_at is None else order.expires_at.isoformat(),
            "trigger": trigger,
        },
    )
    return True


def _close_batch(*, now, ids: list[int]) -> int:
    """关闭一批订单；抢不到行锁的（别的进程正在处理）直接跳过。"""
    closed = 0
    with transaction.atomic():
        locked = (
            Order.objects.select_for_update(skip_locked=True)
            .filter(pk__in=ids, status=Order.Status.PENDING_PAYMENT)
            .order_by("pk")
        )
        for order in locked:
            if close_if_expired(order, now=now):
                closed += 1
    return closed


def close_expired_orders(*, now=None, batch_size: int = 100, max_batches: int = 50) -> int:
    """关闭所有已过支付时限的待支付订单，返回本次真正关闭的单数。

    「进程重启后继续清理」是天然的：判断依据是库里的 ``expires_at``，不是内存计时器，
    新进程起来读到的就是同一批待办。分批提交而不是一个大事务，避免长时间持锁。
    """
    if batch_size <= 0:
        raise ValueError("batch_size 必须为正整数")
    moment = now or timezone.now()
    total = 0
    for _ in range(max_batches):
        ids = expired_order_ids(now=moment, limit=batch_size)
        if not ids:
            break
        closed = _close_batch(now=moment, ids=ids)
        total += closed
        if len(ids) < batch_size:
            break
        if closed == 0:
            # 整批都没抢到：说明有别的进程正在处理，本轮到此为止，别空转。
            break
    return total
