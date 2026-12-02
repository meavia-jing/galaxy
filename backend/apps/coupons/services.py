"""优惠券服务：领取、报价适用性、下单锁定、支付核销、取消/超时释放。

金额与状态只在 这里算一次，报价与下单都调用同一组函数，避免「看到的优惠」与
「成交的优惠」漂移。所有写路径都先锁券行，再用条件更新确保状态迁移只发生一次。
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import status

from common.exceptions import BusinessError

from .events import record_claim_event
from .models import Coupon, CouponTemplate

CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value).quantize(CENT)


def _as_pk(raw, code: str, message: str) -> int:
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        raise BusinessError(code, message, status.HTTP_404_NOT_FOUND)


def coupon_payload(coupon: Coupon, *, subtotal: Decimal | None = None, now=None) -> dict:
    """我的券 / 报价选项的统一响应体，``usable`` 与原因由服务端给出。"""
    moment = now or timezone.now()
    template = coupon.template
    expired = coupon.valid_until <= moment

    usable = True
    reason = ""
    if coupon.status == Coupon.Status.USED:
        usable, reason = False, "该券已使用"
    elif coupon.status == Coupon.Status.LOCKED:
        usable, reason = False, "该券已被待支付订单占用"
    elif expired:
        usable, reason = False, "该券已过期"
    elif subtotal is not None and _money(subtotal) < template.min_spend:
        usable = False
        reason = f"未达到使用门槛（满 {_money(template.min_spend)} 元可用）"

    discount_preview = Decimal("0.00")
    if usable and subtotal is not None:
        discount_preview = _money(min(template.discount_amount, _money(subtotal)))

    display_status = coupon.status
    if coupon.status in (Coupon.Status.UNUSED, Coupon.Status.LOCKED) and expired:
        display_status = Coupon.Status.EXPIRED

    return {
        "id": str(coupon.pk),
        "coupon_no": coupon.coupon_no,
        "template_id": str(coupon.template_id),
        "template_name": template.name,
        "discount_amount": _money(template.discount_amount),
        "min_spend": _money(template.min_spend),
        "status": display_status,
        "status_display": dict(Coupon.Status.choices).get(display_status, ""),
        "valid_from": coupon.valid_from,
        "valid_until": coupon.valid_until,
        "usable": usable,
        "unusable_reason": reason,
        "discount_preview": discount_preview,
    }


def list_coupons(user, *, subtotal: Decimal | None = None) -> list[dict]:
    now = timezone.now()
    coupons = (
        Coupon.objects.select_related("template")
        .filter(user=user)
        .order_by("-claimed_at", "-id")
    )
    return [coupon_payload(coupon, subtotal=subtotal, now=now) for coupon in coupons]


def _coupon_for_user(user, coupon_id) -> Coupon:
    pk = _as_pk(coupon_id, "COUPON_NOT_FOUND", "优惠券不存在")
    coupon = (
        Coupon.objects.select_related("template")
        .filter(pk=pk, user=user)
        .first()
    )
    if coupon is None:
        # 他人的券与不存在的券同样 404：不泄露「这张券存在但不属于你」。
        raise BusinessError("COUPON_NOT_FOUND", "优惠券不存在", status.HTTP_404_NOT_FOUND)
    return coupon


def evaluate_coupon(coupon: Coupon, subtotal: Decimal, *, now=None) -> Decimal:
    """校验一张券能否用于当前小计，返回优惠金额（最多到小计，绝不为负）。"""
    moment = now or timezone.now()
    if coupon.status == Coupon.Status.USED:
        raise BusinessError(
            "COUPON_ALREADY_USED", "该优惠券已使用", status.HTTP_409_CONFLICT
        )
    if coupon.status == Coupon.Status.LOCKED:
        raise BusinessError(
            "COUPON_LOCKED",
            "该优惠券已被其他待支付订单占用",
            status.HTTP_409_CONFLICT,
        )
    if coupon.valid_until <= moment:
        raise BusinessError(
            "COUPON_EXPIRED", "该优惠券已过期", status.HTTP_409_CONFLICT
        )
    if coupon.status != Coupon.Status.UNUSED:
        raise BusinessError(
            "COUPON_NOT_AVAILABLE", "该优惠券当前不可用", status.HTTP_409_CONFLICT
        )

    subtotal = _money(subtotal)
    template = coupon.template
    if subtotal < template.min_spend:
        raise BusinessError(
            "COUPON_THRESHOLD_NOT_MET",
            f"未达到使用门槛（满 {_money(template.min_spend)} 元可用）",
            status.HTTP_409_CONFLICT,
            fields={
                "min_spend": str(_money(template.min_spend)),
                "subtotal": str(subtotal),
            },
        )
    return _money(min(template.discount_amount, subtotal))


def resolve_coupon_for_quote(user, coupon_id, subtotal: Decimal):
    """报价用：只读校验，不锁券、不写库；返回 ``(券或 None, 优惠金额)``。"""
    if coupon_id in (None, ""):
        return None, Decimal("0.00")
    coupon = _coupon_for_user(user, coupon_id)
    discount = evaluate_coupon(coupon, subtotal)
    return coupon, discount


def prepare_coupon_for_order(user, coupon_id, subtotal: Decimal):
    """下单用：锁券行并校验，返回 ``(券或 None, 优惠金额)``。

    必须在创建订单的同一事务内调用；锁一直持有到订单建成并写入 ``locked_order``。
    """
    if coupon_id in (None, ""):
        return None, Decimal("0.00")
    pk = _as_pk(coupon_id, "COUPON_NOT_FOUND", "优惠券不存在")
    coupon = (
        Coupon.objects.select_for_update()
        .select_related("template")
        .filter(pk=pk, user=user)
        .first()
    )
    if coupon is None:
        raise BusinessError("COUPON_NOT_FOUND", "优惠券不存在", status.HTTP_404_NOT_FOUND)
    discount = evaluate_coupon(coupon, subtotal)
    return coupon, discount


def attach_coupon_to_order(coupon: Coupon | None, order) -> None:
    """把已校验的券锁到订单上；条件更新保证同一张券只被一单锁住。"""
    if coupon is None:
        return
    updated = Coupon.objects.filter(pk=coupon.pk, status=Coupon.Status.UNUSED).update(
        status=Coupon.Status.LOCKED,
        locked_order=order,
        locked_at=timezone.now(),
    )
    if updated != 1:
        raise BusinessError(
            "COUPON_LOCKED",
            "该优惠券已被其他待支付订单占用",
            status.HTTP_409_CONFLICT,
        )


def redeem_coupon_for_order(order) -> bool:
    """支付成功：``locked -> used``，只核销一次；不检查券是否已过期。"""
    coupon = (
        Coupon.objects.select_for_update()
        .filter(locked_order=order, status=Coupon.Status.LOCKED)
        .first()
    )
    if coupon is None:
        return False
    now = timezone.now()
    updated = Coupon.objects.filter(
        pk=coupon.pk, status=Coupon.Status.LOCKED
    ).update(
        status=Coupon.Status.USED,
        used_order=order,
        used_at=now,
        locked_order=None,
        locked_at=None,
    )
    return updated == 1


def release_coupon_for_order(order) -> str:
    """取消/超时：释放锁定的券。

    未过期回 ``unused``（可被下一单复用），已过期回 ``expired``（不可复用）。
    返回新状态；没有锁定的券时返回空字符串。
    """
    coupon = (
        Coupon.objects.select_for_update()
        .filter(locked_order=order, status=Coupon.Status.LOCKED)
        .first()
    )
    if coupon is None:
        return ""
    target = (
        Coupon.Status.EXPIRED
        if coupon.valid_until <= timezone.now()
        else Coupon.Status.UNUSED
    )
    updated = Coupon.objects.filter(
        pk=coupon.pk, status=Coupon.Status.LOCKED
    ).update(status=target, locked_order=None, locked_at=None)
    return target if updated == 1 else ""


def claim_coupon(user, template_id) -> Coupon:
    """领取一张券：模板行锁 + 唯一索引，50 并发最多领出总量。"""
    pk = _as_pk(template_id, "COUPON_TEMPLATE_NOT_FOUND", "优惠券模板不存在")
    now = timezone.now()
    try:
        with transaction.atomic():
            template = (
                CouponTemplate.objects.select_for_update().filter(pk=pk).first()
            )
            if template is None:
                raise BusinessError(
                    "COUPON_TEMPLATE_NOT_FOUND",
                    "优惠券模板不存在",
                    status.HTTP_404_NOT_FOUND,
                )
            if Coupon.objects.filter(user=user, template=template).exists():
                raise BusinessError(
                    "COUPON_ALREADY_CLAIMED",
                    "您已经领取过这张优惠券",
                    status.HTTP_409_CONFLICT,
                )
            reason = template.claim_block_reason(now)
            if reason:
                code = (
                    "COUPON_SOLD_OUT"
                    if template.issued_count >= template.total_quantity
                    else "COUPON_NOT_CLAIMABLE"
                )
                raise BusinessError(
                    code,
                    reason,
                    status.HTTP_409_CONFLICT,
                    fields={"reason": reason},
                )
            coupon = Coupon.objects.create(
                user=user,
                template=template,
                valid_from=now,
                valid_until=now + timedelta(days=template.valid_days),
            )
            # 与领取同一个事务：领取回滚则事件同滚，因此业务回滚不会留下通知依据。
            record_claim_event(coupon)
            CouponTemplate.objects.filter(pk=template.pk).update(
                issued_count=F("issued_count") + 1
            )
            return coupon
    except IntegrityError as exc:
        # 同用户并发领取撞唯一索引：把完整性错误翻译成稳定业务码。
        if Coupon.objects.filter(user=user, template_id=pk).exists():
            raise BusinessError(
                "COUPON_ALREADY_CLAIMED",
                "您已经领取过这张优惠券",
                status.HTTP_409_CONFLICT,
            ) from exc
        raise BusinessError(
            "COUPON_SOLD_OUT", "优惠券已领完", status.HTTP_409_CONFLICT
        ) from exc


def parse_subtotal(raw) -> Decimal | None:
    """把查询参数里的 ``subtotal`` 解析成金额；空值返回 ``None``。"""
    if raw in (None, ""):
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        raise BusinessError(
            "INVALID_AMOUNT", "小计金额格式不正确", status.HTTP_400_BAD_REQUEST
        )
    if value < 0:
        raise BusinessError(
            "INVALID_AMOUNT", "小计金额不能为负", status.HTTP_400_BAD_REQUEST
        )
    return _money(value)
