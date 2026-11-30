import { apiPost } from '@/api/http'
import type { Quote, QuoteRequest } from '@/api/types'

/**
 * 结算报价：金额一律以服务端返回为准。
 * 前端不算价、不传价（传了也会被服务端忽略），只负责展示与确认。
 */
export function fetchQuote(payload: QuoteRequest = {}): Promise<Quote> {
  return apiPost<Quote>('/checkout/quote/', payload)
}
