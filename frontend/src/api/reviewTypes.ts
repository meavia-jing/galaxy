/**
 * 评价相关类型（从 `types.ts` 拆出：主文件已接近 300 行上限）。
 *
 * 三种口径别混：本人评价带状态与拒绝理由；公开评价已脱敏；汇总只统计已通过项。
 */

/** 评价状态机：`pending` → `approved`（公开）/ `rejected`（不公开），终态不可再迁。 */
export type ReviewStatus = 'pending' | 'approved' | 'rejected'

/** 订单详情里本人可见的评价摘要；未评价时 `items[].review` 为 `null`。 */
export interface ItemReview {
  id: string
  status: ReviewStatus
  status_display: string
  rating: number
  content: string
  reject_reason: string
  created_at: string
  reviewed_at: string | null
}

/** 商品页公开评价：不含订单号、用户 ID 与拒绝理由，`reviewer` 已脱敏。 */
export interface ProductReview {
  id: string
  rating: number
  content: string
  product_title: string
  sku_code: string
  reviewer: string
  created_at: string
}

/** `GET /products/<id>/review-summary/`：只统计已通过项，无数据时 0.00 / 0。 */
export interface ReviewSummary {
  rating_average: string
  review_count: number
}

/** 提交评价后的响应，字段与 `reviews.serializers.ReviewSerializer` 对齐。 */
export interface SubmittedReview extends ItemReview {
  order_no: string
  order_item_id: string
  product_id: string | null
  product_title: string
  sku_code: string
}
