"""通知服务：入队、抢占、投递、退避、恢复，以及已读（I07-T01 / T03）。

状态机只有一处：``NotificationOutbox.status``

    pending --抢占--> processing --成功--> done
       ^                   |
       |                   +--失败且 attempts < 11--> pending（带退避时间）
       |                   +--失败且 attempts = 11--> failed
       +--僵死回收（processing 超过 5 分钟且没有结果）--+

三条硬口径：

1. **只消费切点之后的事件**：``source_id > NotificationCutoff`` 才入队；
   切点缺失时直接抛错，绝不退化成「全量补发历史通知」。
2. **幂等**：Outbox ``event_key`` 唯一 + ``(source_type, source_id)`` 唯一 +
   Notification ``event_key`` 唯一。删除 Outbox 重新消费、进程中断后重跑，
   都仍然只有一条通知。
3. **重试上限**：首次尝试 + 10 次重试 = 最多 11 次尝试；退避
   ``min(30 × 2^(n-1), 1800)`` 秒，n 为失败时的已尝试次数。
"""
from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import status

from apps.coupons.models import CouponEvent
from apps.orders.models import OrderEvent
from apps.support.models import Message
from common.exceptions import BusinessError

from .events import (
    build_notification,
    conversation_event_key,
    coupon_event_key,
    order_event_key,
)
from .models import Notification, NotificationCutoff, NotificationOutbox

BASE_BACKOFF_SECONDS = 30
MAX_BACKOFF_SECONDS = 1800
MAX_ATTEMPTS = 11  # 首次 + 10 次重试
STALE_SECONDS = 300


class CutoffMissing(RuntimeError):
    """切点缺失：消费者拒绝运行，避免把全部历史事件补发成通知。"""


def get_cutoff() -> NotificationCutoff:
    cutoff = NotificationCutoff.objects.order_by("pk").first()
    if cutoff is None:
        raise CutoffMissing("通知发布切点缺失（notifications_cutoff 为空）")
    return cutoff


def backoff_seconds(attempts: int) -> int:
    """第 ``attempts`` 次尝试失败后的等待秒数（attempts >= 1）。"""
    return min(BASE_BACKOFF_SECONDS * (2 ** (attempts - 1)), MAX_BACKOFF_SECONDS)


# --- 入队 -----------------------------------------------------------------
def _enqueue(spec: dict, now) -> bool:
    """按 ``(source_type, source_id)`` 幂等入队；返回是否新建。"""
    try:
        with transaction.atomic():
            NotificationOutbox.objects.create(
                source_type=spec["source_type"],
                source_id=spec["source_id"],
                event_key=spec["event_key"],
                user_id=spec["user_id"],
                status=NotificationOutbox.Status.PENDING,
                next_attempt_at=now,
                is_replay=spec.get("is_replay", False),
            )
        return True
    except IntegrityError:
        # 并发扫描或人工重放撞唯一键：这一条已经在队列里，跳过即可。
        return False


def _pending_events(model, cutoff_id: int, source_type: str, batch_size: int, *, only=None):
    """切点之后、且还没有投递任务的源事件（升序取一批）。

    ``only`` 是额外的过滤条件（客服回复只取 ``sender_role=agent`` 的消息）。
    把过滤放在这里而不是取完再筛，批次上限才不会被「不该通知的源事件」吃掉。

    用 ``NOT EXISTS`` 而不是「扫描游标」有两个原因：

    * **不会饿死**：无论事件多老，只要没有 Outbox 行就会被选中，
      不受「前一批 100 条已入队、后面的永远轮不到」影响；
    * **自愈**：Outbox 行被误删后下一轮会重新入队（幂等，通知不会重复）；
      而游标一旦越过这些 ID 就再也回不来。

    代价是每轮都要在切点之后的 ID 区间上做一次反连接。``(source_type, source_id)``
    唯一索引让每行只是一次索引探测，本项目量级（万级以内）可接受；
    若事件量再上两个数量级，应改为带提交水位的方式或 CDC。
    """
    existing = NotificationOutbox.objects.filter(
        source_type=source_type, source_id=OuterRef("pk")
    )
    queryset = model.objects.filter(id__gt=cutoff_id)
    if only is not None:
        queryset = queryset.filter(**only)
    return list(
        queryset.annotate(_queued=Exists(existing))
        .filter(_queued=False)
        .order_by("id")[:batch_size]
    )


def enqueue_new_events(*, now=None, batch_size: int = 100) -> dict:
    """把切点之后、尚未入队的源事件放进 Outbox；不生成通知。"""
    cutoff = get_cutoff()
    now = now or timezone.now()
    stats = {"scanned": 0, "enqueued": 0}

    orders = _pending_events(
        OrderEvent, cutoff.order_event_max_id, NotificationOutbox.Source.ORDER, batch_size
    )
    for event in orders:
        stats["scanned"] += 1
        spec = {
            "source_type": NotificationOutbox.Source.ORDER,
            "source_id": event.pk,
            "event_key": order_event_key(event.order.order_no, event.event_type),
            "user_id": event.order.user_id,
        }
        stats["enqueued"] += int(_enqueue(spec, now))

    coupons = _pending_events(
        CouponEvent, cutoff.coupon_event_max_id, NotificationOutbox.Source.COUPON, batch_size
    )
    for event in coupons:
        stats["scanned"] += 1
        spec = {
            "source_type": NotificationOutbox.Source.COUPON,
            "source_id": event.pk,
            "event_key": coupon_event_key(event.coupon.coupon_no, event.event_type),
            "user_id": event.coupon.user_id,
        }
        stats["enqueued"] += int(_enqueue(spec, now))

    # 客服回复：只把 agent 发的消息入队，用户自己发的消息不产生通知。
    messages = _pending_events(
        Message,
        cutoff.message_max_id,
        NotificationOutbox.Source.CONVERSATION,
        batch_size,
        only={"sender_role": Message.SenderRole.AGENT},
    )
    for message in messages:
        stats["scanned"] += 1
        spec = {
            "source_type": NotificationOutbox.Source.CONVERSATION,
            "source_id": message.pk,
            "event_key": conversation_event_key(
                message.conversation_id, message.pk
            ),
            "user_id": message.conversation.user_id,
        }
        stats["enqueued"] += int(_enqueue(spec, now))

    return stats


def enqueue_replay(
    *, source: str, from_id: int, to_id: int, now=None, batch_size: int = 500
) -> dict:
    """人工重放一段 ID 区间的事件：**绕过发布切点**，但仍走同一套幂等入队。

    * 只处理 ``source_id`` 在 ``[from_id, to_id]`` 内的源事件；
    * 已经入队过的事件（Outbox 行还在）会被唯一键挡下，``enqueued`` 为 0，
      因此重复执行同一区间不会长出重复通知；
    * 新建的行标 ``is_replay=True``，便于在库里区分「人工重放」与「上线后自动消费」；
    * **不**改动切点，``consume`` 之后照常只扫切点之后的新事件。

    这是部署演示用的显式动作：必须带区间与 ``--confirm``，不存在「重放全部历史」的入口。
    """
    if source not in (
        NotificationOutbox.Source.ORDER,
        NotificationOutbox.Source.COUPON,
        NotificationOutbox.Source.CONVERSATION,
    ):
        raise ValueError(f"未知的事件来源：{source}")
    if from_id < 1 or to_id < from_id:
        raise ValueError("重放区间必须满足 1 <= from_id <= to_id")

    now = now or timezone.now()
    stats = {"scanned": 0, "enqueued": 0}

    if source == NotificationOutbox.Source.CONVERSATION:
        # 重放同样只收客服回复：用户自己的消息永远不产生通知。
        messages = list(
            Message.objects.filter(
                id__range=(from_id, to_id),
                sender_role=Message.SenderRole.AGENT,
            )
            .select_related("conversation")
            .order_by("id")[:batch_size]
        )
        for message in messages:
            stats["scanned"] += 1
            spec = {
                "source_type": NotificationOutbox.Source.CONVERSATION,
                "source_id": message.pk,
                "event_key": conversation_event_key(
                    message.conversation_id, message.pk
                ),
                "user_id": message.conversation.user_id,
                "is_replay": True,
            }
            stats["enqueued"] += int(_enqueue(spec, now))
        return stats

    if source == NotificationOutbox.Source.ORDER:
        events = list(
            OrderEvent.objects.filter(id__range=(from_id, to_id))
            .select_related("order")
            .order_by("id")[:batch_size]
        )
        for event in events:
            stats["scanned"] += 1
            spec = {
                "source_type": NotificationOutbox.Source.ORDER,
                "source_id": event.pk,
                "event_key": order_event_key(event.order.order_no, event.event_type),
                "user_id": event.order.user_id,
                "is_replay": True,
            }
            stats["enqueued"] += int(_enqueue(spec, now))
    else:
        events = list(
            CouponEvent.objects.filter(id__range=(from_id, to_id))
            .select_related("coupon")
            .order_by("id")[:batch_size]
        )
        for event in events:
            stats["scanned"] += 1
            spec = {
                "source_type": NotificationOutbox.Source.COUPON,
                "source_id": event.pk,
                "event_key": coupon_event_key(event.coupon.coupon_no, event.event_type),
                "user_id": event.coupon.user_id,
                "is_replay": True,
            }
            stats["enqueued"] += int(_enqueue(spec, now))

    return stats


# --- 处理 -----------------------------------------------------------------
def recover_stale(*, now=None) -> int:
    """把僵死的 ``processing`` 收回 ``pending``（进程被 kill 后没有后续动作）。"""
    now = now or timezone.now()
    threshold = now - timedelta(seconds=STALE_SECONDS)
    return (
        NotificationOutbox.objects.filter(status=NotificationOutbox.Status.PROCESSING)
        .filter(Q(locked_at__isnull=True) | Q(locked_at__lt=threshold))
        .update(status=NotificationOutbox.Status.PENDING, locked_at=None)
    )


def claim_due(*, now=None, batch_size: int = 100) -> list[NotificationOutbox]:
    """逐行条件更新抢占到期任务；只有更新成功的调用方拥有该行。"""
    now = now or timezone.now()
    ids = list(
        NotificationOutbox.objects.filter(
            status=NotificationOutbox.Status.PENDING, next_attempt_at__lte=now
        )
        .order_by("id")
        .values_list("id", flat=True)[:batch_size]
    )
    claimed: list[int] = []
    for pk in ids:
        updated = NotificationOutbox.objects.filter(
            pk=pk,
            status=NotificationOutbox.Status.PENDING,
            next_attempt_at__lte=now,
        ).update(status=NotificationOutbox.Status.PROCESSING, locked_at=now)
        if updated == 1:
            claimed.append(pk)
    return list(NotificationOutbox.objects.filter(pk__in=claimed).order_by("id"))


def _settle(outbox: NotificationOutbox, *, now, error: str = "") -> str:
    """写回任务结果；返回 ``done`` / ``retried`` / ``failed`` / ``skipped``。"""
    attempts = outbox.attempts + 1
    if error and attempts < MAX_ATTEMPTS:
        fields = {
            "status": NotificationOutbox.Status.PENDING,
            "attempts": attempts,
            "next_attempt_at": now + timedelta(seconds=backoff_seconds(attempts)),
            "locked_at": None,
            "last_error": error[:300],
        }
        outcome = "retried"
    elif error:
        fields = {
            "status": NotificationOutbox.Status.FAILED,
            "attempts": attempts,
            "locked_at": None,
            "last_error": error[:300],
            "processed_at": now,
        }
        outcome = "failed"
    else:
        fields = {
            "status": NotificationOutbox.Status.DONE,
            "attempts": attempts,
            "locked_at": None,
            "last_error": "",
            "processed_at": now,
        }
        outcome = "done"

    updated = NotificationOutbox.objects.filter(
        pk=outbox.pk, status=NotificationOutbox.Status.PROCESSING
    ).update(**fields)
    return outcome if updated == 1 else "skipped"


def deliver(outbox: NotificationOutbox, *, now=None) -> str:
    """为一条 Outbox 生成通知（撞唯一键视为成功），然后写回状态。"""
    now = now or timezone.now()
    try:
        spec = build_notification(outbox)
        user = spec.pop("user")
        event_key = spec.pop("event_key")
        Notification.objects.get_or_create(
            event_key=event_key, defaults={"user": user, **spec}
        )
        # 通知已存在也按成功处理：上一次可能已写通知但没来得及把状态改成 done。
    except Exception as exc:  # noqa: BLE001 - 陌生异常也要落 last_error，不能吞掉退出
        return _settle(outbox, now=now, error=f"{type(exc).__name__}: {exc}")
    return _settle(outbox, now=now)


def process_due(*, now=None, batch_size: int = 100, max_batches: int = 10) -> dict:
    """处理到期任务，直到没有可处理的行或达到批次上限。"""
    now = now or timezone.now()
    stats = {"done": 0, "retried": 0, "failed": 0, "skipped": 0, "batches": 0}
    for _ in range(max_batches):
        rows = claim_due(now=now, batch_size=batch_size)
        if not rows:
            break
        stats["batches"] += 1
        for row in rows:
            outcome = deliver(row, now=now)
            stats[outcome] += 1
    return stats


def consume(*, now=None, batch_size: int = 100, max_batches: int = 10) -> dict:
    """一次完整的消费：回收僵死 → 入队新事件 → 处理到期任务。"""
    now = now or timezone.now()
    get_cutoff()  # 切点缺失时在入队前就抛错
    recovered = recover_stale(now=now)
    enqueued = enqueue_new_events(now=now, batch_size=batch_size)
    processed = process_due(now=now, batch_size=batch_size, max_batches=max_batches)
    return {"recovered": recovered, **enqueued, **processed}


# --- 查询与已读（T03） -----------------------------------------------------
def unread_count(user) -> int:
    return Notification.objects.filter(user=user, read_at__isnull=True).count()


def list_for_user(user, *, is_read=None):
    queryset = Notification.objects.filter(user=user).order_by("-id")
    if is_read is True:
        queryset = queryset.filter(read_at__isnull=False)
    elif is_read is False:
        queryset = queryset.filter(read_at__isnull=True)
    return queryset


def parse_is_read(raw):
    """``?is_read=`` 只接受 true/false；其他值返回 400 而不是当成「全部」。"""
    if raw in (None, ""):
        return None
    lowered = str(raw).strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise BusinessError(
        "INVALID_NOTIFICATION_FILTER",
        "is_read 只接受 true 或 false",
        status.HTTP_400_BAD_REQUEST,
        fields={"is_read": str(raw)},
    )


def parse_through_id(raw) -> int:
    """批量已读的截止 ID 必须显式给出正整数，否则拒绝执行。"""
    try:
        value = int(str(raw))
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        raise BusinessError(
            "INVALID_THROUGH_ID",
            "through_id 必须是正整数（调用方当前列表的最大 ID）",
            status.HTTP_400_BAD_REQUEST,
            fields={"through_id": str(raw)},
        )
    return value


def mark_read(user, notification_id, *, now=None) -> tuple[Notification, bool]:
    """单条已读；重复已读 ``changed=False``，不刷新已读时间、不改未读数。"""
    notification = Notification.objects.filter(pk=notification_id, user=user).first()
    if notification is None:
        raise BusinessError(
            "NOTIFICATION_NOT_FOUND", "通知不存在", status.HTTP_404_NOT_FOUND
        )
    changed = (
        Notification.objects.filter(
            pk=notification.pk, user=user, read_at__isnull=True
        ).update(read_at=now or timezone.now())
        == 1
    )
    if changed:
        notification.refresh_from_db(fields=["read_at"])
    return notification, changed


def mark_all_read(user, through_id: int, *, now=None) -> int:
    """批量已读：只影响 ``id <= through_id``，并发新通知不受影响。"""
    return Notification.objects.filter(
        user=user, read_at__isnull=True, id__lte=through_id
    ).update(read_at=now or timezone.now())
