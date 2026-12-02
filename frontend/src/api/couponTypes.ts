/** 优惠券相关类型；从 `types.ts` 拆出以减少单文件行数（架构 5.4 上限 300）。 */

/** 优惠券模板：`claimed` / `claimable` / `claim_block_reason` 都由服务端判定。 */
export interface CouponTemplate {
  id: string
  name: string
  description: string
  discount_amount: string
  min_spend: string
  total_quantity: number
  issued_count: number
  remaining: number
  is_active: boolean
  claim_start: string | null
  claim_end: string | null
  valid_days: number
  claimed: boolean
  claimable: boolean
  claim_block_reason: string
}

export type CouponStatus = 'unused' | 'locked' | 'used' | 'expired'

/** 用户券：`usable` / `unusable_reason` 由服务端按当前小计算，前端不自行判断。 */
export interface Coupon {
  id: string
  coupon_no: string
  template_id: string
  template_name: string
  discount_amount: string
  min_spend: string
  status: CouponStatus
  status_display: string
  valid_from: string
  valid_until: string
  usable: boolean
  unusable_reason: string
  discount_preview: string
}
