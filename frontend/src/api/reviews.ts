import { apiGet, apiPost } from '@/api/http'
import type {
  PageResult,
  ProductReview,
  ReviewSummary,
  SubmittedReview,
} from '@/api/types'

/**
 * 评价接口。三条路径口径不同：
 *
 * - 提交：本人已完成订单项，一人一项一条，成功后状态是 `pending`；
 * - 列表 / 汇总：游客可读，**只含已通过**的评价（待审与拒绝不会出现在这里）。
 */

export interface ReviewDraft {
  rating: number
  content: string
}

export interface ReviewListQuery {
  page?: number
  page_size?: number
}

/** 提交订单项评价；重复或非本人由服务端拒（409 / 404）。 */
export function submitReview(
  orderNo: string,
  itemId: number | string,
  draft: ReviewDraft,
): Promise<SubmittedReview> {
  return apiPost<SubmittedReview>(`/orders/${orderNo}/items/${itemId}/reviews/`, draft)
}

/** 商品公开评价列表，按提交时间倒序，分页由服务端给。 */
export function fetchProductReviews(
  productId: string,
  query: ReviewListQuery = {},
): Promise<PageResult<ProductReview>> {
  const params: Record<string, unknown> = {}
  if (query.page) params.page = query.page
  if (query.page_size) params.page_size = query.page_size
  return apiGet<PageResult<ProductReview>>(`/products/${productId}/reviews/`, params)
}

/** 平均分与评价数，只统计已通过项；无通过评价时 `0.00` / `0`。 */
export function fetchReviewSummary(productId: string): Promise<ReviewSummary> {
  return apiGet<ReviewSummary>(`/products/${productId}/review-summary/`)
}
