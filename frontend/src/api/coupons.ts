import { apiGet, apiPost } from '@/api/http'
import type { Coupon, CouponTemplate, PageResult } from '@/api/types'

/**
 * 优惠券模板列表：未生效、已过期、领完的模板也会返回，
 * 但带 `claimable=false` 与服务端给出的具体原因，前端不自行判断时间。
 */
export function fetchCouponTemplates(): Promise<CouponTemplate[]> {
  return apiGet<CouponTemplate[]>('/coupon-templates/')
}

/** 领取一张券；重复领取、领完、未生效都由服务端返回 409 与业务码。 */
export function claimCoupon(templateId: string): Promise<Coupon> {
  return apiPost<Coupon>(`/coupon-templates/${templateId}/claim/`)
}

/**
 * 我的优惠券：只查本人。传 `subtotal` 时服务端会给出
 * `usable` / `unusable_reason` / `discount_preview`，前端不参与判定。
 */
export function fetchMyCoupons(subtotal?: string): Promise<PageResult<Coupon>> {
  return apiGet<PageResult<Coupon>>('/coupons/', subtotal ? { subtotal } : undefined)
}
