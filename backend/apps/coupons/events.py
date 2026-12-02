"""领券事件写入（I07-T02）。

**只在会创建用户券的事务里调用**，且只在券真的建成之后：

* ``event_key`` 由「券号 + 事件类型」确定性推导（``<coupon_no>:claimed``），
  唯一索引保证同一张券只可能有一条领取事件；
* 与领取在**同一个事务**里：``claim_coupon()`` 回滚时事件一起回滚，
  因此「业务回滚不生成通知」在源头成立，消费者不需要判断事务结果。

不吞 ``IntegrityError``：撞唯一键说明调用方重复记了同一张券的领取事件，
这是代码缺陷，应让整笔领取失败，而不是留一条「看起来成功」的券。
"""
from __future__ import annotations

from .models import Coupon, CouponEvent


def event_key_for(coupon: Coupon) -> str:
    return f"{coupon.coupon_no}:{CouponEvent.Type.CLAIMED}"


def record_claim_event(coupon: Coupon) -> CouponEvent:
    """在当前事务里记一条领取事件；调用方必须已在事务内。"""
    template = coupon.template
    return CouponEvent.objects.create(
        coupon=coupon,
        user_id=coupon.user_id,
        event_key=event_key_for(coupon),
        event_type=CouponEvent.Type.CLAIMED,
        payload={
            "template_id": str(template.pk),
            "template_name": template.name,
            "discount_amount": str(template.discount_amount),
            "min_spend": str(template.min_spend),
        },
    )
