"""I07 人工复核脚本：L0 切点/表结构 + L1 Outbox 状态机 + L2 接口隔离与批量截止 + L3 负向实验。

把 `docs/acceptance/I07/index.md` 的复核步骤变成一条命令，输出 PASS/FAIL 表供项目所有者
对照判定。它不是 pytest：断言独立写在这里，L2/L3 的临时数据跑完**自清理**。

用法（任意目录）：

    backend\\.venv\\Scripts\\python.exe scripts\\accept-i07.py             # L0~L3
    backend\\.venv\\Scripts\\python.exe scripts\\accept-i07.py --read-only  # 只跑 L0/L1，不写库

退出码：0 全通过；1 存在失败项。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from apps.coupons.models import Coupon, CouponEvent, CouponTemplate  # noqa: E402
from apps.notifications.models import (  # noqa: E402
    Notification,
    NotificationCutoff,
    NotificationOutbox,
)
from apps.notifications.services import (  # noqa: E402
    CutoffMissing,
    MAX_ATTEMPTS,
    backoff_seconds,
    consume,
)
from apps.orders.models import Order, OrderEvent  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []
SUFFIX = uuid.uuid4().hex[:8]

if "testserver" not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "testserver"]


def record(check_id: str, ok: bool, detail: str) -> None:
    RESULTS.append((check_id, ok, detail))


def code_of(response) -> str:
    data = getattr(response, "data", None) or {}
    return (data.get("error") or {}).get("code", "")


def api(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=user)
    return client


# --- L0：切点与表结构（只读） ---------------------------------------------
def l0_checks() -> None:
    tables = set(connection.introspection.table_names())
    expected = {
        "notifications_notification",
        "notifications_outbox",
        "notifications_cutoff",
        "coupons_coupon_event",
    }
    missing = sorted(expected - tables)
    record("L0-1 四张新表存在", not missing, f"缺失={missing or '无'}")

    cutoff = NotificationCutoff.objects.order_by("pk").first()
    if cutoff is None:
        record("L0-2 发布切点已固化", False, "notifications_cutoff 为空，消费者会拒绝运行")
        return

    order_archived = OrderEvent.objects.filter(id__lte=cutoff.order_event_max_id).count()
    coupon_archived = CouponEvent.objects.filter(id__lte=cutoff.coupon_event_max_id).count()
    record(
        "L0-2 发布切点已固化",
        True,
        f"订单事件 <= {cutoff.order_event_max_id}，券事件 <= {cutoff.coupon_event_max_id}，"
        f"切点时间 {cutoff.captured_at:%Y-%m-%d %H:%M:%S}",
    )
    record(
        "L0-3 归档数量与实际条数一致",
        order_archived == cutoff.archived_order_events
        and coupon_archived == cutoff.archived_coupon_events,
        f"订单 {order_archived}/{cutoff.archived_order_events}，"
        f"券 {coupon_archived}/{cutoff.archived_coupon_events}",
    )

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = %s "
            "AND column_name = 'event_key' AND non_unique = 0",
            ["notifications_notification"],
        )
        notif_unique = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = %s "
            "AND column_name = 'event_key' AND non_unique = 0",
            ["notifications_outbox"],
        )
        outbox_unique = cursor.fetchone()[0]
    record(
        "L0-4 一层/二层幂等唯一键在位",
        notif_unique >= 1 and outbox_unique >= 1,
        f"notification.event_key 唯一索引={notif_unique}，outbox.event_key 唯一索引={outbox_unique}",
    )


# --- L1：Outbox 状态机不变量（只读） ---------------------------------------
def l1_checks() -> None:
    allowed = set(NotificationOutbox.Status.values)
    statuses = list(NotificationOutbox.objects.values_list("status", flat=True))
    record(
        "L1-1 状态取值都在状态机内",
        set(statuses) <= allowed,
        f"出现过的状态={sorted(set(statuses)) or '无'}，允许={sorted(allowed)}",
    )

    done = NotificationOutbox.objects.filter(status=NotificationOutbox.Status.DONE)
    bad_done = done.filter(attempts__lt=1).count() + done.filter(processed_at__isnull=True).count()
    record(
        "L1-2 done 行都有尝试次数与完成时间",
        bad_done == 0,
        f"done {done.count()} 行，异常 {bad_done} 行",
    )

    failed = NotificationOutbox.objects.filter(status=NotificationOutbox.Status.FAILED)
    wrong_attempts = failed.exclude(attempts=MAX_ATTEMPTS).count()
    record(
        "L1-3 failed 都是打满 11 次尝试",
        wrong_attempts == 0,
        f"failed {failed.count()} 行，attempts != {MAX_ATTEMPTS} 的 {wrong_attempts} 行",
    )

    pending = NotificationOutbox.objects.filter(status=NotificationOutbox.Status.PENDING)
    record(
        "L1-4 pending 都有下次尝试时间",
        pending.filter(next_attempt_at__isnull=True).count() == 0,
        f"pending {pending.count()} 行",
    )

    retry = NotificationOutbox.objects.filter(attempts__gte=1, attempts__lt=MAX_ATTEMPTS)
    record(
        "L1-5 退避公式单调递增",
        backoff_seconds(1) == 30 and backoff_seconds(2) == 60
        and backoff_seconds(6) == 960 and backoff_seconds(20) == 1800,
        f"n=1→{backoff_seconds(1)}s，n=2→{backoff_seconds(2)}s，n=6→{backoff_seconds(6)}s，"
        f"上限={backoff_seconds(99)}s；已重试过的行 {retry.count()} 条",
    )


# --- L2：接口隔离与批量截止（写临时数据，自清理） -------------------------
def make_notification(user, *, read=False, title="复核通知") -> Notification:
    key = f"order:acc-{uuid.uuid4().hex[:10]}:created"
    return Notification.objects.create(
        user=user, event_key=key, category=Notification.Category.ORDER,
        title=title, body="复核用通知。", link="/orders/acc", order_no="acc",
        read_at=timezone.now() if read else None,
    )


def l2_checks(users: list) -> None:
    User = get_user_model()
    owner = User.objects.create_user(username=f"i07acc_a_{SUFFIX}", password="Pass2026!")
    stranger = User.objects.create_user(username=f"i07acc_b_{SUFFIX}", password="Pass2026!")
    users.extend([owner, stranger])

    first = make_notification(owner, title="订单已创建")
    second = make_notification(owner, title="支付成功")
    make_notification(owner, read=True, title="订单已发货")
    theirs = make_notification(stranger, title="别人的通知")

    client = api(owner)
    listed = client.get("/api/v1/notifications/")
    ids = [row["id"] for row in (listed.data or {}).get("items", [])]
    record(
        "L2-1 列表只含本人",
        listed.status_code == 200
        and (listed.data or {}).get("total") == 3
        and str(theirs.pk) not in ids,
        f"{listed.status_code}，total={(listed.data or {}).get('total')}，含他人={str(theirs.pk) in ids}",
    )

    count = client.get("/api/v1/notifications/unread-count/")
    record(
        "L2-2 未读数与列表未读项同源",
        count.status_code == 200 and (count.data or {}).get("unread_count") == 2,
        f"{count.status_code}，unread_count={(count.data or {}).get('unread_count')}",
    )

    foreign = client.post(f"/api/v1/notifications/{theirs.pk}/read/")
    missing = client.post("/api/v1/notifications/999999999/read/")
    record(
        "L2-3 他人与不存在的通知同为 404 同信封",
        foreign.status_code == 404
        and missing.status_code == 404
        and code_of(foreign) == "NOTIFICATION_NOT_FOUND"
        and foreign.data.get("error") == missing.data.get("error"),
        f"他人 {foreign.status_code}/{code_of(foreign)}，不存在 {missing.status_code}/{code_of(missing)}",
    )

    first_read = client.post(f"/api/v1/notifications/{first.pk}/read/")
    second_read = client.post(f"/api/v1/notifications/{first.pk}/read/")
    record(
        "L2-4 重复已读 changed=false 且计数不变",
        first_read.data.get("changed") is True
        and second_read.data.get("changed") is False
        and first_read.data.get("unread_count") == second_read.data.get("unread_count") == 1,
        f"首次 changed={first_read.data.get('changed')} unread={first_read.data.get('unread_count')}；"
        f"再次 changed={second_read.data.get('changed')} unread={second_read.data.get('unread_count')}",
    )

    # 截止 ID 取「调用方当前列表最大值」，之后写入的 late 必须保持未读。
    through_id = max(first.pk, second.pk)
    late = make_notification(owner, title="并发新通知")
    batch = client.post(
        "/api/v1/notifications/read-all/", {"through_id": through_id}, format="json"
    )
    late.refresh_from_db()
    record(
        "L2-5 批量已读不越过 through_id",
        batch.status_code == 200
        and batch.data.get("marked") == 1  # 只有 second 还未读，且它 <= through_id
        and batch.data.get("unread_count") == 1  # late 仍是最新的未读
        and late.read_at is None,
        f"{batch.status_code}，marked={batch.data.get('marked')}，"
        f"unread={batch.data.get('unread_count')}，"
        f"through_id={batch.data.get('through_id')}，late 已读={late.read_at is not None}",
    )

    empty = client.post("/api/v1/notifications/read-all/", {}, format="json")
    record(
        "L2-6 缺 through_id 返回 400 不误标",
        empty.status_code == 400 and code_of(empty) == "INVALID_THROUGH_ID",
        f"{empty.status_code}/{code_of(empty)}",
    )


# --- L3：负向实验（写临时数据，自清理） -----------------------------------
def make_order_with_event(user, event_type: str = OrderEvent.Type.CREATED) -> OrderEvent:
    order = Order.objects.create(
        user=user, subtotal="10.00", discount_amount="0.00",
        shipping_amount="0.00", payable_amount="10.00",
    )
    return OrderEvent.objects.create(
        order=order, event_key=f"{order.order_no}:{event_type}",
        event_type=event_type, to_status=order.status,
    )


def l3_checks(users: list) -> None:
    User = get_user_model()
    user = User.objects.create_user(username=f"i07acc_c_{SUFFIX}", password="Pass2026!")
    users.append(user)
    now = timezone.now()

    # L3-1 未知事件类型：退避到 11 次后转 failed，不再自动处理。
    mystery = make_order_with_event(user, "mystery")
    consume(now=now)
    outbox = NotificationOutbox.objects.get(source_id=mystery.pk)
    backoff_ok = outbox.attempts == 1 and outbox.next_attempt_at == now + timedelta(seconds=30)
    for _ in range(30):
        outbox.refresh_from_db()
        if outbox.status == NotificationOutbox.Status.FAILED:
            break
        consume(now=outbox.next_attempt_at)
    outbox.refresh_from_db()
    record(
        "L3-1 失败退避并在第 11 次转 failed",
        backoff_ok
        and outbox.status == NotificationOutbox.Status.FAILED
        and outbox.attempts == MAX_ATTEMPTS
        and Notification.objects.filter(user=user).count() == 0,
        f"首次 attempts={1 if backoff_ok else '-'} 退避 30s={backoff_ok}，"
        f"最终 {outbox.status}/attempts={outbox.attempts}",
    )

    # L3-2 中断恢复：processing 超过 5 分钟被回收并完成。
    event = make_order_with_event(user, OrderEvent.Type.PAID)
    consume(now=now)
    row = NotificationOutbox.objects.get(source_id=event.pk)
    Notification.objects.filter(user=user).delete()
    NotificationOutbox.objects.filter(pk=row.pk).update(
        status=NotificationOutbox.Status.PROCESSING,
        locked_at=now - timedelta(minutes=6),
        attempts=0,
    )
    stats = consume(now=now + timedelta(minutes=6))
    row.refresh_from_db()
    record(
        "L3-2 僵死 processing 可回收",
        stats["recovered"] == 1
        and row.status == NotificationOutbox.Status.DONE
        and Notification.objects.filter(user=user).count() == 1,
        f"回收 {stats['recovered']} 条，最终 {row.status}，通知 {Notification.objects.filter(user=user).count()} 条",
    )

    # L3-3 重放 20 次：删除 Outbox 后重新消费，通知数恒为 1。
    Notification.objects.filter(user=user).delete()
    NotificationOutbox.objects.filter(source_id=event.pk).delete()
    counts = []
    for _ in range(20):
        consume(now=now)
        counts.append(Notification.objects.filter(user=user).count())
    record(
        "L3-3 同一事件重放 20 次仅一条通知",
        set(counts) == {1},
        f"20 次消费后的通知数集合={sorted(set(counts))}",
    )

    # L3-4 切点缺失：消费者必须报错退出，绝不退化成全量补发。
    snapshot = NotificationCutoff.objects.order_by("pk").first()
    fields = None
    if snapshot is not None:
        fields = {
            key: getattr(snapshot, key)
            for key in (
                "order_event_max_id",
                "coupon_event_max_id",
                "archived_order_events",
                "archived_coupon_events",
                "captured_at",
                "note",
            )
        }
    refused = False
    try:
        NotificationCutoff.objects.all().delete()
        try:
            consume(now=now)
        except CutoffMissing:
            refused = True
    finally:
        if fields is not None:
            NotificationCutoff.objects.create(**fields)
    record(
        "L3-4 切点缺失时拒绝消费",
        refused,
        f"抛出 CutoffMissing={refused}；切点已恢复="
        f"{NotificationCutoff.objects.exists() if fields else '-'}",
    )

    # L3-5 领券事件与领取同事务：回滚后零事件。
    before = CouponEvent.objects.count()
    template = CouponTemplate.objects.create(
        name=f"复核券-{SUFFIX}",
        discount_amount="10.00",
        min_spend="50.00",
        total_quantity=1,
        valid_days=7,
    )
    try:
        client = api(user)
        first = client.post(f"/api/v1/coupon-templates/{template.pk}/claim/", {}, format="json")
        second = client.post(f"/api/v1/coupon-templates/{template.pk}/claim/", {}, format="json")
        after = CouponEvent.objects.filter(coupon__template=template).count()
        record(
            "L3-5 领券事件随事务落库",
            first.status_code == 201 and second.status_code == 409 and after == 1,
            f"首次 {first.status_code}，二次 {second.status_code}，模板内事件 {after} 条（此前 {before} 条）",
        )
    finally:
        CouponEvent.objects.filter(coupon__template=template).delete()
        Coupon.objects.filter(template=template).delete()
        template.delete()


# --- 清理 -----------------------------------------------------------------
def cleanup(users: list) -> None:
    User = get_user_model()

    def safe(label: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 清理失败必须显式暴露
            print(f"[WARN] 清理 {label} 失败：{exc}")

    pks = [u.pk for u in users if u.pk]
    safe("通知", lambda: Notification.objects.filter(user_id__in=pks).delete())
    safe("投递任务", lambda: NotificationOutbox.objects.filter(user_id__in=pks).delete())
    safe("订单事件", lambda: OrderEvent.objects.filter(order__user_id__in=pks).delete())
    safe("订单", lambda: Order.objects.filter(user_id__in=pks).delete())
    safe("领券事件", lambda: CouponEvent.objects.filter(user_id__in=pks).delete())
    safe("用户券", lambda: Coupon.objects.filter(user_id__in=pks).delete())
    safe("用户", lambda: User.objects.filter(pk__in=pks).delete())

    leftover = {
        "通知": Notification.objects.filter(user_id__in=pks).count(),
        "投递任务": NotificationOutbox.objects.filter(user_id__in=pks).count(),
        "订单": Order.objects.filter(user_id__in=pks).count(),
        "用户": User.objects.filter(pk__in=pks).count(),
    }
    remaining = {k: v for k, v in leftover.items() if v}
    if remaining:
        print(f"[WARN] 临时数据残留：{remaining}（请手工清理，勿留到演示库）")


def sweep_stale() -> None:
    """清理历史上被中断的复核运行（用户名固定前缀），保证重复执行不留痕。"""
    User = get_user_model()
    stale = list(User.objects.filter(username__startswith="i07acc_"))
    if stale:
        cleanup(stale)


def main() -> int:
    parser = argparse.ArgumentParser(description="I07 人工复核：L0/L1 只读 + L2/L3 写临时数据")
    parser.add_argument("--read-only", action="store_true", help="只跑 L0/L1，不写库")
    args = parser.parse_args()

    started = time.perf_counter()
    l0_checks()
    l1_checks()
    users: list = []
    if not args.read_only:
        sweep_stale()
        try:
            l2_checks(users)
            l3_checks(users)
        except Exception as exc:  # noqa: BLE001 - 脚本自身异常也要进表
            record("L2/L3-0 脚本执行异常", False, f"{type(exc).__name__}: {exc}")
        finally:
            cleanup(users)

    print()
    for check_id, ok, detail in RESULTS:
        print(f"  [{'PASS' if ok else 'FAIL'}] {check_id}  {detail}")
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    elapsed = time.perf_counter() - started
    print()
    print(
        f"汇总：{passed}/{len(RESULTS)} 通过，用时 {elapsed:.1f}s"
        + ("（--read-only，未写库）" if args.read_only else "（L2/L3 临时数据已清理）")
    )
    print("判定仍由你写：本表只提供可复核证据。")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
