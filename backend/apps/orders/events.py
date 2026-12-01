"""订单事件写入（I04-T05）。

**只在会改动订单状态的事务里调用**，并且只在状态真的迁移成功之后调用：
唯一键 ``event_key`` 由「订单号 + 事件类型」确定性推导，因此

* 重试 / 双进程扫批 撞到唯一约束会让整笔事务回滚，库里不会出现第二条同一事件；
* 反过来，如果状态没迁移（订单已被别人改掉），就不能调本函数，否则会凭空多一条日志。
"""
from __future__ import annotations

from .models import Order, OrderEvent


def event_key_for(order: Order, event_type: str) -> str:
    """确定性事件键：同一订单的同一类事件只允许存在一条。"""
    return f"{order.order_no}:{event_type}"


def record_event(
    order: Order,
    event_type: str,
    *,
    from_status: str = "",
    source: str = OrderEvent.Source.SYSTEM,
    payload: dict | None = None,
) -> OrderEvent:
    """在当前事务里记一条订单事件。

    不吞 ``IntegrityError``：撞唯一键说明调用方重复记了同一事件，这是代码缺陷，
    应该让整个事务失败暴露出来，而不是留一条「看起来成功」的订单。
    """
    return OrderEvent.objects.create(
        order=order,
        event_key=event_key_for(order, event_type),
        event_type=event_type,
        from_status=from_status,
        to_status=order.status,
        source=source,
        payload=payload or {},
    )
