"""源事件 → 通知内容（I07-T02）。

把两张源事件表（``orders.OrderEvent`` / ``coupons.CouponEvent``）翻译成
「谁、看到什么标题、点进哪里」。这里是唯一的映射点：

* 事件键（``order:<订单号>:<类型>`` / ``coupon:<券号>:claimed``）也定在这里，
  Outbox 与 Notification 都用它去重，源事件表自己的 ``event_key`` 不动；
* 未登记的事件类型抛 ``ValueError``，由消费者记成 ``failed`` 交人工排查，
  而不是静默跳过（静默跳过会让「事件覆盖」变成一句空话）。
"""
from __future__ import annotations

from apps.coupons.models import CouponEvent
from apps.orders.models import OrderEvent
from apps.support.models import Message

from .models import Notification, NotificationOutbox

# 订单事件：类型 → (标题, 正文模板)。正文只拼订单号，不放金额，
# 避免「下单时的应付」与「此刻的应付」两套口径并存。
ORDER_MESSAGES = {
    OrderEvent.Type.CREATED: ("订单已创建", "订单 {order_no} 已创建，请尽快完成支付。"),
    OrderEvent.Type.PAID: ("支付成功", "订单 {order_no} 已支付成功，我们会尽快发货。"),
    OrderEvent.Type.CANCELLED: ("订单已取消", "订单 {order_no} 已取消，占用的库存已释放。"),
    OrderEvent.Type.CLOSED: ("订单已关闭", "订单 {order_no} 因超时未支付已关闭。"),
    OrderEvent.Type.SHIPPED: ("订单已发货", "订单 {order_no} 已发货，请注意查收。"),
    OrderEvent.Type.COMPLETED: ("订单已完成", "订单 {order_no} 已完成，感谢您的购买。"),
}

UNKNOWN_EVENT = "未登记的源事件类型：{event_type}"


def order_event_key(order_no: str, event_type: str) -> str:
    return f"order:{order_no}:{event_type}"


def coupon_event_key(coupon_no: str, event_type: str = CouponEvent.Type.CLAIMED) -> str:
    return f"coupon:{coupon_no}:{event_type}"


def conversation_event_key(conversation_id: int, message_id: int) -> str:
    """一条客服回复一个键：重放同一条消息永远只有一条通知。"""
    return f"conversation:{conversation_id}:message:{message_id}"


def order_notification(event: OrderEvent) -> dict:
    """把一条订单事件翻译成 Notification 的字段。"""
    message = ORDER_MESSAGES.get(event.event_type)
    if message is None:
        raise ValueError(UNKNOWN_EVENT.format(event_type=event.event_type))
    title, body = message
    order = event.order
    return {
        "user": order.user,
        "event_key": order_event_key(order.order_no, event.event_type),
        "category": Notification.Category.ORDER,
        "title": title,
        "body": body.format(order_no=order.order_no),
        "link": f"/orders/{order.order_no}",
        "order_no": order.order_no,
        "coupon_no": "",
    }


def coupon_notification(event: CouponEvent) -> dict:
    """把一条领券事件翻译成 Notification 的字段（跳转固定到领券中心）。"""
    coupon = event.coupon
    return {
        "user": coupon.user,
        "event_key": coupon_event_key(coupon.coupon_no, event.event_type),
        "category": Notification.Category.COUPON,
        "title": "优惠券已到账",
        "body": (
            f"优惠券「{coupon.template.name}」已放入您的卡包，"
            f"有效期至 {coupon.valid_until:%Y-%m-%d}。"
        ),
        "link": "/coupons",
        "order_no": "",
        "coupon_no": coupon.coupon_no,
    }


def conversation_notification(message: Message) -> dict:
    """把一条客服回复翻译成通知：只提示「有一条新回复」，不放消息全文。

    正文里刻意不出现聊天内容：通知列表可能被旁人看到，且消息本身可以很长；
    用户点进去再看全文，跳转固定到该会话。
    """
    conversation = message.conversation
    return {
        "user": conversation.user,
        "event_key": conversation_event_key(conversation.pk, message.pk),
        "category": Notification.Category.SUPPORT,
        "title": "客服回复",
        "body": (
            f"订单 {conversation.order.order_no} 的客服会话有一条新回复，请查看。"
        ),
        "link": f"/conversations/{conversation.pk}",
        "order_no": conversation.order.order_no,
        "coupon_no": "",
    }


def build_notification(outbox: NotificationOutbox) -> dict:
    """按 Outbox 的来源行重新读源事件并生成通知字段。

    重新读而不是把内容存在 Outbox 里：Outbox 只保存「哪条事件该投递」，
    内容以源事件为准，避免两处正文各自漂移。
    """
    if outbox.source_type == NotificationOutbox.Source.ORDER:
        event = (
            OrderEvent.objects.select_related("order__user")
            .filter(pk=outbox.source_id)
            .first()
        )
        if event is None:
            raise ValueError("源订单事件不存在")
        return order_notification(event)

    if outbox.source_type == NotificationOutbox.Source.COUPON:
        event = (
            CouponEvent.objects.select_related("coupon__user", "coupon__template")
            .filter(pk=outbox.source_id)
            .first()
        )
        if event is None:
            raise ValueError("源领券事件不存在")
        return coupon_notification(event)

    if outbox.source_type == NotificationOutbox.Source.CONVERSATION:
        message = (
            Message.objects.select_related("conversation__user", "conversation__order")
            .filter(pk=outbox.source_id)
            .first()
        )
        if message is None:
            raise ValueError("源客服消息不存在")
        if message.sender_role != Message.SenderRole.AGENT:
            # 入队时就只收客服消息；这里再判一次，防止人工改库后误发。
            raise ValueError("只有客服回复才生成通知")
        return conversation_notification(message)

    raise ValueError(f"未登记的投递来源：{outbox.source_type}")
